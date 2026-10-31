import { useEffect, useState } from 'react'
import { api, type Context, type Environment, type Job, type Review, type Revision, type User } from './api'
import { DesignPreview, type DesignVersion } from './DesignPreview'
import { Empty, ErrorBox, Field, useAction, useCommand } from './ui'

const names: Record<string, string> = { PENDING: '待審核', APPROVED: '已核准', RETURNED: '已退回', SUPERSEDED: '已被新修訂取代' }
export function Reviews({ base, context, environment, user, active }: { base: string; context: Context; environment: Environment | undefined; user: User; active: boolean }) {
  const [items, setItems] = useState<Review[]>([])
  const [jobs, setJobs] = useState<Job[]>([])
  const [filter, setFilter] = useState('PENDING')
  const a = useAction()
  async function refresh() { const [reviews, jobs] = await Promise.all([api<Review[]>(base + '/reviews'), api<Job[]>(base + '/jobs')]); setItems(reviews); setJobs(jobs) }
  useEffect(() => { if (active) void a.run(refresh) }, [base, active])
  const visible = items.filter(r => (!environment || r.environment_id === environment.id) && (!filter || r.status === filter))
  return <><div className="page-head"><div><p className="eyebrow">REVIEW CENTER</p><h1>審核中心</h1><p className="muted">先核對修訂、證據與環境，再進行人工決定。</p></div><button disabled={a.busy} onClick={() => void a.run(refresh)}>更新審核清單</button></div>
    <ErrorBox error={a.error}/><Field label="顯示狀態"><select value={filter} onChange={e => setFilter(e.target.value)}><option value="">全部狀態</option>{Object.entries(names).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
    {visible.map(item => <ReviewCard key={item.id + ':' + item.version} item={item} base={base} context={context} user={user} job={jobs.find(j => j.id === item.job_id)} onDone={refresh}/>)}
    {!visible.length && <Empty>目前環境沒有符合條件的審核項目。</Empty>}
  </>
}

function ReviewCard({ item, base, context, user, job, onDone }: { item: Review; base: string; context: Context; user: User; job: Job | undefined; onDone: () => Promise<void> }) {
  const a = useAction(); const send = useCommand()
  const [reason, setReason] = useState('')
  const [fixes, setFixes] = useState('')
  const [assignee, setAssignee] = useState('')
  const [reviewer, setReviewer] = useState('')
  const [spec, setSpec] = useState<unknown>(null)
  const [diff, setDiff] = useState<unknown>(null)
  const [design, setDesign] = useState<DesignVersion | null>(null)
  const [s4Current, setS4Current] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const available = item.status === 'PENDING' && !item.invalidation_reason && job?.head_revision_id === item.revision_id
  const mayReview = available && item.assigned_to === user.id && context.roles.includes('reviewer') && context.grants.some(g => g.user_id === user.id && g.environment_id === item.environment_id && g.actions.includes('review'))
  const personName = (id: string) => context.members.find(m => m.user_id === id)?.username ?? '已撤權成員'
  async function inspect() {
    setConfirmed(false)
    setS4Current(false)
    if (item.stage === 4) {
      const evidence = item.snapshot
      if (!evidence.candidate_id || !evidence.evaluation_receipt_id || !evidence.connection_id) throw new Error('S4 證據不完整，請重新載入。')
      const params = new URLSearchParams({ environment_id: item.environment_id,
        candidate_id: evidence.candidate_id, evaluation_receipt_id: evidence.evaluation_receipt_id,
        connection_id: evidence.connection_id })
      const context = await api<{ ready: boolean; fingerprint?: string }>(base + '/jobs/' + item.job_id + '/execution-review-context?' + params)
      if (!context.ready || context.fingerprint !== item.fingerprint) throw new Error('S4 證據已改變，請重新送審。')
      setS4Current(true)
    }
    if (item.stage === 3) {
      const versions = await api<DesignVersion[]>(base + '/jobs/' + item.job_id + '/design/revisions')
      const version = await api<DesignVersion>(base + '/jobs/' + item.job_id + '/design/revisions/' + item.snapshot.design_revision_id)
      if (version.design_digest !== item.snapshot.design_digest || version.preview_digest !== item.snapshot.preview_digest) throw new Error('設計證據不一致，請重新核對。')
      setDesign(version); setSpec(version.design)
      const previous = versions.find(r => r.number === version.number - 1)
      setDiff(previous ? { before: previous.design, after: version.design } : { note: '此為第一個設計版本。' })
      return
    }
    const versions = await api<Revision[]>(base + '/jobs/' + item.job_id + '/revisions')
    const version = versions.find(r => r.id === item.revision_id)
    if (!version) throw new Error('找不到送審修訂，請更新清單。')
    setSpec(version.spec)
    const previous = versions.find(r => r.number === version.number - 1)
    setDiff(previous ? await api(base + '/jobs/' + item.job_id + '/diff?before=' + previous.id + '&after=' + item.revision_id) : { note: '此為第一個修訂，沒有前一版本。' })
  }
  return <article className="panel review-card"><div className="page-head"><div><h2>{job?.name ?? '作業'} · S{item.stage}</h2><div className="meta"><span className="badge">{item.mode}</span><span>{names[item.status]}</span><span>審核人：{personName(item.assigned_to)}</span><span>送審者：{personName(item.submitted_by)}</span></div></div><span className="badge">審核版本 {item.version}</span></div>
    <ErrorBox error={a.error}/>{item.invalidation_reason && <p className="notice error">核准已失效：修訂已變更，不能沿用舊核准。</p>}
    {item.return_reason && <div className="notice"><strong>退回原因：{item.return_reason}</strong><ul>{item.return_items?.map((text, i) => <li key={i}>{text}</li>)}</ul></div>}
    <p className="fine mono">修訂 digest：{item.snapshot.revision_digest}</p>
    {item.stage === 4 && <div className="notice"><h3>S4 平台固定證據</h3>
      <p>候選成果：{item.snapshot.candidate_id?.slice(0, 8) ?? '—'} · HPL SHA256 {item.snapshot.candidate_hpl_sha256 ?? '—'}</p>
      <p>樣本驗證：{item.snapshot.evaluation_receipt_id?.slice(0, 8) ?? '—'} · digest {item.snapshot.evaluation_digest ?? '—'}</p>
      <p>連線：{item.snapshot.connection_ref ?? '—'} · v{item.snapshot.connection_version ?? '—'}</p>
      <div className="actions">{item.snapshot.candidate_id && <a href={'/api' + base + '/jobs/' + item.job_id + '/candidates/' + item.snapshot.candidate_id + '/download'}>下載固定候選成果</a>}
        {item.snapshot.evaluation_receipt_id && <a href={'/api' + base + '/jobs/' + item.job_id + '/evaluations/' + item.snapshot.evaluation_receipt_id + '/download'}>下載樣本驗證收據</a>}</div>
      <p className="fine">請按「查看送審規格與差異」重新核對目前 S4 證據後，再決定是否核准。</p>
    </div>}
    <button disabled={a.busy} onClick={() => void a.run(inspect)}>查看送審規格與差異</button>
    {design && <DesignPreview version={design}/>}
    {spec !== null && <details open={item.stage !== 3}><summary>送審規格</summary><pre>{JSON.stringify(spec, null, 2)}</pre><h3>與前版差異</h3><pre>{JSON.stringify(diff, null, 2)}</pre></details>}
    {design && <p><a href={'/api' + base + '/jobs/' + item.job_id + '/design/revisions/' + design.id + '/download'}>下載固定設計規格</a></p>}
    <h3>固定證據</h3><ul>{item.snapshot.evidence.map(e => <li key={e.artifact_id}><a href={'/api' + base + '/artifacts/' + e.artifact_id + '/download'}>下載需求證據</a> <small className="mono">SHA256 {e.digest}</small></li>)}</ul>
    {mayReview && <><label className="checklist"><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)}/>我已核對送審規格、固定證據及 {item.mode} 環境</label>
      <div className="actions"><button className="primary" disabled={a.busy || !confirmed || spec === null || item.stage === 4 && !s4Current} onClick={() => void a.run(async () => { await send(base + '/reviews/' + item.id + '/approve', 'POST', { fingerprint: item.fingerprint }, item.version); await onDone() })}>核准此修訂</button></div>
      <details><summary>退回修訂</summary><form onSubmit={e => { e.preventDefault(); void a.run(async () => { await send(base + '/reviews/' + item.id + '/return', 'POST', { fingerprint: item.fingerprint, reason, items: fixes.split('\n').filter(s => s.trim()), assignee_id: assignee }, item.version); await onDone() }) }}>
        <Field label="退回原因"><textarea required value={reason} onChange={e => setReason(e.target.value)}/></Field><Field label="待修項目（每行一項）"><textarea required value={fixes} onChange={e => setFixes(e.target.value)}/></Field>
        <Field label="接手人"><select required value={assignee} onChange={e => setAssignee(e.target.value)}><option value="">請選擇</option>{context.members.filter(m => m.roles.some(r => ['editor', 'project_admin'].includes(r) && m.eligible_roles.includes(r))).map(m => <option key={m.user_id} value={m.user_id}>{m.username}</option>)}</select></Field><button disabled={a.busy}>確認退回</button>
      </form></details></>}
    {available && !mayReview && <p className="muted fine">等待指定且具環境權限的審核人處理。正式模式仍由後端檢查不同自然人覆核。</p>}
    {available && context.roles.includes('project_admin') && <details><summary>改派審核人</summary><form onSubmit={e => { e.preventDefault(); void a.run(async () => { await send(base + '/reviews/' + item.id + '/reassign', 'POST', { reviewer_id: reviewer, reason }, item.version); await onDone() }) }}>
      <Field label="新審核人"><select required value={reviewer} onChange={e => setReviewer(e.target.value)}><option value="">請選擇</option>{context.members.filter(m => m.roles.includes('reviewer') && m.eligible_roles.includes('reviewer') && context.grants.some(g => g.user_id === m.user_id && g.environment_id === item.environment_id && g.actions.includes('review'))).map(m => <option key={m.user_id} value={m.user_id}>{m.username}</option>)}</select></Field>
      <Field label="改派理由"><input required value={reason} onChange={e => setReason(e.target.value)}/></Field><button disabled={a.busy}>確認改派</button>
    </form></details>}
  </article>
}
