"""Pure parsers: blackhat.com sessions.json -> records; legacy HTML -> records.

No network, no Playwright. Everything here is unit-testable against fixtures.
"""
from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .net import slugify

REGION_LABEL = {"us": "US", "eu": "EU", "asia": "Asia"}


def event_label(region: str, year: int) -> str:
    return f"{REGION_LABEL[region]}-{str(year)[2:]}"


def strip_html(text) -> str:
    if not text:
        return ""
    return BeautifulSoup(str(text), "lxml").get_text(" ", strip=True)


def _event_base_url(event: dict) -> str:
    src = event.get("source_url")
    if src and str(src).lower().startswith(("http://", "https://")):
        return str(src)
    return f"https://www.blackhat.com/{event['region']}-{str(event['year'])[2:]}/briefings.html"


def _norm_file_url(url, base_url: str | None = None) -> str | None:
    if not url:
        return None
    url = str(url).strip()
    if not url or url.startswith("#") or url.lower() in ("n/a", "tbd"):
        return None
    if base_url and not re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I):
        url = urljoin(base_url, url)
    if not url.lower().startswith(("http://", "https://")):
        return None
    if url.startswith("http://i.blackhat.com"):
        url = "https://i.blackhat.com" + url[len("http://i.blackhat.com"):]
    return url.replace(" ", "%20")


def _extract_files(bh_files, base_url: str | None = None) -> dict:
    """bh_files is {} / [] / {slides:{label,url}, whitepaper:{...}, source_code:{...}}."""
    files = {"slides": None, "whitepaper": None, "tool": None}
    if not isinstance(bh_files, dict):
        return files
    mapping = {"slides": "slides", "whitepaper": "whitepaper", "source_code": "tool"}
    for key, out in mapping.items():
        entry = bh_files.get(key)
        if isinstance(entry, dict):
            files[out] = _norm_file_url(entry.get("url"), base_url)
    return files


def _join_speakers(session_speakers, speakers_db: dict) -> list[dict]:
    # normalize keys to strings: JSON round-trips dict keys as str, sessions
    # reference person_id as int
    db = {str(k): v for k, v in (speakers_db or {}).items() if isinstance(v, dict)}
    out = []
    for s in session_speakers or []:
        if not isinstance(s, dict) or s.get("person_id") is None:
            continue
        info = db.get(str(s.get("person_id")), {})
        name = " ".join(
            x for x in (strip_html(info.get("first_name")), strip_html(info.get("last_name"))) if x
        )
        if not name:
            continue
        out.append(
            {
                "name": name,
                "company": strip_html(info.get("company")) or None,
                "role": strip_html(info.get("role")) or strip_html(s.get("role")) or None,
            }
        )
    return out


def parse_event_json(event: dict, data: dict) -> list[dict]:
    """event: {'region','year'}; data: parsed sessions.json (dict with sessions+speakers)."""
    label = event_label(event["region"], event["year"])
    speakers_db = data.get("speakers") or {}
    if isinstance(speakers_db, list):
        speakers_db = {s.get("person_id"): s for s in speakers_db if isinstance(s, dict)}
    sessions = data.get("sessions") or {}
    if isinstance(sessions, list):
        sessions = {s.get("id"): s for s in sessions if isinstance(s, dict)}

    base_url = _event_base_url(event)
    records = []
    for sid, s in sessions.items():
        if not isinstance(s, dict):
            continue
        if str(s.get("type", "")).lower() not in ("briefings", "briefing"):
            continue
        if str(s.get("cancelled") or "0") not in ("0", "", "None"):
            continue
        files = _extract_files(s.get("bh_files"), base_url)
        speakers = _join_speakers(s.get("speakers"), speakers_db)
        if not any(files.values()) and not speakers:
            continue  # breakfast / registration / lounge noise
        abstract = strip_html(s.get("description")) or strip_html(s.get("marketing_description"))
        records.append(
            {
                "id": f"{label.lower().replace('-', '')}-{sid}",
                "event": {"region": event["region"], "year": event["year"], "label": label},
                "title": strip_html(s.get("title")) or f"(untitled {sid})",
                "speakers": speakers,
                "abstract": abstract,
                "track": strip_html(s.get("track_1")) or None,
                "files": files,
                "video_url": None,
                "source_url": event.get("source_url"),
            }
        )
    return records


