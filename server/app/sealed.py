from __future__ import annotations

import io
import json
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from PIL import Image
from rapidfuzz import fuzz

from . import config
from .catalog import Catalog, sealed_tokens
from .imaging import decode_image_bytes, resize_max
from .matcher import ImageMatcher

log = logging.getLogger("cardlens.sealed")

# A sealed product must match set words in the photo (or title) and then win a CLIP
# image comparison against TCGplayer product images. Cosine thresholds are tuned for
# CLIP ViT-B/32 full images (different products usually sit around 0.70-0.79).
MIN_COSINE = 0.80
MIN_MARGIN = 0.012
MAX_GROUP_CANDIDATES = 90
CARD_TEXT_RE = re.compile(
    r"\b(hp|stage\s*\d|basic|evolves|weakness|resistance|retreat|attack|illustrator|illus)\b",
    re.I,
)


def _num(value: Any) -> float | None:
    try:
        f = float(value)
        return f if f > 0 and f == f else None
    except Exception:
        return None


def _token_matches(token: str, queries: list[str], memo: dict[str, bool]) -> bool:
    if token in memo:
        return memo[token]
    hit = token in queries
    if not hit and len(token) >= 5:
        for q in queries:
            if len(q) >= 4 and fuzz.ratio(token, q) >= 86:
                hit = True
                break
    memo[token] = hit
    return hit


