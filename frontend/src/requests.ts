// How the app talks to its server when things go wrong: requests that hang are given up on, a
// read that fails while the server restarts (a release takes a few seconds) is tried again, and
// every failure becomes a sentence a person can act on

// Most answers come in well under a second; uploads of large files get much longer
export const REQUEST_TIMEOUT_MS = 30_000
export const UPLOAD_TIMEOUT_MS = 15 * 60_000

// Reads are tried again after these pauses; writes never are, so nothing is done twice
export const RETRY_DELAYS_MS = [500, 1500]
const RETRY_STATUSES = new Set([502, 503, 504])

export const OFFLINE = "Can't reach Aggie Accessify. Check your connection and try again."
export const TIMED_OUT = 'The server took too long to answer. Try again in a moment.'

export function shouldRetry(status: number): boolean {
  return RETRY_STATUSES.has(status)
}

// What to tell the person for a failed answer, from its body when it has a readable one
export function failureMessage(status: number, body: unknown): { message: string; field: string | null } {
  if (body && typeof body === 'object' && 'detail' in body) {
    const { detail, field } = body as { detail: unknown; field?: unknown }
    const named = typeof field === 'string' ? field : null
    if (typeof detail === 'string' && detail.trim()) return { message: detail, field: named }
    // A list of problems, the way a validation error used to arrive
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0] as { msg?: unknown }
      if (typeof first?.msg === 'string') return { message: `${first.msg}.`, field: named }
    }
  }
  return { message: messageForStatus(status), field: null }
}

export function messageForStatus(status: number): string {
  if (status === 0) return OFFLINE
  if (status === 401) return 'Your session ended. Sign in again.'
  if (status === 403) return "You don't have access to that."
  if (status === 404) return 'That could not be found. It may have been deleted.'
  if (status === 413) return 'That is larger than the server accepts.'
  if (status === 429) return 'Too many requests. Wait a moment and try again.'
  if (status >= 500) return 'Aggie Accessify is having trouble right now. Try again in a minute.'
  return `Something went wrong (error ${status}).`
}

// The server refused a write because the page's CSRF token was missing or stale
export function isCsrfFailure(status: number, message: string): boolean {
  return status === 403 && /csrf|out of date/i.test(message)
}

export async function fetchWithTimeout(
  url: string,
  init: RequestInit,
  timeoutMs: number,
): Promise<Response> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)
  try {
    return await fetch(url, { ...init, signal: controller.signal })
  } finally {
    clearTimeout(timer)
  }
}

export function wait(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

// The body of an answer as JSON, or null when it is not JSON (a proxy's error page, say)
export async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json()
  } catch {
    return null
  }
}
