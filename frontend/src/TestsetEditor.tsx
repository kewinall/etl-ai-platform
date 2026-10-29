import { useEffect, useState } from 'react'
import { api, ApiError, type Environment } from './api'
import { Checks, Choice, Items, Text } from './DesignFields'
import { nextId } from './designModel'
import type { Buffer } from './Jobs'
import { SampleRows } from './SampleRows'
import { SampleEvaluation } from './SampleEvaluation'
import { dataErrors, reasonText, type FixedDesign, type SaveTestset, type TestCase, type Testset } from './testsetModel'
import type { Row } from './testsetModel'
import { ErrorBox, useAction, useCommand } from './ui'
type Head = { version: number; revision: Testset | null; blocking_reasons: string[] }
type Draft = { id: string; base_version: string; spec: SaveTestset & { kind: string } }
type Imported = { caseId: string; rows: Row[]; row_count: number; digest: string; design_revision_id: string; design_digest: string }
export function TestsetEditor({ path, designId, designDirty, environment, editable, canReview, active, buffer, onBuffer }: { path: string; designId: string | undefined; designDirty: boolean; environment: Environment | undefined; editable: boolean; canReview: boolean; active: boolean; buffer: Buffer | undefined; onBuffer: (b: Buffer) => void }) {
  const [head, setHead] = useState<Head | null>(null)
  const [fixed, setFixed] = useState<FixedDesign | null>(null)
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [versions, setVersions] = useState<Testset[]>([])
  const [imported, setImported] = useState<Imported | null>(null)
  const a = useAction(); const send = useCommand()
  const body = buffer ?? { text: JSON.stringify({ design_revision_id: designId ?? '', plan: { schema_version: 1, cases: [] } }), version: 0, dirty: false }
  const payload = JSON.parse(body.text) as SaveTestset
  async function refresh() {
    const [latest, saved, history] = await Promise.all([api<Head>(path + '/testset'), api<Draft[]>(path + '/drafts'), api<Testset[]>(path + '/testset/revisions')])
    setHead(latest); setDrafts(saved.filter(d => d.spec.kind === 'testset')); setVersions(history)
    if (!buffer || (!latest.revision && !body.dirty && body.version === 0 && payload.plan.cases.length === 0)) onBuffer({ text: JSON.stringify(latest.revision ? { design_revision_id: latest.revision.design_revision_id, plan: latest.revision.plan } : { design_revision_id: designId ?? '', plan: { schema_version: 1, cases: [] } }), version: latest.version, dirty: false })
  }
  useEffect(() => { if (active && designId) void a.run(refresh) }, [path, active, designId])
  useEffect(() => {
    let cancelled = false; setFixed(null)
    if (active && payload.design_revision_id) void api<FixedDesign>(path + '/design/revisions/' + payload.design_revision_id).then(value => { if (!cancelled) setFixed(value) }).catch(error => { if (!cancelled) a.setError(error) })
    return () => { cancelled = true }
  }, [path, active, payload.design_revision_id])
  const stale = !!head && (head.version !== body.version || payload.design_revision_id !== designId)
  function update(cases: TestCase[]) { onBuffer({ ...body, text: JSON.stringify({ ...payload, plan: { ...payload.plan, cases } }), dirty: true }) }
  async function previewImport(caseId: string, file: File) {
    if (file.size > 1024 * 1024) throw new Error('預期答案 CSV 上限為 1 MiB。')
    const content = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer())
    const result = await api<Omit<Imported, 'caseId'>>(path + '/testset/expected-import-preview', 'POST', {
      design_revision_id: payload.design_revision_id, filename: file.name, content,
    })
    setImported({ ...result, caseId })
    a.setMessage(`${caseId} 匯入預覽 ${result.row_count} 列。請核對後再採用與保存。`)
  }
  async function save() {
    try {
      const row = await send<Testset>(path + '/testset/revisions', 'POST', payload, body.version)
      onBuffer({ text: JSON.stringify({ design_revision_id: row.design_revision_id, plan: row.plan }), version: row.number, dirty: false })
      setImported(null)
      await refresh(); a.setMessage('測試集已保存，請逐項核對預期答案。')
    } catch (error) {
      if (error instanceof ApiError && ['TESTSET_VERSION_CONFLICT', 'TESTSET_DESIGN_CHANGED'].includes(error.code)) { await refresh(); a.setMessage('您的測試內容仍保留，伺服器已保存衝突草稿。') }
      throw error
    }
  }
  if (!designId) return <p className="notice">保存設計後，可建立測試集與預期答案。</p>
  return <section aria-label="測試集編輯"><details><summary>測試集與預期答案（基準 v{body.version}{body.dirty ? ' · 有未保存內容' : ''}）</summary>
    <ErrorBox error={a.error}/>{a.message && <p className="notice" role="status">{a.message}</p>}
    <p>手動建立來源樣本與預期結果／錯誤；至少各一個正例與反例，涵蓋所有需求。數值請輸入完整文字以保留精度。保存不會自動確認答案。</p>
    <button disabled={a.busy} onClick={() => void a.run(refresh)}>核對最新測試集</button>
    {stale && <div className="notice" role="alert">測試集或設計基準已改變，原內容仍保留。<button disabled={!editable || a.busy} onClick={() => onBuffer({ text: JSON.stringify({ ...payload, design_revision_id: designId }), version: head!.version, dirty: true })}>已核對，採用目前測試基準</button><p>採用新設計後，請逐項核對來源、欄位、需求與預期答案。</p></div>}
    {designDirty && <p className="notice">設計／需求有未保存內容，請先保存並核對基準。</p>}
    <form onSubmit={e => { e.preventDefault(); void a.run(save) }}><fieldset disabled={!editable || !head || !fixed || a.busy}>
      {fixed && <Items<TestCase> label="測試案例" rows={payload.plan.cases} change={update} blank={() => ({ id: nextId('T', payload.plan.cases.map(c => c.id)), purpose: '', requirement_ids: [], samples: Object.fromEntries(fixed.design.sources.map(s => [s.source_id, []])), expected: { kind: 'ROWS', rows: [], ordered: false } })} render={(c, set) => <section aria-label={`案例 ${c.id}`}>
        <h4>{c.id}</h4><Text label={`${c.id} 測試目的`} value={c.purpose} change={purpose => set({ ...c, purpose })}/>
        <Checks label={`${c.id} 對應需求`} selected={c.requirement_ids} values={fixed.design.requirements.map(r => [r.id, r.text])} change={requirement_ids => set({ ...c, requirement_ids })}/>
        {c.requirement_ids.filter(id => !fixed.design.requirements.some(r => r.id === id)).map(id => <p key={id}>舊需求 {id} <button type="button" onClick={() => set({ ...c, requirement_ids: c.requirement_ids.filter(r => r !== id) })}>移除舊需求 {id}</button></p>)}
        {fixed.design.sources.map(s => <div key={s.source_id}>{Object.hasOwn(c.samples, s.source_id) ? <SampleRows label={`${c.id} 來源 ${s.id}`} rows={c.samples[s.source_id]} fields={fixed.static_preview.nodes.find(n => n.id === s.id)?.fields ?? []} change={rows => set({ ...c, samples: { ...c.samples, [s.source_id]: rows } })}/> : <button type="button" onClick={() => set({ ...c, samples: { ...c.samples, [s.source_id]: [] } })}>加入來源 {s.id}</button>}</div>)}
        {Object.keys(c.samples).filter(id => !fixed.design.sources.some(s => s.source_id === id)).map(id => <details key={id}><summary>舊來源樣本（請核對）</summary><pre>{JSON.stringify(c.samples[id], null, 2)}</pre><button type="button" onClick={() => { const samples = { ...c.samples }; delete samples[id]; set({ ...c, samples }) }}>移除舊來源 {id}</button></details>)}
        <Choice label={`${c.id} 預期種類`} value={c.expected.kind} values={[[ 'ROWS', '預期輸出資料' ], ['ERROR', '預期拒絕資料' ]]} change={kind => set({ ...c, expected: kind === 'ROWS' ? { kind: 'ROWS', rows: [], ordered: false } : { kind: 'ERROR', code: dataErrors[0][0] } })}/>
        {c.expected.kind === 'ROWS' ? <><SampleRows label={`${c.id} 預期輸出`} rows={c.expected.rows} fields={fixed.design.target.fields} change={rows => { if (c.expected.kind === 'ROWS') set({ ...c, expected: { ...c.expected, rows } }) }}/><label className="checklist"><input type="checkbox" checked={c.expected.ordered} onChange={e => { if (c.expected.kind === 'ROWS') set({ ...c, expected: { ...c.expected, ordered: e.target.checked } }) }}/>{c.id} 比對列順序</label>
          <label className="field">{c.id} 匯入預期答案 CSV（標題須等於目標欄位；\\N 表示 NULL）<input type="file" accept=".csv,text/csv" onChange={e => { const file=e.target.files?.[0]; if (file) void a.run(() => previewImport(c.id,file)); e.target.value='' }}/></label>
          {imported?.caseId === c.id && <div className="notice"><p>匯入預覽：{imported.row_count} 列，指紋 {imported.digest.slice(0, 12)}。請核對欄位與內容。</p><pre>{JSON.stringify(imported.rows.slice(0, 5), null, 2)}</pre><button type="button" disabled={imported.design_revision_id !== fixed.id || imported.design_digest !== fixed.design_digest || stale} onClick={() => { if (c.expected.kind === 'ROWS') set({ ...c, expected: { ...c.expected, rows: imported.rows } }); setImported(null) }}>採用匯入答案到草稿</button></div>}</> : <Choice label={`${c.id} 預期錯誤`} value={c.expected.code} values={dataErrors} change={code => set({ ...c, expected: { kind: 'ERROR', code } })}/>}
      </section>}/>}
      {head?.revision && <Text label="預期答案或設計基準變更原因" value={payload.change_reason ?? ''} change={change_reason => onBuffer({ ...body, text: JSON.stringify({ ...payload, change_reason }), dirty: true })}/>}
      <button className="primary" disabled={stale || designDirty || !payload.plan.cases.length}>保存測試集</button>
      <button type="button" onClick={() => void a.run(async () => { await send(path + '/drafts', 'POST', { base_version: `"${body.version}"`, spec: { kind: 'testset', ...payload } }); await refresh(); a.setMessage('測試集草稿已保存。') })}>保存測試集草稿</button>
    </fieldset></form>
    {head?.blocking_reasons.map(r => <p className="notice" key={r}>{reasonText(r)}</p>)}
    <details><summary>測試集草稿（{drafts.length}）</summary>{drafts.map(d => <p key={d.id}><button disabled={!editable || a.busy} onClick={() => onBuffer({ text: JSON.stringify({ design_revision_id: d.spec.design_revision_id, plan: d.spec.plan }), version: Number(d.base_version.replaceAll('"', '')), dirty: true })}>載入測試集草稿 {d.id.slice(0, 8)}</button></p>)}</details>
    <details><summary>固定測試集歷史</summary>{versions.map(v => <details key={v.id}><summary>測試集 v{v.number}</summary>{v.change_reason && <p>變更原因：{v.change_reason}</p>}<a href={'/api' + path + '/testset/revisions/' + v.id + '/download'}>下載固定測試集 v{v.number}</a><pre>{JSON.stringify(v.plan, null, 2)}</pre></details>)}</details>
    <SampleEvaluation path={path} revision={head?.revision ?? null} environment={environment} canReview={canReview} active={active} unchanged={!!head?.revision && !body.dirty && !stale && !designDirty} />
  </details></section>
}
