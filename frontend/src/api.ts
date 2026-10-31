export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details: Record<string, unknown>, public requestId: string) { super(message) }
}

// A logical command keeps its key across a network retry. Credentials are never
// persisted in localStorage, URLs, logs or a client-side command ledger.
export function commandKey(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  return Array.from(bytes, n => n.toString(16).padStart(2, '0')).join('')
}

export async function api<T>(path: string, method = 'GET', body?: unknown, options: { key?: string; version?: number; binary?: boolean } = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (method !== 'GET') {
    headers['Content-Type'] = options.binary ? 'application/octet-stream' : 'application/json'
    headers['Idempotency-Key'] = options.key ?? commandKey()
    headers['X-CSRF-Token'] = decodeURIComponent(document.cookie.split('; ').find(c => c.startsWith('etl_csrf='))?.split('=')[1] ?? '')
  }
  if (options.version !== undefined) headers['If-Match'] = `"${options.version}"`
  let response: Response
  try {
    response = await fetch('/api' + path, { method, headers, credentials: 'same-origin', body: body === undefined ? undefined : options.binary ? body as BodyInit : JSON.stringify(body) })
  } catch {
    throw new ApiError(0, 'NETWORK_ERROR', '連線中斷。內容仍保留，請確認連線後重試原操作。', {}, '')
  }
  const result = await response.json()
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith('/auth/')) window.dispatchEvent(new Event('session-expired'))
    const e = result.error ?? {}
    throw new ApiError(response.status, e.code ?? 'REQUEST_FAILED', e.message ?? '操作失敗。', e.details ?? {}, e.request_id ?? '')
  }
  return result as T
}

export type User = { id: string; username: string; person_id: string; active: boolean; is_admin: boolean; eligible_roles: string[] }
export type Session = { user: User; mode: string; csrf_token: string }
export type Project = { id: string; name: string }
export type Environment = { id: string; name: string; mode: string }
export type Job = { id: string; name: string; version: number; head_revision_id: string | null }
export type Revision = { id: string; number: number; digest: string; spec: Record<string, unknown> }
export type Member = { user_id: string; username: string; roles: string[]; eligible_roles: string[] }
export type Context = { roles: string[]; members: Member[]; grants: { environment_id: string; user_id: string; actions: string[] }[] }
export type Review = { id: string; job_id: string; revision_id: string; stage: number; environment_id: string; mode: string; status: string; version: number; assigned_to: string; submitted_by: string; approval_id?: string | null; fingerprint: string; invalidation_reason: string | null; return_reason: string | null; return_items: string[] | null; snapshot: { revision_digest: string; design_revision_id?: string; design_digest?: string; preview_digest?: string; candidate_id?: string; candidate_hpl_sha256?: string; evaluation_receipt_id?: string; evaluation_digest?: string; connection_id?: string; connection_ref?: string; connection_version?: number; evidence: { artifact_id: string; digest: string; kind: string }[] } }
