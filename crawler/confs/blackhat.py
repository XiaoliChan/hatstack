"""Black Hat adapter — the original hatstack crawler (wayback <=2025 + live >=2026)."""
from __future__ import annotations

import traceback
from datetime import datetime, timezone
from pathlib import Path

from crawler import dataset as ds_mod
from crawler import events as ev_mod
from crawler.confs import save_capture_if_better
from crawler.wayback import wayback_event, wayback_inventory

ID = "blackhat"
NAME = "Black Hat"
DESCRIPTION = "Information security conference series with US, Europe and Asia editions, running since 1997."
URL = "https://www.blackhat.com/"
NEEDS_BROWSER = True
WAYBACK_MAX_YEAR = datetime.now(timezone.utc).year - 1  # historical: wayback; current year: live


def _prepare_inventory(inventory: dict[str, dict]) -> dict[str, dict]:
    if inventory:
        return ev_mod.merge_candidates(inventory)
    return dict(ev_mod.fallback_events())


_EXTRA_2026 = {
    "eu-2026": [
        "https://www.blackhat.com/europe/briefings/schedule/index.html",
        "https://www.blackhat.com/archive/europe/2026/briefings/schedule/index.html",
        "https://www.blackhat.com/eu-26/briefings/schedule/index.html",
    ],
    "us-2026": [
        "https://www.blackhat.com/usa/briefings/schedule/index.html",
        "https://www.blackhat.com/archive/usa/2026/briefings/schedule/index.html",
        "https://www.blackhat.com/us-26/briefings/schedule/index.html",
    ],
}


