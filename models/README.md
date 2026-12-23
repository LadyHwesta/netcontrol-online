# Text recognizer for paper rosters

`PP-OCRv6_rec_small.onnx` reads the handwriting on a scanned roster
(`handwriting.py`). It runs on this server; pictures aren't sent anywhere.

- PP-OCRv6 small text recognition model, copyright PaddlePaddle Authors (Baidu),
  in the ONNX form distributed by RapidOCR 3.10.1. Not changed.
- Apache License 2.0, see `LICENSE` in this folder.
- SHA-256: `6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884`
- `PP-OCRv6_rec_small.txt` is the list of characters it knows, taken from the
  model file, in order.
