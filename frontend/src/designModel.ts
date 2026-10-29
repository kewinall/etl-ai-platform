export type Kind = 'STRING' | 'INT64' | 'DECIMAL' | 'BOOLEAN' | 'DATE' | 'DATETIME'
export type Column = { name: string; type: Kind; nullable: boolean; length?: number | null; byte_length?: number | null; precision?: number | null; scale?: number | null; timezone?: string | null; format?: string | null }
export type Source = { id: string; head_revision_id: string; contract: { name: string; fields: Column[]; required: boolean } }
export type Order = { field: string; direction: 'ASC' | 'DESC'; nulls: 'FIRST' | 'LAST' }
export type Op = 'SELECT' | 'CAST' | 'FILTER' | 'SORT' | 'DEDUPLICATE' | 'AGGREGATE' | 'LEFT_JOIN'
export type Rule = { id: string; input: string; requirement_ids: string[]; op: Op; columns?: { source: string; target: string }[]; conversions?: { field: Column; rounding: string }[]; predicates?: { field: string; comparison: string; value: string | boolean | null }[]; order?: Order[]; keys?: string[] | { left: string; right: string }[]; null_keys?: string; ties?: string; groups?: string[]; metrics?: { op: string; source: string | null; output: Column }[]; right?: string; cardinality?: string; left_prefix?: string; right_prefix?: string }
export type Design = { schema_version: 1; requirements: { id: string; text: string; acceptance: string }[]; sources: { id: string; source_id: string; contract_revision_id: string }[]; rules: Rule[]; output: string; target: { connection_ref: string; schema_name: string; table_name: string; mode: 'APPEND'; error_policy: 'REJECT_BATCH'; fields: Column[] } }
export type SaveDesign = { requirement_revision_id: string; design: Design }
export const operations: [Op, string][] = [['SELECT', '選取與重新命名'], ['CAST', '型別轉換'], ['FILTER', '篩選'], ['SORT', '排序'], ['DEDUPLICATE', '去除重複'], ['AGGREGATE', '分組彙總'], ['LEFT_JOIN', '左側關聯']]
export const column = (name = '', type: Kind = 'STRING'): Column => ({ name, type, nullable: true, ...(type === 'DECIMAL' ? { precision: 18, scale: 2 } : {}), ...(type === 'DATE' ? { format: 'YYYY-MM-DD' } : {}), ...(type === 'DATETIME' ? { format: 'ISO8601', timezone: 'Asia/Taipei' } : {}) })
export const order = (): Order => ({ field: '', direction: 'ASC', nulls: 'LAST' })
export function nextId(prefix: string, ids: string[]) { let i = 1; while (ids.includes(prefix + i)) i++; return prefix + i }
export function blank(requirement: string): SaveDesign { return { requirement_revision_id: requirement, design: { schema_version: 1, requirements: [{ id: 'R1', text: '', acceptance: '' }], sources: [], rules: [], output: '', target: { connection_ref: '', schema_name: '', table_name: '', mode: 'APPEND', error_policy: 'REJECT_BATCH', fields: [] } } } }
export function newRule(op: Op, id: string, input: string, requirements: string[], fields: Column[]): Rule {
  const common = { id, input, requirement_ids: requirements, op }
  switch (op) {
    case 'SELECT': return { ...common, columns: fields.length ? fields.map(f => ({ source: f.name, target: f.name })) : [{ source: '', target: '' }] }
    case 'CAST': return { ...common, conversions: [{ field: column(fields[0]?.name ?? ''), rounding: 'ERROR' }] }
    case 'FILTER': return { ...common, predicates: [{ field: fields[0]?.name ?? '', comparison: 'EQ', value: '' }] }
    case 'SORT': return { ...common, order: [order()] }
    case 'DEDUPLICATE': return { ...common, keys: [], order: [order()], null_keys: 'REJECT', ties: 'REJECT' }
    case 'AGGREGATE': return { ...common, groups: [], metrics: [{ op: 'COUNT_ROWS', source: null, output: { ...column('count', 'INT64'), nullable: false } }] }
    case 'LEFT_JOIN': return { ...common, right: '', keys: [{ left: '', right: '' }], cardinality: 'MANY_TO_ONE', left_prefix: 'l_', right_prefix: 'r_' }
  }
}
// Suggestions only. The server independently validates every field and operation.
export function fieldSuggestions(design: Design, sources: Source[]): Record<string, Column[]> {
  const result: Record<string, Column[]> = {}
  for (const binding of design.sources) result[binding.id] = sources.find(s => s.id === binding.source_id)?.contract.fields ?? []
  for (const rule of design.rules) {
    const incoming = result[rule.input] ?? []
    let fields = incoming
    if (rule.op === 'SELECT') fields = (rule.columns ?? []).map(m => ({ ...(incoming.find(f => f.name === m.source) ?? column(m.source)), name: m.target }))
    if (rule.op === 'CAST') fields = incoming.map(f => rule.conversions?.find(c => c.field.name === f.name)?.field ?? f)
    if (rule.op === 'AGGREGATE') fields = [...incoming.filter(f => rule.groups?.includes(f.name)), ...(rule.metrics ?? []).map(m => m.output)]
    if (rule.op === 'LEFT_JOIN') fields = [...incoming.map(f => ({ ...f, name: (rule.left_prefix ?? '') + f.name })), ...(result[rule.right ?? ''] ?? []).map(f => ({ ...f, name: (rule.right_prefix ?? '') + f.name, nullable: true }))]
    result[rule.id] = fields
  }
  return result
}
