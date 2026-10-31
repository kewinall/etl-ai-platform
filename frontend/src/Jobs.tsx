import { AIProposalPanel } from './AIProposalPanel'
import { TestsetEditor } from './TestsetEditor'
import { DesignEditor } from './DesignEditor'
import { DesignPreview, type DesignVersion } from './DesignPreview'
import { DesignIntent } from './DesignIntent'
import { useEffect, useState } from 'react'
import { api, ApiError, type Context, type Environment, type Job, type Revision } from './api'
import { RequirementsForm } from './RequirementsForm'
import { S4Preparation } from './S4Preparation'
import { SourceContracts } from './SourceContracts'
import { Empty, ErrorBox, Field, useAction, useCommand } from './ui'

export type Buffer = { text: string; version: number; dirty: boolean }
const initialSpec = { requirements: '', sources: [{ name: '', fields: [''] }], target: '', questions: [] }
type Artifact = { id: string; filename: string; digest: string }
type Draft = { id: string; base_version: string; spec: Record<string, unknown>; created_at: string }
type Stage = { stage: string; name: string; ready: boolean; blocking_reason: string | null; reviews: { status: string }[] }
type Completeness = { revision_id: string | null; ready: boolean; missing: string[]; unresolved: string[] }

export function Jobs({ base, context, environment, active, buffers, setBuffer }: {
  base: string; context: Context; environment: Environment | undefined; active: boolean;
  buffers: Record<string, Buffer>; setBuffer: (key: string, value: Buffer) => void
}) {
  const [jobs, setJobs] = useState<Job[]>([])
  const [selected, setSelected] = useState('')
  const [name, setName] = useState('')
  const a = useAction(); const send = useCommand()
  const editable = context.roles.some(r => ['editor', 'project_admin'].includes(r))
  async function refresh() { setJobs(await api<Job[]>(base + '/jobs')) }
  useEffect(() => { if (active) void a.run(refresh) }, [base, active])
  return <><div className="page-head"><div><p className="eyebrow">DESIGN WORKSPACE</p><h1>作業與修訂</h1><p className="muted">需求、固定版本與審核證據集中管理。</p></div><button onClick={() => void a.run(refresh)} disabled={a.busy}>重新整理作業</button></div>
    <ErrorBox error={a.error}/>
    {editable && <form className="panel actions" onSubmit={e => { e.preventDefault(); void a.run(async () => { const job = await send<Job>(base + '/jobs', 'POST', { name }); setName(''); await refresh(); setSelected(job.id) }) }}>
      <Field label="新增作業名稱"><input required maxLength={200} value={name} onChange={e => setName(e.target.value)}/></Field><button className="primary" disabled={a.busy}>建立作業</button>
    </form>}
    <div className="split"><aside className="panel"><h2>作業清單</h2><div className="stack job-list">{jobs.map(j => <button className="job-button" key={j.id} aria-pressed={selected === j.id} onClick={() => setSelected(j.id)}>{j.name}<small className="muted"> · v{j.version}</small></button>)}</div>{!jobs.length && <Empty>尚無作業。</Empty>}</aside>
      {selected ? <Editor key={base + selected} base={base} jobId={selected} context={context} environment={environment} active={active} buffer={buffers[base + selected]} onBuffer={b => setBuffer(base + selected, b)} designBuffer={buffers[base + selected + ':design']} onDesignBuffer={b => setBuffer(base + selected + ':design', b)} testsetBuffer={buffers[base + selected + ':testset']} onTestsetBuffer={b => setBuffer(base + selected + ':testset', b)} onSaved={refresh}/> : <Empty>選擇或建立一個作業以開始。</Empty>}
    </div></>
}

