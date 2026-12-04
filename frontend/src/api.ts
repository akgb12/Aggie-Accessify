import { readCookie } from './account'
import type {
  AccessCode,
  AccountRequest,
  AdminOverview,
  AdminUser,
  FileVersion,
  PasswordReset,
  Preferences,
  Preflight,
  Project,
  Registration,
  RegistrationDetails,
  ResetCode,
  Review,
  Role,
  Run,
  RunCreate,
  SourceText,
  Usage,
  User,
} from './types'
import {
  OFFLINE,
  REQUEST_TIMEOUT_MS,
  RETRY_DELAYS_MS,
  TIMED_OUT,
  UPLOAD_TIMEOUT_MS,
  failureMessage,
  fetchWithTimeout,
  isCsrfFailure,
  messageForStatus,
  readJson,
  shouldRetry,
  wait,
} from './requests'
import { uploadEach, type UploadProgress } from './uploads'

const BASE_URL: string = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000/api'

export class ApiError extends Error {
  status: number
  // The form field the problem is about, when the server names one
  field: string | null

  constructor(status: number, message: string, field: string | null = null) {
    super(message)
    this.status = status
    this.field = field
  }
}

export const AUTH_EXPIRED_EVENT = 'auth:expired'
export const PROJECTS_CHANGED_EVENT = 'projects:changed'

const SAFE_METHODS = new Set(['GET', 'HEAD', 'OPTIONS'])

async function csrfToken(fresh = false): Promise<string> {
  // The session cookie needs a matching token on every write; fetch one if none is set yet, or
  // a new one when the server said the one sent was stale
  let token = fresh ? null : readCookie(document.cookie, 'csrftoken')
  if (!token) {
    try {
      await fetchWithTimeout(`${BASE_URL}/auth/csrf`, { credentials: 'include' }, REQUEST_TIMEOUT_MS)
    } catch {
      // The write that needs it reports the failure
    }
    token = readCookie(document.cookie, 'csrftoken')
  }
  return token ?? ''
}

function unreachable(error: unknown): ApiError {
  const timedOut = error instanceof DOMException && error.name === 'AbortError'
  return new ApiError(0, timedOut ? TIMED_OUT : OFFLINE)
}

async function request<T>(
  path: string,
  init: RequestInit = {},
  timeoutMs = REQUEST_TIMEOUT_MS,
): Promise<T> {
  const method = (init.method ?? 'GET').toUpperCase()
  const safe = SAFE_METHODS.has(method)
  let freshToken = false
  for (let attempt = 0; ; attempt += 1) {
    const headers = new Headers(init.headers)
    if (!safe) headers.set('X-CSRFToken', await csrfToken(freshToken))
    const canRetry = safe && attempt < RETRY_DELAYS_MS.length
    let response: Response
    try {
      response = await fetchWithTimeout(
        `${BASE_URL}${path}`,
        { ...init, method, headers, credentials: 'include' },
        timeoutMs,
      )
    } catch (error) {
      if (canRetry) {
        await wait(RETRY_DELAYS_MS[attempt])
        continue
      }
      throw unreachable(error)
    }
    if (response.ok) {
      if (response.status === 204) return undefined as T
      const body = await readJson(response)
      if (body === null) throw new ApiError(response.status, messageForStatus(502))
      return body as T
    }
    if (canRetry && shouldRetry(response.status)) {
      await wait(RETRY_DELAYS_MS[attempt])
      continue
    }
    const { message, field } = failureMessage(response.status, await readJson(response))
    // A stale CSRF token is fetched again and the write sent once more
    if (!safe && !freshToken && isCsrfFailure(response.status, message)) {
      freshToken = true
      continue
    }
    // A 401 on data calls means the session ended; sign-in and register report their own errors
    if (response.status === 401 && !path.startsWith('/auth/')) {
      window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT))
    }
    throw new ApiError(response.status, message, field)
  }
}

function json(body: unknown, method = 'POST'): RequestInit {
  return {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }
}

export function versionDownloadUrl(projectId: string, versionId: string): string {
  return `${BASE_URL}/projects/${projectId}/versions/${versionId}/download`
}

export function artifactUrl(runId: string, relativePath: string): string {
  return `${BASE_URL}/runs/${runId}/artifact/${encodePath(relativePath)}`
}

// Page image URLs from the backend are absolute paths such as /api/runs/<id>/artifact/pages/...
// A deployed app calls its own /api, so the base may be a path on this site rather than a URL.
export function absoluteUrl(path: string): string {
  const origin = new URL(BASE_URL, window.location.origin).origin
  return path.startsWith('http') ? path : `${origin}${path}`
}

function encodePath(path: string): string {
  return path.split('/').map(encodeURIComponent).join('/')
}

