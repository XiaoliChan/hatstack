"""KCon adapter (知道创宇 KCon 黑客江湖) — root 404s but history.html links
per-year pages (kcon2021..2024.html) whose .title divs hold "议题 · 讲者"."""
from __future__ import annotations

import re
from pathlib import Path

from bs4 import BeautifulSoup

from crawler.confs import save_capture_if_better
from crawler.net import curl_get_retry, slugify

ID = "kcon"
NAME = "KCon"
URL = "https://kcon.knownsec.com/history.html"
DESCRIPTION = "Knownsec's KCon hacker conference in China, since 2012."
HISTORY = "https://kcon.knownsec.com/history.html"
_TIME_RE = re.compile(r"^(?:\d{1,2}:\d{2}|\d{1,2}/\d{1,2}\b)")
_NOISE_SUBSTRS = (
    "茶歇", "抽奖", "开幕", "颁奖", "授奖", "午休", "致辞", "巡展", "开场辞",
    "支持媒体", "技术社区支持", "扫一扫", "星链计划", "大会历经", "KCon动态",
    "联合购票", "大众评选", "迎来了第", "为核心主题", "购票", "议程",
)


def parse_year_page(html: str, year: int) -> list[dict]:
    soup = BeautifulSoup(html, "lxml")
    records = []
    seen_ids: set[str] = set()
    for el in soup.select(".title, h3"):
        text = el.get_text(" ", strip=True)
        if not text or _TIME_RE.match(text) or len(text) < 6:
            continue
        if any(k in text for k in _NOISE_SUBSTRS):
            continue
        title, speaker = text.strip(), ""
        if "·" in text:
            left, _, right = text.rpartition("·")
            # Only treat trailing '·' segment as speaker names when it is short
            # and free of sentence punctuation (allows parenthesized handles).
            right_clean = right.strip()
            if left.strip() and 1 <= len(right_clean) <= 45 and not re.search(r"[。！？!?“”\"]", right_clean):
                title, speaker = left.strip(), right_clean
        if not title or len(title) < 4 or _TIME_RE.match(title):
            continue
        rid = f"kcon{str(year)[2:]}-{slugify(title, max_len=50)}"
        if rid in seen_ids:
            continue
        seen_ids.add(rid)
        records.append(
            {
                "id": rid,
                "event": {"region": "asia", "year": year, "label": f"KCon {str(year)[2:]}"},
                "title": title,
                "speakers": (
                    [{"name": s.strip(), "company": None, "role": None}
                     for s in re.split(r"[、,，]", speaker)
                     if 1 <= len(s.strip()) <= 30]
                )[:4],
                "abstract": "",
                "track": None,
                "files": {"slides": None, "whitepaper": None, "tool": None},
                "video_url": None,
                "source_url": f"https://kcon.knownsec.com/kcon{year}.html",
            }
        )
    return records


def collect(ctx: dict) -> dict[str, dict]:
    cache_dir = Path(ctx["cache_dir"])
    cache_dir.mkdir(parents=True, exist_ok=True)
    captures: dict[str, dict] = dict(ctx["cache_read"])
    if ctx["use_cache"] or ("all" in captures and captures["all"].get("status") == "ok"
                            and not ctx["refresh"]):
        return captures

    code, html = curl_get_retry(HISTORY, timeout=30)
    if code != 200:
        cap = {"status": "failed", "meta": {"trace": [f"history.html HTTP {code}"]}}
        save_capture_if_better(cache_dir, captures, "all", cap, conf_id=ID, force=bool(ctx.get("force")))
        return captures
    years = sorted({int(y) for y in re.findall(r'href="kcon(\d{4})\.html"', html)}, reverse=True)
    wanted = set(ctx["events"]) if ctx["events"] else None
    partial = bool(wanted or ctx["limit"])
    if wanted:
        years = [y for y in years if str(y) in wanted or f"kcon-{y}" in wanted]
    if ctx["limit"]:
        years = years[: ctx["limit"]]
    print(f"    history.html: editions {years}")

    fetched_years: set[int] = set()
    all_records = []
    for year in years:
        code, yhtml = curl_get_retry(f"https://kcon.knownsec.com/kcon{year}.html", timeout=30)
        if code != 200:
            print(f"    kcon{year}: HTTP {code}")
            continue
        recs = parse_year_page(yhtml, year)
        print(f"    kcon{year}: {len(recs)} talks")
        fetched_years.add(year)
        all_records.extend(recs)

    # When refreshing a subset of years (--events / --limit), preserve cached
    # records from unselected years so all.json never drops untouched editions.
    if partial and "all" in captures and captures["all"].get("status") == "ok":
        prior_recs = captures["all"].get("records") or []
        kept = [r for r in prior_recs if r.get("event", {}).get("year") not in fetched_years]
        all_records = all_records + kept

    cap = {
        "status": "ok" if all_records else "failed",
        "kind": "records",
        "records": all_records,
        "meta": {"source": URL, "url": URL, "title": "KCon",
                 "trace": [f"{len(years)} editions, {len(all_records)} talks total"]},
    }
    saved = save_capture_if_better(
        cache_dir, captures, "all", cap, conf_id=ID, force=bool(ctx.get("force"))
    )
    print(f"    KCon total: {len(saved.get('records', []))} talks")
    return captures