function Editor({ base, jobId, context, environment, active, buffer, onBuffer, designBuffer, onDesignBuffer, testsetBuffer, onTestsetBuffer, onSaved }: {
  base: string; jobId: string; context: Context; environment: Environment | undefined; active: boolean;
  buffer: Buffer | undefined; onBuffer: (b: Buffer) => void; designBuffer: Buffer | undefined; onDesignBuffer: (b: Buffer) => void; testsetBuffer: Buffer | undefined; onTestsetBuffer: (b: Buffer) => void; onSaved: () => Promise<void>
}) {
  const path = base + '/jobs/' + jobId
  const [job, setJob] = useState<Job | null>(null)
  const [revisions, setRevisions] = useState<Revision[]>([])
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [artifacts, setArtifacts] = useState<Artifact[]>([])
  const [proof, setProof] = useState('')
  const [artifactId, setArtifactId] = useState('')
  const [reviewer, setReviewer] = useState('')
  const [difference, setDifference] = useState<unknown>(null)
  const [older, setOlder] = useState('')
  const [design, setDesign] = useState<DesignVersion | null>(null)
  const [designState, setDesignState] = useState<{ ready: boolean; blocking_reason: string | null }>({ ready: false, blocking_reason: 'DESIGN_REQUIRED' })
  const [stages, setStages] = useState<Stage[]>([])
  const [completeness, setCompleteness] = useState<Completeness | null>(null)
  const a = useAction(); const send = useCommand()
  const editable = context.roles.some(r => ['editor', 'project_admin'].includes(r))
  const canReadData = context.roles.some(r => ['data_reader', 'source_owner'].includes(r))
  const body = buffer ?? { text: JSON.stringify(initialSpec, null, 2), version: 0, dirty: false }
  async function refresh() {
    const [current, versions, savedDrafts] = await Promise.all([api<Job>(path), api<Revision[]>(path + '/revisions'), api<Draft[]>(path + '/drafts')])
    setJob(current); setRevisions(versions); setDrafts(savedDrafts.filter(d => !['design', 'testset'].includes(String(d.spec.kind))))
    if (!buffer) onBuffer({ text: JSON.stringify(versions[0]?.spec ?? initialSpec, null, 2), version: current.version, dirty: false })
    setStages((await api<{ stages: Stage[] }>(path + '/stages' + (environment ? '?environment_id=' + environment.id : ''))).stages)
    setCompleteness(await api<Completeness>(path + '/requirements-completeness'))
    setDesign((await api<{ revision: DesignVersion | null }>(path + '/design')).revision)
    setDesignState(environment ? await api(path + '/design-review-context?environment_id=' + environment.id) : { ready: false, blocking_reason: 'ENVIRONMENT_REQUIRED' })
    setArtifacts(current.head_revision_id ? await api<Artifact[]>(base + '/artifacts?revision_id=' + current.head_revision_id) : [])
  }
  useEffect(() => { if (active) void a.run(refresh) }, [path, active, environment?.id])
  const stale = job !== null && job.version !== body.version
  const requirementsReady = completeness?.ready && completeness.revision_id === job?.head_revision_id
  function parsed() {
    const value = JSON.parse(body.text)
    if (!value || Array.isArray(value) || typeof value !== 'object') throw new Error('規格必須是 JSON object。')
    return value
  }
  async function save() {
    try {
      const rev = await send<Revision>(path + '/revisions', 'POST', { spec: parsed() }, body.version)
      onBuffer({ text: body.text, version: rev.number, dirty: false }); a.setMessage('修訂已保存。')
      await refresh(); await onSaved()
    } catch (e) {
      if (e instanceof ApiError && e.code === 'VERSION_CONFLICT') {
        await refresh(); await onSaved(); a.setMessage('伺服器已保存衝突草稿。請比較最新版本，合併後再送出。')
      }
      throw e
    }
  }
  let formSpec: Record<string, unknown> | null = null
  try { formSpec = parsed() } catch { /* Preserve invalid advanced JSON for repair. */ }
  return <section className="panel"><div className="page-head"><div><h2>{job?.name ?? '載入作業…'}</h2><div className="meta"><span>伺服器 v{job?.version ?? '—'}</span><span>編輯基準 v{body.version}</span><span>{body.dirty ? '有未送出內容' : '已同步基準'}</span></div></div><button disabled={a.busy} onClick={() => void a.run(refresh)}>核對最新版本</button></div>
    <ErrorBox error={a.error}/>{a.message && <p className="notice" role="status">{a.message}</p>}
    {stale && <div className="notice" role="alert">已有較新修訂。您的內容仍保留，請先比對並完成合併，再採用最新基準版本。<div className="actions"><button onClick={() => onBuffer({ ...body, version: job!.version, dirty: true })}>我已核對，採用最新基準</button></div></div>}
    {formSpec ? <RequirementsForm value={formSpec} disabled={!editable || !job || a.busy} onChange={spec => onBuffer({ ...body, text: JSON.stringify(spec, null, 2), dirty: true })}/> : <p className="notice" role="alert">進階 JSON 尚未完成，原文仍保留。請修正後再使用需求表單。</p>}
    <details><summary>進階：需求規格 JSON</summary><Field label="需求規格 JSON"><textarea className="mono" rows={14} spellCheck={false} readOnly={!editable} disabled={!job || a.busy} value={body.text} onChange={e => onBuffer({ ...body, text: e.target.value, dirty: true })}/></Field></details>
    {editable && <div className="actions"><button className="primary" disabled={a.busy || !job} onClick={() => void a.run(save)}>保存新修訂</button><button disabled={a.busy || !job} onClick={() => void a.run(async () => { await send(path + '/drafts', 'POST', { base_version: `"${body.version}"`, spec: parsed() }); await refresh(); a.setMessage('個人草稿已保存。') })}>保存個人草稿</button></div>}
    <details><summary>個人草稿（{drafts.length}）</summary>{drafts.map(d => <div className="actions" key={d.id}><span>{new Date(d.created_at).toLocaleString()} · 基準 {d.base_version}</span><button onClick={() => onBuffer({ text: JSON.stringify(d.spec, null, 2), version: Number(d.base_version.replaceAll('"', '')), dirty: true })}>載入此草稿</button></div>)}</details>
    <details><summary>修訂歷史與差異（{revisions.length}）</summary>
      {revisions.map(r => <details key={r.id}><summary>v{r.number} · {r.digest.slice(0, 12)}</summary><pre>{JSON.stringify(r.spec, null, 2)}</pre></details>)}
      {revisions.length > 1 && <><Field label="選擇比較的舊版本"><select value={older} onChange={e => setOlder(e.target.value)}><option value="">請選擇</option>{revisions.slice(1).map(r => <option key={r.id} value={r.id}>v{r.number}</option>)}</select></Field><button disabled={!older || a.busy} onClick={() => void a.run(async () => setDifference(await api(path + '/diff?before=' + older + '&after=' + revisions[0].id)))}>比較與最新版的差異</button>{difference !== null && <pre>{JSON.stringify(difference, null, 2)}</pre>}</>}
    </details><hr/>
    <AIProposalPanel key={job?.head_revision_id ?? 'no-revision'} path={path}
      revisionId={job?.head_revision_id ?? null} version={job?.version ?? 0}
      spec={revisions.find(r => r.id === job?.head_revision_id)?.spec ?? {}}
      environment={environment} canRequest={context.roles.includes('project_admin')}
      canEdit={editable} dirty={body.dirty || stale} active={active}
      onUseQuestions={questions => { const spec = parsed(); const existing: unknown[] = Array.isArray(spec.questions) ? spec.questions : []
        const used = new Set(existing.filter((q: unknown): q is { id: string } => !!q && typeof q === 'object' && 'id' in q && typeof q.id === 'string').map(q => q.id))
        const additions = questions.map(question => { let n = 1; while (used.has(`Q${n}`)) n += 1
          const id = `Q${n}`; used.add(id); return { id, question, answer: '' } })
        onBuffer({ ...body, text: JSON.stringify({ ...spec, questions: [...existing, ...additions] }, null, 2), dirty: true })
        a.setMessage('AI 待補問題已加入未保存草稿；請人工核對後保存新修訂。')
      }}/><hr/>
    <SourceContracts base={base} jobId={jobId} editable={editable} canUpload={context.roles.some(r => ['source_owner', 'editor', 'project_admin'].includes(r))} canReadData={canReadData} members={context.members} active={active} onUse={sources => { void a.run(async () => { onBuffer({ ...body, text: JSON.stringify({ ...parsed(), sources }, null, 2), dirty: true }); a.setMessage('來源說明已更新，請保存新修訂。') }) }}/><hr/>
    <h3>S2 需求審核</h3><p className="muted">送審綁定已保存修訂與目前環境，未保存的編輯內容不會送審。</p>
    {completeness && <div className={requirementsReady ? 'notice' : 'notice error'} role="status">需求完整度：{requirementsReady ? '可準備送審' : '尚有待補內容'}
      {completeness.missing.length > 0 && <p>缺少需求、來源、目標或問題內容：{completeness.missing.join('、')}</p>}
      {completeness.unresolved.length > 0 && <p>待人工回答：{completeness.unresolved.join('、')}</p>}
    </div>}
    {job?.head_revision_id && editable ? <>
      <Field label="新增需求證據內容"><textarea value={proof} onChange={e => setProof(e.target.value)} placeholder="記錄需求、來源用途、目標與核對依據"/></Field>
      <button disabled={a.busy || !proof.trim()} onClick={() => void a.run(async () => { const artifact = await send<Artifact>(base + '/artifacts', 'POST', { revision_id: job.head_revision_id, filename: 'requirements.txt', content: proof }); setProof(''); setArtifactId(artifact.id); await refresh(); a.setMessage('固定證據已保存。') })}>保存固定證據</button>
      <Field label="審核證據"><select value={artifactId} onChange={e => setArtifactId(e.target.value)}><option value="">選擇此修訂的證據</option>{artifacts.map(r => <option key={r.id} value={r.id}>{r.filename} · {r.digest.slice(0, 12)}</option>)}</select></Field>
      {artifactId && <a href={'/api' + base + '/artifacts/' + artifactId + '/download'}>下載選定證據</a>}
      <Field label="指定審核人"><select value={reviewer} onChange={e => setReviewer(e.target.value)}><option value="">選擇合格審核人</option>{context.members.filter(m => m.roles.includes('reviewer') && m.eligible_roles.includes('reviewer') && context.grants.some(g => g.user_id === m.user_id && g.environment_id === environment?.id && g.actions.includes('review'))).map(m => <option key={m.user_id} value={m.user_id}>{m.username}</option>)}</select></Field>
      <button className="primary" disabled={a.busy || !environment || !artifactId || !reviewer || body.dirty || stale || !requirementsReady} onClick={() => void a.run(async () => { await send(path + '/reviews', 'POST', { revision_id: job.head_revision_id, environment_id: environment!.id, stage: 2, evidence: [{ artifact_id: artifactId, kind: 'requirements' }], reviewer_id: reviewer }); a.setMessage('已送審，請到審核中心處理。') })}>送出需求審核</button>
      {(!environment || body.dirty || stale) && <p className="muted fine">請先選擇環境，保存內容並確認版本一致。</p>}
    </> : <Empty>保存第一個修訂後，即可準備審核證據。</Empty>}
    <hr/><h3>S3 設計預覽與審核</h3>
    <DesignEditor path={path} requirementId={job?.head_revision_id ?? null} requirementsDirty={body.dirty} editable={editable} active={active} buffer={designBuffer} onBuffer={onDesignBuffer} onSaved={refresh}/>
    {design ? <><DesignPreview version={design}/><DesignIntent path={path} designId={design.id} editable={editable} dirty={body.dirty || !!designBuffer?.dirty} active={active} onConfirmed={refresh}/></> : <Empty>尚未保存設計版本，請展開上方設計表單開始。</Empty>}
    {!designState.ready && <p className="notice">尚不能送出設計審核：{({ ENVIRONMENT_REQUIRED: '請先選擇環境', DESIGN_REQUIRED: '請先保存設計', REQUIREMENTS_REQUIRED: '請先保存需求', REQUIREMENTS_APPROVAL_REQUIRED: '請先完成目前環境的 S2 需求核准', DESIGN_CONTEXT_CHANGED: '設計或來源基準已變更，請更新設計', REQUIREMENTS_APPROVAL_STALE: '需求核准證據已變更，請重新核對', DESIGN_INTENT_REQUIRED: '請先人工確認目前設計的計數與轉換語意', DESIGN_INTENT_CHANGED: '語意確認與目前設計不一致，請重新核對' } as Record<string, string>)[designState.blocking_reason ?? ''] ?? designState.blocking_reason}</p>}
    {editable && <><Field label="設計審核人"><select value={reviewer} onChange={e => setReviewer(e.target.value)}><option value="">選擇合格審核人</option>{context.members.filter(m => m.roles.includes('reviewer') && m.eligible_roles.includes('reviewer') && context.grants.some(g => g.user_id === m.user_id && g.environment_id === environment?.id && g.actions.includes('review'))).map(m => <option key={m.user_id} value={m.user_id}>{m.username}</option>)}</select></Field>
      <button disabled={a.busy || !designState.ready || !design || !environment || !reviewer || body.dirty || stale} onClick={() => void a.run(async () => { await send(path + '/reviews', 'POST', { revision_id: job!.head_revision_id, environment_id: environment!.id, stage: 3, design_revision_id: design!.id, evidence: [], reviewer_id: reviewer }); await refresh(); a.setMessage('設計已送審，請到審核中心核對。') })}>送出設計審核</button></>}
    <hr/>{canReadData ? <TestsetEditor path={path} designId={design?.id} designDirty={body.dirty || !!designBuffer?.dirty} environment={environment} editable={editable} canReview={context.roles.includes('reviewer')} active={active} buffer={testsetBuffer} onBuffer={onTestsetBuffer}/> : <p className="notice">測試集與樣本驗證需具備此專案的資料讀取資格。</p>}
    <hr/><S4Preparation base={base} job={job} environment={environment} context={context}
      dirty={body.dirty || stale || !!designBuffer?.dirty || !!testsetBuffer?.dirty}
      active={active} onSubmitted={refresh}/>
    <hr/><div className="stage-list">{stages.map(s => <span key={s.stage} className={'stage ' + (!s.ready ? 'blocked' : '')}>{s.stage} {s.name}{!s.ready ? ' · 未就緒' : s.reviews.some(r => r.status === 'APPROVED') ? ' · 已核准' : s.reviews.some(r => r.status === 'PENDING') ? ' · 待審核' : ''}</span>)}</div>
  </section>
}
