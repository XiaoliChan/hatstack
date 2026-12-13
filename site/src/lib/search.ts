import type { Session } from "./types"

export interface SearchHit {
  id: string
  score: number
}

/** Lightweight zero-trie columnar index (~40-65ms build for 14k+ talks vs
 * 25+ seconds for MiniSearch bigram/trigram tries, zero extra dependencies). */
export interface SearchIndex {
  ids: string[]
  titles: string[]
  titlesCompact: string[]
  speakers: string[]
  abstracts: string[]
}

export function buildIndex(sessions: Session[], abstracts?: string[] | null): SearchIndex {
  const n = sessions.length
  const ids = new Array<string>(n)
  const titles = new Array<string>(n)
  const titlesCompact = new Array<string>(n)
  const speakers = new Array<string>(n)
  const absLower = new Array<string>(n)
  for (let i = 0; i < n; i++) {
    const s = sessions[i]
    ids[i] = s.id
    const tl = s.title.toLowerCase()
    titles[i] = tl
    titlesCompact[i] = tl.replace(/[\s\-_./]+/g, "")
    speakers[i] = (s.speakers ?? []).map((p) => p.name).join(" ").toLowerCase()
    const ab = abstracts ? abstracts[i] : s.abstract
    absLower[i] = ab ? ab.toLowerCase() : ""
  }
  return { ids, titles, titlesCompact, speakers, abstracts: absLower }
}

export function runSearch(
  index: SearchIndex,
  query: string,
  allowed?: Set<string>
): SearchHit[] {
  const ql = query.trim().toLowerCase()
  if (!ql) return []
  const toks = ql.split(/[^\p{L}\p{N}+#.]+/u).filter(Boolean)
  if (toks.length === 0) return []
  const compactQuery = ql.replace(/[\s\-_./]+/g, "")
  const joined = toks.length >= 2 ? toks.join("") : compactQuery
  const useCompact = joined.length >= 3 && joined.length <= 26

  const { ids, titles, titlesCompact, speakers, abstracts } = index
  const hits: SearchHit[] = []
  const n = ids.length

  for (let i = 0; i < n; i++) {
    const id = ids[i]
    if (allowed && !allowed.has(id)) continue

    const tl = titles[i]
    const sp = speakers[i]
    const ab = abstracts[i]
    let score = 0

    // Phrase & separator-less boost in title ("zero-day" <-> "zero day" <-> "zeroday")
    const compactTitleHit = useCompact && titlesCompact[i].includes(joined)
    if (tl.includes(ql)) score += 12
    else if (compactTitleHit) score += 10
    if (sp && sp.includes(ql)) score += 8

    let matched = 0
    for (let k = 0; k < toks.length; k++) {
      const tok = toks[k]
      let hit = false
      if (tl.includes(tok)) {
        score += 3
        hit = true
      }
      if (sp && sp.includes(tok)) {
        score += 2
        hit = true
      }
      if (ab && ab.includes(tok)) {
        score += 1
        hit = true
      }
      if (hit) matched++
    }

    if (matched === toks.length || compactTitleHit || (useCompact && ab && ab.includes(joined))) {
      hits.push({ id, score: score || 2 })
    }
  }
  hits.sort((a, b) => b.score - a.score)
  return hits
}

export function queryTerms(query: string): string[] {
  const out: string[] = []
  const add = (t: string) => {
    if (t.length >= 2 && !out.includes(t)) out.push(t)
  }
  const raw = query
    .toLowerCase()
    .split(/[^\p{L}\p{N}+#.-]+/u)
    .filter(Boolean)
    .slice(0, 8)
  for (const tok of raw) {
    add(tok)
    if (tok.includes("-")) {
      for (const part of tok.split("-")) add(part)
    }
  }
  const parts = query
    .toLowerCase()
    .split(/[^\p{L}\p{N}+#.]+/u)
    .filter(Boolean)
  if (parts.length >= 2) {
    const joined = parts.join("")
    if (joined.length <= 26) add(joined)
  }
  return out.slice(0, 12)
}

/** Pre-compile a single longest-first RegExp for highlighting so "zeroday"
 * matches whole instead of splitting into <mark>zero</mark><mark>day</mark>. */
export function buildHighlightRegex(terms: string[]): RegExp | null {
  if (terms.length === 0) return null
  const pattern = [...terms]
    .sort((a, b) => b.length - a.length)
    .map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"))
    .join("|")
  return new RegExp(`(${pattern})`, "gi")
}
