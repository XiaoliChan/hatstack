"""CLI: python -m crawler crawl|download [--confs blackhat defcon ...]"""
from __future__ import annotations

import argparse
import faulthandler
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import unquote

from crawler import confs
from crawler.net import UA

# C-level crashes (lxml/openssl aborts) bypass Python's exception printing and
# can take the stdout buffer with them — enable core-style tracebacks now.
faulthandler.enable()

BASE = Path(__file__).resolve().parent
DEFAULT_CACHE = BASE / "cache"
VALID_FILE_TYPES = {"slides", "whitepaper", "tool"}


def _safe_segment(raw: str) -> str:
    """Sanitize a single path segment (reject traversal components while
    allowing legitimate ellipsis like '...pdf' in real conference filenames)."""
    decoded = unquote(raw or "").replace("\x00", "")
    if re.search(r"(?:^|[/\\])\.\.(?:$|[/\\])", decoded):
        return ""
    cleaned = re.sub(r"[/\\]+", "_", decoded).strip()
    if not cleaned or cleaned in (".", ".."):
        return ""
    return cleaned


def _load_conf_caches(cache_root: Path, ids: list[str] | None) -> dict[str, dict[str, dict]]:
    """per-conference captures from cache dirs (no network)."""
    per_conf: dict[str, dict[str, dict]] = {}
    for adapter in confs.adapters(ids):
        cdir = cache_root / adapter.ID
        caps: dict[str, dict] = {}
        if cdir.exists():
            for f in sorted(cdir.glob("*.json")):
                try:
                    loaded = json.loads(f.read_text(encoding="utf-8"))
                    if not isinstance(loaded, dict):
                        print(f"warning: non-object cache file {f.name}")
                        continue
                    caps[f.stem] = loaded
                except Exception as e:
                    print(f"warning: unreadable cache file {f.name}: {e!r}")
                    continue
        per_conf[adapter.ID] = caps
    return per_conf


def cmd_crawl(args) -> int:
    from crawler import dataset as ds_mod

    cache_root = Path(args.cache_dir)
    # prefill with cached captures so ctx["cache_read"] is real data, not a
    # misleading always-empty dict
    per_conf: dict[str, dict[str, dict]] = _load_conf_caches(cache_root, args.confs)
    events_list = [e.strip() for tok in (args.events or []) for e in tok.split(",") if e.strip()]
    for adapter in confs.adapters(args.confs):
        print(f"=== {adapter.NAME} ({adapter.ID}) ===")
        ctx = {
            "events": events_list,
            "limit": args.limit,
            "refresh": args.refresh,
            "force": getattr(args, "force", False),
            "use_cache": args.use_cache,
            "cache_dir": cache_root / adapter.ID,
            "cache_read": per_conf.get(adapter.ID, {}),
        }
        per_conf[adapter.ID] = adapter.collect(ctx)

    prior: list[dict] = []
    prior_path = Path(args.out) / "dataset.json"
    if prior_path.exists():
        try:
            prior = json.loads(prior_path.read_text(encoding="utf-8")).get("sessions", [])
            print(f"merging with committed dataset ({len(prior)} prior sessions)")
        except Exception as e:
            print(f"ERROR: existing {prior_path} is unreadable ({e!r}); refusing to overwrite", file=sys.stderr)
            return 1

    counts: dict[tuple[str, str], int] = {}
    dataset = ds_mod.build_dataset(per_conf, prior_sessions=prior, capture_counts=counts)
    out = ds_mod.write_outputs(dataset, per_conf, Path(args.out), capture_counts=counts)
    print(f"dataset -> {out['dataset']}")
    print(f"report  -> {out['report_md']}")
    return 0


