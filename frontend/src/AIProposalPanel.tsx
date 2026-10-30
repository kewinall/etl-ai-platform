import { useEffect, useState } from 'react'
import { api, type Environment } from './api'
import { Empty, ErrorBox, Field, useAction, useCommand } from './ui'

type SourceField = { name: string; type: string; description: string }
type Source = { name: string; fields: SourceField[] }
type Summary = { id: string; status: string; revision_id: string; created_at: string; input_digest: string;
  proposal_digest: string | null; summary: string | null; usage: Record<string, number> | null;
  failure_code: string | null; blocking_reasons: string[]; approval: false; execution: false }
type Proposal = { summary: string; ambiguities: string[]; questions: string[];
  proposed_rules: { operation: string; description: string; evidence_refs: string[] }[];
  unsupported: string[]; evidence_refs: string[] }
type Detail = Summary & { proposal: Proposal | null; snapshot: { requirements_text: string; sources: Source[] } }
const statusNames: Record<string, string> = { QUEUED: '排隊中', RUNNING: '分析中', UNKNOWN: '失聯待核對',
  SUCCEEDED: '候選建議已保存', FAILED: '分析失敗', CANCELLED: '已取消' }
const typeNames = ['STRING', 'INT64', 'DECIMAL', 'BOOLEAN', 'DATE', 'DATETIME']

function seed(spec: Record<string, unknown>): Source[] {
  const rows = Array.isArray(spec.sources) ? spec.sources : []
  const mapped = rows.filter(s => s && typeof s === 'object' && typeof s.name === 'string' &&
    Array.isArray(s.fields)).slice(0, 2).map(s => ({ name: s.name as string,
    fields: (s.fields as unknown[]).filter((f): f is string => typeof f === 'string' && !!f.trim())
      .slice(0, 200).map(name => ({ name, type: 'STRING', description: '' })) }))
  return mapped.length ? mapped : [{ name: 'synthetic_customers', fields: [{ name: 'region', type: 'STRING', description: '' }] }]
}

