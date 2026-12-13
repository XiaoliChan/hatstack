from crawler.confs.defcon import _match_video, clean_title, parse_filename
from crawler.dataset import build_records


def test_parse_presentations_format():
    r = parse_filename(
        "DEF CON 32 - Aaron Grattafiori Ivan Evtimov - Taming the Beast - Inside the Llama 3 Red Team Process.pdf",
        32,
    )
    assert r["title"] == "Taming the Beast - Inside the Llama 3 Red Team Process"
    assert "Grattafiori" in r["speakers_text"]
    assert r["track"] is None


def test_parse_village_format_and_typo():
    r = parse_filename(
        "DEF CON 32 - Adversary Vilage - Mauro Eldritch & Cybelle Oliveira - MFT - Malicious Fungible Tokens.pdf",
        32,
    )
    assert r["track"] == "Adversary Village"
    assert r["title"] == "MFT - Malicious Fungible Tokens"
    assert "Eldritch" in r["speakers_text"]


def test_parse_single_segment():
    r = parse_filename("DEF CON 12 - Something Weird and Wonderful.pdf", 12)
    assert r["title"] == "Something Weird and Wonderful"
    assert r["speakers_text"] == ""


def test_parse_ignores_non_pdf():
    assert parse_filename("DEF CON 32 - Aapo Oksman - demo.mp4", 32) is None


def test_clean_title_strips_media_server_marker():
    assert (
        clean_title("8 Out of 10 Banks in Belgium HATE This One Weird eID RCE - MEDIA SERVER Belgi")
        == "8 Out of 10 Banks in Belgium HATE This One Weird eID RCE"
    )


def test_clean_title_strips_version_markers_and_dup_suffix():
    assert clean_title("Bird Hunting Season The Final Flight - PDF v1") == "Bird Hunting Season The Final Flight"
    assert clean_title("Beyond the Ceremony The 2026 Passkey Attack Surface - v2") == "Beyond the Ceremony The 2026 Passkey Attack Surface"
    assert clean_title("Compounding Interest Exploiting the ATM Supply Chain - Burch (2)") == "Compounding Interest Exploiting the ATM Supply Chain - Burch"
    assert clean_title("A Plain Title") == "A Plain Title"


def test_parse_filename_dedupes_versioned_files_to_same_slug():
    a = parse_filename("DEF CON 34 - Jon Gaines - Bird Hunting Season The Final Flight - PDF v1.pdf", 34)
    b = parse_filename("DEF CON 34 - Jon Gaines - Bird Hunting Season The Final Flight - v1.pdf", 34)
    assert a["title"] == b["title"]


def test_video_match():
    talk = {"title": "MFT - Malicious Fungible Tokens", "track": "Adversary Village"}
    vids = [
        {"track": "Adversary Village",
         "title": "MFT - Malicious Fungible Tokens - Mauro Eldritch", "url": "u1"},
        {"track": None, "title": "MFT - Malicious Fungible Tokens", "url": "u2"},
    ]
    assert _match_video(vids, talk) == "u1"
    assert _match_video(vids, {"title": "Nope", "track": None}) is None


def test_match_video_ignores_track_spelling_case():
    talk = {"title": "Of Stochastic Parrots", "track": "Crypto & Privacy Village"}
    vids = [{"track": "crypto & privacy village", "title": "Of Stochastic Parrots", "url": "v1"}]
    assert _match_video(vids, talk) == "v1"


def test_match_video_no_cross_track_match():
    talk = {"title": "Same Title", "track": "BioHacking Village"}
    vids = [{"track": "Car Hacking Village", "title": "Same Title", "url": "v1"}]
    assert _match_video(vids, talk) is None


def test_match_video_ignores_short_or_empty_titles():
    vids = [{"track": None, "title": "Exploiting Firefox Everywhere", "url": "v1"}]
    assert _match_video(vids, {"title": "", "track": None}) is None
    assert _match_video(vids, {"title": "FX", "track": None}) is None


def test_records_kind_injects_conference():
    cap = {
        "status": "ok",
        "kind": "records",
        "records": [
            {
                "id": "dc32-x",
                "event": {"region": "us", "year": 2024, "label": "DC 32"},
                "title": "T",
                "speakers": [],
                "abstract": "",
                "track": None,
                "files": {"slides": None, "whitepaper": None, "tool": None},
                "video_url": None,
                "source_url": None,
            }
        ],
        "meta": {},
    }
    out = build_records("dc-32", cap, conference="defcon")
    assert out[0]["conference"] == "defcon"
    assert "conference" not in cap["records"][0]  # no in-place mutation


def test_parse_dc34_village_reversed_order_and_handles():
    v = parse_filename(
        "DEF CON 34 - Aerospace Village - Hacking Airplanes at the NTSB - David Case and Jonathan Xue.pdf",
        34,
    )
    assert v["track"] == "Aerospace Village"
    assert v["title"] == "Hacking Airplanes at the NTSB"
    assert v["speakers_text"] == "David Case and Jonathan Xue"

    h = parse_filename(
        "DEF CON 33 - Richard Hyunho Im (@richeeta) & Denis Smajlović - Browser Sandbox Escapes.pdf",
        33,
    )
    assert h["title"] == "Browser Sandbox Escapes"
    assert "(@richeeta)" in h["speakers_text"]

    m = parse_filename(
        "DEF CON 34 - Daniel Justice, Jae Sung Kim, La Alsulaim, Shreya G Savadatti - Hardware Fault Injection.pdf",
        34,
    )
    assert m["title"] == "Hardware Fault Injection"
    assert "Daniel Justice" in m["speakers_text"]
