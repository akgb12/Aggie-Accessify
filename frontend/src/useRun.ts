import { useEffect, useRef, useState } from 'react'
import { ApiError, api } from './api'
import { errorMessage } from './errors'
import { withPartKinds } from './format'
import { isFinished } from './status'
import type { Review, Run } from './types'

const POLL_MS = 2000
// A waiting run's place changes slowly, so it is checked less often
const WAITING_POLL_MS = 5000
// After a failed check the pause doubles up to this, so a server that is down is not flooded
export const MAX_POLL_MS = 30_000

// The pause before the next check, given how many checks in a row have failed
export function nextPollMs(failures: number): number {
  return Math.min(POLL_MS * 2 ** failures, MAX_POLL_MS)
}

// A run that is gone or not this person's will not come back by asking again
function isFinal(error: unknown): boolean {
  return error instanceof ApiError && [401, 403, 404].includes(error.status)
}

interface RunState {
  runId: string | null
  run: Run | null
  review: Review | null
  error: string | null
}

const EMPTY: RunState = { runId: null, run: null, review: null, error: null }

// Follow one run until it finishes, loading its review when it succeeds
export function useRun(runId: string | null, onFinished?: () => void): RunState {
  const [state, setState] = useState<RunState>(EMPTY)
  const finished = useRef(onFinished)
  useEffect(() => {
    finished.current = onFinished
  })

  useEffect(() => {
    if (!runId) return
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    let polling = false
    let failures = 0
    let done = false

    function schedule(ms: number) {
      if (timer) clearTimeout(timer)
      timer = setTimeout(() => void poll(), ms)
    }

    async function poll() {
      if (polling || done) return
      polling = true
      try {
        const run = await api.getRun(runId as string)
        if (cancelled) return
        const loaded = run.status === 'succeeded' ? await api.getReview(run.id) : null
        const review = loaded ? withPartKinds(loaded) : null
        if (cancelled) return
        failures = 0
        setState({ runId, run, review, error: null })
        // An older run being brought up to date is followed until its new downloads are in
        const updating = review?.refreshing === true
        if (isFinished(run.status) && !updating) {
          done = true
          finished.current?.()
        } else schedule(run.status === 'queued' ? WAITING_POLL_MS : POLL_MS)
      } catch (e) {
        if (cancelled) return
        setState((current) => ({ ...current, runId, error: errorMessage(e) }))
        // A dropped connection or a server restarting is waited out; the run carries on
        if (isFinal(e)) done = true
        else schedule(nextPollMs(++failures))
      } finally {
        polling = false
      }
    }

    // A tab coming back into view, or a computer waking from sleep, checks at once instead of
    // showing what the run was doing hours ago
    function onVisible() {
      if (document.visibilityState === 'visible' && !done) void poll()
    }

    void poll()
    document.addEventListener('visibilitychange', onVisible)
    window.addEventListener('online', onVisible)
    return () => {
      cancelled = true
      if (timer) clearTimeout(timer)
      document.removeEventListener('visibilitychange', onVisible)
      window.removeEventListener('online', onVisible)
    }
  }, [runId])

  // State belonging to a different run is never shown
  return state.runId === runId ? state : EMPTY
}
