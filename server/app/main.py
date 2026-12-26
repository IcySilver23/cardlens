from __future__ import annotations

import json
import logging
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import cv2
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config
from .catalog import Catalog
from .jobs import JobManager
from .listing import download_remote_image, import_listing
from .price_guard import (
    is_free_price_text,
    placeholder_input_error,
    placeholder_price_reason,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("cardlens.api")

app = FastAPI(title="CardLens API", version="0.1.0", description="Pokémon card lot analyzer for marketplace listings.")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

catalog = Catalog()
jobs = JobManager(catalog)

BOOT: dict[str, Any] = {
    "catalog": "starting",
    "catalog_error": None,
    "sealed": "not_started",
    "sealed_error": None,
    "ocr": "not_started",
    "embeddings": "not_started",
    "embeddings_error": None,
}
_boot_lock = threading.Lock()
_boot_started = False


def _bootstrap() -> None:
    global _boot_started
    with _boot_lock:
        if _boot_started:
            return
        _boot_started = True
    try:
        BOOT["catalog"] = "syncing"
        if catalog.count() < 1000:
            result = catalog.sync_catalog(force=True)
            if not result.get("ok"):
                BOOT["catalog_error"] = result.get("error") or "Catalog sync failed."
                BOOT["catalog"] = "error"
            else:
                BOOT["catalog"] = "ready"
        else:
            BOOT["catalog"] = "ready"
    except Exception as exc:
        BOOT["catalog_error"] = str(exc)[:300]
        BOOT["catalog"] = "error"
        log.warning("Catalog bootstrap failed: %s", exc)

    try:
        BOOT["sealed"] = "syncing"
        sealed_result = catalog.sync_sealed(force=False)
        BOOT["sealed"] = "ready" if sealed_result.get("ok") else "error"
        BOOT["sealed_error"] = sealed_result.get("error")
        if not sealed_result.get("ok"):
            log.warning("Sealed product sync failed: %s", sealed_result.get("error"))
    except Exception as exc:
        BOOT["sealed"] = "error"
        BOOT["sealed_error"] = str(exc)[:300]
        log.warning("Sealed product sync failed: %s", exc)

    try:
        BOOT["ocr"] = "loading"
        BOOT["ocr"] = "ready" if jobs.ocr.available else "unavailable"
    except Exception as exc:
        BOOT["ocr"] = "unavailable"
        log.warning("OCR bootstrap failed: %s", exc)

    if config.EMBEDDINGS_ENABLED:
        try:
            BOOT["embeddings"] = "loading"
            ok = jobs.matcher.embeddings_available
            BOOT["embeddings"] = "ready" if ok else "unavailable"
        except Exception as exc:
            BOOT["embeddings"] = "unavailable"
            BOOT["embeddings_error"] = str(exc)[:300]
            log.warning("Embedding bootstrap failed: %s", exc)
    else:
        BOOT["embeddings"] = "disabled"


@app.on_event("startup")
def _startup() -> None:
    threading.Thread(target=_bootstrap, daemon=True, name="cardlens-bootstrap").start()


app.mount("/files", StaticFiles(directory=str(config.DATA_DIR)), name="files")


# ------------------------------------------------------------------ models
class ImportRequest(BaseModel):
    url: str


class AnalyzeLinkRequest(BaseModel):
    url: str
    title: str = ""
    listing_price: str | None = None
    shipping_cost: str | None = None


class OverrideRequest(BaseModel):
    match_card_id: str | None = None
    condition: str | None = None
    finish: str | None = None
    edition: str | None = None


# ------------------------------------------------------------------- misc
@app.get("/")
def root():
    index = config.WEB_DIR / "index.html"
    if index.is_file():
        return FileResponse(index)
    return {"service": "CardLens API", "docs": "/docs", "status": "/api/status"}


@app.get("/health")
def health() -> dict[str, Any]:
    return {"ok": True}


@app.get("/api/status")
def status() -> dict[str, Any]:
    count = 0
    try:
        count = catalog.count()
    except Exception:
        pass
    catalog_state = BOOT["catalog"]
    if count > 1000 and catalog_state in {"starting", "syncing"}:
        catalog_state = "ready"
    return {
        "ok": True,
        "service": "CardLens",
        "version": app.version,
        "catalog": {
            "state": catalog_state,
            "ready": count > 1000,
            "cards": count,
            "source": catalog.get_meta("catalog_source"),
            "synced_at": catalog.get_meta("catalog_synced_at"),
            "error": BOOT.get("catalog_error"),
        },
        "sealed": {
            "state": BOOT.get("sealed"), "products": (catalog.sealed_count() if BOOT.get("sealed") == "ready" else 0),
            "source": catalog.get_meta("sealed_source"), "synced_at": catalog.get_meta("sealed_synced_at"),
            "error": BOOT.get("sealed_error"),
        },
        "ocr": {"state": BOOT.get("ocr"), "engine": "RapidOCR ONNX (local)"},
        "embeddings": {
            "state": BOOT.get("embeddings"), "model": config.EMBEDDING_MODEL if config.EMBEDDINGS_ENABLED else None,
            "local": True, "error": BOOT.get("embeddings_error"),
        },
        "vision_ai": {
            "enabled": bool(config.VISION_ENABLED), "model": config.VISION_MODEL if config.VISION_ENABLED else None,
            "provider": "OpenAI-compatible vision endpoint (Baseten by default)",
            "optional": True,
        },
        "pricing": {
            "connected": ["TCGplayer (via TCGdex)", "Cardmarket (via TCGdex)", "TCGplayer sealed products (via TCGCSV)"],
            "sold_listings": "eBay Marketplace Insights or PriceCharting credentials needed",
            "ebay_sold_enabled": config.EBAY_SOLD_ENABLED, "pricecharting_enabled": config.PRICECHARTING_ENABLED,
        },
        "limits": {"max_photos": config.MAX_PHOTOS, "max_cards": config.MAX_CARDS_PER_JOB, "max_upload_mb": config.MAX_UPLOAD_BYTES // (1024 * 1024)},
        "assumptions": {
            "fee_rate_percent": round(config.SELL_FEE_RATE * 100, 2), "fee_fixed": config.SELL_FEE_FIXED,
            "quick_sale_factor": config.QUICK_SALE_FACTOR, "target_roi_percent": round(config.TARGET_ROI * 100, 1),
        },
    }


# ------------------------------------------------------------------ cards
@app.get("/api/cards/search")
def card_search(q: str = Query("", min_length=0, max_length=80), limit: int = Query(20, ge=1, le=50)) -> dict[str, Any]:
    if catalog.count() == 0:
        return {"results": [], "catalog_ready": False}
    try:
        results = catalog.search(q, limit)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Card search failed: {exc}")
    return {"results": results, "catalog_ready": True}


@app.get("/api/cards/{card_id}")
def card_detail(card_id: str) -> dict[str, Any]:
    compact = catalog.get_compact(card_id)
    if not compact:
        raise HTTPException(status_code=404, detail="Card not found.")
    detail = catalog.get_detail(card_id) or {}
    compact["detail"] = detail
    return compact


# ----------------------------------------------------------------- import
@app.post("/api/import")
def api_import(body: ImportRequest) -> dict[str, Any]:
    return import_listing(body.url)


# ---------------------------------------------------------------- analyze
def _parse_optional_money(value: str | None, field: str, *, guard_placeholder: bool = False) -> float | None:
    if value is None:
        return None
    raw = str(value).strip()
    if raw == "":
        return None
    if guard_placeholder and is_free_price_text(raw):
        raise HTTPException(status_code=400, detail=placeholder_input_error("free"))
    s = raw.replace("$", "").replace(",", "")
    try:
        f = float(s)
    except Exception:
        if guard_placeholder:
            raise HTTPException(status_code=400, detail=f"{field} must be a real dollar amount.")
        raise HTTPException(status_code=400, detail=f"{field} must be a number.")
    if f < 0 or f > 1_000_000:
        raise HTTPException(status_code=400, detail=f"{field} must be between 0 and 1,000,000.")
    if guard_placeholder:
        reason = placeholder_price_reason(f)
        if reason:
            raise HTTPException(status_code=400, detail=placeholder_input_error(reason))
    return round(f, 2)


VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".webm", ".avi", ".mkv", ".3gp"}


def _extract_video_frames(src: Path, outdir: Path, index: int, max_frames: int = 6) -> list[str]:
    """Sample evenly spaced frames from an uploaded listing video with OpenCV."""
    cap = cv2.VideoCapture(str(src))
    if not cap.isOpened():
        return []
    out: list[str] = []
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        if total > 0 and fps > 0.1 and total / fps < 3600:
            duration = total / fps
            count = min(max_frames, max(2, min(6, int(duration // 2) + 1)))
            for k in range(count):
                t = duration * (k + 0.5) / count
                cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
                ok, frame = cap.read()
                if not ok or frame is None:
                    continue
                h, w = frame.shape[:2]
                if max(h, w) > 1900:
                    scale = 1900.0 / max(h, w)
                    frame = cv2.resize(frame, (int(w * scale), int(h * scale)))
                dest = outdir / f"video_{index}_{k + 1}.jpg"
                cv2.imwrite(str(dest), frame, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
                out.append(str(dest))
        else:
            # Unknown length: walk the first ~30 seconds, taking every 15th frame.
            step = 15
            n = 0
            saved = 0
            while n < 900:
                ok, frame = cap.read()
                if not ok or frame is None:
                    break
                if n % step == 0 and saved < max_frames:
                    h, w = frame.shape[:2]
                    if max(h, w) > 1900:
                        scale = 1900.0 / max(h, w)
                        frame = cv2.resize(frame, (int(w * scale), int(h * scale)))
                    dest = outdir / f"video_{index}_{saved + 1}.jpg"
                    cv2.imwrite(str(dest), frame, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
                    out.append(str(dest))
                    saved += 1
                n += 1
    finally:
        cap.release()
    return out


def _save_upload(upload: UploadFile, dest: Path) -> int:
    total = 0
    with dest.open("wb") as f:
        while True:
            chunk = upload.file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > config.MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail=f"{upload.filename or 'A photo'} is larger than {config.MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
            f.write(chunk)
    return total


@app.post("/api/analyze", status_code=202)
async def api_analyze(
    photos: list[UploadFile] = File(default=[]),
    listing_url: str = Form(""),
    title: str = Form(""),
    listing_price: str = Form(""),
    shipping_cost: str = Form(""),
    notes: str = Form(""),
    image_urls: str = Form(""),
) -> dict[str, Any]:
    if BOOT.get("catalog") == "error" and catalog.count() == 0:
        raise HTTPException(status_code=503, detail="The card catalog is not ready. Check the server's internet connection and restart it.")
    price = _parse_optional_money(listing_price, "Listing price", guard_placeholder=True)
    shipping = _parse_optional_money(shipping_cost, "Shipping cost")
    upload_dir = config.UPLOAD_DIR / uuid.uuid4().hex[:16]
    upload_dir.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []
    note_list: list[str] = []
    if notes.strip():
        note_list.append(notes.strip()[:400])

    for i, upload in enumerate(photos or []):
        if i >= config.MAX_PHOTOS:
            note_list.append(f"Only the first {config.MAX_PHOTOS} uploaded photos were used.")
            break
        raw_suffix = Path(upload.filename or f"photo_{i + 1}.jpg").suffix.lower()
        is_video = raw_suffix in VIDEO_SUFFIXES or str(upload.content_type or "").lower().startswith("video/")
        suffix = raw_suffix if (raw_suffix in {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".bmp", ".tif", ".tiff"} or is_video) else (".mp4" if is_video else ".jpg")
        dest = upload_dir / f"upload_{i + 1}{suffix}"
        _save_upload(upload, dest)
        if dest.stat().st_size == 0:
            note_list.append(f"Uploaded file {i + 1} was empty and skipped.")
            continue
        if is_video:
            frames = _extract_video_frames(dest, upload_dir, i + 1)
            if not frames:
                note_list.append(f"Could not read frames from video {i + 1} ({upload.filename or 'video'}). Upload screenshots from the video or use MP4/MOV.")
                continue
            room = max(0, config.MAX_PHOTOS - len(paths))
            use = frames[:room]
            paths.extend(use)
            note_list.append(f"Video {i + 1} ({upload.filename or 'video'}): analyzed {len(use)} sampled frame(s).")
            if len(paths) >= config.MAX_PHOTOS:
                break
        else:
            paths.append(str(dest))

    if image_urls.strip():
        try:
            urls = json.loads(image_urls)
            if not isinstance(urls, list):
                raise ValueError
        except Exception:
            raise HTTPException(status_code=400, detail="image_urls must be a JSON list of URLs.")
        for j, u in enumerate(urls[: config.MAX_REMOTE_IMAGES]):
            if len(paths) >= config.MAX_PHOTOS:
                note_list.append(f"Only the first {config.MAX_PHOTOS} photos were used.")
                break
            if not isinstance(u, str):
                continue
            try:
                _, data = download_remote_image(u)
                if len(data) > config.MAX_UPLOAD_BYTES:
                    raise ValueError("Remote image is too large.")
                dest = upload_dir / f"remote_{j + 1}.jpg"
                dest.write_bytes(data)
                paths.append(str(dest))
            except Exception as exc:
                note_list.append(f"A listing photo could not be downloaded: {str(exc)[:120]}")
    if not paths:
        raise HTTPException(status_code=400, detail="Add at least one listing photo or screenshot.")
    if len(paths) > config.MAX_PHOTOS:
        paths = paths[: config.MAX_PHOTOS]
    result = jobs.create_job(
        paths, listing_url=listing_url.strip()[:600], title=title.strip()[:200],
        listing_price=price, shipping_cost=shipping, notes=note_list,
    )
    return result


@app.post("/api/analyze-link")
def api_analyze_link(body: AnalyzeLinkRequest) -> dict[str, Any]:
    """One-step link flow: read the public listing, collect its photos and start a job."""
    if BOOT.get("catalog") == "error" and catalog.count() == 0:
        raise HTTPException(status_code=503, detail="The card catalog is not ready. Check the server's internet connection and restart it.")
    raw_url = str(body.url or "").strip()
    if not raw_url:
        return {"ok": False, "blocked": False, "message": "Paste a Facebook Marketplace link first.", "url": "", "images": []}
    # Validate any manual override before the slower import and download work.
    price_override = _parse_optional_money(body.listing_price, "Listing price", guard_placeholder=True)
    shipping = _parse_optional_money(body.shipping_cost, "Shipping cost") or 0.0
    imported = import_listing(raw_url)
    link = str(imported.get("url") or raw_url)
    if not imported.get("ok") or not imported.get("images"):
        return {
            "ok": False, "blocked": bool(imported.get("blocked")),
            "url": link, "title": imported.get("title") or "", "price": imported.get("price"),
            "price_placeholder": bool(imported.get("price_placeholder")), "price_note": imported.get("price_note") or "",
            "message": imported.get("message") or "Facebook did not share this listing publicly. Add photos or screenshots instead.",
            "images": [],
        }
    upload_dir = config.UPLOAD_DIR / uuid.uuid4().hex[:16]
    upload_dir.mkdir(parents=True, exist_ok=True)
    image_urls = [u for u in (imported.get("images") or []) if isinstance(u, str)][: min(config.MAX_REMOTE_IMAGES, config.MAX_PHOTOS)]
    saved: dict[int, Path] = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(download_remote_image, u): (i, u) for i, u in enumerate(image_urls)}
        for fut in as_completed(futures):
            i, _u = futures[fut]
            try:
                _, data = fut.result()
                if not data or len(data) > config.MAX_UPLOAD_BYTES:
                    continue
                dest = upload_dir / f"remote_{i + 1}.jpg"
                dest.write_bytes(data)
                saved[i] = dest
            except Exception:
                continue
    paths = [str(saved[i]) for i in sorted(saved)]
    if not paths:
        return {
            "ok": False, "blocked": False, "url": link,
            "title": imported.get("title") or "", "price": imported.get("price"),
            "price_placeholder": bool(imported.get("price_placeholder")), "price_note": imported.get("price_note") or "",
            "message": "Facebook shared the listing page, but its photos could not be downloaded. Add screenshots or photos of the listing instead.",
            "images": [],
        }
    notes: list[str] = []
    failed = len(image_urls) - len(paths)
    if failed > 0:
        notes.append(f"{failed} listing photo(s) could not be downloaded. The rest were analyzed.")
    notes.append(f"Imported automatically from the listing link ({len(paths)} photo(s)).")
    imported_placeholder = bool(imported.get("price_placeholder")) and price_override is None
    if imported_placeholder:
        notes.append(imported.get("price_note") or "The listing price looks like a placeholder, not a real asking price. Enter the real asking price to judge the deal.")
    listed_price = price_override if price_override is not None else imported.get("price")
    title = (body.title or "").strip()[:200] or str(imported.get("title") or "").strip()[:200] or "Marketplace card lot"
    job = jobs.create_job(
        paths, listing_url=str(imported.get("final_url") or link), title=title,
        listing_price=listed_price, shipping_cost=shipping, notes=notes,
    )
    return {
        "ok": True, "blocked": False, "url": link, "title": title, "price": listed_price,
        "price_placeholder": imported_placeholder, "price_note": imported.get("price_note") or "" if imported_placeholder else "",
        "photos_used": len(paths),
        "message": f"Found {len(paths)} listing photo(s). Starting the analysis.",
        **job,
    }


@app.post("/api/demo", status_code=202)
def api_demo() -> dict[str, Any]:
    manifest_path = config.DEMO_DIR / "demo_manifest.json"
    if not manifest_path.exists():
        raise HTTPException(status_code=503, detail="Demo photos are not built yet. Run server/scripts/build_demo.py.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = [config.DEMO_DIR / f for f in manifest.get("photos") or []]
    missing = [str(f) for f in files if not f.exists()]
    if missing or not files:
        raise HTTPException(status_code=503, detail="Demo photos are missing.")
    return jobs.create_job(
        [str(f) for f in files], listing_url=manifest.get("listing_url") or "https://www.facebook.com/marketplace/item/demo",
        title=manifest.get("title") or "Demo Pokémon card lot",
        listing_price=manifest.get("listing_price"), shipping_cost=manifest.get("shipping_cost", 0),
        notes=["Built-in sample lot. These photos are synthetic and for testing only."], demo=True,
    )


# ------------------------------------------------------------------- jobs
@app.get("/api/jobs/{job_id}")
def api_job(job_id: str) -> dict[str, Any]:
    job = jobs.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    return job


@app.get("/api/analyses/{analysis_id}")
def api_analysis(analysis_id: str) -> dict[str, Any]:
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", analysis_id):
        raise HTTPException(status_code=400, detail="Invalid analysis id.")
    result = jobs.get_result(analysis_id)
    if not result:
        raise HTTPException(status_code=404, detail="Analysis not found.")
    return result


@app.patch("/api/analyses/{analysis_id}/cards/{item_id}")
def api_override(analysis_id: str, item_id: str, body: OverrideRequest) -> dict[str, Any]:
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", analysis_id) or not re.fullmatch(r"[A-Za-z0-9_\-]+", item_id):
        raise HTTPException(status_code=400, detail="Invalid identifier.")
    if not any(v is not None for v in (body.match_card_id, body.condition, body.finish, body.edition)):
        raise HTTPException(status_code=400, detail="Nothing to change.")
    try:
        return jobs.override_item(
            analysis_id, item_id, match_card_id=body.match_card_id,
            condition=body.condition, finish=(body.finish or None), edition=(body.edition or None),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip("'"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/analyses/{analysis_id}/offer-message")
def api_offer_message(analysis_id: str) -> dict[str, Any]:
    result = jobs.get_result(analysis_id)
    if not result:
        raise HTTPException(status_code=404, detail="Analysis not found.")
    return {"message": (result.get("deal") or {}).get("offer_message") or ""}


# ------------------------------------------------------------------- web site
# Serve the exported Expo web app when it exists. Unknown paths fall back to
# index.html so client-side routes such as /results/<id> reload correctly.
@app.get("/{full_path:path}", include_in_schema=False)
def web_app(full_path: str):
    index = config.WEB_DIR / "index.html"
    if not index.is_file() or full_path.startswith(("api/", "files/")):
        raise HTTPException(status_code=404, detail="Not found.")
    candidate = (config.WEB_DIR / full_path).resolve()
    try:
        candidate.relative_to(config.WEB_DIR)
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found.")
    if candidate.is_file():
        return FileResponse(candidate)
    return FileResponse(index)
