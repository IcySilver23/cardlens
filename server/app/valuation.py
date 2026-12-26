from __future__ import annotations

import re
from typing import Any

from . import config

CONDITIONS: dict[str, dict[str, Any]] = {
    "NM": {"label": "Near Mint", "multiplier": 1.00, "range": "NM"},
    "LP": {"label": "Lightly Played", "multiplier": 0.80, "range": "LP"},
    "MP": {"label": "Moderately Played", "multiplier": 0.60, "range": "MP"},
    "HP": {"label": "Heavily Played", "multiplier": 0.40, "range": "HP"},
    "DMG": {"label": "Damaged", "multiplier": 0.25, "range": "DMG"},
}

EDITION_LABELS = {
    "standard": "Standard",
    "unlimited": "Unlimited",
    "first_edition": "1st Edition",
    "shadowless": "Shadowless",
    "1999_2000": "1999–2000 Copyright",
}

FINISH_LABELS = {
    "normal": "Normal",
    "holofoil": "Holofoil",
    "reverse-holofoil": "Reverse Holofoil",
    "1st-edition-holofoil": "1st Edition Holofoil",
    "1st-edition-normal": "1st Edition Normal",
    "1st-edition-reverse-holofoil": "1st Edition Reverse Holofoil",
    "unlimited-holofoil": "Unlimited Holofoil",
    "unlimited-normal": "Unlimited Normal",
    "w-promo": "Promo",
}


def _num(value: Any) -> float | None:
    try:
        f = float(value)
        if f > 0 and f == f and f not in (float("inf"), float("-inf")):
            return f
    except Exception:
        pass
    return None


def canonical_finish(key: str) -> str:
    k = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", str(key or ""))
    k = k.replace("_", "-").lower().strip("-")
    aliases = {
        "holo": "holofoil",
        "reverse-holo": "reverse-holofoil",
        "reverse": "reverse-holofoil",
        "reverse-holofoil": "reverse-holofoil",
        "reverse-holofoil": "reverse-holofoil",
        "1st-edition-holo": "1st-edition-holofoil",
        "1st-edition": "1st-edition-holofoil",
        "first-edition-holofoil": "1st-edition-holofoil",
        "first-edition-normal": "1st-edition-normal",
        "unlimited": "unlimited-normal",
        "unlimited-holo": "unlimited-holofoil",
    }
    k = aliases.get(k, k)
    if k in FINISH_LABELS:
        return k
    if "reverse" in k and "1st" in k:
        return "1st-edition-reverse-holofoil"
    if "reverse" in k:
        return "reverse-holofoil"
    if "1st" in k or "first" in k:
        return "1st-edition-holofoil" if ("holo" in k or "normal" not in k) else "1st-edition-normal"
    if "holo" in k:
        return "holofoil"
    if "promo" in k:
        return "w-promo"
    if "normal" in k or "non-holo" in k:
        return "normal"
    return k


def finish_label(key: str) -> str:
    if key in FINISH_LABELS:
        return FINISH_LABELS[key]
    return " ".join(w.capitalize() for w in re.split(r"[-_]", key) if w)


def finish_kind(key: str) -> str:
    k = canonical_finish(key)
    if "reverse" in k:
        return "reverse"
    if "holo" in k or k == "w-promo":
        return "holo"
    return "normal"


def _tcg_item_price(item: dict[str, Any]) -> tuple[float | None, float | None, float | None]:
    if not isinstance(item, dict):
        return None, None, None
    market = _num(item.get("marketPrice")) or _num(item.get("midPrice")) or _num(item.get("directLowPrice")) or _num(item.get("lowPrice"))
    low = _num(item.get("lowPrice")) or _num(item.get("directLowPrice"))
    high = _num(item.get("highPrice")) or market
    return market, low, high


