import { useEffect, useState } from 'react'
import { api, type Context, type Environment, type Job, type User } from './api'
import { RunOps, type RunCapabilities } from './RunOps'
import { Empty, ErrorBox, Field, useAction, useCommand } from './ui'

type Task = { id: string; job_id: string; kind: string; status: string; sequence: number; purpose: string; environment_id: string; run_id?: string }
type Notice = { id: string; kind: string; created_at: string; read_at: string | null; payload: Record<string, unknown> }
const noticeNames: Record<string, string> = { connection_registered: '環境連線引用已登記', connection_revoked: '環境連線引用已撤銷', run_grant_issued: '一次試用執行授權已建立', run_grant_revoked: '一次試用執行授權已撤銷', p4_reconciliation_requested: '試用工作已申請人工核對', p4_reconciliation_observed: '試用工作已取得獨立核對證據', p4_reconciliation_committed: '試用工作已人工核對結案', project_created: '專案已建立', job_created: '作業已建立', revision_saved: '修訂已保存', draft_saved: '個人草稿已保存', artifact_created: '固定證據已保存', review_submitted: '修訂已送審', review_approved: '修訂已核准', review_returned: '審核已退回', review_reassigned: '審核人已改派', approvals_invalidated: '原核准已失效', todo_due_changed: '待辦期限已變更', todo_overdue: '待辦已逾期', queue_enqueued: '工作已加入佇列', queue_started: '工作已開始', queue_unknown: '工作失聯，等待核對', queue_test_completed: '受控測試已完成', queue_test_reconciled: '失聯測試已核對結束', queue_cancelled: '排隊工作已取消', ai_proposal_requested: 'AI 候選分析已排隊', ai_proposal_created: 'AI 候選建議已保存', ai_proposal_failed: 'AI 候選分析失敗', ai_proposal_paused: 'AI 等待登入或配額恢復', ai_proposal_cancelled: 'AI 候選分析已取消', ai_proposal_retry_requested: 'AI 人工重試已排隊', membership_changed: '專案成員權限已變更', environment_created: '環境已建立', environment_grant_changed: '環境權限已變更' }
const labels: Record<string, string> = { QUEUED: '排隊中', RUNNING: '執行中', UNKNOWN: '失聯待核對', SUCCEEDED: '受控測試完成', FAILED: '已結束（失敗）', PAUSED_AUTH_OR_QUOTA: '等待登入或配額恢復', CANCELLED: '已取消' }

