"""Dataset assembly + completeness report from per-event captures."""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from importlib import import_module
from pathlib import Path

from .parse import (
    _event_base_url,
    _norm_file_url,
    parse_event_json,
    parse_legacy_html,
    parse_old_schedule,
    parse_rendered_schedule,
)

REGION_ORDER = {"us": 0, "eu": 1, "asia": 2}
_BH_TITLE_RE = re.compile(r"Black\s+Hat(?:\s+(USA|Europe|Asia|MEA|Japan))?\s+((?:19|20)\d{2})", re.I)
_TITLE_REGION_MAP = {"usa": "us", "europe": "eu", "asia": "asia", "japan": "asia", "mea": "mea"}


def _bh_title_mismatches(title: str, region: str, year: int) -> bool:
    matches = _BH_TITLE_RE.findall(title or "")
    if not matches:
        return False
    years = {int(y) for _, y in matches}
    if year not in years:
        return True
    regions = {_TITLE_REGION_MAP[r.lower()] for r, _ in matches if r}
    return bool(regions and region not in regions)


def atomic_write_json(path: Path, data) -> None:
    """Write JSON via unique temp file + atomic replace so a killed or
    concurrent run never leaves a truncated cache file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        tmp.replace(path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _parse_event_key(event_key: str, capture: dict) -> tuple[str, int] | None:
    region = capture.get("region")
    year = capture.get("year")
    if isinstance(region, str) and region and isinstance(year, int):
        return region, year
    parts = event_key.split("-")
    if len(parts) >= 2 and parts[1].isdigit():
        return parts[0], int(parts[1])
    return None


def build_records(event_key: str, capture: dict, conference: str = "blackhat") -> list[dict]:
    if not isinstance(capture, dict) or capture.get("status") != "ok":
        return []
    kind = capture.get("kind")
    if kind == "records":  # adapter pre-parsed (e.g. defcon)
        records = capture.get("records") or []
    else:
        parsed_key = _parse_event_key(event_key, capture)
        if not parsed_key:
            return []
        region, year = parsed_key
        event = {"region": region, "year": year, "source_url": capture.get("meta", {}).get("url")}
        if kind == "rendered":  # live page rendered without XHR
            title = str(capture.get("meta", {}).get("title") or "")
            if _bh_title_mismatches(title, region, year):
                return []
            records = parse_rendered_schedule(event, capture.get("html", ""))
        elif kind == "json":
            title = str(capture.get("meta", {}).get("title") or "")
            if _bh_title_mismatches(title, region, year):
                return []
            data = capture.get("data")
            records = parse_event_json(event, data) if isinstance(data, dict) else []
        else:
            html = capture.get("html", "")
            records = parse_legacy_html(event, html)
            # 2003-2009 schedule tables: single dispatch point for both
            # wayback and live legacy HTML captures
            if year <= 2009:
                old = parse_old_schedule(event, html)
                if len(old) >= 3 and len(old) > len(records):
                    records = old
    return [{**r, "conference": conference} for r in records if isinstance(r, dict)]


def build_dataset(
    per_conf: dict[str, dict[str, dict]],
    prior_sessions: list[dict] | None = None,
    capture_counts: dict[tuple[str, str], int] | None = None,
) -> dict:
    records: list[dict] = []
    # Include event label so multi-conference adapters sharing (conf, region, year)
    # — e.g. CCC's 38C3, GPN22, FROSCON2024 all in ("ccc", "eu", 2024) — never
    # wipe sibling events on a partial crawl.
    captured: set[tuple[str, str | None, int | None, str | None]] = set()
    for conf_id, captures in per_conf.items():
        for key in sorted(captures):
            cap = captures[key]
            recs = build_records(key, cap, conference=conf_id)
            if capture_counts is not None:
                capture_counts[(conf_id, key)] = len(recs)
            records.extend(recs)
            if isinstance(cap, dict) and cap.get("status") == "ok":
                for r in recs:
                    ev = r.get("event", {})
                    captured.add((conf_id, ev.get("region"), ev.get("year"), ev.get("label")))
    # merge: keep prior sessions for events this run did not capture ok, so a
    # partial run (or an adapter that ran but captured nothing) never wipes
    # the committed dataset
    for s in prior_sessions or []:
        conf = s.get("conference") or "blackhat"
        ev = s.get("event", {})
        if (conf, ev.get("region"), ev.get("year"), ev.get("label")) not in captured:
            rec = s if s.get("conference") else {**s, "conference": conf}
            files = rec.get("files")
            if isinstance(files, dict) and any(
                isinstance(u, str) and (not u.startswith(("http://", "https://")) or " " in u)
                for u in files.values() if u
            ):
                base = rec.get("source_url")
                if not base and conf == "blackhat" and ev.get("region") and ev.get("year"):
                    base = _event_base_url({"region": ev["region"], "year": ev["year"]})
                norm_files = {}
                for k, v in files.items():
                    if isinstance(v, str) and v and not base and not v.lower().startswith(("http://", "https://")):
                        # Preserve relative path when no base_url exists rather than wiping to None
                        norm_files[k] = v.replace(" ", "%20")
                    else:
                        norm_files[k] = _norm_file_url(v, base)
                rec = {**rec, "files": norm_files}
            records.append(rec)
    seen: set[tuple[str, str]] = set()
    unique = []
    for r in records:
        dedup_key = (r["conference"], r["id"])
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        unique.append(r)
    unique.sort(key=lambda r: (
        -(r.get("event", {}).get("year") or 0) if (r.get("event", {}).get("year") or 0) > 0 else 1,
        REGION_ORDER.get(r.get("event", {}).get("region") or "", 9),
        (r.get("title") or "").lower(),
    ))
    conference_ids = sorted(
        {r["conference"] for r in unique}
        | {c for c, caps in per_conf.items() if any(isinstance(v, dict) and v.get("status") == "ok" for v in caps.values())}
    )
    # manifest metadata comes from the adapters themselves — zero frontend hardcoding
    conferences = []
    for cid in conference_ids:
        try:
            mod = import_module(f"crawler.confs.{cid}")
            name = getattr(mod, "NAME", cid)
            conferences.append({
                "id": cid,
                "name": name,
                "short_name": getattr(mod, "SHORT_NAME", name.replace(" ", "")),
                "url": getattr(mod, "URL", None),
                "description": getattr(mod, "DESCRIPTION", None),
            })
        except Exception:
            conferences.append({
                "id": cid, "name": cid, "short_name": cid, "url": None, "description": None,
            })

    # editions index mirroring the site sidebar (counts only — sessions stay flat)
    editions: dict[str, dict] = {}
    regions_per_conf: dict[str, set[str]] = {}
    for r in unique:
        conf = r["conference"]
        ev = r.get("event") or {}
        region = str(ev.get("region") or "")
        raw_year = ev.get("year")
        year = int(raw_year) if isinstance(raw_year, (int, float)) or (isinstance(raw_year, str) and raw_year.isdigit()) else 0
        regions_per_conf.setdefault(conf, set()).add(region)
        key = f"{conf}|{region}|{year}"
        e = editions.setdefault(key, {
            "key": key, "conference": conf, "region": region, "year": year,
            "label": "", "count": 0,
        })
        e["count"] += 1
    for e in editions.values():
        multi = len(regions_per_conf[e["conference"]]) > 1
        tag = e["region"].upper() if multi else None
        e["label"] = "-".join(str(x) for x in ([tag, e["year"]] if e["year"] > 0 else [tag, "unknown"]) if x)
    edition_list = sorted(
        editions.values(),
        key=lambda e: (
            conference_ids.index(e["conference"]),
            -(e["year"] if e["year"] > 0 else -1),  # newest first, unknown last
            e["region"],
        ),
    )
    return {
        "version": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "conferences": conferences,
        "editions": edition_list,
        "sessions": unique,
    }


def _format_note(cap: dict) -> str:
    trace = cap.get("meta", {}).get("trace") or []
    parts: list[str] = []
    if cap.get("kind") == "json" and cap.get("rendered_li") is not None:
        parts.append(f"li={cap['rendered_li']}")
    if trace:
        parts.append(str(trace[-1]))
    raw = " ; ".join(parts).replace("|", "/")
    return " ".join(raw.splitlines()).strip()


def build_report(
    per_conf: dict[str, dict[str, dict]],
    dataset: dict,
    capture_counts: dict[tuple[str, str], int] | None = None,
) -> tuple[str, dict]:
    """Return lightweight per-conference overview markdown + structured per-event report."""
    sessions = dataset["sessions"]
    ds_counts: dict[str, int] = {}
    for s in sessions:
        cid = s.get("conference", "blackhat")
        ds_counts[cid] = ds_counts.get(cid, 0) + 1

    lines = [
        "# Crawl completeness report",
        "",
        f"- dataset version: {dataset['version']}",
        f"- total sessions: {len(sessions)}",
        f"- sessions with slides: {sum(1 for s in sessions if s.get('files', {}).get('slides'))}",
        f"- sessions with whitepaper: {sum(1 for s in sessions if s.get('files', {}).get('whitepaper'))}",
        f"- sessions with tool: {sum(1 for s in sessions if s.get('files', {}).get('tool'))}",
        f"- sessions with abstract: {sum(1 for s in sessions if s.get('abstract'))}",
        "",
        "| conference | dataset sessions | ok captures | failed | detail |",
        "|---|---:|---:|---:|---|",
    ]

    def _year_sort_key(key: str) -> tuple[int, str]:
        parts = key.split("-")
        year = -int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        return (year, key)

    conferences_report = []
    failed = []
    all_conf_ids = list(dict.fromkeys(
        list(per_conf.keys()) + [c["id"] for c in dataset.get("conferences", [])]
    ))
    for conf_id in all_conf_ids:
        captures = per_conf.get(conf_id)
        if captures is None:
            lines.append(
                f"| {conf_id} | {ds_counts.get(conf_id, 0)} | - | - | [{conf_id}.md]({conf_id}.md) |"
            )
            continue
        events = []
        ok_n = fail_n = 0
        for key in sorted(captures, key=_year_sort_key):
            cap = captures[key]
            if not isinstance(cap, dict):
                continue
            meta = cap.get("meta", {})
            note = _format_note(cap)
            if capture_counts is not None and (conf_id, key) in capture_counts:
                n = capture_counts[(conf_id, key)]
            else:
                n = len(build_records(key, cap, conference=conf_id))
            status = cap.get("status", "?")
            if status == "ok":
                ok_n += 1
            elif status != "skipped":
                fail_n += 1
                failed.append(f"{conf_id}/{key}")
            events.append({
                "key": key,
                "status": status,
                "kind": cap.get("kind"),
                "sessions": n,
                "url": meta.get("url"),
                "title": meta.get("title"),
                "note": note or None,
            })
        lines.append(
            f"| {conf_id} | {ds_counts.get(conf_id, 0)} | {ok_n} | {fail_n} | [{conf_id}.md]({conf_id}.md) |"
        )
        conferences_report.append({"id": conf_id, "events": events})
    lines.append("")
    lines.append(f"failed events: {', '.join(failed) if failed else 'none'}")
    return "\n".join(lines) + "\n", {
        "version": dataset["version"],
        "total": len(sessions),
        "conferences": conferences_report,
        "failed": failed,
    }


def write_outputs(
    dataset: dict,
    per_conf: dict[str, dict[str, dict]],
    out_dir: Path,
    capture_counts: dict[tuple[str, str], int] | None = None,
) -> dict[str, Path]:
    """Write dataset.json (single source of truth) + lightweight summary.md +
    per-conference report/<conf>.md. Site payloads (manifest.json + slim
    sessions-v*.json) are derived from dataset.json at site build time."""
    out_dir.mkdir(parents=True, exist_ok=True)
    ds_path = out_dir / "dataset.json"
    atomic_write_json(ds_path, dataset)
    report_md, report_json = build_report(per_conf, dataset, capture_counts=capture_counts)
    report_dir = out_dir / "report"
    report_dir.mkdir(exist_ok=True)
    (report_dir / "summary.md").write_text(report_md, encoding="utf-8")
    for cr in report_json.get("conferences", []):
        rows = [
            f"| {e['key']} | {e['status']} | {e['kind'] or '-'} | {e['sessions']} | {e['note'] or ''} |"
            for e in cr["events"]
        ]
        safe_cid = re.sub(r"[^A-Za-z0-9._-]", "_", str(cr["id"])).strip(".") or "conf"
        (report_dir / f"{safe_cid}.md").write_text(
            f"# {cr['id']} crawl report\n\n"
            "| event | status | kind | sessions | note |\n|---|---|---|---|---|\n"
            + "\n".join(rows) + "\n",
            encoding="utf-8",
        )
    return {"dataset": ds_path, "report_md": report_dir / "summary.md"}
