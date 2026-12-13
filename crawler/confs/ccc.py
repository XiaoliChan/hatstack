"""CCC adapter — api.media.ccc.de (VOC recordings).

media.ccc.de hosts 467 conferences; we curate the security/hacker-relevant
series: Congress (NNc3), CCC Camp, GPN, Easterhegg, MRMCD, Datenspuren,
FiffKon, DIVOC, FrOSCon. Events carry title/abstract/persons + a player link;
slides rarely exist as separate files there, so files stay empty and video_url
points to the media.ccc.de player.
"""
from __future__ import annotations

import re
import time
from urllib.parse import quote

import requests

from crawler.confs import run_editions
from crawler.net import UA, slugify
from crawler.parse import strip_html

ID = "ccc"
NAME = "CCC"
DESCRIPTION = "Chaos Communication Congress - the Chaos Computer Club's annual congress, Europe's largest hacker gathering, since 1984."
URL = "https://www.ccc.de/"
API = "https://api.media.ccc.de/public"

_SERIES_RES = [
    re.compile(p, re.I)
    for p in (
        r"^\d{1,2}c3$",          # 16C3 … 39C3
        r"^(cc)?camp\d*$",       # camp2019 / cccamp23
        r"^gpn\d+$",             # GPN
        r"^eh\d+$",              # Easterhegg
        r"^mrmcd[\da-z]+$",      # MRMCD
        r"^(ds\d{4}|datenspuren)$",
        r"^fiffkon\d+$",
        r"^divoc",
        r"^froscon\d+$",         # FrOSCon (security-relevant talks, ~20 editions)
    )
]

_session = None


def _s() -> requests.Session:
    global _session
    if _session is None:
        _session = requests.Session()
        _session.headers.update({"User-Agent": UA})
    return _session


def _api_get(path: str, log=None) -> dict | None:
    for attempt in range(3):
        try:
            r = _s().get(f"{API}{path}", timeout=60)
            time.sleep(1.0)
            if r.status_code in (429, 502, 503, 504):
                time.sleep(8 * (attempt + 1))
                continue
            if r.status_code != 200:
                if log:
                    log(f"HTTP {r.status_code}: {path}")
                return None
            return r.json()
        except Exception as e:
            if log:
                log(f"fetch error {e!r}: {path}")
            time.sleep(5)
    return None


def curated_conferences(log=None) -> list[dict]:
    data = _api_get("/conferences", log=log) or {}
    out = []
    for c in data.get("conferences", []):
        a = c.get("acronym", "")
        if any(rx.match(a) for rx in _SERIES_RES):
            out.append(c)
    out.sort(key=lambda c: c.get("acronym", ""))
    return out


def _infer_year(acronym: str, events: list[dict]) -> int:
    years = [
        int(e["date"][:4])
        for e in events
        if isinstance(e.get("date"), str) and len(e["date"]) >= 4 and e["date"][:4].isdigit()
    ]
    if years:
        return max(set(years), key=years.count)
    m = re.search(r"((?:19|20)\d{2})", acronym)
    return int(m.group(1)) if m else 0


def parse_conference_events(acronym: str, events: list[dict]) -> list[dict]:
    year = _infer_year(acronym, events)
    label = acronym.upper()
    records = []
    seen_ids: set[str] = set()
    for i, e in enumerate(events):
        title = strip_html(e.get("title"))
        if not title:
            continue
        subtitle = strip_html(e.get("subtitle"))
        if subtitle:
            title = f"{title} - {subtitle}"
        base_rid = f"ccc-{slugify(acronym)}-{slugify(title)}"
        rid = base_rid
        if rid in seen_ids:
            # Disambiguate recurring titles (e.g. multiple Lightning Talks) via API slug/guid
            extra = e.get("slug") or e.get("guid") or str(i)
            rid = f"{base_rid}-{slugify(str(extra), max_len=16)}"
            seq = 2
            while rid in seen_ids:
                rid = f"{base_rid}-{seq}"
                seq += 1
        seen_ids.add(rid)
        records.append(
            {
                "id": rid,
                "event": {"region": "eu", "year": year, "label": label},
                "title": title,
                "speakers": [
                    {"name": p, "company": None, "role": None}
                    for p in (e.get("persons") or [])
                    if isinstance(p, str) and p.strip()
                ][:6],
                "abstract": strip_html(e.get("description"))[:4000],
                "track": None,
                "files": {"slides": None, "whitepaper": None, "tool": None},
                "video_url": e.get("frontend_link"),
                "source_url": e.get("frontend_link"),
            }
        )
    return records


def collect_conference(conf: dict, log=None) -> dict:
    acronym = conf["acronym"]
    data = _api_get(f"/conferences/{quote(acronym)}", log=log)
    if not data or not data.get("events"):
        return {"status": "failed",
                "meta": {"trace": [f"no events for {acronym}"]}}
    say = log or (lambda s: None)
    records = parse_conference_events(acronym, data["events"])
    year = records[0]["event"]["year"] if records else 0
    say(f"{acronym}: {len(records)} events ({year})")
    return {
        "status": "ok",
        "kind": "records",
        "records": records,
        "meta": {"source": "api.media.ccc.de", "url": f"{API}/conferences/{acronym}",
                 "title": acronym, "trace": []},
    }


def collect(ctx: dict) -> dict[str, dict]:
    if ctx["use_cache"]:
        return dict(ctx["cache_read"])

    def say(line: str):
        print(f"    {line}")

    confs = curated_conferences(log=say)
    say(f"{len(confs)} curated conferences")
    items = [(c["acronym"].lower(), c, {c["acronym"]}) for c in confs]
    return run_editions(ctx, ID, items, lambda c, log: collect_conference(c, log=log), ok_label="events")
