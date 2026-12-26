from __future__ import annotations

import json
import logging
import re
import shutil
import threading
import time
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from . import config
from .catalog import Catalog, card_image_url
from .imaging import (
    CARD_H,
    CARD_W,
    annotate_photo,
    assess_quality,
    decode_image_bytes,
    detect_card_regions,
    duplicate_similarity,
    encode_jpg,
    enhance_card,
    ensure_card_size,
    features_from_json,
    features_to_json,
    resize_max,
    source_crop_resolution,
    warp_card,
)
from .matcher import ImageMatcher
from .ocr import get_ocr
from .recognition import RecognitionEngine, estimate_condition
from .sealed import SealedMatcher
from .valuation import CONDITIONS, build_card_pricing, edition_options, finish_options
from .vision import get_vision

log = logging.getLogger("cardlens.jobs")

STAGES = [
    "Reading listing photos",
    "Detecting and straightening cards",
    "Reading text and identifying cards",
    "Comparing artwork and prices",
    "Checking for duplicate cards",
    "Building your offer",
]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _num(value: Any) -> float | None:
    try:
        f = float(value)
        if f == f and f not in (float("inf"), float("-inf")):
            return f
    except Exception:
        return None
    return None


def round_offer(value: float | None) -> int | float | None:
    if value is None or value <= 0:
        return None
    if value >= 100:
        return int(round(value / 5.0) * 5)
    if value >= 20:
        return int(round(value))
    return round(value * 2) / 2


def money(value: float | None) -> float | None:
    return round(float(value), 2) if value is not None else None


