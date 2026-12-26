from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

SERVER_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = SERVER_DIR.parent
load_dotenv(ROOT_DIR / ".env")

DATA_DIR = Path(os.getenv("CARDLENS_DATA_DIR", str(SERVER_DIR / "data"))).resolve()
UPLOAD_DIR = DATA_DIR / "uploads"
ANALYSIS_DIR = DATA_DIR / "analyses"
CACHE_DIR = DATA_DIR / "cache"
REF_CACHE_DIR = CACHE_DIR / "refs"
MODEL_CACHE_DIR = CACHE_DIR / "models"
DEMO_DIR = SERVER_DIR / "demo_assets"
DB_PATH = Path(os.getenv("CARDLENS_DB", str(DATA_DIR / "cardlens.sqlite3")))
# Exported Expo web build. When present, the server hosts the site at the same origin as the API.
WEB_DIR = Path(os.getenv("CARDLENS_WEB_DIR", str(SERVER_DIR / "web"))).resolve()

for _dir in (DATA_DIR, UPLOAD_DIR, ANALYSIS_DIR, CACHE_DIR, REF_CACHE_DIR, MODEL_CACHE_DIR):
    _dir.mkdir(parents=True, exist_ok=True)

# Card data. TCGdex needs no key. PokemonTCG is a deprecated fallback for tournament data.
TCGDEX_API = os.getenv("TCGDEX_API", "https://api.tcgdex.net/v2/en").rstrip("/")
POKEMONTCG_API = os.getenv("POKEMONTCG_API", "https://api.pokemontcg.io/v2").rstrip("/")
POKEMONTCG_API_KEY = os.getenv("POKEMONTCG_API_KEY", "").strip()
CATALOG_URL = os.getenv(
    "CARDLENS_CATALOG_URL",
    "https://raw.githubusercontent.com/posmap-japan/p-collector-card-db/main/card_db/card_db_en.json",
).strip()
TCGCSV_API = os.getenv("TCGCSV_API", "https://tcgcsv.com/tcgplayer").rstrip("/")
HTTP_USER_AGENT = "CardLens/1.0 (local Pokemon card listing analyzer)"

# Optional multimodal AI. Baseten Model APIs are OpenAI-compatible.
VISION_API_KEY = (os.getenv("VISION_API_KEY") or os.getenv("BASETEN_API_KEY") or "").strip()
VISION_BASE_URL = (
    os.getenv("VISION_BASE_URL")
    or os.getenv("BASETEN_API_URL")
    or "https://inference.baseten.co/v1"
).rstrip("/")
VISION_MODEL = (
    os.getenv("VISION_MODEL")
    or os.getenv("BASETEN_MODEL_ID")
    or "zai-org/GLM-5.3-Flash"
).strip()
VISION_ENABLED = bool(VISION_API_KEY)
VISION_TIMEOUT = float(os.getenv("VISION_TIMEOUT", "70"))

# Local image embeddings (CLIP ViT-B/32 vision, ONNX).
EMBEDDINGS_ENABLED = os.getenv("CARDLENS_EMBEDDINGS", "1").lower() not in {"0", "false", "off", "no"}
EMBEDDING_MODEL = os.getenv("CARDLENS_EMBEDDING_MODEL", "Qdrant/clip-ViT-B-32-vision")
EMBEDDING_MAX_AGE_DAYS = int(os.getenv("CARDLENS_EMBEDDING_MAX_AGE_DAYS", "30"))

# Valuation assumptions. All are shown in the API response so the app can explain them.
SELL_FEE_RATE = float(os.getenv("SELL_FEE_RATE", "0.1325"))
SELL_FEE_FIXED = float(os.getenv("SELL_FEE_FIXED", "0.30"))
QUICK_SALE_FACTOR = float(os.getenv("QUICK_SALE_FACTOR", "0.92"))
TARGET_ROI = float(os.getenv("TARGET_ROI", "0.30"))
OFFER_OPENING_FACTOR = float(os.getenv("OFFER_OPENING_FACTOR", "0.82"))
OFFER_RECOMMENDED_FACTOR = float(os.getenv("OFFER_RECOMMENDED_FACTOR", "0.92"))
DEFAULT_EUR_USD = float(os.getenv("EUR_USD_FALLBACK", "1.08"))
EBAY_SOLD_ENABLED = bool(os.getenv("EBAY_ACCESS_TOKEN"))
PRICECHARTING_ENABLED = bool(os.getenv("PRICECHARTING_TOKEN"))

# Processing limits.
MAX_PHOTOS = int(os.getenv("CARDLENS_MAX_PHOTOS", "12"))
MAX_CARDS_PER_JOB = int(os.getenv("CARDLENS_MAX_CARDS", "60"))
MAX_UPLOAD_BYTES = int(os.getenv("CARDLENS_MAX_UPLOAD_MB", "20")) * 1024 * 1024
MAX_REMOTE_IMAGES = 10
IDENTIFY_THRESHOLD = float(os.getenv("CARDLENS_IDENTIFY_THRESHOLD", "0.52"))