export function Operations({ base, context, environment, user, active }: { base: string; context: Context; environment: Environment | undefined; user: User; active: boolean }) {
  const [tasks, setTasks] = useState<Task[]>([])
  const [jobs, setJobs] = useState<Job[]>([])
  const [jobId, setJobId] = useState('')
  const [kind, setKind] = useState('AI')
  const [paused, setPaused] = useState(false)
  const [capabilities, setCapabilities] = useState<RunCapabilities>({ run_issue: false, p4_queue_binding: false })
  const [reason, setReason] = useState('')
  const a = useAction(); const send = useCommand()
  const executable = context.roles.includes('operator') && context.grants.some(g => g.user_id === user.id && g.environment_id === environment?.id && g.actions.includes('execute'))
  const canReconcileP4 = executable && context.roles.some(role => ['data_reader', 'source_owner'].includes(role))
  async function refresh() {
    const [queue, jobs] = await Promise.all([api<{ items: Task[]; paused: boolean; capabilities: RunCapabilities }>(base + '/queue'), api<Job[]>(base + '/jobs')])
    setTasks(queue.items); setPaused(queue.paused); setCapabilities(queue.capabilities); setJobs(jobs)
  }
  useEffect(() => { if (active) void a.run(refresh) }, [base, active])
  return <><div className="page-head"><div><p className="eyebrow">CONTROLLED OPERATIONS</p><h1>工作佇列</h1><p className="muted">目前提供受控合成測試與 AI 候選分析；Hop 與真實資料寫入尚未就緒。</p></div><button disabled={a.busy} onClick={() => void a.run(refresh)}>更新工作狀態</button></div>
    <ErrorBox error={a.error}/>{a.message && <p className="notice" role="status">{a.message}</p>}{paused && <p className="notice">新派工已暫停，原工作仍保留。</p>}
    {executable && <form className="panel" onSubmit={e => { e.preventDefault(); void a.run(async () => { const job = jobs.find(j => j.id === jobId)!; await send(base + '/queue', 'POST', { job_id: job.id, revision_id: job.head_revision_id, environment_id: environment!.id, kind, purpose: 'CONTROLLED_TEST' }); await refresh(); a.setMessage('合成測試已排隊，等待受控 worker 領取。') }) }}>
      <h2>加入受控測試</h2><div className="grid"><Field label="測試作業"><select required value={jobId} onChange={e => setJobId(e.target.value)}><option value="">選擇已有修訂的作業</option>{jobs.filter(j => j.head_revision_id).map(j => <option key={j.id} value={j.id}>{j.name} · v{j.version}</option>)}</select></Field><Field label="配額類別"><select value={kind} onChange={e => setKind(e.target.value)}><option>AI</option><option>HOP</option></select></Field></div><button disabled={a.busy}>排入合成測試</button>
    </form>}
    <RunOps base={base} context={context} environment={environment} user={user} jobs={jobs} active={active} capabilities={capabilities}/>
    {tasks.filter(t => !environment || t.environment_id === environment.id).map(t => <article className="panel" key={t.id}><h2>{jobs.find(j => j.id === t.job_id)?.name ?? '作業'}</h2><div className="meta"><span className="badge">{t.purpose === 'AI_PROPOSAL' && t.status === 'SUCCEEDED' ? '候選提案已保存' : t.purpose === 'P4_EXECUTION' && t.status === 'SUCCEEDED' ? '試用執行已核對完成' : labels[t.status]}</span><span>{t.kind} 配額</span><span>順序 {t.sequence}</span><span>{t.purpose === 'AI_PROPOSAL' ? 'AI 候選，未核准或執行' : t.purpose === 'P4_EXECUTION' ? t.status === 'SUCCEEDED' ? '本次試用已核對完成' : '本次試用已綁定一次執行授權' : '合成測試，無外部寫入'}</span></div>
      {t.status === 'UNKNOWN' && <p className="notice error">工作已失聯，配額仍保留。不會自動重新執行。{t.purpose === 'AI_PROPOSAL' ? '請由管理員核對模型程序與候選結果。' : t.purpose === 'P4_EXECUTION' ? '請核對外部寫入及 worker 狀態，不能以合成測試程序結案。' : ''}</p>}
      {t.status === 'UNKNOWN' && t.purpose === 'CONTROLLED_TEST' && executable && <form onSubmit={e => { e.preventDefault(); void a.run(async () => { await send(base + '/queue/' + t.id + '/reconcile-test', 'POST', { reason }); await refresh() }) }}><Field label="合成測試核對理由（至少 10 字）"><textarea required minLength={10} value={reason} onChange={e => setReason(e.target.value)}/></Field><p className="fine muted">後端將檢查受控結果表並封鎖舊 worker，結束此測試；不重新派送。</p><button disabled={a.busy}>核對並結束此合成測試</button></form>}
      {t.status === 'UNKNOWN' && t.purpose === 'P4_EXECUTION' && canReconcileP4 &&
        <P4ReconciliationRequest base={base} taskId={t.id} active={active}
          onConfirmed={refresh}/>}
    </article>)}{!tasks.length && <Empty>目前沒有排隊工作。</Empty>}
  </>
}

type P4Request = { requested: boolean; status?: string; reason?: string; created_at?: string;
  task_status: string; proof_id?: string | null; proof_digest?: string | null;
  proof_observed_at?: string | null }

