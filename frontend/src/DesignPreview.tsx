import { useState } from 'react'

type Column = { name: string; type: string; nullable: boolean; length?: number | null; byte_length?: number | null; precision?: number | null; scale?: number | null }
type Rule = Record<string, unknown>
export type DesignVersion = { id: string; number: number; design_digest: string; preview_digest: string; design: { requirements: { id: string; text: string; acceptance: string }[] }; static_preview: { nodes: { id: string; op: string; inputs?: string[]; fields: Column[]; rule?: Rule }[]; coverage: Record<string, string[]>; target: { connection_ref: string; schema_name: string; table_name: string; fields: Column[] } } }
const operations: Record<string, string> = { SOURCE: '來源', SELECT: '選取與重新命名', CAST: '型別轉換', FILTER: '篩選', SORT: '排序', DEDUPLICATE: '去除重複', AGGREGATE: '分組彙總', LEFT_JOIN: '左側關聯' }
const objects = (value: unknown): Rule[] => Array.isArray(value) ? value.filter(v => v && typeof v === 'object') : []
const names = (value: unknown): string => Array.isArray(value) ? value.map(String).join('、') : String(value ?? '')
const object = (value: unknown): Rule => value && typeof value === 'object' ? value as Rule : {}
function describe(op: string, rule: Rule = {}) {
  if (op === 'SELECT') return objects(rule.columns).map(c => `${c.source} → ${c.target}`).join('；')
  if (op === 'CAST') return objects(rule.conversions).map(c => `${object(c.field).name} → ${object(c.field).type}（捨入：${c.rounding}）`).join('；')
  if (op === 'FILTER') return objects(rule.predicates).map(c => `${c.field} ${c.comparison} ${c.value === null ? 'NULL' : c.value ?? ''}`).join(' 且 ')
  if (op === 'SORT') return objects(rule.order).map(c => `${c.field} ${c.direction}（NULL：${c.nulls}）`).join('；')
  if (op === 'DEDUPLICATE') return `鍵：${names(rule.keys)}；保留順序：${objects(rule.order).map(c => `${c.field} ${c.direction}`).join('、')}；NULL 鍵：${rule.null_keys}；無法決定先後：${rule.ties}`
  if (op === 'AGGREGATE') return `分組：${names(rule.groups) || '全體'}；${objects(rule.metrics).map(c => `${c.op}(${c.source ?? '*'}) → ${object(c.output).name}`).join('；')}`
  if (op === 'LEFT_JOIN') return `關聯 ${rule.right}：${objects(rule.keys).map(c => `${c.left} = ${c.right}`).join(' 且 ')}；關係：${rule.cardinality}`
  return '依已保存的來源契約讀取欄位。'
}
function columns(fields: Column[]) { return fields.map(f => `${f.name}：${f.type}${f.precision ? `(${f.precision},${f.scale})` : ''}${f.length ? `／${f.length} 字元` : ''}${f.byte_length ? `／${f.byte_length} bytes` : ''}／${f.nullable ? '允許 NULL' : '必填'}`).join('；') }
export function DesignPreview({ version }: { version: DesignVersion }) {
  const preview = version.static_preview
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [routeMode, setRouteMode] = useState<'data' | 'error'>('data')
  const selected = preview.nodes.find(node => node.id === selectedId) ?? preview.nodes[0]
  const byId = new Map(preview.nodes.map(node => [node.id, node]))
  const ancestors = new Set<string>()
  const descendants = new Set<string>()
  function walkUp(id: string) {
    for (const parent of byId.get(id)?.inputs ?? []) {
      if (ancestors.has(parent)) continue
      ancestors.add(parent); walkUp(parent)
    }
  }
  function walkDown(id: string) {
    for (const child of preview.nodes.filter(node => node.inputs?.includes(id))) {
      if (descendants.has(child.id)) continue
      descendants.add(child.id); walkDown(child.id)
    }
  }
  if (selected) { walkUp(selected.id); walkDown(selected.id) }
  const upstream = preview.nodes.filter(node => ancestors.has(node.id))
  const downstream = preview.nodes.filter(node => descendants.has(node.id))
  const choose = (id: string) => { setSelectedId(id); setRouteMode('data') }
  return <section aria-label="設計預覽"><h3>設計 v{version.number} · 流程與欄位對照</h3>
    <p className="notice">這是設計審核，不會執行 ETL 或寫入目標。資料集、預期答案與執行許可於 S4 確認。</p>
    <h4>需求對照</h4><ul>{version.design.requirements.map(r => <li key={r.id}><strong>{r.text}</strong><p>驗收條件：{r.acceptance}</p><p>對應步驟：{preview.coverage[r.id]?.join(' → ')}</p></li>)}</ul>
    <p className="muted fine">選取步驟可查看上下游資料路徑與整批拒絕路徑；這是固定設計的靜態核對，尚未執行資料。</p>
    <ol>{preview.nodes.map(n => <li key={n.id}><button type="button" aria-pressed={selected?.id === n.id}
      onClick={() => choose(n.id)}><strong>{n.id} · {operations[n.op] ?? n.op}</strong></button>
      <p>{n.inputs?.length ? `輸入：${n.inputs.join('、')}` : '來源步驟'}</p><p>{describe(n.op, n.rule)}</p><p className="fine">輸出欄位：{columns(n.fields)}</p></li>)}</ol>
    {selected && <div className="source-card" role="region" aria-label={`步驟 ${selected.id} 路徑核對`}>
      <h4>{selected.id} · {operations[selected.op] ?? selected.op}</h4>
      <div className="actions"><button type="button" aria-pressed={routeMode === 'data'} onClick={() => setRouteMode('data')}>查看資料路徑</button>
        <button type="button" aria-pressed={routeMode === 'error'} onClick={() => setRouteMode('error')}>查看拒絕路徑</button></div>
      {routeMode === 'data' ? <><p>資料路徑：上游 {upstream.map(node => node.id).join('、') || '來源契約'} → 目前 {selected.id} → 後續 {downstream.map(node => node.id).join('、') || '直接到目標'} → 目標。</p>
        <p>目前步驟輸入：{selected.inputs?.length ? selected.inputs.join('、') : '來源契約'}；輸出欄位：{columns(selected.fields)}</p>
        <div className="actions">{[...upstream.slice(-2), ...downstream.slice(0, 2)].map(node => <button type="button" key={node.id} onClick={() => choose(node.id)}>查看 {node.id}</button>)}</div></>
        : <><p role="status">拒絕路徑：上游 {upstream.map(node => node.id).join('、') || '來源契約'} → 目前 {selected.id} → REJECT_BATCH。</p>
          <p>若此步驟的輸入或轉換不符固定契約，整批拒絕且目標不寫入。此圖只說明設計策略，尚未產生實際錯誤或執行證據。</p></>}
    </div>}
    <h4>目標與錯誤策略</h4><p>{preview.target.connection_ref} ／ {preview.target.schema_name}.{preview.target.table_name}</p><p>寫入方式：新增資料；資料不符契約時：拒絕整批。</p><p className="fine">{columns(preview.target.fields)}</p>
    <details><summary>固定版本識別</summary><p className="mono">設計：{version.design_digest}</p><p className="mono">預覽：{version.preview_digest}</p></details>
  </section>
}
