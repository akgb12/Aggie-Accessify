// Cloudflare Pages runs this for every request under /api and hands it to the backend, so the
// browser only ever talks to one site and its sign-in cookie stays first-party.
// BACKEND_ORIGIN is set on the Pages project, for example https://<server>.cloudapp.azure.com

interface Env {
  BACKEND_ORIGIN?: string
}

export async function onRequest({ request, env }: { request: Request; env: Env }): Promise<Response> {
  if (!env.BACKEND_ORIGIN) {
    return new Response('The backend address is not set on this site (BACKEND_ORIGIN).', { status: 503 })
  }
  const incoming = new URL(request.url)
  const target = new URL(incoming.pathname + incoming.search, env.BACKEND_ORIGIN)
  // Method, headers, cookies and body go as they came; a redirect goes back to the browser
  return fetch(new Request(target, request), { redirect: 'manual' })
}
