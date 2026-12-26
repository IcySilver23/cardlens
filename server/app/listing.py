from __future__ import annotations

import html as html_lib
import ipaddress
import json
import re
import socket
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from . import config
from .price_guard import (
    find_real_dollar_amount,
    is_free_price_text,
    placeholder_display,
    placeholder_note,
    placeholder_price_reason,
)

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
ALLOWED_SITE_SUFFIXES = ("facebook.com", "fb.com", "fb.me", "messenger.com")
ALLOWED_IMAGE_SUFFIXES = ("fbcdn.net", "facebook.com", "fbsbx.com")


def extract_url(text: str) -> str | None:
    m = re.search(r"https?://[^\s<>'\"]+", str(text or ""))
    if not m:
        return None
    return m.group(0).rstrip(").,]")


def _host_matches(host: str, suffixes: tuple[str, ...]) -> bool:
    h = (host or "").lower().strip(".")
    return any(h == s or h.endswith("." + s) for s in suffixes)


def is_facebook_url(url: str) -> bool:
    try:
        p = urlparse(url)
        return p.scheme in {"http", "https"} and _host_matches(p.hostname or "", ALLOWED_SITE_SUFFIXES)
    except Exception:
        return False


def _public_remote_image(url: str) -> bool:
    """Allow only public HTTPS images from Facebook/Meta CDNs to avoid SSRF."""
    try:
        p = urlparse(url)
        if p.scheme != "https" or not _host_matches(p.hostname or "", ALLOWED_IMAGE_SUFFIXES):
            return False
        infos = socket.getaddrinfo(p.hostname, 443, proto=socket.IPPROTO_TCP)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
        return True
    except Exception:
        return False


def _parse_price(text: Any) -> float | None:
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return round(float(text), 2) if 0 <= float(text) < 1_000_000 else None
    s = str(text).strip()
    if not s:
        return None
    s = s.replace(",", "")
    m = re.search(r"(\d+(?:\.\d{1,2})?)", s)
    if not m:
        return None
    try:
        val = float(m.group(1))
        return round(val, 2) if 0 <= val < 1_000_000 else None
    except Exception:
        return None


def _clean_image_url(raw: str) -> str | None:
    if not raw:
        return None
    u = html_lib.unescape(str(raw)).strip().strip('"').replace("\\/", "/").replace("\\u0025", "%").replace("\\u0026", "&")
    if u.startswith("//"):
        u = "https:" + u
    if not u.startswith("https://"):
        return None
    return u