class JobManager:
    def __init__(self, catalog: Catalog) -> None:
        self.catalog = catalog
        self.matcher = ImageMatcher(catalog)
        self.ocr = get_ocr()
        self.vision = get_vision()
        self.recognizer = RecognitionEngine(catalog, self.matcher)
        self.sealed = SealedMatcher(catalog, self.ocr, self.matcher)
        self._jobs: dict[str, dict[str, Any]] = {}
        self._records: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------- jobs
    def create_job(
        self,
        photo_paths: list[str],
        *,
        listing_url: str = "",
        title: str = "",
        listing_price: float | None = None,
        shipping_cost: float | None = None,
        notes: list[str] | None = None,
        demo: bool = False,
    ) -> dict[str, Any]:
        job_id = "job_" + uuid.uuid4().hex[:16]
        analysis_id = utc_now()[:10].replace("-", "") + "_" + uuid.uuid4().hex[:10]
        job = {
            "id": job_id,
            "analysis_id": analysis_id,
            "status": "queued",
            "stage": STAGES[0],
            "stage_index": 0,
            "total_stages": len(STAGES),
            "progress": 1,
            "message": "Your photos are queued.",
            "created_at": utc_now(),
            "updated_at": utc_now(),
            "error": None,
            "result": None,
        }
        with self._lock:
            self._jobs[job_id] = job
        args = dict(
            listing_url=listing_url or "",
            title=title or "",
            listing_price=listing_price,
            shipping_cost=shipping_cost,
            notes=notes or [],
            demo=demo,
        )
        thread = threading.Thread(target=self._run_job, args=(job_id, analysis_id, list(photo_paths), args), daemon=True)
        thread.start()
        return {"job_id": job_id, "analysis_id": analysis_id, "status": "queued"}

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            out = {k: v for k, v in job.items() if k != "result"}
            out["result_ready"] = job["status"] == "done"
        return out

    def get_result(self, analysis_id: str) -> dict[str, Any] | None:
        rec = self._load_record(analysis_id)
        return rec["public"] if rec else None

    def _update_job(self, job_id: str, **fields: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job:
                job.update(fields)
                job["updated_at"] = utc_now()

    def _run_job(self, job_id: str, analysis_id: str, photo_paths: list[str], args: dict[str, Any]) -> None:
        try:
            self._update_job(job_id, status="running", message="Opening listing photos…", progress=3)
            result = self._analyze(job_id, analysis_id, photo_paths, args)
            self._update_job(
                job_id, status="done", stage=STAGES[-1], stage_index=len(STAGES) - 1,
                progress=100, message="Analysis complete.", result=result,
            )
        except Exception as exc:
            log.error("Job %s failed: %s\n%s", job_id, exc, traceback.format_exc())
            self._update_job(job_id, status="error", error=str(exc), message="The analysis failed. Check the server log for details.")

    # --------------------------------------------------------------- pipeline
    def _analyze(self, job_id: str, analysis_id: str, photo_paths: list[str], args: dict[str, Any]) -> dict[str, Any]:
        started = time.time()
        outdir = config.ANALYSIS_DIR / analysis_id
        (outdir / "originals").mkdir(parents=True, exist_ok=True)
        (outdir / "crops").mkdir(parents=True, exist_ok=True)
        (outdir / "annotated").mkdir(parents=True, exist_ok=True)

        warnings: list[str] = list(args.get("notes") or [])
        title = str(args.get("title") or "")
        context = "binder" if re.search(r"\bbinder|album|portfolio\b", title, flags=re.I) else "listing"
        fx, fx_source = self.catalog.get_eur_usd()
        self.recognizer.fx, self.recognizer.fx_source = fx, fx_source

        self._update_job(job_id, stage_index=0, stage=STAGES[0], message="Loading and checking photo quality…", progress=5)

        # ---- Stage 1: load photos and detect card regions
        photo_work: list[dict[str, Any]] = []
        all_regions: list[dict[str, Any]] = []
        card_counter = 0
        for input_idx, path in enumerate(photo_paths):
            idx = len(photo_work)
            photo_id = f"p{idx + 1}"
            try:
                raw = Path(path).read_bytes()
                img = decode_image_bytes(raw)
            except Exception as exc:
                warnings.append(f"Photo {input_idx + 1} could not be opened and was skipped ({exc}).")
                continue
            h, w = img.shape[:2]
            orig_rel = f"originals/photo_{idx + 1}.jpg"
            (outdir / orig_rel).write_bytes(encode_jpg(img, 94))
            self._update_job(
                job_id, stage_index=1, stage=STAGES[1],
                message=f"Detecting cards in photo {idx + 1}…",
                progress=min(24, 8 + int(12 * (input_idx + 1) / max(len(photo_paths), 1))),
            )
            regs = detect_card_regions(img)
            method = regs[0]["method"] if regs else "scene_fallback"
            fallback_only = (not regs) or all(r.get("method") in {"single_card_fallback", "scene_fallback"} for r in regs)
            # A sealed box can produce one card-shaped contour that fills most of the photo.
            # Run the sealed matcher there too, but only switch away from card matching when
            # both the image comparison passes and the text reads like packaging. Real single
            # cards keep their card header text, so sealed_like stays false for them.
            big_single = False
            focus_img: np.ndarray | None = None
            if len(regs) == 1 and regs[0].get("kind") == "card":
                _bx, _by, _bw, _bh = regs[0].get("bbox") or (0, 0, 0, 0)
                big_single = (_bw * _bh) >= 0.60 * w * h
                if big_single:
                    _x0, _y0 = max(0, int(_bx)), max(0, int(_by))
                    _x1, _y1 = min(w, int(_bx + _bw)), min(h, int(_by + _bh))
                    if _x1 - _x0 > 8 and _y1 - _y0 > 8:
                        focus_img = img[_y0:_y1, _x0:_x1]
            sealed_hit: dict[str, Any] | None = None
            sealed_like: dict[str, Any] | None = None
            if fallback_only or big_single:
                # Photos with a sealed box and no real card quads, or one huge card-shaped
                # outline: check TCGplayer sealed products before card matching. The outline
                # crop is used for the CLIP image check when one is available.
                scan = self.sealed.analyze(img, title=title, focus_img=focus_img)
                if scan.get("identified") and (fallback_only or scan.get("sealed_like")):
                    sealed_hit = scan
                elif fallback_only and scan.get("sealed_like"):
                    sealed_like = scan
            kept: list[dict[str, Any]] = []
            if sealed_hit or sealed_like:
                is_hit = sealed_hit is not None
                quad = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
                rec = {
                    "item_id": f"{photo_id}-s1", "photo_id": photo_id, "photo_index": idx, "region_index": 0,
                    "quad": quad, "bbox": (0, 0, w, h),
                    "method": "sealed_product" if is_hit else "sealed_unknown",
                    "kind": "sealed" if is_hit else "sealed_unknown",
                    "partial": False, "label": "Sealed" if is_hit else "Sealed?",
                    "status": "identified" if is_hit else "unidentified",
                }
                kept.append(rec)
                all_regions.append(rec)
                method = rec["method"]
                photo_work.append(
                    {
                        "photo_id": photo_id, "photo_index": idx, "image": img, "width": w, "height": h,
                        "method": method, "regions": kept, "orig_rel": orig_rel,
                        "sealed": sealed_hit, "sealed_like": sealed_like if not is_hit else None,
                    }
                )
                continue
            for j, r in enumerate(regs):
                if card_counter >= config.MAX_CARDS_PER_JOB:
                    warnings.append(f"Photo {idx + 1}: extra cards were skipped because the {config.MAX_CARDS_PER_JOB}-card limit was reached.")
                    break
                card_counter += 1
                item_id = f"{photo_id}-c{j + 1}"
                rec = {
                    "item_id": item_id,
                    "photo_id": photo_id,
                    "photo_index": idx,
                    "region_index": j,
                    "quad": r["quad"],
                    "bbox": r["bbox"],
                    "method": r["method"],
                    "kind": r["kind"],
                    "partial": r.get("partial", False),
                    "label": f"{card_counter}" if r["kind"] == "card" else "?",
                    "status": "unidentified",
                }
                kept.append(rec)
                all_regions.append(rec)
            photo_work.append({"photo_id": photo_id, "photo_index": idx, "image": img, "width": w, "height": h, "method": method, "regions": kept, "orig_rel": orig_rel})

        if not photo_work:
            raise ValueError("None of the uploaded photos could be opened.")

        total_regions = sum(
            len([r for r in pw["regions"] if r["kind"] == "card"]) + (1 if pw.get("sealed") else 0) + (1 if pw.get("sealed_like") else 0)
            for pw in photo_work
        )
        public_photos: list[dict[str, Any]] = []
        detections_by_photo: dict[str, list[dict[str, Any]]] = {}
        for pw in photo_work:
            w, h = pw["width"], pw["height"]
            dets = []
            for reg in pw["regions"]:
                q = reg["quad"]
                bx, by, bw, bh = reg["bbox"]
                dets.append(
                    {
                        "item_id": reg["item_id"], "label": reg["label"],
                        "box": {"x": round(bx / w, 5), "y": round(by / h, 5), "w": round(bw / w, 5), "h": round(bh / h, 5)},
                        "quad": [[round(float(p[0]) / w, 5), round(float(p[1]) / h, 5)] for p in q],
                        "kind": reg["kind"], "method": reg["method"],
                    }
                )
            detections_by_photo[pw["photo_id"]] = dets
            flags = []
            if pw["method"] == "scene_fallback":
                flags.append("no_cards_detected")
            elif pw["method"] == "single_card_fallback":
                flags.append("single_card_fallback")
            elif pw["method"] == "sealed_product":
                flags.append("sealed_product")
            elif pw["method"] == "sealed_unknown":
                flags.append("sealed_not_confirmed")
            found_count = len([r for r in pw["regions"] if r["kind"] == "card"])
            if pw.get("sealed"):
                found_count += 1
            elif pw.get("sealed_like"):
                found_count += 1
            public_photos.append(
                {
                    "photo_id": pw["photo_id"], "index": pw["photo_index"] + 1,
                    "original_url": f"/files/analyses/{analysis_id}/{pw['orig_rel']}",
                    "annotated_url": f"/files/analyses/{analysis_id}/annotated/photo_{pw['photo_index'] + 1}.jpg",
                    "width": w, "height": h, "detection_method": pw["method"],
                    "detected_count": found_count,
                    "flags": flags, "detections": dets,
                }
            )

        # ---- Stage 2: process each region (OCR, optional AI, matching, pricing)
        cards: list[dict[str, Any]] = []
        sealed_items: list[dict[str, Any]] = []
        unidentified: list[dict[str, Any]] = []
        internal_items: dict[str, dict[str, Any]] = {}
        ai_calls = 0
        ai_successes = 0
        processed = 0
        for pw in photo_work:
            img = pw["image"]
            h, w = pw["height"], pw["width"]
            if pw.get("sealed"):
                hit = pw["sealed"]
                reg = pw["regions"][0]
                item_id = reg["item_id"]
                processed += 1
                self._update_job(
                    job_id, stage_index=2, stage=STAGES[2],
                    progress=25 + int(52 * processed / max(total_regions, 1)),
                    message="Sealed product · checking the product and its price…",
                )
                orig_url = f"/files/analyses/{analysis_id}/{pw['orig_rel']}"
                market = _num(hit.get("market_value"))
                resale = round(market * config.QUICK_SALE_FACTOR, 2) if market is not None else None
                fees = round(resale * config.SELL_FEE_RATE + config.SELL_FEE_FIXED, 2) if resale is not None else None
                net = round(resale - fees, 2) if (resale is not None and fees is not None) else None
                pricing = {
                    "market_value": money(market), "realistic_resale": resale,
                    "estimated_fees": fees, "net_value": net,
                    "low_value": money(_num(hit.get("low_value"))), "high_value": money(_num(hit.get("high_value"))),
                    "price_source": hit.get("price_source") or "TCGplayer market via TCGCSV",
                }
                item = {
                    "item_id": item_id, "kind": "sealed", "label": "Sealed",
                    "photo_id": pw["photo_id"], "photo_index": pw["photo_index"],
                    "box": {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0},
                    "quad": [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]],
                    "crop_url": orig_url, "enhanced_url": orig_url, "image_url": hit.get("image_url") or "",
                    "identified": True, "counted": True,
                    "product_id": hit.get("product_id"), "name": hit.get("name") or "Sealed product",
                    "group_name": hit.get("group_name") or "", "product_url": hit.get("product_url") or "",
                    "upc": hit.get("upc") or "", "pricing": pricing,
                    "confidence": hit.get("confidence"),
                    "evidence": {
                        "cosine": hit.get("cosine"), "margin": hit.get("margin"),
                        "ocr_text": hit.get("ocr_text") or [], "query_tokens": hit.get("query_tokens") or [],
                        "candidates": hit.get("candidates") or [],
                        "engine": "OCR set text + CLIP image match against TCGplayer sealed product images",
                    },
                    "quality": {"flags": []},
                }
                sealed_items.append(item)
                internal_items[item_id] = {"kind": "sealed", "photo_index": pw["photo_index"], "candidates_public": []}
                reg["status"] = "identified"
                continue
            if pw.get("sealed_like"):
                scan = pw["sealed_like"]
                reg = pw["regions"][0]
                item_id = reg["item_id"]
                processed += 1
                self._update_job(
                    job_id, stage_index=2, stage=STAGES[2],
                    progress=25 + int(52 * processed / max(total_regions, 1)),
                    message="Sealed product · checking the exact product…",
                )
                orig_url = f"/files/analyses/{analysis_id}/{pw['orig_rel']}"
                reason = (
                    "This photo looks like a sealed product, but CardLens could not confirm the exact product. "
                    "Add a straight, well-lit photo of the front of the box and its label."
                )
                item = {
                    "item_id": item_id, "kind": "sealed_unknown", "label": "Sealed?",
                    "photo_id": pw["photo_id"], "photo_index": pw["photo_index"],
                    "box": {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0},
                    "quad": [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]],
                    "crop_url": orig_url, "enhanced_url": orig_url, "reference_url": "",
                    "identified": False, "reason": reason, "candidates": [],
                    "potential_value": None, "flagged_valuable": False,
                    "quality": {"flags": ["sealed_not_confirmed"]},
                    "evidence": {
                        "ocr_text": scan.get("ocr_text") or [], "query_tokens": scan.get("query_tokens") or [],
                        "engine": "sealed product matcher (TCGplayer product data)", "warnings": [],
                    },
                }
                unidentified.append(item)
                internal_items[item_id] = {"kind": "sealed_unknown", "photo_index": pw["photo_index"], "candidates_public": []}
                reg["status"] = "unidentified"
                continue
            for reg in pw["regions"]:
                item_id = reg["item_id"]
                base_pct = 25 + int(52 * processed / max(total_regions, 1))
                self._update_job(
                    job_id, stage_index=2, stage=STAGES[2], progress=base_pct,
                    message=f"Card {reg['label']} · reading text and checking artwork…",
                )
                processed += 1
                quad = reg["quad"]
                bx, by, bw, bh = reg["bbox"]
                box = {"x": round(bx / w, 5), "y": round(by / h, 5), "w": round(bw / w, 5), "h": round(bh / h, 5)}
                quad_norm = [[round(float(p[0]) / w, 5), round(float(p[1]) / h, 5)] for p in quad]

                if reg["kind"] == "scene":
                    orig_url = f"/files/analyses/{analysis_id}/{photo_work[reg['photo_index']]['orig_rel']}"
                    reason = (
                        "The local detector could not separate this photo into individual cards. "
                        "Move closer, avoid glare, and try an overhead photo of each binder page or pile."
                    )
                    item = {
                        "item_id": item_id, "label": "?", "photo_id": reg["photo_id"], "photo_index": reg["photo_index"],
                        "box": {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}, "quad": [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]],
                        "crop_url": orig_url, "enhanced_url": orig_url, "reference_url": "",
                        "identified": False, "reason": reason, "candidates": [], "potential_value": None,
                        "flagged_valuable": False, "quality": {"flags": ["scene_not_split"]},
                        "evidence": {"ocr_text": [], "engine": "local detector only", "warnings": []},
                    }
                    unidentified.append(item)
                    internal_items[item_id] = {"kind": "scene", "photo_index": reg["photo_index"], "features": None, "candidates_public": []}
                    reg["status"] = "scene"
                    continue

                try:
                    warped, landscape = warp_card(img, quad)
                    source_res = source_crop_resolution(quad, img.shape)
                    quality = assess_quality(warped, source_res)
                    if reg.get("partial"):
                        quality["flags"].append("partially_cut_off")
                    ocr_res = self.ocr.read_card(warped)
                    tokens = ocr_res.get("tokens") or []
                    if ocr_res.get("rotation") == 180:
                        warped = cv2.rotate(warped, cv2.ROTATE_180)
                    quality = assess_quality(warped, source_res)
                    if reg.get("partial"):
                        quality["flags"].append("partially_cut_off")
                    enhanced = enhance_card(warped)

                    ai_hint = None
                    if self.vision.enabled:
                        ai_calls += 1
                        ai_hint = self.vision.analyze_card(warped, enhanced)
                        if ai_hint:
                            ai_successes += 1

                    rec = self.recognizer.recognize(
                        warped, tokens, quality, ai_hint, source_context=context,
                    )
                    crop_rel = f"crops/{item_id}.jpg"
                    enh_rel = f"crops/{item_id}_enhanced.jpg"
                    (outdir / crop_rel).write_bytes(encode_jpg(warped, 93))
                    (outdir / enh_rel).write_bytes(encode_jpg(enhanced, 93))
                    crop_url = f"/files/analyses/{analysis_id}/{crop_rel}"
                    enh_url = f"/files/analyses/{analysis_id}/{enh_rel}"
                    features_json = features_to_json(rec["features"]) if rec.get("features") is not None else None
                    cand_public = [RecognitionEngine.public_candidate(c) for c in rec.get("candidates", [])[:6]]
                    internal_items[item_id] = {
                        "kind": "card", "photo_index": reg["photo_index"], "features": features_json,
                        "tokens": tokens, "quality": quality, "ai_hint": ai_hint,
                        "candidates_public": cand_public, "source_context": context,
                    }

                    if rec.get("identified") and rec.get("best"):
                        best = dict(rec["best"])
                        pricing = best.pop("pricing", None) or build_card_pricing(
                            self.catalog.get_detail(best["card_id"]) or {}, best["variant"]["finish_key"],
                            best["variant"]["edition_key"], best["condition"]["code"], fx,
                        )
                        best.pop("candidates", None)
                        best["candidates"] = [RecognitionEngine.public_candidate(c) for c in rec["candidates"][:6]]
                        item = {
                            "item_id": item_id, "label": reg["label"], "photo_id": reg["photo_id"], "photo_index": reg["photo_index"],
                            "box": box, "quad": quad_norm,
                            "crop_url": crop_url, "enhanced_url": enh_url, "reference_url": best.get("image_url") or "",
                            "identified": True,
                            "identification": best, "pricing": pricing,
                            "quality": quality, "counted": True,
                            "duplicate": {"group_id": None, "status": "unique", "counted": True, "occurrences": 1, "note": ""},
                        }
                        cards.append(item)
                        reg["status"] = "identified" if float(best.get("confidence") or 0) >= 0.62 and "edition_uncertain" not in (best.get("flags") or []) else "review"
                    else:
                        cands = cand_public
                        # Never attach a dollar amount to a low-confidence guess. A value
                        # appears only after the card passes the match threshold or the
                        # user confirms a candidate.
                        potential = None
                        item = {
                            "item_id": item_id, "label": reg["label"], "photo_id": reg["photo_id"], "photo_index": reg["photo_index"],
                            "box": box, "quad": quad_norm, "crop_url": crop_url, "enhanced_url": enh_url,
                            "reference_url": cands[0].get("image_url", "") if cands else "",
                            "identified": False, "reason": rec.get("reason") or "No confident catalog match.",
                            "candidates": cands, "potential_value": None, "flagged_valuable": False,
                            "quality": quality, "evidence": rec.get("evidence") or {},
                        }
                        unidentified.append(item)
                        reg["status"] = "review" if cands else "unidentified"
                except Exception as exc:
                    log.warning("Card %s failed: %s", item_id, exc)
                    warnings.append(f"Card {reg['label']} in photo {reg['photo_index'] + 1} could not be fully analyzed ({exc}).")
                    item = {
                        "item_id": item_id, "label": reg["label"], "photo_id": reg["photo_id"], "photo_index": reg["photo_index"],
                        "box": box, "quad": quad_norm, "crop_url": "", "enhanced_url": "", "reference_url": "",
                        "identified": False, "reason": "This card could not be analyzed. Try a sharper, closer photo.",
                        "candidates": [], "potential_value": None, "flagged_valuable": False,
                        "quality": {"flags": ["analysis_error"]}, "evidence": {"ocr_text": [], "warnings": []},
                    }
                    unidentified.append(item)
                    internal_items[item_id] = {"kind": "card", "photo_index": reg["photo_index"], "features": None, "candidates_public": []}
                    reg["status"] = "unidentified"

        # ---- Stage 3: dedupe + valuation + annotations
        self._update_job(job_id, stage_index=3, stage=STAGES[3], progress=80, message="Comparing artwork matches and checking recent prices…")
        self._update_job(job_id, stage_index=4, stage=STAGES[4], progress=86, message="Finding repeated photos and real copies…")
        self._update_job(job_id, stage_index=5, stage=STAGES[5], progress=92, message="Calculating fees, resale value and a fair offer…")

        if not photo_work:
            raise ValueError("No usable photos were found.")

        public: dict[str, Any] = {
            "analysis_id": analysis_id,
            "created_at": utc_now(),
            "listing": {
                "url": args.get("listing_url") or "",
                "title": title or "Marketplace card lot",
                "listing_price": money(args.get("listing_price")),
                "shipping_cost": money(args.get("shipping_cost")) if args.get("shipping_cost") is not None else 0.0,
                "notes": list(args.get("notes") or []),
                "demo": bool(args.get("demo")),
            },
            "photos": public_photos,
            "cards": cards,
            "sealed": sealed_items,
            "unidentified": unidentified,
            "duplicates": [],
            "deal": {},
            "process": {},
        }
        internal: dict[str, Any] = {
            "analysis_id": analysis_id,
            "items": internal_items,
            "regions": [
                {
                    "photo_index": pw["photo_index"], "item_id": reg["item_id"], "kind": reg["kind"],
                    "quad": [[round(float(p[0]) / pw["width"], 5), round(float(p[1]) / pw["height"], 5)] for p in reg["quad"]],
                }
                for pw in photo_work for reg in pw["regions"]
            ],
            "orig_files": {str(pw["photo_index"]): f"originals/photo_{pw['photo_index'] + 1}.jpg" for pw in photo_work},
            "fx": fx, "fx_source": fx_source, "context": context,
        }

        self._dedupe_and_value(public, internal)
        self._write_annotations(public, internal, outdir)

        # ---- Process metadata and warnings
        if not self.ocr.available and any(c for c in cards + unidentified):
            warnings.append("OCR engine is not available. Identification relied on visual matching and any AI hints.")
        emb_used = any((i.get("features") or {}).get("embed") for i in internal_items.values())
        if not emb_used and cards:
            warnings.append("The local CLIP embedding model is not available. Matching used perceptual hashes, colour and text features only.")
        if self.vision.enabled and ai_calls and not ai_successes:
            warnings.append("The optional vision AI was configured but did not answer. The local pipeline still ran.")
        if any(u.get("quality", {}).get("flags") == ["scene_not_split"] for u in unidentified):
            warnings.append("At least one photo was too busy or blurry to split into cards. Add closer photos of those cards for a complete value.")
        if any("sealed_not_confirmed" in (u.get("quality", {}).get("flags") or []) for u in unidentified):
            warnings.append("At least one photo looks like a sealed product, but the exact product was not confirmed. Add a straight photo of the front of the box for a value.")
        if any(c.get("duplicate", {}).get("status") in {"repeated_photo", "possible_duplicate"} for c in cards):
            warnings.append("Some cards appear in more than one photo. Repeated sightings were counted once; multiple copies in the same photo were counted separately.")

        public["process"] = {
            "engine": "CardLens local multi-stage pipeline",
            "catalog": {"source": self.catalog.get_meta("catalog_source"), "cards": self.catalog.count()},
            "ocr": "RapidOCR (local ONNX)" if self.ocr.available else "Unavailable",
            "embeddings": "CLIP ViT-B/32 vision (local ONNX)" if emb_used else "Perceptual hash and colour fallback",
            "embeddings_used": bool(emb_used),
            "vision_ai": {
                "enabled": bool(self.vision.enabled), "model": self.vision.model if self.vision.enabled else None,
                "calls": ai_calls, "successful": ai_successes,
            },
            "pricing_sources": ["TCGplayer (via TCGdex)", "Cardmarket (via TCGdex)", "TCGplayer sealed products (via TCGCSV)"],
            "sold_feed": "eBay sold listings and PriceCharting are not connected. Add approved API credentials to enable them.",
            "fx_rate_eur_usd": round(fx, 4), "fx_source": fx_source,
            "stages": STAGES,
            "warnings": list(dict.fromkeys(warnings)),
            "duration_ms": int((time.time() - started) * 1000),
            "completed_at": utc_now(),
        }

        # Persist public result and private state for manual corrections.
        outdir.mkdir(parents=True, exist_ok=True)
        (outdir / "result.json").write_text(json.dumps(public, ensure_ascii=False, indent=1), encoding="utf-8")
        (outdir / "state.json").write_text(json.dumps({"public": public, "internal": internal}, ensure_ascii=False), encoding="utf-8")
        with self._lock:
            self._records[analysis_id] = {"public": public, "internal": internal}
        return public

    # -------------------------------------------------------------- dedupe
    def _dedupe_and_value(self, public: dict[str, Any], internal: dict[str, Any], *, rewrite: bool = True) -> None:
        items_internal = internal.get("items") or {}
        cards: list[dict[str, Any]] = public.get("cards") or []
        cards.sort(key=lambda c: (int(c.get("label")) if str(c.get("label", "")).isdigit() else 10**6, c.get("photo_index", 0)))
        unidentified: list[dict[str, Any]] = public.get("unidentified") or []
        unidentified.sort(key=lambda c: (c.get("photo_index", 0), c.get("item_id", "")))

        def feat(item_id: str):
            data = items_internal.get(item_id) or {}
            return features_from_json(data.get("features"))

        # Reset and match across different photos only. Same-photo detections are physical copies.
        for c in cards:
            c["counted"] = True
            c["duplicate"] = {"group_id": None, "status": "unique", "counted": True, "occurrences": 1, "note": ""}
            c["_root"] = c["item_id"]

        for i, cur in enumerate(cards):
            fcur = feat(cur["item_id"])
            if fcur is None:
                continue
            best_rep = None
            best_sim = None
            for prev in cards[:i]:
                if prev["identification"].get("card_id") != cur["identification"].get("card_id"):
                    continue
                if prev["photo_index"] == cur["photo_index"]:
                    continue
                if not prev.get("counted"):
                    continue
                fprev = feat(prev["item_id"])
                sim = duplicate_similarity(fcur, fprev)
                if best_sim is None or sim["score"] > best_sim["score"]:
                    best_rep, best_sim = prev, sim
            if best_rep is None or best_sim is None:
                continue
            score = float(best_sim["score"])
            ph = float(best_sim["phash"])
            cos = best_sim.get("cosine")
            # Same card ID across different photos, with similar artwork layout. Blur, glare
            # and perspective lower these numbers, so use a moderate threshold and keep
            # the conservative "possible duplicate" state when the match is weaker.
            repeated = (
                score >= 0.74
                or (ph >= 0.90 and (cos is None or cos >= 0.865))
                or (ph >= 0.86 and cos is not None and cos >= 0.90)
            )
            possible = score >= 0.66 or (ph >= 0.86 and cos is not None and cos >= 0.80) or (ph >= 0.80 and cos is not None and cos >= 0.86)
            if not (repeated or possible):
                continue
            cur["counted"] = False
            cur["_root"] = best_rep.get("_root", best_rep["item_id"])
            cur["duplicate"] = {
                "group_id": None, "root_item_id": best_rep.get("_root", best_rep["item_id"]),
                "status": "repeated_photo" if repeated else "possible_duplicate",
                "counted": False, "matched_to": best_rep["item_id"],
                "matched_label": best_rep.get("label"),
                "score": round(score, 3),
                "note": (
                    f"Looks like the same physical card as #{best_rep.get('label')} in photo {best_rep['photo_index'] + 1}. Counted once."
                    if repeated
                    else f"Closely matches #{best_rep.get('label')} in photo {best_rep['photo_index'] + 1}. Counted once to avoid overcounting; check if you really have two copies."
                ),
            }

        # Renumber duplicate groups.
        root_to_gid: dict[str, str] = {}
        groups: dict[str, list[dict[str, Any]]] = {}
        for c in cards:
            root = c.pop("_root", c["item_id"])
            if root not in root_to_gid:
                root_to_gid[root] = f"g{len(root_to_gid) + 1:02d}"
            gid = root_to_gid[root]
            c["duplicate"]["group_id"] = gid
            groups.setdefault(gid, []).append(c)

        dup_list: list[dict[str, Any]] = []
        for gid, members in groups.items():
            root_id = members[0]["item_id"]
            # members[0] is the earliest counted root because cards are in label order
            counted = [m for m in members if m.get("counted")]
            seen = len(members)
            copies = len(counted)
            for m in members:
                m["duplicate"]["occurrences"] = seen
                m["duplicate"]["group_id"] = gid
                m["duplicate"]["root_item_id"] = root_id
            if seen <= 1:
                continue
            statuses = {m["duplicate"].get("status") for m in members}
            if copies == 1 and "repeated_photo" in statuses and "possible_duplicate" not in statuses:
                gstatus = "repeated_photo"
                note = f"Seen in {len({m['photo_index'] for m in members})} photos and counted once."
            elif copies == 1:
                gstatus = "possible_duplicate"
                note = "Likely the same card across photos. Counted once to stay conservative. Check the physical copies if you expect more than one."
            else:
                gstatus = "multiple_copies"
                note = f"{copies} physical copies detected across {seen} sightings. Copies in the same photo are counted separately."
            dup_list.append(
                {
                    "group_id": gid, "card_id": members[0]["identification"].get("card_id"),
                    "card_name": members[0]["identification"].get("name"),
                    "set_name": members[0]["identification"].get("set_name"),
                    "number": members[0]["identification"].get("number"),
                    "seen": seen, "copies": copies, "status": gstatus, "note": note,
                    "items": [m["item_id"] for m in members],
                    "labels": [m.get("label") for m in members],
                    "photo_indices": sorted({m["photo_index"] + 1 for m in members}),
                }
            )
        public["duplicates"] = dup_list

        self._compute_deal(public)

        if rewrite:
            # Annotated images are rewritten by the caller for override, not here.
            pass

    # ------------------------------------------------------------- valuation
    def _compute_deal(self, public: dict[str, Any]) -> None:
        cards: list[dict[str, Any]] = public.get("cards") or []
        sealed: list[dict[str, Any]] = public.get("sealed") or []
        unidentified: list[dict[str, Any]] = public.get("unidentified") or []
        counted = [c for c in cards if c.get("counted")]
        counted_sealed = [s for s in sealed if s.get("counted", True)]
        priced_items = counted + counted_sealed
        listing = public.get("listing") or {}
        placeholder_note = next((str(n) for n in (listing.get("notes") or []) if "placeholder" in str(n).lower()), "")
        price = _num(listing.get("listing_price"))
        shipping = _num(listing.get("shipping_cost")) or 0.0
        total_cost = round(price + shipping, 2) if price is not None else None

        market_total = money(sum(_num((c.get("pricing") or {}).get("market_value")) or 0.0 for c in priced_items)) or 0.0
        resale_total = money(sum(_num((c.get("pricing") or {}).get("realistic_resale")) or 0.0 for c in priced_items)) or 0.0
        fees_total = money(sum(_num((c.get("pricing") or {}).get("estimated_fees")) or 0.0 for c in priced_items)) or 0.0
        net_total = money(sum(_num((c.get("pricing") or {}).get("net_value")) or 0.0 for c in priced_items)) or 0.0
        priced_count = sum(1 for c in priced_items if _num((c.get("pricing") or {}).get("market_value")) is not None)
        sealed_market_total = money(sum(_num((s.get("pricing") or {}).get("market_value")) or 0.0 for s in counted_sealed)) or 0.0

        target_roi = config.TARGET_ROI
        max_offer_raw = net_total / (1.0 + target_roi) if net_total > 0 else 0.0
        recommended_raw = max_offer_raw * config.OFFER_RECOMMENDED_FACTOR
        opening_raw = max_offer_raw * config.OFFER_OPENING_FACTOR

        if price is not None and recommended_raw > 0:
            recommended_val = min(recommended_raw, price)
        else:
            recommended_val = recommended_raw
        opening_val = min(opening_raw, recommended_val) if recommended_val > 0 else 0.0
        max_offer = round_offer(max_offer_raw) if max_offer_raw > 0 else None
        recommended = round_offer(recommended_val) if recommended_val > 0 else None
        opening = round_offer(opening_val) if opening_val > 0 else None

        profit = round(net_total - total_cost, 2) if total_cost is not None else None
        roi_pct = round((profit / total_cost) * 100.0, 1) if (profit is not None and total_cost and total_cost > 0) else None

        detected_total = len(cards) + len(sealed) + len(unidentified)
        counted_cards = len(counted) + len(counted_sealed)
        identified_total = len(cards) + len(sealed)
        coverage = counted_cards / max(detected_total, 1)
        conf_sum = sum(float((c.get("identification") or {}).get("confidence") or 0.0) for c in counted) + sum(
            float(s.get("confidence") or 0.0) for s in counted_sealed
        )
        avg_conf = conf_sum / counted_cards if counted_cards else 0.0
        # Low-confidence guesses never carry a dollar value.
        unidentified_potential = 0.0

        rating, label, tone = "add_price", "Add asking price", "slate"
        if detected_total == 0:
            rating, label, tone = "no_cards", "No cards found", "slate"
            headline = "No cards were detected. Try a closer, flatter photo."
        elif counted_cards == 0:
            sealed_unknown = any("sealed_not_confirmed" in ((u.get("quality") or {}).get("flags") or []) for u in unidentified)
            if sealed_unknown and not cards:
                rating, label, tone = "unclear", "Sealed product not confirmed", "amber"
                headline = "This looks like a sealed product, but the exact product was not confirmed. Add a straight photo of the front of the box."
            else:
                rating, label, tone = "unclear", "No cards identified yet", "amber"
                headline = "No cards passed the match threshold. Retake the photos closer and without glare."
        elif total_cost is None:
            rating, label, tone = "add_price", "Asking price needed", "slate"
            if placeholder_note:
                headline = (
                    f"Suggested offer: {_fmt_money(recommended)}. Enter the real asking price to judge the deal."
                    if recommended else "The listing price looks like a placeholder. Enter the real asking price to judge the deal."
                )
            else:
                headline = f"Suggested offer: {_fmt_money(recommended)}" if recommended else "No reliable resale value yet."
        elif net_total <= 0:
            rating, label, tone = "overpriced", "Overpriced at asking", "red"
            headline = "The asking price is above the estimated net resale value."
        elif total_cost <= 0:
            rating, label, tone = ("great", "Great deal", "lime") if profit and profit >= 25 else ("fair", "Free or near-free lot", "sky")
            headline = f"You could clear about {_fmt_money(profit)} after fees."
        elif profit is not None and roi_pct is not None:
            if profit > 0 and roi_pct >= 50 and profit >= 25:
                rating, label, tone = "great", "Great deal", "lime"
                headline = f"Strong margin. Open near {_fmt_money(opening)} and stay under {_fmt_money(max_offer)}."
            elif profit > 0 and roi_pct >= 25 and profit >= 10:
                rating, label, tone = "good", "Good deal", "sky"
                headline = f"Solid margin at asking. A fair counter is around {_fmt_money(recommended)}."
            elif profit >= 0:
                rating, label, tone = "fair", "Thin margin", "amber"
                headline = f"Not much room after fees. Negotiate toward {_fmt_money(recommended)}."
            else:
                rating, label, tone = "overpriced", "Overpriced at asking", "red"
                headline = f"Estimated loss of {_fmt_money(abs(profit))}. A profitable offer is around {_fmt_money(recommended)}."

        # Low coverage: positive ratings become "check first" rather than a confident buy signal.
        if rating in {"great", "good"} and (coverage < 0.55 or avg_conf < 0.60):
            rating, label, tone = "unclear", "Review before buying", "amber"
            if recommended:
                headline = f"Offer around {_fmt_money(recommended)} only after checking the unknown or uncertain cards."
            else:
                headline = "Too many cards are still unknown. Add clearer photos before making an offer."

        assumptions = [
            f"Market values are Near Mint prices. TCGplayer market is preferred; Cardmarket trend (EUR→USD at {self.recognizer.fx:.2f}) is the fallback.",
            f"Realistic resale = market × condition multiplier × {int(round(config.QUICK_SALE_FACTOR * 100))}% quick-sale factor.",
            f"Selling fees assume {config.SELL_FEE_RATE * 100:.2f}% + ${config.SELL_FEE_FIXED:.2f} per card sold.",
            f"Offer math targets a {int(round(target_roi * 100))}% return on total cost (item price + shipping) after fees.",
            "Automatic condition estimates never assume Near Mint. Verify valuable cards by hand before paying.",
            "Cards that could not be identified are excluded from totals. Low-confidence guesses show no dollar value until you confirm a match.",
        ]
        if sealed:
            assumptions.append("Sealed products use the TCGplayer market price from TCGCSV. Resale uses the same quick-sale factor and selling fees as cards.")
        if placeholder_note:
            assumptions.append("The listing price looks like a placeholder, so it is not used as the asking price. The offer is based on resale value only until you enter a real asking price.")
        if any("edition_uncertain" in ((c.get("identification") or {}).get("flags") or []) for c in counted):
            assumptions.append("At least one card has an uncertain edition. Its value uses the regular printing as a baseline and may be much higher or lower.")
        if public.get("duplicates"):
            assumptions.append("Repeated sightings across photos are counted once. Multiple copies in the same photo are counted separately.")
        if shipping:
            assumptions.append("Shipping is included in total cost and return on investment.")

        offer_message = ""
        if recommended:
            offer_message = (
                f"Hi! I looked through your listing. Based on recent market prices for the items I can see, "
                f"I'd like to offer {_fmt_money(recommended)} for the lot. I can pay cash and pick up at your convenience. Would that work?"
            )

        public["deal"] = {
            "rating": rating, "label": label, "tone": tone, "headline": headline,
            "recommended_offer": recommended, "opening_offer": opening, "max_offer": max_offer,
            "offer_message": offer_message,
            "total_market_value": market_total, "realistic_resale_value": resale_total,
            "estimated_fees": fees_total, "net_resale_value": net_total,
            "asking_price": money(price), "shipping_cost": money(shipping), "purchase_price": total_cost,
            "expected_profit": profit, "roi_percent": roi_pct,
            "identified_count": identified_total, "counted_count": counted_cards, "priced_count": priced_count,
            "detected_count": detected_total, "unidentified_count": len(unidentified),
            "sealed_count": len(sealed), "sealed_market_value": sealed_market_total,
            "coverage_percent": round(coverage * 100.0, 1),
            "unidentified_potential_value": unidentified_potential,
            "overall_confidence_percent": round(avg_conf * (0.55 + 0.45 * coverage) * 100.0, 1),
            "fee_rate_percent": round(config.SELL_FEE_RATE * 100.0, 2), "fee_fixed": config.SELL_FEE_FIXED,
            "quick_sale_factor_percent": round(config.QUICK_SALE_FACTOR * 100.0, 1),
            "target_roi_percent": round(target_roi * 100.0, 1),
            "assumptions": assumptions,
        }

    # ----------------------------------------------------------- annotations
    def _write_annotations(self, public: dict[str, Any], internal: dict[str, Any], outdir: Path) -> None:
        status_by_item: dict[str, str] = {}
        for c in public.get("cards") or []:
            ident = c.get("identification") or {}
            flags = ident.get("flags") or []
            status_by_item[c["item_id"]] = "review" if ("edition_uncertain" in flags or float(ident.get("confidence") or 0) < 0.62) else "identified"
        for s in public.get("sealed") or []:
            status_by_item[s["item_id"]] = "sealed"
        for u in public.get("unidentified") or []:
            status_by_item[u["item_id"]] = "scene" if "scene_not_split" in ((u.get("quality") or {}).get("flags") or []) else ("review" if u.get("candidates") else "unidentified")
        labels = {c["item_id"]: c.get("label", "?") for c in (public.get("cards") or []) + (public.get("sealed") or []) + (public.get("unidentified") or [])}
        by_photo: dict[int, list[dict[str, Any]]] = {}
        for reg in internal.get("regions") or []:
            by_photo.setdefault(int(reg["photo_index"]), []).append(reg)
        for photo in public.get("photos") or []:
            idx = int(photo["index"]) - 1
            orig_rel = (internal.get("orig_files") or {}).get(str(idx))
            if not orig_rel:
                continue
            p = outdir / orig_rel
            if not p.exists():
                continue
            img = cv2.imread(str(p), cv2.IMREAD_COLOR)
            if img is None:
                continue
            h, w = img.shape[:2]
            regs = []
            for reg in by_photo.get(idx, []):
                q = np.asarray(reg["quad"], dtype=np.float32) * np.array([w, h], dtype=np.float32)
                regs.append(
                    {
                        "quad": q, "status": status_by_item.get(reg["item_id"], "unidentified"),
                        "label": labels.get(reg["item_id"], "?"),
                    }
                )
            annotated = annotate_photo(img, regs)
            (outdir / "annotated" / f"photo_{idx + 1}.jpg").write_bytes(encode_jpg(annotated, 92))

    # -------------------------------------------------------------- records
    def _load_record(self, analysis_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self._records.get(analysis_id)
            if rec is not None:
                return rec
        state_path = config.ANALYSIS_DIR / analysis_id / "state.json"
        if state_path.exists():
            try:
                rec = json.loads(state_path.read_text(encoding="utf-8"))
                with self._lock:
                    self._records[analysis_id] = rec
                return rec
            except Exception:
                return None
        return None

    def _save_record(self, analysis_id: str, record: dict[str, Any]) -> None:
        outdir = config.ANALYSIS_DIR / analysis_id
        outdir.mkdir(parents=True, exist_ok=True)
        (outdir / "result.json").write_text(json.dumps(record["public"], ensure_ascii=False, indent=1), encoding="utf-8")
        (outdir / "state.json").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        with self._lock:
            self._records[analysis_id] = record

    # -------------------------------------------------------- manual override
    def override_item(
        self,
        analysis_id: str,
        item_id: str,
        *,
        match_card_id: str | None = None,
        condition: str | None = None,
        finish: str | None = None,
        edition: str | None = None,
    ) -> dict[str, Any]:
        rec = self._load_record(analysis_id)
        if not rec:
            raise KeyError("Analysis not found.")
        public: dict[str, Any] = rec["public"]
        internal: dict[str, Any] = rec["internal"]
        outdir = config.ANALYSIS_DIR / analysis_id
        fx = float(internal.get("fx") or self.catalog.get_eur_usd()[0])
        self.recognizer.fx = fx

        target_kind = None
        target = None
        for c in public.get("cards") or []:
            if c.get("item_id") == item_id:
                target, target_kind = c, "card"
                break
        if target is None:
            for u in public.get("unidentified") or []:
                if u.get("item_id") == item_id:
                    target, target_kind = u, "unidentified"
                    break
        if target is None:
            raise KeyError("Card item not found in this analysis.")

        cond_override = condition.upper().strip() if condition else None
        if cond_override and cond_override not in CONDITIONS:
            raise ValueError("Condition must be one of NM, LP, MP, HP, DMG.")
        fin_override = finish or None
        ed_override = edition or None
        int_item = (internal.get("items") or {}).get(item_id) or {}
        if int_item.get("kind") in {"scene", "sealed_unknown"} and match_card_id:
            raise ValueError("This photo was not split into cards. Crop the card manually or upload a closer photo.")

        if match_card_id:
            if not self.catalog.get_compact(match_card_id):
                raise ValueError("Selected catalog card was not found.")
            if ed_override:
                mdetail = self.catalog.get_detail(match_card_id) or {}
                valid_ed = {o["key"] for o in edition_options(mdetail, fx, fin_override)}
                if ed_override not in valid_ed:
                    raise ValueError("That edition is not listed for this card.")
            crop_path = outdir / "crops" / f"{item_id}.jpg"
            if not crop_path.exists():
                raise ValueError("The saved card crop is missing. Run the analysis again.")
            crop = cv2.imread(str(crop_path), cv2.IMREAD_COLOR)
            if crop is None:
                raise ValueError("The saved card crop could not be opened.")
            tokens = int_item.get("tokens") or (target.get("identification", {}).get("evidence", {}) or {}).get("tokens") or target.get("evidence", {}).get("tokens") or []
            quality = int_item.get("quality") or target.get("quality") or {}
            ai_hint = int_item.get("ai_hint")
            prev = target.get("identification", {}).get("candidates") if target_kind == "card" else target.get("candidates")
            previous = prev if isinstance(prev, list) else (int_item.get("candidates_public") or [])
            r = self.recognizer.recognize(
                crop, tokens, quality, ai_hint, forced_card_id=match_card_id,
                finish_override=fin_override, edition_override=ed_override, condition_override=cond_override,
                previous_candidates=previous, corrected=True,
                source_context=str(internal.get("context") or "listing"),
            )
            best = dict(r["best"])
            pricing = best.pop("pricing", None)
            best.pop("candidates", None)
            best["candidates"] = [RecognitionEngine.public_candidate(c) for c in r["candidates"][:6]]
            if target_kind == "card":
                target["identification"] = best
                target["pricing"] = pricing
                target["reference_url"] = best.get("image_url") or ""
                target["counted"] = True
            else:
                new_card = {
                    "item_id": item_id, "label": target.get("label"), "photo_id": target.get("photo_id"),
                    "photo_index": target.get("photo_index"), "box": target.get("box"), "quad": target.get("quad"),
                    "crop_url": target.get("crop_url"), "enhanced_url": target.get("enhanced_url"),
                    "reference_url": best.get("image_url") or "",
                    "identified": True, "identification": best, "pricing": pricing,
                    "quality": target.get("quality") or {}, "counted": True,
                    "duplicate": {"group_id": None, "status": "unique", "counted": True, "occurrences": 1, "note": ""},
                }
                public["unidentified"] = [u for u in public.get("unidentified") or [] if u.get("item_id") != item_id]
                public.setdefault("cards", []).append(new_card)
            # Keep the manual context for later switches.
            rec.setdefault("internal", {}).setdefault("items", {}).setdefault(item_id, {})["manual"] = True
        else:
            # Condition and/or finish change on an already identified card.
            if target_kind != "card":
                raise ValueError("Choose a matching catalog card before changing condition or finish.")
            ident = target["identification"]
            detail = self.catalog.get_detail(ident["card_id"])
            if not detail:
                raise ValueError("Card details are not available.")
            variant = ident.get("variant") or {}
            if fin_override:
                valid = {o["key"] for o in finish_options(detail, fx)}
                if fin_override not in valid:
                    raise ValueError("That printing finish is not available for this card.")
                variant["finish_key"] = fin_override
                variant["finish_label"] = next((o["label"] for o in finish_options(detail, fx) if o["key"] == fin_override), fin_override)
                variant["finish_uncertain"] = False
                ident["flags"] = [f for f in (ident.get("flags") or []) if f != "finish_uncertain"]
                ident["selected_finish"] = variant["finish_key"]
                ident["selected_finish_label"] = variant["finish_label"]
            if ed_override:
                eopts = edition_options(detail, fx, variant.get("finish_key"))
                match = next((o for o in eopts if o["key"] == ed_override), None)
                if not match:
                    raise ValueError("That edition is not listed for this card.")
                variant["edition_key"] = match["key"]
                variant["edition_label"] = match["label"]
                variant["edition_uncertain"] = False
                ident["flags"] = [f for f in (ident.get("flags") or []) if f != "edition_uncertain"]
                ident["selected_edition"] = variant["edition_key"]
                ident["selected_edition_label"] = variant["edition_label"]
                ident.setdefault("scores", {})["edition"] = 0.99
            if cond_override:
                hints = (ident.get("evidence") or {}).get("hints") or {}
                cond = estimate_condition(target.get("quality") or {}, detail, hints, None, cond_override)
                ident["condition"] = cond
                ident.setdefault("scores", {})["condition"] = cond["confidence"]
            ident["variant"] = variant
            new_pricing = build_card_pricing(detail, variant["finish_key"], variant["edition_key"], ident["condition"]["code"], fx)
            target["pricing"] = new_pricing
            ident["confirmed"] = True
            ident["corrected"] = True
            ident["model_source"] = "manual"
            ident["flags"] = list(dict.fromkeys((ident.get("flags") or []) + ["manually_corrected"]))
            for cand in ident.get("candidates") or []:
                if cand.get("card_id") == ident.get("card_id"):
                    cand["selected_finish"] = variant["finish_key"]
                    cand["selected_finish_label"] = variant["finish_label"]
                    cand["selected_edition"] = variant.get("edition_key")
                    cand["selected_edition_label"] = variant.get("edition_label")
                    cand["market_value"] = new_pricing.get("market_value")
                    cand["price_source"] = new_pricing.get("price_source")
                    cand["confidence"] = max(0.99, float(cand.get("confidence") or 0))

        self._dedupe_and_value(public, internal)
        self._write_annotations(public, internal, outdir)
        self._save_record(analysis_id, rec)
        return public


def _fmt_money(value: float | int | None) -> str:
    if value is None:
        return "—"
    if abs(float(value) - round(float(value))) < 0.005:
        return f"${float(value):,.0f}"
    return f"${float(value):,.2f}"
