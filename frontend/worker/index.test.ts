import { afterEach, describe, expect, it, vi } from 'vitest'
import worker, { proxy } from './index'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('the /api pass-through', () => {
  it('says plainly when the backend address is missing', async () => {
    const response = await proxy(new Request('https://app.example/api/health'), undefined)
    expect(response.status).toBe(503)
  })

  it('hands the request to the backend as it came, path, query, method, cookie and body', async () => {
    const seen: Request[] = []
    vi.stubGlobal('fetch', async (request: Request, init?: RequestInit) => {
      seen.push(request)
      expect(init?.redirect).toBe('manual')
      return new Response('{"ok":true}', { status: 201, headers: { 'Set-Cookie': 'sessionid=abc; Path=/' } })
    })
    const response = await proxy(
      new Request('https://app.example/api/projects?page=2', {
        method: 'POST',
        headers: { Cookie: 'csrftoken=t', 'X-CSRFToken': 't', 'Content-Type': 'application/json' },
        body: '{"name":"Lecture"}',
      }),
      'https://backend.example',
    )
    expect(response.status).toBe(201)
    expect(response.headers.get('Set-Cookie')).toContain('sessionid=abc')
    const [forwarded] = seen
    expect(forwarded.url).toBe('https://backend.example/api/projects?page=2')
    expect(forwarded.method).toBe('POST')
    expect(forwarded.headers.get('Cookie')).toBe('csrftoken=t')
    expect(forwarded.headers.get('X-CSRFToken')).toBe('t')
    expect(await forwarded.text()).toBe('{"name":"Lecture"}')
  })
})

describe('the worker', () => {
  const assets = { fetch: vi.fn(async () => new Response('<!doctype html>', { status: 200 })) }

  it('serves the app for any page that is not the API', async () => {
    const response = await worker.fetch(new Request('https://app.example/projects/7'), { ASSETS: assets })
    expect(await response.text()).toBe('<!doctype html>')
    expect(assets.fetch).toHaveBeenCalledOnce()
  })

  it('sends /api requests to the backend, and only those', async () => {
    const seen: string[] = []
    vi.stubGlobal('fetch', async (request: Request) => {
      seen.push(request.url)
      return new Response('{}')
    })
    const env = { ASSETS: assets, BACKEND_ORIGIN: 'https://backend.example' }
    await worker.fetch(new Request('https://app.example/api/health'), env)
    await worker.fetch(new Request('https://app.example/apiary'), env)
    expect(seen).toEqual(['https://backend.example/api/health'])
  })
})
