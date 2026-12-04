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

  it('says who is asking and that it came through here, and lets no browser claim either', async () => {
    const seen: Request[] = []
    vi.stubGlobal('fetch', async (request: Request) => {
      seen.push(request)
      return new Response('{}')
    })
    const browser = new Request('https://app.example/api/auth/login', {
      method: 'POST',
      headers: { 'CF-Connecting-IP': '203.0.113.7', 'X-Client-IP': '10.0.0.1', 'X-Origin-Key': 'guess' },
    })
    await proxy(browser.clone(), 'https://backend.example', 'shared-secret')
    await proxy(browser.clone(), 'https://backend.example')
    const [withKey, withoutKey] = seen
    expect(withKey.headers.get('X-Client-IP')).toBe('203.0.113.7')
    expect(withKey.headers.get('X-Origin-Key')).toBe('shared-secret')
    expect(withoutKey.headers.get('X-Client-IP')).toBe('203.0.113.7')
    expect(withoutKey.headers.has('X-Origin-Key')).toBe(false)
  })

  it('answers in JSON when the server cannot be reached, and turns away unused methods', async () => {
    vi.stubGlobal('fetch', async () => {
      throw new TypeError('connection refused')
    })
    const down = await proxy(new Request('https://app.example/api/projects'), 'https://backend.example')
    expect(down.status).toBe(502)
    expect((await down.json()).detail).toContain('cannot reach its server')
    const odd = await proxy(new Request('https://app.example/api/projects', { method: 'PROPFIND' }), 'https://backend.example')
    expect(odd.status).toBe(405)
  })

  it('passes Cloudflare\'s request id on, never one the browser made up', async () => {
    const seen: Request[] = []
    vi.stubGlobal('fetch', async (request: Request) => {
      seen.push(request)
      return new Response('{}')
    })
    await proxy(
      new Request('https://app.example/api/auth/me', { headers: { 'CF-Ray': '8f1c2d3e4a5b-DFW', 'X-Request-ID': 'made-up' } }),
      'https://backend.example',
    )
    await proxy(new Request('https://app.example/api/auth/me', { headers: { 'X-Request-ID': 'made-up' } }), 'https://backend.example')
    expect(seen[0].headers.get('X-Request-ID')).toBe('8f1c2d3e4a5b-DFW')
    expect(seen[1].headers.has('X-Request-ID')).toBe(false)
  })

  it('keeps anything the API returns from running as a page or being framed', async () => {
    vi.stubGlobal('fetch', async () => new Response('<script>alert(1)</script>', { headers: { 'Content-Type': 'text/html' } }))
    const response = await proxy(new Request('https://app.example/api/runs/1/artifact/a.html'), 'https://backend.example')
    expect(response.headers.get('Content-Security-Policy')).toContain('sandbox')
    expect(response.headers.get('X-Content-Type-Options')).toBe('nosniff')
    expect(response.headers.get('X-Frame-Options')).toBe('DENY')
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
