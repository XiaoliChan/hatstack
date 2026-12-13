"""DEF CON adapter — media.defcon.org static autoindex.

Editions are plain directories ("DEF CON 12/", "DEF CON 33/") each containing
"<edition> presentations/" (files named "DEF CON N - Speakers - Title.pdf")
and, in recent years, "<edition> villages/" (files named
"DEF CON N - <Village> Village - Speakers - Title.pdf", with occasional
"Vilage" typos and mp4s in Title-Speaker order).

The filename IS the metadata: no abstracts, but 30+ years of slides+video.
"""
from __future__ import annotations

import re
from urllib.parse import quote, urljoin

from crawler.confs import run_editions
from crawler.net import autoindex_entries, slugify

ID = "defcon"
NAME = "DEF CON"
DESCRIPTION = "The world's largest hacker convention, held annually in Las Vegas since 1993."
URL = "https://defcon.org/"
BASE = "https://media.defcon.org/"

_EDITION_RE = re.compile(r"^DEF CON (\d+)/?$")  # autoindex entries carry a trailing slash


def get_listing(path: str, log=None) -> list[str]:
    """Entries (files+dirs) of an autoindex path, percent-decoded."""
    return autoindex_entries(BASE, path, timeout=60, log=log)


def clean_title(title: str) -> str:
    """Strip automated markers media.defcon.org carries in filenames
    ('- PDF v1', '- v2', '- MEDIA SERVER Belgi', ' (2)') so they don't
    pollute titles or split one talk into near-duplicate sessions."""
    title = re.sub(r"\s*-\s*media\s*server\b.*$", "", title, flags=re.I)
    title = re.sub(r"\s*-\s*(?:pdf\s*)?v\d+$", "", title, flags=re.I)
    title = re.sub(r"\s*\(\d+\)$", "", title)
    return title.strip()


def parse_filename(name: str, edition_num: int) -> dict | None:
    """'DEF CON 32 - Speakers - Title.pdf' (or villages variants) -> record bits."""
    if not name.lower().endswith(".pdf"):
        return None
    stem = re.sub(r"\.pdf$", "", name, flags=re.I)
    stem = re.sub(rf"^DEF CON {edition_num}\s*-\s*", "", stem, flags=re.I)
    parts = [p.strip() for p in stem.split(" - ") if p.strip()]
    if not parts:
        return None
    track = None
    if len(parts) >= 3 and parts[0].lower().rstrip("s").endswith(("village", "vilage")):
        track = re.sub(r"vilage", "Village", parts.pop(0), flags=re.I)
    if len(parts) >= 2:
        # DC 34 villages switched to "DEF CON 34 - <Village> - <Title> - <Speaker>.pdf"
        if edition_num >= 34 and track is not None:
            speakers, title = parts[-1], clean_title(" - ".join(parts[:-1]))
        else:
            # Validate individual speaker chunks rather than rejecting '(' handles
            # or multi-author lists (e.g. "Name (@handle) & Name2", 4-author talks).
            spk_chunks = [
                c.strip()
                for c in re.split(r"[,;&]|\s+and\s+", parts[0], flags=re.I)
                if c.strip()
            ]
            if (
                len(parts[0]) <= 120
                and not parts[0].endswith(("?", "!"))
                and spk_chunks
                and all(len(c.split()) <= 6 for c in spk_chunks)
            ):
                speakers, title = parts[0], clean_title(" - ".join(parts[1:]))
            else:
                speakers, title = "", clean_title(" - ".join(parts))
    else:
        speakers, title = "", clean_title(" - ".join(parts))
    if not title:
        return None
    return {
        "title": title,
        "speakers_text": speakers,
        "track": track,
    }


def _match_video(videos: list[dict], talk: dict) -> str | None:
    """villages mp4s are 'Village - Title - Speakers'; presentations mp4s match
    the pdf stem minus suffix. Match on normalized title containment; village
    names compare case-insensitively (spelling varies across filenames)."""
    t = (talk.get("title") or "").strip().lower()
    if len(t) < 4:
        return None
    talk_track = (talk.get("track") or "").casefold()
    for v in videos:
        vt = (v.get("title") or "").strip().lower()
        if len(vt) < 4:
            continue
        if (v.get("track") or "").casefold() == talk_track and (t in vt or vt in t):
            return v["url"]
    return None