_FILENAME_TITLE_RE = re.compile(r"^[a-z]{2}-\d{2}-(.+)$")


def _title_from_filename(url: str) -> str:
    name = url.rsplit("/", 1)[-1]
    name = re.sub(r"\.pdf$", "", name, flags=re.I)
    m = _FILENAME_TITLE_RE.match(name)
    if m:
        name = m.group(1)
    # first token before the title usually is the author surname; drop one token
    parts = name.split("-")
    if len(parts) > 1:
        parts = parts[1:]
    text = " ".join(parts)
    return re.sub(r"\s+", " ", text).strip(" .-")


def _classify_legacy_anchor(a) -> str | None:
    """'slides' | 'whitepaper' | None for a legacy PDF anchor."""
    raw = (a.get("href") or "").strip()
    path = raw.split("?", 1)[0].split("#", 1)[0].lower()
    if not path.endswith(".pdf"):
        return None
    img = a.find("img")
    title = (img.get("title") or "").lower() if img else ""
    fname = path.rsplit("/", 1)[-1]
    # Check explicit whitepaper markers (filename or img title) BEFORE
    # img title "presentation", because BH 2017 reused <img title="Presentation">
    # on all 66 -wp.pdf whitepaper anchors.
    if (
        "white" in title
        or "-wp" in fname
        or "whitepaper" in fname
        or "white_paper" in fname
        or "whitepap" in fname
    ):
        return "whitepaper"
    if "presentation" in title or "slide" in title:
        return "slides"
    return "slides"


_NON_TALK_PDF_RE = re.compile(
    r"(?:/(?:regforms|marketing|images)/|sponsor|brochure|prospectus|sample[-_ ]?submission|how[-_ ]?to[-_ ]?contact)",
    re.I,
)
_LEGACY_SECTION_TITLES = frozenset({
    "briefings", "workshops", "turbo talks", "keynotes", "archives", "trainings", "arsenal",
})
_H3_ORG_HINT_RE = re.compile(
    r"(?i)\b(?:inc|llc|ltd|corp|gmbh|labs?|security|research|systems|technologies|tech|solutions"
    r"|group|consulting|consultant|director|engineer|architect|analyst|manager|founder|chief|lead"
    r"|president|partner|professor|student|university|institute|college|independent|microsoft"
    r"|google|cisco|ibm|intel|mozilla|symantec|mcafee|kaspersky|verisign|ioactive|matasano"
    r"|leviathan|isec|black\s*hat|cto|ceo|cso|ciso|vp)\b"
)


def _split_speaker_names(text: str) -> list[dict]:
    """Parse comma/semicolon/'and'/'&'/'+'-separated speaker names from legacy blocks."""
    cleaned = re.sub(r"^\s*presented\s+by\s*:?\s*", "", text or "", flags=re.I)
    speakers = []
    seen: set[str] = set()
    for chunk in re.split(r"[,;\n]+|\s+and\s+|\s*&\s*|\s*\+\s*", cleaned, flags=re.I):
        name = re.sub(r"\s+", " ", chunk).strip(" .-–:|")
        if (
            2 < len(name) < 60
            and not any(d in name.lower() for d in ("http", "@", "www", "presented by", "black hat"))
            and name.lower() not in seen
        ):
            seen.add(name.lower())
            speakers.append({"name": name, "company": None, "role": None})
    return speakers


def _speakers_from_h3(text: str) -> list[dict]:
    """Parse 2008-style <h3>/<h4> speaker lines: either 'Name, Company/Role'
    or co-speakers like 'Speaker 1, Speaker 2, Speaker 3'."""
    t = re.sub(r"\s+", " ", text or "").strip(" .-–")
    if (
        not t
        or len(t) < 3
        or re.match(r"^(?:track|date|time|room|location)\s*:", t, re.I)
        or any(d in t.lower() for d in ("http", "@", "www", "black hat"))
    ):
        return []
    if "," in t:
        name, _, rest = t.partition(",")
        name = name.strip(" .-–")
        rest = rest.strip(" .-–")
        if _H3_ORG_HINT_RE.search(rest):
            if 2 < len(name) < 60:
                return [{"name": name, "company": rest[:80] or None, "role": None}]
            return []
        return _split_speaker_names(t)
    if len(t) < 60:
        return [{"name": t, "company": None, "role": None}]
    return []


