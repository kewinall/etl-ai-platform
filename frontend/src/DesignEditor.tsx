import { useEffect, useState } from 'react'
import { api, ApiError } from './api'
import { Checks, Choice, ColumnFields, Items, Text } from './DesignFields'
import { DesignRule } from './DesignRule'
import { blank, column, fieldSuggestions, newRule, nextId, operations, type Design, type Op, type SaveDesign, type Source } from './designModel'
import type { Buffer } from './Jobs'
import { ErrorBox, Field, useAction, useCommand } from './ui'
type Head = { version: number; revision: { id: string; design: Design; requirement_revision_id: string } | null; blocking_reasons: string[] }
type Draft = { id: string; base_version: string; created_at: string; spec: SaveDesign & { kind: string } }
export function DesignEditor({ path, requirementId, requirementsDirty, editable, active, buffer, onBuffer, onSaved }: { path: string; requirementId: string | null; requirementsDirty: boolean; editable: boolean; active: boolean; buffer: Buffer | undefined; onBuffer: (v: Buffer) => void; onSaved: () => Promise<void> }) {
  const [head, setHead] = useState<Head | null>(null)
  const [sources, setSources] = useState<Source[]>([])
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [op, setOp] = useState<Op>('SELECT')
  const a = useAction(); const send = useCommand()
  async function refresh() {
    const [latest, inputs, saved] = await Promise.all([api<Head>(path + '/design'), api<Source[]>(path + '/sources'), api<Draft[]>(path + '/drafts')])
    setHead(latest); setSources(inputs); setDrafts(saved.filter(d => d.spec.kind === 'design'))
    if (!buffer) onBuffer({ text: JSON.stringify(latest.revision ? { requirement_revision_id: latest.revision.requirement_revision_id, design: latest.revision.design } : blank(requirementId ?? '')), version: latest.version, dirty: false })
  }
  useEffect(() => { if (active && requirementId) void a.run(refresh) }, [path, active, requirementId])
  if (!requirementId) return <p className="notice">請先保存需求，再編輯設計。</p>
  const body = buffer ?? { text: JSON.stringify(blank(requirementId)), version: 0, dirty: false }
  const payload = JSON.parse(body.text) as SaveDesign
  const design = payload.design
  const fields = fieldSuggestions(design, sources)
  const stale = !!head && (head.version !== body.version || payload.requirement_revision_id !== requirementId || design.sources.some(b => sources.find(s => s.id === b.source_id)?.head_revision_id !== b.contract_revision_id))
  function update(value: Design) { onBuffer({ ...body, text: JSON.stringify({ ...payload, design: value }), dirty: true }) }
  async function save() {
    try {
      const row = await send<{ number: number }>(path + '/design/revisions', 'POST', payload, body.version)
      onBuffer({ ...body, version: row.number, dirty: false })
      setHead(h => h ? { ...h, version: row.number } : h)
      await onSaved(); a.setMessage('設計已保存並產生固定預覽。')
    } catch (error) {
      if (error instanceof ApiError && ['DESIGN_VERSION_CONFLICT', 'DESIGN_REQUIREMENTS_CHANGED', 'DESIGN_SOURCE_CHANGED'].includes(error.code)) {
        await refresh(); a.setMessage('您的設計仍保留，伺服器也已保存衝突草稿。請核對後再採用新基準。')
      }
      throw error
    }
  }
  return <section aria-label="設計編輯"><details><summary>編輯設計（基準 v{body.version}{body.dirty ? ' · 有未保存內容' : ''}）</summary>
    <ErrorBox error={a.error}/>{a.error instanceof ApiError && !!a.error.details.node && <p className="notice">請核對步驟：{String(a.error.details.node)}{a.error.details.field ? `，欄位：${String(a.error.details.field)}` : ''}</p>}{a.message && <p className="notice" role="status">{a.message}</p>}
    <button type="button" disabled={a.busy} onClick={() => void a.run(refresh)}>核對最新設計與來源</button>
    {stale && <div className="notice" role="alert">設計、需求或來源版本已改變，您的內容仍保留。請核對規格與欄位後，再採用目前基準。<button type="button" disabled={!editable || a.busy} onClick={() => onBuffer({ text: JSON.stringify({ ...payload, requirement_revision_id: requirementId, design: { ...design, sources: design.sources.map(b => ({ ...b, contract_revision_id: sources.find(s => s.id === b.source_id)?.head_revision_id ?? b.contract_revision_id })) } }), version: head!.version, dirty: true })}>已核對，採用目前版本基準</button></div>}
    {requirementsDirty && <p className="notice">需求有未保存內容，請先保存需求，再核對設計基準。</p>}
    <form onSubmit={e => { e.preventDefault(); void a.run(save) }}><fieldset disabled={!editable || a.busy || !head}>
      <Items label="設計需求" rows={design.requirements} blank={() => ({ id: nextId('R', design.requirements.map(r => r.id)), text: '', acceptance: '' })} change={requirements => update({ ...design, requirements })} render={(r, set, i) => <><Field label={`設計需求 ${i + 1} 說明`}><textarea value={r.text} maxLength={8000} onChange={e => set({ ...r, text: e.target.value })}/></Field><Field label={`設計需求 ${i + 1} 驗收條件`}><textarea value={r.acceptance} maxLength={4000} onChange={e => set({ ...r, acceptance: e.target.value })}/></Field></>}/>
      <fieldset><legend>選擇來源（最多兩個，必填來源須全部納入）</legend>{sources.map(s => { const binding = design.sources.find(b => b.source_id === s.id); return <label className="checklist" key={s.id}><input type="checkbox" checked={!!binding} disabled={!binding && design.sources.length >= 2} onChange={e => update({ ...design, sources: e.target.checked ? [...design.sources, { id: nextId('source', design.sources.map(b => b.id)), source_id: s.id, contract_revision_id: s.head_revision_id }] : design.sources.filter(b => b.source_id !== s.id) })}/>{s.contract.name}{s.contract.required ? '（必填）' : ''}{binding ? ` · ${binding.id}` : ''}</label> })}</fieldset>
      {design.rules.map((rule, index) => <fieldset key={rule.id}><legend>{rule.id} · {operations.find(o => o[0] === rule.op)?.[1]}</legend><DesignRule rule={rule} fields={fields[rule.input] ?? []} rightFields={fields[rule.right ?? ''] ?? []} nodes={[...design.sources.map(b => [b.id, sources.find(s => s.id === b.source_id)?.contract.name + ' · ' + b.id] as [string, string]), ...design.rules.slice(0, index).map(r => [r.id, r.id] as [string, string])]} change={value => update({ ...design, rules: design.rules.map(r => r.id === rule.id ? value : r) })}/><Checks label={`${rule.id} 對應需求`} values={design.requirements.map(r => [r.id, r.text || r.id])} selected={rule.requirement_ids} change={requirement_ids => update({ ...design, rules: design.rules.map(r => r.id === rule.id ? { ...r, requirement_ids } : r) })}/><button type="button" onClick={() => update({ ...design, rules: design.rules.filter(r => r.id !== rule.id) })}>移除步驟 {rule.id}</button></fieldset>)}
      <Choice label="新增轉換種類" value={op} values={operations} change={v => setOp(v as Op)}/><button type="button" onClick={() => { const input = design.rules.at(-1)?.id ?? design.sources[0]?.id ?? ''; const id = nextId('step', design.rules.map(r => r.id)); update({ ...design, rules: [...design.rules, newRule(op, id, input, design.requirements.map(r => r.id), fields[input] ?? [])], output: id }) }}>新增轉換步驟</button>
      <p className="fine">移除步驟或來源後，請核對其他步驟的輸入與欄位。保存時會由平台檢查完整流程。</p>
      <Choice label="最後輸出步驟" value={design.output} values={design.rules.map(r => [r.id, r.id])} change={output => update({ ...design, output })}/>
      <Text label="目標連線代號" value={design.target.connection_ref} change={connection_ref => update({ ...design, target: { ...design.target, connection_ref } })}/><Text label="目標 Schema" value={design.target.schema_name} change={schema_name => update({ ...design, target: { ...design.target, schema_name } })}/><Text label="目標資料表" value={design.target.table_name} change={table_name => update({ ...design, target: { ...design.target, table_name } })}/>
      <button type="button" onClick={() => update({ ...design, target: { ...design.target, fields: structuredClone(fields[design.output] ?? []) } })}>依輸出步驟帶入目標欄位</button>
      <Items label="目標欄位" rows={design.target.fields} blank={() => column()} change={targetFields => update({ ...design, target: { ...design.target, fields: targetFields } })} render={(f, set, i) => <ColumnFields label={`目標欄位 ${i + 1} `} value={f} change={set}/>}/>
      <p>寫入方式：新增資料；資料不符契約時拒絕整批。此階段只保存設計，不執行寫入。</p>
      <button className="primary" disabled={requirementsDirty || stale}>保存設計並預覽</button>
      <button type="button" onClick={() => void a.run(async () => { await send(path + '/drafts', 'POST', { base_version: `"${body.version}"`, spec: { kind: 'design', ...payload } }); await refresh(); a.setMessage('設計草稿已保存。') })}>保存設計草稿</button>
    </fieldset></form>
    <details><summary>設計草稿（{drafts.length}）</summary>{drafts.map(d => <p key={d.id}>{new Date(d.created_at).toLocaleString()} <button disabled={!editable || a.busy} onClick={() => onBuffer({ text: JSON.stringify({ requirement_revision_id: d.spec.requirement_revision_id, design: d.spec.design }), version: Number(d.base_version.replaceAll('"', '')), dirty: true })}>載入設計草稿</button></p>)}</details>
  </details></section>
}
