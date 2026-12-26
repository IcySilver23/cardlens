from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from typing import Any, Iterable

import httpx

from . import config


def ascii_norm(value: Any) -> str:
    """Lowercase, ASCII-only key used for fuzzy comparisons."""
    text = str(value or "").lower()
    text = (
        text.replace("♀", "f").replace("♂", "m")
        .replace("é", "e").replace("è", "e").replace("ê", "e")
        .replace("á", "a").replace("í", "i").replace("ó", "o").replace("ú", "u")
    )
    return re.sub(r"[^a-z0-9]+", "", text)


def number_norm(value: Any) -> str:
    raw = str(value or "").upper().strip()
    raw = raw.split("/")[0].strip()
    m = re.match(r"^([A-Z]*)[ -]?0*(\d+)([A-Z]*)$", raw)
    if m:
        return f"{m.group(1)}{int(m.group(2))}{m.group(3)}"
    return re.sub(r"[^A-Z0-9]", "", raw)


def card_image_url(image_base: str | None, size: str = "high") -> str:
    if not image_base:
        return ""
    base = image_base.rstrip("/")
    if base.endswith((".webp", ".png", ".jpg", ".jpeg")):
        return base
    return f"{base}/{size}.webp"


SCHEMA = """
CREATE TABLE IF NOT EXISTS cards (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    name_norm TEXT NOT NULL,
    set_id TEXT NOT NULL,
    set_name TEXT NOT NULL,
    set_series TEXT,
    number TEXT,
    number_norm TEXT,
    image_base TEXT,
    rarity TEXT,
    category TEXT,
    hp INTEGER,
    types TEXT,
    release_date TEXT,
    set_total INTEGER,
    set_official INTEGER,
    set_code TEXT,
    detail_json TEXT,
    detail_fetched_at REAL,
    pricing_json TEXT,
    pricing_fetched_at REAL
);
CREATE INDEX IF NOT EXISTS idx_cards_name_norm ON cards(name_norm);
CREATE INDEX IF NOT EXISTS idx_cards_set ON cards(set_id);
CREATE INDEX IF NOT EXISTS idx_cards_number ON cards(number_norm);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS sealed_products (
    product_id INTEGER PRIMARY KEY,
    group_id INTEGER,
    group_name TEXT,
    name TEXT NOT NULL,
    name_norm TEXT NOT NULL,
    name_tokens TEXT,
    image_url TEXT,
    product_url TEXT,
    market_price REAL,
    low_price REAL,
    mid_price REAL,
    high_price REAL,
    price_subtype TEXT,
    upc TEXT,
    updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_sealed_group ON sealed_products(group_id);
CREATE INDEX IF NOT EXISTS idx_sealed_name ON sealed_products(name_norm);
"""

SEALED_NAME_RE = re.compile(
    r"booster|bundle|elite trainer|\betb\b|collection|\btin\b|blister|binder|display|"
    r"\bcase\b|\bdeck\b|premium|poster|sticker|tech sticker|\bbox\b|\bpack\b|"
    r"portfolio|sealed|starter|trainer kit|gift box",
    re.I,
)
_SEALED_TOKEN_STOP = {
    "pokemon", "tcg", "trading", "card", "cards", "game", "the", "of", "and", "for",
    "set", "series", "english", "version", "new", "sealed", "product", "products",
    "me", "ex", "sv", "swsh", "sm", "xy", "bw", "hgss", "dp", "pl", "exl",
}


def sealed_tokens(text: Any) -> list[str]:
    """Distinctive words used to match OCR text and listing titles to sealed products."""
    out: list[str] = []
    for word in re.findall(r"[a-z0-9]+", str(text or "").lower()):
        word = re.sub(r"^(\d+)(st|nd|rd|th)$", r"\1", word)
        if word in _SEALED_TOKEN_STOP or len(word) < 2:
            continue
        if word.isdigit() and len(word) > 5:
            continue
        if word not in out:
            out.append(word)
    return out