def _parse_speakerbio_blocks(event: dict, soup: BeautifulSoup, label: str, base_url: str) -> list[dict]:
    """eu-2012 layout: <div class='speakerbio'> with <h3>Speakers<span class='sub-speaker-title'>Title</span></h3>."""
    bios = [d for d in soup.select("div.speakerbio") if d.select_one("span.sub-speaker-title")]
    if len(bios) < 5:
        return []
    records = []
    seen: set[str] = set()
    for div in bios:
        h3 = div.find("h3")
        title_span = h3.find("span", class_="sub-speaker-title") if h3 else None
        if not h3 or not title_span:
            continue
        title = re.sub(r"\s+", " ", title_span.get_text(" ", strip=True))
        if not title or len(title) < 6:
            continue
        # Extract speaker text directly from h3 nodes outside sub-speaker-title
        # so multi-line titles never leak into speakers.
        spk_parts = [
            child.get_text(" ", strip=True) if getattr(child, "name", None) else str(child)
            for child in h3.children
            if child is not title_span
        ]
        spk_txt = re.sub(r"\s+", " ", " ".join(spk_parts)).strip(" -–:,")
        speakers = []
        seen_spk: set[str] = set()
        for chunk in re.split(r"\s+-\s+|,|;|\s+and\s+|\s*\+\s*", spk_txt, flags=re.I):
            name = chunk.strip(" .-–")
            if 2 < len(name) < 60 and name.lower() not in seen_spk:
                seen_spk.add(name.lower())
                speakers.append({"name": name, "company": None, "role": None})
        files = {"slides": None, "whitepaper": None, "tool": None}
        for a in div.find_all("a", href=True):
            kind = _classify_legacy_anchor(a)
            if kind and not files[kind]:
                files[kind] = _norm_file_url(a.get("href"), base_url)
        if not any(files.values()) and not speakers:
            continue
        abstract = " ".join(
            p.get_text(" ", strip=True) for p in div.find_all("p") if len(p.get_text(strip=True)) > 40
        )[:4000]
        rid = f"{label.lower().replace('-', '')}-{slugify(title)}"
        if rid in seen:
            continue
        seen.add(rid)
        records.append({
            "id": rid,
            "event": {"region": event["region"], "year": event["year"], "label": label},
            "title": title,
            "speakers": speakers[:6],
            "abstract": abstract,
            "track": None,
            "files": files,
            "video_url": None,
            "source_url": event.get("source_url"),
        })
    return records


def _parse_inverted_h2_speaker_divs(event: dict, soup: BeautifulSoup, label: str, base_url: str) -> list[dict]:
    """eu-2009 layout: unclassed <div><h2>Speaker Name</h2><h3>Talk Title</h3><hr/>...pdf.
    Strictly requires h2 BEFORE h3 (excludes us-2009 h3-before-h2 and 2008 oddbox/evenbox)."""
    candidates = []
    for div in soup.find_all("div"):
        if div.find("div") or div.get("class"):
            continue
        h2 = div.find("h2")
        h3 = h2.find_next_sibling("h3") if h2 else None
        if not (h2 and h3) or h2.find_previous_sibling("h3"):
            continue
        if not div.find("a", href=lambda x: x and ".pdf" in x.lower()):
            continue
        spk_txt = re.sub(r"\s+", " ", h2.get_text(" ", strip=True))
        title = re.sub(r"\s+", " ", h3.get_text(" ", strip=True))
        if len(spk_txt) < 55 and ":" not in spk_txt and len(title) >= 8:
            candidates.append((div, spk_txt, title))
    if len(candidates) < 5:
        return []
    records = []
    seen: set[str] = set()
    for div, spk_txt, title in candidates:
        files = {"slides": None, "whitepaper": None, "tool": None}
        for a in div.find_all("a", href=True):
            kind = _classify_legacy_anchor(a)
            if kind and not files[kind]:
                files[kind] = _norm_file_url(a.get("href"), base_url)
        if not any(files.values()):
            continue
        rid = f"{label.lower().replace('-', '')}-{re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')[:60]}"
        if rid in seen:
            continue
        seen.add(rid)
        records.append({
            "id": rid,
            "event": {"region": event["region"], "year": event["year"], "label": label},
            "title": title,
            "speakers": _split_speaker_names(spk_txt)[:6],
            "abstract": "",
            "track": None,
            "files": files,
            "video_url": None,
            "source_url": event.get("source_url"),
        })
    return records


