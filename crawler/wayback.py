"""Wayback Machine source: historical events (<=2025) without touching
Cloudflare at all — plain requests to web.archive.org.

Flow per event: direct now-timestamp fetch redirects to the newest capture;
if that misses, CDX query finds the newest 200 capture of each candidate URL,
then /web/<ts>id_/ returns the ORIGINAL bytes (no wayback wrapper).
"""
from __future__ import annotations

import gzip
import json
import random
import re
import time
from datetime import datetime, timezone

import requests

from .events import LONG_REGION
from .net import UA

CDX = "https://web.archive.org/cdx/search/cdx"
WEB = "https://web.archive.org/web"
ARCHIVES_ORIGINAL = "https://www.blackhat.com/html/archives.html"

_session: requests.Session | None = None
_WAYBACK_TS_RE = re.compile(r"/web/(\d{14})")


def _now_ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")


def _s() -> requests.Session:
    global _session
    if _session is None:
        _session = requests.Session()
        _session.headers.update({"User-Agent": UA})
    return _session


def _sleep():
    time.sleep(random.uniform(2.5, 4.0))


def cdx_newest(url: str, limit: int = 3) -> str | None:
    """Newest timestamp of a 200 capture for url, or None. CDX is rate-limited
    from datacenter IPs — treat as best-effort fallback only."""
    for attempt in range(3):
        try:
            r = _s().get(
                CDX,
                params={
                    "url": url,
                    "output": "json",
                    "filter": "statuscode:200",
                    "collapse": "digest",
                    "limit": f"-{limit}",
                },
                timeout=30,
            )
            _sleep()
            if r.status_code in (429, 503):
                time.sleep(5 * (attempt + 1))
                continue
            if r.status_code != 200:
                return None
            rows = r.json()
            if not isinstance(rows, list) or len(rows) < 2:
                return None
            return rows[-1][1]  # last row = newest
        except Exception:
            time.sleep(3)
    return None


def _wayback_get_with_meta(url: str, ts: str | None = None, log=None) -> tuple[bytes | None, str, str]:
    """Fetch original bytes plus resolved capture timestamp and final URL."""
    req_ts = ts or _now_ts()
    for attempt in range(4):
        try:
            r = _s().get(f"{WEB}/{req_ts}id_/{url}", timeout=60)
            _sleep()
            if r.status_code in (429, 503):
                wait = 8 * (attempt + 1) + random.uniform(0, 4)
                if log:
                    log(f"HTTP {r.status_code} (rate limited), backoff {wait:.0f}s")
                time.sleep(wait)
                continue
            if r.status_code != 200:
                if log:
                    log(f"HTTP {r.status_code}: {url}")
                return None, "", ""
            body = r.content
            if body[:2] == b"\x1f\x8b":  # gzip'd original bytes
                body = gzip.decompress(body)
            if len(body) <= 200:
                return None, "", ""
            m = _WAYBACK_TS_RE.search(r.url or "")
            resolved_ts = m.group(1) if m else req_ts
            return body, resolved_ts, r.url or url
        except Exception as e:
            if log:
                log(f"fetch error {e!r}")
            time.sleep(5)
    return None, "", ""


def wayback_get(url: str, ts: str | None = None, log=None) -> bytes | None:
    """Fetch original bytes from web.archive.org with 429/503 backoff."""
    body, _ts, _final = _wayback_get_with_meta(url, ts=ts, log=log)
    return body


def _fetch_with_cdx(url: str, log=None) -> tuple[bytes | None, str, str]:
    """Fetch url via direct now-timestamp first, falling back to CDX newest."""
    body, ts, final_url = _wayback_get_with_meta(url, log=log)
    if body:
        return body, ts, final_url
    cdx_ts = cdx_newest(url)
    if cdx_ts:
        body, ts, final_url = _wayback_get_with_meta(url, ts=cdx_ts, log=log)
        if body:
            return body, ts, final_url
    return None, "", ""


