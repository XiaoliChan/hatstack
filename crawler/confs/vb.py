"""Virus Bulletin conference adapter — virusbulletin.com keeps one archive
page per edition (vb2002…present) behind Cloudflare.
Each /conference/vb<YYYY>/programme/ page lists talks as
abstracts/<slug> links with speaker (+affiliation) as trailing text."""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from crawler.confs import save_capture_if_better
from crawler.net import slugify

ID = "vb"
NAME = "Virus Bulletin"
SHORT_NAME = "VB"
URL = "https://www.virusbulletin.com/conference/"
DESCRIPTION = "Virus Bulletin Conference, since 1991 — the anti-malware industry's longest-running technical conference."
NEEDS_BROWSER = True
BASE = "https://www.virusbulletin.com/conference"
FIRST_YEAR = 2002  # 1991-2001 exist only as PDF conference reports, no programme pages
# virtual COVID editions have no programme archive on the site
UNAVAILABLE = {2020, 2021}

_NOISE_LABELS = {
    "keynote address", "opening address", "closing address", "panel",
    "break", "lunch", "coffee", "registration", "welcome", "q&a",
    "vb quiz", "party", "reception", "speaker tba", "invited panel",
}
_PREFIX_NOISE_RE = re.compile(
    r"^\s*\*?(?:partner|remote|last-minute|sponsor(?:ed)?|invited|reserve)?\s*"
    r"(?:presentation|workshop|paper|talk|panel)\s*:\s*",
    re.I,
)


def _speakers_from_block(a, title: str) -> list[dict]:
    """Extract speaker(s) trailing the title inside the anchor's enclosing block.
    Normalize whitespace before slicing after the title so multi-line titles
    never leak into speaker names, and drop leading presentation-type badges."""
    block = a.find_parent(["li", "p", "div", "td", "h3", "h4"])
    if block is None:
        return []
    full = re.sub(r"\s+", " ", block.get_text(" ", strip=True))
    idx = full.find(title)
    tail = full[idx + len(title):] if idx != -1 else full
    tail = _PREFIX_NOISE_RE.sub("", tail)
    tail = re.sub(r"\d{1,2}[:.]\d{2}", " ", tail)
    tail = re.sub(
        r"\b\d{1,2}(st|nd|rd|th)?\s+"
        r"(january|february|march|april|may|june|july|august|september|"
        r"october|november|december)\b", " ", tail, flags=re.I)
    tail = re.sub(r"\b(mon|tues|wednes|thurs|fri|satur|sun)day\b", " ", tail, flags=re.I)
    tail = re.sub(r"\b(red|green|blue|purple|small|main)\s+room\b", " ", tail, flags=re.I)
    tail = re.sub(r"\bstream\b", " ", tail, flags=re.I)

    out: list[dict] = []
    seen: set[str] = set()
    # First split on ';' / bullets, then pair each '(Company)' with all preceding
    # co-speakers so "Alice & Bob (Datadog)" assigns Datadog to both AND
    # "Alice (Ernst & Young)" never splits the company name on '&'.
    for seg in re.split(r"[;\u2022\u00b7]", tail):
        seg = seg.strip()
        if not seg:
            continue
        groups: list[tuple[str, str | None]] = []
        pos = 0
        for m in re.finditer(r"\(([^)]{2,60})\)", seg):
            groups.append((seg[pos : m.start()], m.group(1).strip()))
            pos = m.end()
        if pos < len(seg):
            rest = seg[pos:].strip(" ,&")
            if rest:
                groups.append((rest, None))
        for names_raw, company in groups:
            for chunk in re.split(r",|\s{2,}|\s+&\s+|\s+and\s+", names_raw, flags=re.I):
                chunk = _PREFIX_NOISE_RE.sub("", re.sub(r"\s+", " ", chunk)).strip(" .–-|:*&")
                if not (2 < len(chunk) < 45) or re.search(r"\d", chunk):
                    continue
                low = chunk.lower()
                if low in _NOISE_LABELS or len(chunk.split()) > 5 or low in seen:
                    continue
                seen.add(low)
                out.append({"name": chunk, "company": company, "role": None})
    return out[:6]