def _looks_like_listing_image(url: str) -> bool:
    """Reject JS/CSS/font files that also live on Facebook's CDN."""
    try:
        p = urlparse(url)
    except Exception:
        return False
    host = (p.hostname or "").lower()
    path = (p.path or "").lower()
    if "/rsrc.php" in path:
        return False
    if any(path.endswith(ext) for ext in (".js", ".css", ".woff", ".woff2", ".ttf", ".otf", ".svg", ".ico", ".map")):
        return False
    if any(path.endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif")):
        return True
    # Marketplace photos usually come from scontent CDNs and often have no file extension.
    return "scontent" in host


def parse_listing_html(html: str, base_url: str) -> dict[str, Any]:
    """Pull title, price and images from public page metadata, if Facebook exposes it."""
    soup = BeautifulSoup(html or "", "html.parser")
    title = ""
    description = ""
    price = None

    def meta(prop: str) -> str:
        tag = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
        return str(tag.get("content") or "").strip() if tag else ""

    title = meta("og:title") or (soup.title.get_text(" ", strip=True) if soup.title else "")
    description = meta("og:description") or meta("description")
    for key in ("product:price:amount", "og:price:amount", "twitter:data1", "price"):
        val = meta(key)
        if val:
            p = _parse_price(val)
            if p is not None:
                price = p
                break

    images: list[str] = []
    for tag in soup.find_all("meta", attrs={"property": ["og:image", "og:image:secure_url", "twitter:image"]}):
        cu = _clean_image_url(str(tag.get("content") or ""))
        if cu and cu not in images:
            images.append(cu)

    # JSON-LD product blocks.
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(script.string or "")
        except Exception:
            continue
        items = data if isinstance(data, list) else [data]
        for obj in items:
            if not isinstance(obj, dict):
                continue
            if not title and obj.get("name"):
                title = str(obj["name"])
            if not description and obj.get("description"):
                description = str(obj["description"])
            offers = obj.get("offers")
            if isinstance(offers, dict):
                if price is None:
                    price = _parse_price(offers.get("price") or offers.get("lowPrice"))
            elif isinstance(offers, list) and offers and price is None:
                price = _parse_price(offers[0].get("price") if isinstance(offers[0], dict) else None)
            imgs = obj.get("image")
            if isinstance(imgs, str):
                imgs = [imgs]
            if isinstance(imgs, list):
                for im in imgs:
                    if isinstance(im, dict):
                        im = im.get("url")
                    cu = _clean_image_url(urljoin(base_url, str(im or "")))
                    if cu and cu not in images:
                        images.append(cu)

    if len(images) < config.MAX_REMOTE_IMAGES:
        for m in re.findall(r"https?:\\?/\\?/[^\"'\\\s<>]+?fbcdn\.net[^\"'\\\s<>]+", html or ""):
            cu = _clean_image_url(m)
            if cu and cu not in images:
                images.append(cu)
            if len(images) >= config.MAX_REMOTE_IMAGES:
                break

    # Public previews often put the price only in the description or title, for example
    # "POKEMON CARDS - $50, in Woodbridge, Virginia".
    if price is None:
        for hint_text in (description, title):
            m = re.search(r"\$\s?(\d[\d,]*(?:\.\d{1,2})?)", str(hint_text or ""))
            if not m:
                m = re.search(r"\bUSD\s?(\d[\d,]*(?:\.\d{1,2})?)", str(hint_text or ""), flags=re.I)
            if m:
                price = _parse_price(m.group(1))
                if price is not None:
                    break

    # Price from visible text patterns like "$1,250" as last resort.
    if price is None:
        text = soup.get_text(" ", strip=True)
        m = re.search(r"\$\s?(\d[\d,]*(?:\.\d{1,2})?)", text[:4000])
        if m:
            price = _parse_price(m.group(1))

    # Placeholder asks such as Free, $1, $11, $1234 or $9999 are not real prices.
    # Drop them and try to find a real amount in the title or description instead.
    placeholder = ""
    placeholder_reason = ""
    if price is not None:
        reason = placeholder_price_reason(price)
        if reason:
            placeholder = placeholder_display(price)
            placeholder_reason = reason
            price = None
    if placeholder:
        for hint_text in (description, title):
            real = find_real_dollar_amount(hint_text)
            if real is not None:
                price = real
                placeholder = ""
                placeholder_reason = ""
                break
    if price is None and not placeholder and is_free_price_text(f"{title} {description}"):
        placeholder = "Free"
        placeholder_reason = "free"

    image_urls = []
    for u in images:
        if not _looks_like_listing_image(u):
            continue
        if _public_remote_image(u) and u not in image_urls:
            image_urls.append(u)
        if len(image_urls) >= config.MAX_REMOTE_IMAGES:
            break

    title = re.sub(r"\s+", " ", title or "").strip()[:200]
    description = re.sub(r"\s+", " ", description or "").strip()[:600]
    return {
        "title": title, "description": description, "price": price, "images": image_urls,
        "price_placeholder": bool(placeholder), "price_display": placeholder,
        "price_note": placeholder_note(placeholder, placeholder_reason) if placeholder else "",
    }


def import_listing(url_or_text: str) -> dict[str, Any]:
    url = extract_url(url_or_text) or str(url_or_text or "").strip()
    if not url:
        return {"ok": False, "blocked": False, "message": "Paste a Facebook Marketplace share link first.", "url": "", "images": []}
    if not is_facebook_url(url):
        return {
            "ok": False, "blocked": False, "images": [],
            "message": "Only Facebook Marketplace links are supported. You can still upload screenshots or photos of any listing.",
            "url": url,
        }
    blocked_message = (
        "Facebook did not share this listing publicly. Marketplace often requires a logged-in session. "
        "Upload screenshots or photos of the listing instead. A share link only helps record the source."
    )
    try:
        with httpx.Client(headers=BROWSER_HEADERS, follow_redirects=True, timeout=14) as client:
            r = client.get(url)
        final_url = str(r.url)
        lower_final = final_url.lower()
        html = r.text if r.status_code < 400 else ""
        data = parse_listing_html(html, final_url) if html else {
            {"title": "", "description": "", "price": None, "images": [], "price_placeholder": False, "price_display": "", "price_note": ""}
        }
        login_title = re.search(r"log in|log into facebook|login|sign up", data["title"].lower())
        generic_title = data["title"].strip().lower() in {"facebook", "log in", "login", "marketplace", "facebook marketplace"}
        looks_blocked = (
            r.status_code >= 400
            or "/login" in lower_final
            or "login" in lower_final
            or bool(login_title)
            or generic_title
            or not data["images"]
            or ("checkpoint" in lower_final)
        )
        if looks_blocked:
            return {
                "ok": False, "blocked": True, "url": url, "final_url": final_url, "images": [],
                "title": data["title"] or "", "price": None, "description": "",
                "price_placeholder": bool(data.get("price_placeholder")), "price_note": data.get("price_note") or "",
                "message": blocked_message,
            }
        return {
            "ok": True, "blocked": False, "url": url, "final_url": final_url,
            "title": data["title"], "description": data["description"], "price": data["price"],
            "price_placeholder": bool(data.get("price_placeholder")), "price_display": data.get("price_display") or "",
            "price_note": data.get("price_note") or "", "images": data["images"],
            "message": (
                f"Imported {len(data['images'])} photo(s) from the public preview."
                if data["images"] else "The listing opened, but no public photos were exposed. Add screenshots or photos."
            ),
        }
    except Exception as exc:
        return {
            "ok": False, "blocked": True, "url": url, "images": [],
            "price_placeholder": False, "price_note": "",
            "message": f"{blocked_message} (Details: {str(exc)[:120]})",
        }


def download_remote_image(url: str, dest: str | None = None) -> tuple[str, bytes]:
    """Download one allowed remote listing image with size limits. Raises ValueError."""
    if not _public_remote_image(url):
        raise ValueError("Image URL is not an allowed public Facebook/Meta image link.")
    max_bytes = config.MAX_UPLOAD_BYTES
    try:
        with httpx.Client(headers={"User-Agent": BROWSER_HEADERS["User-Agent"]}, follow_redirects=True, timeout=20) as client:
            with client.stream("GET", url) as r:
                r.raise_for_status()
                ctype = str(r.headers.get("content-type") or "").lower()
                if ctype and not ctype.startswith("image/"):
                    raise ValueError("Remote URL did not return an image.")
                chunks: list[bytes] = []
                total = 0
                for chunk in r.iter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError("Remote image is larger than the upload limit.")
                    chunks.append(chunk)
        return url, b"".join(chunks)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Could not download remote image: {str(exc)[:100]}")
