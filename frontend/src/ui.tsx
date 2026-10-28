import { cloneElement, isValidElement, useId, useRef, useState, type ReactElement, type ReactNode } from 'react'
import { api, ApiError, commandKey } from './api'

export function ErrorBox({ error }: { error: unknown }) {
  if (!error) return null
  return <div className="notice error" role="alert">{error instanceof Error ? error.message : String(error)}
    {error instanceof ApiError && <small>{error.code}{error.requestId && ` · 追蹤編號 ${error.requestId}`}</small>}
  </div>
}
export function Field({ label, children }: { label: string; children: ReactNode }) {
  const id = useId()
  return <div className="field"><label htmlFor={id}>{label}</label>{isValidElement(children) ? cloneElement(children as ReactElement<{ id: string }>, { id }) : children}</div>
}
export function Empty({ children }: { children: ReactNode }) { return <p className="empty">{children}</p> }
export function useAction() {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [message, setMessage] = useState('')
  async function run(action: () => Promise<void>) {
    if (busy) return
    setBusy(true); setError(null); setMessage('')
    try { await action() } catch (e) { setError(e) } finally { setBusy(false) }
  }
  return { busy, error, setError, message, setMessage, run }
}

export function useCommand() {
  const pending = useRef<{ signature: string; key: string } | null>(null)
  return async function send<T>(path: string, method: string, body: unknown, version?: number): Promise<T> {
    const signature = JSON.stringify([path, method, body, version])
    if (pending.current?.signature !== signature) pending.current = { signature, key: commandKey() }
    const result = await api<T>(path, method, body, { key: pending.current.key, version })
    pending.current = null
    return result
  }
}