function P4ReconciliationRequest({ base, taskId, active, onConfirmed }: {
  base: string; taskId: string; active: boolean; onConfirmed: () => Promise<void> }) {
  const [record, setRecord] = useState<P4Request | null>(null)
  const [reason, setReason] = useState('')
  const [confirmation, setConfirmation] = useState('')
  const a = useAction(); const send = useCommand()
  const path = base + '/queue/' + taskId + '/reconciliation-p4'
  async function refresh() { setRecord(await api<P4Request>(path)) }
  useEffect(() => { setRecord(null); if (active) void a.run(refresh) }, [path, active])
  return <section className="stack"><ErrorBox error={a.error}/>
    {record === null ? <p role="status">載入人工核對狀態…</p> : record.requested ?
      <><p className="notice" role="status">{record.status === 'VERIFIED_COMMITTED' ?
        '已查驗資料成功寫入，原執行程序已停止；請確認結案。' :
        record.status === 'VERIFIED_ABSENT' ?
        '已封鎖原執行程序，且獨立查驗未發現已提交資料；請確認以失敗結案。本次不會自動重跑。' :
        record.proof_id ? '核對證據已過期，需重新查驗。工作仍標記為失聯，不會重新執行。' :
        '人工核對已申請，等待獨立查驗。工作仍標記為失聯，不會重新執行。'}
        {record.created_at && '申請時間：' + new Date(record.created_at).toLocaleString()}</p>
        {['VERIFIED_COMMITTED', 'VERIFIED_ABSENT'].includes(record.status ?? '') && record.proof_id && record.proof_digest &&
          <form onSubmit={event => { event.preventDefault(); void a.run(async () => {
            await send(path + '/confirm', 'POST', { proof_id: record.proof_id,
              proof_digest: record.proof_digest, reason: confirmation })
            setConfirmation(''); await onConfirmed()
          }) }}><p className="fine muted">請在查驗後五分鐘內確認；逾期須重新查驗。</p>
            <details><summary>查看核對證據</summary><p className="fine muted mono">摘要：{record.proof_digest}</p></details>
            <Field label="人工確認理由（至少 10 字）"><textarea required minLength={10} maxLength={2000}
              value={confirmation} onChange={event => setConfirmation(event.target.value)}/></Field>
            <button disabled={a.busy || confirmation.trim().length < 10}>{record.status === 'VERIFIED_ABSENT' ? '確認未提交並以失敗結案' : '確認已提交並結案'}</button>
          </form>}</> :
      <form onSubmit={event => { event.preventDefault(); void a.run(async () => {
        await send(path, 'POST', { reason }); await refresh(); setReason('')
      }) }}><Field label="人工核對原因（至少 10 字）"><textarea required minLength={10} maxLength={2000}
        value={reason} onChange={event => setReason(event.target.value)}/></Field>
        <p className="fine muted">提交後仍須獨立核對 Vertica 與舊 worker；此操作不會結案、釋放配額或重新執行。</p>
        <button disabled={a.busy || reason.trim().length < 10}>申請人工核對</button></form>}
  </section>
}

export function Notifications({ base, active }: { base: string; active: boolean }) {
  const [items, setItems] = useState<Notice[]>([])
  const a = useAction(); const send = useCommand()
  async function refresh() { setItems(await api<Notice[]>(base + '/notifications')) }
  useEffect(() => { if (active) void a.run(refresh) }, [base, active])
  return <><div className="page-head"><div><p className="eyebrow">ACTIVITY</p><h1>站內通知</h1><p className="muted">通知僅提醒；實際核准與工作狀態以後端為準。</p></div><button disabled={a.busy} onClick={() => void a.run(refresh)}>更新通知</button></div><ErrorBox error={a.error}/>
    {items.map(n => <article key={n.id} className="panel"><h2>{noticeNames[n.kind] ?? '專案活動更新'} {!n.read_at && <span className="badge">未讀</span>}</h2><p className="fine muted">{new Date(n.created_at).toLocaleString()}</p>{typeof n.payload.reason === 'string' && <p>{n.payload.reason}</p>}<details><summary>查看事件紀錄</summary><pre>{JSON.stringify(n.payload, null, 2)}</pre></details>{!n.read_at && <button disabled={a.busy} onClick={() => void a.run(async () => { await send(base + '/notifications/' + n.id + '/read', 'POST', {}); await refresh() })}>標示已讀</button>}</article>)}{!items.length && <Empty>目前沒有通知。</Empty>}
  </>
}