def cmd_download(args) -> int:
    import requests

    types = [t.strip() for t in args.types.split(",") if t.strip()]
    invalid = [t for t in types if t not in VALID_FILE_TYPES]
    if not types or invalid:
        print(f"invalid --types {args.types!r}; expected subset of {sorted(VALID_FILE_TYPES)}", file=sys.stderr)
        return 1

    ds_path = Path(args.dataset)
    try:
        data = json.loads(ds_path.read_text(encoding="utf-8"))
        sessions = data["sessions"]
        if not isinstance(sessions, list):
            raise ValueError("dataset.sessions is not a list")
    except Exception as e:
        print(f"ERROR: cannot read dataset {ds_path}: {e!r}", file=sys.stderr)
        return 1
    if args.event:
        label = args.event.upper()
        sessions = [s for s in sessions if s["event"]["label"].upper() == label]
        if not sessions:
            print(f"no sessions for event {args.event} in {ds_path}")
            return 1

    urls: list[tuple[str, str, str]] = []
    for s in sessions:
        for t in types:
            u = s.get("files", {}).get(t)
            if u:
                urls.append((s["event"]["label"], s.get("id", ""), u))

    dest = Path(args.dest).resolve()
    ok = skip = fail = 0
    headers = {"User-Agent": UA}
    seen_targets: dict[Path, str] = {}
    for label, sid, url in urls:
        if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):
            fail += 1
            print(f"SKIP non-HTTP url: {url!r}")
            continue
        safe_label = _safe_segment(label)
        raw_name = url.split("?", 1)[0].split("#", 1)[0].rsplit("/", 1)[-1]
        filename = _safe_segment(raw_name)
        if not safe_label or not filename:
            fail += 1
            print(f"SKIP unsafe path for {url}")
            continue
        target = (dest / safe_label / filename).resolve()
        if not target.is_relative_to(dest):
            fail += 1
            print(f"SKIP path escape for {url}")
            continue
        if target in seen_targets and seen_targets[target] != url:
            safe_sid = _safe_segment(sid) or "dup"
            base_target = (dest / safe_label / f"{safe_sid}-{filename}").resolve()
            cand = base_target
            seq = 2
            while cand in seen_targets and seen_targets[cand] != url:
                cand = (dest / safe_label / f"{safe_sid}-{seq}-{filename}").resolve()
                seq += 1
            target = cand
            if not target.is_relative_to(dest):
                fail += 1
                print(f"SKIP path escape for {url}")
                continue
        seen_targets[target] = url
        if target.exists() and target.stat().st_size > 0:
            skip += 1
            continue
        part = target.with_suffix(target.suffix + ".part")
        try:
            with requests.get(url, headers=headers, timeout=90, stream=True) as r:
                if r.status_code != 200:
                    fail += 1
                    print(f"HTTP {r.status_code} {url}")
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with open(part, "wb") as f:
                        for chunk in r.iter_content(65536):
                            f.write(chunk)
                    part.replace(target)
                    ok += 1
        except Exception as e:
            part.unlink(missing_ok=True)
            fail += 1
            print(f"ERR {url}: {e!r}")
        time.sleep(0.4)
    print(f"downloaded {ok}, skipped(existing) {skip}, failed {fail} -> {dest}")
    return 0 if fail == 0 else 2


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="crawler", description="Security-conference crawler")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("crawl", help="crawl conferences -> dataset")
    p.add_argument("--confs", nargs="*", default=None,
                   help="conference ids (default: all registered adapters)")
    p.add_argument("--events", nargs="*", help="event keys, e.g. us-2024 asia-2021")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--refresh", action="store_true", help="ignore cache, re-crawl everything")
    p.add_argument("--force", action="store_true", help="bypass cache regression guard when overwriting")
    p.add_argument("--use-cache", action="store_true", help="no network; rebuild from cache only")
    p.add_argument("--out", default="dataset", help="output dir (dataset.json + reports)")
    p.add_argument("--cache-dir", default=str(DEFAULT_CACHE))
    p.set_defaults(func=cmd_crawl)

    p = sub.add_parser("download", help="bulk download PDFs from dataset")
    p.add_argument("--event", help="event label, e.g. US-24 or 'DC 34' (omit for all)")
    p.add_argument("--types", default="slides,whitepaper", help="slides,whitepaper,tool")
    p.add_argument("--dest", default="save")
    p.add_argument("--dataset", default="dataset/dataset.json")
    p.set_defaults(func=cmd_download)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
