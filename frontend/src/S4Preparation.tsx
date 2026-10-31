import { useEffect, useRef, useState } from 'react'
import { api, type Context, type Environment, type Job } from './api'
import { Empty, ErrorBox, Field, useAction, useCommand } from './ui'

type Candidate = { id: string; basis_current: boolean; blocking_reason: string | null;
  hpl_sha256: string; manifest_digest: string; environment_id: string }
type Evaluation = { id: string; environment_id: string; status: string; digest: string }
type Connection = { id: string; connection_ref: string; database_name: string;
  credential_state: string; version: number }
type S4Context = { ready: boolean; blocking_reason: string | null; fingerprint?: string;
  snapshot?: { candidate_hpl_sha256: string; evaluation_digest: string;
    connection_ref: string; connection_version: number; execution_ready: boolean } }
const blockingText: Record<string, string> = {
  CANDIDATE_BASIS_CHANGED: '候選成果的設計、來源或 S3 核准已變更',
  CANDIDATE_REVISION_CHANGED: '候選成果與目前需求修訂不一致',
  EVALUATION_CONTEXT_CHANGED: '樣本驗證、預期答案或候選設計已變更',
  ORACLE_CONFIRMATION_CHANGED: '預期答案的人工確認已變更',
  CONNECTION_NOT_ACTIVE: '連線尚未完成驗證啟用',
  EXECUTION_MODE_NOT_READY: '目前環境尚未具備受控連線能力',
}

