# hatstack

**Every security conference, one search box.**

A searchable index of security-conference archives: talk titles, speakers,
abstracts, and official slide / whitepaper / video links — Black Hat, DEF CON,
CCC, Virus Bulletin, USENIX Security and more, from 1984 to today, in one page.

**Live site:** <https://xiaolichan.github.io/hatstack/>

## What's indexed

| conference | span | channel |
|---|---|---|
| Black Hat (US/EU/Asia) | 1997– | Wayback Machine (≤2025) + live Playwright capture (2026–) |
| DEF CON (+ villages) | 1993– | `media.defcon.org` static autoindex |
| CCC family (Congress/Camp/GPN/EH/MRMCD/DS/FiffKon/DIVOC/FrOSCon) | 1984– | `api.media.ccc.de` JSON API |
| Virus Bulletin | 2002– | `virusbulletin.com` programme archives (Playwright) |
| USENIX Security | 2015– | static technical-sessions listings |
| x33fcon | 2017– | static MDwiki markdown agendas |
| Pretalx (SEC-T) | 2018– | Pretalx schedule JSON export |
| OffensiveCon | 2020– | static speaker pages |
| KCon | 2021– | static per-year agenda pages |
| DeepSec | 2007– | `deepsec.net/docs/` static autoindex |

Monthly GitHub Actions runs refresh all registered adapters and commit the
updated dataset; partial runs merge into the committed dataset (never wipe).

## How it works

```
conference sites ──(crawler/confs/)──▶ dataset/dataset.json
dataset/dataset.json ──(copy-dataset.mjs → 3-tier manifest + sessions + abstracts)──▶ Vite + React ──▶ GitHub Pages
```

Each adapter picks the cheapest channel that works:

- **official JSON APIs** — CCC (`api.media.ccc.de`), Pretalx (`schedule.json`)
- **static autoindexes via curl** — DEF CON (`media.defcon.org`), DeepSec (`deepsec.net/docs/`)
- **static HTML / Markdown** — USENIX Security, OffensiveCon, x33fcon, KCon
- **Wayback Machine** — Black Hat ≤2025 (sidesteps Cloudflare via `id_` original-byte fetches + 429 backoff)
- **headless Chromium (Playwright)** — Black Hat ≥2026 and Virus Bulletin (`NEEDS_BROWSER = True`)

The site is a single page with 3-tier progressive loading: instant first-paint
from `manifest.json` (sidebar + first 50 talks), immutable version-addressed
`sessions-v*.json` (all talk metadata) and lazy `abstracts-v*.json`, instant
lazy client-side search (field-weighted title > speakers > abstract,
separator-insensitive), conference × region × year filters, shareable `?q=`
links, and dark by default. Files are hotlinked to their official hosts —
nothing is mirrored.

## Add a conference

```
crawler/confs/<id>.py   # ID, NAME, collect(ctx) -> {event_key: capture}
```

Register the id in `crawler/confs/__init__.py` (optionally set `SHORT_NAME` and
`NEEDS_BROWSER = True`), parse into the shared session schema (see `defcon.py`
or `offensivecon.py`), and add unit tests. The crawl matrix, dataset merge, and
site filters pick it up automatically.

## Usage

- **Search:** use the site. `/` focuses the box.
- **Re-crawl:** Actions → *Crawl* → *Run workflow* (`confs` / `events` /
  `refresh`), or locally:
  ```bash
  pip install -r crawler/requirements-dev.txt
  # optional, only needed for browser adapters (blackhat, vb):
  pip install -r crawler/requirements-browser.txt && playwright install chromium --with-deps

  python -m crawler crawl                    # all conferences
  python -m crawler crawl --confs defcon ccc # just some
  python -m crawler crawl --use-cache        # offline rebuild from crawler/cache/
  python -m pytest crawler/tests             # 67 tests
  ```
- **Bulk PDFs** (this repo's original purpose): Actions → *Download PDFs* →
  pick an event (e.g. `US-24` or `DC 34`) → grab the tarball artifact.

## Repository layout

| path | what |
|---|---|
| `crawler/confs/` | per-conference adapters + shared `run_editions` runner |
| `crawler/{events,wayback,capture,net,parse,dataset,cli}.py` | shared engine |
| `dataset/` | `dataset.json` + completeness reports (`report/summary.md`, `report/<conf>.md`) |
| `crawler/cache/` | raw captures per conf (committed → incremental runs) |
| `site/` | Vite + React + TS + Tailwind front-end (3-tier progressive loader) |
| `.github/workflows/` | Crawl (monthly), Site (Pages, auto-triggered by Crawl), Download PDFs |

## Credits & license

- Site and crawler code: **CC0** (see `LICENSE`), inspired by
  [ippsec.rocks](https://ippsec.rocks) (CC0).
- Talk metadata and materials belong to their authors and the conferences;
  this index only links to official files.
