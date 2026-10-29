import { Field } from './ui'

type Source = { name: string; fields: string[]; [key: string]: unknown }

export function RequirementsForm({ value, disabled, onChange }: {
  value: Record<string, unknown>; disabled: boolean; onChange: (value: Record<string, unknown>) => void
}) {
  const sources = Array.isArray(value.sources) ? value.sources : []
  const compatible = (value.requirements === undefined || typeof value.requirements === 'string') &&
    (value.target === undefined || typeof value.target === 'string') &&
    (value.sources === undefined || Array.isArray(value.sources)) && sources.every(s => s && typeof s === 'object' &&
      typeof s.name === 'string' && Array.isArray(s.fields) && s.fields.every((f: unknown) => typeof f === 'string'))
  if (!compatible) return <p className="notice">此修訂含進階格式。內容已保留，請使用下方進階編輯檢視。</p>
  function changeSource(index: number, patch: Partial<Source>) {
    onChange({ ...value, sources: sources.map((s, i) => i === index ? { ...s, ...patch } : s) })
  }
  return <fieldset disabled={disabled} className="intake-form"><legend>需求說明</legend>
    <Field label="您希望完成什麼工作？"><textarea rows={5} value={String(value.requirements ?? '')}
      placeholder="例如：彙整每日訂單，依地區計算筆數與總金額；排除取消訂單，金額保留兩位小數。"
      onChange={e => onChange({ ...value, requirements: e.target.value })}/></Field>
    <Field label="預期成果與目標"><textarea rows={3} value={String(value.target ?? '')}
      placeholder="例如：產出每日地區彙總表，包含日期、地區、訂單筆數與金額。"
      onChange={e => onChange({ ...value, target: e.target.value })}/></Field>
    <h3>需求中的來源說明</h3><p className="muted fine">先列出手邊的表格或檔案與欄位名稱。精確型別、檔案格式與驗證規則可在下方「來源資料規格」設定。</p>
    {sources.map((s: Source, index) => <div className="source-card" key={index}>
      <Field label={`來源 ${index + 1} 名稱`}><input value={s.name} onChange={e => changeSource(index, { name: e.target.value })}/></Field>
      <Field label={`來源 ${index + 1} 欄位名稱（每行一個）`}><textarea rows={3} value={s.fields.join('\n')}
        onChange={e => changeSource(index, { fields: e.target.value.split('\n') })}/></Field>
      <button type="button" onClick={() => onChange({ ...value, sources: sources.filter((_, i) => i !== index) })}>移除來源說明 {index + 1}</button>
    </div>)}
    <button type="button" onClick={() => onChange({ ...value, sources: [...sources, { name: '', fields: [''] }] })}>新增來源說明</button>
    <p className="muted fine">目前由您確認需求；AI 解析與建議尚未開放。表單保存後仍保留版本、衝突草稿與人工審核。</p>
  </fieldset>
}