def parse_programme(year: int, html: str) -> list[dict]:
    """Talks = anchors into abstracts/<slug>; the speaker trails the title
    inside the same block element."""
    if "/abstracts/" not in html:
        return []
    page_url = f"{BASE}/vb{year}/programme/"
    soup = BeautifulSoup(html, "html.parser")
    anchors = [
        a for a in soup.select('a[href*="/abstracts/"]')
        if len(a.get_text(" ", strip=True)) >= 8
    ]
    records: list[dict] = []
    seen: set[str] = set()
    for a in anchors:
        title = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        key = slugify(title)
        if not key or key in seen:
            continue
        seen.add(key)
        href = (a.get("href") or "").strip()
        records.append(
            {
                "id": f"vb{year % 100:02d}-{key}",
                "event": {"region": "eu", "year": year, "label": f"VB{year}"},
                "title": title,
                "speakers": _speakers_from_block(a, title),
                "abstract": "",
                "track": None,
                "files": {"slides": None, "whitepaper": None, "tool": None},
                "video_url": None,
                "source_url": urljoin(page_url, href) if href else page_url,
            }
        )
    return records


def collect(ctx: dict) -> dict[str, dict]:
    from crawler.capture import clear_challenge, new_page

    cache_dir = Path(ctx["cache_dir"])
    cache_dir.mkdir(parents=True, exist_ok=True)
    captures: dict[str, dict] = dict(ctx["cache_read"])
    if ctx["use_cache"]:
        return captures

    last_year = datetime.now(timezone.utc).year
    wanted = set(ctx["events"]) if ctx["events"] else None
    todo = [
        y for y in range(FIRST_YEAR, last_year + 1)
        if y not in UNAVAILABLE
        and (wanted is None or f"vb-{y}" in wanted or str(y) in wanted)
        and not (captures.get(f"vb-{y}", {}).get("status") in ("ok", "skipped") and not ctx["refresh"])
    ]
    if ctx["limit"]:
        todo = todo[: ctx["limit"]]
    print(f"[vb] to crawl: {len(todo)} editions")

    if not todo:
        return captures

    from playwright.sync_api import sync_playwright
    from crawler.net import UA

    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-sandbox"])
        try:
            for i, year in enumerate(todo):
                key = f"vb-{year}"
                url = f"{BASE}/vb{year}/programme/"
                trace: list[str] = []
                bctx = None
                try:
                    bctx = browser.new_context(user_agent=UA)
                    page = bctx.new_page()
                    ok = clear_challenge(page, url, log=lambda s: trace.append(s))
                    title = page.title()
                    trace.append(f"title='{title}'")
                    html = page.content() if ok else ""
                    recs = parse_programme(year, html) if html else []
                    trace.append(f"programme {len(html)}B -> {len(recs)} talks")
                    cap = {
                        "status": "ok" if recs else "failed",
                        "kind": "records",
                        "records": recs,
                        "meta": {"source": url, "url": url, "kind": "records",
                                 "title": title, "trace": trace},
                    }
                except Exception as e:
                    trace.append(f"exception: {e!r}")
                    cap = {"status": "failed", "kind": "records", "records": [],
                           "meta": {"source": url, "url": url, "trace": trace}}
                finally:
                    if bctx:
                        try:
                            bctx.close()
                        except Exception:
                            pass
                saved = save_capture_if_better(
                    cache_dir, captures, key, cap, conf_id=ID, force=bool(ctx.get("force"))
                )
                print(f"    [{i + 1}/{len(todo)}] {key}: "
                      f"{'ok' if saved['status'] == 'ok' else 'FAILED'} ({len(saved.get('records', []))} talks)")
                if i + 1 < len(todo):
                    time.sleep(20 + (year % 10))  # stay under Cloudflare's radar
        finally:
            try:
                browser.close()
            except Exception:
                pass
    return captures
