import { useEffect, useRef, useState } from 'react'
import { api, type Context, type Environment, type Project, type Session } from './api'
import { Auth } from './Auth'
import { Connections } from './Connections'
import { Jobs, type Buffer } from './Jobs'
import { Admin, Settings } from './Management'
import { Notifications, Operations } from './Operations'
import { Reviews } from './Reviews'
import { Todos } from './Todos'
import { Empty, ErrorBox, Field, useAction } from './ui'

export function App() {
  const [session, setSession] = useState<Session | null>(null)
  const [authenticated, setAuthenticated] = useState(false)
  const [loading, setLoading] = useState(true)
  const [expired, setExpired] = useState(false)
  const [bootError, setBootError] = useState<unknown>(null)
  useEffect(() => {
    const expire = () => { setAuthenticated(false); setExpired(true) }
    window.addEventListener('session-expired', expire)
    if (location.hash.includes('activate=')) setLoading(false)
    else void api<Session>('/auth/session').then(s => { setSession(s); setAuthenticated(true) }).catch(e => { if (e.status !== 401) setBootError(e) }).finally(() => setLoading(false))
    return () => window.removeEventListener('session-expired', expire)
  }, [])
  if (loading) return <main className="auth-shell"><p role="status">載入工作平台…</p></main>
  return <>
    {!authenticated && <><ErrorBox error={bootError}/><Auth expired={expired} onLogin={s => { setSession(s); setAuthenticated(true); setExpired(false); setBootError(null) }}/></>}
    {session && <div hidden={!authenticated}><Portal key={session.user.id} session={session} active={authenticated} onLogout={() => { setSession(null); setAuthenticated(false); setExpired(false) }}/></div>}
  </>
}

function Portal({ session, active, onLogout }: { session: Session; active: boolean; onLogout: () => void }) {
  const [projects, setProjects] = useState<Project[]>([])
  const [project, setProject] = useState('')
  const [environment, setEnvironment] = useState('')
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [context, setContext] = useState<Context | null>(null)
  const [tab, setTab] = useState('jobs')
  const [buffers, setBuffers] = useState<Record<string, Buffer>>({})
  const contextEpoch = useRef(0)
  const currentProject = useRef(project)
  currentProject.current = project
  const a = useAction()
  const base = '/projects/' + project
  async function refreshProjects() {
    const rows = await api<Project[]>('/projects'); setProjects(rows)
    if (!rows.some(p => p.id === project)) setProject(rows[0]?.id ?? '')
  }
  async function refreshContext() {
    if (!project) return
    const epoch = ++contextEpoch.current
    const [c, envs] = await Promise.all([api<Context>(base + '/context'), api<Environment[]>(base + '/environments')])
    if (epoch !== contextEpoch.current || currentProject.current !== project) return
    setContext(c); setEnvironments(envs)
    if (!envs.some(e => e.id === environment)) setEnvironment(envs[0]?.id ?? '')
  }
  useEffect(() => { if (active) void a.run(refreshProjects) }, [active])
  useEffect(() => { setContext(null); setEnvironments([]); setEnvironment(''); if (active && project) void refreshContext().catch(a.setError) }, [project])
  useEffect(() => { if (active && project) void refreshContext().catch(a.setError) }, [active])
  const env = environments.find(e => e.id === environment)
  const canViewConnections = !!context && (context.roles.includes('project_admin') ||
    (context.roles.includes('operator') && context.grants.some(g => g.user_id === session.user.id &&
      g.environment_id === environment && g.actions.includes('execute'))))
  const nav = [['jobs', '作業與修訂'], ['reviews', '審核中心'], ['todos', '待辦事項'], ['operations', '工作佇列'], ['notifications', '站內通知'], ...(canViewConnections ? [['connections', '環境連線']] : []), ...(context?.roles.includes('project_admin') ? [['settings', '成員與環境']] : []), ...(session.user.is_admin ? [['admin', '平台管理']] : [])]
  return <><a className="skip" href="#workspace-main">跳至主要內容</a><header className="topbar"><div className="brand">ETL AI Platform<small>需求到交付，每一步有據可查</small></div><div className="userbar"><span className="badge">{session.mode} 試用</span><span>{session.user.username}</span><button disabled={a.busy} onClick={() => void a.run(async () => { await api('/auth/logout', 'POST', {}); onLogout() })}>登出</button></div></header>
    <div className="layout"><aside className="sidebar"><Field label="目前專案"><select value={project} onChange={e => { setProject(e.target.value); setTab('jobs') }}><option value="">選擇專案</option>{projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
      <Field label="目前環境"><select value={environment} onChange={e => setEnvironment(e.target.value)}><option value="">選擇環境</option>{environments.map(e => <option key={e.id} value={e.id}>{e.name} · {e.mode}</option>)}</select></Field>
      <nav aria-label="主要導覽">{nav.map(([key, label]) => <button key={key} aria-current={tab === key ? 'page' : undefined} onClick={() => setTab(key)}>{label}</button>)}</nav><hr/><p className="fine muted">合成資料 AI 候選已開放<br/>真實 ETL 與正式資料外送：未就緒<br/>所有操作由後端逐次驗權限</p>
    </aside><main className="content" id="workspace-main" tabIndex={-1}><ErrorBox error={a.error}/>
      {tab === 'admin' && session.user.is_admin ? <Admin user={session.user} active={active} onProjectCreated={refreshProjects}/> : !project ? <section className="panel"><h1>開始專案工作</h1><Empty>目前沒有可存取的專案。請由平台管理員建立專案並指定負責人。</Empty>{session.user.is_admin && <button className="primary" onClick={() => setTab('admin')}>前往平台管理</button>}</section> : !context ? <p role="status">載入專案脈絡…</p> : <div key={project}>
        <p className="fine muted">{projects.find(p => p.id === project)?.name} / {env ? `${env.name} · ${env.mode}` : '尚未選擇環境'}</p>
        {tab === 'jobs' && <Jobs base={base} context={context} environment={env} active={active} buffers={buffers} setBuffer={(k, v) => setBuffers(prev => ({ ...prev, [k]: v }))}/>}
        {tab === 'reviews' && <Reviews base={base} context={context} environment={env} user={session.user} active={active}/>}
        {tab === 'todos' && <Todos base={base} context={context} environment={env} user={session.user} active={active} onReview={() => setTab('reviews')}/>}
        {tab === 'operations' && <Operations base={base} context={context} environment={env} user={session.user} active={active}/>}
        {tab === 'notifications' && <Notifications base={base} active={active}/>}
        {tab === 'connections' && canViewConnections && <Connections key={base + ':' + environment} base={base} environment={env} editable={context.roles.includes('project_admin')} active={active}/>}
        {tab === 'settings' && context.roles.includes('project_admin') && <Settings base={base} context={context} environments={environments} active={active} onDone={refreshContext}/>}
      </div>}
    </main></div></>
}
