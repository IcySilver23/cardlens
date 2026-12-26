from __future__ import annotations

import io
import math
from typing import Any, Callable

import cv2
import imagehash
import numpy as np
from PIL import Image, ImageOps

CARD_W, CARD_H = 630, 880
CARD_ASPECT = 88.0 / 63.0  # portrait height / width
ART_REGION = (0.075, 0.095, 0.925, 0.585)  # x1, y1, x2, y2 on an upright card

EmbedFn = Callable[[Image.Image], np.ndarray]


# ----------------------------------------------------------------- decoding
def decode_image_bytes(data: bytes) -> np.ndarray:
    """Decode any supported image and apply EXIF orientation. Returns BGR."""
    try:
        pil = Image.open(io.BytesIO(data))
        pil = ImageOps.exif_transpose(pil).convert("RGB")
        arr = cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)
        return arr
    except Exception:
        arr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if arr is None:
            raise ValueError("Unsupported or corrupt image file.")
        return arr


def encode_jpg(img: np.ndarray, quality: int = 92) -> bytes:
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise ValueError("Could not encode image.")
    return buf.tobytes()


def resize_max(img: np.ndarray, max_dim: int) -> tuple[np.ndarray, float]:
    h, w = img.shape[:2]
    scale = min(1.0, max_dim / max(h, w))
    if scale >= 0.999:
        return img, 1.0
    return cv2.resize(img, (int(round(w * scale)), int(round(h * scale))), interpolation=cv2.INTER_AREA), scale


# ---------------------------------------------------------------- detection
def order_points(pts: np.ndarray) -> np.ndarray:
    pts = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).reshape(-1)
    tl = pts[np.argmin(s)]
    br = pts[np.argmax(s)]
    tr = pts[np.argmin(d)]
    bl = pts[np.argmax(d)]
    return np.array([tl, tr, br, bl], dtype=np.float32)


def _quad_side_ratio(q: np.ndarray) -> tuple[float, float]:
    widths = [np.linalg.norm(q[1] - q[0]), np.linalg.norm(q[2] - q[3])]
    heights = [np.linalg.norm(q[3] - q[0]), np.linalg.norm(q[2] - q[1])]
    w = float(np.mean(widths))
    h = float(np.mean(heights))
    if min(w, h) <= 1:
        return 0.0, 0.0
    ratio = max(w, h) / min(w, h)
    quality = float(min(widths) / max(widths) * min(heights) / max(heights)) ** 0.5
    return ratio, quality


def _aspect_score(ratio: float) -> float:
    return float(math.exp(-((math.log(max(ratio, 0.01) / CARD_ASPECT)) ** 2) / (2 * 0.085 ** 2)))


def _find_quads(img: np.ndarray) -> list[dict[str, Any]]:
    """Find card-shaped quadrilaterals using several classical CV passes."""
    small, scale = resize_max(img, 1500)
    h, w = small.shape[:2]
    total = float(w * h)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    den = cv2.bilateralFilter(gray, 7, 55, 55)

    edge_sets: list[np.ndarray] = []
    for lo, hi, k in ((25, 75, 5), (40, 120, 5), (65, 180, 7)):
        edges = cv2.Canny(den, lo, hi)
        edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)), iterations=2)
        edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=1)
        edge_sets.append(edges)

    raw: list[dict[str, Any]] = []
    for edges in edge_sets:
        contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for cnt in contours:
            area = cv2.contourArea(cnt)
            if area < 0.006 * total or area > 0.90 * total:
                continue
            peri = cv2.arcLength(cnt, True)
            if peri <= 0:
                continue
            approx = None
            for eps in (0.02, 0.03, 0.045):
                cand = cv2.approxPolyDP(cnt, eps * peri, True)
                if len(cand) == 4 and cv2.isContourConvex(cand):
                    approx = cand
                    break
            if approx is None:
                continue
            quad = order_points(approx.reshape(4, 2))
            q_area = abs(cv2.contourArea(quad))
            if q_area < 0.006 * total:
                continue
            ratio, side_quality = _quad_side_ratio(quad)
            if not (1.20 <= ratio <= 1.64):
                continue
            hull_area = cv2.contourArea(cv2.convexHull(cnt))
            solidity = area / max(hull_area, 1.0)
            rectangularity = area / max(q_area, 1.0)
            if solidity < 0.80 or rectangularity < 0.78:
                continue
            aspect = _aspect_score(ratio)
            if aspect < 0.35:
                continue
            score = q_area * aspect * (0.55 + 0.45 * side_quality) * min(1.0, rectangularity)
            raw.append({"quad": quad, "area": q_area, "score": score, "ratio": ratio})
    if not raw:
        return []

    # Highest scoring first, then drop nested detections (art boxes, text boxes, duplicate edges).
    raw.sort(key=lambda r: r["score"], reverse=True)
    kept: list[dict[str, Any]] = []
    for cand in raw:
        q = cand["quad"]
        nested = False
        for other in kept:
            o = other["quad"]
            # containment test by point-in-polygon of all four corners
            inside = 0
            for p in q:
                if cv2.pointPolygonTest(o.astype(np.float32), (float(p[0]), float(p[1])), False) >= 0:
                    inside += 1
            if inside >= 4 and cand["area"] < other["area"] * 0.97:
                nested = True
                break
        if nested:
            continue
        # IoU / centre overlap suppression
        duplicate = False
        for other in kept:
            if _quad_iou(q, other["quad"]) > 0.35:
                duplicate = True
                break
        if duplicate:
            continue
        kept.append(cand)
    kept.sort(key=lambda r: (float(r["quad"][:, 1].mean()), float(r["quad"][:, 0].mean())))
    for r in kept:
        r["quad"] = (r["quad"] / scale).astype(np.float32)
    return kept


