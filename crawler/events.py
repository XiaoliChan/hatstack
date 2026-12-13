"""Event inventory: which BlackHat events exist and which URLs to try for each.

Mainline regions only (us/eu/asia), all years. Recent years are JSON-era
(schedule page fetches sessions.json); <=2017 are static HTML pages.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

ARCHIVES_BASE = "https://www.blackhat.com/html/archives.html"

LONG_REGION = {"us": "usa", "eu": "europe", "asia": "asia"}


def normalize_region(tok: str) -> str | None:
    t = (tok or "").lower()
    if t in ("us", "usa"):
        return "us"
    if t in ("eu", "europe", "europa"):
        return "eu"
    if t in ("asia", "japan"):
        return "asia"
    return None


_PATTERNS = [
    # /archive/<region>/<year>/briefings/schedule/  (JSON era)
    (re.compile(r"/archive/(usa|europe|asia)/(\d{4})/briefings/schedule(?:/(?:index\.html)?)?$", re.I), "json"),
    # /<rgn>-<yy>/briefings/schedule/  (JSON era microsites: us-18, us-26, ...)
    (re.compile(r"/(us|eu|asia)-(\d{2})/briefings/schedule(?:/(?:index\.html)?)?$", re.I), "json"),
    # /<rgn>-<yy>/briefings.html or archives.html  (legacy)
    (re.compile(r"/(us|eu|asia)-(\d{2})/(?:briefings|archives)\.html$", re.I), "legacy"),
    # pre-2013: /bh-usa-97/ /bh-us-10/ /bh-eu-08/ /bh-asia-04/ /bh-japan-06/ etc.
    (re.compile(r"/bh-(usa|us|eu|europa|europe|asia|japan)-(\d{2,4})/(?:(?:index|briefings|archives|[^/]*schedule[^/]*)\.html)?$", re.I), "legacy"),
    # /archive/europe/<year>/ static pages
    (re.compile(r"/archive/europe/(\d{4})/(?:(?:index|briefings|archives)\.html)?$", re.I), "legacy"),
]


def _year_from_token(tok: str) -> int | None:
    tok = tok.lstrip("0") or "0"
    if not tok.isdigit():
        return None
    n = int(tok)
    max_yy = (datetime.now(timezone.utc).year % 100) + 1
    if n <= max_yy:
        return 2000 + n
    if 97 <= n <= 99:
        return 1900 + n
    max_year = datetime.now(timezone.utc).year + 1
    if 1997 <= n <= max_year:
        return n
    return None


def parse_inventory(html: str) -> dict[str, dict]:
    """archives.html -> {event_key: {'region','year','urls':[...], 'kinds':{url:kind}}}."""
    soup = BeautifulSoup(html, "lxml")
    events: dict[str, dict] = {}
    max_year = datetime.now(timezone.utc).year + 1
    for a in soup.find_all("a", href=True):
        url = urljoin(ARCHIVES_BASE, a["href"]).split("#")[0]
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if not (host == "blackhat.com" or host.endswith(".blackhat.com")):
            continue
        path = parsed.path
        for rx, kind in _PATTERNS:
            m = rx.search(path)
            if not m:
                continue
            if len(m.groups()) == 2 and len(m.group(2)) == 4 and m.group(2).isdigit():
                region, year = normalize_region(m.group(1)), int(m.group(2))
            elif len(m.groups()) == 2:
                region, year = normalize_region(m.group(1)), _year_from_token(m.group(2))
            else:  # /archive/europe/<year>/ pattern has region embedded
                region, year = "eu", int(m.group(1))
            if not region or not year or year < 1997 or year > max_year:
                continue
            key = f"{region}-{year}"
            ev = events.setdefault(
                key, {"region": region, "year": year, "urls": [], "kinds": {}}
            )
            if url not in ev["urls"]:
                ev["urls"].append(url)
                ev["kinds"][url] = kind
            break
    # within JSON-era, microsite paths first: /archive/ HTML navigations are
    # hard-blocked by Cloudflare even in fresh browsers (probe + smoke evidence)
    for ev in events.values():
        _sort_urls(ev)
    return events


def url_candidates(region: str, year: int) -> list[str]:
    """Ordered candidate URLs for one event. Microsite paths first — Cloudflare
    hard-blocks /archive/ HTML navigations; microsites pass the challenge."""
    long_r, yy = LONG_REGION[region], str(year)[2:]
    micro = f"https://www.blackhat.com/{region}-{yy}/briefings/schedule/index.html"
    arch = f"https://www.blackhat.com/archive/{long_r}/{year}/briefings/schedule/index.html"
    if year >= 2018:
        return [micro, arch]
    return [
        f"https://www.blackhat.com/{region}-{yy}/briefings.html",
        f"https://www.blackhat.com/{region}-{yy}/archives.html",
    ]


def _sort_urls(ev: dict):
    """Microsite JSON first (Cloudflare hard-blocks /archive/ navigations),
    then /archive/ JSON, then legacy static pages."""
    ev["urls"].sort(
        key=lambda u: (
            0 if (ev["kinds"][u] == "json" and "/archive/" not in u)
            else 1 if ev["kinds"][u] == "json"
            else 2
        )
    )


def merge_candidates(inventory: dict[str, dict]) -> dict[str, dict]:
    """Ensure every >=2013 inventory event also carries the generative candidate URLs
    (microsite paths) — archives.html only links the /archive/ canonical path,
    which is exactly the path Cloudflare hard-blocks for navigation."""
    for ev in inventory.values():
        if ev["year"] < 2013:
            continue
        for u in url_candidates(ev["region"], ev["year"]):
            if u not in ev["urls"]:
                ev["urls"].append(u)
                ev["kinds"][u] = "json" if u.endswith("schedule/index.html") else "legacy"
        _sort_urls(ev)
    return inventory


def old_schedule_urls(region: str, year: int) -> list[str] | None:
    """2003-2009 era: per-event microsites under /html/bh-<region>-<yy>/
    with a schedule table linking speakers.html# anchors."""
    if region == "asia" and year in (2006, 2007):
        yy = str(year)[2:]
        return [
            f"https://www.blackhat.com/html/bh-japan-{yy}/bh-jp-{yy}-en-schedule.html",
            f"https://www.blackhat.com/html/bh-japan-{yy}/bh-jp-{yy}-schedule.html",
        ]
    long_r = LONG_REGION[region]
    if year < 2003 or year > 2009 or (region == "asia" and year > 2005):
        return None
    yy = str(year)[2:]
    folder = f"https://www.blackhat.com/html/bh-{long_r}-{yy}"
    out = []
    for stem in (long_r, {"us": "us", "eu": "eu", "asia": "jp"}[region]):
        u = f"{folder}/bh-{stem}-{yy}-schedule.html"
        if u not in out:
            out.append(u)
    return out


