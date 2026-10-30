import { Field } from './ui'

type Source = { name: string; fields: string[]; [key: string]: unknown }
type Question = { id: string; question: string; answer: string }

export function RequirementsForm({ value, disabled, onChange }: {
  value: Record<string, unknown>; disabled: boolean; onChange: (value: Record<string, unknown>) => void
}) {
  const sources = Array.isArray(value.sources) ? value.sources : []
  const questions = Array.isArray(value.questions) ? value.questions : []
  const compatible = (value.requirements === undefined || typeof value.requirements === 'string') &&
    (value.target === undefined || typeof value.target === 'string') &&
    (value.sources === undefined || Array.isArray(value.sources)) && sources.every(s => s && typeof s === 'object' &&
      typeof s.name === 'string' && Array.isArray(s.fields) && s.fields.every((f: unknown) => typeof f === 'string')) &&
    (value.questions === undefined || Array.isArray(value.questions)) && questions.every(q => q && typeof q === 'object' &&
      typeof q.id === 'string' && typeof q.question === 'string' && typeof q.answer === 'string')
  if (!compatible) return <p className="notice">此修訂含進階格式。內容已保留，請使用下方進階編輯檢視。</p>
  function changeSource(index: number, patch: Partial<Source>) {
    onChange({ ...value, sources: sources.map((s, i) => i === index ? { ...s, ...patch } : s) })
  }
  function changeQuestion(index: number, patch: Partial<Question>) {
    onChange({ ...value, questions: questions.map((q, i) => i === index ? { ...q, ...patch } : q) })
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
    <h3>待釐清問題與人工回答</h3><p className="muted fine">把仍有歧義的計算方式、欄位定義或例外處理記在這裡。未回答的問題會阻擋需求送審；回答會隨需求修訂固定保存。</p>
    {questions.map((q: Question, index) => <div className="source-card" key={q.id}>
      <h4>{q.id} · {q.answer.trim() ? '已回答' : '待回答'}</h4>
      <Field label={`${q.id} 待釐清問題`}><textarea required maxLength={2000} rows={2} value={q.question}
        onChange={e => changeQuestion(index, { question: e.target.value })}/></Field>
      <Field label={`${q.id} 人工回答`}><textarea maxLength={4000} rows={3} value={q.answer}
        onChange={e => changeQuestion(index, { answer: e.target.value })}/></Field>
      <button type="button" onClick={() => onChange({ ...value, questions: questions.filter((_, i) => i !== index) })}>移除問題 {q.id}</button>
    </div>)}
    <button type="button" disabled={questions.length >= 50} onClick={() => {
      let number = 1
      while (questions.some((q: Question) => q.id === `Q${number}`)) number += 1
      onChange({ ...value, questions: [...questions, { id: `Q${number}`, question: '', answer: '' }] })
    }}>新增待釐清問題</button>
    <label className="checklist"><input type="checkbox" checked={value.ai_data_policy === 'SYNTHETIC'}
      onChange={e => onChange({ ...value, ai_data_policy: e.target.checked ? 'SYNTHETIC' : undefined })}/>
      這份文字需求與準備提供給 AI 的來源名稱、欄位與說明都是合成資料；不含原檔、樣本值或客戶資料。</label>
    <p className="muted fine">未勾選時仍可完成無 AI 設計與審核。AI 只提供候選建議，人工仍需核對並保存修訂。</p>
  </fieldset>
}
