import json
from pathlib import Path

import pytest

from crawler.parse import parse_event_json, parse_legacy_html, parse_rendered_schedule

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def us24_records():
    data = json.loads((FIX / "us-24-sessions.json").read_text(encoding="utf-8"))
    return parse_event_json({"region": "us", "year": 2024}, data)


def test_json_event_basic_counts(us24_records):
    assert len(us24_records) > 80
    # breakfast/registration noise dropped (no speakers, no files)
    assert not any(r["title"].startswith("Briefings Breakfast") for r in us24_records)


def test_json_event_record_shape(us24_records):
    r = next(x for x in us24_records if "Arbitrary Data Manipulation" in x["title"])
    assert r["files"]["slides"].startswith("https://i.blackhat.com/")
    assert r["id"].startswith("us24-")
    assert r["event"] == {"region": "us", "year": 2024, "label": "US-24"}
    assert r["abstract"]  # html stripped to text
    assert "<" not in r["abstract"]


def test_json_event_speaker_join(us24_records):
    rec = next(r for r in us24_records if any(s["name"] == "Jen Easterly" for s in r["speakers"]))
    e = next(s for s in rec["speakers"] if s["name"] == "Jen Easterly")
    assert e["company"] and "CISA" in e["company"]


def test_json_event_files_variants(us24_records):
    # every record has at least a speaker or a file
    assert all(r["speakers"] or any(r["files"].values()) for r in us24_records)
    # no empty-string URLs leak through
    assert all(v for r in us24_records for v in r["files"].values() if v is not None)


def test_legacy_us16_blocks():
    html = (FIX / "us-16-briefings.html").read_text(encoding="utf-8")
    records = parse_legacy_html({"region": "us", "year": 2016}, html)
    assert len(records) > 80
    r = next(x for x in records if "BadTunnel" in x["title"])
    assert r["title"].startswith("BadTunnel")
    assert r["files"]["slides"] and r["files"]["slides"].endswith(
        "us-16-Yu-BadTunnel-How-Do-I-Get-Big-Brother-Power.pdf"
    )
    assert r["files"]["whitepaper"] and "-wp.pdf" in r["files"]["whitepaper"]
    assert "Microsoft" in r["abstract"] or len(r["abstract"]) > 80
    assert r["event"]["label"] == "US-16"


def test_legacy_flat_fallback():
    html = """
    <html><body>
      <b>Track: Reverse Engineering</b>
      <a href="../docs/us-09/materials/us-09-Someone-Example-Talk-Slides.pdf">slides</a>
      <a href="../docs/us-09/materials/us-09-Someone-Example-Talk-Whitepaper.pdf">paper</a>
    </body></html>
    """
    records = parse_legacy_html(
        {"region": "us", "year": 2009, "source_url": "https://www.blackhat.com/us-09/archives.html"},
        html,
    )
    assert len(records) == 1
    assert records[0]["title"] == "Example Talk"
    assert records[0]["files"]["slides"] == "https://www.blackhat.com/docs/us-09/materials/us-09-Someone-Example-Talk-Slides.pdf"
    assert records[0]["files"]["whitepaper"] == "https://www.blackhat.com/docs/us-09/materials/us-09-Someone-Example-Talk-Whitepaper.pdf"


def test_legacy_us16_extracts_sibling_presented_by_speakers():
    html = (FIX / "us-16-briefings.html").read_text(encoding="utf-8")
    records = parse_legacy_html({"region": "us", "year": 2016}, html)
    with_spk = [r for r in records if r["speakers"]]
    assert len(with_spk) > 90


def test_legacy_2008_box_speakers_and_track():
    html = """<html><body>
    <div class="evenbox_panel">
      <h2>A Fox in the Hen House (UPnP IGD)</h2>
      <h3>Jonathan Squire, Acme Security</h3>
      <h4>Track: Turbo Talks</h4>
      <a href="../../presentations/bh-usa-08/Squire/BH_US_08_Squire_UPnP.pdf">pdf</a>
    </div></body></html>"""
    recs = parse_legacy_html(
        {"region": "us", "year": 2008, "source_url": "https://www.blackhat.com/html/bh-usa-08/bh-usa-08-archive.html"},
        html,
    )
    assert len(recs) == 1
    assert recs[0]["title"] == "A Fox in the Hen House (UPnP IGD)"
    assert recs[0]["speakers"] == [{"name": "Jonathan Squire", "company": "Acme Security", "role": None}]
    assert recs[0]["track"] == "Turbo Talks"


