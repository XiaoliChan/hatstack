from crawler.events import (
    fallback_events,
    merge_candidates,
    normalize_region,
    parse_inventory,
    url_candidates,
)


def test_normalize_region():
    assert normalize_region("usa") == "us"
    assert normalize_region("europe") == "eu"
    assert normalize_region("europa") == "eu"
    assert normalize_region("japan") == "asia"
    assert normalize_region("sector") is None


def test_parse_inventory_patterns():
    html = """
    <a href="../archive/usa/2025/briefings/schedule/index.html">US 2025</a>
    <a href="/archive/europe/2023/briefings/schedule/index.html">EU 2023</a>
    <a href="/us-18/briefings/schedule/">US 18</a>
    <a href="/us-16/briefings.html">US 16</a>
    <a href="/asia-15/archives.html">Asia 15</a>
    <a href="/bh-usa-97/">USA 97</a>
    <a href="/archive/europe/2010/">EU 2010</a>
    <a href="/archive/sector/2024/briefings/schedule/index.html">skip me</a>
    <a href="https://evil.example/us-25/briefings/schedule/index.html">ignore external</a>
    <a href="../us-27/briefings/schedule/index.html">US 27</a>
    <a href="https://www.blackhat.com/us-26/briefings/schedule/index.html">US 26</a>
    """
    inv = parse_inventory(html)
    assert "https://www.blackhat.com/archive/usa/2025/briefings/schedule/index.html" in inv["us-2025"]["urls"]
    assert inv["us-2025"]["kinds"][inv["us-2025"]["urls"][0]] == "json"
    assert "eu-2023" in inv
    assert "us-2018" in inv
    assert "us-2027" in inv
    assert all("evil.example" not in u for ev in inv.values() for u in ev["urls"])
    assert "us-2016" in inv and all(k == "legacy" for k in inv["us-2016"]["kinds"].values())
    assert "asia-2015" in inv
    assert "us-1997" in inv
    assert "eu-2010" in inv
    assert not any(k.startswith("sector") for k in inv)
    both = parse_inventory('<a href="/us-16/briefings.html">a</a>'
                           '<a href="/us-16/briefings/schedule/">b</a>')
    assert both["us-2016"]["urls"][0].endswith("schedule/")


def test_url_candidates_order():
    assert url_candidates("us", 2024)[0].endswith("/us-24/briefings/schedule/index.html")
    assert url_candidates("us", 2018)[0].endswith("/us-18/briefings/schedule/index.html")
    assert url_candidates("asia", 2015)[0].endswith("/asia-15/briefings.html")
    assert url_candidates("eu", 2020)[0].endswith("/eu-20/briefings/schedule/index.html")
    assert url_candidates("eu", 2020)[1] == (
        "https://www.blackhat.com/archive/europe/2020/briefings/schedule/index.html"
    )


def test_merge_candidates_adds_microsites_to_archive_only_events():
    inv = parse_inventory(
        '<a href="../archive/asia/2026/briefings/schedule/">asia 26</a>'
    )
    ev = inv["asia-2026"]
    assert ev["urls"] == ["https://www.blackhat.com/archive/asia/2026/briefings/schedule/"]
    merged = merge_candidates(inv)["asia-2026"]
    assert merged["urls"][0] == (
        "https://www.blackhat.com/asia-26/briefings/schedule/index.html"
    )
    assert "https://www.blackhat.com/archive/asia/2026/briefings/schedule/" in merged["urls"]


def test_fallback_events_coverage_and_two_digit_asia_paths():
    ev = fallback_events()
    assert "us-2024" in ev and "eu-2013" in ev and "asia-2016" in ev
    assert "us-1997" in ev and "eu-2005" in ev and "asia-2006" in ev
    assert ev["asia-2000"]["urls"] == ["https://www.blackhat.com/bh-asia-00/"]
    assert ev["asia-2006"]["urls"] == ["https://www.blackhat.com/bh-japan-06/"]
    assert all(e["urls"] for e in ev.values())
