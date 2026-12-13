import json

from crawler.cli import _safe_segment, cmd_crawl, cmd_download
from crawler.confs import BROWSER_CONFS, _REGISTRY, run_editions, save_capture_if_better
from crawler.confs.ccc import parse_conference_events
from crawler.confs.deepsec import parse_pdf_entry
from crawler.confs.kcon import parse_year_page
from crawler.confs.offensivecon import parse_speakers_page
from crawler.confs.pretalx import parse_schedule_json
from crawler.confs.x33fcon import parse_agenda_md
from crawler.net import autoindex_entries, slugify


def test_registry_and_browser_confs_are_consistent():
    assert set(BROWSER_CONFS).issubset(set(_REGISTRY))
    assert "blackhat" in BROWSER_CONFS and "vb" in BROWSER_CONFS


def test_save_capture_if_better_never_clobbers_ok_with_failed(tmp_path):
    ok_cap = {"status": "ok", "kind": "records", "records": [{"id": "1"}]}
    captures = {"ev-1": ok_cap}
    (tmp_path / "ev-1.json").write_text(json.dumps(ok_cap), encoding="utf-8")

    saved = save_capture_if_better(tmp_path, captures, "ev-1", {"status": "failed"})
    assert saved["status"] == "ok"
    assert captures["ev-1"]["status"] == "ok"
    assert json.loads((tmp_path / "ev-1.json").read_text(encoding="utf-8"))["status"] == "ok"

    # Also guard against severe count regression (e.g. 20 talks -> 5 talks)
    rich = {"status": "ok", "kind": "records", "records": [{"id": f"r-{i}"} for i in range(20)]}
    captures2 = {"ev-2": rich}
    (tmp_path / "ev-2.json").write_text(json.dumps(rich), encoding="utf-8")
    degraded = {"status": "ok", "kind": "records", "records": [{"id": "r-0"}]}
    saved2 = save_capture_if_better(tmp_path, captures2, "ev-2", degraded, conf_id="demo")
    assert len(saved2["records"]) == 20

    # Guard against json -> rendered downgrade even when rendered has +1 talk
    json_cap = {
        "status": "ok",
        "kind": "json",
        "region": "us",
        "year": 2024,
        "data": {
            "sessions": {
                "1": {
                    "type": "Briefings",
                    "title": "Real Talk",
                    "speakers": [{"person_id": 1}],
                    "bh_files": {},
                }
            },
            "speakers": {"1": {"first_name": "Alice", "last_name": "Smith"}},
        },
    }
    rendered_cap = {
        "status": "ok",
        "kind": "rendered",
        "region": "us",
        "year": 2024,
        "html": (
            '<li class="cal_row_content"><span itemprop="summary"><a href="#1">Real Talk One</a></span></li>'
            '<li class="cal_row_content"><span itemprop="summary"><a href="#2">Extra Keynote Two</a></span></li>'
        ),
    }
    captures3 = {"us-2024": json_cap}
    (tmp_path / "us-2024.json").write_text(json.dumps(json_cap), encoding="utf-8")
    saved3 = save_capture_if_better(tmp_path, captures3, "us-2024", rendered_cap, conf_id="blackhat")
    assert saved3["kind"] == "json"

    # force=True bypasses regression guard for intentional cache cleanups
    forced = save_capture_if_better(tmp_path, captures2, "ev-2", degraded, conf_id="demo", force=True)
    assert len(forced["records"]) == 1


def test_run_editions_skips_ok_and_skipped_and_respects_limit(tmp_path):
    called = []

    def fetch(y, log):
        called.append(y)
        return {"status": "ok", "kind": "records", "records": [{"id": f"x-{y}"}]}

    ctx = {
        "events": [],
        "limit": 1,
        "refresh": False,
        "use_cache": False,
        "cache_dir": tmp_path,
        "cache_read": {
            "e-2025": {"status": "ok", "kind": "records", "records": []},
            "e-2024": {"status": "skipped", "meta": {}},
        },
    }
    items = [
        ("e-2025", 2025, {"2025"}),
        ("e-2024", 2024, {"2024"}),
        ("e-2023", 2023, {"2023"}),
        ("e-2022", 2022, {"2022"}),
    ]
    out = run_editions(ctx, "demo", items, fetch)
    assert called == [2023]
    assert out["e-2023"]["status"] == "ok"


