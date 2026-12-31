"""
Paper rosters: draws the printable sheet and reads a photo or scan of it back.

Every page has a square mark in each corner and a code saying which roster and
page it is, so a crooked photo can be straightened and each tick box found from
the measurements below. Anything written by hand
is cut out as a picture, for handwriting.py to guess at and the operator to
check.

All measurements are millimetres from the top left of the printed area, which
fits both Letter and A4. Sheets already printed depend on them: if they change,
raise VERSION and keep the old ones for reading.
"""

import base64
import html
import os
import re
import threading

VERSION = 1
WIDTH, HEIGHT = 186, 250
MARK = 10                      # corner mark size
MARK_AT = [(0, 0), (WIDTH - MARK, 0), (0, HEIGHT - MARK), (WIDTH - MARK, HEIGHT - MARK)]
# ArUco DICT_4X4_50 marks 0-3 (1 is white), one for each corner in MARK_AT.
MARK_BITS = [
    ("1011", "0101", "0011", "0010"),
    ("0000", "1111", "1001", "1010"),
    ("0011", "0011", "0010", "1101"),
    ("1001", "1001", "0100", "0110"),
]
QR_AT, QR_SIZE = (153, 0), 20
HEAD_Y, TOP, ROW = 25, 31, 8   # column headings, first row, row height
ROWS = 25
BOX = 5                        # tick box size
IN_X, TRAFFIC_X = 4.5, 18.5    # left edge of the tick boxes
CALL, NAME, NOTES = (28, 62), (62, 120), (120, WIDTH)   # left and right edges

MAX_PAGES = 12


class SheetError(Exception):
    """Why a picture couldn't be read, in words for the operator."""