def _price_from_pricing_block(pricing: dict[str, Any] | None, finish_key: str, fx: float) -> dict[str, Any] | None:
    """Get a USD price for one finish from a TCGdex pricing block.

    TCGplayer market is preferred. Cardmarket trend (EUR converted) is the fallback.
    """
    if not isinstance(pricing, dict):
        return None
    finish_key = canonical_finish(finish_key)
    tcg = pricing.get("tcgplayer") if isinstance(pricing.get("tcgplayer"), dict) else {}
    tcg_items: dict[str, dict[str, Any]] = {}
    for k, v in tcg.items():
        if isinstance(v, dict) and _tcg_item_price(v)[0] is not None:
            tcg_items[canonical_finish(k)] = v
    if finish_key in tcg_items:
        m, lo, hi = _tcg_item_price(tcg_items[finish_key])
        if m is not None:
            return {
                "usd": m, "native": m, "currency": "USD", "source": "TCGplayer market",
                "low": lo if lo is not None else round(m * 0.8, 2),
                "high": hi if hi is not None else round(m * 1.15, 2),
                "updated_at": tcg.get("updated"),
                "tcg_key": finish_key,
            }
    # If the detailed variant has a single TCGplayer finish, use it.
    expected_kind = finish_kind(finish_key)
    for k, v in tcg_items.items():
        if finish_kind(k) == expected_kind and (finish_key.startswith("1st") == k.startswith("1st")):
            m, lo, hi = _tcg_item_price(v)
            if m is not None:
                return {
                    "usd": m, "native": m, "currency": "USD", "source": "TCGplayer market",
                    "low": lo if lo is not None else round(m * 0.8, 2),
                    "high": hi if hi is not None else round(m * 1.15, 2),
                    "updated_at": tcg.get("updated"),
                    "tcg_key": k,
                }
    cm = pricing.get("cardmarket") if isinstance(pricing.get("cardmarket"), dict) else {}
    if cm:
        use_holo = expected_kind == "holo" or finish_key.startswith("1st")
        candidates: list[tuple[str, float]] = []
        preferred = ["trend", "avg30", "avg", "avg7", "avg1"]
        if use_holo:
            for base in preferred:
                val = _num(cm.get(f"{base}-holo"))
                if val is not None:
                    candidates.append((f"{base}-holo", val))
        if not candidates:
            for base in preferred:
                val = _num(cm.get(base))
                if val is not None:
                    candidates.append((base, val))
        if candidates:
            field, native = candidates[0]
            return {
                "usd": round(native * fx, 2), "native": native, "currency": "EUR", "source": "Cardmarket trend (EUR→USD)",
                "low": round((_num(cm.get("low-holo" if use_holo else "low")) or native * 0.75) * fx, 2),
                "high": round(native * fx * 1.3, 2),
                "updated_at": cm.get("updated"),
                "cardmarket_field": field,
                "cm_low": _num(cm.get("low-holo" if use_holo else "low")),
            }
    return None


def finish_options(detail: dict[str, Any], fx: float) -> list[dict[str, Any]]:
    pricing = detail.get("pricing") or {}
    tcg = pricing.get("tcgplayer") if isinstance(pricing.get("tcgplayer"), dict) else {}
    out: dict[str, dict[str, Any]] = {}
    for k, v in tcg.items():
        if not isinstance(v, dict):
            continue
        m, lo, hi = _tcg_item_price(v)
        if m is None:
            continue
        ck = canonical_finish(k)
        if ck not in out:
            out[ck] = {
                "key": ck, "label": finish_label(ck), "market_value": round(m, 2),
                "low_value": round(lo, 2) if lo else round(m * 0.8, 2),
                "high_value": round(hi, 2) if hi else round(m * 1.15, 2),
                "source": "TCGplayer market",
            }
    if not out:
        # Cardmarket-only fallback. Infer the finish from the card's variant flags.
        variants = detail.get("variants") or {}
        keys: list[str] = []
        if variants.get("holo"):
            keys.append("holofoil")
        if variants.get("normal") or variants.get("firstEdition"):
            keys.append("normal")
        if not keys:
            keys.append("holofoil" if variants.get("holo") else "normal")
        for ck in dict.fromkeys(keys):
            info = _price_from_pricing_block(pricing, ck, fx)
            if info:
                out[ck] = {
                    "key": ck, "label": finish_label(ck), "market_value": round(info["usd"], 2),
                    "low_value": info["low"], "high_value": info["high"], "source": info["source"],
                }
    if not out:
        out["normal"] = {
            "key": "normal", "label": "Normal", "market_value": None,
            "low_value": None, "high_value": None, "source": None,
        }
    return list(out.values())


