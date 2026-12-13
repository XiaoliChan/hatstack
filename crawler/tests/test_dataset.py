import json
from pathlib import Path

from crawler.dataset import build_dataset, build_report, write_outputs
from crawler.net import slugify


def _records(conf, region, year, n=2):
    return [
        {
            "id": f"{conf}{year}-{i}",
            "conference": conf,
            "event": {"region": region, "year": year, "label": f"{conf.upper()} {year}"},
            "title": f"{conf} talk {i}",
            "speakers": [],
            "abstract": "",
            "track": None,
            "files": {"slides": None, "whitepaper": None, "tool": None},
            "video_url": None,
            "source_url": None,
        }
        for i in range(n)
    ]


def _capture(records, status="ok", kind="records", trace=None):
    meta = {"url": "x"}
    if trace is not None:
        meta["trace"] = trace
    return {"status": status, "kind": kind, "records": records, "meta": meta}


def test_prior_sessions_kept_when_conference_not_crawled():
    prior = _records("blackhat", "us", 2024, n=1)
    ds = build_dataset({"defcon": {"dc-33": _capture(_records("defcon", "us", 2025))}}, prior)
    ids = {r["id"] for r in ds["sessions"]}
    assert "blackhat2024-0" in ids
    assert "defcon2025-0" in ids


def test_failed_adapter_run_never_wipes_its_conference():
    """An adapter that ran but captured nothing ok must not drop committed
    sessions (this wiped all 226 Black Hat sessions in the Nov 2025 dataset)."""
    prior = _records("blackhat", "us", 2024) + _records("blackhat", "us", 2016)
    per_conf = {
        "blackhat": {"us-24": _capture([], status="failed")},
        "defcon": {"dc-34": _capture(_records("defcon", "us", 2026))},
    }
    ds = build_dataset(per_conf, prior)
    ids = {r["id"] for r in ds["sessions"]}
    assert "blackhat2024-0" in ids
    assert "blackhat2016-0" in ids
    assert "defcon2026-0" in ids


def test_recrawled_event_replaces_only_that_event():
    prior = (
        _records("defcon", "us", 2025, n=1)
        + _records("defcon", "us", 2026, n=1)
        + _records("blackhat", "us", 2024, n=1)
    )
    per_conf = {"defcon": {"dc-34": _capture(_records("defcon", "us", 2026, n=3))}}
    ds = build_dataset(per_conf, prior)
    ids = {r["id"] for r in ds["sessions"]}
    assert "defcon2026-0" in ids
    assert sum(1 for r in ds["sessions"] if r["event"]["year"] == 2026) == 3
    assert "defcon2025-0" in ids
    assert "blackhat2024-0" in ids


def test_partial_ccc_crawl_preserves_sibling_conferences_in_same_year():
    prior = [
        {**_records("ccc", "eu", 2024, n=1)[0], "id": "ccc-38c3-0",
         "event": {"region": "eu", "year": 2024, "label": "38C3"}},
        {**_records("ccc", "eu", 2024, n=1)[0], "id": "ccc-gpn22-0",
         "event": {"region": "eu", "year": 2024, "label": "GPN22"}},
    ]
    fresh = [{**_records("ccc", "eu", 2024, n=1)[0], "id": "ccc-38c3-new",
              "event": {"region": "eu", "year": 2024, "label": "38C3"}}]
    ds = build_dataset({"ccc": {"38c3": _capture(fresh)}}, prior)
    ids = {r["id"] for r in ds["sessions"]}
    assert "ccc-38c3-new" in ids
    assert "ccc-38c3-0" not in ids
    assert "ccc-gpn22-0" in ids  # sibling conference in same year survives


def test_prior_sessions_get_conference_backfilled():
    prior = [{"id": "us24-1", "event": {"region": "us", "year": 2024}, "title": "t",
              "files": {"slides": None}}]
    ds = build_dataset({"defcon": {"dc-33": _capture(_records("defcon", "us", 2025))}}, prior)
    old = next(r for r in ds["sessions"] if r["id"] == "us24-1")
    assert old["conference"] == "blackhat"
    assert any(c["id"] == "blackhat" for c in ds["conferences"])


def test_use_cache_run_with_empty_adapters_keeps_everything():
    per_conf = {aid: {} for aid in ("blackhat", "kcon", "x33fcon", "vb")}
    prior = _records("blackhat", "us", 2016, n=2)
    ds = build_dataset(per_conf, prior)
    assert len(ds["sessions"]) == 2


def test_report_handles_hyphenless_cache_keys_and_escapes_pipes():
    per_conf = {
        "ccc": {
            "38c3": _capture(_records("ccc", "eu", 2024), trace=["note with | pipe"]),
        }
    }
    counts: dict[tuple[str, str], int] = {}
    ds = build_dataset(per_conf, capture_counts=counts)
    assert counts[("ccc", "38c3")] == 2
    md, report = build_report(per_conf, ds, capture_counts=counts)
    assert "| ccc | 2 | 1 | 0 | [ccc.md](ccc.md) |" in md
    ccc = next(c for c in report["conferences"] if c["id"] == "ccc")
    ev = next(e for e in ccc["events"] if e["key"] == "38c3")
    assert ev["sessions"] == 2
    assert "|" not in (ev["note"] or "")


