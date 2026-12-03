// The Cloudflare Worker in front of the app. Requests under /api go to the backend server, so
// the browser only ever talks to one site and its sign-in cookie stays first-party; every
// other request is the built app, served from its static files (wrangler.jsonc).

export interface Env {
  // The backend server, for example https://<server>.cloudapp.azure.com (set in wrangler.jsonc)
  BACKEND_ORIGIN?: string
  ASSETS: { fetch: (request: Request) => Promise<Response> }
}

export async function proxy(request: Request, backendOrigin: string | undefined): Promise<Response> {
  if (!backendOrigin) {
    return new Response('The backend address is not set on this site (BACKEND_ORIGIN).', { status: 503 })
  }
  const incoming = new URL(request.url)
  const target = new URL(incoming.pathname + incoming.search, backendOrigin)
  // Method, headers, cookies and body go as they came; a redirect goes back to the browser
  return fetch(new Request(target, request), { redirect: 'manual' })
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const { pathname } = new URL(request.url)
    if (pathname === '/api' || pathname.startsWith('/api/')) return proxy(request, env.BACKEND_ORIGIN)
    return env.ASSETS.fetch(request)
  },
}