def parse_legacy_html(event: dict, html: str) -> list[dict]:
    """Legacy (<=2017) briefings pages across 2008-2017 layouts."""
    label = event_label(event["region"], event["year"])
    base_url = _event_base_url(event)
    soup = BeautifulSoup(html, "lxml")

    # Layout 1: eu-2012 div.speakerbio cards
    bio_records = _parse_speakerbio_blocks(event, soup, label, base_url)
    if bio_records:
        return bio_records

    # Layout 2: eu-2009 inverted <h2>Speaker</h2><h3>Title</h3> divs
    inv_records = _parse_inverted_h2_speaker_divs(event, soup, label, base_url)
    if inv_records:
        return inv_records

    # Layout 3: standard <h2> talk title blocks (2008-2017)
    records = []
    seen_ids: set[str] = set()
    for h in soup.find_all("h2"):
        title = re.sub(r"\s+", " ", h.get_text(" ", strip=True))
        if (
            not title
            or len(title) < 8
            or "media legend" in title.lower()
            or title.lower() in _LEGACY_SECTION_TITLES
        ):
            continue
        # eu-2013 & us-2012 wrap <h2 class="briefing-title"> inside an <a>
        anchor = h.parent if (h.parent and h.parent.name == "a") else h
        parent_box = anchor.parent
        # True when this h2 is the sole talk inside its parent box (e.g. 2008 oddbox/evenbox_panel)
        single_talk_box = bool(
            parent_box and parent_box.name == "div" and len(parent_box.find_all("h2")) == 1
        )

        block: list = []
        speakers: list[dict] = []
        track: str | None = None
        speakers_text = ""
        mode = "main"
        for sib in anchor.find_next_siblings():
            if not getattr(sib, "name", None):
                continue
            # Stop at next heading OR any wrapper element (<div>/<a>) containing a nested <h1>/<h2>
            if sib.name in ("h1", "h2") or sib.find(["h1", "h2"]) is not None:
                break
            if sib.name in ("h3", "h4"):
                txt = sib.get_text(" ", strip=True)
                if "presented by" in txt.lower():
                    mode = "speakers"
                    continue
                if single_talk_box:
                    m_tr = re.match(r"^track\s*:\s*(.+)$", txt, re.I)
                    if m_tr:
                        track = m_tr.group(1).strip() or None
                    else:
                        speakers.extend(_speakers_from_h3(txt))
                    continue
                break
            if mode == "speakers":
                if sib.find("a", href=re.compile(r"\.pdf", re.I)):
                    mode = "main"
                    block.append(sib)
                else:
                    speakers_text += " " + sib.get_text(" ", strip=True)
            else:
                block.append(sib)

        files = {"slides": None, "whitepaper": None, "tool": None}
        abstract = ""
        for el in block:
            for a in el.find_all("a") if el.name != "a" else [el]:
                kind = _classify_legacy_anchor(a)
                if kind and not files[kind]:
                    files[kind] = _norm_file_url(a.get("href"), base_url)
            if el.name == "p" and not abstract and len(el.get_text(strip=True)) > 80:
                abstract = el.get_text(" ", strip=True)

        if not any(files.values()):
            continue

        if speakers_text:
            speakers.extend(_split_speaker_names(speakers_text))

        # 2012-2017: sibling <div class="presented-by"> / <div>Presented By ...</div> next to span-13/span-14
        if not speakers and parent_box:
            next_div = parent_box.find_next_sibling("div")
            if next_div:
                nd_text = next_div.get_text(" ", strip=True)
                if re.match(r"^\s*presented\s+by\b", nd_text, re.I):
                    links = [
                        a.get_text(" ", strip=True)
                        for a in next_div.find_all("a")
                        if 2 < len(a.get_text(" ", strip=True)) < 60
                    ]
                    if links:
                        speakers.extend({"name": n, "company": None, "role": None} for n in links)
                    else:
                        speakers.extend(_split_speaker_names(nd_text))

        # 2009-2011: <h3>Speaker Name(s)</h3> immediately preceding <h2>Title</h2>
        if not speakers:
            for prev in anchor.find_previous_siblings():
                if not getattr(prev, "name", None):
                    continue
                if prev.name in ("h1", "h2", "hr"):
                    break
                if prev.name == "h3":
                    speakers.extend(_split_speaker_names(prev.get_text(" ", strip=True)))
                    break

        rid = f"{label.lower().replace('-', '')}-{re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')[:60]}"
        if rid in seen_ids:
            continue
        seen_ids.add(rid)
        records.append(
            {
                "id": rid,
                "event": {"region": event["region"], "year": event["year"], "label": label},
                "title": title,
                "speakers": speakers[:6],
                "abstract": abstract[:4000],
                "track": track,
                "files": files,
                "video_url": None,
                "source_url": event.get("source_url"),
            }
        )

    # Flat fallback for pages without structured blocks: filter out brochure/sponsor junk.
    if len(records) < 5:
        by_id: dict[str, dict] = {}
        flat: list[dict] = []
        _BAD_HEADING = re.compile(r"^(?:presented by|track\s*:|keynote\s*:|day\s*\d)", re.I)
        for a in soup.find_all("a", href=True):
            kind = _classify_legacy_anchor(a)
            if kind not in ("slides", "whitepaper"):
                continue
            url = _norm_file_url(a.get("href"), base_url)
            if not url or _NON_TALK_PDF_RE.search(url):
                continue
            heading = a.find_previous(["h1", "h2", "h3", "h4", "b", "strong"])
            title = heading.get_text(" ", strip=True) if heading else ""
            if not title or len(title) < 8 or _BAD_HEADING.match(title) or _NON_TALK_PDF_RE.search(title):
                title = _title_from_filename(url)
                title = re.sub(r"\s+(?:slides|whitepaper|wp)$", "", title, flags=re.I).strip()
            if not title or _NON_TALK_PDF_RE.search(title):
                continue
            rid = f"{label.lower().replace('-', '')}-{re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')[:60]}"
            existing = by_id.get(rid)
            if existing is not None:
                if not existing["files"][kind]:
                    existing["files"][kind] = url
                continue
            files = {"slides": None, "whitepaper": None, "tool": None}
            files[kind] = url
            rec = {
                "id": rid,
                "event": {"region": event["region"], "year": event["year"], "label": label},
                "title": title,
                "speakers": [],
                "abstract": "",
                "track": None,
                "files": files,
                "video_url": None,
                "source_url": event.get("source_url"),
            }
            by_id[rid] = rec
            flat.append(rec)
        if len(flat) > len(records):
            records = flat
    return records


