"""Shared network and text utilities: subprocess-curl GET, retry, autoindex, slugify.

Several conference CDNs reject urllib3's TLS fingerprint while plain curl passes.
"""
from __future__ import annotations

import hashlib
import html as html_mod
import re
import subprocess
import time
from urllib.parse import quote, unquote, urljoin

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


def curl_get(url: str, timeout: int = 60) -> tuple[int, str]:
    try:
        p = subprocess.run(
            ["curl", "-4", "-g", "-sSL", "--proto", "=http,https",
             "--proto-redir", "=http,https", "--max-time", str(timeout),
             "-A", UA, "-w", "\n%{http_code}", "--", url],
            capture_output=True, timeout=timeout + 30,
        )
    except (subprocess.TimeoutExpired, OSError):
        return 0, ""
    # decode manually: CI runners use a POSIX locale where text=True explodes
    # on non-ASCII bytes (speaker names) — this killed SEC-T and DeepSec runs
    stdout = p.stdout.decode("utf-8", errors="replace")
    if p.returncode != 0 or "\n" not in stdout:
        return 0, ""
    body, _, code = stdout.rpartition("\n")
    try:
        return int(code), body
    except ValueError:
        return 0, ""


def curl_get_retry(
    url: str,
    timeout: int = 60,
    attempts: int = 3,
    backoff: float = 8.0,
    delay: float = 1.0,
) -> tuple[int, str]:
    """curl_get with retry/backoff on network errors, 429/502/503/504, and empty 200."""
    code, body = 0, ""
    for attempt in range(attempts):
        code, body = curl_get(url, timeout=timeout)
        if delay:
            time.sleep(delay)
        if code == 200 and body:
            return code, body
        retryable = code in (0, 429, 502, 503, 504) or (code == 200 and not body)
        if not retryable:
            return code, body
        if attempt + 1 < attempts:
            time.sleep(backoff * (attempt + 1))
    return code, body


def autoindex_entries(base_url: str, path: str = "", timeout: int = 60, log=None) -> list[str]:
    """Entries (files+dirs) of an Apache-style autoindex directory, percent-decoded."""
    base = base_url if base_url.endswith("/") else base_url + "/"
    url = urljoin(base, quote(path.lstrip("/"), safe="/"))
    code, text = curl_get_retry(url, timeout=timeout)
    if code == 404:
        return []
    if code != 200 or not text:
        if log:
            log(f"HTTP {code}: {path}")
        return []
    out = []
    for h in re.findall(r"""href\s*=\s*["']([^"'?#]+)["']""", text, re.I):
        if ":" in h or h.startswith(("/", "#", "../", "./")) or h in (".", ".."):
            continue
        out.append(unquote(html_mod.unescape(h)))
    return out


def slugify(text: str, max_len: int = 60) -> str:
    """URL/ID-safe ASCII slug. Appends a short stable hash when the input
    contains non-ASCII characters (CJK/mixed titles) or exceeds max_len,
    keeping short pure-ASCII slugs clean and backward compatible."""
    full = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    has_non_ascii = any(ord(c) > 127 for c in text)
    if full and not has_non_ascii and len(full) <= max_len:
        return full
    h = hashlib.sha1(text.strip().encode("utf-8")).hexdigest()[:8]
    if not full:
        return h
    prefix = full[: max(1, max_len - len(h) - 1)].rstrip("-")
    return f"{prefix}-{h}" if prefix else h
