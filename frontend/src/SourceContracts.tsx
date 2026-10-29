import { useEffect, useState } from 'react'
import { api, ApiError, type Member } from './api'
import { SourceIntakes } from './SourceIntakes'
import { SourceUploads, type Upload } from './SourceUploads'
import { Empty, ErrorBox, Field, useAction, useCommand } from './ui'

type Kind = 'STRING' | 'INT64' | 'DECIMAL' | 'BOOLEAN' | 'DATE' | 'DATETIME'
type Column = { name: string; type: Kind; nullable: boolean; length?: number | null; byte_length?: number | null;
  precision?: number | null; scale?: number | null; timezone?: string | null; format?: string | null;
  classification?: 'PUBLIC' | 'INTERNAL' | 'CONFIDENTIAL' | 'RESTRICTED' }
type Contract = { name: string; description: string; data_nature: string; required: boolean; format: 'CSV' | 'XLSX';
  fields: Column[]; sheet_name: string | null; header_row: number; last_row: number | null; owner_user_id?: string | null }
type Source = { id: string; head_revision_id: string; version: number; contract: Contract; digest: string; created_by: string }
const blank = (): Contract => ({ name: '', description: '', data_nature: '合成資料', required: true, format: 'CSV',
  fields: [{ name: '', type: 'STRING', nullable: true, classification: 'INTERNAL' }], sheet_name: null, header_row: 1, last_row: null, owner_user_id: null })
const kinds: [Kind, string][] = [['STRING', '文字'], ['INT64', '整數'], ['DECIMAL', '精確小數'], ['BOOLEAN', '是／否'], ['DATE', '日期'], ['DATETIME', '日期時間']]

