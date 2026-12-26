from __future__ import annotations

import logging
import re
import threading
from typing import Any

import cv2
import numpy as np

from .imaging import CARD_H, CARD_W, enhance_card, ensure_card_size, ocr_prep

log = logging.getLogger("cardlens.ocr")

_TOP_WORDS = (
    "hp", "basic", "stage", "evolves", "trainer", "supporter", "item", "stadium",
    "tool", "energy", "ability", "pokemon", "pokémon", "ex", "vmax", "vstar", "gx",
)
_STRONG_TOP_WORDS = ("basic", "stage", "evolves", "trainer", "supporter", "stadium")
_BOTTOM_WORDS = (
    "weakness", "resistance", "retreat", "illus", "illustrator", "flavor", "pokedex",
    "height", "weight", "no.", "lv.",
)


def _load_engine():
    logging.getLogger("RapidOCR").setLevel(logging.ERROR)
    try:
        from rapidocr import RapidOCR

        return RapidOCR()
    except Exception as exc:  # pragma: no cover - depends on local install
        log.warning("RapidOCR unavailable: %s", exc)
        return None


class OcrEngine:
    def __init__(self) -> None:
        self._engine = None
        self._lock = threading.Lock()
        self._available: bool | None = None

    @property
    def available(self) -> bool:
        if self._available is None:
            with self._lock:
                if self._engine is None:
                    self._engine = _load_engine()
                self._available = self._engine is not None
        return bool(self._available)

    def _engine_get(self):
        if self._engine is None:
            with self._lock:
                if self._engine is None:
                    self._engine = _load_engine()
                    self._available = self._engine is not None
        return self._engine

    def raw(self, image: np.ndarray) -> list[dict[str, Any]]:
        """Run OCR and return tokens in 0..1 coordinates."""
        engine = self._engine_get()
        if engine is None or image is None or image.size == 0:
            return []
        h, w = image.shape[:2]
        try:
            with self._lock:
                res = engine(image)
        except Exception as exc:
            log.warning("OCR failed: %s", exc)
            return []
        if res is None:
            return []
        txts = getattr(res, "txts", None)
        boxes = getattr(res, "boxes", None)
        scores = getattr(res, "scores", None)
        if txts is None or boxes is None:
            return []
        out: list[dict[str, Any]] = []
        try:
            for box, text, score in zip(boxes, txts, scores if scores is not None else [0.5] * len(txts)):
                txt = str(text or "").strip()
                if not txt:
                    continue
                pts = np.asarray(box, dtype=np.float32).reshape(-1, 2)
                x1 = float(np.clip(pts[:, 0].min() / w, 0, 1))
                x2 = float(np.clip(pts[:, 0].max() / w, 0, 1))
                y1 = float(np.clip(pts[:, 1].min() / h, 0, 1))
                y2 = float(np.clip(pts[:, 1].max() / h, 0, 1))
                out.append(
                    {
                        "text": txt,
                        "score": round(float(score), 4),
                        "x1": round(x1, 4),
                        "y1": round(y1, 4),
                        "x2": round(x2, 4),
                        "y2": round(y2, 4),
                        "cy": round((y1 + y2) / 2, 4),
                    }
                )
        except Exception as exc:
            log.warning("OCR result parse failed: %s", exc)
            return []
        out.sort(key=lambda t: (t["cy"], t["x1"]))
        return out

    # ----------------------------------------------------------- orientation
    @staticmethod
    def _strong_top(txt: str) -> bool:
        return bool(
            re.search(r"\d{1,3}\s*hp\b", txt)
            or re.search(r"\bstage\s*\d", txt)
            or any(re.search(rf"\b{re.escape(w)}\b", txt) for w in _STRONG_TOP_WORDS)
        )

    @staticmethod
    def orientation_evidence(tokens: list[dict[str, Any]]) -> tuple[float, float]:
        """Return (upright evidence, upside-down evidence) from text positions.

        RapidOCR's line classifier reads upside-down text correctly, so the words stay
        readable but their positions flip. We therefore compare top markers (HP, Stage,
        Evolves) and bottom markers (Weakness, Illus, copyright) in mirrored regions.
        """
        top_at_top = top_at_bottom = bottom_at_top = bottom_at_bottom = 0.0
        for t in tokens:
            txt = t["text"].lower()
            cy = float(t["cy"])
            conf = max(0.15, float(t["score"]))
            is_top = bool(re.search(r"\d{1,3}\s*hp\b", txt) or any(re.search(rf"\b{re.escape(w)}\b", txt) for w in _TOP_WORDS))
            is_bottom = any(w in txt for w in _BOTTOM_WORDS) or "©" in txt or "\u00a9" in txt
            if is_top and not is_bottom:
                if cy < 0.34:
                    top_at_top += conf
                elif cy > 0.70 and len(txt) <= 24 and OcrEngine._strong_top(txt):
                    # Ignore body words like "energy" or the bottom "Pokemon ex rule" box.
                    top_at_bottom += conf
            if is_bottom and not is_top:
                if cy > 0.68:
                    bottom_at_bottom += conf
                elif cy < 0.30:
                    bottom_at_top += conf
        upright = top_at_top + bottom_at_bottom
        upside = top_at_bottom + bottom_at_top
        return upright, upside

    @classmethod
    def orientation_score(cls, tokens: list[dict[str, Any]]) -> float:
        upright, upside = cls.orientation_evidence(tokens)
        return upright - upside

    @classmethod
    def header_score(cls, tokens: list[dict[str, Any]]) -> float:
        """How much the text layout looks like an upright card header.

        A readable Stage/Basic/Evolves/HP line at the top and Weakness/Illus at the
        bottom is strong evidence. Blurry OCR sometimes returns only random words in
        one orientation and a clear header in the other, so this breaks that tie.
        """
        score = 0.0
        for t in tokens:
            txt = str(t.get("text") or "").lower()
            cy = float(t.get("cy", 0.5))
            conf = max(0.15, float(t.get("score", 0.5)))
            top_hit = bool(
                re.search(r"\d{1,3}\s*hp\b", txt)
                or re.search(r"\bstage\s*\d", txt)
                or any(re.search(rf"\b{re.escape(w)}\b", txt) for w in _TOP_WORDS)
            )
            strong_top = cls._strong_top(txt)
            bottom_hit = any(w in txt for w in _BOTTOM_WORDS) or "©" in txt or "\u00a9" in txt
            if top_hit and not bottom_hit:
                if cy < 0.32:
                    score += 2.2 * conf
                elif cy > 0.68 and len(txt) <= 24 and strong_top:
                    score -= 1.8 * conf
            if bottom_hit and not top_hit:
                if cy > 0.68:
                    score += 0.8 * conf
                elif cy < 0.32:
                    score -= 0.9 * conf
            if cy < 0.25 and not bottom_hit and any(ch.isalpha() for ch in txt) and conf > 0.5:
                score += 0.22 * conf
        return score

    @classmethod
    def looks_upside_down(cls, tokens: list[dict[str, Any]]) -> bool:
        upright, upside = cls.orientation_evidence(tokens)
        return upside > upright + 0.6 and upside > 1.0

    @staticmethod
    def _token_quality(tokens: list[dict[str, Any]]) -> float:
        if not tokens:
            return 0.0
        good = [t for t in tokens if t["score"] >= 0.45 and len(t["text"].strip()) >= 2]
        chars = sum(len(t["text"]) for t in good)
        return len(good) * 0.6 + min(chars, 200) * 0.03 + sum(t["score"] for t in good[:12]) * 0.25

    def read_card(self, crop_bgr: np.ndarray) -> dict[str, Any]:
        """Read an upright-ish card crop, fixing 180-degree orientation when needed.

        Returns rotation (0 or 180) that should be applied to the crop to make it upright,
        plus OCR tokens in the coordinates of that upright crop.
        """
        base = ensure_card_size(crop_bgr)
        enh = enhance_card(base)
        tokens = self.raw(enh)
        header = self.header_score(tokens)
        ori = self.orientation_score(tokens)
        quality = self._token_quality(tokens)
        rotation = 0

        # Try the upside-down view unless the first pass clearly has an upright header.
        if self.looks_upside_down(tokens) or header < 1.6:
            enh180 = cv2.rotate(enh, cv2.ROTATE_180)
            t180 = self.raw(enh180)
            header180 = self.header_score(t180)
            q180 = self._token_quality(t180)
            if (header180 + q180 * 0.16) > (header + quality * 0.16) + 0.25:
                tokens, enh, rotation, quality, ori, header = t180, enh180, 180, q180, self.orientation_score(t180), header180

        # Weak first pass: try a contrast/sharpen/upscale variant tuned for OCR.
        if quality < 5.0 or sum(1 for t in tokens if t["score"] > 0.55 and len(t["text"]) > 2) < 3:
            rotated_crop = cv2.rotate(base, cv2.ROTATE_180) if rotation == 180 else base
            alt_img = ocr_prep(rotated_crop)
            alt = self.raw(alt_img)
            alt_ori = self.orientation_score(alt)
            alt_q = self._token_quality(alt)
            if alt_ori + alt_q * 0.35 > ori + quality * 0.35 + 0.2:
                tokens, quality, ori = alt, alt_q, alt_ori

        return {
            "rotation": rotation,
            "tokens": tokens,
            "quality": round(quality, 3),
            "orientation_score": round(ori, 3),
        }


_shared: OcrEngine | None = None
_shared_lock = threading.Lock()


def get_ocr() -> OcrEngine:
    global _shared
    if _shared is None:
        with _shared_lock:
            if _shared is None:
                _shared = OcrEngine()
    return _shared
