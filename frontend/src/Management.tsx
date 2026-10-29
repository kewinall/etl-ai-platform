import { useEffect, useState } from 'react'
import { api, type Context, type Environment, type Member, type User } from './api'
import { ErrorBox, Field, useAction, useCommand } from './ui'

const roleNames: Record<string, string> = { viewer: '檢視', editor: '編輯', reviewer: '審核', operator: '操作', project_admin: '專案管理', source_owner: '資料提供者', data_reader: '資料讀取' }
function Roles({ value, onChange, eligible = Object.keys(roleNames) }: { value: string[]; onChange: (roles: string[]) => void; eligible?: string[] }) {
  return <div className="checklist">{Object.entries(roleNames).map(([key, label]) => <label key={key}><input type="checkbox" disabled={!eligible.includes(key)} checked={value.includes(key)} onChange={e => onChange(e.target.checked ? [...value, key] : value.filter(r => r !== key))}/>{label}</label>)}</div>
}

export function Admin({ user, onProjectCreated, active }: { user: User; onProjectCreated: () => Promise<void>; active: boolean }) {
  const [users, setUsers] = useState<User[]>([])
  const [username, setUsername] = useState('')
  const [roles, setRoles] = useState<string[]>(['viewer'])
  const [person, setPerson] = useState('')
  const [isAdmin, setIsAdmin] = useState(false)
  const [projectName, setProjectName] = useState('')
  const [owner, setOwner] = useState(user.id)
  const [link, setLink] = useState('')
  const [linkOwner, setLinkOwner] = useState('')
  const a = useAction(); const send = useCommand()
  async function refresh() { setUsers(await api<User[]>('/admin/users')) }
  useEffect(() => { if (active) void a.run(refresh) }, [active])
  function showLink(username: string, token: string) { setLinkOwner(username); setLink(location.origin + '/#activate=' + encodeURIComponent(token)) }
  return <><div className="page-head"><div><p className="eyebrow">PLATFORM ADMINISTRATION</p><h1>平台管理</h1><p className="muted">平台管理員仍需明確取得專案與環境權限。</p></div><button disabled={a.busy} onClick={() => void a.run(refresh)}>更新帳號清單</button></div>
    <ErrorBox error={a.error}/>{a.message && <p className="notice success" role="status">{a.message}</p>}
    {link && <section className="panel"><h2>{linkOwner} 的一次性設定連結</h2><p className="fine muted">24 小時內有效、僅可使用一次。請透過私密方式交付，關閉後不保留在畫面。</p><Field label="私密帳號設定連結"><input readOnly value={link} onFocus={e => e.target.select()}/></Field><button onClick={() => { setLink(''); setLinkOwner('') }}>關閉設定連結</button></section>}
    <div className="grid"><form className="panel" onSubmit={e => { e.preventDefault(); void a.run(async () => { const r = await send<{ user: User; activation_token: string }>('/admin/users', 'POST', { username, eligible_roles: roles, is_admin: isAdmin, person_id: person || null }); showLink(r.user.username, r.activation_token); setUsername(''); await refresh() }) }}>
      <h2>建立帳號</h2><Field label="帳號名稱"><input required pattern="[a-z0-9][a-z0-9_.-]*" maxLength={64} value={username} onChange={e => setUsername(e.target.value)}/></Field><p className="fine">可取得的角色資格</p><Roles value={roles} onChange={setRoles}/>
      <Field label="自然人身分"><select value={person} onChange={e => setPerson(e.target.value)}><option value="">新自然人</option>{users.map(u => <option key={u.id} value={u.person_id}>與 {u.username} 為同一自然人</option>)}</select></Field>
      <label className="checklist"><input type="checkbox" checked={isAdmin} onChange={e => setIsAdmin(e.target.checked)}/>平台管理員</label><div className="actions"><button className="primary" disabled={a.busy}>建立並產生啟用連結</button></div>
    </form><form className="panel" onSubmit={e => { e.preventDefault(); void a.run(async () => { await send('/projects', 'POST', { name: projectName, owner_id: owner }); setProjectName(''); await onProjectCreated(); a.setMessage('專案已建立，負責人需設定角色與環境授權。') }) }}>
      <h2>建立專案</h2><Field label="專案名稱"><input required maxLength={200} value={projectName} onChange={e => setProjectName(e.target.value)}/></Field><Field label="專案負責人"><select required value={owner} onChange={e => setOwner(e.target.value)}><option value="">請選擇</option>{users.filter(u => u.active && u.eligible_roles.includes('project_admin')).map(u => <option key={u.id} value={u.id}>{u.username}</option>)}</select></Field><button className="primary" disabled={a.busy}>建立專案</button>
    </form></div>
    <h2>帳號管理</h2>{users.map(u => <UserEditor key={u.id + u.active + u.eligible_roles.join(',') + u.is_admin} user={u} onDone={refresh} showLink={showLink}/>)}
  </>
}

