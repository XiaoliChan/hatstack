from crawler.confs.usenix import parse_people


def test_parse_people_filters_institutions_multilingual():
    speakers = parse_people(
        "Vincent Diemunsch, ANSSI, Université de Lorraine, CNRS, Inria, LORIA, Lucca Hirschi; Steve Kremer, LORIA"
    )
    names = [s["name"] for s in speakers]
    assert names == ["Vincent Diemunsch", "Lucca Hirschi", "Steve Kremer"]
    assert all("CNRS" not in (s["name"] + str(s["company"])) for s in speakers)


def test_parse_people_names_share_affiliation():
    speakers = parse_people("Cassidy Gibson and Daniel Olszewski, University of Florida")
    assert [s["name"] for s in speakers] == ["Cassidy Gibson", "Daniel Olszewski"]
    assert all(s["company"] == "University of Florida" for s in speakers)


def test_parse_people_drops_institution_only_block():
    speakers = parse_people("Ludwig Maximilians Universität, University of the Bundeswehr Munich")
    assert speakers == []


def test_parse_people_german_center_school_orgs():
    speakers = parse_people(
        "Jane Doe, CISPA Helmholtz Center for Information Security; John Roe, King's College London"
    )
    assert [s["name"] for s in speakers] == ["Jane Doe", "John Roe"]


def test_parse_people_short_acronyms_and_trailing_country():
    speakers = parse_people(
        "Cassidy Gibson and Daniel Olszewski, University of Florida; Alice Lee, MIT; Bob Kim, KAIST, South Korea"
    )
    assert [s["name"] for s in speakers] == ["Cassidy Gibson", "Daniel Olszewski", "Alice Lee", "Bob Kim"]
    assert speakers[2]["company"] == "MIT"
    assert "KAIST" in speakers[3]["company"]