class Catalog:
    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = str(db_path or config.DB_PATH)
        self._sync_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._client = httpx.Client(
            timeout=30,
            follow_redirects=True,
            headers={"User-Agent": config.HTTP_USER_AGENT, "Accept": "application/json"},
        )
        self._names_lock = threading.Lock()
        self._names: list[tuple[str, str]] | None = None
        self._names_count = -1
        self._failed_detail: dict[str, float] = {}
        self._init()

    # ------------------------------------------------------------------ sqlite
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def count(self) -> int:
        with self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM cards").fetchone()[0])

    def get_meta(self, key: str, default: Any = None) -> Any:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return row["value"]

    def set_meta(self, key: str, value: Any) -> None:
        with self._write_lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value)),
            )

    # ------------------------------------------------------------------- sync
    def sync_catalog(self, force: bool = False) -> dict[str, Any]:
        """Download the compact TCGdex-derived catalog. Safe to call repeatedly."""
        with self._sync_lock:
            if not force and self.count() > 1000:
                return {"ok": True, "cards": self.count(), "skipped": True, "source": self.get_meta("catalog_source")}
            started = time.time()
            sets = self._fetch_sets()
            cards = self._fetch_compact_cards()
            if not cards:
                return {"ok": False, "error": "Could not download the card catalog.", "cards": self.count()}
            rows = []
            for c in cards:
                name = str(c.get("name") or c.get("n") or "").strip()
                set_id = str(c.get("set_id") or c.get("s") or "").strip()
                num = str(c.get("number") or c.get("num") or "").strip()
                cid = str(c.get("id") or (f"{set_id}-{num}" if set_id and num else "")).strip()
                if not cid or not name or not set_id:
                    continue
                set_meta = sets.get(set_id, {})
                release = set_meta.get("releaseDate") or c.get("release_date") or ""
                card_count = set_meta.get("cardCount") or {}
                rows.append(
                    (
                        cid,
                        name,
                        ascii_norm(name),
                        set_id,
                        set_meta.get("name") or c.get("set_name") or c.get("sf") or set_id,
                        (set_meta.get("serie") or {}).get("name") if isinstance(set_meta.get("serie"), dict) else c.get("series") or c.get("sr") or "",
                        num,
                        number_norm(num),
                        c.get("image") or c.get("img") or "",
                        self._clean_rarity(c.get("rarity") or c.get("r")),
                        c.get("category") or c.get("ct") or "Pokemon",
                        self._to_int(c.get("hp")),
                        json.dumps(c.get("types") or c.get("t") or []),
                        release,
                        self._to_int(card_count.get("total")),
                        self._to_int(card_count.get("official")),
                        set_meta.get("tcgOnline") or ((set_meta.get("abbreviation") or {}).get("official") if isinstance(set_meta.get("abbreviation"), dict) else "") or "",
                    )
                )
            with self._write_lock, self._connect() as conn:
                conn.executemany(
                    """
                    INSERT INTO cards (id,name,name_norm,set_id,set_name,set_series,number,number_norm,image_base,rarity,category,hp,types,release_date,set_total,set_official,set_code)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET
                        name=excluded.name, name_norm=excluded.name_norm, set_id=excluded.set_id,
                        set_name=excluded.set_name, set_series=excluded.set_series, number=excluded.number,
                        number_norm=excluded.number_norm, image_base=excluded.image_base, rarity=excluded.rarity,
                        category=excluded.category, hp=excluded.hp, types=excluded.types,
                        release_date=excluded.release_date, set_total=excluded.set_total,
                        set_official=excluded.set_official, set_code=excluded.set_code
                    """,
                    rows,
                )
            info = {
                "ok": True,
                "cards": self.count(),
                "sets": len(sets),
                "source": "TCGdex card data via P-Collector compact catalog",
                "synced_at": int(time.time()),
                "duration_ms": int((time.time() - started) * 1000),
            }
            self.set_meta("catalog_source", info["source"])
            self.set_meta("catalog_synced_at", info["synced_at"])
            self._names = None
            return info

    @staticmethod
    def _clean_rarity(value: Any) -> str:
        text = str(value or "").strip()
        return "" if text.lower() in {"none", "null", "undefined"} else text

    @staticmethod
    def _to_int(value: Any) -> int | None:
        try:
            if value is None or value == "":
                return None
            return int(float(value))
        except Exception:
            return None

    def _fetch_sets(self) -> dict[str, dict[str, Any]]:
        # The list endpoint omits release dates, set codes and full card counts, so fetch
        # each set's detail once. This is ~220 small requests on a full refresh.
        try:
            r = self._client.get(f"{config.TCGDEX_API}/sets")
            r.raise_for_status()
            data = r.json()
            if not isinstance(data, list):
                return {}
            brief = {str(s.get("id")): s for s in data if s.get("id")}
        except Exception:
            return {}

        def fetch(sid: str) -> tuple[str, dict[str, Any] | None]:
            try:
                rr = self._client.get(f"{config.TCGDEX_API}/sets/{sid}", timeout=20)
                if rr.status_code == 200:
                    d = rr.json()
                    return sid, d if isinstance(d, dict) else None
            except Exception:
                pass
            return sid, None

        from concurrent.futures import ThreadPoolExecutor

        merged: dict[str, dict[str, Any]] = dict(brief)
        try:
            with ThreadPoolExecutor(max_workers=8) as pool:
                for sid, detail in pool.map(fetch, list(brief.keys())):
                    if detail:
                        base = dict(brief.get(sid, {}))
                        base.update(detail)
                        merged[sid] = base
        except Exception:
            pass
        return merged

    def _fetch_compact_cards(self) -> list[dict[str, Any]]:
        # Primary: one compact JSON with name, set, number, rarity, HP, types and image URLs.
        try:
            r = self._client.get(config.CATALOG_URL, timeout=60)
            r.raise_for_status()
            data = r.json()
            if isinstance(data, list) and len(data) > 1000:
                return data
        except Exception:
            pass
        # Fallback: TCGdex card briefs (no rarity/HP, but all names and images).
        try:
            r = self._client.get(f"{config.TCGDEX_API}/cards", timeout=90)
            r.raise_for_status()
            data = r.json()
            out: list[dict[str, Any]] = []
            if isinstance(data, list):
                for c in data:
                    cid = str(c.get("id") or "")
                    set_id = cid.rsplit("-", 1)[0] if "-" in cid else ""
                    out.append(
                        {
                            "id": cid,
                            "name": c.get("name"),
                            "set_id": set_id,
                            "number": c.get("localId"),
                            "image": c.get("image"),
                        }
                    )
            return out
        except Exception:
            return []

    # ------------------------------------------------------ sealed products
    def sealed_count(self) -> int:
        with self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM sealed_products").fetchone()[0])

    def sync_sealed(self, force: bool = False) -> dict[str, Any]:
        """Refresh sealed products and TCGplayer market prices from TCGCSV (free, no key)."""
        with self._sync_lock:
            synced_at = self.get_meta("sealed_synced_at")
            if not force and isinstance(synced_at, (int, float)) and time.time() - synced_at < 7 * 86400 and self.sealed_count() > 100:
                return {"ok": True, "skipped": True, "products": self.sealed_count()}
            started = time.time()
            base = config.TCGCSV_API.rstrip("/")
            headers = {"User-Agent": config.HTTP_USER_AGENT}
            try:
                groups_resp = httpx.get(f"{base}/3/groups", timeout=30, headers=headers, follow_redirects=True)
                groups_resp.raise_for_status()
                groups = groups_resp.json().get("results") or []
            except Exception as exc:
                return {"ok": False, "error": f"Could not reach the sealed product source: {exc}", "products": self.sealed_count()}

            def fetch_group(group: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
                gid = group.get("groupId")
                try:
                    pr = httpx.get(f"{base}/3/{gid}/products", timeout=30, headers=headers, follow_redirects=True)
                    products = pr.json().get("results") or [] if pr.status_code == 200 else []
                except Exception:
                    products = []
                try:
                    cr = httpx.get(f"{base}/3/{gid}/prices", timeout=30, headers=headers, follow_redirects=True)
                    prices = cr.json().get("results") or [] if cr.status_code == 200 else []
                except Exception:
                    prices = []
                return group, products, prices

            def num(value: Any) -> float | None:
                try:
                    f = float(value)
                    return f if f > 0 and f == f else None
                except Exception:
                    return None

            rows: list[tuple[Any, ...]] = []
            seen: set[int] = set()
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=10) as pool:
                fetched = list(pool.map(fetch_group, groups))
            now = time.time()
            for group, products, prices in fetched:
                gid = group.get("groupId")
                gname = str(group.get("name") or "").strip()
                price_by_id: dict[int, dict[str, Any]] = {}
                for p in prices:
                    pid = p.get("productId")
                    if pid is None:
                        continue
                    prev = price_by_id.get(int(pid))
                    # Prefer the Normal subtype when a product has several price rows.
                    if prev is None or str(p.get("subTypeName") or "").lower() == "normal":
                        price_by_id[int(pid)] = p
                for p in products:
                    pid = p.get("productId")
                    name = str(p.get("name") or "").strip()
                    if pid is None or not name:
                        continue
                    pid = int(pid)
                    if pid in seen:
                        continue
                    ext = {str(e.get("name") or ""): str(e.get("value") or "") for e in (p.get("extendedData") or []) if isinstance(e, dict)}
                    if "Number" in ext or "Card Type" in ext or "HP" in ext:
                        continue
                    if not SEALED_NAME_RE.search(name):
                        continue
                    seen.add(pid)
                    pr = price_by_id.get(pid) or {}
                    market = num(pr.get("marketPrice")) or num(pr.get("midPrice")) or num(pr.get("lowPrice"))
                    rows.append(
                        (
                            pid, int(gid) if gid is not None else None, gname, name,
                            ascii_norm(f"{gname} {name}"), json.dumps(sealed_tokens(name)),
                            str(p.get("imageUrl") or ""), str(p.get("url") or ""),
                            round(market, 2) if market is not None else None,
                            round(num(pr.get("lowPrice")), 2) if num(pr.get("lowPrice")) is not None else None,
                            round(num(pr.get("midPrice")), 2) if num(pr.get("midPrice")) is not None else None,
                            round(num(pr.get("highPrice")), 2) if num(pr.get("highPrice")) is not None else None,
                            str(pr.get("subTypeName") or ""), ext.get("UPC", "")[:40], now,
                        )
                    )
            if not rows:
                return {"ok": False, "error": "The sealed product source returned no products.", "products": self.sealed_count()}
            with self._write_lock, self._connect() as conn:
                conn.execute("DELETE FROM sealed_products")
                conn.executemany(
                    """
                    INSERT INTO sealed_products (
                        product_id, group_id, group_name, name, name_norm, name_tokens,
                        image_url, product_url, market_price, low_price, mid_price, high_price,
                        price_subtype, upc, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    rows,
                )
            info = {
                "ok": True, "products": len(rows), "groups": len(groups),
                "source": "TCGplayer product data via TCGCSV", "synced_at": int(now),
                "duration_ms": int((time.time() - started) * 1000),
            }
            self.set_meta("sealed_synced_at", now)
            self.set_meta("sealed_source", info["source"])
            self.set_meta("sealed_synced_iso", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)))
            return info

    @staticmethod
    def _sealed_row(r: sqlite3.Row) -> dict[str, Any]:
        try:
            tokens = json.loads(r["name_tokens"] or "[]")
        except Exception:
            tokens = []
        return {
            "product_id": int(r["product_id"]), "group_id": r["group_id"],
            "group_name": r["group_name"] or "", "name": r["name"], "name_norm": r["name_norm"],
            "name_tokens": tokens or sealed_tokens(r["name"]),
            "image_url": r["image_url"] or "", "product_url": r["product_url"] or "",
            "market_price": r["market_price"], "low_price": r["low_price"],
            "mid_price": r["mid_price"], "high_price": r["high_price"],
            "price_subtype": r["price_subtype"] or "", "upc": r["upc"] or "",
        }

    def all_sealed(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM sealed_products ORDER BY product_id").fetchall()
        return [self._sealed_row(r) for r in rows]

    def sealed_by_group(self, group_id: int) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM sealed_products WHERE group_id=? ORDER BY product_id", (int(group_id),)).fetchall()
        return [self._sealed_row(r) for r in rows]

    # ---------------------------------------------------------------- lookups
    def _row_to_compact(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "name_norm": row["name_norm"],
            "set_id": row["set_id"],
            "set_name": row["set_name"],
            "set_series": row["set_series"] or "",
            "number": row["number"] or "",
            "number_norm": row["number_norm"] or "",
            "image": card_image_url(row["image_base"]),
            "image_base": row["image_base"] or "",
            "rarity": row["rarity"] or "",
            "category": row["category"] or "",
            "hp": row["hp"],
            "types": json.loads(row["types"] or "[]"),
            "release_date": row["release_date"] or "",
            "set_total": row["set_total"],
            "set_official": row["set_official"],
            "set_code": row["set_code"] or "",
        }

    def get_compact(self, card_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM cards WHERE id=?", (card_id,)).fetchone()
        return self._row_to_compact(row) if row else None

    def rows_by_names(self, names_norm: Iterable[str]) -> list[dict[str, Any]]:
        names = [n for n in dict.fromkeys(names_norm) if n]
        if not names:
            return []
        marks = ",".join("?" for _ in names)
        with self._connect() as conn:
            rows = conn.execute(f"SELECT * FROM cards WHERE name_norm IN ({marks})", names).fetchall()
        return [self._row_to_compact(r) for r in rows]

    def known_names(self) -> list[tuple[str, str]]:
        """Return (normalized name, display name) for every distinct card name."""
        count = self._safe_count()
        with self._names_lock:
            if self._names is not None and self._names_count == count:
                return self._names
            with self._connect() as conn:
                rows = conn.execute("SELECT name_norm, MIN(name) AS name FROM cards GROUP BY name_norm").fetchall()
            self._names = [(r["name_norm"], r["name"]) for r in rows if r["name_norm"]]
            self._names_count = count
            return self._names

    def _safe_count(self) -> int:
        try:
            return self.count()
        except Exception:
            return -1

    def search(self, query: str, limit: int = 24) -> list[dict[str, Any]]:
        q = query.strip()
        if not q:
            return []
        norm = ascii_norm(q)
        raw_num = number_norm(q)
        frac = re.search(r"(\d{1,3}[A-Za-z]?)\s*/\s*(\d{1,3})", q)
        frac_num = number_norm(frac.group(1)) if frac else None
        rest_norm = norm
        if frac:
            rest_norm = ascii_norm((q[: frac.start()] + " " + q[frac.end() :]).strip())
            if rest_norm:
                norm = rest_norm
            elif frac_num:
                norm = ""
                raw_num = frac_num
        with self._connect() as conn:
            rows = []
            if norm and frac_num and rest_norm:
                # "charizard 4/102" -> name contains charizard AND collector number is 4.
                rows = conn.execute(
                    """
                    SELECT * FROM cards
                    WHERE (name_norm LIKE ? OR name_norm LIKE ?) AND number_norm = ?
                    ORDER BY release_date ASC, CASE WHEN name_norm = ? THEN 0 ELSE 1 END, name
                    LIMIT ?
                    """,
                    (f"%{rest_norm}%", f"{rest_norm}%", frac_num, rest_norm, limit),
                ).fetchall()
            elif norm:
                rows = conn.execute(
                    """
                    SELECT * FROM cards
                    WHERE name_norm LIKE ? OR name_norm LIKE ? OR set_id LIKE ? OR lower(set_name) LIKE ?
                    ORDER BY CASE WHEN name_norm = ? THEN 0 WHEN name_norm LIKE ? THEN 1 ELSE 2 END,
                             release_date DESC, name
                    LIMIT ?
                    """,
                    (f"%{norm}%", f"{norm}%", f"{q.lower().strip()}%", f"%{q.lower().strip()}%", norm, f"{norm}%", limit),
                ).fetchall()
            if len(rows) < min(limit, 8) and raw_num:
                order = "ASC" if frac else "DESC"
                extra = conn.execute(
                    f"SELECT * FROM cards WHERE number_norm=? ORDER BY release_date {order} LIMIT ?",
                    (raw_num, limit - len(rows)),
                ).fetchall()
                seen = {r["id"] for r in rows}
                rows.extend(r for r in extra if r["id"] not in seen)
        out = []
        for r in rows[:limit]:
            c = self._row_to_compact(r)
            detail = self._cached_detail(r)
            c["market_value"] = self._quick_market_value(detail or {})
            c["set_code"] = (detail or {}).get("set", {}).get("tcgOnline") or c.get("set_code") or ""
            out.append(c)
        return out

    @staticmethod
    def _cached_detail(row: sqlite3.Row) -> dict[str, Any] | None:
        raw = row["detail_json"]
        if not raw:
            return None
        try:
            return json.loads(raw)
        except Exception:
            return None

    @staticmethod
    def _enrich_detail(raw: dict[str, Any], row: sqlite3.Row) -> dict[str, Any]:
        """Add catalog-only set fields (release date, set code, totals) to TCGdex detail."""
        if not isinstance(raw, dict):
            return raw
        set_info = raw.setdefault("set", {})
        if not set_info.get("releaseDate") and row["release_date"]:
            set_info["releaseDate"] = row["release_date"]
        if not set_info.get("tcgOnline") and row["set_code"]:
            set_info["tcgOnline"] = row["set_code"]
        cc = set_info.setdefault("cardCount", {})
        if cc.get("official") is None and row["set_official"] is not None:
            cc["official"] = row["set_official"]
        if cc.get("total") is None and row["set_total"] is not None:
            cc["total"] = row["set_total"]
        if not raw.get("hp") and row["hp"] is not None:
            raw["hp"] = row["hp"]
        if not raw.get("types"):
            try:
                raw["types"] = json.loads(row["types"] or "[]")
            except Exception:
                pass
        return raw

    @staticmethod
    def _quick_market_value(detail: dict[str, Any]) -> float | None:
        prices = ((detail.get("pricing") or {}).get("tcgplayer") or {})
        vals = []
        for k, v in prices.items():
            if isinstance(v, dict):
                p = v.get("marketPrice") or v.get("midPrice") or v.get("lowPrice")
                if isinstance(p, (int, float)) and p > 0:
                    vals.append(float(p))
        if vals:
            return round(max(vals), 2)
        return None

    # ----------------------------------------------------------- card details
    def get_detail(self, card_id: str, force: bool = False) -> dict[str, Any] | None:
        """Return full TCGdex detail with cached pricing. Falls back to cached data."""
        row = None
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM cards WHERE id=?", (card_id,)).fetchone()
        if not row:
            return None
        cached = self._cached_detail(row)
        if cached is not None:
            cached = self._enrich_detail(cached, row)
        now = time.time()
        detail_age = now - (row["detail_fetched_at"] or 0)
        pricing_age = now - (row["pricing_fetched_at"] or 0)
        detail_fresh = cached is not None and detail_age < 30 * 86400
        pricing_fresh = cached is not None and pricing_age < 6 * 3600
        if not force and detail_fresh and (pricing_fresh or not cached.get("pricing")):
            return cached
        if not force and self._failed_detail.get(card_id, 0) > now - 300:
            return cached or self._fallback_detail(row)

        raw = self._fetch_detail(card_id)
        if not raw:
            self._failed_detail[card_id] = now
            return cached or self._fallback_detail(row)

        raw = self._enrich_detail(raw, row)
        pricing = raw.get("pricing")
        try:
            with self._write_lock, self._connect() as conn:
                conn.execute(
                    "UPDATE cards SET detail_json=?, detail_fetched_at=?, pricing_json=?, pricing_fetched_at=? WHERE id=?",
                    (
                        json.dumps(raw),
                        now,
                        json.dumps(pricing) if pricing is not None else None,
                        now if pricing is not None else 0,
                        card_id,
                    ),
                )
        except Exception:
            pass
        return raw

    def _fetch_detail(self, card_id: str) -> dict[str, Any] | None:
        try:
            r = self._client.get(f"{config.TCGDEX_API}/cards/{card_id}", timeout=20)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            data = r.json()
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _fallback_detail(self, row: sqlite3.Row) -> dict[str, Any]:
        compact = self._row_to_compact(row)
        return {
            "id": compact["id"],
            "name": compact["name"],
            "rarity": compact["rarity"],
            "hp": compact["hp"],
            "types": compact["types"],
            "category": compact["category"],
            "attacks": [],
            "abilities": [],
            "set": {
                "id": compact["set_id"],
                "name": compact["set_name"],
                "cardCount": {"official": compact["set_official"], "total": compact["set_total"]},
                "releaseDate": compact["release_date"],
                "serie": {"name": compact["set_series"]},
            },
            "image": compact["image_base"],
            "illustrator": "",
            "variants": {},
            "variants_detailed": [],
            "pricing": None,
            "_stale": True,
            "_offline": True,
        }

    # ------------------------------------------------------------------ prices
    def get_eur_usd(self) -> tuple[float, str]:
        cached = self.get_meta("eur_usd_rate")
        now = time.time()
        if isinstance(cached, dict) and now - cached.get("at", 0) < 12 * 3600:
            return float(cached.get("rate", config.DEFAULT_EUR_USD)), "cached FX"
        try:
            r = httpx.get(
                "https://api.frankfurter.app/latest",
                params={"from": "EUR", "to": "USD"},
                timeout=8,
                headers={"User-Agent": config.HTTP_USER_AGENT},
            )
            r.raise_for_status()
            rate = float(r.json()["rates"]["USD"])
            if 0.5 < rate < 3:
                self.set_meta("eur_usd_rate", {"rate": rate, "at": now})
                return rate, "Frankfurter (ECB reference)"
        except Exception:
            pass
        return config.DEFAULT_EUR_USD, "fallback rate"

    def reference_image(self, card_id: str, image_base: str | None = None, *, force: bool = False):
        """Download and cache a reference scan. Returns bytes or None."""
        import urllib.parse

        if not image_base:
            compact = self.get_compact(card_id)
            image_base = (compact or {}).get("image_base")
        url = card_image_url(image_base, "high")
        if not url:
            return None
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", f"{card_id}_{urllib.parse.quote_plus(image_base or '')[-40:]}")
        path = config.REF_CACHE_DIR / f"{safe}.webp"
        if path.exists() and path.stat().st_size > 1000 and not force:
            return path.read_bytes()
        try:
            r = self._client.get(url, timeout=20)
            r.raise_for_status()
            path.write_bytes(r.content)
            return r.content
        except Exception:
            return None
