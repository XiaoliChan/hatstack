"""Playwright capture engine — the Phase 0 validated architecture.

One FRESH Chromium process per event; Cloudflare challenge auto-passes via
title-check + reload; JSON-era events are harvested by listening for the page's
OWN sessions.json XHR (our own in-page requests are blocked — see probe log).
"""
from __future__ import annotations

import json
import random
import re
import time

from .net import UA

CHALLENGE_MARKERS = (
    "just a moment", "attention required", "access denied",
    "403", "forbidden", "blocked", "cloudflare",
    "verify you are human", "checking your browser",
)
_BH_TITLE_RE = re.compile(r"Black\s+Hat(?:\s+(USA|Europe|Asia|MEA|Japan))?\s+((?:19|20)\d{2})", re.I)
_TITLE_REGION_MAP = {"usa": "us", "europe": "eu", "asia": "asia", "japan": "asia", "mea": "mea"}


def _title_matches_year(title: str, expected_year: int, expected_region: str | None = None) -> bool:
    """Reject pages whose Black Hat title explicitly names a DIFFERENT year or
    different region (e.g. /eu-25/ redirecting to 'Black Hat Europe 2026' or
    'Black Hat USA 2025')."""
    matches = _BH_TITLE_RE.findall(title or "")
    if not matches:
        return True
    years = {int(y) for _, y in matches}
    if expected_year not in years:
        return False
    if expected_region:
        regions = {_TITLE_REGION_MAP[r.lower()] for r, _ in matches if r}
        if regions and expected_region not in regions:
            return False
    return True


def _is_challenge(title: str) -> bool:
    t = (title or "").lower()
    return any(m in t for m in CHALLENGE_MARKERS)


def _safe_title(page) -> str:
    try:
        return page.title() or ""
    except Exception:
        return ""


def _wait(page, seconds: float) -> None:
    """Wait while pumping Playwright's event loop when page is active."""
    try:
        page.wait_for_timeout(int(seconds * 1000))
    except Exception:
        time.sleep(seconds)


def clear_challenge(page, url: str, tries: int = 4, settle: int = 8, log=None, on_goto=None) -> bool:
    """goto + retry until the page is not a Cloudflare interstitial. Fast-fails on HTTP >= 400."""
    for i in range(tries):
        if on_goto:
            on_goto()
        try:
            resp = page.goto(url, timeout=60000, wait_until="domcontentloaded")
        except Exception as e:
            if log:
                log(f"try {i}: goto error {e!r}")
            if i + 1 < tries:
                _wait(page, 12)
            continue
        if resp is None:
            if log:
                log(f"try {i}: no response")
            if i + 1 < tries:
                _wait(page, 12)
            continue
        status = resp.status
        if status >= 400 and status not in (403, 429, 503):
            if log:
                log(f"try {i}: HTTP {status}, not retryable")
            return False  # 404 and friends: no point retrying
        _wait(page, settle)
        title = _safe_title(page)
        if status < 400 and not _is_challenge(title):
            return True
        if status in (403, 429, 503) and title and not _is_challenge(title):
            # Cloudflare JS challenge often transitions 403 -> real page during settle;
            # verify the page actually rendered Black Hat schedule/briefings content.
            try:
                content = page.content()
                if len(content) > 10000 and ("black hat" in title.lower() or "cal_content" in content or ".pdf" in content.lower()):
                    return True
            except Exception:
                pass
        if log:
            log(f"try {i}: HTTP {status}, challenge title={title!r}")
        if i + 1 < tries:
            _wait(page, 12)
    return False


def new_page(pw):
    browser = pw.chromium.launch(args=["--no-sandbox"])
    ctx = browser.new_context(user_agent=UA)
    return browser, ctx, ctx.new_page()


