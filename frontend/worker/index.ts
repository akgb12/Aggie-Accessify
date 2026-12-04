// The Cloudflare Worker in front of the app. Requests under /api go to the backend server, so
// the browser only ever talks to one site and its sign-in cookie stays first-party; every
// other request is the built app, served from its static files (wrangler.jsonc), with the
// security headers in public/_headers.

export interface Env {
  // The backend server, for example https://<server>.cloudapp.azure.com (set in wrangler.jsonc)
  BACKEND_ORIGIN?: string
  // A secret shared with the backend (wrangler secret put ORIGIN_KEY), so the server can tell
  // requests that came through this Worker from ones sent to it directly
  ORIGIN_KEY?: string
  ASSETS: { fetch: (request: Request) => Promise<Response> }
}

// Headers only this Worker may set: a browser sending its own would pose as the Worker
const WORKER_HEADERS = ['X-Origin-Key', 'X-Client-IP', 'X-Request-ID']

// The methods the API uses; anything else is turned away here
const API_METHODS = new Set(['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'])

function problem(status: number, detail: string): Response {
  return new Response(JSON.stringify({ detail }), {
    status,
    headers: { 'Content-Type': 'application/json', ...API_RESPONSE_HEADERS },
  })
}

// The API answers with data and downloads, never a page, so nothing it returns may run
// script, be framed or be read as another type
const API_RESPONSE_HEADERS: Record<string, string> = {
  'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'; sandbox",
  'X-Content-Type-Options': 'nosniff',
  'X-Frame-Options': 'DENY',
  'Referrer-Policy': 'strict-origin-when-cross-origin',
  'Strict-Transport-Security': 'max-age=31536000',
}

export async function proxy(
  request: Request,
  backendOrigin: string | undefined,
  originKey?: string,
): Promise<Response> {
  if (!backendOrigin) {
    return problem(503, 'The backend address is not set on this site (BACKEND_ORIGIN).')
  }
  if (!API_METHODS.has(request.method)) return problem(405, 'That method is not used here.')
  const incoming = new URL(request.url)
  const target = new URL(incoming.pathname + incoming.search, backendOrigin)
  // Method, cookies and body go as they came; a redirect goes back to the browser
  const upstream = new Request(target, request)
  for (const name of WORKER_HEADERS) upstream.headers.delete(name)
  upstream.headers.set('X-Client-IP', request.headers.get('CF-Connecting-IP') ?? '')
  if (originKey) upstream.headers.set('X-Origin-Key', originKey)
  // Cloudflare's id for this request, so the server's logs and error messages use the same one
  const ray = request.headers.get('CF-Ray')
  if (ray) upstream.headers.set('X-Request-ID', ray)
  let response: Response
  try {
    response = await fetch(upstream, { redirect: 'manual' })
  } catch {
    // The server is down or restarting (a release takes a few seconds): say so in the API's
    // own words instead of Cloudflare's error page
    return problem(502, 'Aggie Accessify cannot reach its server right now. Try again in a minute.')
  }
  const secured = new Response(response.body, response)
  for (const [name, value] of Object.entries(API_RESPONSE_HEADERS)) secured.headers.set(name, value)
  return secured
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const { pathname } = new URL(request.url)
    if (pathname === '/api' || pathname.startsWith('/api/')) return proxy(request, env.BACKEND_ORIGIN, env.ORIGIN_KEY)
    return env.ASSETS.fetch(request)
  },
}
