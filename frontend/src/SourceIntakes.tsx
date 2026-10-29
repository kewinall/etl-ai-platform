import { useEffect, useRef, useState } from 'react'
import { api, type Member } from './api'
import { hashFile } from './fileHash'
import { Empty, ErrorBox, Field, useAction, useCommand } from './ui'

type Format = 'CSV' | 'XLSX'
type Kind = 'STRING' | 'INT64' | 'DECIMAL' | 'BOOLEAN' | 'DATE' | 'DATETIME'
type Classification = 'PUBLIC' | 'INTERNAL' | 'CONFIDENTIAL' | 'RESTRICTED'
type FieldValue = { name: string; type: Kind; classification: Classification; nullable: boolean;
  precision?: number; scale?: number; format?: string; timezone?: string }
type Contract = { name: string; description: string; data_nature: string; owner_user_id: string;
  required: boolean; format: Format; fields: FieldValue[]; sheet_name: string | null; header_row: number; last_row: null }
type Intake = { id: string; filename: string; format: Format; sheet_name: string | null; header_row: number;
  expected_bytes: number; expected_digest: string; received_bytes: number; status: string; original_id: string | null }
type Suggestion = { name: string; type: Kind; observed_null: boolean; sampled_non_null: number; sampled_null: number;
  precision?: number; scale?: number; timezone_required?: boolean }
type Discovery = { status: string; attempt: { error_code: string | null } | null;
  receipt: { valid: boolean; result: { code?: string; details?: Record<string, unknown>;
    result?: { columns: string[]; row_count: number; sheet?: string; header_row?: number;
      type_suggestions?: { sampled_rows: number; fields: Suggestion[] } } } } | null }
type Adoption = { fingerprint: string; ready: boolean; adopted_upload: { id: string; source_id: string } | null;
  snapshot: { source_digest: string; size_bytes: number; columns: string[]; sheet_name: string | null } }
type AdoptedUpload = { id: string; source_id: string; business_date: string; batch_code: string; status: string;
  filename: string; received_bytes: number; expected_bytes: number; expected_digest: string; original_id: string | null;
  contract_revision_id: string }

const kinds: [Kind, string][] = [['STRING', '文字'], ['INT64', '整數'], ['DECIMAL', '精確小數'],
  ['BOOLEAN', '是／否'], ['DATE', '日期'], ['DATETIME', '日期時間']]
const classes: [Classification, string][] = [['PUBLIC', '公開'], ['INTERNAL', '內部'],
  ['CONFIDENTIAL', '機密'], ['RESTRICTED', '高度限制']]
const labels: Record<string, string> = { UPLOADING: '上傳中／可續傳', QUEUED: '等待分析', PARSING: '分析中',
  VALID: '結構分析完成', INVALID: '檔案結構不符', UNKNOWN: '失聯待核對', ABANDONED: '已核對結案',
  EXPIRED: '上傳逾時', CANCELLED: '已取消' }
const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10)

function initialContract(intake: Intake, discovery: Discovery, owner: string): Contract {
  const parsed = discovery.receipt?.result.result
  const suggestions = new Map((parsed?.type_suggestions?.fields ?? []).map(field => [field.name, field]))
  return { name: intake.filename.replace(/\.(csv|xlsx)$/i, ''), description: '', data_nature: '',
    owner_user_id: owner, required: true, format: intake.format, sheet_name: parsed?.sheet ?? null,
    header_row: intake.header_row, last_row: null,
    fields: (parsed?.columns ?? []).map(name => {
      const suggestion = suggestions.get(name)
      const kind = suggestion?.sampled_non_null ? suggestion.type : 'STRING'
      return { name, type: kind, classification: 'INTERNAL', nullable: true,
        ...(kind === 'DECIMAL' ? { precision: suggestion?.precision ?? 18, scale: suggestion?.scale ?? 2 } : {}),
        ...(kind === 'DATETIME' ? { format: 'ISO8601', timezone: '' } : {}) }
    }) }
}

