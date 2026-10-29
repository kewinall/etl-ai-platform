import { Choice, Items, Text } from './DesignFields'
import type { Column } from './designModel'
import type { Cell, Row } from './testsetModel'
export function SampleRows({ label, rows, fields, change }: { label: string; rows: Row[]; fields: Column[]; change: (v: Row[]) => void }) {
  return <Items<Row> label={label} rows={rows} blank={() => Object.fromEntries(fields.map(f => [f.name, '']))} change={change} render={(row, set, index) => <>
    {Array.from(new Set([...fields.map(f => f.name), ...Object.keys(row)])).map(name => {
      const present = Object.hasOwn(row, name)
      const value = row[name]
      const kind = !present ? 'MISSING' : value === null ? 'NULL' : typeof value === 'boolean' ? String(value) : 'TEXT'
      const prefix = `${label} 第 ${index + 1} 列 ${name}`
      const setCell = (v: Cell) => set({ ...row, [name]: v })
      return <div key={name}><p className="fine">{name} · {fields.find(f => f.name === name)?.type ?? '舊版欄位（請核對）'}</p>
        <Choice label={prefix + ' 值類型'} value={kind} values={[[ 'TEXT', '文字／精確數值（空白為空字串）' ], ['NULL', 'NULL（沒有值）'], ['true', '布林：是'], ['false', '布林：否'], ['MISSING', '缺少欄位（反例測試）']]} change={v => { if (v === 'MISSING') { const copy = { ...row }; delete copy[name]; set(copy) } else setCell(v === 'NULL' ? null : v === 'true' ? true : v === 'false' ? false : typeof value === 'string' ? value : '') }}/>
        {kind === 'TEXT' && <Text label={prefix + ' 值'} value={String(value ?? '')} change={setCell}/>}
      </div>
    })}
  </>}/>
}
