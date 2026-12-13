// Derive 3-tier site payloads from ../dataset/dataset.json into site/public/:
//   Tier 1: manifest.json        (~30KB gz) — metadata + first 50 talks w/ abstracts for instant first paint
//   Tier 2: sessions-v<ts>.json  (~1.1MB gz) — all talks metadata (no abstracts, deduped video_url)
//   Tier 3: abstracts-v<ts>.json (~3.2MB gz) — index-aligned string[] loaded lazily in background
import { existsSync, mkdirSync, readdirSync, readFileSync, unlinkSync, writeFileSync } from "node:fs"
import { dirname, resolve } from "node:path"
import { fileURLToPath } from "node:url"

const here = dirname(fileURLToPath(import.meta.url))
const datasetPath = resolve(here, "../dataset/dataset.json")
const publicDir = resolve(here, "public")
const dst = (f) => resolve(publicDir, f)

if (!existsSync(datasetPath)) {
  const msg = `no dataset found at ${datasetPath}`
  if (process.env.CI) {
    console.error(`error: ${msg}`)
    process.exit(1)
  }
  console.warn(`warning: ${msg} — site will show its empty state`)
  process.exit(0)
}

mkdirSync(publicDir, { recursive: true })

const dataset = JSON.parse(readFileSync(datasetPath, "utf-8"))
const sessions = dataset.sessions ?? []
const REQUIRED_KEYS = new Set(["id", "conference", "event", "title"])

function slimSession(s, includeAbstract) {
  const out = {}
  for (const [k, v] of Object.entries(s)) {
    if (k === "abstract" && !includeAbstract) continue
    if (!REQUIRED_KEYS.has(k) && (v === null || v === undefined || v === "" || (Array.isArray(v) && v.length === 0))) {
      continue
    }
    if (k === "files" && v && typeof v === "object") {
      const files = {}
      for (const [fk, fv] of Object.entries(v)) {
        if (fv) files[fk] = fv
      }
      if (Object.keys(files).length > 0) out.files = files
      continue
    }
    if (k === "speakers" && Array.isArray(v)) {
      const speakers = []
      for (const sp of v) {
        if (!sp || typeof sp !== "object" || !sp.name) continue
        const clean = {}
        for (const [sk, sv] of Object.entries(sp)) {
          if (sv) clean[sk] = sv
        }
        if (clean.name) speakers.push(clean)
      }
      if (speakers.length > 0) out.speakers = speakers
      continue
    }
    out[k] = v
  }
  // Deduplicate identical video_url === source_url (saves ~600KB across 6,676 CCC talks)
  if (out.video_url && out.source_url && out.video_url === out.source_url) {
    delete out.video_url
    out.sameVideo = 1
  }
  return out
}

const preview = sessions.slice(0, 50).map((s) => slimSession(s, true))
const slimMeta = sessions.map((s) => slimSession(s, false))
const abstracts = sessions.map((s) => s.abstract || "")

const manifest = {
  version: dataset.version,
  total: sessions.length,
  conferences: dataset.conferences ?? [],
  editions: (dataset.editions ?? []).map(({ key, conference, region, year, label, count }) => ({
    key,
    conference,
    region,
    year,
    label,
    count,
  })),
  preview,
}

const vtag = String(dataset.version).replace(/:/g, "")
const sessionsFile = `sessions-v${vtag}.json`
const abstractsFile = `abstracts-v${vtag}.json`

writeFileSync(dst("manifest.json"), JSON.stringify(manifest), "utf-8")
writeFileSync(dst(sessionsFile), JSON.stringify(slimMeta), "utf-8")
writeFileSync(dst(abstractsFile), JSON.stringify(abstracts), "utf-8")

// Prune superseded snapshots and legacy dataset.json from public/
for (const f of readdirSync(publicDir)) {
  if (
    f === "dataset.json" ||
    (/^sessions-v.+\.json$/.test(f) && f !== sessionsFile) ||
    (/^abstracts-v.+\.json$/.test(f) && f !== abstractsFile)
  ) {
    unlinkSync(dst(f))
    console.log(`pruned stale ${f}`)
  }
}

console.log(`prepared manifest.json + ${sessionsFile} + ${abstractsFile} (${sessions.length} talks)`)
