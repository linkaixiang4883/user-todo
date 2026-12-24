/**
 * user-todo —— 桌面半：右侧停靠面板（纯 ESM、无构建、无 JSX）。
 *
 * 数据：本插件后端 /api/plugins/user-todo/{items,counts}（契约见插件内 API.md / openapi.yaml）
 * 语义：状态机见仓库 AGENTS.md §8；不做乐观更新，写完 invalidate 重拉。
 * 样式：只用桌面主题变量（--ui-*），不硬编码颜色、不设背景。
 */
import { queryClient, useQuery, useValue, host, PALETTE_AREA, ROUTES_AREA, SIDEBAR_NAV_AREA, Badge, Button } from '@hermes/plugin-sdk'
import { useRef, useState, useEffect } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const ID = 'user-todo'
const REFRESH_MS = 15000
const TABS = [['open', '待办'], ['done', '完成'], ['archived', '归档']]
const PRIORITY = { high: '高', normal: '中', low: '低' }
const KIND = { action: '动手', decision: '拍板' }

let rest = null // register(ctx) 注入

// 插件页是 app 级（任何智能体都看得见），但 ctx.rest 的后端作用域是「当前智能体」：
// 取法与 Hermes api/plugins.ts::pluginRequestScope 一致 —— focused owner → 网关 ambient profile。
// 没装/没启用 user-todo 的智能体会回 404 {"detail":"Plugin not found"}，要转成人话提示。
function useAgentScope() {
  const st = (host && host.state) || {}
  const ownerAtom = st.focusedSessionOwner
  const gwAtom = st.gatewayProfile
  const owner = ownerAtom ? useValue(ownerAtom) : null
  const gw = gwAtom ? useValue(gwAtom) : ''
  return (owner && owner.profile) || gw || ''
}

function pluginNotFound(e) {
  return /Plugin not found/i.test(String((e && e.message) || e || ''))
}

function notEnabledText(agent) {
  return '当前智能体' + (agent ? '（' + agent + '）' : '')
    + '没有启用「待办」插件（Hermes 的插件按智能体隔离）。请切到已启用它的智能体（如 Hermes），或在当前智能体的 设置 → 插件 里启用 user-todo 后重试。'
}

const UI = {
  text: 'var(--ui-text-secondary)',
  strong: 'var(--ui-text-primary)',
  faint: 'var(--ui-text-tertiary)',
  stroke: 'var(--ui-stroke-secondary)',
  accent: 'var(--ui-accent)',
  red: 'var(--ui-red)',
  yellow: 'var(--ui-yellow)',
  green: 'var(--ui-green)'
}

