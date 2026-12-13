"""DeepSec adapter — deepsec.net/docs/ is an Apache autoindex (like
media.defcon.org). Recursively harvests talk PDFs under Slides/ and Talks/,
skipping non-talk folders (Press clippings, CfPs, NDAs, media assets)."""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import quote, urljoin

from crawler.confs import save_capture_if_better
from crawler.net import autoindex_entries, slugify

ID = "deepsec"
NAME = "DeepSec"
URL = "https://deepsec.net/"
DESCRIPTION = "DeepSec Deep Security Conference, Vienna, since 2007."
BASE = "https://deepsec.net/docs/"

_TALK_ROOTS = {"SLIDES", "TALKS"}


def get_listing(path: str, log=None) -> list[str]:
    return autoindex_entries(BASE, path, timeout=40, log=log)


def parse_pdf_entry(rel_dir: str, name: str) -> dict | None:
    """Turn a relative autoindex PDF path into a session record."""
    if not name.lower().endswith(".pdf"):
        return None
    stem = re.sub(r"\.pdf$", "", name, flags=re.I)
    # Extract year from either directory path (e.g. Slides/2018/) or filename
    year_m = re.search(r"(20\d\d)", f"{rel_dir}/{name}")
    year = int(year_m.group(1)) if year_m else 0
    # Two DeepSec naming eras:
    # - 2009/2011-2013 ("DeepSec_YYYY_<Speaker>_-_<Title>.pdf"): Speaker first
    # - 2014-2024 (no DeepSec_YYYY_ prefix, "<Title>_-_<Speaker>.pdf"): Title first
    has_prefix = bool(re.match(r"^DeepSec[-_ ]*20\d\d[-_ ]*", stem, flags=re.I))
    cleaned = re.sub(r"^DeepSec[-_ ]*20\d\d[-_ ]*", "", stem, flags=re.I)
    cleaned = re.sub(r"_+", " ", cleaned).strip()
    if " - " in cleaned:
        if has_prefix:
            spk_raw, _, title_raw = cleaned.partition(" - ")
        else:
            title_raw, _, spk_raw = cleaned.rpartition(" - ")
        spk = spk_raw.strip()
        is_person = (
            2 <= len(spk) < 45
            and len(spk.split()) <= 4
            and not re.search(r"[\[\]{}()\d:/]", spk)
        )
        if is_person and title_raw.strip():
            speakers = [{"name": spk, "company": None, "role": None}]
            title = title_raw.strip()
        else:
            speakers = []
            title = cleaned
    else:
        speakers = []
        title = cleaned or stem
    full_rel = f"{rel_dir}{name}"
    return {
        "id": f"deepsec-{slugify(full_rel)}",
        "event": {"region": "eu", "year": year, "label": "DeepSec"},
        "title": title,
        "speakers": speakers,
        "abstract": "",
        "track": None,
        "files": {
            "slides": urljoin(BASE, quote(full_rel, safe="/")),
            "whitepaper": None,
            "tool": None,
        },
        "video_url": None,
        "source_url": urljoin(BASE, quote(rel_dir, safe="/")),
    }


def collect(ctx: dict) -> dict[str, dict]:
    cache_dir = Path(ctx["cache_dir"])
    cache_dir.mkdir(parents=True, exist_ok=True)
    captures: dict[str, dict] = dict(ctx["cache_read"])
    if ctx["use_cache"] or ("all" in captures and captures["all"].get("status") == "ok"
                            and not ctx["refresh"]):
        return captures

    def say(line: str):
        print(f"    {line}")

    trace: list[str] = []
    records: list[dict] = []
    seen: set[str] = set()

    def _walk(rel_dir: str, depth: int) -> None:
        if depth > 3:
            return
        entries = get_listing(rel_dir, log=say)
        trace.append(f"{rel_dir or '/docs/'}: {len(entries)} entries")
        say(trace[-1])
        for entry in entries:
            if entry.endswith("/"):
                if depth == 0 and entry.split("/")[0].upper() not in _TALK_ROOTS:
                    continue
                _walk(f"{rel_dir}{entry}", depth + 1)
            elif depth > 0 and entry.lower().endswith(".pdf"):
                rec = parse_pdf_entry(rel_dir, entry)
                if rec and rec["id"] not in seen:
                    seen.add(rec["id"])
                    records.append(rec)

    _walk("", 0)

    cap = {
        "status": "ok" if records else "failed",
        "kind": "records",
        "records": records,
        "meta": {"source": BASE, "url": BASE, "title": "DeepSec", "trace": trace},
    }
    saved = save_capture_if_better(
        cache_dir, captures, "all", cap, conf_id=ID, force=bool(ctx.get("force"))
    )
    print(f"    DeepSec total: {len(saved.get('records', []))} talks")
    return captures
