import { useEffect, useState } from 'react'
import { api, type Context, type Environment, type User } from './api'
import { Empty, ErrorBox, Field, useAction, useCommand } from './ui'

type Todo = { id: string; review_id: string; environment_id: string; job_name: string; stage: number; status: string; assigned_to: string; created_by: string; returned_by: string | null; due_at: string | null; closed_at: string | null; reminded_at: string | null; version: number }
export function Todos({ base, context, environment, user, active, onReview }: { base: string; context: Context; environment: Environment | undefined; user: User; active: boolean; onReview: () => void }) {
  const [items, setItems] = useState<Todo[]>([])
  const [all, setAll] = useState(false)
  const a = useAction()
  async function refresh() { setItems(await api<Todo[]>(base + '/todos')) }
  useEffect(() => { if (active) void a.run(refresh) }, [base, active])
  const rows = items.filter(t => (!environment || t.environment_id === environment.id) && (all || !t.closed_at))
  return <><div className="page-head"><div><p className="eyebrow">WORK ITEMS</p><h1>待辦事項</h1><p className="muted">每次重新送審建立新待辦；改期不重置已發送的逾期提醒。</p></div><button disabled={a.busy} onClick={() => void a.run(refresh)}>更新待辦</button></div><ErrorBox error={a.error}/>
    <label className="checklist"><input type="checkbox" checked={all} onChange={e => setAll(e.target.checked)}/>包含已結束待辦</label>
    {rows.map(t => <TodoCard key={t.id + ':' + t.version} item={t} base={base} context={context} user={user} onDone={refresh} onReview={onReview}/>)}{!rows.length && <Empty>目前環境沒有未完成待辦。</Empty>}
  </>
}
function TodoCard({ item, base, context, user, onDone, onReview }: { item: Todo; base: string; context: Context; user: User; onDone: () => Promise<void>; onReview: () => void }) {
  const [date, setDate] = useState(item.due_at ? new Date(new Date(item.due_at).getTime() - new Date(item.due_at).getTimezoneOffset() * 60000).toISOString().slice(0, 16) : '')
  const [reason, setReason] = useState('')
  const a = useAction(); const send = useCommand()
  const editable = !item.closed_at && (user.id === item.created_by || user.id === item.returned_by || context.roles.includes('project_admin'))
  const overdue = !item.closed_at && item.due_at && new Date(item.due_at).getTime() < Date.now()
  return <article className="panel"><h2>{item.job_name} · S{item.stage} {overdue && <span className="badge">已逾期</span>}</h2><div className="meta"><span>{item.closed_at ? '已結束' : item.status === 'RETURNED' ? '等待修訂' : '等待審核'}</span><span>接手人：{context.members.find(m => m.user_id === item.assigned_to)?.username ?? '已撤權成員'}</span><span>期限：{item.due_at ? new Date(item.due_at).toLocaleString() : '未設定'}</span></div>
    <ErrorBox error={a.error}/><div className="actions"><button onClick={onReview}>前往審核中心</button></div>
    {editable && <details><summary>修改待辦期限</summary><form onSubmit={e => { e.preventDefault(); void a.run(async () => { await send(base + '/todos/' + item.id + '/due', 'PUT', { due_at: date ? new Date(date).toISOString() : null, reason }, item.version); await onDone() }) }}>
      <Field label="期限（此裝置時區，留白表示無期限）"><input type="datetime-local" value={date} onChange={e => setDate(e.target.value)}/></Field><Field label="改期理由"><input required maxLength={2000} value={reason} onChange={e => setReason(e.target.value)}/></Field><button disabled={a.busy}>保存期限</button>
    </form></details>}
    {item.reminded_at && <p className="fine muted">已產生一次逾期提醒，不因改期重複產生。</p>}
  </article>
}