def _poly_mask(shape: tuple[int, int], quad: np.ndarray) -> np.ndarray:
    mask = np.zeros(shape, np.uint8)
    cv2.fillConvexPoly(mask, np.round(quad).astype(np.int32), 1)
    return mask


def _quad_iou(a: np.ndarray, b: np.ndarray) -> float:
    all_pts = np.vstack([a, b])
    x, y, w, h = cv2.boundingRect(np.round(all_pts).astype(np.int32))
    if w <= 0 or h <= 0:
        return 0.0
    ma = _poly_mask((h, w), a - np.array([x, y], dtype=np.float32))
    mb = _poly_mask((h, w), b - np.array([x, y], dtype=np.float32))
    inter = int(np.count_nonzero(ma & mb))
    if inter == 0:
        return 0.0
    union = int(np.count_nonzero(ma | mb))
    return inter / max(union, 1)


def _dedupe_quads(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort by a card-likeness score and drop overlapping/nested detections."""
    candidates.sort(key=lambda r: r.get("score", r["area"]), reverse=True)
    kept: list[dict[str, Any]] = []
    for cand in candidates:
        q = np.asarray(cand["quad"], dtype=np.float32)
        cand["quad"] = q
        duplicate = False
        for other in kept:
            o = other["quad"]
            if _quad_iou(q, o) > 0.35:
                duplicate = True
                break
            inside = sum(
                1 for p in q
                if cv2.pointPolygonTest(o.astype(np.float32), (float(p[0]), float(p[1])), False) >= 0
            )
            if inside >= 4 and cand["area"] < other["area"] * 0.96:
                duplicate = True
                break
        if not duplicate:
            kept.append(cand)
    kept.sort(key=lambda r: (float(r["quad"][:, 1].mean()), float(r["quad"][:, 0].mean())))
    return kept


def _find_foreground_quads(img: np.ndarray) -> list[dict[str, Any]]:
    """Segment cards from the table/binder background and fit rotated rectangles.

    This catches cards whose soft edges do not form a clean Canny contour, including
    pairs that touch and must be split into two cards.
    """
    small, scale = resize_max(img, 1500)
    h, w = small.shape[:2]
    total = float(w * h)
    lab = cv2.cvtColor(small, cv2.COLOR_BGR2LAB).astype(np.float32)
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    sat = hsv[:, :, 1]
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    bh = max(3, int(h * 0.06))
    bw = max(3, int(w * 0.06))
    border = np.zeros((h, w), dtype=bool)
    border[:bh, :] = True
    border[-bh:, :] = True
    border[:, :bw] = True
    border[:, -bw:] = True
    bg = np.median(lab[border], axis=0)
    dist = np.sqrt(np.sum((lab - bg) ** 2, axis=2))
    dist8 = np.clip(dist, 0, 255).astype(np.uint8)
    dist_thr, _ = cv2.threshold(dist8, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    dist_thr = int(np.clip(dist_thr, 24, 95))

    gray8 = (gray > 0).astype(np.uint8) * 255
    _, gray_otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

    masks: list[np.ndarray] = [
        (sat > 48).astype(np.uint8) * 255,
        (((gray_otsu > 0) | (sat > 45)).astype(np.uint8)) * 255,
        ((dist > dist_thr).astype(np.uint8)) * 255,
    ]

    raw: list[dict[str, Any]] = []

    def add_quad(q: np.ndarray, area_est: float, quality: float = 1.0, relaxed: bool = False) -> None:
        q = order_points(q.astype(np.float32))
        q_area = abs(cv2.contourArea(q))
        if q_area < 0.006 * total or q_area > 0.25 * total:
            return
        ratio, side_quality = _quad_side_ratio(q)
        lo, hi = (1.07, 1.95) if relaxed else (1.16, 1.68)
        if not (lo <= ratio <= hi):
            return
        aspect = _aspect_score(ratio)
        if aspect < (0.11 if relaxed else 0.35):
            return
        raw.append({
            "quad": q, "area": q_area, "ratio": ratio,
            "score": q_area * aspect * (0.6 + 0.4 * side_quality) * quality,
        })

    for mask in masks:
        m = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5)), iterations=1)
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8), iterations=1)
        contours, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for cnt in contours:
            area = cv2.contourArea(cnt)
            if area < 0.006 * total or area > 0.27 * total:
                continue
            rect = cv2.minAreaRect(cnt)
            (cx, cy), (rw, rh), _ = rect
            if min(rw, rh) < 10:
                continue
            ratio = max(rw, rh) / min(rw, rh)
            fill = area / max(rw * rh, 1.0)
            if fill < 0.72:
                continue
            box = order_points(cv2.boxPoints(rect))
            if 1.12 <= ratio <= 1.72:
                add_quad(box, area, quality=0.97)
            elif 2.05 <= ratio <= 3.05 and fill >= 0.80:
                # Two touching cards in one blob: split through the middle along the long axis.
                qw = float(np.mean([np.linalg.norm(box[1] - box[0]), np.linalg.norm(box[2] - box[3])]))
                qh = float(np.mean([np.linalg.norm(box[3] - box[0]), np.linalg.norm(box[2] - box[1])]))
                if qh > qw:
                    lm = (box[0] + box[3]) / 2.0
                    rm = (box[1] + box[2]) / 2.0
                    halves = [np.array([box[0], box[1], rm, lm]), np.array([lm, rm, box[2], box[3]])]
                else:
                    tm = (box[0] + box[1]) / 2.0
                    bm = (box[3] + box[2]) / 2.0
                    halves = [np.array([box[0], tm, bm, box[3]]), np.array([tm, box[1], box[2], bm])]
                for half in halves:
                    add_quad(half, area / 2.0, quality=0.82, relaxed=True)
            elif 3.1 <= ratio <= 4.5 and fill >= 0.82:
                # Three touching cards in a row/column. Split evenly along the long axis.
                qw = float(np.mean([np.linalg.norm(box[1] - box[0]), np.linalg.norm(box[2] - box[3])]))
                qh = float(np.mean([np.linalg.norm(box[3] - box[0]), np.linalg.norm(box[2] - box[1])]))
                for a, b in ((0.0, 1 / 3), (1 / 3, 2 / 3), (2 / 3, 1.0)):
                    if qh > qw:
                        p1 = box[0] + (box[3] - box[0]) * a
                        p2 = box[1] + (box[2] - box[1]) * a
                        p3 = box[1] + (box[2] - box[1]) * b
                        p4 = box[0] + (box[3] - box[0]) * b
                    else:
                        p1 = box[0] + (box[1] - box[0]) * a
                        p2 = box[0] + (box[1] - box[0]) * b
                        p3 = box[3] + (box[2] - box[3]) * b
                        p4 = box[3] + (box[2] - box[3]) * a
                    add_quad(np.array([p1, p2, p3, p4]), area / 3.0, quality=0.74, relaxed=True)

    kept = _dedupe_quads(raw)
    for r in kept:
        r["quad"] = (r["quad"] / scale).astype(np.float32)
    return kept


def _find_all_quads(img: np.ndarray) -> list[dict[str, Any]]:
    cands: list[dict[str, Any]] = []
    for r in _find_quads(img):
        r["score"] = r["area"] * _aspect_score(float(r["ratio"])) * 1.05
        cands.append(r)
    for r in _find_foreground_quads(img):
        cands.append(r)
    if not cands:
        return []
    kept = _dedupe_quads(cands)
    return kept


def _find_tiled_quads(img: np.ndarray) -> list[dict[str, Any]]:
    """Second chance for photos with several cards when full-frame contours fail.

    The image is split into overlapping grids. Only quads that lie inside one tile
    (not sliced by a tile edge) are kept, so a single large card does not turn into
    several partial detections.
    """
    h, w = img.shape[:2]
    if min(h, w) < 480:
        return []
    for cols, rows in ((2, 2), (1, 2), (2, 1), (1, 3), (3, 1)):
        found: list[dict[str, Any]] = []
        for r in range(rows):
            for c in range(cols):
                x0, x1 = int(round(c * w / cols)), int(round((c + 1) * w / cols))
                y0, y1 = int(round(r * h / rows)), int(round((r + 1) * h / rows))
                tx0, tx1 = max(0, x0 - int(0.05 * w / cols)), min(w, x1 + int(0.05 * w / cols))
                ty0, ty1 = max(0, y0 - int(0.05 * h / rows)), min(h, y1 + int(0.05 * h / rows))
                tile = img[ty0:ty1, tx0:tx1]
                if min(tile.shape[:2]) < 200:
                    continue
                raw = _find_quads(tile) + _find_foreground_quads(tile)
                for q in raw:
                    quad = np.asarray(q["quad"], dtype=np.float32).copy()
                    quad[:, 0] += tx0
                    quad[:, 1] += ty0
                    cx, cy = float(quad[:, 0].mean()), float(quad[:, 1].mean())
                    xs, ys = quad[:, 0], quad[:, 1]
                    if not (x0 <= cx <= x1 and y0 <= cy <= y1):
                        continue
                    if xs.min() < x0 - 0.01 * w or xs.max() > x1 + 0.01 * w or ys.min() < y0 - 0.01 * h or ys.max() > y1 + 0.01 * h:
                        continue
                    q_area = abs(cv2.contourArea(quad))
                    if q_area < 0.018 * w * h:
                        continue
                    found.append({"quad": quad, "area": q_area, "score": float(q.get("score", q_area)), "ratio": q.get("ratio", 1.4), "method": "tiled_contour"})
        kept = _dedupe_quads(found)
        if len(kept) >= 2:
            return kept[:60]
    return []


def detect_card_regions(img: np.ndarray) -> list[dict[str, Any]]:
    """Return detected card quadrilaterals, or an honest fallback region."""
    h, w = img.shape[:2]
    quads = _find_all_quads(img)
    regions: list[dict[str, Any]] = []
    for q in quads[:70]:
        x, y, bw, bh = cv2.boundingRect(np.round(q["quad"]).astype(np.int32))
        regions.append(
            {
                "quad": q["quad"].astype(np.float32),
                "bbox": (int(x), int(y), int(bw), int(bh)),
                "method": q.get("method", "contour"),
                "kind": "card",
                "partial": bool(x <= 2 or y <= 2 or x + bw >= w - 2 or y + bh >= h - 2),
            }
        )
    if regions:
        return regions
    # No full-frame contour: try an overlapping tile grid for photos of several cards.
    tiled = _find_tiled_quads(img)
    if tiled:
        for q in tiled[:70]:
            x, y, bw, bh = cv2.boundingRect(np.round(q["quad"]).astype(np.int32))
            regions.append(
                {
                    "quad": q["quad"].astype(np.float32),
                    "bbox": (int(x), int(y), int(bw), int(bh)),
                    "method": "tiled_contour", "kind": "card",
                    "partial": bool(x <= 2 or y <= 2 or x + bw >= w - 2 or y + bh >= h - 2),
                }
            )
        return regions
    # Fallback: a single card-like image (e.g. a screenshot of one card).
    aspect = max(h / max(w, 1), w / max(h, 1))
    if 1.18 <= aspect <= 1.68:
        quad = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
        return [
            {
                "quad": quad,
                "bbox": (0, 0, w, h),
                "method": "single_card_fallback",
                "kind": "card",
                "partial": False,
            }
        ]
    # A scene (pile, blurry overview, screenshot) that local CV cannot split. It is kept
    # as an unidentified item so the user sees exactly what was not analyzed.
    quad = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
    return [
        {
            "quad": quad,
            "bbox": (0, 0, w, h),
            "method": "scene_fallback",
            "kind": "scene",
            "partial": True,
        }
    ]


def warp_card(img: np.ndarray, quad: np.ndarray) -> tuple[np.ndarray, bool]:
    """Perspective-correct a card into a portrait crop. Returns (crop, was_landscape)."""
    src = order_points(quad).astype(np.float32)
    w_top = np.linalg.norm(src[1] - src[0])
    w_bot = np.linalg.norm(src[2] - src[3])
    h_left = np.linalg.norm(src[3] - src[0])
    h_right = np.linalg.norm(src[2] - src[1])
    src_w = max(w_top, w_bot, 4.0)
    src_h = max(h_left, h_right, 4.0)
    landscape = src_w > src_h
    dst = np.array([[0, 0], [CARD_W - 1, 0], [CARD_W - 1, CARD_H - 1], [0, CARD_H - 1]], dtype=np.float32)
    m = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(img, m, (CARD_W, CARD_H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    if landscape:
        warped = cv2.rotate(warped, cv2.ROTATE_90_CLOCKWISE)
    return warped, landscape


def source_crop_resolution(quad: np.ndarray, shape: tuple[int, int]) -> tuple[int, int]:
    """Approximate the source resolution of a card before warping."""
    q = order_points(quad)
    w = min(shape[1], cv2.boundingRect(np.round(q).astype(np.int32))[2])
    h = min(shape[0], cv2.boundingRect(np.round(q).astype(np.int32))[3])
    return int(w), int(h)


# ---------------------------------------------------------------- quality
def assess_quality(crop_bgr: np.ndarray, source_res: tuple[int, int] | None = None) -> dict[str, Any]:
    img = ensure_card_size(crop_bgr)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    total = float(v.size)
    glare = float(np.count_nonzero((v >= 247) & (s <= 32)) / total)
    shadow = float(np.count_nonzero(v <= 42) / total)
    brightness = float(gray.mean() / 255.0)
    # White speckling on coloured card borders is a useful wear hint, not proof.
    border = np.zeros_like(gray, dtype=bool)
    bw = max(4, int(img.shape[1] * 0.05))
    bh = max(4, int(img.shape[0] * 0.045))
    border[:bh, :] = True
    border[-bh:, :] = True
    border[:, :bw] = True
    border[:, -bw:] = True
    inner = np.zeros_like(border)
    inner[bh * 2 : -bh * 2, bw * 2 : -bw * 2] = True
    border &= ~inner
    edge_whitening = float(np.count_nonzero(((v >= 200) & (s <= 55)) & border) / max(np.count_nonzero(border), 1))
    low_res = False
    if source_res:
        sw, sh = source_res
        low_res = max(sw, sh) < 150
    # Resolution of the upright crop matters for very small cards in wide binder shots.
    flags: list[str] = []
    if lap_var < 35:
        flags.append("blurry")
    elif lap_var < 85:
        flags.append("soft_focus")
    if glare > 0.035:
        flags.append("glare")
    if glare > 0.16:
        flags.append("strong_glare")
    if shadow > 0.26:
        flags.append("shadow")
    if brightness < 0.26:
        flags.append("too_dark")
    if brightness > 0.86:
        flags.append("overexposed")
    if low_res:
        flags.append("low_resolution")
    blur_label = "blurry" if lap_var < 35 else ("soft" if lap_var < 85 else "sharp")
    return {
        "blur_score": round(lap_var, 1),
        "blur_label": blur_label,
        "sharpness": round(min(1.0, lap_var / 480.0), 3),
        "glare_fraction": round(glare, 4),
        "shadow_fraction": round(shadow, 4),
        "brightness": round(brightness, 3),
        "edge_whitening": round(edge_whitening, 4),
        "low_resolution": low_res,
        "flags": flags,
    }


# --------------------------------------------------------------- enhance
def ensure_card_size(img: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    if (w, h) == (CARD_W, CARD_H):
        return img
    return cv2.resize(img, (CARD_W, CARD_H), interpolation=cv2.INTER_CUBIC)


def enhance_card(crop_bgr: np.ndarray) -> np.ndarray:
    """Non-destructive enhanced copy for OCR and viewing. The original crop is kept."""
    img = ensure_card_size(crop_bgr)
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8)).apply(l)
    out = cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)
    blur = cv2.GaussianBlur(out, (0, 0), 1.15)
    out = cv2.addWeighted(out, 1.38, blur, -0.38, 0)
    return out


def ocr_prep(crop_bgr: np.ndarray) -> np.ndarray:
    """Extra OCR-oriented version used only when the first OCR pass is weak."""
    img = ensure_card_size(crop_bgr)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    gray = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8)).apply(gray)
    gray = cv2.bilateralFilter(gray, 5, 45, 45)
    bigger = cv2.resize(gray, None, fx=1.25, fy=1.25, interpolation=cv2.INTER_CUBIC)
    return cv2.cvtColor(bigger, cv2.COLOR_GRAY2BGR)


# ---------------------------------------------------------------- features
def _phash_bgr(img: np.ndarray, hash_size: int = 8) -> str:
    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    return str(imagehash.phash(Image.fromarray(rgb), hash_size=hash_size))


def phash_similarity(a: str, b: str) -> float:
    try:
        ha = imagehash.hex_to_hash(str(a))
        hb = imagehash.hex_to_hash(str(b))
        nbits = len(ha.hash.flatten())
        return float(max(0.0, 1.0 - (ha - hb) / max(nbits, 1)))
    except Exception:
        return 0.0


def artwork_crop(img: np.ndarray) -> np.ndarray:
    x1, y1, x2, y2 = ART_REGION
    h, w = img.shape[:2]
    return img[int(h * y1) : int(h * y2), int(w * x1) : int(w * x2)]


def _hist_vector(img: np.ndarray) -> list[float]:
    small = cv2.resize(img, (160, 220), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    parts = []
    for ch in range(3):
        hist = cv2.calcHist([hsv], [ch], None, [16], [0, 180 if ch == 0 else 256]).flatten()
        s = float(hist.sum())
        parts.extend((hist / s if s > 0 else hist).astype(float).tolist())
    return parts


def hist_similarity(a: list[float], b: list[float]) -> float:
    try:
        aa = np.asarray(a, dtype=np.float32)
        bb = np.asarray(b, dtype=np.float32)
        if aa.size == 0 or aa.size != bb.size:
            return 0.0
        return float(np.minimum(aa, bb).sum() / max(min(aa.sum(), bb.sum()), 1e-6))
    except Exception:
        return 0.0


def extract_features(crop_bgr: np.ndarray, embed_fn: EmbedFn | None = None) -> dict[str, Any]:
    img = ensure_card_size(crop_bgr)
    art = artwork_crop(img)
    emb = None
    if embed_fn is not None:
        try:
            pil = Image.fromarray(cv2.cvtColor(art, cv2.COLOR_BGR2RGB))
            vec = np.asarray(embed_fn(pil), dtype=np.float32)
            norm = float(np.linalg.norm(vec))
            if norm > 0:
                emb = vec / norm
        except Exception:
            emb = None
    return {
        "phash": _phash_bgr(img),
        "art_phash": _phash_bgr(art),
        "hist": _hist_vector(img),
        "embed": emb,
    }


def features_to_json(f: dict[str, Any]) -> dict[str, Any]:
    return {
        "phash": f.get("phash", ""),
        "art_phash": f.get("art_phash", ""),
        "hist": [round(float(x), 6) for x in (f.get("hist") or [])],
        "embed": [round(float(x), 6) for x in f["embed"]] if f.get("embed") is not None else None,
    }


def features_from_json(j: dict[str, Any] | None) -> dict[str, Any] | None:
    if not j:
        return None
    emb = j.get("embed")
    return {
        "phash": j.get("phash", ""),
        "art_phash": j.get("art_phash", ""),
        "hist": j.get("hist") or [],
        "embed": np.asarray(emb, dtype=np.float32) if emb else None,
    }


def embedding_cosine(a: dict[str, Any] | None, b: dict[str, Any] | None) -> float | None:
    if not a or not b:
        return None
    ea, eb = a.get("embed"), b.get("embed")
    if ea is None or eb is None:
        return None
    va, vb = np.asarray(ea, dtype=np.float32), np.asarray(eb, dtype=np.float32)
    if va.shape != vb.shape or va.size == 0:
        return None
    na, nb = float(np.linalg.norm(va)), float(np.linalg.norm(vb))
    if na <= 0 or nb <= 0:
        return None
    return float(np.dot(va, vb) / (na * nb))


def calibrate_clip(cos: float) -> float:
    """Map CLIP artwork cosine to 0..1. Different Pokemon artwork often scores ~0.75-0.86."""
    return float(np.clip((cos - 0.80) / 0.16, 0.0, 1.0))


def visual_similarity(q: dict[str, Any] | None, r: dict[str, Any] | None) -> dict[str, Any]:
    """Compare query crop features with a reference scan."""
    if not q or not r:
        return {"available": False, "visual": 0.0, "phash": 0.0, "artwork_phash": 0.0, "colour": 0.0, "embedding": None}
    full = phash_similarity(q.get("phash", ""), r.get("phash", ""))
    art = phash_similarity(q.get("art_phash", ""), r.get("art_phash", ""))
    ph = 0.50 * full + 0.50 * art
    col = hist_similarity(q.get("hist") or [], r.get("hist") or [])
    cos = embedding_cosine(q, r)
    if cos is not None:
        emb01 = calibrate_clip(cos)
        visual = 0.34 * ph + 0.12 * col + 0.54 * emb01
    else:
        emb01 = None
        visual = 0.72 * ph + 0.28 * col
    return {
        "available": True,
        "visual": round(float(np.clip(visual, 0, 1)), 4),
        "phash": round(full, 4),
        "artwork_phash": round(art, 4),
        "colour": round(col, 4),
        "embedding": round(emb01, 4) if emb01 is not None else None,
        "embedding_cosine": round(cos, 4) if cos is not None else None,
    }


def duplicate_similarity(a: dict[str, Any] | None, b: dict[str, Any] | None) -> dict[str, Any]:
    """Similarity between two crops, used only to deduplicate across different photos."""
    if not a or not b:
        return {"score": 0.0, "phash": 0.0, "embedding": None}
    full = phash_similarity(a.get("phash", ""), b.get("phash", ""))
    art = phash_similarity(a.get("art_phash", ""), b.get("art_phash", ""))
    ph = 0.45 * full + 0.55 * art
    col = hist_similarity(a.get("hist") or [], b.get("hist") or [])
    cos = embedding_cosine(a, b)
    if cos is not None:
        emb01 = calibrate_clip(cos)
        score = 0.50 * ph + 0.35 * emb01 + 0.15 * col
    else:
        emb01 = None
        score = 0.78 * ph + 0.22 * col
    return {"score": float(score), "phash": float(ph), "embedding": emb01, "cosine": cos}


# --------------------------------------------------------------- annotation
def annotate_photo(img: np.ndarray, regions: list[dict[str, Any]]) -> np.ndarray:
    out = img.copy()
    h, w = out.shape[:2]
    thick = max(2, int(round(max(h, w) / 520)))
    font_scale = max(0.55, min(1.6, max(h, w) / 1500))
    for reg in regions:
        status = reg.get("status", "unidentified")  # identified | review | unidentified | scene
        color = {
            "identified": (80, 220, 120),
            "review": (40, 190, 255),
            "unidentified": (70, 90, 255),
            "scene": (190, 100, 255),
            "sealed": (60, 205, 255),
        }.get(status, (70, 90, 255))
        quad = order_points(reg["quad"]).astype(np.int32)
        cv2.polylines(out, [quad.reshape(-1, 1, 2)], True, color, thick, cv2.LINE_AA)
        label = reg.get("label", "?")
        x, y = int(quad[0][0]), int(quad[0][1])
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, font_scale, thick)
        x0 = max(0, min(w - tw - 14, x))
        y0 = max(th + 10, y)
        cv2.rectangle(out, (x0, y0 - th - 10), (x0 + tw + 14, y0 + 2), color, -1)
        cv2.putText(out, label, (x0 + 7, y0 - 5), cv2.FONT_HERSHEY_SIMPLEX, font_scale, (10, 14, 20), max(1, thick - 1), cv2.LINE_AA)
    return out
