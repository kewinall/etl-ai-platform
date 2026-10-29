import { useEffect, useRef, useState } from 'react'
import { api } from './api'
import { hashFile } from './fileHash'
import { Empty, ErrorBox, Field, useAction, useCommand } from './ui'

type Source = { id: string; head_revision_id: string; contract: { name: string; format: 'CSV' | 'XLSX'; fields: { name: string; type: string }[] } }
export type Upload = { id: string; source_id: string; contract_revision_id: string; filename: string; status: string;
  business_date: string; batch_code: string; received_bytes: number; expected_bytes: number; expected_digest: string; original_id: string | null }
type Validation = { status: string; sample_view: 'masked' | 'original'; can_reveal: boolean; attempt: { error_code: string | null } | null;
  receipt: { result: { code?: string; details?: Record<string, unknown>; result?: { row_count: number; preview: Record<string, unknown>[]; preview_truncated: boolean;
    type_suggestions?: { sampled_rows: number; truncated_fields: boolean; fields: { name: string; type: string; observed_null: boolean;
      sampled_non_null: number; sampled_null: number; precision?: number; scale?: number; timezone_required?: boolean }[] } } } } | null }
type Confirmation = { ready: boolean; blocking_reason: string | null; fingerprint: string | null; owner_username: string;
  can_confirm: boolean; snapshot: { contract_digest: string; source_digest: string; sample_policy: string; ai_sample_sharing: string } | null;
  confirmation: { id: string; fingerprint: string } | null }
type Readiness = { status: string; dataset_digest: string | null; missing_sources: string[]; invalid_sources: string[] }
const labels: Record<string, string> = { UPLOADING: '上傳中／可續傳', QUEUED: '等待解析', PARSING: '解析中', VALID: '驗證通過', INVALID: '資料驗證未通過', UNKNOWN: '失聯待核對', ABANDONED: '已核對結案', EXPIRED: '上傳逾時', CANCELLED: '已取消' }
const readyLabels: Record<string, string> = { BLOCKED_NO_SOURCE: '尚無來源規格', BLOCKED_MISSING_SOURCE: '必填來源尚未選齊', BLOCKED_SOURCE_VALIDATION: '選用來源需重新驗證', BLOCKED_OWNER_CONFIRMATION: '來源需由資料負責人重新確認', READY_FOR_MANUAL_START: '來源已到齊，等待手動啟動' }
const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10)

