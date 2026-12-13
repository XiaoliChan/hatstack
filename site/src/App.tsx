import { useEffect, useMemo, useState } from "react"
import { FilterSidebar, type EditionGroup, type Filters } from "@/components/FilterSidebar"
import { ResultRow } from "@/components/ResultRow"
import { SearchBox } from "@/components/SearchBox"
import { ThemeToggle } from "@/components/ThemeToggle"
import { buildHighlightRegex, buildIndex, queryTerms, runSearch } from "@/lib/search"
import {
  confShortName,
  editionKey,
  type Manifest,
  type Session,
} from "@/lib/types"

const PAGE = 50

export default function App() {
  const [manifest, setManifest] = useState<Manifest | null>(null)
  const [sessions, setSessions] = useState<Session[] | null>(null)
  const [abstracts, setAbstracts] = useState<string[] | null>(null)
  const [loadError, setLoadError] = useState(false)
  const [query, setQuery] = useState(
    () => new URLSearchParams(window.location.search).get("q") ?? ""
  )
  const [debounced, setDebounced] = useState(() => query.trim())
  const [hasSearched, setHasSearched] = useState(() => Boolean(query.trim()))
  const [filters, setFilters] = useState<Filters>({ edition: null })
  const [page, setPage] = useState(1)
  const [showFilters, setShowFilters] = useState(false)

  // tier 1: tiny manifest (~30KB gz) — header, sidebar AND first 50 talks render immediately
  useEffect(() => {
    const ac = new AbortController()
    fetch(`${import.meta.env.BASE_URL}manifest.json?t=${Date.now()}`, { signal: ac.signal })
      .then((r) => {
        if (!r.ok) throw new Error(String(r.status))
        return r.json()
      })
      .then(setManifest)
      .catch((e) => {
        if (e?.name !== "AbortError") setLoadError(true)
      })
    return () => ac.abort()
  }, [])

  // tier 2: lightweight metadata for all 14k+ talks (~1.1MB gz, immutable cached)
  // tier 3: index-aligned full abstracts (~3.2MB gz) fetched silently afterwards
  useEffect(() => {
    if (!manifest) return
    const ac = new AbortController()
    const vtag = manifest.version.replace(/:/g, "")
    fetch(`${import.meta.env.BASE_URL}sessions-v${vtag}.json`, { signal: ac.signal })
      .then((r) => {
        if (!r.ok) throw new Error(String(r.status))
        return r.json()
      })
      .then((data: Session[]) => {
        setSessions(data)
        // Tier 3 is optional progressive enhancement: failures silently degrade
        // to metadata-only mode without polluting loadError.
        fetch(`${import.meta.env.BASE_URL}abstracts-v${vtag}.json`, { signal: ac.signal })
          .then((r) => (r.ok ? r.json() : null))
          .then((abs: string[] | null) => {
            if (abs) setAbstracts(abs)
          })
          .catch(() => {})
      })
      .catch((e) => {
        if (e?.name !== "AbortError") setLoadError(true)
      })
    return () => ac.abort()
  }, [manifest])

  useEffect(() => {
    const t = setTimeout(() => setDebounced(query.trim()), 200)
    return () => clearTimeout(t)
  }, [query])

  useEffect(() => {
    if (debounced) setHasSearched(true)
    const params = new URLSearchParams(window.location.search)
    if (debounced) params.set("q", debounced)
    else params.delete("q")
    const qs = params.toString()
    const hash = window.location.hash
    window.history.replaceState(
      null,
      "",
      qs ? `${window.location.pathname}?${qs}${hash}` : `${window.location.pathname}${hash}`
    )
    setPage(1)
  }, [debounced])

  useEffect(() => setPage(1), [filters])

  // Lazy search index: 0ms CPU on initial open; latched once user searches so
  // clearing the input never tears down and rebuilds the index.
  const index = useMemo(
    () => (sessions && hasSearched ? buildIndex(sessions, abstracts) : null),
    [sessions, abstracts, hasSearched]
  )
  const previewAbstractById = useMemo(() => {
    const map = new Map<string, string>()
    for (const s of manifest?.preview ?? []) {
      if (s.abstract) map.set(s.id, s.abstract)
    }
    return map
  }, [manifest])
  const sessionIndexById = useMemo(() => {
    if (!sessions) return null
    const map = new Map<string, number>()
    for (let i = 0; i < sessions.length; i++) map.set(sessions[i].id, i)
    return map
  }, [sessions])

  const confShortById = useMemo(() => {
    const map = new Map<string, string>()
    for (const c of manifest?.conferences ?? []) {
      map.set(c.id, confShortName(c, c.id))
    }
    return map
  }, [manifest])

  const groups = useMemo<EditionGroup[]>(() => {
    if (!manifest) return []
    const byConf = new Map<string, typeof manifest.editions>()
    for (const e of manifest.editions) {
      const list = byConf.get(e.conference) ?? []
      list.push(e)
      byConf.set(e.conference, list)
    }
    const out: EditionGroup[] = []
    for (const conf of manifest.conferences) {
      const list = byConf.get(conf.id)
      if (!list) continue
      out.push({
        conf,
        editions: list.map((e) => ({ key: e.key, label: e.label, count: e.count })),
        count: list.reduce((n, e) => n + e.count, 0),
      })
    }
    return out
  }, [manifest])

  // Show manifest.preview (first 50 talks w/ abstracts) immediately while full sessions load
  const preview = manifest?.preview ?? null
  const results = useMemo(() => {
    if (!sessions) {
      if (!debounced && !filters.edition && preview) return preview
      return []
    }
    const edition = filters.edition
    const pool = edition
      ? sessions.filter((s) =>
          edition.includes("|") ? editionKey(s) === edition : s.conference === edition
        )
      : sessions
    if (!debounced) return pool
    if (!index || !sessionIndexById || pool.length === 0) return []
    const allowed = edition ? new Set(pool.map((s) => s.id)) : undefined
    return runSearch(index, debounced, allowed)
      .map((h) => {
        const idx = sessionIndexById.get(h.id)
        return idx !== undefined ? sessions[idx] : undefined
      })
      .filter((s): s is Session => !!s)
  }, [sessions, sessionIndexById, preview, filters, debounced, index])

  const highlightRe = useMemo(
    () => buildHighlightRegex(queryTerms(debounced)),
    [debounced]
  )

  const totalPages = Math.max(1, Math.ceil(results.length / PAGE))
  const currentPage = Math.min(page, totalPages)
  const pageRows = results.slice((currentPage - 1) * PAGE, currentPage * PAGE)
  const pageNumbers = useMemo(() => {
    const nums: (number | "…")[] = []
    for (let i = 1; i <= totalPages; i++) {
      if (i <= 2 || i > totalPages - 2 || Math.abs(i - currentPage) <= 1) nums.push(i)
      else if (nums[nums.length - 1] !== "…") nums.push("…")
    }
    return nums
  }, [currentPage, totalPages])

  const yearRange = useMemo(() => {
    const ys = (manifest?.editions ?? []).map((e) => e.year).filter((y) => y > 0)
    return ys.length ? `${Math.min(...ys)}–${Math.max(...ys)}` : ""
  }, [manifest])

  // Resolve abstract text for a visible row (preview rows carry inline abstracts;
  // full archive rows read from Tier 3 abstracts, falling back to manifest.preview
  // while Tier 3 is still in flight so the initial 50 rows never flash/collapse)
  const abstractFor = (s: Session): string | undefined => {
    if (s.abstract) return s.abstract
    if (abstracts && sessionIndexById) {
      const idx = sessionIndexById.get(s.id)
      if (idx !== undefined) return abstracts[idx] || undefined
    }
    return previewAbstractById.get(s.id)
  }

  return (
    <div className="min-h-dvh bg-background text-foreground">
      <div className="mx-auto max-w-6xl px-5 md:px-8">
        <header className="flex items-center justify-between gap-4 pt-8 pb-2">
          <h1 className="text-[15px] font-bold tracking-tight">hatstack</h1>
          <div className="flex items-center gap-2">
            <a
              href="https://xiaolichan.github.io/"
              title="XiaoliChan's homepage"
              className="inline-flex items-center gap-1.5 h-8 px-3 rounded-md border border-line text-[13px] text-muted-foreground hover:text-foreground hover:border-foreground/40 transition-colors"
            >
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="m3 9 9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
                <path d="M9 22V12h6v10" />
              </svg>
              home
            </a>
            <ThemeToggle />
          </div>
        </header>
        <p className="text-[13px] text-muted-foreground pb-6">
          {manifest ? (
            <>
              every security conference, one search box · {manifest.total.toLocaleString()} talks
              {yearRange && ` · ${yearRange}`}
            </>
          ) : loadError ? (
            "Couldn't load manifest.json"
          ) : (
            "Loading…"
          )}
        </p>

        <SearchBox value={query} onChange={setQuery} />

        <button
          type="button"
          onClick={() => setShowFilters((v) => !v)}
          className="mt-4 lg:hidden text-[13px] text-muted-foreground underline underline-offset-4 hover:text-foreground"
        >
          {showFilters ? "hide filters" : "filters"}
        </button>

        <div className="mt-4 lg:grid lg:grid-cols-[240px_1fr] lg:gap-10">
          {manifest && (
            <FilterSidebar
              filters={filters}
              setFilters={setFilters}
              groups={groups}
              resultCount={sessions ? results.length : manifest.total}
              total={manifest.total}
              className={`${showFilters ? "block mb-6" : "hidden"} lg:block lg:sticky lg:top-6 lg:self-start lg:max-h-[calc(100dvh-5rem)] lg:overflow-y-auto sidebar-scroll pr-1`}
            />
          )}

          <main>
            {loadError && (
              <p className="py-10 text-sm text-muted-foreground">
                Couldn't load the dataset. Refresh the page, or check the{" "}
                <a
                  className="underline underline-offset-4"
                  href="https://github.com/XiaoliChan/hatstack"
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  repository
                </a>
                .
              </p>
            )}
            {manifest && !sessions && !loadError && (debounced || filters.edition || !preview) && (
              <p className="py-10 text-sm text-muted-foreground">
                Loading {manifest.total.toLocaleString()} talks…
              </p>
            )}
            {sessions && results.length === 0 && (debounced || filters.edition) && (
              <div className="py-10 text-sm text-muted-foreground">
                <p>No talks match {debounced ? `“${debounced}”` : "these filters"}.</p>
                <button
                  type="button"
                  className="mt-2 underline underline-offset-4 hover:text-foreground"
                  onClick={() => {
                    setQuery("")
                    setDebounced("")
                    setFilters({ edition: null })
                  }}
                >
                  reset search and filters
                </button>
              </div>
            )}
            {pageRows.map((s) => (
              <ResultRow
                key={s.id}
                s={s}
                abstract={abstractFor(s)}
                highlightRe={highlightRe}
                confShort={confShortById.get(s.conference) ?? s.conference}
              />
            ))}
            {totalPages > 1 && (
              <nav className="flex items-center justify-center gap-2 py-8" aria-label="Pagination">
                <button
                  type="button"
                  disabled={currentPage <= 1}
                  onClick={() => {
                    setPage((p) => Math.max(1, p - 1))
                    window.scrollTo({ top: 0 })
                  }}
                  className="h-8 px-3 rounded-md border border-line text-[13px] text-muted-foreground hover:text-foreground hover:border-foreground/40 transition-colors disabled:opacity-30 disabled:pointer-events-none"
                >
                  prev
                </button>
                {pageNumbers.map((n, i) =>
                  n === "…" ? (
                    <span key={`e${i}`} className="text-muted-foreground/60 text-[13px] px-1">
                      …
                    </span>
                  ) : (
                    <button
                      key={n}
                      type="button"
                      onClick={() => {
                        setPage(n)
                        window.scrollTo({ top: 0 })
                      }}
                      aria-current={n === currentPage ? "page" : undefined}
                      className={
                        "h-8 min-w-8 px-2 rounded-md text-[13px] tabular-nums transition-colors " +
                        (n === currentPage
                          ? "bg-foreground text-background"
                          : "border border-line text-muted-foreground hover:text-foreground hover:border-foreground/40")
                      }
                    >
                      {n}
                    </button>
                  )
                )}
                <button
                  type="button"
                  disabled={currentPage >= totalPages}
                  onClick={() => {
                    setPage((p) => Math.min(totalPages, p + 1))
                    window.scrollTo({ top: 0 })
                  }}
                  className="h-8 px-3 rounded-md border border-line text-[13px] text-muted-foreground hover:text-foreground hover:border-foreground/40 transition-colors disabled:opacity-30 disabled:pointer-events-none"
                >
                  next
                </button>
              </nav>
            )}
          </main>
        </div>

        <footer className="mt-16 pb-10 text-xs leading-relaxed text-muted-foreground/70">
          <p>
            Talks and materials belong to their authors and the conferences. This index links to
            official files; the code is CC0.
          </p>
          <p className="mt-1">
            <a
              className="underline underline-offset-4 hover:text-muted-foreground"
              href="https://github.com/XiaoliChan/hatstack"
              target="_blank"
              rel="noopener noreferrer"
            >
              Source &amp; crawler
            </a>
            {manifest && ` · dataset ${manifest.version}`}
          </p>
        </footer>
      </div>
    </div>
  )
}