def test_rendered_schedule_extracts_preformers_typo_and_modal_company():
    html = """<html><body><ul id="cal_content_Day">
    <li class="cal_row_content">
      <div class="session-title" itemprop="summary">
        <a data-id="123" href="#demo-123">Fuzzing Windows RDP</a>
      </div>
      <div class="session-speakers" itemprop="preformers">
        <strong>Speaker: </strong><a class="speaker_link" href="speakers.html#a">Alice Lee</a>
      </div>
    </li></ul>
    <div id="harvested_details">
      <div id="cal_detail_123">
        <div id="session-description-speaker-list">
          <span class="nospace session-speaker">
            <a class="speaker_link">Alice Lee</a>
            <span class="session-speaker-title">Principal Researcher, Acme Labs</span>
          </span>
        </div>
        <div class="session-detail">Detailed abstract text here.</div>
      </div>
    </div></body></html>"""
    recs = parse_rendered_schedule({"region": "us", "year": 2024}, html)
    assert len(recs) == 1
    assert recs[0]["speakers"] == [{"name": "Alice Lee", "company": "Acme Labs", "role": "Principal Researcher"}]


def test_rendered_schedule_keeps_real_talks_extracts_tools_and_preserves_corp_suffixes():
    html = """<html><body><ul id="cal_content_Day">
    <li class="cal_row_content">
      <div itemprop="summary"><a data-id="1" href="#pool-1">The Pool Party You Will Never Forget</a></div>
      <div class="session-speakers" itemprop="preformers"><a class="speaker_link">Alon Leviev</a></div>
    </li>
    <li class="cal_row_content">
      <div itemprop="summary"><a data-id="2" href="#break-2">Afternoon Refreshment Break</a></div>
    </li>
    </ul>
    <div id="harvested_details">
      <div id="cal_detail_1">
        <span class="session-speaker">
          <a class="speaker_link">Alon Leviev</a>
          <span class="session-speaker-title">Senior Security Researcher, Huawei Technologies Co., Ltd.</span>
        </span>
        <a href="https://i.blackhat.com/eu-23/slides.pdf">Download Presentation</a>
        <a href="https://i.blackhat.com/eu-23/paper.pdf">Download Whitepaper</a>
        <a href="github.com/SafeBreach-Labs/PoolParty">Download Tool</a>
      </div>
    </div></body></html>"""
    recs = parse_rendered_schedule({"region": "eu", "year": 2023}, html)
    assert len(recs) == 1
    assert recs[0]["title"] == "The Pool Party You Will Never Forget"
    assert recs[0]["speakers"] == [{
        "name": "Alon Leviev",
        "company": "Huawei Technologies Co., Ltd.",
        "role": "Senior Security Researcher",
    }]
    assert recs[0]["files"]["slides"] == "https://i.blackhat.com/eu-23/slides.pdf"
    assert recs[0]["files"]["whitepaper"] == "https://i.blackhat.com/eu-23/paper.pdf"
    assert recs[0]["files"]["tool"] == "https://github.com/SafeBreach-Labs/PoolParty"


def test_legacy_wp_priority_section_boundary_plus_speakers_and_h3_cospeakers():
    html = """<html><body>
      <h2>Briefings</h2>
      <div class="talk">
        <h2>Attacking Firmware Interfaces in 2017</h2>
        <a href="https://i.blackhat.com/us-17/talk.pdf"><img title="Presentation"/></a>
        <a href="https://i.blackhat.com/us-17/talk-wp.pdf"><img title="Presentation"/></a>
        <h3>Presented By</h3>
        <div>Elie Bursztein + Ivan\tFontarensky + Matthieu Martin</div>
      </div>
      <div class="talk">
        <h2>Heap Feng Shui in 2008</h2>
        <h3>Alexander Sotirov, Mark Dowd</h3>
        <a href="https://i.blackhat.com/us-08/heap.pdf">Slides</a>
      </div>
    </body></html>"""
    recs = parse_legacy_html({"region": "us", "year": 2017}, html)
    assert [r["title"] for r in recs] == [
        "Attacking Firmware Interfaces in 2017",
        "Heap Feng Shui in 2008",
    ]
    assert recs[0]["files"]["slides"] == "https://i.blackhat.com/us-17/talk.pdf"
    assert recs[0]["files"]["whitepaper"] == "https://i.blackhat.com/us-17/talk-wp.pdf"
    assert [s["name"] for s in recs[0]["speakers"]] == [
        "Elie Bursztein", "Ivan Fontarensky", "Matthieu Martin"
    ]
    assert [s["name"] for s in recs[1]["speakers"]] == ["Alexander Sotirov", "Mark Dowd"]
    assert all(s["company"] is None for s in recs[1]["speakers"])
