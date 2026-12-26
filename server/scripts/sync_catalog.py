"""Download or refresh the compact Pokemon card catalog and warm local models.

Run from the project root:
    .venv/Scripts/python.exe server/scripts/sync_catalog.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

from app.catalog import Catalog  # noqa: E402
from app.matcher import ImageMatcher  # noqa: E402
from app.ocr import get_ocr  # noqa: E402


def main() -> int:
    catalog = Catalog()
    t = time.time()
    result = catalog.sync_catalog(force=True)
    print(f"Catalog: {result} ({time.time() - t:.1f}s)")
    if not result.get("ok"):
        return 1
    print("Known distinct names:", len(catalog.known_names()))
    print("OCR available:", get_ocr().available)
    matcher = ImageMatcher(catalog)
    print("CLIP embeddings available:", matcher.embeddings_available)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
