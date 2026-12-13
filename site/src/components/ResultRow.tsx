import { useState } from "react"
import { safeHttpUrl, type Session } from "@/lib/types"

function Highlight({ text, regex }: { text: string; regex: RegExp | null }) {
  if (!text) return null
  if (!regex) return <>{text}</>
  // Odd indices from String.prototype.split(capturingRegex) are exact matches
  const parts = text.split(regex)
  return (
    <>
      {parts.map((p, i) =>
        i % 2 === 1 ? <mark key={i}>{p}</mark> : p ? <span key={i}>{p}</span> : null
      )}
    </>
  )
}

function FileLink({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="underline underline-offset-4 decoration-line hover:decoration-foreground transition-colors"
    >
      {children}
    </a>
  )
}

export function ResultRow({
  s,
  abstract,
  highlightRe,
  confShort,
}: {
  s: Session
  abstract?: string
  highlightRe: RegExp | null
  confShort: string
}) {
  const [expanded, setExpanded] = useState(false)
  const speakerLine = (s.speakers ?? [])
    .filter((p) => p?.name)
    .map((p) => (p.company ? `${p.name} (${p.company})` : p.name))
    .join("; ")
  const absText = abstract ?? s.abstract ?? ""
  const long = absText.length > 320
  // classification badge: {Conference}-{Region}-{Year} (region only where it
  // is a real distinction, i.e. Black Hat editions)
  const regionTag = s.event.label.match(/^(US|EU|Asia)-/)?.[1]
  const badge = [confShort, regionTag, s.event.year > 0 ? s.event.year : null]
    .filter(Boolean)
    .join("-")

  const sourceUrl = safeHttpUrl(s.source_url)
  const slidesUrl = safeHttpUrl(s.files?.slides)
  const whitepaperUrl = safeHttpUrl(s.files?.whitepaper)
  const toolUrl = safeHttpUrl(s.files?.tool)
  const videoUrl = safeHttpUrl(s.sameVideo ? s.source_url : s.video_url)

  return (
    <article className="py-5 border-b border-line">
      <div className="flex items-baseline justify-between gap-4">
        <h3 className="text-[15px] font-semibold leading-snug">
          {sourceUrl ? (
            <a
              href={sourceUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="hover:underline underline-offset-4 decoration-transparent hover:decoration-foreground transition-colors"
            >
              <Highlight text={s.title} regex={highlightRe} />
            </a>
          ) : (
            <Highlight text={s.title} regex={highlightRe} />
          )}
        </h3>
        <span className="shrink-0 rounded-md border border-line px-2 py-0.5 text-xs font-medium text-muted-foreground tabular-nums">
          {badge}
        </span>
      </div>
      {speakerLine && (
        <p className="mt-1 text-[13px] text-muted-foreground">
          <Highlight text={speakerLine} regex={highlightRe} />
        </p>
      )}
      {absText && (
        <p
          className={
            "mt-2 text-[13.5px] leading-relaxed text-abstract " +
            (expanded || !long ? "" : "line-clamp-3")
          }
        >
          <Highlight text={absText} regex={highlightRe} />
        </p>
      )}
      {(slidesUrl || whitepaperUrl || toolUrl || videoUrl || long) && (
        <p className="mt-2.5 flex flex-wrap items-baseline gap-x-5 gap-y-1 text-[13px]">
          {slidesUrl && <FileLink href={slidesUrl}>Slides</FileLink>}
          {whitepaperUrl && <FileLink href={whitepaperUrl}>Whitepaper</FileLink>}
          {toolUrl && <FileLink href={toolUrl}>Tool</FileLink>}
          {videoUrl && <FileLink href={videoUrl}>Video</FileLink>}
          {long && (
            <button
              type="button"
              className="text-muted-foreground underline underline-offset-4 hover:text-foreground"
              onClick={() => setExpanded((v) => !v)}
            >
              {expanded ? "less" : "more"}
            </button>
          )}
        </p>
      )}
    </article>
  )
}