export function AIProposalPanel({ path, revisionId, version, spec, environment, canRequest, canEdit,
  dirty, active, onUseQuestions }: { path: string; revisionId: string | null; version: number;
  spec: Record<string, unknown>; environment: Environment | undefined; canRequest: boolean;
  canEdit: boolean; dirty: boolean; active: boolean; onUseQuestions: (questions: string[]) => void }) {
  const [sources, setSources] = useState<Source[]>(() => seed(spec))
  const [confirmed, setConfirmed] = useState(false)
  const [items, setItems] = useState<Summary[]>([])
  const [selected, setSelected] = useState<Detail | null>(null)
  const a = useAction(); const send = useCommand()
  const route = path + '/ai-proposals'
  const synthetic = spec.ai_data_policy === 'SYNTHETIC'
  const ready = canRequest && environment?.mode === 'TRIAL' && !!revisionId && !dirty && synthetic &&
    confirmed && sources.length > 0 && sources.length <= 2 && sources.every(s => s.name.startsWith('synthetic_') &&
      s.fields.length > 0 && s.fields.every(f => !!f.name.trim()))
  async function refresh() { setItems(await api<Summary[]>(route)) }
  useEffect(() => { if (active) void a.run(refresh) }, [route, active])
  function source(index: number, patch: Partial<Source>) {
    setSources(rows => rows.map((s, i) => i === index ? { ...s, ...patch } : s))
  }
  function field(sourceIndex: number, fieldIndex: number, patch: Partial<SourceField>) {
    setSources(rows => rows.map((s, i) => i === sourceIndex ? { ...s, fields: s.fields.map((f, j) => j === fieldIndex ? { ...f, ...patch } : f) } : s))
  }
  async function request() {
    await send(route, 'POST', { revision_id: revisionId, environment_id: environment!.id,
      synthetic_confirmed: true, sources }, version)
    setConfirmed(false); await refresh(); a.setMessage('合成資料 AI 分析已排隊；請稍後更新狀態。')
  }
  return <section className="panel" aria-label="合成資料 AI 候選提案"><div className="page-head"><div><h3>合成資料 AI 候選提案</h3>
    <p className="muted">依已保存的文字需求提出摘要、規則與待補問題。結果不會自動改寫設計、核准或執行 ETL。</p></div>
    <button disabled={a.busy} onClick={() => void a.run(refresh)}>更新提案狀態</button></div>
    <ErrorBox error={a.error}/>{a.message && <p className="notice" role="status">{a.message}</p>}
    {environment?.mode !== 'TRIAL' && <p className="notice">目前只在 TRIAL 環境提供合成資料分析。</p>}
    {!synthetic && <p className="notice">如需試用 AI，請先在上方需求表單確認合成資料並保存新修訂。</p>}
    {dirty && <p className="notice">目前有未保存或已過期的需求內容；請先保存並核對版本。</p>}
    {canRequest && <fieldset disabled={a.busy || !revisionId || dirty || !synthetic || environment?.mode !== 'TRIAL'}>
      <legend>準備提供給 AI 的合成來源欄位</legend><p className="fine muted">只填合成名稱、欄位型別與說明；原檔及樣本值不會送出。型別預設為 STRING，請逐欄核對。</p>
      {sources.map((s, i) => <div className="source-card" key={i}>
        <Field label={`合成來源 ${i + 1} 名稱`}><input maxLength={128} value={s.name} onChange={e => source(i, { name: e.target.value })}/></Field>
        {s.fields.map((f, j) => <div className="grid" key={j}>
          <Field label={`來源 ${i + 1} 欄位 ${j + 1} 名稱`}><input maxLength={128} value={f.name} onChange={e => field(i, j, { name: e.target.value })}/></Field>
          <Field label={`來源 ${i + 1} 欄位 ${j + 1} 型別`}><select value={f.type} onChange={e => field(i, j, { type: e.target.value })}>{typeNames.map(t => <option key={t}>{t}</option>)}</select></Field>
          <Field label={`來源 ${i + 1} 欄位 ${j + 1} 說明`}><input maxLength={500} value={f.description} onChange={e => field(i, j, { description: e.target.value })}/></Field>
          <button type="button" disabled={s.fields.length <= 1} onClick={() => source(i, { fields: s.fields.filter((_, n) => n !== j) })}>移除合成欄位 {j + 1}</button>
        </div>)}
        <div className="actions"><button type="button" disabled={s.fields.length >= 200} onClick={() => source(i, { fields: [...s.fields, { name: '', type: 'STRING', description: '' }] })}>新增合成欄位</button>
          <button type="button" disabled={sources.length <= 1} onClick={() => setSources(rows => rows.filter((_, n) => n !== i))}>移除來源 {i + 1}</button></div>
      </div>)}
      <button type="button" disabled={sources.length >= 2} onClick={() => setSources(rows => [...rows, { name: 'synthetic_', fields: [{ name: '', type: 'STRING', description: '' }] }])}>新增合成來源</button>
      <label className="checklist"><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)}/>我已核對上述文字與欄位皆為合成資料，且不包含原檔、樣本值或客戶資料。</label>
      {sources.some(s => !s.name.startsWith('synthetic_')) && <p className="notice">合成來源名稱須以 synthetic_ 起頭。</p>}
      <div className="actions"><button type="button" className="primary" disabled={!ready} onClick={() => void a.run(request)}>請 AI 提出候選建議</button></div>
    </fieldset>}
    <h4>提案紀錄</h4>{items.map(item => <article key={item.id} className="source-card">
      <div className="meta"><span className="badge">{statusNames[item.status] ?? item.status}</span><span>{new Date(item.created_at).toLocaleString()}</span><span>輸入 {item.input_digest.slice(0, 12)}</span></div>
      {item.summary && <p>{item.summary}</p>}{item.blocking_reasons.length > 0 && <p className="notice">阻擋原因：{item.blocking_reasons.join('、')}</p>}
      <button disabled={a.busy} onClick={() => void a.run(async () => setSelected(await api<Detail>(route + '/' + item.id)))}>查看候選內容</button>
    </article>)}{!items.length && <Empty>尚無 AI 提案。</Empty>}
    {selected && <section className="source-card" aria-label="AI 候選內容"><h4>候選內容</h4><p className="fine muted">需求版本 {selected.revision_id} · 輸入 {selected.input_digest.slice(0, 12)}；AI 建議需人工核對。</p>
      {selected.blocking_reasons.length > 0 && <p className="notice error">此提案目前不可採用：{selected.blocking_reasons.join('、')}</p>}
      {selected.proposal ? <><p>{selected.proposal.summary}</p>
        <h5>待補問題</h5>{selected.proposal.questions.length ? <ul>{selected.proposal.questions.map((q, i) => <li key={i}>{q}</li>)}</ul> : <p>無</p>}
        <h5>歧義與未支援事項</h5><ul>{[...selected.proposal.ambiguities, ...selected.proposal.unsupported].map((v, i) => <li key={i}>{v}</li>)}</ul>
        <h5>候選規則與依據</h5><ul>{selected.proposal.proposed_rules.map((r, i) => <li key={i}><strong>{r.operation}</strong>：{r.description}<small className="muted"> · 依據 {r.evidence_refs.join('、') || '未提供'}</small></li>)}</ul>
        <button disabled={!canEdit || dirty || selected.blocking_reasons.length > 0 || !selected.proposal.questions.length} onClick={() => onUseQuestions(selected.proposal!.questions)}>將待補問題帶入未保存草稿</button>
      </> : <p>{statusNames[selected.status] ?? selected.status}；尚無候選內容。</p>}
    </section>}
  </section>
}