export function SourceUploads({ base, jobId, sources, canUpload, canReadData, editable, active, focus }: {
  base: string; jobId: string; sources: Source[]; canUpload: boolean; canReadData: boolean; editable: boolean; active: boolean; focus?: Upload | null
}) {
  const [sourceId, setSourceId] = useState('')
  const focusedUploadId = useRef<string | null>(null)
  const [date, setDate] = useState(today)
  const [batch, setBatch] = useState('B01')
  const [file, setFile] = useState<File | null>(null)
  const [inputKey, setInputKey] = useState(0)
  const [confirmed, setConfirmed] = useState(false)
  const [current, setCurrent] = useState<Upload | null>(null)
  const [history, setHistory] = useState<Upload[]>([])
  const [validation, setValidation] = useState<Validation | null>(null)
  const [confirmation, setConfirmation] = useState<Confirmation | null>(null)
  const [acknowledged, setAcknowledged] = useState(false)
  const [reveal, setReveal] = useState(false)
  const [selection, setSelection] = useState<{ upload_id: string; version: number } | null>(null)
  const [readiness, setReadiness] = useState<Readiness | null>(null)
  const [progress, setProgress] = useState('')
  const a = useAction(); const send = useCommand()
  const stop = useRef(false); const mounted = useRef(true); const hashing = useRef<AbortController | null>(null)
  const context = `${base}|${sourceId}|${date}|${batch}`
  const latest = useRef(context); latest.current = context
  const source = sources.find(s => s.id === sourceId)
  const query = '?business_date=' + encodeURIComponent(date) + '&batch_code=' + encodeURIComponent(batch)
  const scopeValid = Boolean(source && /^\d{4}-\d{2}-\d{2}$/.test(date) && /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(batch))
  const pending = current?.status === 'UPLOADING'
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; stop.current = true; hashing.current?.abort() } }, [])
  useEffect(() => { if (!active) { stop.current = true; hashing.current?.abort() } if (!active || !canReadData) { setReveal(false); setValidation(null); setConfirmation(null) } }, [active, canReadData])
  useEffect(() => { if (!sourceId && sources.length) setSourceId(sources[0].id) }, [sources, sourceId])
  useEffect(() => {
    if (!focus || focusedUploadId.current === focus.id || !sources.some(source => source.id === focus.source_id)) return
    focusedUploadId.current = focus.id
    setSourceId(focus.source_id); setDate(focus.business_date); setBatch(focus.batch_code)
    setCurrent(focus); setValidation(null); setConfirmation(null); setAcknowledged(false); setReveal(false)
  }, [focus?.id, sources])
  async function refresh() {
    if (!scopeValid) return
    const captured = context
    const [rows, chosen, ready] = await Promise.all([
      api<Upload[]>(base + '/sources/' + sourceId + '/uploads'),
      api<{ upload_id: string; version: number } | null>(base + '/sources/' + sourceId + '/active-upload' + query),
      api<Readiness>(base + '/jobs/' + jobId + '/source-readiness' + query),
    ])
    if (!mounted.current || latest.current !== captured) return
    setHistory(rows); setSelection(chosen); setReadiness(ready)
  }
  useEffect(() => { setSelection(null); setReadiness(null); setHistory([]); if (active && scopeValid) void refresh().catch(a.setError) }, [context, active, scopeValid, sources])
  useEffect(() => {
    if (!active || !current) return
    let cancelled = false
    const id = current.id
    async function poll() {
      try {
        const value = await api<Validation>(base + '/uploads/' + id + '/validation' + (reveal && canReadData ? '?reveal=true' : ''))
        if (cancelled) return
        const owner = value.status === 'VALID' ? await api<Confirmation>(base + '/uploads/' + id + '/source-confirmation') : null
        if (cancelled) return
        setValidation(value)
        setConfirmation(owner)
        if (!['UPLOADING', 'QUEUED', 'PARSING'].includes(value.status)) setProgress('')
        setCurrent(old => old?.id === id ? { ...old, status: value.status } : old)
        setHistory(old => old.map(u => u.id === id ? { ...u, status: value.status } : u))
      } catch (error) { if (!cancelled) { setValidation(null); setConfirmation(null); setReveal(false); a.setError(error) } }
    }
    void poll()
    const timer = ['QUEUED', 'PARSING'].includes(current.status) ? setInterval(() => void poll(), 2000) : undefined
    return () => { cancelled = true; clearInterval(timer) }
  }, [base, current?.id, current?.status, active, reveal, canReadData])
  function newUpload() { setCurrent(null); setValidation(null); setConfirmation(null); setAcknowledged(false); setReveal(false); setFile(null); setInputKey(n => n + 1); setConfirmed(false); setProgress('') }
  async function transmit() {
    if (!file || !source || !confirmed) throw new Error('請選擇檔案並確認來源與批次。')
    const limit = source.contract.format === 'CSV' ? 500000000 : 100000000
    if (!file.size || file.size > limit || !file.name.toLowerCase().endsWith('.' + source.contract.format.toLowerCase())) throw new Error(`請選擇 ${source.contract.format} 檔案，大小須為 1 至 ${limit.toLocaleString()} bytes。`)
    stop.current = false
    const controller = new AbortController(); hashing.current = controller
    setProgress('正在檢查檔案…')
    const digest = await hashFile(file, bytes => setProgress(`檔案檢查 ${Math.floor(bytes * 100 / file.size)}%`), controller.signal)
    hashing.current = null
    if (!mounted.current || stop.current) return
    let upload = current ? await api<Upload>(base + '/uploads/' + current.id) : null
    if (upload && (upload.expected_digest !== digest || upload.expected_bytes !== file.size)) throw new Error('續傳必須重新選擇相同內容的原檔；目前檔案不符。')
    if (upload && upload.status !== 'UPLOADING') { setCurrent(upload); await refresh(); a.setMessage('此上傳已完成傳送或已結案，請查看目前狀態。'); return }
    if (!upload) {
      upload = await send<Upload>(base + '/sources/' + sourceId + '/uploads', 'POST', { contract_revision_id: source.head_revision_id,
        business_date: date, batch_code: batch, filename: file.name, filename_confirmed: confirmed, size_bytes: file.size, digest })
    }
    if (mounted.current) setCurrent(upload)
    let offset = upload.received_bytes
    while (offset < file.size) {
      if (stop.current || !mounted.current) { if (mounted.current) a.setMessage('已暫停傳送；請在上傳期限內繼續。'); return }
      const end = Math.min(offset + 524288, file.size)
      const updated = await api<{ received_bytes: number; accepted_offset: number }>(base + '/uploads/' + upload.id + '/chunks/' + offset, 'PUT', file.slice(offset, end),
        { binary: true, key: `chunk-${upload.id}-${offset}` })
      offset = updated.received_bytes
      if (mounted.current) { setCurrent({ ...upload, received_bytes: offset }); setProgress(`已傳送 ${offset.toLocaleString()} / ${file.size.toLocaleString()} bytes`) }
    }
    if (stop.current || !mounted.current) return
    const sealed = await send<Upload>(base + '/uploads/' + upload.id + '/finalize', 'POST', {})
    if (mounted.current) { setCurrent(sealed); setProgress('原檔已完整保存，等待解析。'); await refresh(); a.setMessage('上傳完成；解析通過後仍需明確選用此版本。') }
  }
  async function inspect(row: Upload) {
    setDate(row.business_date); setBatch(row.batch_code); setCurrent(row); setValidation(null); setConfirmation(null); setAcknowledged(false); setReveal(false)
    setFile(null); setInputKey(n => n + 1); setConfirmed(false); setProgress('')
  }
  const preview = validation?.receipt?.result.result
  const suggestions = preview?.type_suggestions
  return <section aria-label="來源檔案與批次"><hr/><h3>來源檔案與批次</h3><p className="muted fine">先選來源、資料日期與批次，再選擇 CSV／Excel。上傳只保存與驗證資料，不會自動執行 ETL。</p>
    <ErrorBox error={a.error}/>{a.message && <p className="notice" role="status">{a.message}</p>}
    <fieldset disabled={a.busy || Boolean(current)} className="intake-form"><legend>指定來源與批次</legend><div className="grid">
      <Field label="上傳來源"><select value={sourceId} onChange={e => { setSourceId(e.target.value); newUpload() }}><option value="">請選擇來源規格</option>{sources.map(s => <option key={s.id} value={s.id}>{s.contract.name} · {s.contract.format}</option>)}</select></Field>
      <Field label="資料日期"><input type="date" required value={date} onChange={e => setDate(e.target.value)}/></Field>
      <Field label="批次代號"><input required maxLength={64} pattern="[A-Za-z0-9][A-Za-z0-9._-]{0,63}" value={batch} onChange={e => setBatch(e.target.value)}/></Field>
    </div></fieldset>
    {readiness && <div className="notice" role="status">{readyLabels[readiness.status] ?? readiness.status}<p className="fine">這是資料到齊狀態；後續設計、核准與執行條件仍須完成。</p>{readiness.dataset_digest && <small className="mono">資料集指紋：{readiness.dataset_digest}</small>}</div>}
    {canUpload && (!current || pending) && <><Field label="選擇來源檔案"><input key={inputKey} type="file" accept={source?.contract.format === 'XLSX' ? '.xlsx' : '.csv'} disabled={a.busy || !source} onChange={e => { setFile(e.target.files?.[0] ?? null); setConfirmed(false) }}/></Field>
      <div className="checklist"><label><input type="checkbox" disabled={a.busy || !file} checked={confirmed} onChange={e => setConfirmed(e.target.checked)}/>我確認此檔案屬於所選來源、資料日期與批次</label></div>
      <p className="muted fine">CSV 上限 500 MB；XLSX 上限 100 MB。閒置 2 分鐘或上傳超過 30 分鐘會逾時。重新開啟頁面後，可從下方紀錄選取未完成上傳並重新選擇同一檔案續傳。</p>
      <button className="primary" disabled={a.busy || !scopeValid || !file || !confirmed} onClick={() => void a.run(transmit)}>{pending ? '繼續傳送檔案' : '檢查並上傳檔案'}</button>
    </>}
    {a.busy && <button onClick={() => { stop.current = true; hashing.current?.abort() }}>暫停傳送</button>}
    {progress && <p role="status">{progress}</p>}
    {current && <div className="source-card"><h4>{current.filename}</h4><p role="status">檔案狀態：{labels[current.status] ?? current.status}</p>
      <p className="fine mono">原檔指紋：{current.expected_digest}</p>
      {validation?.attempt?.error_code && <p className="notice">解析原因：{validation.attempt.error_code}</p>}
      {validation?.receipt?.result.code && <p className="notice">資料原因：{validation.receipt.result.code}</p>}
      {validation?.receipt?.result.details && <details><summary>查看資料問題位置</summary><pre>{JSON.stringify(validation.receipt.result.details, null, 2)}</pre></details>}
      {validation?.receipt && canReadData && validation.can_reveal && <button disabled={a.busy} onClick={() => { setValidation(null); setReveal(value => !value) }}>{validation.sample_view === 'original' ? '隱藏原始樣本' : '查看原始樣本'}</button>}
      {validation?.receipt && <p className="fine">{validation.sample_view === 'original' ? '目前顯示原始樣本，僅限有資料讀取資格的成員。' : '樣本值已遮蔽；欄位與驗證筆數可供核對。'}</p>}
      {preview && <><p>驗證筆數：{preview.row_count.toLocaleString()}{preview.preview_truncated ? '（下方僅顯示部分預覽）' : ''}</p><div className="table-wrap" tabIndex={0} aria-label="資料預覽"><table><thead><tr>{Object.keys(preview.preview[0] ?? {}).map(k => <th key={k}>{k}</th>)}</tr></thead><tbody>{preview.preview.map((row, index) => <tr key={index}>{Object.entries(row).map(([key, value]) => <td key={key}><code>{value === null ? 'NULL' : JSON.stringify(value)}</code></td>)}</tr>)}</tbody></table></div></>}
      {suggestions && <details><summary>欄位型別建議（取樣 {suggestions.sampled_rows} 列）</summary><p className="muted fine">這些建議尚未套用，不會改變來源規格。取樣未見空值不代表欄位不允許空值。請核對完整資料與欄位用途，再到上方「修改來源規格」人工保存；變更後原上傳需依新規格重新驗證。</p>
        {suggestions.truncated_fields && <p className="notice">欄位過多，僅顯示前 1,024 欄的建議。</p>}
        <div className="table-wrap" tabIndex={0}><table aria-label="欄位型別建議"><thead><tr><th>欄位</th><th>目前型別</th><th>建議型別</th><th>取樣</th></tr></thead><tbody>{suggestions.fields.map(field => <tr key={field.name}><td>{field.name}</td><td>{source?.contract.fields.find(c => c.name === field.name)?.type ?? '—'}</td><td>{field.sampled_non_null ? `${field.type}${field.type === 'DECIMAL' ? ` (${field.precision}, ${field.scale})` : ''}${field.timezone_required ? '（請確認時區）' : ''}` : '樣本不足'}{field.observed_null ? ' · 含空值' : ''}</td><td>{field.sampled_non_null} 有值／{field.sampled_null} 空值</td></tr>)}</tbody></table></div></details>}
      {confirmation && <div className="notice"><p>資料負責人：{confirmation.owner_username} · {confirmation.confirmation ? '此契約與原檔已確認' : confirmation.ready ? '尚待確認' : '目前版本不可確認'}</p>
        {confirmation.snapshot && <p className="fine mono">契約指紋：{confirmation.snapshot.contract_digest}<br/>原檔指紋：{confirmation.snapshot.source_digest}</p>}
        <p className="fine">預覽預設遮蔽；目前未授權傳送樣本給 AI。</p>
        {confirmation.can_confirm && !confirmation.confirmation && <><label><input type="checkbox" checked={acknowledged} onChange={e => setAcknowledged(e.target.checked)}/>我已核對來源規格、欄位分類、原檔指紋與樣本使用範圍</label>
          <button disabled={a.busy || !acknowledged || !confirmation.fingerprint} onClick={() => void a.run(async () => {
            await send(base + '/uploads/' + current.id + '/source-confirmation', 'POST', { fingerprint: confirmation.fingerprint, acknowledged: true })
            setConfirmation(await api<Confirmation>(base + '/uploads/' + current.id + '/source-confirmation'))
            await refresh(); a.setMessage('資料負責人確認已固定保存。')
          })}>資料負責人確認來源</button></>}
        {!confirmation.can_confirm && !confirmation.confirmation && <p className="fine">請由指定資料負責人使用資料提供者資格完成確認。</p>}
      </div>}
      <div className="actions">{canReadData && current.original_id && <a href={'/api' + base + '/uploads/' + current.id + '/download'}>下載保存的原檔</a>}
        {editable && current.status === 'VALID' && <button className="primary" disabled={a.busy || !readiness || !confirmation?.confirmation || selection?.upload_id === current.id} onClick={() => void a.run(async () => {
          try { await send(base + '/sources/' + sourceId + '/active-upload', 'POST', { business_date: date, batch_code: batch, upload_id: current.id }, selection?.version ?? 0); a.setMessage('已選用此版本，沒有自動派工。') }
          finally { await refresh() }
        })}>{selection?.upload_id === current.id ? '目前選用版本' : '選用此版本供此批次使用'}</button>}
        {canUpload && pending && <button disabled={a.busy} onClick={() => void a.run(async () => { await send(base + '/uploads/' + current.id + '/cancel', 'POST', {}); setCurrent({ ...current, status: 'CANCELLED' }); await refresh() })}>取消此筆上傳</button>}
        <button disabled={a.busy} onClick={newUpload}>返回選擇來源／另一筆上傳</button>
      </div></div>}
    <button disabled={a.busy || !scopeValid} onClick={() => void a.run(refresh)}>更新檔案與到齊狀態</button>
    <details><summary>此來源上傳紀錄（{history.length}）</summary>{history.map(row => <div className="source-card" key={row.id}><span>{row.filename} · {row.business_date} / {row.batch_code} · {labels[row.status] ?? row.status}</span><button disabled={a.busy} onClick={() => void a.run(() => inspect(row))}>查看／續傳 {row.filename}</button></div>)}{!history.length && <Empty>尚無上傳紀錄。</Empty>}</details>
  </section>
}
