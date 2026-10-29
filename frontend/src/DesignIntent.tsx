import { useEffect, useState } from 'react'
import { api } from './api'
import { ErrorBox, useAction, useCommand } from './ui'

type Metric = { rule_id: string; output: string; operation: string; source: string | null }
type IntentHead = { design_revision_id: string | null; design_digest: string | null; version: number; metrics: Metric[]; confirmation: { intent_digest: string; confirmed_by: string } | null }
const meanings = [
  ['COUNT_ROWS', '全部資料列，NULL 也計入'],
  ['COUNT_NON_NULL', '指定欄位的非 NULL 筆數'],
  ['SUM', '指定欄位加總'], ['MIN', '指定欄位最小值'], ['MAX', '指定欄位最大值'],
]
export function DesignIntent({ path, designId, editable, dirty, active, onConfirmed }: { path: string; designId: string; editable: boolean; dirty: boolean; active: boolean; onConfirmed: () => Promise<void> }) {
  const [head, setHead] = useState<IntentHead | null>(null)
  const [choices, setChoices] = useState<string[]>([])
  const [confirmed, setConfirmed] = useState(false)
  const a = useAction(); const send = useCommand()
  async function refresh() {
    const value = await api<IntentHead>(path + '/design/intent')
    setHead(value); setChoices(value.metrics.map(() => '')); setConfirmed(false)
  }
  useEffect(() => { if (active) void a.run(refresh) }, [path, designId, active])
  async function save() {
    if (!head || head.design_revision_id !== designId || !head.design_digest) return
    await send(path + '/design/revisions/' + designId + '/intent', 'POST', {
      design_digest: head.design_digest, confirmed: true,
      metrics: head.metrics.map((metric, index) => ({ rule_id: metric.rule_id, output: metric.output, meaning: choices[index] })),
    }, head.version)
    await refresh(); await onConfirmed(); a.setMessage('此設計版本的轉換與計數語意已確認。')
  }
  return <section className="source-card" aria-label="設計語意確認"><h4>人工確認設計語意</h4>
    <p className="muted fine">請依需求核對固定設計的每個彙總項目。全部資料列與非 NULL 筆數不可互換；確認只綁定此設計版本，不會執行 ETL。</p>
    <ErrorBox error={a.error}/>{a.message && <p role="status" className="notice">{a.message}</p>}
    {head?.confirmation ? <p className="notice">此版本已確認，指紋 {head.confirmation.intent_digest.slice(0, 12)}。</p> : <>
      {head?.metrics.map((metric, index) => <label key={`${metric.rule_id}:${metric.output}`} className="field">{metric.rule_id} · {metric.output}（來源：{metric.source ?? '整筆資料'}；目前設計：{metric.operation}）
        <select value={choices[index] ?? ''} onChange={e => setChoices(previous => previous.map((choice, i) => i === index ? e.target.value : choice))}>
          <option value="">請人工選擇預期語意</option>{meanings.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>)}
      {head && !head.metrics.length && <p>此設計沒有彙總步驟，請核對其他轉換與目標欄位。</p>}
      <label className="checklist"><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)}/>我已對照需求、來源、轉換、目標與錯誤策略，確認此固定設計版本</label>
      <button type="button" disabled={!editable || dirty || a.busy || !head || head.design_revision_id !== designId || !confirmed || choices.some(choice => !choice)} onClick={() => void a.run(save)}>確認此版本語意</button>
    </>}
  </section>
}
