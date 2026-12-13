export interface Speaker {
  name: string
  company?: string | null
  role?: string | null
}

/** slimmed payloads omit empty fields — every field beyond id/conference/event/title is optional */
export interface Session {
  id: string
  conference: string
  event: { region: string; year: number; label: string }
  title: string
  speakers?: Speaker[]
  abstract?: string
  track?: string | null
  files?: { slides?: string | null; whitepaper?: string | null; tool?: string | null }
  video_url?: string | null
  /** 1 when video_url equals source_url (omitted from payload to save ~600KB) */
  sameVideo?: 1
  source_url?: string | null
}

export interface ConferenceInfo {
  id: string
  name: string
  short_name?: string
  url: string | null
  description?: string | null
}

/** tiny first-paint payload: structure + counts + first 50 talks w/ abstracts */
export interface Manifest {
  version: string
  total: number
  conferences: ConferenceInfo[]
  editions: {
    key: string
    conference: string
    region: string
    year: number
    label: string
    count: number
  }[]
  preview?: Session[]
}

export function editionKey(s: { conference: string; event: { region: string; year: number } }): string {
  return `${s.conference}|${s.event.region}|${s.event.year}`
}

/** Compact hyphen-safe label from manifest metadata (zero hardcoded conference tables). */
export function confShortName(conf?: ConferenceInfo, fallbackId?: string): string {
  const raw = conf?.short_name ?? conf?.name ?? fallbackId ?? ""
  return raw.replace(/\s+/g, "")
}

/** Only allow valid absolute http(s) URLs in external links — guards against
 * javascript:/data: XSS, rejects control chars / hostless "https://", and
 * normalizes raw spaces via URL parsing. */
export function safeHttpUrl(url?: string | null): string | null {
  if (!url) return null
  const trimmed = url.trim()
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed)) return null
  try {
    const parsed = new URL(trimmed)
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null
    return parsed.href
  } catch {
    return null
  }
}
