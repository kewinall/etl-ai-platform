import { useRef, useState, type FormEvent } from 'react'
import { api, type Session } from './api'
import { ErrorBox, Field, useAction } from './ui'

export function Auth({ onLogin, expired }: { onLogin: (session: Session) => void; expired: boolean }) {
  const token = useRef(new URLSearchParams(location.hash.slice(1)).get('activate') ?? '')
  const [activation, setActivation] = useState(Boolean(token.current))
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const a = useAction()
  // Remove the credential from browser history immediately, keeping it only in memory.
  if (location.hash.includes('activate=')) history.replaceState(null, '', location.pathname)
  function submit(event: FormEvent) {
    event.preventDefault()
    void a.run(async () => {
      if (activation) {
        if (Array.from(password).length < 12 || Array.from(password).length > 128) throw new Error('密碼需為 12–128 個字元。')
        if (password !== confirm) throw new Error('兩次密碼不一致。')
        await api('/auth/activate', 'POST', { token: token.current, username, password })
        token.current = ''; setActivation(false); setPassword(''); setConfirm('')
        a.setMessage('帳號設定完成，請使用新密碼登入。')
      } else {
        const session = await api<Session>('/auth/login', 'POST', { username, password })
        setPassword(''); onLogin(session)
      }
    })
  }
  return <main className="auth-shell"><section className="auth-card" aria-labelledby="auth-title">
    <p className="eyebrow">ETL AI PLATFORM · R1</p><h1 id="auth-title">{activation ? '設定帳號與密碼' : '登入工作平台'}</h1>
    <p className="muted">試用平台 · 合成資料 · 受控操作</p>
    {expired && <p className="notice" role="status">登入已失效。當頁編輯內容保留於記憶體；請以原帳號重新登入後核對最新版本。</p>}
    <ErrorBox error={a.error}/>{a.message && <p role="status" className="notice success">{a.message}</p>}
    <form onSubmit={submit}>
      <Field label="帳號"><input autoFocus name="username" autoComplete="username" required pattern="[a-z0-9][a-z0-9_.-]*" maxLength={64} value={username} onChange={e => setUsername(e.target.value)}/></Field>
      <Field label={activation ? '新密碼（12–128 個字元）' : '密碼'}><input name="password" type="password" autoComplete={activation ? 'new-password' : 'current-password'} required value={password} onChange={e => setPassword(e.target.value)}/></Field>
      {activation && <Field label="再次輸入新密碼"><input type="password" autoComplete="new-password" required value={confirm} onChange={e => setConfirm(e.target.value)}/></Field>}
      <button className="primary wide" disabled={a.busy}>{a.busy ? '處理中…' : activation ? '完成帳號設定' : '登入'}</button>
    </form>
    <p className="muted fine">忘記密碼請聯絡平台管理員取得一次性重設連結。HTTP 試用入口限內網使用。</p>
  </section></main>
}