_NON_PERSON = re.compile(
    r"president|officer|\bceo\b|\bcio\b|\bciso\b|director|founder|manager|chief\b"
    r"|inc\b|corp|llc|ltd|gmbh|labs?|technolog|security|solutions|university"
    r"|in-?q-?tel|department|\bagent|special|professional|evangelist|architect"
    r"|researcher|consultant|engineer|analyst|trainer|instructor|professor",
    re.I,
)


def _person_candidates(txt: str) -> list[dict]:
    """Split an anchor/label text into person-name dicts; comma chunks that
    look like job titles or orgs are dropped (old pages embed
    'Name, President and CEO, In-Q-Tel' in speaker anchors)."""
    out: list[dict] = []
    for chunk in re.split(r"\s*&\s*|,|;|\s+and\s+", txt):
        chunk = chunk.strip(" .")
        words = chunk.split()
        if not (2 < len(chunk) < 40) or not (1 <= len(words) <= 4) or any(ch.isdigit() for ch in chunk):
            continue
        if _NON_PERSON.search(chunk) and len(words) > 1:
            continue
        out.append({"name": chunk, "company": None, "role": None})
    return out


def parse_old_schedule(event: dict, html: str) -> list[dict]:
    """2003-2009 schedule pages. Two layouts:
    A) 2003-2007 nested tables — innermost talk cells pair a title <p>
       (textday*-classed) with speaker anchors into *speakers.html#<name>;
    B) 2008-2009 div panels — the anchor itself carries the talk title and
       the speaker sits in a trailing <span>/plain text after " - ".
    Returns [] when the page has no speakers.html# anchors (wrong-page
    guard, e.g. pre-conference placeholder snapshots)."""
    if "speakers.html#" not in html:
        return []
    region, year = event["region"], event["year"]
    label = event_label(region, year)
    soup = BeautifulSoup(html, "html.parser")
    anchor_re = re.compile(r"speakers\.html#")
    records: list[dict] = []
    seen: set[str] = set()

    def _push(title: str, speakers: list[dict]) -> None:
        title = re.sub(r"\s+", " ", title).strip()
        if len(title) < 8 or re.search(
            r"\bbreak\b|lunch|registration|reception|\bparty\b|sponsored by|location & times",
            title,
            re.I,
        ):
            return
        key = slugify(title)
        if not key or key in seen:
            return
        seen.add(key)
        records.append(
            {
                "id": f"{region}{year % 100:02d}-{key}",
                "event": {"region": region, "year": year, "label": label},
                "title": title,
                "speakers": speakers[:5],
                "abstract": "",
                "track": None,
                "files": {"slides": None, "whitepaper": None, "tool": None},
                "video_url": None,
                "source_url": event.get("source_url"),
            }
        )

    # Pattern A — innermost tds only; wrapper tds (whole-day grids) contain
    # nested tds and would glob every talk of the day into one record
    for td in soup.find_all("td"):
        if td.find_all("td"):
            continue
        anchors = td.find_all("a", href=anchor_re)
        if not anchors:
            continue
        title = ""
        for p in td.find_all("p"):
            if p.find("a"):
                continue
            t = p.get_text(" ", strip=True)
            if len(t) > len(title) and not t[:1].isdigit() and len(t) >= 8:
                title = t
        if not title:
            continue
        speakers: list[dict] = []
        for a in anchors:
            speakers.extend(_person_candidates(a.get_text(" ", strip=True)))
        dedup = {s["name"]: s for s in speakers}
        _push(title, list(dedup.values()))

    # Pattern B — h-heading/list panels where the anchor is the title
    for h in soup.find_all(["h5", "h4", "h3", "li"]):
        a = h.find("a", href=anchor_re)
        if a is None:
            continue
        title = a.get_text(" ", strip=True)
        if len(title) < 8 or title[:1].isdigit():
            continue
        speaker_txt = ""
        for sp in h.find_all("span"):
            t = sp.get_text(" ", strip=True)
            if t and t.lower() != title.lower() and len(t) < 80:
                speaker_txt += ", " + t
        if not speaker_txt:
            m = re.search(r"-\s*([^–-]{3,80})$", h.get_text(" ", strip=True))
            speaker_txt = m.group(1) if m else ""
        _push(title, _person_candidates(speaker_txt))

    return records


