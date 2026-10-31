import { useEffect, useRef, useState } from 'react'
import { api, type Context, type Environment, type Job, type Review, type User } from './api'
import { Empty, ErrorBox, Field, useAction, useCommand } from './ui'

export type RunCapabilities = { run_issue: boolean; p4_queue_binding: boolean }
type TrialRun = { id: string; job_id: string; revision_id: string; environment_id: string;
  approval_id: string; candidate_id: string; connection_id: string; requested_by: string;
  grant_state: 'ISSUED' | 'CONSUMED' | 'REVOKED'; grant_expires_at: string;
  task_id?: string; task_status?: string; reconciliation_required?: boolean;
  dispatch_ready: boolean; write_authorized: boolean; created_at: string }
type S4Review = Review & { approval_id: string | null; snapshot: Review['snapshot'] & {
  candidate_id?: string; evaluation_receipt_id?: string; connection_id?: string } }

export function RunOps({ base, context, environment, user, jobs, active, capabilities }: {
  base: string; context: Context; environment: Environment | undefined; user: User; jobs: Job[];
  active: boolean; capabilities: RunCapabilities
}) {
  const [jobId, setJobId] = useState('')
  const [approvals, setApprovals] = useState<S4Review[]>([])
  const [approvalId, setApprovalId] = useState('')
  const [runs, setRuns] = useState<TrialRun[] | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const readEpoch = useRef(0)
  const a = useAction(); const send = useCommand()
  const allowed = context.roles.includes('operator') &&
    context.roles.some(role => ['data_reader', 'source_owner'].includes(role)) &&
    context.grants.some(grant => grant.user_id === user.id &&
      grant.environment_id === environment?.id && grant.actions.includes('execute'))
  const job = jobs.find(item => item.id === jobId)
  const path = jobId ? base + '/jobs/' + jobId + '/runs' : ''
  async function refresh() {
    if (!environment || !job || !path) return
    const epoch = ++readEpoch.current
    const [reviews, saved] = await Promise.all([
      api<S4Review[]>(base + '/reviews'),
      api<TrialRun[]>(path + '?environment_id=' + environment.id),
    ])
    if (epoch !== readEpoch.current) return
    setApprovals(reviews.filter(item => item.stage === 4 && item.status === 'APPROVED' &&
      !item.invalidation_reason && item.approval_id && item.job_id === jobId &&
      item.revision_id === job.head_revision_id && item.environment_id === environment.id))
    setRuns(saved)
  }
  useEffect(() => {
    readEpoch.current += 1
    setRuns(null); setApprovals([]); setApprovalId(''); setConfirmed(false)
    if (active && allowed && jobId && environment) void a.run(refresh)
  }, [base, jobId, job?.head_revision_id, environment?.id, active, allowed])
  const approval = approvals.find(item => item.approval_id === approvalId)
  return <section className="panel"><div className="page-head"><div><h2>一次試用執行確認</h2>
    <p className="muted">S4 核准、固定候選成果、樣本驗證與連線證據綁定同一個 Run。真正寫入仍待 P4 驗收。</p></div>
    <button disabled={a.busy || !allowed || !jobId} onClick={() => void a.run(refresh)}>更新執行確認</button></div>
    <ErrorBox error={a.error}/>{a.message && <p className="notice" role="status">{a.message}</p>}
    {!environment ? <Empty>先選擇環境。</Empty> : !allowed ?
      <p className="notice">查看執行確認需同時具備操作員、資料讀取與目前環境 execute 資格。</p> : <>
      <Field label="作業"><select value={jobId} onChange={event => setJobId(event.target.value)}>
        <option value="">選擇作業</option>{jobs.map(item => <option key={item.id} value={item.id}>{item.name} · v{item.version}</option>)}</select></Field>
      {!capabilities.run_issue && <p className="notice">一次執行授權尚未開放。可核對 S4 與既有 Run；目前不會派工或寫入 Vertica。</p>}
      {jobId && runs === null && <p role="status">載入執行確認…</p>}
      {jobId && approvals.length > 0 && <div className="stack"><h3>目前 S4 核准</h3>
        {approvals.map(item => <p key={item.id} className="fine">候選成果 {item.snapshot.candidate_id?.slice(0, 8) ?? '—'} · 評估 {item.snapshot.evaluation_receipt_id?.slice(0, 8) ?? '—'} · 連線 {item.snapshot.connection_id?.slice(0, 8) ?? '—'} · 審核版本 {item.version}</p>)}
      </div>}
      {jobId && capabilities.run_issue && approvals.length > 0 && <form onSubmit={event => { event.preventDefault(); if (!approval?.approval_id) return
        void a.run(async () => { await send(path, 'POST', { approval_id: approval.approval_id, fingerprint: approval.fingerprint }, approval.version)
          setConfirmed(false); await refresh(); a.setMessage('一次執行確認已保存；是否可派工仍由後端判定。') }) }}>
        <Field label="選擇 S4 核准"><select required value={approvalId} onChange={event => { setApprovalId(event.target.value); setConfirmed(false) }}>
          <option value="">請選擇</option>{approvals.map(item => <option key={item.id} value={item.approval_id ?? ''}>S4 審核版本 {item.version} · {item.fingerprint.slice(0, 12)}</option>)}</select></Field>
        <label className="checklist"><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)}/>
          我已核對 S4、候選成果、測試與連線，確認只申請一次試用執行</label>
        <button className="primary" disabled={a.busy || !approval || !confirmed}>保存一次執行確認</button>
      </form>}
      {runs && (runs.length ? <div className="stack"><h3>執行確認紀錄</h3>{runs.map(run =>
        <RunCard key={run.id} run={run} path={path} base={base} user={user}
          capabilities={capabilities} onDone={refresh}/>)}</div> : <Empty>此作業與環境尚無執行確認。</Empty>)}
    </>}
  </section>
}