def _edition_key_from_subtype(subtype: Any) -> str | None:
    s = str(subtype or "").lower().strip().replace("_", "-")
    if not s:
        return None
    if "1999" in s or "2000" in s:
        return "1999_2000"
    if "shadowless" in s:
        return "shadowless"
    if "1st" in s or "first" in s:
        return "first_edition"
    if "unlimited" in s:
        return "unlimited"
    return None


def edition_options(detail: dict[str, Any], fx: float, finish_key: str | None = None) -> list[dict[str, Any]]:
    variants = detail.get("variants") or {}
    detailed = detail.get("variants_detailed") or []
    set_info = detail.get("set") or {}
    release = str(set_info.get("releaseDate") or detail.get("release_date") or "")
    year_m = re.search(r"(19|20)\d{2}", release)
    year = int(year_m.group(0)) if year_m else None
    vintage = year is not None and year <= 2003
    fk = canonical_finish(finish_key or ("holofoil" if variants.get("holo") else "normal"))
    kind = finish_kind(fk)

    opts: dict[str, dict[str, Any]] = {}
    for vd in detailed:
        if not isinstance(vd, dict):
            continue
        subtype = _edition_key_from_subtype(vd.get("subtype"))
        if not subtype:
            continue
        vtype = str(vd.get("type") or "").lower()
        vkind = "reverse" if "reverse" in vtype else ("holo" if "holo" in vtype else "normal")
        if vkind != kind and kind in {"normal", "holo", "reverse"}:
            # A reverse-holo detail entry uses type "reverse"; a normal detail entry uses "normal".
            if not (subtype in {"first_edition", "unlimited", "shadowless"} and vkind == kind):
                continue
        price = _price_from_pricing_block(vd.get("pricing"), fk, fx)
        if not price:
            # try a variant's own TCGplayer key regardless of requested finish
            vp = vd.get("pricing") or {}
            price = _price_from_pricing_block(vp, fk, fx)
        existing = opts.get(subtype)
        if price:
            value = round(float(price["usd"]), 2)
            if existing is None or (existing.get("market_value") is None) or (
                price["source"].startswith("TCGplayer") and not str(existing.get("source", "")).startswith("TCGplayer")
            ):
                opts[subtype] = {
                    "key": subtype, "label": EDITION_LABELS.get(subtype, subtype),
                    "market_value": value, "source": price["source"], "estimated": False,
                }
        elif existing is None:
            opts[subtype] = {
                "key": subtype, "label": EDITION_LABELS.get(subtype, subtype),
                "market_value": None, "source": None, "estimated": False,
            }

    if not vintage:
        return [{"key": "standard", "label": "Standard", "market_value": None, "source": None, "selected": True}]

    # First edition: prefer an explicit 1st-edition TCGplayer price key if one exists.
    if variants.get("firstEdition") or "first_edition" in opts:
        first_val = opts.get("first_edition", {}).get("market_value")
        first_src = opts.get("first_edition", {}).get("source")
        pricing = detail.get("pricing") or {}
        tcg = pricing.get("tcgplayer") if isinstance(pricing.get("tcgplayer"), dict) else {}
        for k, v in tcg.items():
            if isinstance(v, dict) and "1st" in canonical_finish(k):
                m, _, _ = _tcg_item_price(v)
                if m is not None:
                    first_val, first_src = round(m, 2), "TCGplayer market"
                    break
        if "first_edition" not in opts or first_val is not None:
            opts["first_edition"] = {
                "key": "first_edition", "label": "1st Edition",
                "market_value": first_val, "source": first_src, "estimated": False,
            }
    if "unlimited" not in opts:
        opts["unlimited"] = {
            "key": "unlimited", "label": "Unlimited", "market_value": None, "source": None, "estimated": False,
        }
    order = ["unlimited", "first_edition", "shadowless", "1999_2000"]
    return [opts[k] for k in order if k in opts]