def parse_us13_schedule(event: dict, html: str) -> list[dict]:
    """us-13 schedule day pages: a.schedule-briefing-title carries the talk
    title (text may continue in a nested span); speakers are
    a.schedule-briefing-speaker anchors between this title and the next.
    Breaks/rooms are plain text and never match the title class."""
    if "schedule-briefing-title" not in html:
        return []
    region, year = event["region"], event["year"]
    label = event_label(region, year)
    soup = BeautifulSoup(html, "html.parser")
    titles = soup.find_all("a", class_="schedule-briefing-title")
    records: list[dict] = []
    seen: set[str] = set()
    for i, a in enumerate(titles):
        nxt = titles[i + 1] if i + 1 < len(titles) else None
        speakers: list[dict] = []
        for el in a.next_elements:
            if el is nxt:
                break
            cls = getattr(el, "get", lambda *_: [])("class") or []
            if "schedule-briefing-speaker" in cls:
                name = el.get_text(" ", strip=True)
                if 2 < len(name) < 40:
                    speakers.append({"name": name, "company": None, "role": None})
        title = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        key = slugify(title)
        if not key or key in seen:
            continue
        seen.add(key)
        records.append(
            {
                "id": f"{region}{year % 100:02d}-{key}",
                "event": {"region": region, "year": year, "label": label},
                "title": title,
                "speakers": speakers[:5],
                "abstract": "",
                "track": None,
                "files": {"slides": None, "whitepaper": None, "tool": None},
                "video_url": None,
                "source_url": event.get("source_url"),
            }
        )
    return records