const styles = {
  pane: { display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0, fontSize: '12px', color: UI.text },
  head: {
    display: 'flex', alignItems: 'center', gap: '2px', padding: '2px', margin: '8px 8px 4px',
    borderRadius: '6px', background: 'var(--ui-bg-quaternary)'
  },
  tab: (on) => ({
    padding: '3px 8px', borderRadius: '4px', cursor: 'pointer', fontSize: '11px',
    border: '1px solid transparent',
    background: on ? 'var(--ui-bg-elevated)' : 'transparent',
    color: on ? UI.strong : UI.faint
  }),
  adderBox: { display: 'flex', flexDirection: 'column', gap: '4px', padding: '4px 8px' },
  adder: { display: 'flex', gap: '4px' },
  input: {
    flex: '1 1 auto', minWidth: 0, padding: '4px 7px', borderRadius: '4px',
    border: `1px solid ${UI.stroke}`, background: 'transparent', color: UI.strong, fontSize: '12px'
  },
  list: { flex: '1 1 auto', minHeight: 0, overflowY: 'auto', padding: '0 8px 8px' },
  row: { padding: '6px 0', borderTop: `1px solid ${UI.stroke}` },
  rowHead: { display: 'flex', alignItems: 'flex-start', gap: '6px' },
  check: (done) => ({
    flex: '0 0 auto', width: '15px', height: '15px', marginTop: '1px', lineHeight: '13px',
    padding: 0, borderRadius: '4px', cursor: 'pointer', fontSize: '10px',
    border: `1px solid ${UI.stroke}`, background: 'transparent', color: done ? UI.green : UI.faint
  }),
  titleBtn: (done) => ({
    display: 'block', width: '100%', textAlign: 'left', padding: 0, margin: 0,
    border: 'none', background: 'transparent', cursor: 'pointer', font: 'inherit',
    color: done ? UI.faint : UI.strong,
    textDecoration: done ? 'line-through' : 'none', overflowWrap: 'anywhere'
  }),
  idBadge: {
    color: UI.faint, fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
    fontSize: '11px', marginRight: '4px', whiteSpace: 'nowrap'
  },
  detail: {
    color: UI.faint, fontSize: '11px', marginTop: '2px',
    overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap'
  },
  rowActions: { display: 'flex', gap: '4px', marginTop: '4px' },
  meta: { marginTop: '2px', color: UI.faint, fontSize: '11px', display: 'flex', gap: '6px', flexWrap: 'wrap' },
  pill: (color) => ({
    padding: '0 5px', borderRadius: '8px', fontSize: '10px', lineHeight: '15px',
    border: `1px solid ${color || UI.stroke}`, color: color || UI.faint
  }),
  editor: { marginTop: '6px', display: 'flex', flexDirection: 'column', gap: '4px' },
  field: {
    padding: '3px 6px', borderRadius: '4px', border: `1px solid ${UI.stroke}`,
    background: 'transparent', color: UI.strong, fontSize: '12px', width: '100%', boxSizing: 'border-box'
  },
  select: {
    padding: '3px 6px', borderRadius: '4px', border: `1px solid ${UI.stroke}`,
    background: 'var(--ui-bg-elevated)', color: UI.strong, fontSize: '12px'
  },
  option: {
    background: 'var(--ui-bg-elevated)', color: 'var(--ui-text-primary)'
  },
  actions: { display: 'flex', gap: '4px', marginTop: '4px', flexWrap: 'wrap' },
  btn: (primary, color) => ({
    padding: '2px 8px', borderRadius: '4px', cursor: 'pointer', fontSize: '11px',
    border: `1px solid ${primary ? 'transparent' : UI.stroke}`,
    background: primary ? UI.accent : 'transparent',
    color: color || (primary ? 'var(--dt-midground-foreground)' : UI.faint)
  }),
  empty: { padding: '16px 4px', textAlign: 'center', color: UI.faint },
  error: { padding: '10px 8px', color: UI.red, fontSize: '12px', display: 'flex',
           flexDirection: 'column', gap: '6px' }
}

