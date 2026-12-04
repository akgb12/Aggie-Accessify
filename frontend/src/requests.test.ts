import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from './api'
import { failureMessage, isCsrfFailure, messageForStatus, OFFLINE } from './requests'
import { nextPollMs, MAX_POLL_MS } from './useRun'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

describe('failure messages', () => {
  it('uses what the server said, with the field it names', () => {
    expect(failureMessage(400, { detail: 'Enter your first name.', field: 'first_name' })).toEqual({
      message: 'Enter your first name.',
      field: 'first_name',
    })
  })

  it('reads a list of problems, and falls back to plain words for a page that is not JSON', () => {
    expect(failureMessage(422, { detail: [{ msg: 'Field required' }] }).message).toBe('Field required.')
    expect(failureMessage(502, null).message).toBe(messageForStatus(502))
    expect(failureMessage(0, null).message).toBe(OFFLINE)
    expect(failureMessage(418, '<html>').message).toBe('Something went wrong (error 418).')
  })

  it('knows a stale CSRF token from any other refusal', () => {
    expect(isCsrfFailure(403, 'CSRF check Failed')).toBe(true)
    expect(isCsrfFailure(403, 'This page is out of date. Reload it and try again.')).toBe(true)
    expect(isCsrfFailure(403, 'Only admins can do that.')).toBe(false)
  })
})

describe('requests', () => {
  it('tries a read again while the server restarts, and then succeeds', async () => {
    vi.useFakeTimers()
    const answers = [json(503, { detail: 'busy' }), json(502, null), json(200, [])]
    const fetch = vi.fn(async () => answers.shift() as Response)
    vi.stubGlobal('fetch', fetch)
    const projects = api.listProjects()
    await vi.runAllTimersAsync()
    await expect(projects).resolves.toEqual([])
    expect(fetch).toHaveBeenCalledTimes(3)
  })

  it('never sends a write twice when the server fails', async () => {
    vi.stubGlobal('document', { cookie: 'csrftoken=t' })
    const fetch = vi.fn(async () => json(503, { detail: 'busy' }))
    vi.stubGlobal('fetch', fetch)
    await expect(api.createProject('Lecture')).rejects.toBeInstanceOf(ApiError)
    expect(fetch).toHaveBeenCalledTimes(1)
  })

  it('gets a fresh CSRF token once when the one it sent was stale', async () => {
    vi.stubGlobal('document', { cookie: 'csrftoken=old' })
    const calls: string[] = []
    vi.stubGlobal('fetch', async (url: string) => {
      calls.push(url)
      if (url.endsWith('/auth/csrf')) return json(200, { detail: 'ok' })
      return calls.length === 1 ? json(403, { detail: 'CSRF check Failed' }) : json(201, { id: 'p' })
    })
    await expect(api.createProject('Lecture')).resolves.toEqual({ id: 'p' })
    expect(calls.filter((url) => url.endsWith('/projects'))).toHaveLength(2)
  })

  it('says the connection is down in words when nothing answers', async () => {
    vi.useFakeTimers()
    vi.stubGlobal('fetch', async () => {
      throw new TypeError('Failed to fetch')
    })
    const me = api.me().catch((error: unknown) => error)
    await vi.runAllTimersAsync()
    const error = (await me) as ApiError
    expect(error.status).toBe(0)
    expect(error.message).toBe(OFFLINE)
  })
})

describe('following a run', () => {
  it('waits longer after each failed check, up to a limit', () => {
    expect(nextPollMs(1)).toBe(4000)
    expect(nextPollMs(2)).toBe(8000)
    expect(nextPollMs(10)).toBe(MAX_POLL_MS)
  })
})
