import { useEffect, useState } from 'react'
import { api, type Environment } from './api'
import { Empty, ErrorBox, Field, useAction, useCommand } from './ui'

type Connection = {
  id: string; connection_ref: string; database_name: string;
  endpoint_host: 'vertica-lab'; endpoint_port: 5433;
  credential_state: 'UNPROVISIONED' | 'ACTIVE' | 'REVOKED';
  verified_at: string | null; version: number
}

const labels = {
  UNPROVISIONED: '尚未配置憑證',
  ACTIVE: '已通過最低能力驗證',
  REVOKED: '已撤銷',
}

export function Connections({ base, environment, editable, active }: {
  base: string; environment: Environment | undefined; editable: boolean; active: boolean
}) {
  const [rows, setRows] = useState<Connection[] | null>(null)
  const [ref, setRef] = useState('')
  const [database, setDatabase] = useState('')
  const a = useAction()
  const send = useCommand()
  const path = environment ? base + '/environments/' + environment.id + '/connections' : ''
  async function refresh() { if (path) setRows(await api<Connection[]>(path)) }
  useEffect(() => {
    if (!active || !path) return
    let current = true
    void api<Connection[]>(path).then(result => { if (current) setRows(result) })
      .catch(error => { if (current) a.setError(error) })
    return () => { current = false }
  }, [active, path])
  return <><div className="page-head"><div><p className="eyebrow">UI-09 · CONNECTIONS</p><h1>環境連線</h1>
    <p className="muted">連線代號依目前專案與環境管理；試用連線須先由受控操作員完成雙角色驗證，再由專案管理者啟用。</p></div>
    <button disabled={a.busy || !path} onClick={() => void a.run(refresh)}>更新連線清單</button></div>
    <ErrorBox error={a.error}/>{a.message && <p role="status" className="notice success">{a.message}</p>}
    {!environment ? <Empty>先選擇環境。</Empty> : <>
      <p className="notice">目前環境：{environment.name}（{environment.mode}）。連線引用不代表已通過資料庫測試，也不授權寫入。</p>
      {editable && environment.mode === 'TRIAL' && <form className="panel" onSubmit={event => { event.preventDefault(); void a.run(async () => {
        await send(path, 'POST', { connection_ref: ref, database_name: database })
        setRef(''); setDatabase(''); await refresh(); a.setMessage('連線引用已登記，仍須完成受控雙角色驗證及啟用。')
      }) }}>
        <h2>登記連線引用</h2><div className="grid">
          <Field label="連線代號"><input required pattern="[A-Za-z][A-Za-z0-9_-]{0,63}" maxLength={64} value={ref} onChange={event => setRef(event.target.value)}/></Field>
          <Field label="資料庫名稱"><input required pattern="[A-Za-z_][A-Za-z0-9_]{0,127}" maxLength={128} value={database} onChange={event => setDatabase(event.target.value)}/></Field>
        </div><p className="fine muted">目的地固定為受控的 Vertica lab；畫面不收集密碼。</p>
        <button className="primary" disabled={a.busy}>登記引用</button></form>}
      {editable && environment.mode !== 'TRIAL' && <p className="notice">正式環境連線需待 HTTPS 與雙人核對完成。</p>}
      {rows === null ? <p role="status">載入連線清單…</p> : rows.length === 0 ? <Empty>此環境尚無連線引用。</Empty> :
        <div className="stack">{rows.map(row => <article className="panel" key={row.id}>
          <h2>{row.connection_ref}</h2><div className="meta"><span className="badge">{labels[row.credential_state]}</span>
            <span>資料庫：{row.database_name}</span><span>目的地：{row.endpoint_host}:{row.endpoint_port}</span>
            <span>版本：{row.version}</span></div>
          <p className="fine muted">{row.verified_at ? `最近驗證：${new Date(row.verified_at).toLocaleString()}。最低能力測試不保證整個作業成功。` : '尚未完成最低能力連線測試，不能開始寫入。'}</p>
          {editable && environment.mode === 'TRIAL' && row.credential_state === 'UNPROVISIONED' && row.database_name === 'AIServer' && <>
            <p className="fine muted">請先由受控操作員對此引用完成 runner／verifier 最低能力驗證；驗證證據有效 15 分鐘。啟用後每次寫入仍須重新查核權限與連線狀態。</p>
            <button disabled={a.busy} onClick={() => { if (!window.confirm(`確認啟用連線引用「${row.connection_ref}」？須已有有效的雙角色驗證證據。`)) return
              void a.run(async () => { await send(path + '/' + row.id + '/activate', 'POST', {}, row.version); await refresh(); a.setMessage('連線引用已啟用。') })
            }}>以驗證證據啟用</button>
          </>}
          {editable && row.credential_state !== 'REVOKED' && <button className="danger" disabled={a.busy}
            onClick={() => { if (!window.confirm(`確定撤銷連線引用「${row.connection_ref}」？`)) return
              void a.run(async () => { await send(path + '/' + row.id + '/revoke', 'POST', {}, row.version); await refresh(); a.setMessage('連線引用已撤銷。') })
            }}>撤銷連線引用</button>}
        </article>)}</div>}
    </>}
  </>
}