def crawl_event(pw, event: dict, attempts: int = 3) -> dict:
    """Try each candidate URL in fresh browsers until valid data or failure.

    Returns {'status': 'ok'|'failed', 'kind': 'json'|'legacy'|'rendered', ...raw payload}.
    Verbose per-attempt output goes to stdout and into meta.trace for the report.
    """
    trace: list[str] = []

    def say(line: str):
        print(f"    {line}")
        trace.append(line)

    for attempt in range(1, attempts + 1):
        browser = None
        say(f"attempt {attempt}: fresh browser")
        try:
            browser, _ctx, page = new_page(pw)
            for url in event["urls"]:
                kind = event["kinds"].get(url, "legacy")
                say(f"goto ({kind}) {url}")
                # Attach XHR listener BEFORE navigation and eagerly read 200
                # bodies so responses arriving during clear_challenge aren't
                # missed or evicted after navigation, and 403s never poison it.
                captured: list[tuple[str, bytes]] = []
                on_response = None
                if kind == "json":
                    def on_response(resp):
                        try:
                            if "sessions.json" in resp.url and resp.status == 200:
                                captured.append((resp.url, resp.body()))
                        except Exception as e:
                            say(f"xhr body read error: {e!r}")
                    page.on("response", on_response)
                try:
                    ok = clear_challenge(page, url, log=say, on_goto=captured.clear)
                    if not ok:
                        say(f"challenge/clear failed, title={_safe_title(page)!r}")
                        continue
                    say(f"cleared, title={_safe_title(page)!r}")
                    if kind == "json":
                        result = _capture_json(page, url, event["region"], event["year"], captured, log=say)
                    else:
                        result = _capture_legacy(page, url, event["region"], event["year"], log=say)
                finally:
                    if on_response is not None:
                        try:
                            page.remove_listener("response", on_response)
                        except Exception:
                            pass
                if result:
                    result.setdefault("meta", {})
                    meta = result["meta"]
                    meta.setdefault("title", _safe_title(page))
                    meta.update(
                        {"attempt": attempt, "url": url, "kind": result.get("kind", kind),
                         "trace": trace}
                    )
                    return result
        except Exception as e:
            say(f"attempt {attempt} error: {e!r}")
        finally:
            if browser:
                try:
                    browser.close()
                except Exception:
                    pass
        if attempt < attempts:
            time.sleep(20 * attempt)
    say("all attempts exhausted")
    return {"status": "failed", "region": event["region"], "year": event["year"],
            "meta": {"source": "live", "trace": trace}}


def _capture_json(
    page,
    url: str,
    region: str | None,
    expected_year: int,
    captured: list[tuple[str, bytes]],
    log=None,
) -> dict | None:
    if not captured:
        _wait(page, 12)  # give slow page JS extra time to fetch sessions.json
    yy = str(expected_year)[2:]
    # direct navigation to a .json URL renders the raw JSON as body text
    # (title empty) — that IS the data; parse it instead of waiting for XHR
    if url.lower().endswith(".json"):
        try:
            final_url = getattr(page, "url", "") or url
            if f"/{expected_year}/" not in final_url and f"-{yy}/" not in final_url:
                if log:
                    log(f"direct JSON redirected to wrong year: {final_url}")
            else:
                body = page.evaluate("document.body ? document.body.innerText : ''")
                data = json.loads(body) if body else None
                if isinstance(data, dict) and data.get("sessions"):
                    if log:
                        log(f"direct JSON body: {len(data.get('sessions') or {})} sessions")
                    return {"status": "ok", "kind": "json", "region": region,
                            "year": expected_year, "data": data,
                            "rendered_li": 0, "captured_url": final_url}
        except Exception as e:
            if log:
                log(f"direct JSON parse failed: {e!r}")
    rendered = page.locator("ul#cal_content_Day li").count()
    title = _safe_title(page)
    if log:
        log(f"rendered_li={rendered}, xhr_captured={len(captured)}, title={title!r}")
    for resp_url, resp_body in list(captured):
        try:
            if log:
                log(f"xhr 200 {resp_url[-70:]}")
            data = json.loads(resp_body)
        except Exception:
            continue
        # year + region validation: guard against microsite redirects to the
        # current-year event (e.g. /eu-24/ -> Europe 2026)
        year_ok = (
            f"/{expected_year}/" in resp_url
            or f"-{yy}/" in resp_url
            or (str(expected_year) in title and _title_matches_year(title, expected_year, region))
        )
        if not year_ok and log:
            log(f"year validation failed (want {expected_year})")
        if year_ok and data:
            return {
                "status": "ok",
                "kind": "json",
                "region": region,
                "year": expected_year,
                "data": data,
                "rendered_li": rendered,
                "captured_url": resp_url,
                "meta": {"title": title},
            }
    # some years don't fetch sessions.json via XHR but the page still renders
    # the schedule from inline data — harvest the rendered DOM instead.
    itemprop_links = 0
    for _ in range(9):
        try:
            itemprop_links = page.locator("[itemprop=summary] a").count()
        except Exception:
            itemprop_links = 0
        rendered = max(rendered, page.locator("ul#cal_content_Day li").count())
        if rendered > 0 or itemprop_links >= 3:
            break
        _wait(page, 5)
    if rendered > 0 or itemprop_links >= 3:
        # Re-read title AFTER polling and BEFORE harvest_detail_modals mutates
        # location.hash (which replaces document.title with the last talk's title).
        page_title = _safe_title(page) or title
        if not _title_matches_year(page_title, expected_year, region):
            if log:
                log(f"rendered DOM year/region mismatch (want {region}-{expected_year}, title={page_title[-80:]!r})")
            return None
        details_html = harvest_detail_modals(page, log=log)
        html = page.content()
        if details_html:
            # append extracted modals so the parser can find slides per session
            html = html + "<div id='harvested_details'>" + details_html + "</div>"
        if log:
            log(f"falling back to rendered DOM ({rendered} rows, {len(details_html)}B detail modals)")
        return {
            "status": "ok",
            "kind": "rendered",
            "region": region,
            "html": html,
            "rendered_li": rendered,
            "year": expected_year,
            "meta": {"title": page_title},
        }
    return None