function RunCard({ run, path, base, user, capabilities, onDone }: {
  run: TrialRun; path: string; base: string; user: User; capabilities: RunCapabilities;
  onDone: () => Promise<void>
}) {
  const [reason, setReason] = useState('')
  const a = useAction(); const send = useCommand()
  const expired = new Date(run.grant_expires_at).getTime() <= Date.now()
  const owner = run.requested_by === user.id
  return <article className="panel"><h4>Run {run.id.slice(0, 8)}</h4><div className="meta">
    <span className="badge">{run.grant_state === 'REVOKED' ? '已撤銷' : run.grant_state === 'CONSUMED' ? '已使用' : expired ? '授權已逾時' : '尚未使用'}</span>
    <span>作業修訂 {run.revision_id.slice(0, 8)}</span><span>建立 {new Date(run.created_at).toLocaleString()}</span>
    <span>授權到期 {new Date(run.grant_expires_at).toLocaleString()}</span></div>
    <p className="fine">候選成果 {run.candidate_id.slice(0, 8)} · 連線 {run.connection_id.slice(0, 8)} · S4 核准 {run.approval_id.slice(0, 8)}</p>
    <p className="fine">佇列：{run.task_status ?? '尚未排入'}。{run.write_authorized ? '寫入已授權' : '目前沒有寫入授權'}。</p>
    {run.reconciliation_required && <p className="notice error" role="alert">工作可能仍在外部執行。請先核對，不能自動重派或直接釋放配額。</p>}
    {owner && capabilities.p4_queue_binding && run.grant_state === 'ISSUED' && !expired && !run.task_id &&
      <button disabled={a.busy} onClick={() => void a.run(async () => {
        await send(base + '/queue', 'POST', { job_id: run.job_id, revision_id: run.revision_id,
          environment_id: run.environment_id, kind: 'HOP', purpose: 'EXECUTE', run_id: run.id })
        await onDone(); a.setMessage('已排入受控佇列；寫入仍須經 worker 與 grant 檢查。')
      })}>排入試用工作</button>}
    {owner && run.grant_state === 'ISSUED' && <form onSubmit={event => { event.preventDefault()
      if (!window.confirm('確定撤銷這次試用執行授權？已領取的工作仍須人工核對。')) return
      void a.run(async () => { await send(path + '/' + run.id + '/revoke', 'POST', { reason });
        setReason(''); await onDone(); a.setMessage('授權已撤銷。') }) }}>
      <Field label="撤銷原因"><textarea required minLength={10} maxLength={2000} value={reason}
        onChange={event => setReason(event.target.value)}/></Field>
      <button className="danger" disabled={a.busy || reason.trim().length < 10}>撤銷本次授權</button></form>}
    <ErrorBox error={a.error}/>{a.message && <p className="notice" role="status">{a.message}</p>}
  </article>
}
