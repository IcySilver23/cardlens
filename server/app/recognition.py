from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import numpy as np
from rapidfuzz import fuzz, process

from . import config
from .catalog import Catalog, ascii_norm, card_image_url, number_norm
from .imaging import CARD_H, CARD_W, ensure_card_size
from .matcher import ImageMatcher
from .valuation import (
    CONDITIONS,
    EDITION_LABELS,
    build_card_pricing,
    canonical_finish,
    edition_options,
    finish_kind,
    finish_label,
    finish_options,
)

log = logging.getLogger("cardlens.recognition")

_KEYWORD_ONLY = {
    "hp", "basic", "stage", "stage1", "stage2", "trainer", "supporter", "item", "stadium",
    "energy", "pokemon", "ability", "weakness", "resistance", "retreat", "retreatcost",
    "weaknessresistance", "edition", "1st", "first", "edition1st", "ex", "v", "vmax",
}
_SET_STOP = {"the", "set", "and", "of", "promos", "promo", "series", "collection", "card", "cards"}


def clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return float(max(lo, min(hi, value)))


def _year_from_detail(detail: dict[str, Any]) -> int | None:
    set_info = detail.get("set") or {}
    text = str(set_info.get("releaseDate") or detail.get("release_date") or "")
    m = re.search(r"(19|20)\d{2}", text)
    return int(m.group(0)) if m else None