def test_ccc_disambiguates_lightning_talks_and_infers_camp1999_year():
    events = [
        {"title": "Lightning Talks: Day 1", "slug": "lt-1", "date": None, "persons": ["Alice"]},
        {"title": "Lightning Talks: Day 1", "slug": "lt-2", "date": None, "persons": ["Bob"]},
    ]
    recs = parse_conference_events("camp1999", events)
    assert len(recs) == 2
    assert recs[0]["id"] != recs[1]["id"]
    assert recs[0]["event"]["year"] == 1999


def test_deepsec_parses_year_from_subdir_and_handles_both_naming_eras():
    rec = parse_pdf_entry("Slides/2018/", "Bring_Your_Own_Daemons_Handout.pdf")
    assert rec["event"]["year"] == 2018
    assert rec["speakers"] == []
    assert rec["title"] == "Bring Your Own Daemons Handout"
    assert rec["files"]["slides"] == "https://deepsec.net/docs/Slides/2018/Bring_Your_Own_Daemons_Handout.pdf"

    # 2009/2011-2013 prefixed era: Speaker - Title
    rec_old = parse_pdf_entry("Slides/2012/", "DeepSec_2012_Jane_Doe_-_Kernel_Fun.pdf")
    assert rec_old["speakers"] == [{"name": "Jane Doe", "company": None, "role": None}]
    assert rec_old["title"] == "Kernel Fun"

    # 2014-2024 unprefixed era: Title - Speaker
    rec_new = parse_pdf_entry("Slides/2014/", "Why_Antivirus_Fails_-_Daniel_Sauder.pdf")
    assert rec_new["title"] == "Why Antivirus Fails"
    assert rec_new["speakers"] == [{"name": "Daniel Sauder", "company": None, "role": None}]

    rec_keynote = parse_pdf_entry("Slides/2022/", "Keynote_-_Complexity_killed_the_Cat_-_René_Pfeiffer.pdf")
    assert rec_keynote["title"] == "Keynote - Complexity killed the Cat"
    assert rec_keynote["speakers"] == [{"name": "René Pfeiffer", "company": None, "role": None}]


def test_kcon_filters_schedule_noise_and_preserves_handles_and_nan():
    html = """
    <div class="title">08/24 上午  [ 09:00-12:00 ]</div>
    <div class="title">扫一扫，大会资讯尽在掌握</div>
    <div class="title">ChromePatchGap在亿级用户量IM中的漏洞利用 · 张三</div>
    <div class="title">新一代ChromePatchGap在亿级用户量IM中的漏洞利用 · 李四</div>
    <div class="title">安全之眼：大模型时代下的攻与防 · 祝荣吉（BlBana）</div>
    <div class="title">知道创宇404实验室发布：漏洞研究 · K、NaN</div>
    """
    recs = parse_year_page(html, 2024)
    assert len(recs) == 4
    assert len({r["id"] for r in recs}) == 4
    assert recs[0]["speakers"][0]["name"] == "张三"
    assert recs[2]["title"] == "安全之眼：大模型时代下的攻与防"
    assert recs[2]["speakers"][0]["name"] == "祝荣吉（BlBana）"
    assert [s["name"] for s in recs[3]["speakers"]] == ["K", "NaN"]


def test_offensivecon_splits_multi_speakers_and_disambiguates_keynotes():
    html = """
    <div class="speaker-item">
      <h5>Keynote - KEYNOTE</h5>
      <a href="#">Mark Dowd</a>
    </div>
    <div class="speaker-item">
      <h5>Keynote</h5>
      <a href="#">Shane Huntley</a>
    </div>
    <div class="speaker-item">
      <h5>EntrySign Microcode Patching</h5>
      <a href="#">Alice One, Bob Two, Carol Three and Dave Four, Eve Five, Frank Six</a>
    </div>
    """
    recs = parse_speakers_page(html, 2025, "https://www.offensivecon.org/speakers/2025/")
    assert len(recs) == 3
    assert len({r["id"] for r in recs}) == 3
    entry = next(r for r in recs if "EntrySign" in r["title"])
    assert len(entry["speakers"]) == 6