_CORP_COUNTRY_SUFFIX_RE = re.compile(
    r"^(?:inc\.?|ltd\.?|llc|corp\.?|co\.?|gmbh|s\.?a\.?|ag|plc|pte\.?\s*ltd\.?|b\.?v\.?"
    r"|uk|usa|u\.s\.a\.?|us|germany|china|japan|france|canada|australia|israel|singapore"
    r"|switzerland|netherlands|india|korea|taiwan|ireland|italy|spain|sweden|austria|poland)$",
    re.I,
)
_RENDERED_NOISE_RE = re.compile(
    r"\b(?:breakfast|lunch|break|registration|reception|party|coffee|happy hour|networking"
    r"|badge pick[- ]?up|check[- ]?in)\b",
    re.I,
)
_BARE_TOOL_HOST_RE = re.compile(r"^(?:github\.com|gitlab\.com|bitbucket\.org|codeberg\.org)/", re.I)


def _split_role_company(text: str) -> tuple[str | None, str | None]:
    """Split 'Role, Company, Inc.' without truncating company to ', Inc.' / ', UK'."""
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if not parts:
        return None, None
    if len(parts) == 1:
        return None, parts[0]
    while len(parts) >= 2 and _CORP_COUNTRY_SUFFIX_RE.match(parts[-1]):
        parts[-2] = f"{parts[-2]}, {parts[-1]}"
        parts.pop()
    if len(parts) == 1:
        return None, parts[0]
    return ", ".join(parts[:-1]) or None, parts[-1] or None