function fmtDate(ts) {
  if (!ts) return ''
  const d = new Date(ts * 1000)
  const p = (n) => (n < 10 ? '0' + n : String(n))
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

function useItems(tab, q, agent) {
  return useQuery({
    queryKey: [ID, 'items', agent || '', tab, q],
    queryFn: () => rest(`/items?status=${encodeURIComponent(tab)}&q=${encodeURIComponent(q)}&limit=200`),
    refetchInterval: REFRESH_MS,
    refetchIntervalInBackground: true,
    staleTime: 5000,
    retry: 1
  })
}

function Pane() {
  const [tab, setTab] = useState('open')
  const [q, setQ] = useState('')
  const [editing, setEditing] = useState(null)
  const [draft, setDraft] = useState({})
  const [confirmId, setConfirmId] = useState(null)
  const [newTitle, setNewTitle] = useState('')
  const [projects, setProjects] = useState([])
  const [newProject, setNewProject] = useState('')
  const [err, setErr] = useState('')
  const agent = useAgentScope()

  const { data, isLoading, isError, error } = useItems(tab, q, agent)
  const rows = (data && data.items) || []
  const counts = (data && data.counts) || { open: 0, done: 0, archived: 0, total: 0 }

  // 项目下拉选项：一次拉全量（Hermes 未归档项目 + 待办已用项目）；失败不影响主流程
  useEffect(() => {
    rest('/projects')
      .then((d) => setProjects((d && d.projects) || []))
      .catch(() => {})
  }, [agent])

  const busyRef = useRef(false)

  function run(method, path, body) {
    if (busyRef.current) return Promise.resolve(false)   // 连点只发一次
    busyRef.current = true
    const opts = { method }
    if (body !== undefined) opts.body = body
    return rest(path, opts)
      .then(() => {
        setErr('')
        return queryClient.invalidateQueries({ queryKey: [ID] }).then(() => true)
      })
      .catch((e) => {
        setErr(pluginNotFound(e) ? notEnabledText(agent) : '操作失败：' + String((e && e.message) || e))
        return false                                      // 失败要能被调用方看见
      })
      .then((ok) => {
        busyRef.current = false
        return ok
      })
  }

  function startEdit(it) {
    if (editing === it.id) {
      setEditing(null)
      return
    }
    // 列表只回摘要：打开编辑器前先取全文，避免把截断文本当全文写回
    rest('/items/' + it.id).then((d) => {
      const full = (d && d.item) || {}
      setEditing(it.id)
      setDraft({
        title: full.title || it.title || '',
        detail: full.detail || '',
        priority: full.priority || it.priority || 'normal',
        kind: full.kind || it.kind || 'action',
        due: (full.due_at || it.due_at) ? fmtDate(full.due_at || it.due_at) : ''
      })
    }).catch((e) => {
      setErr(pluginNotFound(e) ? notEnabledText(agent) : '读取详情失败：' + String((e && e.message) || e))
    })
  }

  function patch(key, value) {
    setDraft((prev) => Object.assign({}, prev, { [key]: value }))
  }

  function save(id) {
    const body = {
      title: draft.title,
      detail: draft.detail,
      priority: draft.priority,
      kind: draft.kind,
      due_at: draft.due === '' ? null : draft.due
    }
    run('PATCH', `/items/${id}`, body).then((ok) => {
      if (ok) setEditing(null)          // 失败就留着编辑器，别丢输入
    })
  }

  function add() {
    const title = String(newTitle || '').trim()
    if (!title) return
    const body = { title }
    if (newProject) body.project = newProject      // 可选项：不选=无项目（沿用旧行为）
    run('POST', '/items', body).then((ok) => {
      if (ok) setNewTitle('')
    })
  }

  function del(it) {
    if (confirmId !== it.id) {
      setConfirmId(it.id)
      setTimeout(() => setConfirmId((cur) => (cur === it.id ? null : cur)), 3000)
      return
    }
    setConfirmId(null)
    run('DELETE', `/items/${it.id}`)
  }

  function row(it) {
    const done = it.status === 'done'
    const isEditing = editing === it.id
    const head = jsxs('div', {
      style: styles.rowHead,
      children: [
        jsx('button', {
          type: 'button',
          'data-act': 'toggle',
          'data-status': it.status,
          'aria-pressed': done ? 'true' : 'false',
          'aria-label': done ? '恢复为待办' : '标记完成',
          title: done ? '恢复为待办' : '标记完成',
          style: styles.check(done),
          onClick: () => run('POST', `/items/${it.id}/${done ? 'reopen' : 'complete'}`),
          children: done ? '✓' : ''
        }),
        jsxs('div', {
          style: { flex: '1 1 auto', minWidth: 0 },
          children: [
            jsxs('button', {
              type: 'button',
              'data-act': 'title',
              style: styles.titleBtn(done),
              onClick: () => startEdit(it),
              children: [
                jsx('span', { key: 'id', style: styles.idBadge, children: '#' + it.id }),
                it.title
              ]
            }),
            (it.detail_excerpt || it.detail)
              ? jsx('div', { title: it.detail_excerpt || it.detail, style: styles.detail,
                             children: it.detail_excerpt || it.detail })
              : null,
            jsxs('div', {
              style: styles.meta,
              children: [
                it.project ? jsx('span', { children: it.project }) : null,
                it.session_title
                  ? jsx('span', {
                      title: it.session_id || '',
                      children: it.session_title + ((it.session_title_via === 'child' || it.session_title_via === 'parent') ? ' ↗' : '')
                    })
                  : null,
                it.due_at ? jsx('span', { children: '截止 ' + fmtDate(it.due_at) }) : null,
                it.priority === 'high' ? jsx(Badge, { variant: 'destructive', size: 'xs', children: '高优先' }) : null,
                it.kind === 'decision' ? jsx(Badge, { variant: 'warn', size: 'xs', children: '待拍板' }) : null,
                it.source === 'agent' ? jsx(Badge, { variant: 'outline', size: 'xs', children: 'agent' }) : null
              ]
            }),
            jsxs('div', {
              style: styles.rowActions,
              children: [
                jsx(Button, {
                  type: 'button',
                  variant: 'ghost',
                  size: 'xs',
                  'data-act': 'edit',
                  'data-id': it.id,
                  onClick: () => startEdit(it),
                  children: '编辑'
                }),
                it.status === 'archived'
                  ? jsx(Button, {
                      type: 'button',
                      variant: 'ghost',
                      size: 'xs',
                      'data-act': 'reopen',
                      'data-id': it.id,
                      onClick: () => run('POST', `/items/${it.id}/reopen`),
                      children: '恢复'
                    })
                  : jsx(Button, {
                      type: 'button',
                      variant: 'ghost',
                      size: 'xs',
                      'data-act': 'archive',
                      'data-id': it.id,
                      onClick: () => run('POST', `/items/${it.id}/archive`),
                      children: '归档'
                    }),
                jsx(Button, {
                  type: 'button',
                  variant: confirmId === it.id ? 'destructive' : 'ghost',
                  size: 'xs',
                  'data-act': 'delete',
                  'data-id': it.id,
                  'data-confirm': confirmId === it.id ? '1' : '',
                  onClick: () => del(it),
                  children: confirmId === it.id ? '确认删除' : '删除'
                })
              ]
            })
          ]
        })
      ]
    })

    if (!isEditing) return jsx('div', { key: it.id, style: styles.row, 'data-row': it.id, children: head })

    const editor = jsxs('div', {
      style: styles.editor,
      children: [
        jsx('input', {
          style: styles.field,
          value: draft.title || '',
          placeholder: '标题',
          onChange: (e) => patch('title', e.target.value)
        }),
        jsx('textarea', {
          style: Object.assign({}, styles.field, { minHeight: '40px', resize: 'vertical' }),
          value: draft.detail || '',
          placeholder: '背景 / 验收标准',
          onChange: (e) => patch('detail', e.target.value)
        }),
        jsxs('div', {
          style: { display: 'flex', gap: '4px', flexWrap: 'wrap' },
          children: [
            jsx('select', {
              style: styles.select,
              value: draft.priority || 'normal',
              onChange: (e) => patch('priority', e.target.value),
              children: Object.keys(PRIORITY).map((k) => jsx('option', { value: k, children: PRIORITY[k] }, k))
            }),
            jsx('select', {
              style: styles.select,
              value: draft.kind || 'action',
              onChange: (e) => patch('kind', e.target.value),
              children: Object.keys(KIND).map((k) => jsx('option', { value: k, children: KIND[k] }, k))
            }),
            jsx('input', {
              style: styles.select,
              type: 'date',
              value: draft.due || '',
              onChange: (e) => patch('due', e.target.value)
            })
          ]
        }),
        jsxs('div', {
          style: styles.actions,
          children: [
            jsx(Button, { type: 'button', variant: 'default', size: 'xs', onClick: () => save(it.id), children: '保存' }),
            jsx(Button, { type: 'button', variant: 'ghost', size: 'xs', onClick: () => setEditing(null), children: '取消' })
          ]
        })
      ]
    })

    return jsxs('div', { key: it.id, style: styles.row, 'data-row': it.id, children: [head, editor] })
  }

  return jsxs('div', {
    style: styles.pane,
    children: [
      jsxs('div', {
        style: styles.head,
        children: TABS.map(([key, label]) =>
          jsx('button', {
            type: 'button',
            style: styles.tab(tab === key),
            'data-tab': key,
            onClick: () => {
              setTab(key)
              setEditing(null)
            },
            children: `${label} ${counts[key] === undefined ? 0 : counts[key]}`
          }, key)
        )
      }),
      jsxs('div', {
        style: styles.adderBox,
        children: [
          jsx('select', {
            style: Object.assign({}, styles.input, {
              flex: '0 0 auto', background: 'var(--ui-bg-elevated)', color: UI.strong
            }),
            value: newProject,
            'data-act': 'pick-project',
            'aria-label': '归属项目（可选）',
            title: '归属项目（可留空）',
            onChange: (e) => setNewProject(e.target.value),
            children: [
              jsx('option', { value: '', style: styles.option, children: '（无项目）' }),
              ...projects.map((p) => jsx('option', { value: p, style: styles.option, children: p }, p))
            ]
          }),
          jsxs('div', {
            style: styles.adder,
            children: [
              jsx('input', {
                style: styles.input,
                value: newTitle,
                placeholder: '加一条待办…',
                onChange: (e) => setNewTitle(e.target.value),
                onKeyDown: (e) => {
                  if (e.key === 'Enter') add()
                }
              }),
              jsx('button', { type: 'button', style: styles.btn(true), onClick: add, children: '添加' })
            ]
          })
        ]
      }),
      err ? jsx('div', { style: styles.error, children: err }) : null,
      jsx('div', {
        style: styles.list,
        children: isLoading && !data
          ? jsx('div', { style: styles.empty, children: '加载中…' })
          : isError && !data
            ? jsxs('div', {
                style: styles.error,
                children: [
                  jsx('div', {
                    children: pluginNotFound(error)
                      ? notEnabledText(agent)
                      : '读取失败：' + String((error && error.message) || error || '未知错误')
                  }),
                  jsx(Button, {
                    type: 'button',
                    variant: 'outline',
                    size: 'xs',
                    'data-act': 'retry',
                    onClick: () => queryClient.invalidateQueries({ queryKey: [ID] }),
                    children: '重试'
                  })
                ]
              })
            : rows.length
              ? rows.map(row)
              : jsx('div', { style: styles.empty, children: tab === 'open' ? '还没有待办' : '暂无' })
      })
    ]
  })
}

// 侧栏「待办」的路由目标：不是渲染全页，而是把右侧「待办」标签唤到前台，
// 然后回到原来的会话。侧栏导航只能指向路由（sidebar/index.tsx:427），
// 这是唯一能做到「点侧栏 → 出现待办标签」的路径。
const PANE_ID = 'user-todo:user-todo-pane'

function openTodoPane() {
  if (host && typeof host.revealPane === 'function') {
    host.revealPane(PANE_ID)
    return true
  }
  return false
}

function TodoRoute() {
  const canReveal = !!(host && typeof host.revealPane === 'function')
  useEffect(() => {
    if (!canReveal) return
    openTodoPane()
    const atom = host.state && host.state.focusedStoredSessionId
    const sid = atom && typeof atom.get === 'function' ? String(atom.get() || '') : ''
    host.navigate(sid ? '/' + encodeURIComponent(sid) : '/')
  }, [])
  // 老桌面没有 revealPane：退化成全页，至少能看能改。
  if (canReveal) return null
  return jsx('div', {
    style: { height: '100%', minHeight: 0, display: 'flex', flexDirection: 'column',
             padding: '14px 18px 10px', boxSizing: 'border-box' }
  }, jsx(Pane, {}))
}

export default {
  id: ID,
  name: '用户待办',
  register(ctx) {
    rest = (path, opts) => ctx.rest(path, opts)
    // 侧栏「待办」/ ⌘K：把右侧「待办」面板唤到前台（路由只做中转，不渲染全页）。
    ctx.register({
      id: 'user-todo-page',
      area: ROUTES_AREA,
      data: { path: '/user-todo' },
      render: () => jsx(TodoRoute, {})
    })
    ctx.register({
      id: 'user-todo-nav',
      area: SIDEBAR_NAV_AREA,
      order: 70,
      data: { path: '/user-todo', label: '待办', codicon: 'checklist' }
    })
    ctx.register({
      id: 'user-todo-open',
      area: PALETTE_AREA,
      data: {
        id: 'user-todo.open', label: '打开待办', keywords: ['todo', '待办', '任务'],
        run: () => { if (!openTodoPane()) host.navigate('/user-todo') }
      }
    })
    // 停靠面板仍然保留（聊天时一眼可见），但不给 ✕：
    // 单 pane 插件关闭 = 停用整个插件，去掉关闭手势是唯一不会误停用的做法。
    ctx.register({
      id: 'user-todo-pane',
      area: 'panes',
      title: '待办',
      data: { placement: 'right', width: '340px', uncloseable: true },
      render: () => jsx(Pane, {})
    })
  }
}