def collect(ctx: dict) -> dict[str, dict]:
    cache_dir: Path = Path(ctx["cache_dir"])
    captures: dict[str, dict] = dict(ctx["cache_read"])

    if ctx["use_cache"]:
        return captures

    inventory = {}
    html = wayback_inventory()
    if html:
        inventory = ev_mod.parse_inventory(html)
        print(f"inventory: {len(inventory)} events from archives.html (wayback)")
    else:
        print("wayback inventory unavailable -> generative fallback map")
    inventory = _prepare_inventory(inventory)

    # 2003-2009 schedule-table microsites: inject archived schedule.html URLs
    for reg in ("us", "eu", "asia"):
        for yr in range(2003, 2010):
            urls = ev_mod.old_schedule_urls(reg, yr)
            if not urls:
                continue
            key = f"{reg}-{yr}"
            entry = inventory.setdefault(
                key, {"region": reg, "year": yr, "urls": [], "kinds": {}}
            )
            for u in urls:
                if u not in entry["urls"]:
                    entry["urls"].insert(0, u)
                    entry["kinds"][u] = "legacy"

    # us-2013: guarantee key exists so the day-page harvest can run
    inventory.setdefault("us-2013", {
        "region": "us", "year": 2013,
        "urls": [
            "https://www.blackhat.com/us-13/briefings.html",
            "https://www.blackhat.com/us-13/archives.html",
        ],
        "kinds": {
            "https://www.blackhat.com/us-13/briefings.html": "legacy",
            "https://www.blackhat.com/us-13/archives.html": "legacy",
        },
    })

    # Ensure recent/current-year editions exist even if archived archives.html predates them
    cur_year = datetime.now(timezone.utc).year
    for year in range(2025, cur_year + 1):
        for region in ("us", "eu", "asia"):
            key = f"{region}-{year}"
            if key not in inventory:
                cands = ev_mod.url_candidates(region, year)
                inventory[key] = {
                    "region": region, "year": year,
                    "urls": list(cands),
                    "kinds": {u: "json" if u.endswith("schedule/index.html") else "legacy"
                              for u in cands},
                }
    # Floating region URLs (/europe/, /usa/) always point to the CURRENT year;
    # only inject them for cur_year so 2027 rollover never poisons 2026 caches.
    extra_cur = _EXTRA_2026 if cur_year == 2026 else {}
    for key, urls in extra_cur.items():
        if key in inventory:
            for u in urls:
                if u not in inventory[key]["urls"]:
                    inventory[key]["urls"].insert(0, u)
                    inventory[key]["kinds"][u] = "json"

    wb_max_year = cur_year - 1
    force = bool(ctx.get("force"))
    wanted = set(ctx["events"]) if ctx["events"] else None
    todo = []
    for key in sorted(inventory, key=lambda k: (-int(k.split("-")[1]), k)):
        reg, yr_s = key.split("-")
        short_key = f"{reg}-{yr_s[2:]}"
        if wanted and key not in wanted and short_key not in wanted:
            continue
        if key in captures and captures[key].get("status") == "ok" and not ctx["refresh"]:
            continue
        todo.append((key, inventory[key]))
    if ctx["limit"]:
        todo = todo[: ctx["limit"]]
    wb_todo = [(k, e) for k, e in todo if e["year"] <= wb_max_year]
    live_todo = [(k, e) for k, e in todo if e["year"] > wb_max_year]
    print(f"[blackhat] to crawl: {len(todo)} (wayback {len(wb_todo)}, live {len(live_todo)}, "
          f"cached ok {sum(1 for c in captures.values() if c.get('status') == 'ok')})")

    wb_missing: list[tuple[str, dict]] = []
    for i, (key, event) in enumerate(wb_todo):
        print(f"[{i + 1}/{len(wb_todo)}] blackhat/{key} (wayback)")
        try:
            cap = wayback_event(event)
            parsed_n = len(ds_mod.build_records(key, cap, conference=ID)) if cap.get("status") == "ok" else 0
            if cap.get("status") == "ok" and parsed_n > 0:
                saved = save_capture_if_better(cache_dir, captures, key, cap, conf_id=ID, force=force)
                print(f"    ok: {saved.get('kind')} ({len(ds_mod.build_records(key, saved, conference=ID))} records, "
                      f"{saved.get('meta', {}).get('title')})")
            else:
                # Defer writing failed/empty cache until after live fallback so a
                # wayback miss or 0-briefing snapshot never clobbers an ok cache.
                wb_missing.append((key, event))
                print("    no usable wayback capture -> live fallback")
        except Exception as e:
            traceback.print_exc()
            print(f"    ERROR on {key}: {e!r} — continuing")
            wb_missing.append((key, event))

    live_todo = live_todo + wb_missing

    if live_todo:
        from playwright.sync_api import sync_playwright

        from crawler.capture import crawl_event, pace
        from crawler.parse import parse_us13_schedule

        with sync_playwright() as pw:
            _US13_DAYS = [
                "https://www.blackhat.com/us-13/schedule/briefings-31.html",
                "https://www.blackhat.com/us-13/schedule/briefings-01.html",
            ]
            if "us-2013" in {k for k, _ in live_todo}:
                try:
                    recs13, trace13 = [], []
                    for du in _US13_DAYS:
                        cap = crawl_event(
                            pw,
                            {"region": "us", "year": 2013, "urls": [du], "kinds": {du: "legacy"}},
                            attempts=3,
                        )
                        trace13 += cap.get("meta", {}).get("trace", [])
                        if cap.get("status") == "ok" and cap.get("html"):
                            recs13 += parse_us13_schedule(
                                {"region": "us", "year": 2013, "source_url": du}, cap["html"]
                            )
                    if recs13:
                        seen_ids: set[str] = set()
                        uniq13 = [r for r in recs13 if not (r["id"] in seen_ids or seen_ids.add(r["id"]))]
                        cap13 = {
                            "status": "ok", "kind": "records", "region": "us", "year": 2013,
                            "records": uniq13,
                            "meta": {"source": "live", "url": _US13_DAYS[0], "kind": "records",
                                     "title": "us-13 schedule days", "trace": trace13},
                        }
                        save_capture_if_better(cache_dir, captures, "us-2013", cap13, conf_id=ID, force=force)
                        print(f"    ok: us-2013 records ({len(uniq13)})")
                    else:
                        save_capture_if_better(
                            cache_dir, captures, "us-2013",
                            {"status": "failed", "region": "us", "year": 2013,
                             "meta": {"source": "live", "trace": trace13}},
                            conf_id=ID, force=force,
                        )
                        print("    us-2013: no records from day pages")
                except Exception as e:
                    traceback.print_exc()
                    print(f"    ERROR on us-2013: {e!r} — continuing")
                live_todo = [(k, e) for k, e in live_todo if k != "us-2013"]
                if live_todo:
                    pace()

            for i, (key, event) in enumerate(live_todo):
                print(f"[{i + 1}/{len(live_todo)}] blackhat/{key} (live) -> {event['urls'][0]}")
                try:
                    cap = crawl_event(pw, event, attempts=6 if key in extra_cur else 3)
                    saved = save_capture_if_better(cache_dir, captures, key, cap, conf_id=ID, force=force)
                    if saved.get("status") == "ok":
                        print(f"    ok: {saved['kind']} ({len(ds_mod.build_records(key, saved, conference=ID))} records)")
                    else:
                        print("    FAILED")
                except Exception as e:
                    traceback.print_exc()
                    print(f"    ERROR on {key}: {e!r} — continuing")
                    save_capture_if_better(
                        cache_dir, captures, key,
                        {"status": "failed", "region": event["region"], "year": event["year"],
                         "meta": {"trace": [f"exception: {e!r}"]}},
                        conf_id=ID, force=force,
                    )
                if i < len(live_todo) - 1:
                    pace()
    return captures