def collect_edition(edition: str, log=None) -> dict:
    """One edition -> capture dict with pre-parsed records."""
    m = _EDITION_RE.match(edition)
    if not m:
        return {"status": "failed", "meta": {"trace": [f"invalid edition name: {edition!r}"]}}
    num = int(m.group(1))
    year = 1992 + num
    label = f"DC {num}"
    listing_path = f"{edition}/{edition} presentations/"
    files = get_listing(listing_path, log=log)
    say = log or (lambda s: None)
    say(f"{listing_path}: {len(files)} entries")
    if not files:
        return {"status": "skipped", "meta": {"trace": [f"no presentations dir for {edition}"]}}

    village_files: list[str] = []
    village_dir = f"{edition}/{edition} villages/"
    for vname in (f"{edition} villages/", f"{edition} villages and creators/"):
        candidate = f"{edition}/{vname}"
        got = get_listing(candidate, log=log)
        if got:
            village_dir, village_files = candidate, got
            break

    records: list[dict] = []
    pdfs: list[tuple[str, str, dict]] = []
    videos: list[dict] = []

    def _file_url(dir_path: str, name: str = "") -> str:
        # percent-encode the decoded path (including literal '%')
        return urljoin(BASE, quote(f"{dir_path}{name}", safe="/"))

    for source_dir, name in (
        [(listing_path, n) for n in files] + [(village_dir, n) for n in village_files]
    ):
        url = _file_url(source_dir, name)
        if name.lower().endswith(".pdf"):
            parsed = parse_filename(name, num)
            if parsed:
                pdfs.append((source_dir, url, parsed))
        elif name.lower().endswith(".mp4"):
            stem = re.sub(r"\.mp4$", "", name, flags=re.I)
            stem = re.sub(rf"^DEF CON {num}\s*-\s*", "", stem, flags=re.I)
            parts = [p.strip() for p in stem.split(" - ") if p.strip()]
            track = None
            if parts and parts[0].lower().rstrip("s").endswith(("village", "vilage")):
                track = re.sub(r"vilage", "Village", parts.pop(0), flags=re.I)
            videos.append({"track": track, "title": clean_title(" - ".join(parts)), "url": url})

    seen: set[str] = set()
    for source_dir, url, parsed in pdfs:
        rid = f"dc{num}-{slugify(parsed['speakers_text'] + ' ' + parsed['title'])}"
        if rid in seen:
            continue
        seen.add(rid)
        speakers = [
            {"name": s.strip(), "company": None, "role": None}
            for s in re.split(r"\s{2,}|,|&|\s+and\s+", parsed["speakers_text"], flags=re.I)
            if 2 <= len(s.strip()) < 40 and s.strip().lower() != "phd"
        ]
        records.append(
            {
                "id": rid,
                "event": {"region": "us", "year": year, "label": label},
                "title": parsed["title"],
                "speakers": speakers[:6],
                "abstract": "",
                "track": parsed["track"],
                "files": {"slides": url, "whitepaper": None, "tool": None},
                "video_url": _match_video(videos, parsed),
                "source_url": _file_url(source_dir),
            }
        )
    say(f"{edition}: {len(records)} talks ({len(village_files)} village files)")
    return {
        "status": "ok",
        "kind": "records",
        "records": records,
        "meta": {"source": "media.defcon.org", "url": _file_url(listing_path),
                 "title": edition, "trace": []},
    }


def collect(ctx: dict) -> dict[str, dict]:
    if ctx["use_cache"]:
        return dict(ctx["cache_read"])

    def say(line: str):
        print(f"    {line}")

    root_entries = get_listing("", log=say)
    editions = [e.rstrip("/") for e in root_entries if _EDITION_RE.match(e)]
    editions.sort(key=lambda e: int(_EDITION_RE.match(e).group(1)), reverse=True)
    say(f"{len(editions)} editions found")

    items = [
        (f"dc-{int(_EDITION_RE.match(ed).group(1))}", ed, {ed})
        for ed in editions
    ]
    return run_editions(ctx, ID, items, lambda ed, log: collect_edition(ed, log=log))
