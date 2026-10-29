import { useEffect, useState } from 'react'
import { api, type Environment } from './api'
import { ErrorBox, useAction, useCommand } from './ui'
import { reasonText, type OracleContext, type Testset } from './testsetModel'
type Receipt = { id: string; testset_revision_id: string; environment_id: string; status: string; created_at: string; result?: { completed: boolean; code?: string; report?: { cases: { id: string; status: string; actual_error?: string; row_count?: number; reason?: string }[] } } }
export function SampleEvaluation({ path, revision, environment, canReview, unchanged, active }: { path: string; revision: Testset | null; environment: Environment | undefined; canReview: boolean; unchanged: boolean; active: boolean }) {
  const [state, setState] = useState<OracleContext | null>(null)
  const [ack, setAck] = useState(false)
  const [history, setHistory] = useState<Receipt[]>([])
  const [detail, setDetail] = useState<{ receipt: Receipt; blocking_reasons: string[] } | null>(null)
  const a = useAction(); const send = useCommand()
  const route = path + '/testset/revisions/' + revision?.id
  async function refresh() {
    setAck(false)
    const context = revision && environment ? await api<OracleContext>(route + '/confirmation-context?environment_id=' + environment.id) : null
    setState(context)
    setHistory(await api<Receipt[]>(path + '/evaluations'))
  }
  useEffect(() => { setState(null); setAck(false); setDetail(null); if (active) void a.run(refresh) }, [path, active, revision?.id, environment?.id])
  useEffect(() => { if (!unchanged) setAck(false) }, [unchanged])
  const ready = !!revision && !!environment && !!state && !state.blocking_reasons.length && unchanged && canReview
  const confirmed = !!state?.confirmation && state.confirmation.fingerprint === state.fingerprint
  async function perform(evaluate: boolean) {
    if (!ready || !revision || !environment || !state) return
    try {
      if (evaluate) {
        const receipt = await send<Receipt>(path + '/evaluations', 'POST', { testset_revision_id: revision.id, environment_id: environment.id, fingerprint: state.fingerprint }, revision.number)
        setDetail(await api(path + '/evaluations/' + receipt.id))
        a.setMessage('樣本評估完成：' + receipt.status)
      } else {
        await send(route + '/confirm', 'POST', { environment_id: environment.id, fingerprint: state.fingerprint, acknowledged: ack }, revision.number)
        a.setMessage('此環境的預期答案已人工確認。')
      }
      await refresh()
    } catch (error) { await refresh(); throw error }
  }
  return <section aria-label="答案確認與樣本評估"><h4>人工確認預期答案</h4><ErrorBox error={a.error}/>{a.message && <p role="status" className="notice">{a.message}</p>}
    <p>先核對已保存的每個案例、來源樣本與預期答案，再確認。目前環境：{environment?.name ?? '尚未選擇'}（{environment?.mode ?? '—'}）。正式模式須由不同自然人確認。</p>
    {!unchanged && <p className="notice">測試集或設計有未保存內容／基準差異，請先保存並核對。</p>}
    {state?.blocking_reasons.map(r => <p className="notice" key={r}>{reasonText(r)}</p>)}
    <button disabled={a.busy || !active} onClick={() => void a.run(refresh)}>核對答案確認狀態</button>
    <label className="checklist"><input type="checkbox" checked={ack} disabled={!ready || a.busy || confirmed} onChange={e => setAck(e.target.checked)}/>我已逐項核對目前環境的樣本與預期答案</label>
    <button disabled={!ready || a.busy || !ack || confirmed} onClick={() => void a.run(() => perform(false))}>{confirmed ? '預期答案已確認' : '確認預期答案'}</button>
    <h4>受控樣本評估</h4><p>只比對手動樣本與已確認答案，不寫入目標資料庫，也不授予 ETL 執行權。</p>
    <p>目前狀態：{state?.evaluation_status ?? 'NOT_RUN'}</p><button disabled={!ready || !confirmed || a.busy} onClick={() => void a.run(() => perform(true))}>執行樣本評估</button>
    <details><summary>樣本評估紀錄</summary>{history.filter(r => r.environment_id === environment?.id).map(r => <p key={r.id}>{new Date(r.created_at).toLocaleString()} · {r.status} <button disabled={a.busy} onClick={() => void a.run(async () => setDetail(await api(path + '/evaluations/' + r.id)))}>查看評估 {r.id.slice(0, 8)}</button></p>)}</details>
    {detail && <section aria-label="樣本評估結果"><h4>評估結果：{detail.receipt.status}</h4>{detail.blocking_reasons.map(r => <p key={r}>{reasonText(r)}</p>)}
      {detail.receipt.result?.report?.cases.map(c => <p key={c.id}>{c.id} · {c.status}{c.actual_error ? ' · ' + c.actual_error : ''}{c.row_count !== undefined ? ' · 輸出 ' + c.row_count + ' 列' : ''}{c.reason ? ' · ' + c.reason : ''}</p>)}
      {detail.receipt.result?.code && <p>{detail.receipt.result.code}</p>}
      <a href={'/api' + path + '/evaluations/' + detail.receipt.id + '/download'}>下載固定評估紀錄</a><details><summary>進階：完整評估證據</summary><pre>{JSON.stringify(detail.receipt, null, 2)}</pre></details>
    </section>}
  </section>
}
