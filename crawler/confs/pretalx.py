"""Generic Pretalx adapter — any conference on a Pretalx instance.

Pretalx serves frab-schema schedule JSON at
  <instance>/<event>/schedule/export/schedule.json   (or /schedule/schedule.json)
with days -> rooms -> talks: title, persons, abstract, attachments, and links[].
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from crawler.confs import run_editions
from crawler.net import curl_get_retry, slugify

ID = "pretalx"
NAME = "Pretalx conferences"
SHORT_NAME = "Pretalx"
URL = "https://pretalx.com/p/about/"
DESCRIPTION = "Conferences hosted on Pretalx (e.g. SEC-T)."

# instance -> config dict; 404 editions are skipped harmlessly
INSTANCES: dict[str, dict] = {
    "sec-t": {
        "url": "https://event.sec-t.org",
        "region": "eu",
        "label": "SEC-T",
        "editions": [(f"sec-t-{y}", y) for y in range(datetime.now(timezone.utc).year, 2017, -1)],
    },
}


def _track_text(raw) -> str | None:
    if isinstance(raw, str):
        return raw.strip() or None
    if isinstance(raw, dict):
        for v in (raw.get("en"), *raw.values()):
            if isinstance(v, str) and v.strip():
                return v.strip()
    return None


def parse_schedule_json(instance: str, conf: dict, slug: str, year: int, data: dict) -> list[dict]:
    base = conf["url"]
    talks = []
    for day in data.get("schedule", {}).get("conference", {}).get("days", []) or []:
        if not isinstance(day, dict):
            continue
        rooms = day.get("rooms") or {}
        if isinstance(rooms, dict):
            for talk_list in rooms.values():
                if isinstance(talk_list, list):
                    talks.extend(talk_list)
        elif isinstance(rooms, list):
            for room in rooms:
                if isinstance(room, dict):
                    talks.extend(room.get("talks", []) or [])

    records = []
    seen_ids: set[str] = set()
    for i, t in enumerate(talks):
        if not isinstance(t, dict):
            continue
        title = (t.get("title") or "").strip()
        if not title:
            continue
        slides = None
        video = None
        for entry in list(t.get("attachments", []) or []) + list(t.get("links", []) or []):
            url = entry.get("url") if isinstance(entry, dict) else None
            if not isinstance(url, str) or not url.strip():
                continue
            low = url.lower()
            if ".pdf" in low and not slides:
                slides = url.strip()
            elif ("youtube" in low or "youtu.be" in low) and not video:
                video = url.strip()
        rec = t.get("recording")
        vurl = rec.get("url") if isinstance(rec, dict) else None

        base_rid = f"{instance}{str(year)[2:]}-{slugify(title)}"
        rid = base_rid
        if rid in seen_ids:
            # Disambiguate multi-day workshops / colliding titles via native code/id
            extra = t.get("code") or t.get("id") or str(i)
            rid = f"{base_rid}-{slugify(str(extra), max_len=16)}"
            seq = 2
            while rid in seen_ids:
                rid = f"{base_rid}-{seq}"
                seq += 1
        seen_ids.add(rid)

        speakers = []
        for p in t.get("persons") or []:
            if not isinstance(p, dict):
                continue
            name = (p.get("public_name") or p.get("name") or "").strip()
            if name:
                speakers.append({"name": name, "company": None, "role": None})

        records.append(
            {
                "id": rid,
                "event": {"region": conf["region"], "year": year,
                          "label": f"{conf['label']} {str(year)[2:]}"},
                "title": title,
                "speakers": speakers[:6],
                "abstract": (t.get("abstract") or "")[:4000],
                "track": _track_text(t.get("track")),
                "files": {"slides": slides, "whitepaper": None, "tool": None},
                "video_url": video or vurl,
                "source_url": t.get("url") or f"{base}/{slug}/schedule/",
            }
        )
    return records


def collect_edition(instance: str, conf: dict, slug: str, year: int, log=None) -> dict:
    say = log or (lambda s: None)
    base = conf["url"]
    body = ""
    for path in (f"{base}/{slug}/schedule/export/schedule.json",
                 f"{base}/{slug}/schedule/schedule.json"):
        code, body = curl_get_retry(path, timeout=40, delay=1.5)
        if code == 200 and body:
            break
    else:
        return {"status": "skipped", "meta": {"trace": [f"no schedule json for {slug}"]}}
    try:
        data = json.loads(body)
    except Exception as e:
        return {"status": "failed", "meta": {"trace": [f"{slug}: bad json {e!r}"]}}

    out = parse_schedule_json(instance, conf, slug, year, data)
    say(f"{slug}: {len(out)} talks")
    if not out:
        return {"status": "skipped", "meta": {"trace": [f"{slug}: 0 talks"]}}
    return {
        "status": "ok",
        "kind": "records",
        "records": out,
        "meta": {"source": base, "url": f"{base}/{slug}/", "title": slug, "trace": []},
    }


def collect(ctx: dict) -> dict[str, dict]:
    items = [
        (f"{instance}-{year}", (instance, conf, slug, year), {slug, str(year)})
        for instance, conf in INSTANCES.items()
        for slug, year in conf["editions"]
    ]
    return run_editions(
        ctx, ID, items,
        lambda args, log: collect_edition(*args, log=log),
    )
