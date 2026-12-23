"""
Reads block lettering from the spaces on a paper roster, on this server.

The model is PaddleOCR's PP-OCRv6 small text recognizer (see models/README.md).
It gives, for each narrow slice of the picture, how likely each character is.
Call signs are then chosen from what fits those slices and is shaped like a call
sign, leaning towards stations the net already knows: that settles most 0/O and
1/I mix-ups. It's a first guess for the operator to check, never the last word.
"""

import math
import os
import re
from functools import lru_cache

MODEL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "PP-OCRv6_rec_small")
HEIGHT = 48                    # what the model was made for
LETTERS, DIGITS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "0123456789"
CALL_CHARS = LETTERS + DIGITS + "/"
TEXT = re.compile(r"[ -~À-ɏ’]")   # Latin letters, digits and punctuation
# Block characters that look alike, for when the model is sure of the wrong one.
ALIKE = ["0OQD", "1IL7/", "2Z", "5S", "6G", "8B", "4A9", "UV", "VY", "MNW", "PF", "CG", "KX", "7TZ"]
MISREAD = 0.02                 # how often one of those is taken for another
FOREIGN = math.log(30)         # a US call sign, against one from elsewhere
KNOWN = math.log(40)           # a station the net knows, against any other call sign
BEAM = 24


@lru_cache(maxsize=4)
def _shapes(gmrs: bool) -> tuple[str, ...]:
    """Shapes a call sign can have. L letter, D digit, X either."""
    if gmrs:
        plain = ["LLLDDDD", "LLLLDDD"]
    else:
        plain = [prefix + "D" + "L" * n for prefix in ("L", "LL", "DL", "LD") for n in (1, 2, 3)]
    return tuple(plain + [p + "/" + "X" * n for p in plain for n in (1, 2, 3)])


@lru_cache(maxsize=50_000)
def _fits(text: str, gmrs: bool, whole: bool) -> bool:
    kinds = {"L": LETTERS, "D": DIGITS, "X": LETTERS + DIGITS, "/": "/"}
    return any((len(s) == len(text) if whole else len(s) >= len(text)) and all(c in kinds[k] for c, k in zip(text, s))
               for s in _shapes(gmrs))


AMERICAN = re.compile(r"([KNW][A-Z]?|A[A-L])[0-9][A-Z]")


class Reader:
    """Loaded for one scan and then let go: the server is small."""

    def __init__(self):
        import cv2
        import numpy as np
        self.cv2, self.np = cv2, np
        self.net = cv2.dnn.readNetFromONNX(MODEL + ".onnx")
        with open(MODEL + ".txt", encoding="utf-8") as f:
            characters = ["", *f.read().split("\n"), " "]
        self.text_at = [0] + [i for i, c in enumerate(characters) if TEXT.fullmatch(c)]
        self.text_chars = [characters[i] for i in self.text_at]
        self.call_at = [[i for i, c in enumerate(characters) if c.upper() == wanted or (wanted == "0" and c in ("Ø", "ø"))] for wanted in CALL_CHARS]
        n = len(CALL_CHARS)
        self.misread = np.eye(n)
        for group in ALIKE:
            for a in group:
                for b in group:
                    if a != b:
                        self.misread[CALL_CHARS.index(a), CALL_CHARS.index(b)] = MISREAD

    def _slices(self, picture):
        cv2, np = self.cv2, self.np
        width = max(16, round(picture.shape[1] * HEIGHT / picture.shape[0]))
        scaled = cv2.resize(picture, (width, HEIGHT), interpolation=cv2.INTER_AREA if picture.shape[0] > HEIGHT else cv2.INTER_CUBIC)
        data = np.repeat(((scaled.astype(np.float32) / 255 - .5) / .5)[None, None], 3, 1)
        self.net.setInput(data)
        return self.net.forward()[0]

    def text(self, picture) -> str:
        chances = self._slices(picture)[:, self.text_at]
        out, before = [], 0
        for best in chances.argmax(1):
            if best and best != before:
                out.append(self.text_chars[best])
            before = best
        return "".join(out).strip()

    def callsign(self, picture, known=(), gmrs: bool = False) -> tuple[str, bool]:
        """(best guess or "", whether it is well ahead of the next best)."""
        np = self.np
        raw = self._slices(picture)
        chars = np.stack([raw[:, at].sum(1) for at in self.call_at], 1) @ self.misread
        table = np.log(np.concatenate([raw[:, :1], chars], 1) + 1e-6)
        known = {k for k in known if _fits(k, gmrs, True)}
        scores = {k: self._score(table, k) + KNOWN for k in known}
        for guess in self._guesses(table, gmrs):
            if guess not in known:
                scores[guess] = self._score(table, guess) - (0 if gmrs or AMERICAN.match(guess) else FOREIGN)
        ranked = sorted(scores.items(), key=lambda s: -s[1])
        if not ranked or ranked[0][1] < -5 * len(ranked[0][0]):      # looks like nothing we know
            return "", False
        sure = len(ranked) == 1 or ranked[0][1] - ranked[1][1] > 3
        return ranked[0][0], sure

    def _guesses(self, table, gmrs) -> list[str]:
        """The likeliest call signs, built up a slice at a time (CTC beam search)."""
        minus = float("-inf")
        add = lambda a, b: max(a, b) + math.log1p(math.exp(-abs(a - b))) if minus not in (a, b) else max(a, b)
        beam = {"": (0.0, minus)}       # chance of ending in a gap, in a character
        for row in table.tolist():
            after = {}

            def put(text, gap, char):
                g, c = after.get(text, (minus, minus))
                after[text] = (add(g, gap), add(c, char))
            likely = [i for i in range(1, len(row)) if row[i] > -9]
            for text, (gap, char) in beam.items():
                put(text, add(gap, char) + row[0], char + row[CALL_CHARS.index(text[-1]) + 1] if text else minus)
                for i in likely:
                    c = CALL_CHARS[i - 1]
                    longer = text + c
                    if _fits(longer, gmrs, False):
                        put(longer, minus, (gap if text[-1:] == c else add(gap, char)) + row[i])
            beam = dict(sorted(after.items(), key=lambda b: -add(*b[1]))[:BEAM])
        return [text for text in beam if _fits(text, gmrs, True)]

    def _score(self, table, text: str) -> float:
        """How well the slices fit this text (CTC forward pass)."""
        np = self.np
        states = [0]
        for c in text:
            states += [CALL_CHARS.index(c) + 1, 0]
        emit = table[:, states]
        now = np.full(len(states), -np.inf)
        now[:2] = emit[0, :2]
        skip = np.array([i >= 2 and states[i] != 0 and states[i] != states[i - 2] for i in range(len(states))])
        for row in emit[1:]:
            one = np.concatenate([[-np.inf], now[:-1]])
            two = np.where(skip, np.concatenate([[-np.inf] * 2, now[:-2]]), -np.inf)
            now = np.logaddexp(np.logaddexp(now, one), two) + row
        return float(np.logaddexp(now[-1], now[-2]))