def parse_rendered_schedule(event: dict, html: str) -> list[dict]:
    """Rendered Black Hat schedule DOM (no-XHR years): li rows under
    ul#cal_content_Day carry title/speakers; detail modals (when present)
    carry abstract + material links.

    html.parser (not lxml): crawler-harvested modal blocks appended after a
    JS-rendered DOM contain mis-nested tags that lxml silently truncates —
    observed losing all 124 harvested modals; html.parser keeps them."""
    label = event_label(event["region"], event["year"])
    base_url = _event_base_url(event)
    soup = BeautifulSoup(html, "html.parser")
    by_id = {el.get("id"): el for el in soup.find_all(id=True)}
    records = []
    seen: set[str] = set()
    # structured rows first (itemprop-rich schedule markup)
    for row in soup.select("li.cal_row_content, [id^=cal_session_]"):
        link = row.select_one("[itemprop=summary] a") or row.find("a", href=re.compile("#"))
        if not link:
            continue
        title = link.get_text(" ", strip=True)
        if not title or len(title) < 6:
            continue
        key = title.lower()
        if key in seen:
            continue
        # detail modal harvested by the crawler is keyed cal_detail_<data-id>
        data_id = link.get("data-id")
        scope = by_id.get(f"cal_detail_{data_id}") if data_id else None
        if scope is None:
            anchor = (link.get("href") or "").lstrip("#")
            scope = by_id.get(anchor) if anchor else None
        scope = scope or row

        # Speakers:
        # 1) Harvested modal carries name + role/company in span.session-speaker
        # 2) Schedule row carries <div class="session-speakers"> (Black Hat
        #    misspelled itemprop="preformers" from 2017-2025, fixed in 2026)
        speakers = []
        seen_spk: set[str] = set()
        for sp_el in scope.select("span.session-speaker"):
            a_spk = sp_el.select_one("a.speaker_link")
            name = a_spk.get_text(" ", strip=True) if a_spk else ""
            if not (2 < len(name) < 60) or name.lower() in seen_spk:
                continue
            seen_spk.add(name.lower())
            title_el = sp_el.select_one("span.session-speaker-title")
            role, company = (
                _split_role_company(title_el.get_text(" ", strip=True))
                if title_el
                else (None, None)
            )
            speakers.append({"name": name, "company": company, "role": role})
        if not speakers:
            for a_spk in row.select(".session-speakers a.speaker_link, [itemprop=performers] a, [itemprop=preformers] a"):
                name = a_spk.get_text(" ", strip=True)
                if 2 < len(name) < 60 and name.lower() not in seen_spk:
                    seen_spk.add(name.lower())
                    speakers.append({"name": name, "company": None, "role": None})
        if not speakers:
            for sp in row.select(".session-speakers, [itemprop=performers], [itemprop=preformers]"):
                txt = sp.get_text(" ", strip=True)
                txt = re.sub(r"\b(?:Speaker|Contributor|Panelist|Moderator)s?\s*:?\s*", "", txt, flags=re.I)
                txt = re.sub(r"Location\s*:.*$", "", txt)
                for name in re.split(r"[,;·]|\s{2,}|\s+and\s+", txt):
                    name = name.strip(" ,;·")
                    if 3 < len(name) < 50 and not re.search(r"\d|TBD|Speaker", name, re.I) and name.lower() not in seen_spk:
                        seen_spk.add(name.lower())
                        speakers.append({"name": name, "company": None, "role": None})
        files = {"slides": None, "whitepaper": None, "tool": None}
        for a2 in scope.find_all("a", href=True):
            h = a2["href"].strip()
            if not h or h.startswith("#"):
                continue
            label_txt = a2.get_text(" ", strip=True).lower()
            path_l = h.split("?", 1)[0].split("#", 1)[0].lower()
            fname = path_l.rsplit("/", 1)[-1]
            is_tool = "tool" in label_txt or "source code" in label_txt or "download code" in label_txt
            is_wp = (
                "white" in label_txt
                or "-wp" in fname
                or "whitepaper" in fname
                or "white_paper" in fname
                or "whitepap" in fname
            )
            is_slide_link = (
                path_l.endswith(".pdf")
                or "speakerdeck" in h.lower()
                or "slideshare" in h.lower()
                or "slide" in label_txt
            )
            if is_tool:
                cand_h = f"https://{h}" if _BARE_TOOL_HOST_RE.match(h) else h
                norm = _norm_file_url(cand_h, base_url)
                if norm and not files["tool"]:
                    files["tool"] = norm
            elif is_wp:
                norm = _norm_file_url(h, base_url)
                if norm and not files["whitepaper"]:
                    files["whitepaper"] = norm
            elif is_slide_link:
                norm = _norm_file_url(h, base_url)
                if norm and not files["slides"]:
                    files["slides"] = norm
        # Filter meal/break/registration rows ONLY when they carry neither speakers
        # nor files, so real briefings like "The Pool Party...", "Second Breakfast",
        # "The CoreBreak Attack", or "...COM Registration" are never dropped.
        if not speakers and not any(files.values()) and _RENDERED_NOISE_RE.search(title):
            continue
        seen.add(key)
        desc = scope.find(class_=re.compile("desc|abstract|session-detail", re.I))
        records.append(
            {
                "id": f"{label.lower().replace('-', '')}-{slugify(title)}",
                "event": {"region": event["region"], "year": event["year"], "label": label},
                "title": title,
                "speakers": speakers[:5],
                "abstract": desc.get_text(" ", strip=True)[:4000] if desc else "",
                "track": None,
                "files": files,
                "video_url": None,
                "source_url": event.get("source_url"),
            }
        )
    return records