def _infer_release_year(detail: dict[str, Any]) -> int | None:
    set_info = detail.get("set") or {}
    release = str(set_info.get("releaseDate") or detail.get("release_date") or "")
    m = re.search(r"(19|20)\d{2}", release)
    return int(m.group(0)) if m else None


def market_for_selection(
    detail: dict[str, Any],
    finish_key: str,
    edition_key: str,
    fx: float,
    f_opts: list[dict[str, Any]] | None = None,
    e_opts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Pick the market price for one exact finish + edition selection."""
    f_opts = f_opts if f_opts is not None else finish_options(detail, fx)
    e_opts = e_opts if e_opts is not None else edition_options(detail, fx, finish_key)
    fk = canonical_finish(finish_key)
    pk = detail.get("pricing") or {}

    f_match = next((o for o in f_opts if o["key"] == fk), None)
    if f_match is None:
        f_match = next((o for o in f_opts if finish_kind(o["key"]) == finish_kind(fk) and o.get("market_value") is not None), None)
    e_match = next((o for o in e_opts if o["key"] == edition_key), None)

    # Explicit 1st-edition TCGplayer finish keys.
    if edition_key == "first_edition":
        tcg = pk.get("tcgplayer") if isinstance(pk.get("tcgplayer"), dict) else {}
        for k, v in tcg.items():
            if isinstance(v, dict) and "1st" in canonical_finish(k) and finish_kind(canonical_finish(k)) == finish_kind(fk):
                m, lo, hi = _tcg_item_price(v)
                if m is not None:
                    return {
                        "usd": round(m, 2), "source": "TCGplayer market (1st Edition)",
                        "low": round(lo or m * 0.8, 2), "high": round(hi or m * 1.15, 2),
                        "finish_key": fk, "edition_key": edition_key,
                        "priced_exact_edition": True, "updated_at": tcg.get("updated"),
                    }
        if e_match and e_match.get("market_value") is not None:
            return {
                "usd": e_match["market_value"], "source": e_match.get("source") or "Edition variant",
                "low": None, "high": None, "finish_key": fk, "edition_key": edition_key,
                "priced_exact_edition": True,
            }
    elif edition_key in {"shadowless", "1999_2000"}:
        if e_match and e_match.get("market_value") is not None:
            base_val = float(e_match["market_value"])
            return {
                "usd": round(base_val, 2), "source": e_match.get("source") or "Edition variant",
                "low": None, "high": None, "finish_key": fk, "edition_key": edition_key,
                "priced_exact_edition": True,
            }

    # Normal path: TCGplayer finish, then Cardmarket, then any edition option value.
    if f_match and f_match.get("market_value") is not None:
        return {
            "usd": round(float(f_match["market_value"]), 2), "source": f_match.get("source"),
            "low": f_match.get("low_value"), "high": f_match.get("high_value"),
            "finish_key": fk, "edition_key": edition_key,
            "priced_exact_edition": edition_key in {"standard", "unlimited"},
        }
    fbk = _price_from_pricing_block(pk, fk, fx)
    if fbk:
        return {
            "usd": round(float(fbk["usd"]), 2), "source": fbk["source"], "low": fbk.get("low"), "high": fbk.get("high"),
            "finish_key": fk, "edition_key": edition_key,
            "priced_exact_edition": edition_key in {"standard", "unlimited"},
            "updated_at": fbk.get("updated_at"),
        }
    if e_match and e_match.get("market_value") is not None:
        return {
            "usd": round(float(e_match["market_value"]), 2), "source": e_match.get("source"),
            "low": None, "high": None, "finish_key": fk, "edition_key": edition_key,
            "priced_exact_edition": edition_key in {"standard", "unlimited"},
        }
    return {
        "usd": None, "source": None, "low": None, "high": None, "finish_key": fk,
        "edition_key": edition_key, "priced_exact_edition": False,
    }


def condition_prices(market_value: float | None) -> list[dict[str, Any]]:
    out = []
    if market_value is None:
        for code, meta in CONDITIONS.items():
            out.append({"code": code, "label": meta["label"], "multiplier": meta["multiplier"], "value": None})
        return out
    for code, meta in CONDITIONS.items():
        out.append(
            {
                "code": code, "label": meta["label"], "multiplier": meta["multiplier"],
                "value": round(market_value * meta["multiplier"], 2),
            }
        )
    return out


def valuation_for_condition(market_value: float | None, condition_code: str) -> dict[str, Any]:
    code = condition_code if condition_code in CONDITIONS else "LP"
    meta = CONDITIONS[code]
    if market_value is None:
        resale = fees = net = None
    else:
        resale = round(market_value * meta["multiplier"] * config.QUICK_SALE_FACTOR, 2)
        fees = round(resale * config.SELL_FEE_RATE + config.SELL_FEE_FIXED, 2) if resale > 0 else 0.0
        net = round(resale - fees, 2)
    return {
        "condition": code,
        "condition_label": meta["label"],
        "condition_multiplier": meta["multiplier"],
        "realistic_resale": resale,
        "estimated_fees": fees,
        "net_value": net,
    }


def build_card_pricing(
    detail: dict[str, Any],
    finish_key: str,
    edition_key: str,
    condition_code: str,
    fx: float,
) -> dict[str, Any]:
    f_opts = finish_options(detail, fx)
    e_opts = edition_options(detail, fx, finish_key)
    sel = market_for_selection(detail, finish_key, edition_key, fx, f_opts, e_opts)
    market = sel.get("usd")
    val = valuation_for_condition(market, condition_code)
    pricing_block = detail.get("pricing") or {}
    cm = pricing_block.get("cardmarket") if isinstance(pricing_block.get("cardmarket"), dict) else {}
    tcg = pricing_block.get("tcgplayer") if isinstance(pricing_block.get("tcgplayer"), dict) else {}

    sources: list[dict[str, Any]] = []
    if market is not None:
        sources.append(
            {
                "name": "TCGplayer" if str(sel.get("source", "")).startswith("TCGplayer") else "TCGdex / Cardmarket",
                "price": market, "currency": "USD", "condition": "Near Mint",
                "updated_at": sel.get("updated_at") or tcg.get("updated") or (detail.get("pricing") or {}).get("updated"),
                "role": "Selected printing market price",
            }
        )
    if cm:
        use_holo = finish_kind(finish_key) == "holo"
        cm_trend = _num(cm.get("trend-holo" if use_holo else "trend")) or _num(cm.get("trend")) or _num(cm.get("avg"))
        if cm_trend is not None:
            sources.append(
                {
                    "name": "Cardmarket", "price": round(cm_trend * fx, 2), "currency": "USD",
                    "native_price": cm_trend, "native_currency": "EUR", "condition": "Near Mint",
                    "updated_at": cm.get("updated"), "role": "Trend price, converted with current FX",
                }
            )

    # Recent averages: Cardmarket publishes 1/7/30-day averages. They are not verified sold prices.
    recent: list[dict[str, Any]] = []
    use_holo = finish_kind(finish_key) == "holo"
    for label, field in (("1 day", "avg1"), ("7 days", "avg7"), ("30 days", "avg30")):
        v = _num(cm.get(f"{field}-holo" if use_holo else field)) if cm else None
        if v is None and cm:
            v = _num(cm.get(field))
        if v is not None:
            recent.append({"label": label, "value": round(v * fx, 2), "native_value": v, "native_currency": "EUR"})
    direction = "flat"
    a1 = next((r["value"] for r in recent if r["label"] == "1 day"), None)
    a7 = next((r["value"] for r in recent if r["label"] == "7 days"), None)
    a30 = next((r["value"] for r in recent if r["label"] == "30 days"), None)
    if a7 is not None and a30 is not None and a30 > 0:
        change = (a7 - a30) / a30
        direction = "up" if change > 0.04 else ("down" if change < -0.04 else "flat")

    f_alts = []
    for o in f_opts:
        f_alts.append(
            {
                "key": o["key"], "label": o["label"], "market_value": o.get("market_value"),
                "selected": o["key"] == sel.get("finish_key"), "source": o.get("source"),
            }
        )
    if sel.get("finish_key") and not any(a["key"] == sel["finish_key"] for a in f_alts):
        f_alts.append(
            {"key": sel["finish_key"], "label": finish_label(sel["finish_key"]), "market_value": market, "selected": True, "source": sel.get("source")}
        )
    e_alts = []
    for o in e_opts:
        e_alts.append(
            {
                "key": o["key"], "label": o["label"], "market_value": o.get("market_value"),
                "selected": o["key"] == sel.get("edition_key"), "source": o.get("source"),
                "estimated": bool(o.get("estimated")),
            }
        )
    if sel.get("edition_key") and not any(a["key"] == sel["edition_key"] for a in e_alts):
        e_alts.append(
            {
                "key": sel["edition_key"], "label": EDITION_LABELS.get(sel["edition_key"], sel["edition_key"]),
                "market_value": market if sel.get("priced_exact_edition") else None, "selected": True,
                "source": sel.get("source"), "estimated": False,
            }
        )

    notes: list[str] = []
    exact = bool(sel.get("priced_exact_edition"))
    price_conf = 0.15
    if market is None:
        price_conf = 0.08
        notes.append("No market price is available for this card from the connected price sources.")
    elif not exact:
        price_conf = 0.42
        notes.append(
            f"The price shown is for {finish_label(sel.get('finish_key') or finish_key)} (regular market listing), not a separately verified "
            f"{EDITION_LABELS.get(sel.get('edition_key') or edition_key, 'selected edition')} price. Treat this value as a baseline only."
        )
    elif str(sel.get("source", "")).startswith("TCGplayer"):
        price_conf = 0.90
    elif "Cardmarket" in str(sel.get("source", "")):
        price_conf = 0.66
        notes.append("TCGplayer has no listing for this printing; value uses Cardmarket trend converted to USD.")
    if detail.get("_offline"):
        price_conf = 0.10
        notes.append("The live card detail could not be loaded. The price may be missing or out of date.")
    if not exact and edition_key in {"first_edition", "shadowless"}:
        notes.append("This edition can sell for much more than the baseline shown. Confirm the exact printing and check recent sold listings before making an offer.")
    notes.append("No verified per-sale feed is connected. Recent averages come from Cardmarket and are not confirmed sold prices.")

    return {
        "currency": "USD",
        "market_value": round(market, 2) if market is not None else None,
        "low_value": sel.get("low"),
        "high_value": sel.get("high"),
        "selected_finish": sel.get("finish_key"),
        "selected_finish_label": finish_label(sel.get("finish_key") or finish_key),
        "selected_edition": sel.get("edition_key"),
        "selected_edition_label": EDITION_LABELS.get(sel.get("edition_key") or edition_key, str(sel.get("edition_key") or edition_key)),
        "price_source": sel.get("source"),
        "price_confidence": round(float(price_conf), 2),
        "price_is_exact_printing": exact,
        "realistic_resale": val["realistic_resale"],
        "estimated_fees": val["estimated_fees"],
        "net_value": val["net_value"],
        "condition_prices": condition_prices(market),
        "finish_alternatives": f_alts,
        "edition_alternatives": e_alts,
        "sources": sources,
        "recent_averages": recent,
        "trend": {"direction": direction, "avg_1d": a1, "avg_7d": a7, "avg_30d": a30},
        "notes": notes,
        "fx_rate_eur_usd": round(fx, 4),
        "updated_at": (detail.get("pricing") or {}).get("updated") or tcg.get("updated") or cm.get("updated"),
    }
