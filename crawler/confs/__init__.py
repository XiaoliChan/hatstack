"""Conference adapter registry and shared edition runner.

Each adapter is a module under crawler/confs/ exposing:
    ID   - short id used in dataset records and cache dirs ("blackhat")
    NAME - display name ("Black Hat")
    collect(ctx) -> dict[str, dict]   # {event_key: capture}

Optional module attributes:
    SHORT_NAME    - compact badge label (defaults to NAME without spaces)
    NEEDS_BROWSER - True if live crawling requires Playwright/Chromium

ctx is a dict with: events (list[str]), limit (int), refresh (bool),
use_cache (bool), cache_dir (Path), cache_read (dict of pre-loaded captures).
"""
from __future__ import annotations

import traceback
from pathlib import Path

_REGISTRY = [
    "blackhat",
    "defcon",
    "ccc",
    "offensivecon",
    "usenix",
    "x33fcon",
    "kcon",
    "pretalx",
    "deepsec",
    "vb",
]

# Declared here (stdlib-only) so CI setup jobs can determine Playwright matrix
# requirements without importing third-party crawler dependencies.
BROWSER_CONFS = frozenset({"blackhat", "vb"})


def adapters(ids: list[str] | None = None):
    from importlib import import_module

    wanted = ids or list(_REGISTRY)
    for conf_id in wanted:
        if conf_id not in _REGISTRY:
            raise SystemExit(f"unknown conference adapter: {conf_id}")
        yield import_module(f"crawler.confs.{conf_id}")


def save_capture_if_better(
    cache_dir: Path,
    captures: dict[str, dict],
    key: str,
    cap: dict,
    conf_id: str = "blackhat",
    force: bool = False,
) -> dict:
    """Persist cap to disk unless doing so would clobber an existing 'ok' cache
    with a failed, empty, or severely degraded capture (e.g. transient 403/429
    or a lossy rendered fallback replacing a richer JSON capture)."""
    from crawler.dataset import atomic_write_json, build_records

    prev = captures.get(key)
    if not force and prev and isinstance(prev, dict) and prev.get("status") == "ok":
        if cap.get("status") != "ok":
            print(f"    keeping existing ok cache for {key} (new run returned {cap.get('status')})")
            return prev
        prev_n = len(build_records(key, prev, conference=conf_id))
        new_n = len(build_records(key, cap, conference=conf_id))
        if prev_n > 0 and (new_n == 0 or (prev_n >= 10 and new_n < prev_n * 0.6)):
            print(f"    keeping existing ok cache for {key} (new run regressed {prev_n} -> {new_n} talks)")
            return prev
        if prev.get("kind") == "json" and cap.get("kind") == "rendered" and prev_n > 0 and new_n <= max(prev_n + 2, prev_n * 1.5):
            print(f"    keeping richer json cache for {key} over rendered fallback ({prev_n} vs {new_n})")
            return prev
    atomic_write_json(cache_dir / f"{key}.json", cap)
    captures[key] = cap
    return cap


def run_editions(
    ctx: dict,
    conf_id: str,
    items: list[tuple[str, object, set[str]]],
    fetch_fn,
    ok_label: str = "talks",
) -> dict[str, dict]:
    """Shared collect() loop for per-edition adapters: filters wanted/cached,
    enforces --limit, catches per-edition errors, and atomically writes caches
    without overwriting existing ok captures on transient failures."""
    cache_dir = Path(ctx["cache_dir"])
    cache_dir.mkdir(parents=True, exist_ok=True)
    captures: dict[str, dict] = dict(ctx["cache_read"])

    def say(line: str):
        print(f"    {line}")

    if ctx["use_cache"]:
        return captures

    wanted = set(ctx["events"]) if ctx["events"] else None
    todo = []
    for key, payload, aliases in items:
        if wanted and key not in wanted and not (wanted & aliases):
            continue
        if (
            key in captures
            and captures[key].get("status") in ("ok", "skipped")
            and not ctx["refresh"]
        ):
            continue
        todo.append((key, payload))
    if ctx["limit"]:
        todo = todo[: ctx["limit"]]
    say(f"to crawl: {len(todo)} edition(s)")

    for i, (key, payload) in enumerate(todo):
        print(f"[{i + 1}/{len(todo)}] {conf_id}/{key}")
        try:
            cap = fetch_fn(payload, say)
        except Exception as e:
            traceback.print_exc()
            print(f"    ERROR: {e!r} — continuing")
            cap = {"status": "failed", "meta": {"trace": [f"exception: {e!r}"]}}
        saved = save_capture_if_better(
            cache_dir, captures, key, cap, conf_id=conf_id, force=bool(ctx.get("force"))
        )
        status = saved.get("status")
        if status == "ok":
            print(f"    ok: {len(saved.get('records', []))} {ok_label}")
        elif status == "skipped":
            print("    skipped")
        else:
            print("    FAILED")
    return captures
