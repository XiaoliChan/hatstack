import type { Session } from "./types"

export interface SearchHit {
  id: string
  score: number
}

/** Lightweight zero-trie columnar index (~80-120ms lazy build for 16k+ talks,
 * 0ms on initial page open, word-boundary-aware ranking + CJK support). */
export interface SearchIndex {
  ids: string[]
  titles: string[]
  titleWords: string[][]
  titlesCompact: string[]
  speakers: string[]
  speakerWords: string[][]
  abstracts: string[]
}

const CJK_RE = /[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\uac00-\ud7af]/
const SPLIT_RE = /[^\p{L}\p{N}+#.]+/u

function escapeRe(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
}

export function buildIndex(sessions: Session[], abstracts?: string[] | null): SearchIndex {
  const n = sessions.length
  const ids = new Array<string>(n)
  const titles = new Array<string>(n)
  const titleWords = new Array<string[]>(n)
  const titlesCompact = new Array<string>(n)
  const speakers = new Array<string>(n)
  const speakerWords = new Array<string[]>(n)
  const absLower = new Array<string>(n)

  for (let i = 0; i < n; i++) {
    const s = sessions[i]
    ids[i] = s.id
    const tl = s.title.toLowerCase()
    titles[i] = tl
    titleWords[i] = tl.split(SPLIT_RE).filter(Boolean)
    titlesCompact[i] = tl.replace(/[\s\-_./]+/g, "")
    const sp = (s.speakers ?? []).map((p) => p.name).join(" ").toLowerCase()
    speakers[i] = sp
    speakerWords[i] = sp ? sp.split(SPLIT_RE).filter(Boolean) : []
    const ab = abstracts ? abstracts[i] : s.abstract
    absLower[i] = ab ? ab.toLowerCase() : ""
  }
  return { ids, titles, titleWords, titlesCompact, speakers, speakerWords, abstracts: absLower }
}

export function runSearch(
  index: SearchIndex,
  query: string,
  allowed?: Set<string>
): SearchHit[] {
  const ql = query.trim().toLowerCase()
  if (!ql) return []
  const toks = ql.split(SPLIT_RE).filter(Boolean)
  if (toks.length === 0) return []

  const compactQuery = ql.replace(/[\s\-_./]+/g, "")
  const joined = toks.length >= 2 ? toks.join("") : compactQuery
  const useCompact = joined.length >= 4 && joined.length <= 26

  const tokMeta = toks.map((tok) => {
    const isCjk = CJK_RE.test(tok)
    const esc = escapeRe(tok)
    return {
      tok,
      isCjk,
      wbStart: isCjk ? null : new RegExp(`(?<![\\p{L}\\p{N}])${esc}`, "u"),
      wbExact: isCjk ? null : new RegExp(`(?<![\\p{L}\\p{N}])${esc}(?![\\p{L}\\p{N}])`, "u"),
    }
  })

  const phraseRe =
    toks.length >= 2 && !CJK_RE.test(ql)
      ? new RegExp(
          `(?<![\\p{L}\\p{N}])${toks.map(escapeRe).join("[^\\p{L}\\p{N}]+")}(?![\\p{L}\\p{N}])`,
          "u"
        )
      : null

  const { ids, titles, titleWords, titlesCompact, speakers, speakerWords, abstracts } = index
  const hits: { id: string; score: number; order: number }[] = []
  const n = ids.length

  for (let i = 0; i < n; i++) {
    const id = ids[i]
    if (allowed && !allowed.has(id)) continue

    const tl = titles[i]
    const tw = titleWords[i]
    const sp = speakers[i]
    const sw = speakerWords[i]
    const ab = abstracts[i]

    let score = 0
    let matched = 0

    for (let k = 0; k < tokMeta.length; k++) {
      const { tok, isCjk, wbStart, wbExact } = tokMeta[k]
      let tokHit = false

      if (isCjk) {
        if (tl.includes(tok)) {
          score += 10
          tokHit = true
        }
        if (sp && sp.includes(tok)) {
          score += 7
          tokHit = true
        }
        if (ab && ab.includes(tok)) {
          score += 2.5
          tokHit = true
        }
      } else {
        // Title: exact word (10) > word prefix (6) > long-token in-word (3)
        // Prevents short acronyms ("rop", "ai", "rce", "arm", "ios") from
        // matching unrelated words ("tropic", "main", "source", "alarm").
        let tBest = 0
        for (let j = 0; j < tw.length; j++) {
          const w = tw[j]
          if (w === tok) {
            tBest = 10
            break
          }
          if (w.startsWith(tok)) {
            if (6 > tBest) tBest = 6
          } else if (tok.length >= 5 && w.includes(tok)) {
            if (3 > tBest) tBest = 3
          }
        }
        if (tBest > 0) {
          score += tBest
          tokHit = true
        }

        if (sw.length > 0) {
          let sBest = 0
          for (let j = 0; j < sw.length; j++) {
            const w = sw[j]
            if (w === tok) {
              sBest = 7
              break
            }
            if (w.startsWith(tok) && 4 > sBest) sBest = 4
          }
          if (sBest > 0) {
            score += sBest
            tokHit = true
          }
        }

        // Abstract: fast includes() pre-filter before word-boundary regex
        if (ab && ab.includes(tok)) {
          if (wbExact!.test(ab)) {
            score += 3
            tokHit = true
          } else if (wbStart!.test(ab)) {
            score += 1.5
            tokHit = true
          } else if (tok.length >= 6) {
            score += 0.8
            tokHit = true
          }
        }
      }
      if (tokHit) matched++
    }

    const compactTitleHit = useCompact && titlesCompact[i].includes(joined)
    const compactAbHit = useCompact && matched === 0 && ab !== "" && ab.includes(joined)
    if (matched < toks.length && !compactTitleHit && !compactAbHit) continue

    if (phraseRe) {
      if (phraseRe.test(tl)) score += 18
      if (sp && phraseRe.test(sp)) score += 14
      if (ab && phraseRe.test(ab)) score += 5
    } else if (toks.length === 1 && tl === ql) {
      score += 12
    }
    if (compactTitleHit) score += 10
    if (score > 0 && tw.length > 0) {
      // Mild BM25-style title conciseness boost
      score += Math.min(3, (toks.length / tw.length) * 3)
    }

    hits.push({ id, score: score || 2, order: i })
  }

  hits.sort((a, b) => b.score - a.score || a.order - b.order)
  return hits.map(({ id, score }) => ({ id, score }))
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
    .split(SPLIT_RE)
    .filter(Boolean)
  if (parts.length >= 2) {
    const joined = parts.join("")
    if (joined.length <= 26) add(joined)
  }
  return out.slice(0, 12)
}

/** Pre-compile a longest-first RegExp with word-start boundaries for Latin
 * tokens (so "ai" highlights "AI Agent" without lighting up "main"/"chain")
 * and substring matching for CJK tokens. */
export function buildHighlightRegex(terms: string[]): RegExp | null {
  if (terms.length === 0) return null
  const parts = [...terms]
    .sort((a, b) => b.length - a.length)
    .map((t) => {
      const esc = escapeRe(t)
      return CJK_RE.test(t) ? esc : `(?<![\\p{L}\\p{N}])${esc}`
    })
  return new RegExp(`(${parts.join("|")})`, "giu")
}
