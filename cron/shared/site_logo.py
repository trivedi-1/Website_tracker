"""Logo of a website added on the dashboard, taken from the website itself (standard library only).

fetch() reads the website's home page, finds its icon (apple-touch-icon, icon, or /favicon.ico),
and saves it as logos/<table>.png|jpg|gif when it really is a PNG, JPEG or GIF picture.
find() gives the saved file name, or "" when the website has none. Never raises.
"""
import re
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import netguard

LOGO_DIR = Path(__file__).resolve().parent / "logos"
UA = "Mozilla/5.0 (X11; Linux x86_64) SiteMonitor/1.0"
MAX_BYTES = 1_000_000


def find(table):
    for ext in ("png", "jpg", "gif"):
        if (LOGO_DIR / f"{table}.{ext}").is_file():
            return f"{table}.{ext}"
    return ""


def _kind(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    return ""


def _get(opener, url, timeout, limit):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with opener.open(req, timeout=timeout) as resp:
        return resp.read(limit)


def _candidates(page_url, html_text):
    found = []
    for tag in re.findall(r"<link\b[^>]*>", html_text, re.I):
        rel = re.search(r"""rel\s*=\s*["']([^"']*)["']""", tag, re.I)
        href = re.search(r"""href\s*=\s*["']([^"']*)["']""", tag, re.I)
        if not rel or not href or "icon" not in rel.group(1).lower():
            continue
        found.append(("apple" not in rel.group(1).lower(), urljoin(page_url, href.group(1).strip())))
    found.sort(key=lambda c: c[0])   # apple-touch-icon (usually the larger picture) first
    urls = [u for _, u in found] + [urljoin(page_url, "/favicon.ico")]
    return list(dict.fromkeys(u for u in urls if urlsplit(u).scheme in ("http", "https")))


def fetch(url, table, allow_private=False, timeout=10):
    try:
        opener = netguard.opener(allow_private)
        html_text = _get(opener, url, timeout, 500_000).decode("utf-8", "replace")
        for candidate in _candidates(url, html_text):
            try:
                data = _get(opener, candidate, timeout, MAX_BYTES)
            except Exception:
                continue
            kind = _kind(data)
            if kind:
                LOGO_DIR.mkdir(parents=True, exist_ok=True)
                (LOGO_DIR / f"{table}.{kind}").write_bytes(data)
                return f"{table}.{kind}"
    except Exception:
        pass
    return ""