def layout(station_count: int, blank_rows: int) -> list[list[tuple[str, int]]]:
    """What is on each line of each page: ("station", n), ("heading", 0) or
    ("blank", n). The last page is filled up with blank lines."""
    lines = [("station", i) for i in range(station_count)]
    if len(lines) % ROWS == ROWS - 1:
        lines.append(("empty", 0))        # no heading alone at the foot of a page
    lines.append(("heading", 0))
    used = len(lines) + blank_rows
    total = max(1, -(-used // ROWS)) * ROWS
    lines += [("blank", i) for i in range(total - len(lines))]
    return [lines[i:i + ROWS] for i in range(0, total, ROWS)]


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

def _text(x, y, size, value, extra=""):
    return f'<text x="{x}" y="{y}" font-size="{size}" {extra}>{html.escape(str(value or ""))}</text>'


def _clipped(x, y, width, height, size, value, extra=""):
    """Text made a little smaller to fit its cell, then cut off at the edge."""
    size = round(max(size * .65, min(size, width / (.58 * max(len(str(value or "")), 1)))), 2)
    return (f'<svg x="{x}" y="{y}" width="{width}" height="{height}" overflow="hidden">'
            + _text(0, height * 0.72, size, value, extra) + "</svg>")


def _mark(n: int) -> str:
    x, y = MARK_AT[n]
    cell = MARK / 6
    white = "".join(
        f'<rect x="{x + (c + 1) * cell:.3f}" y="{y + (r + 1) * cell:.3f}" width="{cell + .01:.3f}" height="{cell + .01:.3f}" fill="#fff"/>'
        for r, row in enumerate(MARK_BITS[n]) for c, bit in enumerate(row) if bit == "1")
    return f'<rect x="{x}" y="{y}" width="{MARK}" height="{MARK}" fill="#000"/>{white}'


def _qr(data: str) -> str:
    import segno
    matrix = [list(row) for row in segno.make(data, error="m", micro=False).matrix]
    cell = QR_SIZE / (len(matrix) + 4)     # with a white edge
    path = "".join(f"M{c + 2} {r + 2}h1v1h-1z" for r, row in enumerate(matrix) for c, dark in enumerate(row) if dark)
    return f'<path transform="translate({QR_AT[0]} {QR_AT[1]}) scale({cell:.5f})" d="{path}" fill="#000" shape-rendering="crispEdges"/>'


def _tick(x, y) -> str:
    return f'<path d="M{x + 1} {y + 2.6}l1.2 1.3l2 -2.9" fill="none" stroke="#000" stroke-width=".8"/>'


def draw(code: str, stations: list[dict], blank_rows: int, title: str, when: str, details: str, already_in: str = "") -> list[str]:
    """One SVG for each page. A station with "in" (and "traffic") is printed with
    its box ticked, and one with "post" has that under the name; already_in explains those ticks at the foot of the page."""
    pages = layout(len(stations), blank_rows)
    out = []
    for number, lines in enumerate(pages, 1):
        parts = [_mark(n) for n in range(4)]
        parts.append(_qr(f"NC{VERSION}:{code}:{number}"))
        parts.append(_clipped(14, 0, 137, 8, 6, title, 'font-weight="700"'))
        parts.append(_clipped(14, 7.5, 137, 6, 4, when))
        parts.append(_clipped(14, 13, 137, 6, 4, details))
        for x, label in ((3, "IN"), (14.8, "TRAFFIC"), (CALL[0] + 2, "CALL SIGN"), (NAME[0] + 2, "NAME"), (NOTES[0] + 2, "SIGNAL / NOTES")):
            parts.append(_text(x + (1.8 if label == "IN" else 0), HEAD_Y + 4.3, 2.7, label, 'font-weight="700"'))
        used = [i for i, (kind, _) in enumerate(lines) if kind != "empty"]
        for i in used:
            kind, n = lines[i]
            y = TOP + i * ROW
            parts.append(f'<rect x=".1" y="{y}" width="{WIDTH - .2}" height="{ROW}" fill="none" stroke="#777" stroke-width=".2"/>')
            if kind == "heading":
                parts.append(_text(3, y + 5.5, 3.6, "NOT ON THE ROSTER, AND GUESTS" if stations else "STATIONS", 'font-weight="700"'))
                parts.append(_text(NAME[1] + 2, y + 5.3, 2.8, "Please print in block capitals", 'fill="#333"'))
                continue
            for x in (14, CALL[0], NAME[0], NOTES[0]):
                parts.append(f'<path d="M{x} {y}v{ROW}" stroke="#777" stroke-width=".2"/>')
            for x in (IN_X, TRAFFIC_X):
                parts.append(f'<rect x="{x}" y="{y + (ROW - BOX) / 2}" width="{BOX}" height="{BOX}" fill="none" stroke="#000" stroke-width=".4"/>')
            if kind == "station":
                s = stations[n]
                for x, key in ((IN_X, "in"), (TRAFFIC_X, "traffic")):
                    if s.get(key):
                        parts.append(_tick(x, y + (ROW - BOX) / 2))
                parts.append(_clipped(CALL[0] + 2, y, CALL[1] - CALL[0] - 2.5, ROW, 5, s["callsign"], 'font-weight="700"'))
                width, post = NAME[1] - NAME[0] - 2.5, s.get("post")
                parts.append(_clipped(NAME[0] + 2, y, width, 5.2 if post else ROW, 3.8 if post else 4.2, s.get("name")))
                if post:
                    parts.append(_clipped(NAME[0] + 2, y + 4.6, width, 3.2, 2.6, post))
        foot = "To scan: lay the page flat, with all four corner squares in the picture."
        if already_in:
            parts.append(_text(14, HEIGHT - 9, 2.8, already_in, 'font-weight="700"'))
        parts.append(_text(14, HEIGHT - 5, 2.8, foot, 'fill="#333"'))
        parts.append(_text(14, HEIGHT - 1, 2.8, f"Page {number} of {len(pages)} · {code}", 'fill="#333"'))
        out.append(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" width="{WIDTH}mm" height="{HEIGHT}mm" '
                   f'font-family="Arial, Helvetica, sans-serif">{"".join(parts)}</svg>')
    return out


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

SCALE = 10             # pixels per mm once straightened
LONG_EDGE = 3000       # bigger pictures are shrunk to this first
SEARCH = 2.5           # how far (mm) a box may be from its place: paper bends
EMPTY, TICKED = 0.02, 0.06   # share of the box with ink in it; between is unsure
WRITTEN = 0.004        # same, for a space to write in

one_at_a_time = threading.Lock()   # pictures are big and the server is small


def _cv2():
    # Read when OpenCV loads: refuse pictures that would unpack to something huge.
    os.environ.setdefault("OPENCV_IO_MAX_IMAGE_PIXELS", str(80_000_000))
    import cv2
    cv2.setNumThreads(1)
    return cv2


def _shrink(cv2, image):
    longest = max(image.shape[:2])
    if longest <= LONG_EDGE:
        return image
    f = LONG_EDGE / longest
    return cv2.resize(image, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)


def load_pages(data: bytes) -> list:
    """Grey pictures, one for each page in an image or PDF file."""
    import numpy as np
    cv2 = _cv2()
    if data[:1024].lstrip().startswith(b"%PDF"):
        import pypdfium2
        try:
            pdf = pypdfium2.PdfDocument(data)
            if len(pdf) > MAX_PAGES:
                raise SheetError(f"has more than {MAX_PAGES} pages")
            pages = []
            for i in range(len(pdf)):
                page = pdf[i]
                scale = min(LONG_EDGE / max(*page.get_size(), 1), 4)
                pages.append(page.render(scale=scale, grayscale=True).to_numpy().copy())
            pdf.close()
        except pypdfium2.PdfiumError:
            raise SheetError("is a PDF that can't be opened")
        return [_shrink(cv2, p.reshape(p.shape[0], p.shape[1])) for p in pages]
    try:
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
    except cv2.error:
        image = None
    if image is None:
        raise SheetError("isn't a JPEG, PNG or PDF that can be opened")
    return [_shrink(cv2, image)]


def _fill_streaks(cv2, np, image, size: int):
    """Closes thin white lines through black areas, which a printer with a
    clogged nozzle leaves in the corner squares and the code."""
    return cv2.morphologyEx(image, cv2.MORPH_OPEN, np.ones((size, size), np.uint8))


def _straighten(cv2, np, image):
    detector = cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50))
    source, target = [], []
    seen = set()
    for streak in (0, 5, 9):       # as it is, then with streaks filled in
        corners, ids, _ = detector.detectMarkers(_fill_streaks(cv2, np, image, streak) if streak else image)
        for quad, n in zip(corners, ids.flatten() if ids is not None else []):
            if n > 3 or n in seen:
                continue
            seen.add(int(n))
            x, y = MARK_AT[n]
            source += quad.reshape(4, 2).tolist()
            target += [(x, y), (x + MARK, y), (x + MARK, y + MARK), (x, y + MARK)]
        if len(seen) == 4:
            break
    if len(seen) < 3:
        raise SheetError("doesn't show the corner squares clearly. Retake it with the whole page in view")
    matrix, _ = cv2.findHomography(np.float32(source), np.float32(target) * SCALE)
    if matrix is None:
        raise SheetError("couldn't be straightened. Retake it from straight above")
    return cv2.warpPerspective(image, matrix, (WIDTH * SCALE, HEIGHT * SCALE), borderValue=255)


