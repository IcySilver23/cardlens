from __future__ import annotations

import base64
import json
import logging
import re
from typing import Any

import cv2
import httpx
import numpy as np

from . import config
from .imaging import encode_jpg

log = logging.getLogger("cardlens.vision")

SYSTEM_PROMPT = """You are a strict Pokémon trading card identification assistant.
Look at the card photo. Do not guess wildly. If a field is unreadable, use null or "unknown".
Return ONLY one JSON object with exactly these keys:
{
  "name": string|null,
  "name_confidence": number,
  "hp": number|null,
  "number": string|null,
  "printed_total": number|null,
  "set_hint": string|null,
  "language": string,
  "edition": "first_edition"|"shadowless"|"unlimited"|"standard"|"unknown",
  "finish": "normal"|"holofoil"|"reverse_holofoil"|"unknown",
  "rarity": string|null,
  "condition": "NM"|"LP"|"MP"|"HP"|"DMG"|"unknown",
  "condition_confidence": number,
  "visible_flaws": string,
  "art_description": string,
  "notes": string
}
Edition rules: "first_edition" only if you clearly see the 1st Edition stamp. "shadowless" only for early Wizards-era cards with no drop shadow and no 1st Edition stamp. Modern cards use "standard". Use "unlimited" for other non-first-edition early cards.
Condition rules: judge only what is visible. Glare, blur, sleeves, and binders hide flaws. Never call a raw card Near Mint without clear evidence."""


class VisionAI:
    def __init__(self) -> None:
        self.enabled = bool(config.VISION_ENABLED)
        self.model = config.VISION_MODEL
        self.base_url = config.VISION_BASE_URL
        self.last_error: str | None = None

    def analyze_card(self, original_bgr: np.ndarray, enhanced_bgr: np.ndarray) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        img_orig = cv2.resize(original_bgr, (504, 704), interpolation=cv2.INTER_AREA)
        img_enh = cv2.resize(enhanced_bgr, (504, 704), interpolation=cv2.INTER_AREA)
        b64_orig = base64.b64encode(encode_jpg(img_orig, 88)).decode("ascii")
        b64_enh = base64.b64encode(encode_jpg(img_enh, 88)).decode("ascii")
        payload = {
            "model": self.model,
            "temperature": 0,
            "max_tokens": 700,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Identify this card. Image 1 is the original crop; image 2 is an enhanced copy of the same crop."},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_orig}", "detail": "high"}},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_enh}", "detail": "high"}},
                    ],
                },
            ],
        }
        try:
            r = httpx.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {config.VISION_API_KEY}", "Content-Type": "application/json"},
                json=payload,
                timeout=config.VISION_TIMEOUT,
            )
            r.raise_for_status()
            data = r.json()
            content = data["choices"][0]["message"]["content"]
            if isinstance(content, list):
                content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
            hint = self._parse_json(str(content))
            if hint is not None:
                hint["_model"] = self.model
            return hint
        except Exception as exc:
            self.last_error = str(exc)[:300]
            log.warning("Vision AI request failed: %s", exc)
            return None

    @staticmethod
    def _parse_json(text: str) -> dict[str, Any] | None:
        text = text.strip()
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        try:
            obj = json.loads(text)
            return obj if isinstance(obj, dict) else None
        except Exception:
            pass
        m = re.search(r"\{.*\}", text, flags=re.S)
        if not m:
            return None
        try:
            obj = json.loads(m.group(0))
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None


_shared: VisionAI | None = None


def get_vision() -> VisionAI:
    global _shared
    if _shared is None:
        _shared = VisionAI()
    return _shared
