"""Build synthetic 'Facebook Marketplace style' demo photos from public TCGdex scans.

The photos intentionally include blur, glare, shadows, rotation, perspective, an
upside-down card, and repeated cards across two shots. Run from the project root:
    .venv/Scripts/python.exe server/scripts/build_demo.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

from app.catalog import Catalog, card_image_url  # noqa: E402
from app.imaging import CARD_H, CARD_W, decode_image_bytes  # noqa: E402

OUT = ROOT / "server" / "demo_assets"
OUT.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(151)

PHOTO_1 = ["base1-2", "base1-10", "base1-58", "sv03.5-006", "sv03.5-151", "swsh4-25"]
PHOTO_2 = ["sv03.5-199", "sv03.5-198", "base1-2", "sv03.5-006"]


def load_card(catalog: Catalog, cid: str) -> np.ndarray:
    row = catalog.get_compact(cid)
    if not row:
        raise RuntimeError(f"Missing card {cid}")
    raw = catalog.reference_image(cid, row["image_base"])
    if not raw:
        raise RuntimeError(f"Could not download reference for {cid}")
    img = decode_image_bytes(raw)
    return cv2.resize(img, (CARD_W, CARD_H), interpolation=cv2.INTER_AREA)


def place_card(canvas: np.ndarray, card: np.ndarray, center: tuple[float, float], width: float, angle: float, upside_down: bool = False) -> None:
    if upside_down:
        card = cv2.rotate(card, cv2.ROTATE_180)
    ch, cw = card.shape[:2]
    height = width * ch / cw
    cx, cy = center
    rect = np.array([[-width / 2, -height / 2], [width / 2, -height / 2], [width / 2, height / 2], [-width / 2, height / 2]], dtype=np.float32)
    a = np.deg2rad(angle)
    rot = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]], dtype=np.float32)
    dst = rect @ rot.T + np.array([cx, cy], dtype=np.float32)
    src = np.array([[0, 0], [cw - 1, 0], [cw - 1, ch - 1], [0, ch - 1]], dtype=np.float32)
    h, w = canvas.shape[:2]
    matrix = cv2.getPerspectiveTransform(src, dst.astype(np.float32))
    warped = cv2.warpPerspective(card, matrix, (w, h), flags=cv2.INTER_AREA, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))
    mask = cv2.warpPerspective(np.full((ch, cw), 255, np.uint8), matrix, (w, h), flags=cv2.INTER_LINEAR)
    # Soft drop shadow.
    shadow = cv2.GaussianBlur(mask, (0, 0), 14)
    shadow = cv2.warpAffine(shadow, np.float32([[1, 0, 10], [0, 1, 12]]), (w, h))
    canvas[:] = (canvas.astype(np.float32) * (1.0 - 0.55 * (shadow.astype(np.float32) / 255.0)[..., None])).astype(np.uint8)
    a = (mask.astype(np.float32) / 255.0)[..., None]
    canvas[:] = (canvas.astype(np.float32) * (1 - a) + warped.astype(np.float32) * a).astype(np.uint8)


def add_glare(img: np.ndarray, center: tuple[int, int], radius: tuple[int, int], strength: float = 0.40) -> None:
    overlay = np.zeros_like(img, dtype=np.float32)
    cv2.ellipse(overlay, center, radius, 25, 0, 360, (255, 255, 255), -1, cv2.LINE_AA)
    overlay = cv2.GaussianBlur(overlay, (0, 0), 35) / 255.0
    img[:] = np.clip(img.astype(np.float32) + overlay * 255.0 * strength, 0, 255).astype(np.uint8)


def global_perspective(img: np.ndarray, offsets: list[tuple[int, int]]) -> np.ndarray:
    h, w = img.shape[:2]
    src = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
    dst = np.float32([[0 + offsets[0][0], 0 + offsets[0][1]], [w - 1 + offsets[1][0], 0 + offsets[1][1]], [w - 1 + offsets[2][0], h - 1 + offsets[2][1]], [0 + offsets[3][0], h - 1 + offsets[3][1]]])
    m = cv2.getPerspectiveTransform(src, dst)
    return cv2.warpPerspective(img, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def finish_photo(img: np.ndarray, *, blur_sigma: float, glare: tuple[tuple[int, int], tuple[int, int], float] | None, quality: int, warm: bool = False) -> np.ndarray:
    h, w = img.shape[:2]
    # Uneven indoor lighting.
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    light = 1.10 - 0.24 * (xx / w) - 0.16 * (yy / h) + 0.05 * np.sin(xx / 180.0)
    img = np.clip(img.astype(np.float32) * light[..., None], 0, 255)
    if warm:
        img[..., 0] *= 0.93
        img[..., 2] *= 1.07
    img = np.clip(img, 0, 255).astype(np.uint8)
    if glare:
        center, radius, strength = glare
        add_glare(img, center, radius, strength)
    if blur_sigma > 0:
        img = cv2.GaussianBlur(img, (0, 0), blur_sigma)
    noise = rng.normal(0, 3.0, img.shape).astype(np.float32)
    img = np.clip(img.astype(np.float32) + noise, 0, 255).astype(np.uint8)
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise RuntimeError("JPEG encode failed")
    return cv2.imdecode(buf, cv2.IMREAD_COLOR)


def build_photo1(cards: dict[str, np.ndarray]) -> np.ndarray:
    w, h = 1500, 1280
    base = np.full((h, w, 3), (38, 34, 31), dtype=np.uint8)
    # Felt-like noise and subtle binder page lines.
    base = np.clip(base.astype(np.float32) + rng.normal(0, 6, (h, w, 1)), 0, 255).astype(np.uint8)
    for x in (55, 525, 995):
        cv2.rectangle(base, (x - 18, 95), (x + 458, 1140), (52, 47, 43), -1, cv2.LINE_AA)
    centers = [(255, 370), (750, 370), (1245, 370), (255, 880), (750, 880), (1245, 880)]
    angles = [-2.2, 1.4, -1.0, 0.8, -1.8, 0.0]
    for i, cid in enumerate(PHOTO_1):
        upside = cid == "swsh4-25"  # one card placed upside-down
        place_card(base, cards[cid], centers[i], 365, angles[i], upside_down=upside)
    img = global_perspective(base, [(28, 22), (-22, 36), (-34, -18), (18, -26)])
    img = finish_photo(img, blur_sigma=0.85, glare=((265, 300), (95, 52), 0.55), quality=80, warm=True)
    return img


def build_photo2(cards: dict[str, np.ndarray]) -> np.ndarray:
    w, h = 1480, 1300
    base = np.zeros((h, w, 3), dtype=np.uint8)
    base[:] = (112, 122, 128)
    # Wood-grain style table with soft shadows.
    for y in range(0, h, 46):
        cv2.line(base, (0, y + int(12 * np.sin(y / 90.0))), (w, y + int(16 * np.sin(y / 70.0))), (92, 102, 108), 2, cv2.LINE_AA)
    base = np.clip(base.astype(np.float32) + rng.normal(0, 5, (h, w, 1)), 0, 255).astype(np.uint8)
    centers = [(390, 360), (1090, 350), (400, 930), (1080, 925)]
    angles = [-5.0, 3.5, 2.2, -3.0]
    for i, cid in enumerate(PHOTO_2):
        place_card(base, cards[cid], centers[i], 430, angles[i])
    img = global_perspective(base, [(-24, 16), (34, 8), (20, -24), (-14, -18)])
    img = finish_photo(img, blur_sigma=0.6, glare=((1040, 250), (130, 65), 0.33), quality=78, warm=False)
    return img


def main() -> int:
    catalog = Catalog()
    ids = sorted(set(PHOTO_1 + PHOTO_2))
    cards = {cid: load_card(catalog, cid) for cid in ids}
    p1 = build_photo1(cards)
    p2 = build_photo2(cards)
    cv2.imwrite(str(OUT / "demo_1.jpg"), p1, [int(cv2.IMWRITE_JPEG_QUALITY), 86])
    cv2.imwrite(str(OUT / "demo_2.jpg"), p2, [int(cv2.IMWRITE_JPEG_QUALITY), 86])
    manifest = {
        "title": "Pokémon binder lot — vintage holos + 151 hits",
        "listing_url": "https://www.facebook.com/marketplace/item/demo",
        "listing_price": 350.0,
        "shipping_cost": 15.0,
        "photos": ["demo_1.jpg", "demo_2.jpg"],
        "cards_photo_1": PHOTO_1,
        "cards_photo_2": PHOTO_2,
        "note": "Synthetic listing photos built from public TCGdex reference scans. For testing and demo only.",
    }
    (OUT / "demo_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("Wrote", OUT / "demo_1.jpg", p1.shape)
    print("Wrote", OUT / "demo_2.jpg", p2.shape)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