def _redrawn_codes(cv2, np, flat):
    """The code drawn again from the average shade of each of its squares, for
    when streaks or blur hide its shape. Closest match in position first."""
    size, slack = QR_SIZE * SCALE, 12
    area = cv2.copyMakeBorder(flat, slack, slack, slack, slack, cv2.BORDER_CONSTANT, value=255)
    x, y = QR_AT[0] * SCALE, QR_AT[1] * SCALE
    area = area[y:y + size + 2 * slack, x:x + size + 2 * slack]
    finder = np.ones((7, 7), np.float32)
    finder[1:6, 1:6] = -1
    finder[2:5, 2:5] = 1
    tries = []
    for n in (21, 25):             # squares across; longer codes than ours aren't printed
        cell = size / (n + 4)
        shades = cv2.blur(area, (int(cell * .7) | 1, int(cell) | 1)).astype(np.float32)
        middle = ((np.arange(n) + 2.5) * cell).astype(int)
        for dy in range(0, 2 * slack + 1, 2):
            for dx in range(0, 2 * slack + 1, 2):
                squares = shades[np.ix_(middle + dy, middle + dx)]
                corners = (squares[:7, :7], squares[:7, -7:], squares[-7:, :7])
                tries.append((sum(float((c * finder).sum()) for c in corners), len(tries), squares))
    for _, _, squares in sorted(tries, key=lambda t: t[:2])[:6]:
        dark = cv2.threshold(squares.astype(np.uint8), 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]
        yield cv2.resize(np.pad(dark, 4, constant_values=255), None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)