function UserEditor({ user, onDone, showLink }: { user: User; onDone: () => Promise<void>; showLink: (name: string, token: string) => void }) {
  const [roles, setRoles] = useState(user.eligible_roles)
  const [active, setActive] = useState(user.active)
  const [admin, setAdmin] = useState(user.is_admin)
  const a = useAction(); const send = useCommand()
  return <details className="panel"><summary>{user.username} · {user.active ? '啟用' : '停用'}{user.is_admin ? ' · 平台管理員' : ''}</summary><ErrorBox error={a.error}/>
    <Roles value={roles} onChange={setRoles}/><div className="actions"><label className="checklist"><input type="checkbox" checked={active} onChange={e => setActive(e.target.checked)}/>啟用帳號</label><label className="checklist"><input type="checkbox" checked={admin} onChange={e => setAdmin(e.target.checked)}/>平台管理員</label></div>
    <p className="fine muted">保存資格或停用帳號會撤銷現有登入；重設密碼會立即撤銷登入並停用原密碼。</p><div className="actions">
      <button disabled={a.busy} onClick={() => void a.run(async () => { await send('/admin/users/' + user.id, 'PUT', { active, eligible_roles: roles, is_admin: admin }); await onDone() })}>保存帳號設定</button>
      <button disabled={a.busy || !user.active} onClick={() => void a.run(async () => { const r = await send<{ username: string; reset_token: string }>('/admin/users/' + user.id + '/reset', 'POST', {}); showLink(r.username, r.reset_token) })}>重設密碼並產生連結</button>
    </div></details>
}

export function Settings({ base, context, environments, onDone, active }: { base: string; context: Context; environments: Environment[]; onDone: () => Promise<void>; active: boolean }) {
  const [candidates, setCandidates] = useState<Member[]>([])
  const [member, setMember] = useState('')
  const [roles, setRoles] = useState<string[]>([])
  const [name, setName] = useState('')
  const [mode, setMode] = useState('TRIAL')
  const [env, setEnv] = useState('')
  const [grantee, setGrantee] = useState('')
  const [actions, setActions] = useState<string[]>([])
  const a = useAction(); const send = useCommand()
  useEffect(() => { if (active) void a.run(async () => setCandidates(await api<Member[]>(base + '/member-candidates'))) }, [base, active])
  return <><div className="page-head"><div><p className="eyebrow">PROJECT SETTINGS</p><h1>成員與環境</h1><p className="muted">角色資格、專案角色與環境授權須同時滿足。</p></div></div><ErrorBox error={a.error}/>{a.message && <p role="status" className="notice success">{a.message}</p>}
    <div className="grid"><form className="panel" onSubmit={e => { e.preventDefault(); void a.run(async () => { await send(base + '/members/' + member, 'PUT', { roles }); await onDone(); a.setMessage('成員權限已更新。') }) }}>
      <h2>專案成員</h2><Field label="選擇帳號"><select required value={member} onChange={e => { setMember(e.target.value); setRoles(context.members.find(m => m.user_id === e.target.value)?.roles ?? []) }}><option value="">選擇已啟用帳號</option>{candidates.map(m => <option key={m.user_id} value={m.user_id}>{m.username}</option>)}</select></Field>
      <Roles value={roles} onChange={setRoles} eligible={candidates.find(m => m.user_id === member)?.eligible_roles ?? []}/><p className="fine muted">未選任何角色即移除此專案成員。灰色角色需先由平台管理員授予資格。</p><button disabled={a.busy || !member}>保存專案角色</button>
    </form><form className="panel" onSubmit={e => { e.preventDefault(); void a.run(async () => { await send(base + '/environments', 'POST', { name, mode }); setName(''); await onDone(); a.setMessage('環境已建立。') }) }}>
      <h2>建立環境</h2><Field label="環境名稱"><input required maxLength={100} value={name} onChange={e => setName(e.target.value)}/></Field><Field label="審核模式"><select value={mode} onChange={e => setMode(e.target.value)}><option value="TRIAL">TRIAL · 允許試用自審</option><option value="PRODUCTION">PRODUCTION · 不同自然人覆核</option></select></Field><p className="fine muted">正式模式的實際部署與執行仍需後續 HTTPS 及營運驗收。</p><button disabled={a.busy}>建立環境</button>
    </form></div>
    <form className="panel" onSubmit={e => { e.preventDefault(); void a.run(async () => { await send(base + '/environments/' + env + '/grants/' + grantee, 'PUT', { actions }); await onDone(); a.setMessage('環境權限已更新。') }) }}>
      <h2>環境權限</h2><div className="grid"><Field label="授權環境"><select required value={env} onChange={e => { setEnv(e.target.value); setActions([]) }}><option value="">選擇環境</option>{environments.map(e => <option key={e.id} value={e.id}>{e.name} · {e.mode}</option>)}</select></Field><Field label="授權成員"><select required value={grantee} onChange={e => { setGrantee(e.target.value); setActions(context.grants.find(g => g.user_id === e.target.value && g.environment_id === env)?.actions ?? []) }}><option value="">選擇成員</option>{context.members.map(m => <option key={m.user_id} value={m.user_id}>{m.username}</option>)}</select></Field></div>
      <div className="checklist">{[['review', '審核'], ['execute', '受控操作']].map(([k, label]) => <label key={k}><input type="checkbox" checked={actions.includes(k)} onChange={e => setActions(e.target.checked ? [...actions, k] : actions.filter(a => a !== k))}/>{label}</label>)}</div><div className="actions"><button disabled={a.busy || !env || !grantee}>保存環境權限</button></div>
    </form>
  </>
}
