"""OffensiveCon adapter — offensivecon.org static speaker pages.

/speakers/<year>/ holds div.speaker-item blocks: h5 title, p.intro abstract,
speaker anchor links. Slides are not published on-site for most years.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from bs4 import BeautifulSoup

from crawler.confs import run_editions
from crawler.net import curl_get_retry, slugify

ID = "offensivecon"
NAME = "OffensiveCon"
DESCRIPTION = "Berlin conference focused on offensive security and exploit development, since 2018."
URL = "https://www.offensivecon.org/"
BASE = "https://www.offensivecon.org"
YEARS = [y for y in range(datetime.now(timezone.utc).year, 2019, -1) if y != 2021]


def parse_speakers_page(html: str, year: int, url: str) -> list[dict]:
    soup = BeautifulSoup(html, "lxml")
    records = []
    seen_ids: set[str] = set()
    for i, item in enumerate(soup.select("div.speaker-item")):
        h5 = item.find("h5")
        if not h5:
            continue
        title = h5.get_text(" ", strip=True)
        title = re.sub(r"\s*-\s*(?:KEYNOTE|WORKSHOP)\s*$", "", title, flags=re.I).strip()
        if not title:
            continue
        abstract = item.find("p", class_="intro")
        speakers = []
        seen_names: set[str] = set()
        for a in item.select("a"):
            raw = a.get_text(" ", strip=True)
            if re.fullmatch(r"(read more|more|→|.+ →)", raw, re.I):
                raw = (a.get("title") or "").strip()
            # Split multi-speaker links ("Alice, Bob and Carol") before length check
            for chunk in re.split(r"\s*,\s*|\s+and\s+|\s*&\s*", raw, flags=re.I):
                name = chunk.strip(" .")
                if 2 <= len(name) < 60 and name.lower() not in seen_names:
                    seen_names.add(name.lower())
                    speakers.append({"name": name, "company": None, "role": None})
        base_rid = f"ocon{str(year)[2:]}-{slugify(title)}"
        rid = base_rid
        if rid in seen_ids:
            # Disambiguate duplicate titles (e.g. multiple "Keynote" talks per year)
            suffix = slugify(speakers[0]["name"], max_len=20) if speakers else str(i)
            rid = f"{base_rid}-{suffix}"
            seq = 2
            while rid in seen_ids:
                rid = f"{base_rid}-{suffix}-{seq}"
                seq += 1
        seen_ids.add(rid)
        records.append(
            {
                "id": rid,
                "event": {"region": "eu", "year": year, "label": f"OCon {str(year)[2:]}"},
                "title": title,
                "speakers": speakers[:6],
                "abstract": abstract.get_text(" ", strip=True)[:4000] if abstract else "",
                "track": None,
                "files": {"slides": None, "whitepaper": None, "tool": None},
                "video_url": None,
                "source_url": url,
            }
        )
    return records


def collect_year(year: int, log=None) -> dict:
    say = log or (lambda s: None)
    url = f"{BASE}/speakers/{year}/"
    code, html = curl_get_retry(url, attempts=2, backoff=6.0)
    if code == 404:
        return {"status": "skipped", "meta": {"trace": [f"no page for {year}"]}}
    if code != 200 or not html:
        return {"status": "failed", "meta": {"trace": [f"HTTP {code} for {year}"]}}

    records = parse_speakers_page(html, year, url)
    say(f"{year}: {len(records)} talks")
    if not records:
        return {"status": "failed", "meta": {"trace": [f"{year}: no speaker-items parsed"]}}
    return {
        "status": "ok",
        "kind": "records",
        "records": records,
        "meta": {"source": BASE, "url": url, "title": f"OffensiveCon {year}", "trace": []},
    }


def collect(ctx: dict) -> dict[str, dict]:
    items = [(f"ocon-{y}", y, {str(y)}) for y in YEARS]
    return run_editions(ctx, ID, items, lambda y, log: collect_year(y, log=log))