def _which_page(cv2, np, flat, image):
    x, y = QR_AT[0] * SCALE, QR_AT[1] * SCALE
    size = QR_SIZE * SCALE
    crop = cv2.copyMakeBorder(flat[y:y + size, x:x + size], 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=255)
    sharp = cv2.threshold(cv2.GaussianBlur(crop, (5, 5), 0), 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]
    reader = cv2.QRCodeDetector()

    def candidates():
        yield from (crop, sharp, cv2.resize(crop, None, fx=2, fy=2),
                    cv2.resize(sharp, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA), image)
        yield from _redrawn_codes(cv2, np, flat)

    for candidate in candidates():
        try:
            text = reader.detectAndDecode(candidate)[0]
        except cv2.error:
            continue
        match = re.fullmatch(r"NC(\d+):([A-Z0-9]+):(\d+)", text or "")
        if match:
            if int(match[1]) != VERSION:
                raise SheetError("is from a different version of NetControl")
            return match[2], int(match[3])
    raise SheetError("has a code in the top right corner that can't be read. Retake it closer, in better light")


def _picture(cv2, crop) -> str:
    ok, jpeg = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 70])
    return "data:image/jpeg;base64," + base64.b64encode(jpeg.tobytes()).decode()


class ReadPage:
    """One straightened page; rows are looked at once we know what's on them."""

    def __init__(self, image):
        import numpy as np
        self.cv2, self.np = _cv2(), np
        cv2 = self.cv2
        self.flat = _straighten(cv2, np, image)
        self.code, self.number = _which_page(cv2, np, self.flat, image)
        # Dark compared with what's around it, so a shadow doesn't count as ink.
        self.ink = cv2.adaptiveThreshold(cv2.GaussianBlur(self.flat, (3, 3), 0), 1, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 61, 18)
        # The same without ruled lines, which bend into the cells on a curled page.
        ruled = cv2.morphologyEx(self.ink, cv2.MORPH_OPEN, np.ones((1, 25), np.uint8))
        self.written = cv2.subtract(self.ink, cv2.dilate(ruled, np.ones((5, 7), np.uint8)))
        side = BOX * SCALE
        self.outline = np.zeros((side + 8, side + 8), np.float32)
        cv2.rectangle(self.outline, (4, 4), (side + 4, side + 4), 1, 4)

    def _find_box(self, x, y):
        """Offset in pixels of the printed box from where it should be, or None."""
        reach = int(SEARCH * SCALE)
        left, top = int(x * SCALE) - 4 - reach, int(y * SCALE) - 4 - reach
        area = self.ink[max(top, 0):top + self.outline.shape[0] + 2 * reach, max(left, 0):left + self.outline.shape[1] + 2 * reach]
        score = self.cv2.matchTemplate(area.astype(self.np.float32), self.outline, self.cv2.TM_CCOEFF_NORMED)
        _, best, _, at = self.cv2.minMaxLoc(score)
        if best < 0.4:
            return None
        return at[0] + max(left, 0) - left - reach, at[1] + max(top, 0) - top - reach

    def _share(self, ink, x1, y1, x2, y2):
        area = ink[max(y1, 0):y2, max(x1, 0):x2]
        return float(area.mean()) if area.size else 0.0

    def row(self, line: int) -> dict:
        top = TOP + line * ROW
        box_y = top + (ROW - BOX) / 2
        found = [self._find_box(x, box_y) for x in (IN_X, TRAFFIC_X)]
        known = [f for f in found if f]
        fallback = known[0] if known else (0, 0)
        result = {}
        for key, x, offset in zip(("checked_in", "traffic"), (IN_X, TRAFFIC_X), found):
            dx, dy = offset or fallback
            left, up = int(x * SCALE) + dx, int(box_y * SCALE) + dy
            edge = 8
            share = self._share(self.ink, left + edge, up + edge, left + BOX * SCALE - edge, up + BOX * SCALE - edge)
            result[key] = share >= TICKED
            if not known or EMPTY < share < TICKED:
                result["unsure"] = True
        dx, dy = fallback
        for key, (x1, x2) in (("call", CALL), ("name", NAME), ("notes", NOTES)):
            area = (int((x1 + .8) * SCALE) + dx, int((top + .8) * SCALE) + dy, int((x2 - .8) * SCALE) + dx, int((top + ROW - .8) * SCALE) + dy)
            result[key + "_ink"] = self._share(self.written, *area) > WRITTEN
        self._offset = fallback
        return result

    def writing(self, line: int, left: float, right: float):
        """Just what's written between two edges, close around it, or None.
        Goes by the last row() looked at."""
        cv2, np = self.cv2, self.np
        dx, dy = self._offset
        y, x = max(int((TOP + line * ROW + .6) * SCALE) + dy, 0), max(int((left + .8) * SCALE) + dx, 0)
        window = np.s_[y:y + int((ROW - 1) * SCALE), x:int((right - .8) * SCALE) + dx]
        count, _, boxes, _ = cv2.connectedComponentsWithStats(self.written[window].astype(np.uint8), connectivity=8)
        boxes = boxes[1:][boxes[1:, cv2.CC_STAT_AREA] >= 15]     # leaves out specks
        if not len(boxes):
            return None
        x1, y1 = boxes[:, :2].min(0)
        x2, y2 = (boxes[:, :2] + boxes[:, 2:4]).max(0)
        return self.flat[window][max(y1 - 6, 0):y2 + 6, max(x1 - 10, 0):x2 + 10]

    def picture(self, line: int, left: float, right: float) -> str:
        """The part of a row between two edges, from the last row() looked at."""
        dx, dy = self._offset
        top = int((TOP + line * ROW - 1) * SCALE) + dy
        crop = self.flat[max(top, 0):top + (ROW + 2) * SCALE, max(int(left * SCALE) + dx, 0):int(right * SCALE) + dx]
        return _picture(self.cv2, self.cv2.resize(crop, None, fx=.5, fy=.5, interpolation=self.cv2.INTER_AREA))


def read_files(files: list[tuple[str, bytes]]) -> tuple[list[ReadPage], list[dict]]:
    """(pages read, problems). A picture that can't be read doesn't stop the rest."""
    pages, problems = [], []
    with one_at_a_time:
        for filename, data in files:
            try:
                images = load_pages(data)
            except SheetError as e:
                problems.append({"file": filename, "reason": str(e)})
                continue
            for i, image in enumerate(images, 1):
                label = f"{filename}, page {i}" if len(images) > 1 else filename
                if len(pages) >= MAX_PAGES:
                    problems.append({"file": label, "reason": f"was left out: {MAX_PAGES} pages at a time"})
                    continue
                try:
                    pages.append(ReadPage(image))
                except SheetError as e:
                    problems.append({"file": label, "reason": str(e)})
    return pages, problems
