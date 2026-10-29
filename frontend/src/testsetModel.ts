import type { Column, Design } from './designModel'
export type Cell = string | boolean | null
export type Row = Record<string, Cell>
export type Expected = { kind: 'ROWS'; rows: Row[]; ordered: boolean } | { kind: 'ERROR'; code: string }
export type TestCase = { id: string; purpose: string; requirement_ids: string[]; samples: Record<string, Row[]>; expected: Expected }
export type TestPlan = { schema_version: 1; cases: TestCase[] }
export type Testset = { id: string; number: number; design_revision_id: string; plan: TestPlan; digest: string; change_reason: string | null }
export type SaveTestset = { design_revision_id: string; plan: TestPlan; change_reason?: string }
export type FixedDesign = { id: string; number: number; design_digest: string; design: Design; static_preview: { nodes: { id: string; fields: Column[] }[] } }
export type OracleContext = { fingerprint: string; blocking_reasons: string[]; confirmation: { id: string; fingerprint: string } | null; evaluation_status: string; latest_evaluation_id: string | null }
export const dataErrors: [string, string][] = [
  ['INTEGER_INVALID', '整數格式錯誤'], ['INTEGER_OVERFLOW', '整數超出範圍'], ['DECIMAL_INVALID', '小數格式錯誤'], ['DECIMAL_OVERFLOW', '小數超出位數'],
  ['DECIMAL_ROUNDING_REQUIRED', '小數需要捨入'], ['INTEGER_ROUNDING_REQUIRED', '整數需要捨入'], ['BOOLEAN_INVALID', '布林格式錯誤'], ['DATE_INVALID', '日期格式錯誤'],
  ['DATETIME_INVALID', '日期時間格式錯誤'], ['STRING_LENGTH_EXCEEDED', '字元長度超限'], ['STRING_BYTES_EXCEEDED', '位元組長度超限'], ['DESIGN_NULL_NOT_ALLOWED', '不允許 NULL'],
  ['DESIGN_LITERAL_TYPE', '值與型別不符'], ['SOURCE_CELL_INVALID', '來源儲存格無效'], ['JOIN_RIGHT_NOT_UNIQUE', '右側關聯鍵不唯一'], ['JOIN_LEFT_NOT_UNIQUE', '左側關聯鍵不唯一'],
  ['DEDUP_NULL_KEY', '去重鍵為 NULL'], ['DEDUP_UNRESOLVED_TIE', '去重排序無法決定先後'], ['PREVIEW_ROW_FIELDS', '樣本欄位不符合契約']
]
export const reasons: Record<string, string> = { TESTSET_NOT_DEFINED: '尚未保存測試集', TEST_COVERAGE_INCOMPLETE: '尚有需求未對應測試', POSITIVE_CASE_REQUIRED: '至少需要一個預期結果案例', NEGATIVE_CASE_REQUIRED: '至少需要一個預期錯誤案例', TESTSET_SUPERSEDED: '測試集已有新版本', DESIGN_CHANGED: '設計已有新版本', REQUIREMENTS_CHANGED: '需求已變更', SOURCE_CONTRACT_CHANGED: '來源規格已變更', DESIGN_REQUIRED_SOURCE_MISSING: '設計尚未包含必填來源', EVALUATOR_CHANGED: '評估器版本已改變', EVALUATION_NOT_PASSED: '樣本評估尚未通過', ORACLE_CONFIRMATION_CHANGED: '人工答案確認已變更' }
export const reasonText = (value: string) => reasons[value] ?? value