export function SourceIntakes({ base, jobId, canUpload, canReadData, members, active, onAdopt }: {
  base: string; jobId: string; canUpload: boolean; canReadData: boolean; members: Member[]; active: boolean;
  onAdopt: (upload: AdoptedUpload) => Promise<void>
}) {
  const [history, setHistory] = useState<Intake[]>([])
  const [current, setCurrent] = useState<Intake | null>(null)
  const [file, setFile] = useState<File | null>(null)
  const [fileKey, setFileKey] = useState(0)
  const [sheet, setSheet] = useState('')
  const [headerRow, setHeaderRow] = useState(1)
  const [discovery, setDiscovery] = useState<Discovery | null>(null)
  const [adoption, setAdoption] = useState<Adoption | null>(null)
  const [contract, setContract] = useState<Contract | null>(null)
  const [businessDate, setBusinessDate] = useState(today)
  const [batch, setBatch] = useState('B01')
  const [acknowledged, setAcknowledged] = useState(false)
  const [progress, setProgress] = useState('')
  const a = useAction(); const send = useCommand()
  const stopped = useRef(false); const mounted = useRef(true); const hashing = useRef<AbortController | null>(null)
  const format: Format | null = file?.name.toLowerCase().endsWith('.xlsx') ? 'XLSX' : file?.name.toLowerCase().endsWith('.csv') ? 'CSV' : null
  const path = current ? base + '/intakes/' + current.id : ''
  const pending = current?.status === 'UPLOADING'

  useEffect(() => { mounted.current = true; return () => { mounted.current = false; stopped.current = true; hashing.current?.abort() } }, [])
  useEffect(() => { if (!active) { stopped.current = true; hashing.current?.abort() } }, [active])
  async function refresh() {
    const rows = await api<Intake[]>(base + '/jobs/' + jobId + '/intakes')
    if (mounted.current) setHistory(rows)
  }
  useEffect(() => { if (active) void refresh().catch(a.setError) }, [base, jobId, active])
  useEffect(() => {
    if (!active || !current || !['QUEUED', 'PARSING', 'VALID', 'INVALID', 'UNKNOWN', 'ABANDONED'].includes(current.status)) return
    let cancelled = false
    const id = current.id
    async function poll() {
      try {
        const value = await api<Discovery>(base + '/intakes/' + id + '/discovery')
        if (cancelled) return
        setDiscovery(value)
        setCurrent(old => old?.id === id ? { ...old, status: value.status } : old)
        setHistory(old => old.map(row => row.id === id ? { ...row, status: value.status } : row))
        if (value.status === 'VALID' && canReadData) {
          const context = await api<Adoption>(base + '/intakes/' + id + '/adoption-context')
          if (!cancelled) setAdoption(context)
        }
      } catch (error) { if (!cancelled) a.setError(error) }
    }
    void poll()
    const timer = ['QUEUED', 'PARSING'].includes(current.status) ? setInterval(() => void poll(), 2000) : undefined
    return () => { cancelled = true; clearInterval(timer) }
  }, [base, current?.id, current?.status, active, canReadData])
  useEffect(() => {
    if (current?.status === 'VALID' && discovery?.receipt?.valid && adoption?.ready && !contract && canReadData) {
      setContract(initialContract(current, discovery, ''))
    }
  }, [current?.id, current?.status, discovery, adoption?.ready, canReadData])

  function clear() {
    stopped.current = true; hashing.current?.abort()
    setCurrent(null); setFile(null); setFileKey(n => n + 1); setSheet(''); setHeaderRow(1)
    setDiscovery(null); setAdoption(null); setContract(null); setAcknowledged(false); setProgress('')
  }
  async function inspect(row: Intake) {
    clear(); setCurrent(await api<Intake>(base + '/intakes/' + row.id))
  }
  async function transmit() {
    if (!file || !format || !canUpload) throw new Error('請選擇 CSV 或 XLSX 來源檔。')
    const limit = format === 'CSV' ? 500000000 : 100000000
    if (!file.size || file.size > limit) throw new Error(`檔案大小須為 1 至 ${limit.toLocaleString()} bytes。`)
    stopped.current = false
    const controller = new AbortController(); hashing.current = controller
    setProgress('正在檢查檔案…')
    const digest = await hashFile(file, bytes => setProgress(`檔案檢查 ${Math.floor(bytes * 100 / file.size)}%`), controller.signal)
    hashing.current = null
    if (!mounted.current || stopped.current) return
    let intake = current ? await api<Intake>(base + '/intakes/' + current.id) : null
    if (intake && (intake.expected_digest !== digest || intake.expected_bytes !== file.size || intake.format !== format)) {
      throw new Error('續傳必須重新選擇同一份、同一格式的原檔；目前檔案不符。')
    }
    if (intake && intake.status !== 'UPLOADING') {
      setCurrent(intake); await refresh(); a.setMessage('此檔案已完成傳送或已結案，請查看分析狀態。'); return
    }
    if (!intake) {
      intake = await send<Intake>(base + '/jobs/' + jobId + '/intakes', 'POST', {
        filename: file.name, format, sheet_name: format === 'XLSX' ? sheet || null : null,
        header_row: format === 'XLSX' ? headerRow : 1, size_bytes: file.size, digest })
    }
    if (mounted.current) setCurrent(intake)
    let offset = intake.received_bytes
    while (offset < file.size) {
      if (stopped.current || !mounted.current) { if (mounted.current) a.setMessage('已暫停；請在上傳期限內續傳。'); return }
      const updated = await api<{ received_bytes: number }>(base + '/intakes/' + intake.id + '/chunks/' + offset,
        'PUT', file.slice(offset, Math.min(offset + 524288, file.size)), { binary: true, key: `intake-chunk-${intake.id}-${offset}` })
      offset = updated.received_bytes
      if (mounted.current) { setCurrent({ ...intake, received_bytes: offset }); setProgress(`已傳送 ${offset.toLocaleString()} / ${file.size.toLocaleString()} bytes`) }
    }
    if (stopped.current || !mounted.current) return
    const sealed = await send<Intake>(base + '/intakes/' + intake.id + '/finalize', 'POST', {})
    if (mounted.current) { setCurrent(sealed); setFile(null); setFileKey(n => n + 1); setProgress('原檔已保存，等待結構分析。'); await refresh() }
  }
  function field(index: number, patch: Partial<FieldValue>) {
    setContract(old => old ? { ...old, fields: old.fields.map((value, at) => at === index ? { ...value, ...patch } : value) } : old)
  }
  function kind(index: number, value: Kind) {
    setContract(old => old ? { ...old, fields: old.fields.map((entry, at) => at !== index ? entry : {
      name: entry.name, classification: entry.classification, nullable: entry.nullable, type: value,
      ...(value === 'DECIMAL' ? { precision: 18, scale: 2 } : {}),
      ...(value === 'DATETIME' ? { format: 'ISO8601', timezone: '' } : {}) }) } : old)
  }
  async function adopt() {
    if (!current || !adoption?.ready || !contract || !acknowledged) throw new Error('請先核對分析結果與契約內容。')
    const result = await send<{ upload: AdoptedUpload }>(path + '/adopt', 'POST', {
      fingerprint: adoption.fingerprint, acknowledged: true, contract,
      business_date: businessDate, batch_code: batch })
    setAdoption({ ...adoption, ready: false, adopted_upload: { id: result.upload.id, source_id: result.upload.source_id } })
    setAcknowledged(false); await onAdopt(result.upload)
    a.setMessage('來源契約已保存；同一原檔正在依所選型別重新驗證，完成後仍須資料負責人確認。')
  }
  const parsed = discovery?.receipt?.result.result
  const suggestions = new Map((parsed?.type_suggestions?.fields ?? []).map(value => [value.name, value]))
  const owners = members.filter(member => member.roles.includes('source_owner') && member.eligible_roles.includes('source_owner'))
  return <section aria-label="先上傳檔案建立來源"><hr/><div className="page-head"><div><h3>先上傳檔案建立來源</h3><p className="muted fine">選擇 CSV 或 Excel，先看欄位與型別建議，再由人確認來源規格。分析不會自動建立契約，也不會把樣本送給 AI。</p></div><button disabled={a.busy} onClick={() => void a.run(refresh)}>更新檔案清單</button></div>
    <ErrorBox error={a.error}/>{a.message && <p className="notice" role="status">{a.message}</p>}
    {canUpload && (!current || pending) && <fieldset className="intake-form" disabled={a.busy}><legend>{pending ? '續傳原檔' : '選擇原檔'}</legend>
      <Field label="先選 CSV／Excel 檔案"><input key={fileKey} type="file" accept=".csv,.xlsx" onChange={event => setFile(event.target.files?.[0] ?? null)}/></Field>
      {format === 'XLSX' && !pending && <div className="grid"><Field label="工作表名稱（留白使用第一張）"><input maxLength={31} value={sheet} onChange={event => setSheet(event.target.value)}/></Field>
        <Field label="標題所在列"><input type="number" min={1} max={1048576} value={headerRow} onChange={event => setHeaderRow(Number(event.target.value))}/></Field></div>}
      {pending && <p>已收到 {current.received_bytes.toLocaleString()} / {current.expected_bytes.toLocaleString()} bytes。請重新選擇同一份檔案續傳。</p>}
      <p className="fine muted">CSV 上限 500 MB；XLSX 上限 100 MB。上傳超過 30 分鐘或閒置 2 分鐘會逾時。</p>
      <button className="primary" disabled={!file || !format || a.busy} onClick={() => void a.run(transmit)}>{pending ? '繼續傳送原檔' : '檢查並分析檔案'}</button>
    </fieldset>}
    {a.busy && <button onClick={() => { stopped.current = true; hashing.current?.abort() }}>暫停傳送</button>}
    {progress && <p role="status">{progress}</p>}
    {current && <div className="source-card"><h4>{current.filename}</h4><p role="status">檔案狀態：{labels[current.status] ?? current.status}</p>
      <p className="fine mono">原檔 SHA256：{current.expected_digest}</p>
      {discovery?.attempt?.error_code && <p className="notice">分析原因：{discovery.attempt.error_code}</p>}
      {discovery?.receipt?.result.code && <p className="notice">檔案原因：{discovery.receipt.result.code}</p>}
      {discovery?.receipt?.result.details && <details><summary>查看問題位置</summary><pre>{JSON.stringify(discovery.receipt.result.details, null, 2)}</pre></details>}
      {parsed && <><p>資料列數：{parsed.row_count.toLocaleString()}；分析取樣 {parsed.type_suggestions?.sampled_rows ?? 0} 列。型別是建議，尚未成為契約。</p>
        <p className="fine muted">此畫面只顯示欄位結構與統計，不含任何儲存格樣本值。</p></>}
      {canReadData && current.original_id && <a href={'/api' + base + '/intakes/' + current.id + '/download'}>下載此原檔</a>}
      {current.status === 'UPLOADING' && canUpload && <button disabled={a.busy} onClick={() => void a.run(async () => {
        await send(path + '/cancel', 'POST', {}); setCurrent({ ...current, status: 'CANCELLED' }); await refresh()
      })}>取消此檔案</button>}
      {current.status === 'VALID' && !canReadData && <p className="notice">建立正式來源契約需具此專案資料讀取資格，請由合格成員完成。</p>}
      {adoption?.adopted_upload && <p className="notice">此原檔已建立來源契約；請到下方「來源檔案與批次」核對重新驗證及資料負責人確認。</p>}
      {adoption?.ready && contract && canReadData && canUpload && <form onSubmit={event => { event.preventDefault(); void a.run(adopt) }}><fieldset className="intake-form" disabled={a.busy}><legend>人工確認來源契約</legend>
        <div className="grid"><Field label="新來源名稱"><input required maxLength={200} value={contract.name} onChange={event => setContract({ ...contract, name: event.target.value })}/></Field>
          <Field label="資料性質與用途"><input required maxLength={200} value={contract.data_nature} onChange={event => setContract({ ...contract, data_nature: event.target.value })}/></Field>
          <Field label="資料負責人"><select required value={contract.owner_user_id} onChange={event => setContract({ ...contract, owner_user_id: event.target.value })}><option value="">請選擇具資料提供者資格的成員</option>{owners.map(owner => <option key={owner.user_id} value={owner.user_id}>{owner.username}</option>)}</select></Field>
          <Field label="資料日期"><input type="date" required value={businessDate} onChange={event => setBusinessDate(event.target.value)}/></Field>
          <Field label="批次代號"><input required maxLength={64} pattern="[A-Za-z0-9][A-Za-z0-9._-]{0,63}" value={batch} onChange={event => setBatch(event.target.value)}/></Field>
        </div>
        <Field label="來源補充說明"><textarea maxLength={4000} value={contract.description} onChange={event => setContract({ ...contract, description: event.target.value })}/></Field>
        <label className="checklist"><input type="checkbox" checked={contract.required} onChange={event => setContract({ ...contract, required: event.target.checked })}/>此來源必須到齊</label>
        <p>原檔格式：{contract.format}{contract.sheet_name ? ` · 工作表 ${contract.sheet_name}` : ''}；欄位順序固定與原檔一致。</p>
        {contract.fields.map((value, index) => { const suggestion = suggestions.get(value.name); return <fieldset className="source-card" key={value.name}><legend>欄位 {index + 1}：{value.name}</legend>
          <p className="fine muted">分析建議：{suggestion?.sampled_non_null ? `${suggestion.type}${suggestion.type === 'DECIMAL' ? ` (${suggestion.precision}, ${suggestion.scale})` : ''}` : '樣本不足，預設文字'}；{suggestion?.sampled_non_null ?? 0} 有值／{suggestion?.sampled_null ?? 0} 空值。請依欄位用途核對。</p>
          <div className="grid"><Field label={`${value.name} 型別`}><select value={value.type} onChange={event => kind(index, event.target.value as Kind)}>{kinds.map(([code, label]) => <option key={code} value={code}>{label}</option>)}</select></Field>
            <Field label={`${value.name} 資料分類`}><select value={value.classification} onChange={event => field(index, { classification: event.target.value as Classification })}>{classes.map(([code, label]) => <option key={code} value={code}>{label}</option>)}</select></Field>
            {value.type === 'DECIMAL' && <><Field label={`${value.name} 總位數`}><input type="number" required min={1} max={38} value={value.precision ?? 18} onChange={event => field(index, { precision: Number(event.target.value) })}/></Field>
              <Field label={`${value.name} 小數位數`}><input type="number" required min={0} max={value.precision ?? 38} value={value.scale ?? 2} onChange={event => field(index, { scale: Number(event.target.value) })}/></Field></>}
            {value.type === 'DATETIME' && <Field label={`${value.name} 來源時區`}><input required value={value.timezone ?? ''} placeholder="例如 Asia/Taipei" onChange={event => field(index, { timezone: event.target.value })}/></Field>}
          </div><label className="checklist"><input type="checkbox" checked={value.nullable} onChange={event => field(index, { nullable: event.target.checked })}/>{value.name} 允許空值</label>
        </fieldset> })}
        <p className="fine mono">待確認原檔：{adoption.snapshot.source_digest}</p>
        <label className="checklist"><input type="checkbox" checked={acknowledged} onChange={event => setAcknowledged(event.target.checked)}/>我已逐欄核對型別、分類、資料負責人與原檔；分析建議不會自動成為契約，也不授權 AI 使用樣本。</label>
        <div className="actions"><button className="primary" disabled={!acknowledged || !contract.owner_user_id}>保存契約並重新驗證同一原檔</button></div>
      </fieldset></form>}
      <div className="actions"><button disabled={a.busy} onClick={clear}>返回選擇另一份檔案</button></div>
    </div>}
    <details><summary>檔案優先紀錄（{history.length}）</summary>{history.map(row => <div className="source-card" key={row.id}><span>{row.filename} · {labels[row.status] ?? row.status}</span><button disabled={a.busy} onClick={() => void a.run(() => inspect(row))}>查看／續傳 {row.filename}</button></div>)}{!history.length && <Empty>尚無檔案優先紀錄。</Empty>}</details>
  </section>
}