export const api = {
  me: () => request<User>('/auth/me'),
  login: (username: string, password: string) =>
    request<User>('/auth/login', json({ username, password })),
  // Sign-up checks the details first, then asks for the access code
  checkRegistration: (body: RegistrationDetails) =>
    request<{ detail: string }>('/auth/register/check', json(body)),
  register: (body: Registration) => request<User>('/auth/register', json(body)),
  requestPasswordReset: (username: string) =>
    request<{ detail: string }>('/auth/password-reset/request', json({ username })),
  resetPassword: (body: PasswordReset) => request<User>('/auth/password-reset', json(body)),
  logout: () => request<void>('/auth/logout', { method: 'POST' }),
  updateProfile: (patch: {
    first_name?: string
    last_name?: string
    preferences?: Preferences
  }) => request<User>('/auth/me', json(patch, 'PATCH')),
  changePassword: (current_password: string, new_password: string, confirm_password: string) =>
    request<{ detail: string }>(
      '/auth/password',
      json({ current_password, new_password, confirm_password }),
    ),
  usage: () => request<Usage>('/auth/usage'),
  requestUsage: (amount_usd: number) =>
    request<{ detail: string }>('/auth/usage-request', json({ amount_usd: amount_usd.toFixed(2) })),
  withdrawUsageRequest: () =>
    request<{ detail: string }>('/auth/usage-request', { method: 'DELETE' }),
  deleteAllProjects: async () => {
    const result = await request<{ detail: string }>('/auth/projects', { method: 'DELETE' })
    window.dispatchEvent(new Event(PROJECTS_CHANGED_EVENT))
    return result
  },
  deleteAccount: (password: string) =>
    request<{ detail: string }>('/auth/delete', json({ password })),
  renameProject: (id: string, name: string) =>
    request<Project>(`/projects/${id}`, json({ name }, 'PATCH')),
  listProjects: () => request<Project[]>('/projects'),
  createProject: (name: string) => request<Project>('/projects', json({ name })),
  deleteProject: (id: string) => request<void>(`/projects/${id}`, { method: 'DELETE' }),
  getProject: (id: string) => request<Project>(`/projects/${id}`),
  uploadFiles: (id: string, files: File[], onProgress?: (progress: UploadProgress) => void) =>
    uploadEach(
      files,
      (file) => {
        const form = new FormData()
        form.append('files', file)
        return request<Project>(`/projects/${id}/upload`, { method: 'POST', body: form }, UPLOAD_TIMEOUT_MS)
      },
      onProgress,
    ),
  putFile: (id: string, path: string, file: File) => {
    const form = new FormData()
    form.append('file', file)
    return request<Project>(
      `/projects/${id}/files/${encodePath(path)}`,
      { method: 'PUT', body: form },
      UPLOAD_TIMEOUT_MS,
    )
  },
  removeFile: (id: string, path: string) =>
    request<Project>(`/projects/${id}/files/${encodePath(path)}`, { method: 'DELETE' }),
  preflight: (id: string, mainFile?: string | null) => {
    const query = mainFile ? `?main_file=${encodeURIComponent(mainFile)}` : ''
    return request<Preflight>(`/projects/${id}/preflight${query}`)
  },
  targets: (id: string) => request<{ candidates: string[] }>(`/projects/${id}/targets`),
  listRuns: (id: string) => request<Run[]>(`/projects/${id}/runs`),
  createRun: (id: string, payload: RunCreate) =>
    request<Run>(`/projects/${id}/runs`, json(payload)),
  // One run for every deck, Word document and Beamer source in the project
  createRunsForAll: (id: string, payload: Pick<RunCreate, 'effort' | 'fresh'>) =>
    request<Run[]>(`/projects/${id}/runs/all`, json(payload)),
  getRun: (id: string) => request<Run>(`/runs/${id}`),
  // A waiting run never starts; a working one finishes with what it has done
  stopRun: (id: string) => request<Run>(`/runs/${id}/stop`, { method: 'POST' }),
  listVersions: (id: string, path: string) =>
    request<FileVersion[]>(`/projects/${id}/versions?path=${encodeURIComponent(path)}`),
  // Make an earlier version current again; it comes back as the newest version
  restoreVersion: (id: string, versionId: string) =>
    request<FileVersion[]>(`/projects/${id}/versions/${versionId}/restore`, { method: 'POST' }),
  getReview: (id: string) => request<Review>(`/runs/${id}/review`),
  // A web page's current text, and saving what was typed on top of the version it came from
  getSource: (id: string, path: string) =>
    request<SourceText>(`/projects/${id}/source?path=${encodeURIComponent(path)}`),
  saveSource: (id: string, path: string, text: string, baseVersionId: string) =>
    request<FileVersion>(
      `/projects/${id}/source`,
      json({ path, text, base_version_id: baseVersionId }, 'PUT'),
    ),
}

// For admins only; the server refuses everyone else
export const adminApi = {
  overview: () => request<AdminOverview>('/admin/overview'),
  setBudget: (budget_usd: number) =>
    request<AdminOverview>('/admin/budget', json({ budget_usd: budget_usd.toFixed(2) }, 'PUT')),
  users: () => request<AdminUser[]>('/admin/users'),
  setRole: (id: number, role: Role) =>
    request<AdminUser>(`/admin/users/${id}`, json({ role }, 'PATCH')),
  addUsage: (id: number, add_usd: number) =>
    request<{ detail: string }>(`/admin/users/${id}/usage`, json({ add_usd: add_usd.toFixed(2) })),
  makeResetCode: (id: number) =>
    request<ResetCode>(`/admin/users/${id}/reset-code`, { method: 'POST' }),
  accessCodes: () => request<AccessCode[]>('/admin/access-codes'),
  makeAccessCode: () => request<AccessCode>('/admin/access-codes', { method: 'POST' }),
  requests: () => request<AccountRequest[]>('/admin/requests'),
  approveUsage: (id: number, add_usd: number) =>
    request<{ detail: string }>(`/admin/requests/${id}/approve`, json({ add_usd: add_usd.toFixed(2) })),
  dismissRequest: (id: number) =>
    request<{ detail: string }>(`/admin/requests/${id}`, { method: 'DELETE' }),
}