def fallback_events() -> dict[str, dict]:
    """Generative mainline map when archives.html is unreachable."""
    events: dict[str, dict] = {}
    end_year = datetime.now(timezone.utc).year + 1
    for year in range(2013, end_year):
        for region in ("us", "eu", "asia"):
            if region == "asia" and year == 2013:
                continue  # official archives list no asia-2013 (first ran 2014)
            urls = url_candidates(region, year)
            events[f"{region}-{year}"] = {
                "region": region,
                "year": year,
                "urls": urls,
                "kinds": {u: ("json" if u.endswith("schedule/index.html") else "legacy") for u in urls},
            }
    pre2013 = [
        ("us", 1997, "https://www.blackhat.com/bh-usa-97/"),
        ("us", 1998, "https://www.blackhat.com/bh-usa-98/"),
        ("us", 1999, "https://www.blackhat.com/bh-usa-99/"),
        ("us", 2000, "https://www.blackhat.com/bh-usa-00/"),
        ("us", 2001, "https://www.blackhat.com/bh-usa-01/"),
        ("us", 2002, "https://www.blackhat.com/bh-usa-02/"),
        ("us", 2008, "https://www.blackhat.com/bh-usa-08/"),
        ("us", 2009, "https://www.blackhat.com/bh-usa-09/"),
        ("us", 2010, "https://www.blackhat.com/bh-us-10/"),
        ("us", 2011, "https://www.blackhat.com/bh-us-11/"),
        ("us", 2012, "https://www.blackhat.com/bh-us-12/"),
    ]
    for year in range(2000, 2013):
        pre2013.append(("eu", year, f"https://www.blackhat.com/archive/europe/{year}/"))
    for year in range(2000, 2005):
        pre2013.append(("asia", year, f"https://www.blackhat.com/bh-asia-{year % 100:02d}/"))
    for year in range(2005, 2009):
        pre2013.append(("asia", year, f"https://www.blackhat.com/bh-japan-{year % 100:02d}/"))
    for region, year, url in pre2013:
        key = f"{region}-{year}"
        if key in events:
            continue
        events[key] = {"region": region, "year": year, "urls": [url], "kinds": {url: "legacy"}}
    return events