def _clean_query(text: str) -> str:
    s = re.sub(r"\b\d{1,3}\s*HP\b", " ", text, flags=re.I)
    s = re.sub(r"\bHP\s*\d{1,3}\b", " ", s, flags=re.I)
    s = re.sub(r"\bevolves from\b.*$", " ", s, flags=re.I)
    s = re.sub(r"\b(put|place)\b.*\bcard\b", " ", s, flags=re.I)
    s = re.sub(r"\b(stage\s*\d|basic|trainer card|supporter card|item card|stadium card)\b", " ", s, flags=re.I)
    s = re.sub(r"[^A-Za-z0-9'\-\.♀♂\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip(" -:.")


def build_name_queries(tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn OCR lines and word n-grams into weighted name queries."""
    queries: dict[str, dict[str, Any]] = {}

    def add(text: str, weight: float, conf: float) -> None:
        norm = ascii_norm(text)
        if len(norm) < 2 or len(norm) > 44 or norm in _KEYWORD_ONLY or norm.isdigit():
            return
        w = clamp(weight, 0.05, 1.0) * clamp(conf, 0.30, 1.0)
        existing = queries.get(norm)
        if existing is None or w > existing["weight"]:
            queries[norm] = {"norm": norm, "text": text, "weight": round(w, 4)}

    for t in tokens:
        if t.get("score", 0) < 0.30:
            continue
        raw = str(t.get("text") or "").strip()
        if not raw:
            continue
        cy = float(t.get("cy", 0.5))
        pos = 1.0 if cy < 0.30 else (0.64 if cy < 0.52 else 0.38)
        # "Evolves from X" and "Put X on ..." name another card, not this card.
        if re.search(r"\bevolves\s+from\b|\b(put|place)\b.*\bon\b", raw, flags=re.I):
            pos *= 0.30
        add(raw, pos, float(t.get("score", 0.5)))
        cleaned = _clean_query(raw)
        if cleaned and cleaned != raw:
            add(cleaned, pos, float(t.get("score", 0.5)))
        words = re.findall(r"[A-Za-z][A-Za-z'\-\.♀♂]*", raw)
        n_words = len(words)
        for n in (1, 2, 3, 4):
            if n > n_words:
                break
            for i in range(0, n_words - n + 1):
                phrase = " ".join(words[i : i + n])
                add(phrase, pos * (0.96 if n > 1 else 1.0), float(t.get("score", 0.5)))
    out = sorted(queries.values(), key=lambda q: q["weight"], reverse=True)
    return out[:44]


def find_name_guesses(
    queries: list[dict[str, Any]],
    known: list[tuple[str, str]],
    ai_name: str | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Fuzzy-match OCR queries against every distinct card name in the catalog."""
    if not known:
        return [], []
    choices = [n for n, _ in known]
    display = {n: d for n, d in known}
    agg: dict[str, float] = {}
    for q in queries:
        try:
            hits = process.extract(q["norm"], choices, scorer=fuzz.WRatio, limit=2, score_cutoff=68)
        except Exception:
            hits = []
        for name_norm, score, _ in hits:
            value = (float(score) / 100.0) * float(q["weight"])
            if name_norm not in agg or value > agg[name_norm]:
                agg[name_norm] = value
    if ai_name:
        an = ascii_norm(ai_name)
        if an:
            try:
                hit = process.extractOne(an, choices, scorer=fuzz.WRatio, score_cutoff=86)
            except Exception:
                hit = None
            if hit:
                agg[hit[0]] = max(agg.get(hit[0], 0.0), 0.88)
            elif len(an) >= 3:
                agg[an] = max(agg.get(an, 0.0), 0.70)
    guesses = [
        {"norm": n, "name": display.get(n, n), "score": round(v, 4)}
        for n, v in sorted(agg.items(), key=lambda kv: kv[1], reverse=True)
    ]
    picked: list[str] = []
    for g in guesses:
        if g["score"] >= 0.40 and len(picked) < 5:
            picked.append(g["norm"])
    return guesses[:10], picked


def _parse_number(raw_num: str, raw_total: str | None) -> tuple[str | None, int | None, str | None]:
    num = number_norm(raw_num)
    total: int | None = None
    printed = None
    if raw_total:
        m = re.search(r"(\d{1,3})\s*$", raw_total)
        if m:
            total = int(m.group(1))
            if not (0 < total <= 300):
                total = None
        printed = f"{raw_num.strip()}/{raw_total.strip()}"
    return (num or None), total, printed


def extract_hints(tokens: list[dict[str, Any]], ai_hint: dict[str, Any] | None = None) -> dict[str, Any]:
    texts = [str(t.get("text") or "") for t in tokens]
    joined = " ".join(texts)
    upper = joined.upper()
    hints: dict[str, Any] = {
        "hp": None,
        "number": None,
        "number_norm": None,
        "total": None,
        "printed_fraction": None,
        "copyright_years": [],
        "first_edition_stamp": False,
        "stamp_text": None,
        "ocr_upper": upper,
        "ai_hp_used": False,
        "hp_inferred": False,
        "ai_number_used": False,
    }
    hp_m = re.search(r"\bHP\s*(\d{1,3})\b", upper) or re.search(r"\b(\d{1,3})\s*HP\b", upper)
    if hp_m:
        hints["hp"] = int(hp_m.group(1))
    if hints["hp"] is None:
        # The word "HP" is sometimes lost. A standalone 2-3 digit number in the top-right
        # header area is almost always the HP value.
        hp_candidates: list[tuple[float, int]] = []
        for t in tokens:
            if float(t.get("cy", 1.0)) > 0.24 or float(t.get("x1", 0.0)) < 0.50 or float(t.get("score", 0)) < 0.55:
                continue
            digits = re.sub(r"[^0-9]", "", str(t.get("text") or ""))
            if 2 <= len(digits) <= 3:
                v = int(digits)
                if 30 <= v <= 400:
                    hp_candidates.append((float(t.get("x2", 0.0)), v))
        if hp_candidates:
            hp_candidates.sort(reverse=True)
            hints["hp"] = hp_candidates[0][1]
            hints["hp_inferred"] = True
    # Prefer a plain "198/165" fraction over a set code joined to it ("MFWW 198/165").
    num_m = re.search(r"(?<![A-Z0-9])(\d{1,3}[A-Z]?)\s*/\s*(\d{1,3})(?!\d)", upper) or re.search(
        r"\b([A-Z]{1,4}\s?\d{1,3}[A-Z]?)\s*/\s*([A-Z]{0,4}\s?\d{1,3})\b", upper
    )
    if num_m:
        nud, total, printed = _parse_number(num_m.group(1), num_m.group(2))
        hints["number_norm"], hints["total"], hints["printed_fraction"] = nud, total, printed
        hints["number"] = num_m.group(0).replace(" ", "")
    years = [int(y) for y in re.findall(r"\b(199[5-9]|20[0-2]\d)\b", upper)]
    hints["copyright_years"] = sorted(set(years))
    for t in tokens:
        txt = str(t.get("text") or "").upper()
        if float(t.get("score", 0)) < 0.35:
            continue
        cy = float(t.get("cy", 0.5))
        if cy > 0.08 and cy < 0.74 and float(t.get("x2", 0)) < 0.52:
            if re.search(r"\b(1ST|FIRST)\b", txt) or re.search(r"\bEDITION\b", txt):
                # Avoid rule text such as "1st turn" far to the right or bottom.
                if re.search(r"\bEDITION\b", txt) or re.search(r"\b1ST\b", txt):
                    hints["first_edition_stamp"] = True
                    hints["stamp_text"] = str(t.get("text"))
                    break
    if ai_hint:
        try:
            ahp = ai_hint.get("hp")
            if hints["hp"] is None and ahp is not None and 0 < int(ahp) <= 400:
                hints["hp"] = int(ahp)
                hints["ai_hp_used"] = True
        except Exception:
            pass
        if not hints["number_norm"]:
            anum = str(ai_hint.get("number") or "").strip().upper()
            atotal = ai_hint.get("printed_total")
            if anum:
                if "/" in anum:
                    a, b = anum.split("/", 1)
                    nud, total, printed = _parse_number(a, b)
                else:
                    nud, total, printed = _parse_number(anum, str(atotal) if atotal else None)
                if nud:
                    hints["number_norm"], hints["number"] = nud, anum
                    hints["total"] = hints["total"] or total
                    hints["printed_fraction"] = printed or hints["printed_fraction"]
                    hints["ai_number_used"] = True
    return hints


def _set_match_score(row: dict[str, Any], hints: dict[str, Any], detail: dict[str, Any] | None = None) -> float:
    upper = hints.get("ocr_upper") or ""
    tokens_upper = set(re.findall(r"[A-Z0-9]+", upper))
    score = 0.0
    total = hints.get("total")
    if total:
        official = row.get("set_official")
        overall = row.get("set_total")
        if detail:
            cc = (detail.get("set") or {}).get("cardCount") or {}
            official = cc.get("official") or official
            overall = cc.get("total") or overall
        if total in (official, overall):
            score = 1.0
    set_name = str(row.get("set_name") or (detail or {}).get("set", {}).get("name") or "")
    words = [ascii_norm(w) for w in re.findall(r"[A-Za-z0-9]+", set_name)]
    words = [w for w in words if len(w) >= 3 and w not in _SET_STOP]
    upper_compact = ascii_norm(upper)
    if any(w in upper_compact for w in words):
        score = max(score, 0.95)
    code = str(row.get("set_code") or "").upper().strip()
    if code and len(code) >= 2 and code in tokens_upper:
        score = max(score, 0.95)
    years = hints.get("copyright_years") or []
    rel_year = _year_from_detail(detail or {}) or _year_from_text(row.get("release_date") or "")
    if rel_year and any(abs(y - rel_year) <= 2 for y in years):
        score = max(score, 0.65)
    return score


def _year_from_text(text: str) -> int | None:
    m = re.search(r"(19|20)\d{2}", str(text or ""))
    return int(m.group(0)) if m else None


def _prescore(row: dict[str, Any], hints: dict[str, Any], name_agg: dict[str, float]) -> float:
    score = float(name_agg.get(row.get("name_norm", ""), 0.0))
    onum = hints.get("number_norm")
    cnum = row.get("number_norm") or ""
    if onum:
        if cnum == onum:
            score += 0.65
        elif cnum and fuzz.ratio(cnum, onum) >= 88:
            score += 0.12
        else:
            score -= 0.10
    total = hints.get("total")
    if total:
        if total in (row.get("set_official"), row.get("set_total")):
            score += 0.30
        else:
            score -= 0.04
    ohp = hints.get("hp")
    chp = row.get("hp")
    if ohp and chp:
        score += 0.22 if int(ohp) == int(chp) else -0.18
    score += 0.25 * _set_match_score(row, hints)
    return score


def _shortlist(rows: list[dict[str, Any]], hints: dict[str, Any], name_agg: dict[str, float], limit: int = 6) -> list[dict[str, Any]]:
    scored = [(row, _prescore(row, hints, name_agg)) for row in rows]
    scored.sort(key=lambda x: x[1], reverse=True)
    if not scored:
        return []
    onum = hints.get("number_norm")
    if onum:
        exact = [r for r, _ in scored if r.get("number_norm") == onum]
        if exact:
            return exact[:limit]
    # No exact collector number: spread the shortlist across eras so artwork can decide.
    buckets: dict[str, list[tuple[dict[str, Any], float]]] = {"vintage": [], "classic": [], "modern": [], "recent": [], "unknown": []}
    for row, s in scored:
        if s < 0.20:
            continue
        y = _year_from_text(row.get("release_date") or "")
        key = "unknown" if y is None else ("vintage" if y <= 2003 else ("classic" if y <= 2010 else ("modern" if y <= 2019 else "recent")))
        buckets[key].append((row, s))
    picked: list[dict[str, Any]] = []
    picked_ids: set[str] = set()
    for round_idx in range(2):
        for key in ("vintage", "classic", "modern", "recent", "unknown"):
            if len(buckets[key]) > round_idx and len(picked) < limit:
                row = buckets[key][round_idx][0]
                if row["id"] not in picked_ids:
                    picked.append(row)
                    picked_ids.add(row["id"])
    for row, _ in scored:
        if len(picked) >= limit:
            break
        if row["id"] not in picked_ids:
            picked.append(row)
            picked_ids.add(row["id"])
    return picked


def _attack_similarity(detail: dict[str, Any], ocr_compact: str) -> tuple[float, list[str]]:
    names: list[str] = []
    for a in (detail.get("attacks") or []) + (detail.get("abilities") or []):
        if isinstance(a, dict) and a.get("name"):
            names.append(str(a["name"]).strip())
    if not names or not ocr_compact:
        return 0.0, []
    best = 0.0
    matched: list[str] = []
    for n in names:
        nn = ascii_norm(n)
        if len(nn) < 3:
            continue
        s = float(fuzz.partial_ratio(nn, ocr_compact)) / 100.0
        if s > best:
            best = s
        if s >= 0.86:
            matched.append(n)
    return (best if best >= 0.72 else 0.0), matched


def _ai_finish(ai_hint: dict[str, Any] | None) -> str | None:
    if not ai_hint:
        return None
    f = str(ai_hint.get("finish") or "").lower().strip()
    if f in {"holofoil", "holo"}:
        return "holofoil"
    if f in {"reverse_holofoil", "reverse-holofoil", "reverse"}:
        return "reverse-holofoil"
    if f in {"normal", "non-holo", "nonholo"}:
        return "normal"
    return None


def _ai_edition(ai_hint: dict[str, Any] | None) -> tuple[str | None, float]:
    if not ai_hint:
        return None, 0.0
    e = str(ai_hint.get("edition") or "").lower().strip()
    mapping = {
        "first_edition": "first_edition", "1st_edition": "first_edition", "1st edition": "first_edition",
        "shadowless": "shadowless", "unlimited": "unlimited", "standard": "standard",
    }
    try:
        conf = clamp(float(ai_hint.get("name_confidence") or 0.0) * 0.3 + 0.5, 0, 1)
    except Exception:
        conf = 0.6
    return mapping.get(e), conf


def choose_printing(
    detail: dict[str, Any],
    hints: dict[str, Any],
    ai_hint: dict[str, Any] | None,
    fx: float,
) -> dict[str, Any]:
    """Pick the most likely finish and edition, and say how sure we are."""
    f_opts = finish_options(detail, fx)
    all_keys = [o["key"] for o in f_opts if o.get("market_value") is not None] or [o["key"] for o in f_opts]
    variants = detail.get("variants") or {}
    ai_ed, ai_conf = _ai_edition(ai_hint)
    stamp = bool(hints.get("first_edition_stamp")) or (ai_ed == "first_edition" and ai_conf >= 0.72)

    preferred = [k for k in all_keys if not k.startswith("1st")] if not stamp else list(all_keys)
    if not preferred:
        preferred = all_keys
    af = _ai_finish(ai_hint)
    notes: list[str] = []
    finish_uncertain = False
    if af and af in preferred:
        finish = af
        finish_conf = 0.80 if ai_conf >= 0.6 else 0.64
    elif len(preferred) == 1:
        finish = preferred[0]
        finish_conf = 0.90
    elif "holofoil" in preferred:
        finish = "holofoil"
        has_other = ("normal" in preferred) or ("reverse-holofoil" in preferred)
        finish_conf = 0.70 if has_other else 0.90
        if has_other:
            finish_uncertain = True
            notes.append("This card exists in more than one finish. Holofoil is assumed from the catalog; check the card in person.")
    elif "normal" in preferred and "reverse-holofoil" in preferred:
        finish = "normal"
        finish_conf = 0.55
        finish_uncertain = True
        notes.append("Normal and Reverse Holofoil versions exist. Normal is assumed; use the finish selector if the card is shiny in the border.")
    elif "normal" in preferred:
        finish = "normal"
        finish_conf = 0.78 if "reverse-holofoil" in all_keys else 0.90
    else:
        finish = preferred[0]
        finish_conf = 0.62

    e_opts = edition_options(detail, fx, finish)
    e_keys = [o["key"] for o in e_opts]
    set_id = (detail.get("set") or {}).get("id") or ""
    rel_year = _year_from_detail(detail)
    vintage = rel_year is not None and rel_year <= 2003
    edition_uncertain = False
    edition_conf = 0.90
    if not vintage:
        edition = "standard"
        edition_conf = 0.92
        if stamp:
            notes.append("A stamp was read, but the catalog lists this as a modern standard-printing card. Verify the stamp by hand.")
            edition_conf = 0.55
            edition_uncertain = True
    elif "first_edition" in e_keys:
        if hints.get("first_edition_stamp"):
            edition, edition_conf = "first_edition", 0.84
        elif ai_ed == "first_edition" and ai_conf >= 0.72:
            edition, edition_conf = "first_edition", 0.68
        elif ai_ed == "shadowless" and ai_conf >= 0.66 and "shadowless" in e_keys:
            edition, edition_conf = "shadowless", 0.62
        elif set_id == "base1" and "shadowless" in e_keys:
            edition, edition_conf = "unlimited", 0.40
            edition_uncertain = True
            notes.append("No 1st Edition stamp was read. Base Set cards can be Unlimited or Shadowless; the photo does not prove which one.")
        else:
            edition, edition_conf = "unlimited", 0.78
    elif "unlimited" in e_keys:
        edition, edition_conf = "unlimited", 0.76
    else:
        edition = e_keys[0] if e_keys else "standard"
        edition_conf = 0.60
        edition_uncertain = True

    return {
        "finish_key": canonical_finish(finish),
        "finish_label": finish_label(finish),
        "finish_conf": round(float(finish_conf), 3),
        "finish_uncertain": finish_uncertain,
        "edition_key": edition,
        "edition_label": EDITION_LABELS.get(edition, edition),
        "edition_conf": round(float(edition_conf), 3),
        "edition_uncertain": edition_uncertain,
        "notes": notes,
    }


def estimate_condition(
    quality: dict[str, Any],
    detail: dict[str, Any],
    hints: dict[str, Any],
    ai_hint: dict[str, Any] | None,
    override: str | None = None,
    source_context: str = "binder",
) -> dict[str, Any]:
    """Conservatively estimate visible condition. Automatic estimates never claim NM."""
    if override and override.upper() in CONDITIONS:
        code = override.upper()
        meta = CONDITIONS[code]
        return {
            "code": code, "label": meta["label"], "range": code, "confidence": 0.99,
            "multiplier": meta["multiplier"], "source": "manual",
            "note": "Condition set by the user. Market prices are still based on the selected printing.",
            "flags": [],
        }
    wear = float(quality.get("edge_whitening") or 0.0)
    qflags = list(quality.get("flags") or [])
    rel_year = _year_from_detail(detail)
    vintage = rel_year is not None and rel_year <= 2003
    binder_hint = source_context == "binder"

    if wear >= 0.34:
        code, conf, note = "HP", 0.55, "Strong border whitening is visible in the photo. Check for creases by hand."
    elif wear >= 0.18:
        code, conf, note = "MP", 0.50, "Visible edge wear or whitening in the photo. The card is unlikely to be Near Mint."
    elif vintage:
        code, conf = "LP", 0.38
        note = (
            "Vintage card" + (" stored in a binder" if binder_hint else "") +
            ". A photo does not prove Near Mint. Light Played is the baseline; the real card may be MP to NM."
        )
    else:
        code, conf = "LP", 0.48
        note = "No heavy wear is visible, but a photo cannot prove Near Mint. Light Played is used until you inspect it."

    range_label = "MP–NM" if vintage else "LP–NM"
    if "glare" in qflags or "strong_glare" in qflags:
        conf = max(0.20, conf - 0.10)
        note += " Glare hides part of the surface."
    if "blurry" in qflags or "low_resolution" in qflags:
        conf = max(0.20, conf - 0.10)
        note += " The photo is too soft to judge fine surface wear."
    if "shadow" in qflags:
        conf = max(0.20, conf - 0.04)

    ai_cond = str((ai_hint or {}).get("condition") or "").upper().strip()
    try:
        ai_cond_conf = float((ai_hint or {}).get("condition_confidence") or 0.0)
    except Exception:
        ai_cond_conf = 0.0
    if ai_cond in CONDITIONS and ai_cond_conf >= 0.65 and ai_hint:
        if ai_cond == "NM" and vintage:
            # Never upgrade a vintage card to NM from a photo or a model.
            ai_cond = "LP"
        order = {"DMG": 4, "HP": 3, "MP": 2, "LP": 1, "NM": 0}
        if order.get(ai_cond, 1) >= order.get(code, 1) or ai_cond == "LP":
            code = ai_cond
            conf = max(conf, min(0.78, 0.55 + 0.25 * ai_cond_conf))
            range_label = code if code in {"MP", "HP", "DMG"} else ("MP–NM" if vintage else "LP–NM")
        flaws = str((ai_hint or {}).get("visible_flaws") or "").strip()
        note = (f"AI-assisted visual review: {flaws}. " if flaws else "") + note
        if vintage and code == "LP":
            note += " Near Mint was not assumed for this vintage card."

    meta = CONDITIONS[code]
    return {
        "code": code, "label": meta["label"], "range": range_label,
        "confidence": round(clamp(conf, 0.15, 0.9), 3), "multiplier": meta["multiplier"],
        "source": "local+ai" if ai_hint else "local heuristic",
        "note": note, "flags": qflags,
    }


class RecognitionEngine:
    def __init__(self, catalog: Catalog, matcher: ImageMatcher) -> None:
        self.catalog = catalog
        self.matcher = matcher
        self.fx, self.fx_source = catalog.get_eur_usd()

    # ------------------------------------------------------------ public API
    def recognize(
        self,
        crop_bgr: np.ndarray,
        tokens: list[dict[str, Any]],
        quality: dict[str, Any],
        ai_hint: dict[str, Any] | None = None,
        *,
        forced_card_id: str | None = None,
        finish_override: str | None = None,
        edition_override: str | None = None,
        condition_override: str | None = None,
        previous_candidates: list[dict[str, Any]] | None = None,
        corrected: bool = False,
        source_context: str = "binder",
    ) -> dict[str, Any]:
        crop = ensure_card_size(crop_bgr)
        features = self.matcher.query_features(crop)
        hints = extract_hints(tokens, ai_hint)
        if forced_card_id:
            return self._recognize_forced(
                crop, features, tokens, quality, ai_hint, hints, forced_card_id,
                finish_override, edition_override, condition_override, previous_candidates or [], corrected, source_context,
            )

        known = self.catalog.known_names()
        ai_name = str((ai_hint or {}).get("name") or "").strip() or None
        queries = build_name_queries(tokens)
        guesses, picked_norms = find_name_guesses(queries, known, ai_name)
        evidence: dict[str, Any] = self._base_evidence(tokens, hints, guesses, ai_hint, queries)

        if not picked_norms:
            return {
                "identified": False, "reason": "No readable card name matched the catalog.",
                "candidates": [], "evidence": evidence, "quality": quality, "features": features, "hints": hints,
            }

        name_agg = {g["norm"]: g["score"] for g in guesses}
        top_guess = float(guesses[0]["score"]) if guesses else 0.0
        selected = [g for g in guesses if g["score"] >= max(0.42, top_guess * 0.90)][:2]
        if not selected:
            selected = guesses[:1]
        rows: list[dict[str, Any]] = []
        for g in selected:
            rows.extend(self.catalog.rows_by_names([g["norm"]]))
        # Drop duplicate rows while keeping catalog order.
        seen_ids: set[str] = set()
        rows = [r for r in rows if not (r["id"] in seen_ids or seen_ids.add(r["id"]))]
        shortlist = self._build_shortlist(rows, selected, hints, name_agg)
        if not shortlist:
            return {
                "identified": False, "reason": "Name candidates were found, but no catalog printing survived filtering.",
                "candidates": [], "evidence": evidence, "quality": quality, "features": features, "hints": hints,
            }

        evaluated = self._evaluate_rows(
            shortlist, crop, features, tokens, quality, hints, queries, ai_hint, source_context,
            queries_norm={q["norm"] for q in queries},
        )
        evaluated.sort(key=lambda c: c["_score"], reverse=True)

        # If the model says the card is not English, do not pretend an English printing is exact.
        non_english = False
        if ai_hint:
            lang = str(ai_hint.get("language") or "").lower()
            if lang and "english" not in lang and lang not in {"unknown", "en", "n/a"}:
                non_english = True
        if non_english:
            for c in evaluated:
                c["_score"] = min(c["_score"], 0.38)
            evidence["warnings"] = ["The optional vision model thinks this card may not be English. The catalog is English-only."]

        top = evaluated[0]
        top_score = float(top["_score"])
        candidates = evaluated[:6]
        evidence["name_guesses"] = guesses[:6]

        if top_score < config.IDENTIFY_THRESHOLD:
            reason = "Best catalog candidate is below the identification threshold."
            if non_english:
                reason = "This looks like a non-English card. The current catalog is English-only."
            return {
                "identified": False, "reason": reason, "candidates": candidates,
                "evidence": evidence, "quality": quality, "features": features, "hints": hints,
                "best": top,
            }

        best = self._finalize_best(top, candidates, tokens, hints, ai_hint, quality, source_context, evidence, corrected=False)
        return {
            "identified": True, "best": best, "candidates": candidates,
            "evidence": evidence, "quality": quality, "features": features, "hints": hints,
        }

    # -------------------------------------------------------------- internals
    @staticmethod
    def _build_shortlist(
        rows: list[dict[str, Any]],
        selected: list[dict[str, Any]],
        hints: dict[str, Any],
        name_agg: dict[str, float],
    ) -> list[dict[str, Any]]:
        if not rows:
            return []
        onum = hints.get("number_norm")
        if onum:
            exact = [r for r in rows if r.get("number_norm") == onum]
            if exact:
                exact.sort(key=lambda r: _prescore(r, hints, name_agg), reverse=True)
                return exact[:12]
        # Exact name matches are cheap to test when there are only a couple dozen
        # printings (for example Mew ex or Charizard ex). Visual matching then decides.
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for g in selected:
            nrows = [r for r in rows if r.get("name_norm") == g["norm"]]
            if not nrows:
                continue
            nrows.sort(key=lambda r: _prescore(r, hints, name_agg), reverse=True)
            ohp = hints.get("hp")
            hp_rows = [r for r in nrows if ohp and r.get("hp") is not None and int(r["hp"]) == int(ohp)]
            if ohp and 0 < len(hp_rows) <= 20:
                picks = hp_rows
            elif len(nrows) <= 24:
                picks = nrows
            else:
                picks = _shortlist(nrows, hints, name_agg, limit=10)
                # Add up to three HP-matching printings that the era spread may have missed.
                for r in hp_rows[:3]:
                    if r["id"] not in {p["id"] for p in picks}:
                        picks.append(r)
            for r in picks:
                if r["id"] not in seen:
                    seen.add(r["id"])
                    out.append(r)
        out.sort(key=lambda r: _prescore(r, hints, name_agg), reverse=True)
        return out[:26]

    def _base_evidence(self, tokens, hints, guesses, ai_hint, queries) -> dict[str, Any]:
        return {
            "ocr_text": [str(t.get("text")) for t in tokens][:60],
            "tokens": [
                {k: t.get(k) for k in ("text", "score", "x1", "y1", "x2", "y2", "cy")}
                for t in tokens[:70]
            ],
            "name_guesses": guesses[:6],
            "name_queries": [q["text"] for q in queries[:14]],
            "hints": {
                "hp": hints.get("hp"), "number": hints.get("number"),
                "number_norm": hints.get("number_norm"), "total": hints.get("total"),
                "printed_fraction": hints.get("printed_fraction"),
                "copyright_years": hints.get("copyright_years"),
                "first_edition_stamp": hints.get("first_edition_stamp"),
                "stamp_text": hints.get("stamp_text"),
                "ai_hp_used": hints.get("ai_hp_used"), "hp_inferred": hints.get("hp_inferred"),
                "ai_number_used": hints.get("ai_number_used"),
            },
            "engine": "local vision + OCR + catalog + embeddings" + (" + optional multimodal AI" if ai_hint else ""),
            "ai_hint": ai_hint,
            "warnings": [],
        }

    def _evaluate_rows(
        self,
        rows: list[dict[str, Any]],
        crop: np.ndarray,
        features: dict[str, Any],
        tokens: list[dict[str, Any]],
        quality: dict[str, Any],
        hints: dict[str, Any],
        queries: list[dict[str, Any]],
        ai_hint: dict[str, Any] | None,
        source_context: str,
        queries_norm: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        ids = [r["id"] for r in rows]
        details: dict[str, dict[str, Any] | None] = {}
        if len(ids) <= 1:
            for cid in ids:
                details[cid] = self.catalog.get_detail(cid)
        else:
            with ThreadPoolExecutor(max_workers=min(6, len(ids))) as pool:
                fetched = list(pool.map(lambda cid: self.catalog.get_detail(cid), ids))
            details = dict(zip(ids, fetched))

        ocr_compact = ascii_norm(" ".join(str(t.get("text") or "") for t in tokens))
        name_queries = queries_norm if queries_norm is not None else {q["norm"] for q in queries}
        ai_name_norm = ascii_norm((ai_hint or {}).get("name") or "")
        try:
            ai_name_conf = clamp(float((ai_hint or {}).get("name_confidence") or 0.0), 0, 1)
        except Exception:
            ai_name_conf = 0.0
        ai_ed, ai_ed_conf = _ai_edition(ai_hint)
        ai_used = bool(ai_hint and ai_name_norm)
        fx = self.fx

        out: list[dict[str, Any]] = []
        for row in rows:
            detail = details.get(row["id"]) or self.catalog.get_detail(row["id"])
            if not detail:
                continue
            cid = row["id"]
            cnorm = row.get("name_norm") or ascii_norm(row.get("name"))
            name_sim = 0.0
            for qn in name_queries:
                s = float(fuzz.WRatio(cnorm, qn)) / 100.0
                if s > name_sim:
                    name_sim = s
            ai_match = False
            if ai_used:
                s_ai = float(fuzz.WRatio(ai_name_norm, cnorm)) / 100.0
                if s_ai >= 0.86:
                    name_sim = max(name_sim, s_ai * 0.98)
                    ai_match = True
                elif ai_name_conf >= 0.55:
                    # The model proposed a different name. Small penalty, not a veto.
                    pass

            onum = hints.get("number_norm")
            cnum = row.get("number_norm") or ""
            num_match = bool(onum and cnum and cnum == onum)
            num_penalty = -0.20 if (onum and cnum and cnum != onum) else 0.0
            ohp, chp = hints.get("hp"), row.get("hp")
            hp_match = False
            hp_penalty = 0.0
            if ohp and chp:
                if int(ohp) == int(chp):
                    hp_match = True
                else:
                    hp_penalty = -0.10
            set_score = _set_match_score(row, hints, detail)
            attack_sim, attacks_matched = _attack_similarity(detail, ocr_compact)
            visual = self.matcher.compare(cid, features, row.get("image_base"))
            visual_score = float(visual.get("visual", 0.0)) if visual.get("available") else 0.0

            ai_bonus = 0.0
            if ai_used and ai_match:
                ai_bonus = 0.08 * ai_name_conf
            elif ai_used and not ai_match and ai_name_conf >= 0.6:
                ai_bonus = -0.05

            score = (
                0.50 * visual_score
                + 0.22 * name_sim
                + 0.05
                + (0.15 if num_match else 0.0)
                + (0.06 if hp_match else 0.0)
                + 0.08 * attack_sim
                + 0.04 * set_score
                - 0.20 * (abs(num_penalty) / 0.20 if num_penalty else 0.0)
                + hp_penalty
                + ai_bonus
            )
            score = clamp(score, 0.02, 0.99)

            printing = choose_printing(detail, hints, ai_hint, fx)
            if ai_ed and ai_ed == printing["edition_key"] and ai_ed_conf >= 0.6:
                printing["edition_conf"] = round(min(0.9, printing["edition_conf"] + 0.05), 3)
            pricing = build_card_pricing(detail, printing["finish_key"], printing["edition_key"], "LP", fx)
            release_year = _year_from_detail(detail)
            cand = {
                "card_id": cid,
                "name": detail.get("name") or row.get("name"),
                "set_id": (detail.get("set") or {}).get("id") or row.get("set_id"),
                "set_name": (detail.get("set") or {}).get("name") or row.get("set_name"),
                "set_code": (detail.get("set") or {}).get("tcgOnline") or row.get("set_code") or "",
                "number": row.get("number") or (detail.get("localId") or ""),
                "printed_total": (detail.get("set") or {}).get("cardCount", {}).get("official") or row.get("set_official"),
                "rarity": detail.get("rarity") or row.get("rarity") or "",
                "hp": detail.get("hp") if detail.get("hp") is not None else row.get("hp"),
                "types": detail.get("types") or row.get("types") or [],
                "illustrator": detail.get("illustrator") or "",
                "category": detail.get("category") or row.get("category") or "",
                "release_date": (detail.get("set") or {}).get("releaseDate") or row.get("release_date") or "",
                "release_year": release_year,
                "image_url": card_image_url(detail.get("image") or row.get("image_base")),
                "confidence": round(score, 3),
                "selected_finish": printing["finish_key"],
                "selected_finish_label": printing["finish_label"],
                "selected_edition": printing["edition_key"],
                "selected_edition_label": printing["edition_label"],
                "market_value": pricing.get("market_value"),
                "price_source": pricing.get("price_source"),
                "_score": round(score, 4),
                "_detail": detail,
                "_printing": printing,
                "_pricing": pricing,
                "_visual": visual,
                "_name_sim": round(name_sim, 4),
                "_num_match": num_match,
                "_hp_match": hp_match,
                "_attack_sim": round(attack_sim, 4),
                "_set_score": round(set_score, 4),
                "_attacks_matched": attacks_matched,
                "_ai_match": ai_match,
                "_name_agg": 0.0,
                "_row": row,
            }
            out.append(cand)
        return out

    def _finalize_best(
        self,
        top: dict[str, Any],
        candidates: list[dict[str, Any]],
        tokens: list[dict[str, Any]],
        hints: dict[str, Any],
        ai_hint: dict[str, Any] | None,
        quality: dict[str, Any],
        source_context: str,
        evidence: dict[str, Any],
        *,
        corrected: bool,
        condition_override: str | None = None,
        finish_override: str | None = None,
        edition_override: str | None = None,
        forced: bool = False,
    ) -> dict[str, Any]:
        fx = self.fx
        detail = top["_detail"]
        printing = top["_printing"]
        if edition_override:
            e_opts = edition_options(detail, fx, printing["finish_key"])
            match = next((o for o in e_opts if o["key"] == edition_override), None)
            if match:
                printing["edition_key"] = match["key"]
                printing["edition_label"] = match["label"]
                printing["edition_conf"] = 0.99 if corrected else printing["edition_conf"]
                printing["edition_uncertain"] = False
        if finish_override and finish_override in {o["key"] for o in finish_options(detail, fx)}:
            fk = canonical_finish(finish_override)
            printing["finish_key"] = fk
            printing["finish_label"] = finish_label(fk)
            printing["finish_conf"] = 0.99 if corrected else printing["finish_conf"]
            printing["finish_uncertain"] = False
        condition = estimate_condition(quality, detail, hints, ai_hint, condition_override, source_context)
        pricing = build_card_pricing(detail, printing["finish_key"], printing["edition_key"], condition["code"], fx)
        # Condition multiplier applies to a re-selected finish if the user changed it.
        top["_pricing"] = pricing
        top["market_value"] = pricing.get("market_value")
        top["selected_finish"] = printing["finish_key"]
        top["selected_finish_label"] = printing["finish_label"]
        top["selected_edition"] = printing["edition_key"]
        top["selected_edition_label"] = printing["edition_label"]
        top["confidence"] = round(0.99 if forced else top["_score"], 3)

        scores_sorted = sorted(candidates, key=lambda c: c["_score"], reverse=True)
        second_score = scores_sorted[1]["_score"] if len(scores_sorted) > 1 else 0.0
        margin = max(0.0, float(top["_score"]) - float(second_score))
        visual_score = float((top.get("_visual") or {}).get("visual") or 0.0)
        name_sim = float(top.get("_name_sim") or 0.0)
        num_match = 1.0 if top.get("_num_match") else 0.0
        hp_match = 1.0 if top.get("_hp_match") else 0.0

        identity = clamp(0.56 * name_sim + 0.34 * visual_score + 0.10 * max(num_match, hp_match) + (0.05 if top.get("_ai_match") else 0.0), 0.05, 0.99)
        printing_conf = 0.50 + max(0.0, float(top["_score"]) - 0.60) * 0.7 + 0.20 * num_match + (0.10 if float(top.get("_set_score") or 0) >= 0.65 else 0.0) + 0.08 * visual_score + min(0.08, margin * 0.6)
        printing_conf = clamp(printing_conf, 0.10, max(0.10, float(top["_score"])))
        if printing["edition_uncertain"]:
            printing_conf = min(printing_conf, 0.55)
        if printing["finish_uncertain"]:
            printing_conf = min(printing_conf, 0.68)
        rarity_conf = clamp(0.60 * printing_conf + 0.35 * identity, 0.05, 0.95)
        if forced:
            identity, printing_conf, rarity_conf = 0.99, 0.95, 0.95
            if printing["edition_uncertain"]:
                printing_conf = 0.80
        scores = {
            "identity": round(identity, 3),
            "printing": round(printing_conf, 3),
            "edition": round(float(printing["edition_conf"]), 3),
            "rarity": round(rarity_conf, 3),
            "condition": round(float(condition["confidence"]), 3),
        }

        flags: list[str] = []
        if printing["edition_uncertain"]:
            flags.append("edition_uncertain")
        if printing["finish_uncertain"]:
            flags.append("finish_uncertain")
        if visual_score < 0.35:
            flags.append("weak_visual_match")
        for qf in quality.get("flags") or []:
            if qf in {"blurry", "strong_glare", "low_resolution", "too_dark", "overexposed"}:
                flags.append(qf)
        if corrected:
            flags.append("manually_corrected")
        if forced:
            flags.append("confirmed_by_user")

        base = {k: v for k, v in top.items() if not k.startswith("_")}
        identification: dict[str, Any] = {
            **base,
            "variant": {
                "finish_key": printing["finish_key"], "finish_label": printing["finish_label"],
                "edition_key": printing["edition_key"], "edition_label": printing["edition_label"],
                "edition_uncertain": printing["edition_uncertain"], "finish_uncertain": printing["finish_uncertain"],
            },
            "condition": condition,
            "scores": scores,
            "confidence": round(0.99 if forced else float(top["_score"]), 3),
            "confirmed": bool(forced),
            "corrected": bool(corrected),
            "model_source": "manual" if forced else "local",
            "flags": list(dict.fromkeys(flags)),
            "notes": list(dict.fromkeys((printing.get("notes") or []) + ([evidence["warnings"][0]] if evidence.get("warnings") else []))),
        }
        evidence = dict(evidence or {})
        evidence["match"] = {
            "name_similarity": round(name_sim, 4),
            "number_match": bool(top.get("_num_match")),
            "hp_match": bool(top.get("_hp_match")),
            "attack_similarity": top.get("_attack_sim"),
            "attacks_matched": top.get("_attacks_matched") or [],
            "set_match": top.get("_set_score"),
            "visual": top.get("_visual") or {},
            "ai_name_match": bool(top.get("_ai_match")),
            "second_candidate_gap": round(margin, 4),
        }
        identification["evidence"] = evidence
        identification["pricing"] = pricing
        return identification

    def _recognize_forced(
        self,
        crop: np.ndarray,
        features: dict[str, Any],
        tokens: list[dict[str, Any]],
        quality: dict[str, Any],
        ai_hint: dict[str, Any] | None,
        hints: dict[str, Any],
        card_id: str,
        finish_override: str | None,
        edition_override: str | None,
        condition_override: str | None,
        previous_candidates: list[dict[str, Any]],
        corrected: bool,
        source_context: str,
    ) -> dict[str, Any]:
        row = self.catalog.get_compact(card_id)
        detail = self.catalog.get_detail(card_id)
        if not row or not detail:
            raise ValueError("Selected catalog card was not found.")
        known = self.catalog.known_names()
        ai_name = str((ai_hint or {}).get("name") or "").strip() or None
        queries = build_name_queries(tokens)
        guesses, _ = find_name_guesses(queries, known, ai_name)
        evidence = self._base_evidence(tokens, hints, guesses, ai_hint, queries)
        queries_norm = {q["norm"] for q in queries}
        evaluated = self._evaluate_rows(
            [row], crop, features, tokens, quality, hints, queries, ai_hint, source_context, queries_norm=queries_norm
        )
        if not evaluated:
            raise ValueError("Could not load card details for the selected catalog card.")
        top = evaluated[0]
        top["_score"] = 0.99
        top["confidence"] = 0.99
        # Keep prior alternatives so the user can switch back or pick another candidate.
        alternatives: list[dict[str, Any]] = []
        seen = {top["card_id"]}
        for pc in previous_candidates:
            if isinstance(pc, dict) and pc.get("card_id") and pc["card_id"] not in seen:
                pc2 = dict(pc)
                pc2.setdefault("_score", float(pc.get("confidence") or 0.1))
                pc2.setdefault("confidence", round(float(pc2["_score"]), 3))
                alternatives.append(pc2)
                seen.add(pc["card_id"])
        all_cands = [top] + alternatives[:5]
        best = self._finalize_best(
            top, all_cands, tokens, hints, ai_hint, quality, source_context, evidence,
            corrected=corrected, condition_override=condition_override,
            finish_override=finish_override, edition_override=edition_override, forced=True,
        )
        return {
            "identified": True, "best": best, "candidates": all_cands,
            "evidence": evidence, "quality": quality, "features": features, "hints": hints,
        }

    # ---------------------------------------------------------- serialization
    @staticmethod
    def public_candidate(cand: dict[str, Any]) -> dict[str, Any]:
        return {
            "card_id": cand.get("card_id"),
            "name": cand.get("name"),
            "set_id": cand.get("set_id"),
            "set_name": cand.get("set_name"),
            "set_code": cand.get("set_code") or "",
            "number": cand.get("number"),
            "printed_total": cand.get("printed_total"),
            "rarity": cand.get("rarity") or "",
            "hp": cand.get("hp"),
            "release_date": cand.get("release_date") or "",
            "image_url": cand.get("image_url") or "",
            "confidence": round(float(cand.get("confidence") or cand.get("_score") or 0.0), 3),
            "selected_finish": cand.get("selected_finish"),
            "selected_finish_label": cand.get("selected_finish_label") or "",
            "selected_edition": cand.get("selected_edition"),
            "selected_edition_label": cand.get("selected_edition_label") or "",
            "market_value": cand.get("market_value"),
            "price_source": cand.get("price_source"),
        }
