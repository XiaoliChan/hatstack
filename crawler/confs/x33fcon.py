"""x33fcon adapter — the site is an MDwiki whose content pages are static
markdown files. Archives live at archive/<year>/con.md with agenda tables:
| time | **Speaker** | [Title](s/X.md) | [slides](/slides/*.pdf) |"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import quote

from crawler.confs import run_editions
from crawler.net import curl_get_retry, slugify

ID = "x33fcon"
NAME = "x33fcon"
URL = "https://x33fcon.com/"
DESCRIPTION = "Polish conference where blue and red teams meet, since 2017."
YEARS = list(range(datetime.now(timezone.utc).year, 2016, -1))

_ROW_SKIP = re.compile(r"\b(?:coffee|lunch|break|opening|closing|registration|party|ctf)\b", re.I)


def parse_agenda_md(md: str, year: int) -> list[dict]:
    records = []
    seen_ids: set[str] = set()
    for line in md.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if len(cells) < 3:
            continue
        # Separate speaker cell vs title cell so a single bold venue link
        # (**[Pomeranian Science...](http://...)**) never matches both.
        speaker_raw = ""
        title_cell = ""
        for cell in cells:
            if not speaker_raw:
                sm = re.search(r"\*\*([^*]+)\*\*", cell)
                if sm and "](" not in sm.group(1):
                    speaker_raw = sm.group(1)
                    continue
            if not title_cell and re.search(r"\[([^\]!][^\]]*)\]\((?!/img)[^)]+\)", cell):
                title_cell = cell
        if not (speaker_raw and title_cell):
            continue
        title_m = re.search(r"\[([^\]!][^\]]*)\]\((?!/img)[^)]+\)", title_cell)
        if not title_m:
            continue
        title = title_m.group(1).strip().strip("*").strip()
        title = re.sub(r"^Keynote:\s*", "", title, flags=re.I)
        if not title or _ROW_SKIP.search(title):
            continue
        slides_m = re.search(r"\((/slides/[^)]+\.pdf)\)", line, re.I)
        slides_url = None
        if slides_m:
            clean_path = re.sub(r"/{2,}", "/", slides_m.group(1).strip())
            slides_url = "https://x33fcon.com" + quote(clean_path, safe="/%")
        speakers = [
            {"name": s.strip(), "company": None, "role": None}
            for s in re.split(r"\s+and\s+|,|&", speaker_raw, flags=re.I)
            if 2 <= len(s.strip()) < 40
        ]
        rid = f"x33f{str(year)[2:]}-{slugify(title)}"
        if rid in seen_ids:
            continue
        seen_ids.add(rid)
        records.append(
            {
                "id": rid,
                "event": {"region": "eu", "year": year, "label": f"x33fcon {str(year)[2:]}"},
                "title": title,
                "speakers": speakers[:4],
                "abstract": "",
                "track": None,
                "files": {
                    "slides": slides_url,
                    "whitepaper": None,
                    "tool": None,
                },
                "video_url": None,
                "source_url": f"https://x33fcon.com/#!archive/{year}/con.md",
            }
        )
    return records


def collect_year(year: int, log=None) -> dict:
    say = log or (lambda s: None)
    code, md = curl_get_retry(f"https://x33fcon.com/archive/{year}/con.md", timeout=30)
    if code == 404:
        return {"status": "skipped", "meta": {"trace": [f"no archive for {year}"]}}
    if code != 200 or not md:
        return {"status": "failed", "meta": {"trace": [f"HTTP {code} for {year}"]}}
    records = parse_agenda_md(md, year)
    say(f"{year}: {len(records)} talks from markdown agenda")
    if not records:
        return {"status": "failed", "meta": {"trace": [f"{year}: agenda table not parsed"]}}
    return {
        "status": "ok",
        "kind": "records",
        "records": records,
        "meta": {"source": URL, "url": f"https://x33fcon.com/archive/{year}/con.md",
                 "title": f"x33fcon {year}", "trace": []},
    }


def collect(ctx: dict) -> dict[str, dict]:
    items = [(f"x33f-{y}", y, {str(y)}) for y in YEARS]
    return run_editions(ctx, ID, items, lambda y, log: collect_year(y, log=log))
