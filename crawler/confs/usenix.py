"""USENIX Security adapter — usenix.org technical-sessions listings.

The listing page embeds every paper as article.node-paper with h2 title link
and a people line ("Name and Name, Affiliation; ...").
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from crawler.confs import run_editions
from crawler.net import curl_get_retry, slugify

ID = "usenix"
NAME = "USENIX Security"
SHORT_NAME = "USENIX"
DESCRIPTION = "USENIX Security Symposium - top-tier academic security research, since 1994."
URL = "https://www.usenix.org/conference/byname/153"
BASE = "https://www.usenix.org"
YEARS = list(range(datetime.now(timezone.utc).year, 2016, -1))

# Case-sensitive institutional acronyms (avoids matching real speaker names
# like "Harshini Sri Ramulu", "Kit Murdock", or "Tu Le").
_ORG_ACRONYM_RE = re.compile(
    r"\b(?:KIT|SRI|UC|UCLA|UCSD|UCSB|UCI|NYU|MIT|CMU|ETH|EPFL|IBM|CNRS|INRIA|LORIA"
    r"|LIMOS|ANSSI|CEA|INP|ISEP|KAIST|CISPA|RWTH|NIST|NSA|DARPA|TU\s+[A-Z]\w*|KU\s+[A-Z]\w*)\b"
)

# Case-insensitive full institutional/location markers (no short person-name collisions).
_ORG_HINT_RE = re.compile(
    r"(?i)\d|universit|institut|laborator|center|centre|college|school|academy|akademie"
    r"|ministry|department|faculty|research|group|systems|security|technologies|technion"
    r"|\b(?:georgia|virginia|cornell|cal|texas)\s*tech\b"
    r"|\b(?:labs?|inc|corp|ltd|llc|gmbh|univ|inria|mines|google|meta|microsoft|amazon"
    r"|apple|cloudflare|cisco|intel|nvidia|huawei|baidu|tencent|alibaba|ant\s+group|bytedance"
    r"|berkeley|stanford|purdue|princeton|cornell|harvard|oxford|cambridge|tsinghua|peking"
    r"|zhejiang|fudan|caltech|irvine|san\s+diego|riverside|santa\s+barbara"
    r"|imec(?:-[a-z]+)?|distrinet|beijing|shanghai|shenzhen|munich|zurich"
    r"|china|usa|uk|germany|france|switzerland|japan|korea|singapore|canada|australia"
    r"|netherlands|italy|spain|sweden|austria|belgium|poland|india|taiwan"
    r"|independent\s+researcher)\b"
)


def _is_affiliation(seg: str, allow_acronym: bool) -> bool:
    if _ORG_HINT_RE.search(seg) or _ORG_ACRONYM_RE.search(seg):
        return True
    if allow_acronym and re.fullmatch(r"[A-Z]{2,8}(?:\s+[A-Z]{2,8})?", seg):
        return True
    return False


def parse_people(text: str) -> list[dict]:
    """"Cassidy Gibson and Daniel Olszewski, University of Florida; Name, MIT"
    -> [{name, company}, ...]. Splits 'and' before affiliation checks when a
    trailing author follows an org inside the same ';' block."""
    speakers = []
    for block in re.split(r"[;·]", text):
        block = block.strip(" ,;")
        if not block:
            continue
        segments = [s.strip() for s in block.split(",") if s.strip()]
        names: list[str] = []
        affil = None
        for idx, seg in enumerate(segments):
            if _is_affiliation(seg, allow_acronym=idx > 0 or len(segments) > 1):
                # Handle "France and Marie Martin" where an author trails a country/org via 'and'
                and_parts = re.split(r"\s+and\s+", seg)
                if len(and_parts) > 1 and not _is_affiliation(and_parts[-1], allow_acronym=False):
                    lead = " and ".join(and_parts[:-1]).strip()
                    if affil is None and lead:
                        affil = lead
                    tail_name = and_parts[-1].strip(" .")
                    if 2 <= len(tail_name) < 60:
                        names.append(tail_name)
                elif affil is None:
                    affil = seg
                continue
            for name in re.split(r"\s+and\s+", seg):
                name = re.sub(r"^and\s+", "", name.strip(" ."))
                if 2 <= len(name) < 60:
                    names.append(name)
        for name in names:
            speakers.append({"name": name, "company": affil, "role": None})
    return speakers[:8]


def collect_year(year: int, log=None) -> dict:
    say = log or (lambda s: None)
    url = f"{BASE}/conference/usenixsecurity{str(year)[2:]}/technical-sessions"
    code, html = curl_get_retry(url, timeout=60, attempts=3, backoff=10.0, delay=1.5)
    if code == 404:
        return {"status": "skipped", "meta": {"trace": [f"no page for {year}"]}}
    if code != 200 or not html:
        return {"status": "failed", "meta": {"trace": [f"HTTP {code} for {year}"]}}

    soup = BeautifulSoup(html, "lxml")
    records = []
    seen: set[str] = set()
    for art in soup.select("article.node-paper"):
        h2 = art.find("h2")
        if not h2:
            continue
        a = h2.find("a")
        if not a:
            continue
        title = a.get_text(" ", strip=True)
        href = (a.get("href") or "").strip()
        if not title or title.lower() in seen:
            continue
        seen.add(title.lower())
        people = art.find(class_="field-name-field-paper-people-text")
        speakers = parse_people(people.get_text(" ", strip=True)) if people else []
        records.append(
            {
                "id": f"ux{str(year)[2:]}-{slugify(title)}",
                "event": {"region": "us", "year": year, "label": f"USENIX {str(year)[2:]}"},
                "title": title,
                "speakers": speakers,
                "abstract": "",
                "track": None,
                "files": {"slides": None, "whitepaper": None, "tool": None},
                "video_url": None,
                "source_url": urljoin(url, href) if href else url,
            }
        )
    say(f"{year}: {len(records)} papers")
    if not records:
        return {"status": "failed", "meta": {"trace": [f"{year}: no papers parsed"]}}
    return {
        "status": "ok",
        "kind": "records",
        "records": records,
        "meta": {"source": BASE, "url": url, "title": f"USENIX Security {year}", "trace": []},
    }


def collect(ctx: dict) -> dict[str, dict]:
    items = [(f"usenix-{y}", y, {str(y)}) for y in YEARS]
    return run_editions(ctx, ID, items, lambda y, log: collect_year(y, log=log), ok_label="papers")