export function S4Preparation({ base, job, environment, context, dirty, active, onSubmitted }: {
  base: string; job: Job | null; environment: Environment | undefined; context: Context;
  dirty: boolean; active: boolean; onSubmitted: () => Promise<void>
}) {
  const [candidates, setCandidates] = useState<Candidate[]>([])
  const [evaluations, setEvaluations] = useState<Evaluation[]>([])
  const [connections, setConnections] = useState<Connection[]>([])
  const [candidateId, setCandidateId] = useState('')
  const [evaluationId, setEvaluationId] = useState('')
  const [connectionId, setConnectionId] = useState('')
  const [reviewerId, setReviewerId] = useState('')
  const [verification, setVerification] = useState<S4Context | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const readEpoch = useRef(0)
  const a = useAction(); const send = useCommand()
  const canPrepare = context.roles.includes('project_admin') &&
    context.roles.some(role => ['data_reader', 'source_owner'].includes(role))
  const path = job ? base + '/jobs/' + job.id : ''
  async function refresh() {
    if (!job || !environment) return
    const epoch = ++readEpoch.current
    setCandidateId(''); setEvaluationId(''); setConnectionId('')
    setVerification(null); setConfirmed(false)
    const [candidateRows, evaluationRows, connectionRows] = await Promise.all([
      api<Candidate[]>(path + '/candidates'), api<Evaluation[]>(path + '/evaluations'),
      api<Connection[]>(base + '/environments/' + environment.id + '/connections'),
    ])
    if (epoch !== readEpoch.current) return
    setCandidates(candidateRows.filter(item => item.environment_id === environment.id))
    setEvaluations(evaluationRows.filter(item => item.environment_id === environment.id))
    setConnections(connectionRows)
  }
  useEffect(() => {
    readEpoch.current += 1
    setCandidates([]); setEvaluations([]); setConnections([])
    setCandidateId(''); setEvaluationId(''); setConnectionId(''); setReviewerId('')
    setVerification(null); setConfirmed(false)
    if (active && canPrepare && job && environment) void a.run(refresh)
  }, [base, job?.id, job?.head_revision_id, environment?.id, active, canPrepare])
  useEffect(() => {
    setVerification(null); setConfirmed(false)
    if (!active || !canPrepare || !job || !environment || !candidateId ||
        !evaluationId || !connectionId) return
    let current = true
    const params = new URLSearchParams({ environment_id: environment.id,
      candidate_id: candidateId, evaluation_receipt_id: evaluationId, connection_id: connectionId })
    void api<S4Context>(path + '/execution-review-context?' + params).then(result => {
      if (current) setVerification(result)
    }).catch(error => { if (current) a.setError(error) })
    return () => { current = false }
  }, [active, canPrepare, path, environment?.id, candidateId, evaluationId, connectionId])
  const reviewers = context.members.filter(member => member.roles.includes('reviewer') &&
    member.eligible_roles.includes('reviewer') && context.grants.some(grant =>
      grant.user_id === member.user_id && grant.environment_id === environment?.id &&
      grant.actions.includes('review')))
  const selectedCandidate = candidates.find(item => item.id === candidateId)
  const selectedEvaluation = evaluations.find(item => item.id === evaluationId)
  const selectedConnection = connections.find(item => item.id === connectionId)
  return <section className="panel"><div className="page-head"><div><h3>S4 試用執行審核</h3>
    <p className="muted">選擇平台固定的候選成果、PASS 樣本驗證與已啟用連線，再送交指定審核人。S4 核准本身不會派工。</p></div>
    <button disabled={a.busy || !canPrepare || !job || !environment} onClick={() => void a.run(refresh)}>更新 S4 證據</button></div>
    <ErrorBox error={a.error}/>{a.message && <p className="notice" role="status">{a.message}</p>}
    {!environment ? <Empty>先選擇環境。</Empty> : !canPrepare ?
      <p className="notice">S4 送審畫面目前由具資料讀取資格的專案管理者操作；審核仍由指定審核人處理。</p> : !job?.head_revision_id ?
      <Empty>先保存作業修訂。</Empty> : <>
      <div className="grid"><Field label="固定候選成果"><select value={candidateId} onChange={event => setCandidateId(event.target.value)}>
        <option value="">請選擇</option>{candidates.filter(item => item.basis_current).map(item =>
          <option key={item.id} value={item.id}>{item.id.slice(0, 8)} · HPL {item.hpl_sha256.slice(0, 12)}</option>)}</select></Field>
      <Field label="PASS 樣本驗證"><select value={evaluationId} onChange={event => setEvaluationId(event.target.value)}>
        <option value="">請選擇</option>{evaluations.filter(item => item.status === 'PASS').map(item =>
          <option key={item.id} value={item.id}>{item.id.slice(0, 8)} · {item.digest.slice(0, 12)}</option>)}</select></Field>
      <Field label="已啟用環境連線"><select value={connectionId} onChange={event => setConnectionId(event.target.value)}>
        <option value="">請選擇</option>{connections.filter(item => item.credential_state === 'ACTIVE').map(item =>
          <option key={item.id} value={item.id}>{item.connection_ref} · {item.database_name} · v{item.version}</option>)}</select></Field>
      <Field label="指定 S4 審核人"><select value={reviewerId} onChange={event => setReviewerId(event.target.value)}>
        <option value="">請選擇</option>{reviewers.map(member => <option key={member.user_id} value={member.user_id}>{member.username}</option>)}</select></Field></div>
      {selectedCandidate && selectedEvaluation && selectedConnection && <p className="fine">候選 HPL SHA256：{selectedCandidate.hpl_sha256}；驗證 digest：{selectedEvaluation.digest}；連線：{selectedConnection.connection_ref} v{selectedConnection.version}。</p>}
      {verification && <p className={verification.ready ? 'notice' : 'notice error'} role="status">
        {verification.ready ? '平台已核對 S4 證據，可送人工審核。' :
          `尚不能送審：${blockingText[verification.blocking_reason ?? ''] ?? verification.blocking_reason ?? '證據未通過'}`}
      </p>}
      <label className="checklist"><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)}/>
        我已核對固定候選成果、樣本驗證與試用連線</label>
      <button className="primary" disabled={a.busy || dirty || !verification?.ready || !confirmed || !reviewerId}
        onClick={() => void a.run(async () => {
          await send(path + '/reviews', 'POST', { revision_id: job.head_revision_id,
            environment_id: environment.id, stage: 4, evidence: [], reviewer_id: reviewerId,
            candidate_id: candidateId, evaluation_receipt_id: evaluationId, connection_id: connectionId })
          setConfirmed(false); await onSubmitted(); a.setMessage('S4 已送審，請到審核中心核對固定證據。')
        })}>送出 S4 審核</button>
      {dirty && <p className="muted fine">請先保存並核對作業修訂，再送出 S4 審核。</p>}
    </>}
  </section>
}