def harvest_detail_modals(page, log=None) -> str:
    """Navigate hash to each talk's full-slug anchor (native modal opener —
    the site opens the detail on hashchange, exactly like a user's #link),
    wait for #session_desc_<id>, extract modal HTML per talk."""
    try:
        links = page.eval_on_selector_all(
            "[itemprop=summary] a[href^='#'], ul#cal_content_Day a[href^='#']",
            r"""els => els.map(e => {
              const href = e.getAttribute('href') || '';
              const m = href.match(/(\d+)$/);
              return {did: e.getAttribute('data-id') || (m && m[1]), href: href.replace(/^#/, '')};
            }).filter(x => x.did)""",
        )
    except Exception as e:
        if log:
            log(f"link enumeration failed: {e!r}")
        return ""
    if not links:
        return ""
    out = []
    n = 0
    errs: list[str] = []
    extract_js = """did => {
      const el = document.querySelector('#session_desc_' + did);
      return el ? el.outerHTML : '';
    }"""
    consecutive_misses = 0
    for l in links:
        did, anchor = str(l["did"]), l["href"]
        if not re.fullmatch(r"\d+", did):
            continue
        try:
            page.evaluate("h => { location.hash = h; }", anchor)
            page.wait_for_selector(f"#session_desc_{did}", timeout=8000)
            modal_html = page.evaluate(extract_js, did)
            if modal_html:
                out.append(f'<div id="cal_detail_{did}" style="display:none">{modal_html}</div>')
                n += 1
                consecutive_misses = 0
                if log and n % 20 == 0:
                    log(f"  modals so far: {n}")
            else:
                consecutive_misses += 1
                errs.append(f"{did}: modal empty")
        except Exception as e:
            consecutive_misses += 1
            errs.append(f"{did}: {e!r}"[:110])
        if n == 0 and consecutive_misses >= 8:
            if log:
                log("aborting modal harvest after 8 consecutive initial misses")
            break
    if log:
        log(f"detail modals harvested: {n} | errors: {len(errs)}")
        for e in errs[:5]:
            log(f"  err: {e}")
    return "".join(out)


def _capture_legacy(page, url: str, region: str | None, year: int, log=None) -> dict | None:
    html = page.content()
    n_pdfs = html.lower().count(".pdf")
    if log:
        log(f"legacy page {len(html)}B, pdf refs {n_pdfs}")
    # Accept PDF pages, 2003-2009 schedule tables (speakers.html#), and
    # us-2013 day pages (schedule-briefing-title).
    if (
        ".pdf" not in html.lower()
        and "speakers.html#" not in html
        and "schedule-briefing-title" not in html
    ):
        return None
    return {
        "status": "ok",
        "kind": "legacy",
        "region": region,
        "year": year,
        "html": html,
        "source_url": url,
    }


def pace(min_s: float = 30, max_s: float = 45):
    time.sleep(random.uniform(min_s, max_s))