def json_candidates(event: dict) -> list[str]:
    """sessions.json URL variants for a JSON-era event, microsite + archive."""
    region, year = event["region"], event["year"]
    yy, long_r = str(year)[2:], LONG_REGION[region]
    return [
        f"https://www.blackhat.com/{region}-{yy}/briefings/schedule/sessions.json",
        f"https://www.blackhat.com/archive/{long_r}/{year}/briefings/schedule/sessions.json",
    ]


def page_candidates(event: dict) -> list[str]:
    """Static page URL variants for a legacy event. JSON-era schedule shells
    are excluded — their content arrives via XHR, useless as static HTML."""
    region, year = event["region"], event["year"]
    if year >= 2018:
        return []
    yy = str(year)[2:]
    if year < 2013:
        return list(event.get("urls", []))  # curated pre-2013 paths
    return [
        f"https://www.blackhat.com/{region}-{yy}/briefings.html",
        f"https://www.blackhat.com/{region}-{yy}/archives.html",
    ]


def wayback_event(event: dict) -> dict:
    """Best-effort wayback capture for one event. JSON era prefers sessions.json."""
    year = event["year"]
    yy = str(year)[2:]
    json_era = year >= 2018
    trace: list[str] = []

    def say(line: str):
        print(f"    {line}")
        trace.append(line)

    if json_era:
        for url in json_candidates(event):
            body, ts, final_url = _fetch_with_cdx(url, log=say)
            if not body:
                say(f"no capture: {url}")
                continue
            say(f"got {len(body)}B via web.archive.org: {url}")
            # Guard against microsite redirects to a different year
            if f"/{year}/" not in final_url and f"-{yy}/" not in final_url:
                say(f"redirected to another year ({final_url}), skipping")
                continue
            try:
                data = json.loads(body)
            except Exception as e:
                say(f"json invalid ({e!r}), next candidate")
                continue
            if not isinstance(data, dict) or not data.get("sessions"):
                say("json has no sessions, next candidate")
                continue
            from .parse import parse_event_json

            parsed = parse_event_json(
                {"region": event["region"], "year": year, "source_url": url}, data
            )
            if not parsed:
                say(f"json had {len(data.get('sessions') or {})} raw sessions but 0 briefings, next candidate")
                continue
            say(f"OK json ({len(parsed)} briefings) from {ts}")
            return {
                "status": "ok",
                "kind": "json",
                "region": event["region"],
                "year": year,
                "data": data,
                "meta": {"source": "wayback", "url": url, "kind": "json",
                         "title": f"wayback {ts}", "trace": trace},
            }
        say("no usable wayback capture")
        return {"status": "failed", "region": event["region"], "year": year,
                "meta": {"source": "wayback", "trace": trace}}

    from .dataset import build_records

    for url in page_candidates(event):
        body, ts, final_url = _fetch_with_cdx(url, log=say)
        if not body:
            say(f"no capture: {url}")
            continue
        if year >= 2013 and final_url and f"/{year}/" not in final_url and f"-{yy}/" not in final_url:
            say(f"redirected to another year ({final_url}), skipping")
            continue
        html = body.decode("utf-8", "replace")
        n_pdfs = html.lower().count(".pdf")
        say(f"got {len(html)}B page via web.archive.org: {url} (pdfs: {n_pdfs})")
        # Accept legacy PDF briefings and 2003-2009 schedule tables uniformly as
        # kind="legacy"; verify parser actually yields records before returning ok.
        if n_pdfs > 0 or (year <= 2009 and "speakers.html#" in html):
            cand = {
                "status": "ok",
                "kind": "legacy",
                "region": event["region"],
                "year": year,
                "html": html,
                "meta": {"source": "wayback", "url": url, "kind": "legacy",
                         "title": f"wayback {ts}", "trace": trace},
            }
            if not build_records(f"{event['region']}-{year}", cand, conference="blackhat"):
                say("legacy page parsed 0 talks, next candidate")
                continue
            return cand
    say("no usable wayback capture")
    return {"status": "failed", "region": event["region"], "year": year,
            "meta": {"source": "wayback", "trace": trace}}


def wayback_inventory() -> str | None:
    """archives.html original bytes via wayback, or None."""
    body, _ts, _final = _fetch_with_cdx(ARCHIVES_ORIGINAL)
    if not body:
        return None
    return body.decode("utf-8", "replace")
