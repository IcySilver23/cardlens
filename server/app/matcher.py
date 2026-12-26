from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from . import config
from .catalog import Catalog
from .imaging import (
    decode_image_bytes,
    extract_features,
    features_from_json,
    features_to_json,
    visual_similarity,
)

log = logging.getLogger("cardlens.matcher")


class ImageMatcher:
    """Local CLIP image embeddings plus perceptual hashing and colour histograms."""

    def __init__(self, catalog: Catalog) -> None:
        self.catalog = catalog
        self._embedder = None
        self._embedder_checked = False
        self._embedder_failed = False
        self._embed_lock = threading.Lock()
        self._mem: dict[str, dict[str, Any] | None] = {}
        self._ref_lock = threading.Lock()

    # ------------------------------------------------------------ embedding
    def _ensure_embedder(self):
        if self._embedder_checked:
            return self._embedder
        with self._embed_lock:
            if self._embedder_checked:
                return self._embedder
            self._embedder_checked = True
            if not config.EMBEDDINGS_ENABLED:
                return None
            try:
                from fastembed import ImageEmbedding

                self._embedder = ImageEmbedding(
                    model_name=config.EMBEDDING_MODEL,
                    cache_dir=str(config.MODEL_CACHE_DIR),
                )
                log.info("Local image embedding model loaded: %s", config.EMBEDDING_MODEL)
            except Exception as exc:
                log.warning("Image embedding model unavailable, using hashes only: %s", exc)
                self._embedder = None
                self._embedder_failed = True
            return self._embedder

    @property
    def embeddings_available(self) -> bool:
        return self._ensure_embedder() is not None

    def embed_image(self, pil_image: Image.Image) -> np.ndarray | None:
        embedder = self._ensure_embedder()
        if embedder is None:
            return None
        with self._embed_lock:
            try:
                vecs = list(embedder.embed([pil_image]))
                if not vecs:
                    return None
                return np.asarray(vecs[0], dtype=np.float32)
            except Exception as exc:
                log.warning("Embedding failed: %s", exc)
                return None

    # -------------------------------------------------------------- features
    def query_features(self, crop_bgr: np.ndarray) -> dict[str, Any]:
        return extract_features(crop_bgr, self.embed_image)

    @staticmethod
    def _safe_id(card_id: str) -> str:
        return re.sub(r"[^A-Za-z0-9_.-]", "_", card_id)

    def reference_features(self, card_id: str, image_base: str | None = None) -> dict[str, Any] | None:
        key = card_id
        if key in self._mem:
            return self._mem[key]
        with self._ref_lock:
            if key in self._mem:
                return self._mem[key]
            fp = config.REF_CACHE_DIR / f"{self._safe_id(card_id)}.features.json"
            if fp.exists():
                try:
                    data = json.loads(fp.read_text(encoding="utf-8"))
                    feats = features_from_json(data)
                    if feats is not None and (not config.EMBEDDINGS_ENABLED or feats.get("embed") is not None):
                        self._mem[key] = feats
                        return feats
                except Exception:
                    pass
            raw = self.catalog.reference_image(card_id, image_base)
            if not raw:
                self._mem[key] = None
                return None
            try:
                ref_bgr = decode_image_bytes(raw)
                feats = extract_features(ref_bgr, self.embed_image)
            except Exception as exc:
                log.warning("Reference feature extraction failed for %s: %s", card_id, exc)
                self._mem[key] = None
                return None
            self._mem[key] = feats
            try:
                fp.write_text(json.dumps(features_to_json(feats)), encoding="utf-8")
            except Exception:
                pass
            return feats

    def compare(self, card_id: str, q_features: dict[str, Any] | None, image_base: str | None = None) -> dict[str, Any]:
        ref = self.reference_features(card_id, image_base)
        return visual_similarity(q_features, ref)