class SealedMatcher:
    """Find sealed Pokémon products by photo text plus CLIP image comparison."""

    def __init__(self, catalog: Catalog, ocr: Any, matcher: ImageMatcher) -> None:
        self.catalog = catalog
        self.ocr = ocr
        self.matcher = matcher
        self._refs: dict[int, np.ndarray | None] = {}
        self._lock = threading.Lock()
        self._dir = config.CACHE_DIR / "sealed"
        self._dir.mkdir(parents=True, exist_ok=True)
        self._client = httpx.Client(timeout=25, follow_redirects=True, headers={"User-Agent": config.HTTP_USER_AGENT})

    # ------------------------------------------------------------- reference cache
    def _embed_product(self, row: dict[str, Any]) -> np.ndarray | None:
        pid = int(row["product_id"])
        with self._lock:
            if pid in self._refs:
                return self._refs[pid]
        path = self._dir / f"{pid}.json"
        img_path = self._dir / f"{pid}.jpg"
        vec: np.ndarray | None = None
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                vec = np.asarray(data.get("embed") or [], dtype=np.float32)
                if vec.size == 0:
                    vec = None
            except Exception:
                vec = None
        if vec is None and row.get("image_url"):
            try:
                raw: bytes | None = None
                if img_path.exists() and img_path.stat().st_size > 1000:
                    raw = img_path.read_bytes()
                else:
                    url = str(row["image_url"]).replace("_200w.", "_400w.")
                    resp = self._client.get(url)
                    if resp.status_code != 200 or len(resp.content) < 1000:
                        resp = self._client.get(str(row["image_url"]))
                    if resp.status_code == 200 and len(resp.content) > 1000:
                        raw = resp.content
                        img_path.write_bytes(raw)
                if raw:
                    pil = Image.open(io.BytesIO(raw)).convert("RGB")
                    v = self.matcher.embed_image(pil)
                    if v is not None:
                        vec = np.asarray(v, dtype=np.float32)
                        norm = float(np.linalg.norm(vec))
                        if norm > 0:
                            vec = vec / norm
                            path.write_text(json.dumps({"embed": [round(float(x), 6) for x in vec]}), encoding="utf-8")
                        else:
                            vec = None
            except Exception as exc:
                log.warning("Sealed reference %s failed: %s", pid, exc)
                vec = None
        with self._lock:
            self._refs[pid] = vec
        return vec

    def _embed_candidates(self, rows: list[dict[str, Any]]) -> list[tuple[dict[str, Any], np.ndarray]]:
        with ThreadPoolExecutor(max_workers=4) as pool:
            vecs = list(pool.map(self._embed_product, rows))
        return [(r, v) for r, v in zip(rows, vecs) if v is not None]

    # ------------------------------------------------------------------ matching
    def _query_tokens(self, tokens: list[dict[str, Any]], title: str) -> tuple[list[str], set[str]]:
        q: list[str] = []
        for t in tokens:
            if float(t.get("score", 0)) < 0.45:
                continue
            for w in sealed_tokens(t.get("text")):
                if w not in q:
                    q.append(w)
        title_words: list[str] = []
        for w in sealed_tokens(title):
            if w not in q and w not in title_words:
                title_words.append(w)
        return q + title_words, set(title_words)

    def analyze(
        self,
        img_bgr: np.ndarray,
        tokens: list[dict[str, Any]] | None = None,
        title: str = "",
        focus_img: np.ndarray | None = None,
    ) -> dict[str, Any]:
        """Return a dict with detected (sealed-looking), identified and best product.

        Text is read from the whole photo. When a large card-shaped outline was found,
        focus_img is that outlined region and is used for the CLIP image check, so the
        table or hand around the product does not drown out the product image.
        """
        if not self.ocr.available:
            return {"detected": False, "identified": False, "sealed_like": False}
        try:
            if self.catalog.sealed_count() == 0:
                self.catalog.sync_sealed(force=False)
        except Exception as exc:
            log.warning("Sealed catalog unavailable: %s", exc)
        if self.catalog.sealed_count() == 0:
            return {"detected": False, "identified": False, "sealed_like": False}
        if tokens is None:
            try:
                tokens = self.ocr.raw(resize_max(img_bgr, 1600)[0])
            except Exception:
                tokens = []
        tokens = tokens or []
        sealed_like = self.looks_sealed_text(tokens, title)
        ocr_text = [str(t.get("text") or "") for t in tokens][:30]
        q_list, title_words = self._query_tokens(tokens, title)
        if not q_list:
            return {"detected": False, "identified": False, "sealed_like": sealed_like, "ocr_text": ocr_text}
        q_set = set(q_list)
        memo: dict[str, bool] = {}

        rows = self.catalog.all_sealed()
        group_cache: dict[str, list[str]] = {}
        group_hits: dict[int, tuple[dict[str, Any], int, float, list[str]]] = {}
        scored: list[tuple[float, dict[str, Any], int, int, list[str]]] = []
        for row in rows:
            gname = row.get("group_name") or ""
            gtoks = group_cache.get(gname)
            if gtoks is None:
                gtoks = sealed_tokens(gname)
                group_cache[gname] = gtoks
            if not gtoks:
                continue
            mg = sum(1 for tok in gtoks if _token_matches(tok, q_list, memo))
            if mg == 0:
                continue
            ntok = row.get("name_tokens") or sealed_tokens(row.get("name"))
            specific = [tok for tok in ntok if tok not in gtoks]
            ms = sum(1 for tok in specific if _token_matches(tok, q_list, memo))
            cov = mg / max(len(gtoks), 1)
            gid = row.get("group_id")
            if gid is not None and (gid not in group_hits or (mg, cov) > (group_hits[gid][1], group_hits[gid][2])):
                group_hits[gid] = (row, mg, cov, gtoks)
            score = cov + 0.02 * mg + 0.12 * min(1.0, ms / 2.0)
            scored.append((score, row, mg, ms, gtoks))
        if not scored:
            return {"detected": False, "identified": False, "sealed_like": sealed_like, "ocr_text": ocr_text}

        top_score = max(s for s, *_ in scored)
        # Keep products from groups that match the photo text at least as well as the best group.
        best_hits = sorted(group_hits.values(), key=lambda x: (x[1], x[2], -len(x[3])), reverse=True)
        best_mg, best_cov = (best_hits[0][1], best_hits[0][2]) if best_hits else (1, 0.0)
        good_gids = {
            gid for gid, (_row, mg, cov, _gt) in group_hits.items()
            if mg >= best_mg and cov >= best_cov - 0.34
        }
        candidates = [r for _s, r, _mg, _ms, _gt in scored if r.get("group_id") in good_gids]
        if not candidates:
            candidates = [r for _s, r, _mg, _ms, _gt in scored]
        # Prefer stronger product-specific text matches if a huge group yields too many products.
        candidates.sort(
            key=lambda r: (
                sum(1 for tok in (r.get("name_tokens") or []) if tok not in sealed_tokens(r.get("group_name") or "") and _token_matches(tok, q_list, memo)),
                _num(r.get("market_price")) is not None,
                int(r.get("product_id") or 0),
            ),
            reverse=True,
        )
        candidates = candidates[:MAX_GROUP_CANDIDATES]
        base = {
            "detected": True, "identified": False, "sealed_like": sealed_like, "ocr_text": ocr_text,
            "text_score": round(float(top_score), 3), "query_tokens": q_list[:12],
        }
        if not candidates:
            return base

        if self.matcher.embed_image is None:
            return base
        q_img = resize_max(focus_img if focus_img is not None else img_bgr, 900)[0]
        pil = Image.fromarray(q_img[:, :, ::-1])
        qv = self.matcher.embed_image(pil)
        if qv is None:
            return base
        qv = np.asarray(qv, dtype=np.float32)
        qn = float(np.linalg.norm(qv))
        if qn <= 0:
            return base
        qv = qv / qn

        embedded = self._embed_candidates(candidates)
        ranked: list[tuple[float, dict[str, Any]]] = []
        for row, vec in embedded:
            cos = float(np.dot(qv, vec))
            ranked.append((cos, row))
        ranked.sort(key=lambda x: x[0], reverse=True)
        if not ranked:
            return base

        top_cos, top_row = ranked[0]
        second_cos = ranked[1][0] if len(ranked) > 1 else 0.0
        margin = top_cos - second_cos
        gtoks = sealed_tokens(top_row.get("group_name") or "")
        ntok = top_row.get("name_tokens") or []
        spec = [tok for tok in ntok if tok not in gtoks]
        ms = sum(1 for tok in spec if _token_matches(tok, q_list, memo))
        spec_cov = ms / max(len(spec), 1)
        conf = 0.56 + (top_cos - 0.79) * 2.4 + min(0.18, margin * 2.4) + 0.06 * spec_cov
        conf = float(max(0.05, min(0.97, conf)))
        confirmed = bool(top_cos >= MIN_COSINE and margin >= MIN_MARGIN and conf >= 0.62)

        def public(row: dict[str, Any], cos: float, include_price: bool) -> dict[str, Any]:
            return {
                "product_id": int(row["product_id"]), "name": row["name"], "group_name": row.get("group_name") or "",
                "image_url": row.get("image_url") or "", "product_url": row.get("product_url") or "",
                "confidence": round(conf if row is top_row else max(0.05, min(0.9, 0.30 + (cos - 0.75) * 2.0)), 3),
                "cosine": round(cos, 4),
                "market_value": _num(row.get("market_price")) if include_price and row is top_row else None,
            }

        top_pub = public(top_row, top_cos, include_price=confirmed)
        result = {
            **base,
            "identified": confirmed,
            "product_id": int(top_row["product_id"]),
            "name": top_row["name"],
            "group_name": top_row.get("group_name") or "",
            "image_url": top_row.get("image_url") or "",
            "product_url": top_row.get("product_url") or "",
            "upc": top_row.get("upc") or "",
            "confidence": round(conf, 3),
            "cosine": round(top_cos, 4),
            "margin": round(margin, 4),
            "candidates": [public(r, c, include_price=False) for c, r in ranked[:4]],
        }
        if confirmed:
            market = _num(top_row.get("market_price"))
            result.update(
                {
                    "market_value": market,
                    "low_value": _num(top_row.get("low_price")),
                    "high_value": _num(top_row.get("high_price")),
                    "price_source": "TCGplayer market via TCGCSV" if market is not None else "No TCGplayer market price listed",
                }
            )
        return result

    @staticmethod
    def looks_sealed_text(tokens: list[dict[str, Any]], title: str = "") -> bool:
        """Quick guard: product packaging words without normal card header text."""
        joined = " ".join(str(t.get("text") or "") for t in tokens if float(t.get("score", 0)) >= 0.45)
        if CARD_TEXT_RE.search(joined):
            return False
        text = f"{joined} {title}".lower()
        return bool(re.search(r"booster|elite trainer|\betb\b|binder|collection|\btin\b|blister|bundle|display|\bcase\b|sealed|30th|celebration|premium|box|pack", text))