export function SourceContracts({ base, jobId, editable, canUpload, canReadData, members, active, onUse }: {
  base: string; jobId: string; editable: boolean; canUpload: boolean; canReadData: boolean; members: Member[]; active: boolean; onUse: (sources: { name: string; fields: string[] }[]) => void
}) {
  const [sources, setSources] = useState<Source[]>([])
  const [form, setForm] = useState<Contract>(blank)
  const [editing, setEditing] = useState<{ id: string; version: number } | null>(null)
  const [open, setOpen] = useState(false)
  const [focusUpload, setFocusUpload] = useState<Upload | null>(null)
  const a = useAction(); const send = useCommand()
  const latestEditing = sources.find(s => s.id === editing?.id)
  async function refresh() { setSources(await api<Source[]>(base + '/jobs/' + jobId + '/sources')) }
  useEffect(() => { if (active) void a.run(refresh) }, [base, jobId, active])
  function column(index: number, patch: Partial<Column>) { setForm(f => ({ ...f, fields: f.fields.map((c, i) => i === index ? { ...c, ...patch } : c) })) }
  function changeKind(index: number, kind: Kind) {
    const old = form.fields[index]
    setForm(f => ({ ...f, fields: f.fields.map((c, i) => i === index ? { name: old.name, nullable: old.nullable, classification: old.classification ?? 'INTERNAL', type: kind,
      ...(kind === 'DECIMAL' ? { precision: 18, scale: 2 } : {}), ...(kind === 'DATETIME' ? { format: 'ISO8601', timezone: 'Asia/Taipei' } : {}) } : c) }))
  }
  async function save() {
    try {
      await send(editing ? base + '/sources/' + editing.id + '/revisions' : base + '/jobs/' + jobId + '/sources', 'POST', form, editing?.version)
      await refresh(); setOpen(false); setEditing(null); setForm(blank()); a.setMessage('來源資料規格已保存。請核對需求中的來源說明是否也需要更新。')
    } catch (error) {
      if (error instanceof ApiError && error.code === 'SOURCE_VERSION_CONFLICT') {
        await refresh()
        a.setMessage('此表單內容仍保留，伺服器也已保存衝突草稿。請先核對最新來源版本。')
      }
      throw error
    }
  }
  return <section aria-label="來源資料規格"><div className="page-head"><div><h3>來源資料規格</h3><p className="muted fine">設定來源名稱、欄位與型別，作為檔案驗證依據。變更會產生新版本並要求重新審核。</p></div><button disabled={a.busy} onClick={() => void a.run(refresh)}>更新來源清單</button></div>
    <ErrorBox error={a.error}/>{a.message && <p className="notice" role="status">{a.message}</p>}
    <SourceIntakes base={base} jobId={jobId} canUpload={canUpload} canReadData={canReadData} members={members} active={active}
      onAdopt={async upload => { await refresh(); setFocusUpload(upload) }}/>
    {!sources.length && <Empty>尚未建立來源資料規格。</Empty>}
    {sources.map(s => <details key={s.id}><summary>{s.contract.name} · v{s.version} · {s.contract.format} · {s.contract.required ? '必填來源' : '選填來源'}</summary>
      <p>{s.contract.description || s.contract.data_nature} · 資料負責人：{members.find(m => m.user_id === s.contract.owner_user_id)?.username ?? members.find(m => m.user_id === s.created_by)?.username ?? '來源建立者'}</p><ul>{s.contract.fields.map(c => <li key={c.name}>{c.name} — {kinds.find(k => k[0] === c.type)?.[1]}{c.type === 'DECIMAL' ? ` (${c.precision}, ${c.scale})` : ''} · {c.nullable ? '允許空值' : '不可空值'} · {c.classification ?? 'INTERNAL'}</li>)}</ul>
      <p className="fine mono">固定指紋：{s.digest}</p>
      {editable && <button disabled={a.busy || open} onClick={() => { setForm(structuredClone(s.contract)); setEditing({ id: s.id, version: s.version }); setOpen(true) }}>修改 {s.contract.name} 規格</button>}
    </details>)}
    {editable && <div className="actions"><button disabled={a.busy || open} onClick={() => { setForm(blank()); setEditing(null); setOpen(true) }}>新增來源資料規格</button>
      <button disabled={a.busy || !sources.length || open} onClick={() => onUse(sources.map(s => ({ name: s.contract.name, fields: s.contract.fields.map(f => f.name) })))}>將目前來源名稱與欄位帶入需求說明</button></div>}
    {open && editable && <form onSubmit={e => { e.preventDefault(); void a.run(save) }}><fieldset disabled={a.busy} className="intake-form"><legend>{editing ? `修改來源（基準 v${editing.version}）` : '新增來源'}</legend>
      {editing && latestEditing && latestEditing.version !== editing.version && <div className="notice" role="alert">來源已有較新版本，您的表單內容仍保留。
        <details><summary>核對最新來源規格（v{latestEditing.version}）</summary><pre>{JSON.stringify(latestEditing.contract, null, 2)}</pre></details>
        <button type="button" onClick={() => setEditing({ ...editing, version: latestEditing.version })}>我已核對，採用最新來源基準</button></div>}
      <Field label="來源資料名稱"><input required maxLength={200} value={form.name} onChange={e => setForm({ ...form, name: e.target.value })}/></Field>
      <Field label="資料性質與用途"><input required maxLength={200} value={form.data_nature} onChange={e => setForm({ ...form, data_nature: e.target.value })}/></Field>
      <Field label="資料負責人"><select value={form.owner_user_id ?? ''} onChange={e => setForm({ ...form, owner_user_id: e.target.value || null })}><option value="">來源建立者（須具資料提供者角色）</option>{members.filter(m => m.roles.includes('source_owner') && m.eligible_roles.includes('source_owner')).map(m => <option key={m.user_id} value={m.user_id}>{m.username}</option>)}</select></Field>
      <Field label="來源補充說明"><textarea maxLength={4000} value={form.description} onChange={e => setForm({ ...form, description: e.target.value })}/></Field>
      <div className="checklist"><label><input type="checkbox" checked={form.required} onChange={e => setForm({ ...form, required: e.target.checked })}/>此來源必須到齊</label></div>
      <Field label="來源檔案格式"><select value={form.format} onChange={e => setForm({ ...form, format: e.target.value as 'CSV' | 'XLSX', sheet_name: e.target.value === 'XLSX' ? '' : null, header_row: 1, last_row: null })}><option value="CSV">CSV（UTF-8）</option><option value="XLSX">Excel（XLSX）</option></select></Field>
      {form.format === 'XLSX' && <div className="grid"><Field label="Excel 工作表名稱"><input required maxLength={31} value={form.sheet_name ?? ''} onChange={e => setForm({ ...form, sheet_name: e.target.value })}/></Field>
        <Field label="標題所在列"><input type="number" required min={1} max={1048576} value={form.header_row} onChange={e => setForm({ ...form, header_row: Number(e.target.value) })}/></Field>
        <Field label="最後資料列（留白則讀取全部）"><input type="number" min={form.header_row} max={1048576} value={form.last_row ?? ''} onChange={e => setForm({ ...form, last_row: e.target.value === '' ? null : Number(e.target.value) })}/></Field></div>}
      <p className="muted fine">欄位順序須與原檔相同。精確小數、長整數識別碼與日期建議在 Excel 中以文字保存。</p>
      {form.fields.map((c, i) => <fieldset className="source-card" key={i}><legend>欄位 {i + 1}</legend><div className="grid">
        <Field label={`欄位 ${i + 1} 名稱`}><input required maxLength={200} value={c.name} onChange={e => column(i, { name: e.target.value })}/></Field>
        <Field label={`欄位 ${i + 1} 型別`}><select value={c.type} onChange={e => changeKind(i, e.target.value as Kind)}>{kinds.map(([k, label]) => <option key={k} value={k}>{label}</option>)}</select></Field>
        <Field label={`欄位 ${i + 1} 資料分類`}><select value={c.classification ?? 'INTERNAL'} onChange={e => column(i, { classification: e.target.value as Column['classification'] })}><option value="PUBLIC">公開</option><option value="INTERNAL">內部</option><option value="CONFIDENTIAL">機密</option><option value="RESTRICTED">高度限制</option></select></Field>
        {c.type === 'STRING' && <Field label={`欄位 ${i + 1} 最多字元（選填）`}><input type="number" min={1} max={1048576} value={c.length ?? ''} onChange={e => column(i, { length: e.target.value === '' ? null : Number(e.target.value) })}/></Field>}
        {c.type === 'DECIMAL' && <><Field label={`欄位 ${i + 1} 總位數`}><input type="number" required min={1} max={38} value={c.precision ?? ''} onChange={e => column(i, { precision: Number(e.target.value) })}/></Field><Field label={`欄位 ${i + 1} 小數位數`}><input type="number" required min={0} max={c.precision ?? 38} value={c.scale ?? ''} onChange={e => column(i, { scale: Number(e.target.value) })}/></Field></>}
        {c.type === 'DATETIME' && <Field label={`欄位 ${i + 1} 時區`}><input required value={c.timezone ?? ''} onChange={e => column(i, { timezone: e.target.value })}/></Field>}
      </div><div className="checklist"><label><input type="checkbox" checked={c.nullable} onChange={e => column(i, { nullable: e.target.checked })}/>欄位 {i + 1} 允許空值</label></div>
        <button type="button" disabled={form.fields.length === 1} onClick={() => setForm({ ...form, fields: form.fields.filter((_, n) => n !== i) })}>移除欄位 {i + 1}</button>
      </fieldset>)}
      <div className="actions"><button type="button" onClick={() => setForm({ ...form, fields: [...form.fields, { name: '', type: 'STRING', nullable: true, classification: 'INTERNAL' }] })}>新增欄位</button><button className="primary">保存來源資料規格</button><button type="button" onClick={() => setOpen(false)}>關閉表單</button></div>
    </fieldset></form>}
    <SourceUploads base={base} jobId={jobId} sources={sources} editable={editable} canUpload={canUpload} canReadData={canReadData} active={active} focus={focusUpload}/>
  </section>
}