def test_report_year_sort_prefers_newest():
    per_conf = {
        "offensivecon": {
            "ocon-2020": _capture(_records("offensivecon", "eu", 2020)),
            "ocon-2025": _capture(_records("offensivecon", "eu", 2025)),
        }
    }
    ds = build_dataset(per_conf)
    _, report = build_report(per_conf, ds)
    events = report["conferences"][0]["events"]
    assert [e["key"] for e in events] == ["ocon-2025", "ocon-2020"]


def test_dataset_and_report_from_fixtures(tmp_path):
    fix = Path(__file__).parent / "fixtures"
    caps = {
        "us-2024": {
            "status": "ok",
            "kind": "json",
            "data": json.loads((fix / "us-24-sessions.json").read_text(encoding="utf-8")),
            "meta": {"url": "https://example/a", "title": "Black Hat USA 2024"},
        },
        "us-2016": {
            "status": "ok",
            "kind": "legacy",
            "html": (fix / "us-16-briefings.html").read_text(encoding="utf-8"),
            "meta": {"url": "https://example/b", "title": "Black Hat USA 2016"},
        },
        "eu-2020": {"status": "failed"},
    }
    counts: dict[tuple[str, str], int] = {}
    ds = build_dataset({"blackhat": caps}, capture_counts=counts)
    ids = [s["id"] for s in ds["sessions"]]
    assert len(ids) == len(set(ids))
    assert {s["event"]["year"] for s in ds["sessions"]} == {2016, 2024}
    assert all(s["conference"] == "blackhat" for s in ds["sessions"])
    assert [c["id"] for c in ds["conferences"]] == ["blackhat"]
    assert ds["conferences"][0]["short_name"] == "BlackHat"
    assert ds["conferences"][0]["url"] == "https://www.blackhat.com/"
    assert "session_ids" not in ds["editions"][0]
    assert ds["sessions"][0]["event"]["year"] == 2024

    out = write_outputs(ds, {"blackhat": caps}, tmp_path, capture_counts=counts)
    assert out["dataset"].exists()
    assert not (tmp_path / "by-conference").exists()
    detail_md = (tmp_path / "report" / "blackhat.md").read_text(encoding="utf-8")
    assert "| us-2024 | ok | json |" in detail_md
    assert "| eu-2020 | failed |" in detail_md
    summary_md = out["report_md"].read_text(encoding="utf-8")
    assert "| blackhat |" in summary_md
    assert "blackhat/eu-2020" in summary_md


def test_slugify_preserves_ascii_and_avoids_cjk_collisions():
    assert slugify("Hello World: 2025!") == "hello-world-2025"
    a = slugify("大模型安全攻防实战")
    b = slugify("内核漏洞挖掘新技术")
    assert a != b
    assert "untitled" not in a and "untitled" not in b


def test_build_records_rejects_rendered_year_mismatch():
    from crawler.dataset import build_records

    cap = {
        "status": "ok",
        "kind": "rendered",
        "region": "eu",
        "year": 2025,
        "html": '<li class="cal_row_content"><div itemprop="summary"><a href="#x">Some 2026 Talk</a></div></li>',
        "meta": {"title": "Black Hat Europe 2026 | Briefings Schedule"},
    }
    assert build_records("eu-2025", cap, conference="blackhat") == []


def test_build_dataset_preserves_prior_relative_urls_and_handles_none_year():
    prior = [
        {
            "id": "demo-rel",
            "conference": "demo",
            "event": {"region": "eu", "year": None, "label": "Demo"},
            "title": "Prior Relative Talk",
            "speakers": [],
            "abstract": "",
            "track": None,
            "files": {"slides": "slides/my talk.pdf", "whitepaper": None, "tool": None},
            "video_url": None,
            "source_url": None,
        },
        {
            "id": "us07-rel",
            "conference": "blackhat",
            "event": {"region": "us", "year": 2007, "label": "US-07"},
            "title": "Old Black Hat Talk",
            "speakers": [],
            "abstract": "",
            "track": None,
            "files": {"slides": "presentations/bh-usa-07/talk.pdf", "whitepaper": None, "tool": None},
            "video_url": None,
            "source_url": None,
        },
    ]
    ds = build_dataset({}, prior_sessions=prior)
    by_id = {s["id"]: s for s in ds["sessions"]}
    assert by_id["demo-rel"]["files"]["slides"] == "slides/my%20talk.pdf"
    assert by_id["us07-rel"]["files"]["slides"] == "https://www.blackhat.com/us-07/presentations/bh-usa-07/talk.pdf"
    assert any(e["conference"] == "demo" and e["year"] == 0 for e in ds["editions"])