def test_pretalx_disambiguates_long_titles_and_reads_attachments():
    conf = {"url": "https://event.sec-t.org", "region": "eu", "label": "SEC-T"}
    data = {
        "schedule": {
            "conference": {
                "days": [{
                    "rooms": {
                        "Main": [
                            {
                                "id": 101,
                                "code": "AAA1",
                                "title": "Community Training: TV-B-Gone Turn Off TVs and Learn to Solder (Wednesday)",
                                "persons": [{"public_name": "Mitch Altman"}],
                                "track": {"en": "Workshop"},
                                "attachments": [{"url": "https://example.org/slides.pdf"}],
                            },
                            {
                                "id": 102,
                                "code": "BBB2",
                                "title": "Community Training: TV-B-Gone Turn Off TVs and Learn to Solder (Friday)",
                                "persons": [{"public_name": "Mitch Altman"}],
                                "track": "Workshop",
                            },
                        ]
                    }
                }]
            }
        }
    }
    recs = parse_schedule_json("sec-t", conf, "sec-t-2026", 2026, data)
    assert len(recs) == 2
    assert recs[0]["id"] != recs[1]["id"]
    assert recs[0]["files"]["slides"] == "https://example.org/slides.pdf"
    assert recs[0]["track"] == "Workshop"


def test_x33fcon_ignores_venue_bold_links_and_encodes_slides_url():
    md = """
| Place | **[Pomeranian Science and Technology Park](http://ppnt.pl/en)** | Gdynia |
| 10:00 | **Alice & Bob** | [DLL Proxying](s/1.md) | [slides](/slides//DLL proxying.pdf) |
| 12:00 | **Host** | [Coffee Break](s/2.md) | |
"""
    recs = parse_agenda_md(md, 2025)
    assert len(recs) == 1
    assert recs[0]["title"] == "DLL Proxying"
    assert [s["name"] for s in recs[0]["speakers"]] == ["Alice", "Bob"]
    assert recs[0]["files"]["slides"] == "https://x33fcon.com/slides/DLL%20proxying.pdf"


def test_autoindex_keeps_http_prefixed_files_and_skips_parent_dir(monkeypatch):
    html = (
        '<a href="../">Parent Directory</a>'
        '<a href="http-smuggling.pdf">http-smuggling.pdf</a>'
        '<a href="https://external.example/x.pdf">ext</a>'
        '<a href="/abs/">abs</a>'
    )
    monkeypatch.setattr("crawler.net.curl_get_retry", lambda url, timeout=60: (200, html))
    entries = autoindex_entries("https://example.org/docs")
    assert entries == ["http-smuggling.pdf"]


def test_slugify_handles_long_titles_and_trailing_hyphens():
    a = slugify("A" * 55 + " part one")
    b = slugify("A" * 55 + " part two")
    assert a != b
    assert not a.endswith("-") and len(a) <= 60


def test_cli_safe_segment_and_corrupt_dataset_guard(tmp_path):
    assert _safe_segment("US-24") == "US-24"
    assert _safe_segment("Taking on the Dark Fleet... in Cyberspace!.pdf") == "Taking on the Dark Fleet... in Cyberspace!.pdf"
    assert _safe_segment("..") == ""
    assert _safe_segment("../etc/passwd") == ""

    bad_ds = tmp_path / "dataset.json"
    bad_ds.write_text("{corrupt", encoding="utf-8")

    class Args:
        cache_dir = str(tmp_path / "cache")
        confs = ["kcon"]
        events = []
        limit = 0
        refresh = False
        use_cache = True
        out = str(tmp_path)

    assert cmd_crawl(Args()) == 1

    class BadTypeArgs:
        types = "invalid_type"
        dataset = str(bad_ds)
        event = None
        dest = str(tmp_path / "save")

    assert cmd_download(BadTypeArgs()) == 1

    class CorruptDsArgs:
        types = "slides"
        dataset = str(bad_ds)
        event = None
        dest = str(tmp_path / "save")

    assert cmd_download(CorruptDsArgs()) == 1
