import type { Session } from "./types"

export interface SearchHit {
  id: string
  score: number
}

/** Lightweight zero-trie columnar index (~80-120ms lazy build for 17k+ talks,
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
const HAS_ALNUM_RE = /[\p{L}\p{N}]/u
const ALNUM_CHAR_RE = /[\p{L}\p{N}]/u
const RIGHT_WORD_CHAR_RE = /[\p{L}\p{N}+#]/u

const SUPPORTS_LOOKBEHIND = (() => {
  try {
    new RegExp("(?<![\\p{L}\\p{N}])a", "u")
    return true
  } catch {
    return false
  }
})()

function escapeRe(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
}

/** Clean raw split token: strip ellipsis/trailing dots while keeping meaningful
 * leading-dot framework tokens like ".net", and drop punctuation-only tokens. */
function cleanToken(raw: string): string {
  const t = raw.replace(/^\.{2,}|\.+$/g, "")
  return HAS_ALNUM_RE.test(t) ? t : ""
}

function tokenize(text: string, expandDotted: boolean): string[] {
  const out: string[] = []
  for (const part of text.split(SPLIT_RE)) {
    const t = cleanToken(part)
    if (!t) continue
    out.push(t)
    // Expand dotted identifiers ("asp.net", "node.js") so searching ".net" or
    // "js" matches exact token words without leaking punctuation.
    if (expandDotted && t.includes(".") && !t.startsWith(".")) {
      const segs = t.split(".").filter((s) => HAS_ALNUM_RE.test(s))
      for (let i = 0; i < segs.length; i++) {
        out.push(segs[i])
        if (i > 0) out.push(`.${segs[i]}`)
      }
    }
  }
  return out
}

function hasBoundaryMatch(text: string, tok: string, exact: boolean): boolean {
  const leadingDot = tok.startsWith(".")
  let pos = 0
  while (pos <= text.length - tok.length) {
    const idx = text.indexOf(tok, pos)
    if (idx === -1) return false
    const leftOk = leadingDot || idx === 0 || !ALNUM_CHAR_RE.test(text[idx - 1])
    if (leftOk) {
      if (!exact) return true
      const end = idx + tok.length
      if (end === text.length || !RIGHT_WORD_CHAR_RE.test(text[end])) return true
    }
    pos = idx + 1
  }
  return false
}

function buildPhraseRegex(toks: string[]): RegExp | null {
  if (toks.length < 2) return null
  const body = toks.map(escapeRe).join("[^\\p{L}\\p{N}]+")
  if (SUPPORTS_LOOKBEHIND) {
    const left = toks[0].startsWith(".") ? "" : "(?<![\\p{L}\\p{N}])"
    return new RegExp(`${left}${body}(?![\\p{L}\\p{N}+#])`, "u")
  }
  return new RegExp(body, "u")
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
    titleWords[i] = tokenize(tl, true)
    titlesCompact[i] = tl.replace(/[\s\-_./]+/g, "")
    const sp = (s.speakers ?? []).map((p) => p.name).join(" ").toLowerCase()
    speakers[i] = sp
    speakerWords[i] = sp ? tokenize(sp, false) : []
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
  const toks = tokenize(ql, false)
  if (toks.length === 0) return []

  // Only enable compact compound matching ("back door" -> "backdoor",
  // "e-bpf" -> "ebpf", "node.js security" -> "nodejssecurity") when the query
  // actually spans multiple tokens or separators — never let single short words
  // like "port" or "ring" bypass word boundaries via titlesCompact.
  const hasSeparator = toks.length >= 2 || /[\s\-_./]/.test(ql)
  const joined = toks.join("").replace(/[\s\-_./]+/g, "")
  const useCompact = hasSeparator && joined.length >= 4 && joined.length <= 26

  const tokMeta = toks.map((tok) => {
    const isCjk = CJK_RE.test(tok)
    const esc = escapeRe(tok)
    const left = tok.startsWith(".") ? "" : "(?<![\\p{L}\\p{N}])"
    return {
      tok,
      isCjk,
      wbStart: !isCjk && SUPPORTS_LOOKBEHIND ? new RegExp(`${left}${esc}`, "u") : null,
      wbExact:
        !isCjk && SUPPORTS_LOOKBEHIND ? new RegExp(`${left}${esc}(?![\\p{L}\\p{N}+#])`, "u") : null,
    }
  })

  const phraseRe = toks.length >= 2 && !CJK_RE.test(ql) ? buildPhraseRegex(toks) : null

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
        // Title: exact word (10) > word prefix (6, len>=2) > long-token in-word (3, len>=5)
        // Prevents short acronyms ("rop", "ai", "rce", "arm", "ios") and 1-char
        // queries ("c") from matching unrelated words.
        let tBest = 0
        for (let j = 0; j < tw.length; j++) {
          const w = tw[j]
          if (w === tok) {
            tBest = 10
            break
          }
          if (tok.length >= 2 && w.startsWith(tok)) {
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
            if (tok.length >= 2 && w.startsWith(tok) && 4 > sBest) sBest = 4
          }
          if (sBest > 0) {
            score += sBest
            tokHit = true
          }
        }

        // Abstract: fast includes() pre-filter before word-boundary check
        if (ab && ab.includes(tok)) {
          const exactHit = wbExact ? wbExact.test(ab) : hasBoundaryMatch(ab, tok, true)
          if (exactHit) {
            score += 3
            tokHit = true
          } else if (
            tok.length >= 2 &&
            (wbStart ? wbStart.test(ab) : hasBoundaryMatch(ab, tok, false))
          ) {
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
    const compactAbHit =
      useCompact && !compactTitleHit && matched < toks.length && ab !== "" && ab.includes(joined)
    if (matched < toks.length && !compactTitleHit && !compactAbHit) continue

    if (phraseRe) {
      if (phraseRe.test(tl)) score += 18
      if (sp && phraseRe.test(sp)) score += 14
      if (ab && phraseRe.test(ab)) score += 5
    } else if (toks.length === 1 && tl === toks[0]) {
      score += 12
    }
    if (compactTitleHit) score += 10
    if (compactAbHit) score += 3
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
  const add = (raw: string) => {
    const t = cleanToken(raw)
    if (!t) return
    const minLen = CJK_RE.test(t) ? 1 : 2
    if (t.length >= minLen && !out.includes(t)) out.push(t)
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
  const parts = tokenize(query.toLowerCase(), false)
  if (parts.length >= 2) {
    const joined = parts.join("").replace(/[\s\-_./]+/g, "")
    if (joined.length >= 4 && joined.length <= 26) add(joined)
  }
  return out.slice(0, 12)
}

/** Pre-compile a longest-first RegExp with word-start boundaries for short Latin
 * tokens (so "ai" highlights "AI Agent" without lighting up "main"/"chain"),
 * and substring matching for CJK, leading-dot (".net"), and long (>=5) tokens
 * so every runSearch hit has a visible highlight. */
export function buildHighlightRegex(terms: string[]): RegExp | null {
  if (terms.length === 0) return null
  const parts = [...terms]
    .sort((a, b) => b.length - a.length)
    .map((t) => {
      const esc = escapeRe(t)
      if (CJK_RE.test(t) || t.startsWith(".") || t.length >= 5) return esc
      return SUPPORTS_LOOKBEHIND ? `(?<![\\p{L}\\p{N}])${esc}` : `\\b${esc}`
    })
  return new RegExp(`(${parts.join("|")})`, "giu")
}
