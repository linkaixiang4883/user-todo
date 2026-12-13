/* user-todo —— 仪表盘页（手写 IIFE 产物；无构建、无 import，一切取自 window.__HERMES_PLUGIN_SDK__）。
 *
 * 数据：/api/plugins/user-todo/{items,counts}（契约见插件内 API.md / openapi.yaml）
 * 语义：状态机见仓库 AGENTS.md §8；不做乐观更新，写完等重新拉取。
 * 样式：只用 dashboard 的主题变量 + 内联尺寸（SPA 的任意值类名不保证存在）。
 */
(function () {
  var S = window.__HERMES_PLUGIN_SDK__;
  var R = S.React;
  var h = R.createElement;
  var useState = S.hooks.useState;
  var useEffect = S.hooks.useEffect;
  var useCallback = S.hooks.useCallback;
  var useRef = S.hooks.useRef;
  var fetchJSON = S.fetchJSON;

  var API = '/api/plugins/user-todo';
  var TABS = [['open', '待办'], ['done', '完成'], ['archived', '归档']];
  var PRIORITY = { high: '高', normal: '中', low: '低' };
  var KIND = { action: '动手', decision: '拍板' };
  var C = {
    text: 'var(--color-foreground)',
    muted: 'var(--color-muted-foreground)',
    border: 'var(--color-border)',
    card: 'var(--color-card)',
    danger: 'var(--color-destructive)',
    warn: 'var(--color-warning)',
    ok: 'var(--color-success)'
  };
  var PREF_KEY = 'user-todo:autoRefresh';

  function pad(n) { return n < 10 ? '0' + n : String(n); }

  function fmtDate(ts) {
    if (!ts) return '—';
    var d = new Date(ts * 1000);
    return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate());
  }

  function fmtAgo(ts) {
    if (!ts) return '';
    var s = Math.max(0, Math.floor(Date.now() / 1000 - ts));
    if (s < 60) return s + ' 秒前';
    if (s < 3600) return Math.floor(s / 60) + ' 分钟前';
    if (s < 86400) return Math.floor(s / 3600) + ' 小时前';
    return Math.floor(s / 86400) + ' 天前';
  }

  function readPref() {
    try { return window.sessionStorage.getItem(PREF_KEY) === '1'; } catch (e) { return false; }
  }

  function writePref(on) {
    try { window.sessionStorage.setItem(PREF_KEY, on ? '1' : '0'); } catch (e) { /* 沙箱里忽略 */ }
  }

  function badge(text, color) {
    return h('span', {
      key: 'b-' + text + '-' + (color || ''),
      style: {
        display: 'inline-block', padding: '0 6px', borderRadius: '9999px',
        fontSize: '11px', lineHeight: '18px', border: '1px solid ' + C.border,
        color: color || C.muted, whiteSpace: 'nowrap'
      }
    }, text);
  }

  function Tab(props) {
    var active = props.active;
    return h('button', {
      type: 'button',
      'data-act': 'tab',
      'data-tab': props.name,
      'aria-pressed': active ? 'true' : 'false',
      onClick: props.onClick,
      style: {
        padding: '4px 10px', borderRadius: '6px', cursor: 'pointer', fontSize: '13px',
        border: '1px solid ' + (active ? C.border : 'transparent'),
        background: active ? C.card : 'transparent',
        color: active ? C.text : C.muted
      }
    }, props.label + ' ' + props.count);
  }

  function Row(props) {
    var it = props.item;
    var editing = props.editing;
    var draft = props.draft || {};
    var confirm = props.confirm;
    var td = { padding: '6px 8px', verticalAlign: 'top', whiteSpace: 'nowrap', color: C.text };

    if (editing) {
      return h('tr', { 'data-row': it.id, style: { borderTop: '1px solid ' + C.border } }, [
        h('td', { key: 'c', colSpan: 9, style: { padding: '10px 8px', background: 'var(--color-muted)' } }, [
          h('div', { key: 'f', style: { display: 'flex', flexDirection: 'column', gap: '6px' } }, [
            h('input', {
              key: 'title', value: draft.title || '', placeholder: '标题',
              onChange: function (e) { props.onDraft('title', e.target.value); },
              style: { padding: '4px 8px', border: '1px solid ' + C.border, borderRadius: '4px', background: 'transparent', color: C.text }
            }),
            h('textarea', {
              key: 'detail', value: draft.detail || '', rows: 2, placeholder: '背景 / 验收标准',
              onChange: function (e) { props.onDraft('detail', e.target.value); },
              style: { padding: '4px 8px', border: '1px solid ' + C.border, borderRadius: '4px', background: 'transparent', color: C.text, resize: 'vertical' }
            }),
            h('div', { key: 'meta', style: { display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' } }, [
              h('select', {
                key: 'p', value: draft.priority || 'normal',
                onChange: function (e) { props.onDraft('priority', e.target.value); },
                style: { padding: '3px 6px', border: '1px solid ' + C.border, borderRadius: '4px', background: 'var(--color-popover)', color: 'var(--color-popover-foreground)' }
              }, ['high', 'normal', 'low'].map(function (p) { return h('option', { key: p, value: p }, PRIORITY[p]); })),
              h('select', {
                key: 'k', value: draft.kind || 'action',
                onChange: function (e) { props.onDraft('kind', e.target.value); },
                style: { padding: '3px 6px', border: '1px solid ' + C.border, borderRadius: '4px', background: 'var(--color-popover)', color: 'var(--color-popover-foreground)' }
              }, ['action', 'decision'].map(function (k) { return h('option', { key: k, value: k }, KIND[k]); })),
              h('input', {
                key: 'd', type: 'date', value: draft.due_date || '',
                onChange: function (e) { props.onDraft('due_date', e.target.value); },
                style: { padding: '3px 6px', border: '1px solid ' + C.border, borderRadius: '4px', background: 'transparent', color: C.text }
              }),
              h('button', { key: 's', type: 'button', 'data-act': 'save', 'data-id': it.id, onClick: props.onSave, style: btn(true) }, '保存'),
              h('button', { key: 'x', type: 'button', 'data-act': 'cancel', onClick: props.onCancel, style: btn(false) }, '取消')
            ])
          ])
        ])
      ]);
    }

    return h('tr', { 'data-row': it.id, style: { borderTop: '1px solid ' + C.border } }, [
      h('td', { key: 'done', style: Object.assign({}, td, { width: '28px' }) }, h('button', {
        type: 'button', 'data-act': 'toggle', 'data-id': it.id, 'data-status': it.status,
        onClick: props.onToggle,
        title: it.status === 'done' ? '点一下恢复为待办' : '点一下标记完成',
        'aria-pressed': it.status === 'done' ? 'true' : 'false',
        'aria-label': it.status === 'done' ? '恢复为待办' : '标记完成',
        style: {
          width: '18px', height: '18px', lineHeight: '14px', padding: 0, cursor: 'pointer',
          borderRadius: '4px', border: '1px solid ' + C.border, background: 'transparent',
          color: it.status === 'done' ? C.ok : C.muted
        }
      }, it.status === 'done' ? '✓' : '')),

      h('td', { key: 'title', style: Object.assign({}, td, { whiteSpace: 'normal', minWidth: '220px', maxWidth: '420px' }) }, [
        h('div', {
          key: 't', onClick: props.onEdit, style: { cursor: 'pointer', fontWeight: it.priority === 'high' ? 600 : 400 }
        }, [
          h('span', {
            key: 'id',
            style: {
              color: C.muted, fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
              fontSize: '12px', marginRight: '5px', whiteSpace: 'nowrap'
            }
          }, '#' + it.id),
          it.title
        ]),
        (it.detail_excerpt || it.detail) ? h('div', {
          key: 'd', title: it.detail_excerpt || it.detail,
          style: { color: C.muted, fontSize: '12px', marginTop: '2px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: '420px' }
        }, it.detail_excerpt || it.detail) : null
      ]),

      h('td', { key: 'kind', style: td }, badge(KIND[it.kind] || it.kind, it.kind === 'decision' ? C.warn : null)),
      h('td', { key: 'prio', style: td }, badge(PRIORITY[it.priority] || it.priority, it.priority === 'high' ? C.danger : null)),
      h('td', { key: 'proj', style: td, title: it.cwd || '' }, it.project || '—'),
      h('td', {
        key: 'sess', style: Object.assign({}, td, { maxWidth: '200px', overflow: 'hidden', textOverflow: 'ellipsis' }),
        title: it.session_id || ''
      }, it.session_title ? it.session_title + ((it.session_title_via === 'child' || it.session_title_via === 'parent') ? ' ↗' : '') : (it.session_id ? it.session_id.slice(0, 8) + '…' : '—')),
      h('td', { key: 'due', style: td }, fmtDate(it.due_at)),
      h('td', { key: 'src', style: td, title: fmtAgo(it.created_at) }, it.source === 'agent' ? 'agent' : '我'),
      h('td', { key: 'ops', style: td }, [
        h('button', { key: 'e', type: 'button', 'data-act': 'edit', 'data-id': it.id, onClick: props.onEdit, style: btn(false) }, '编辑'),
        ' ',
        it.status !== 'archived'
          ? h('button', { key: 'a', type: 'button', 'data-act': 'archive', 'data-id': it.id, onClick: props.onArchive, style: btn(false) }, '归档')
          : h('button', { key: 'r', type: 'button', 'data-act': 'reopen', 'data-id': it.id, onClick: props.onReopen, style: btn(false) }, '恢复'),
        ' ',
        h('button', {
          key: 'd', type: 'button', 'data-act': 'delete', 'data-id': it.id, 'data-confirm': confirm ? '1' : '',
          onClick: props.onDelete,
          style: btn(false, confirm ? C.danger : null)
        }, confirm ? '确认删除' : '删除')
      ])
    ]);
  }

  function btn(primary, color) {
    return {
      padding: '3px 10px', borderRadius: '6px', cursor: 'pointer', fontSize: '12px',
      border: '1px solid ' + (primary ? 'transparent' : C.border),
      background: primary ? 'var(--color-primary)' : 'transparent',
      color: color || (primary ? 'var(--color-primary-foreground)' : C.muted)
    };
  }

  function Page() {
    var tabS = useState('open'); var tab = tabS[0], setTab = tabS[1];
    var qS = useState(''); var q = qS[0], setQ = qS[1];              // 已防抖的查询词
    var qInS = useState(''); var qIn = qInS[0], setQIn = qInS[1];    // 输入框里的即时值
    var dataS = useState(null); var data = dataS[0], setData = dataS[1];
    var errS = useState(''); var err = errS[0], setErr = errS[1];
    var editS = useState(null); var editing = editS[0], setEditing = editS[1];
    var draftS = useState({}); var draft = draftS[0], setDraft = draftS[1];
    var newS = useState(''); var newTitle = newS[0], setNewTitle = newS[1];
    var projS = useState([]); var projects = projS[0], setProjects = projS[1];
    var pickS = useState(''); var pickProject = pickS[0], setPickProject = pickS[1];
    var confirmS = useState(null); var confirmId = confirmS[0], setConfirmId = confirmS[1];
    var autoS = useState(readPref()); var auto = autoS[0], setAuto = autoS[1];
    var confirmTimer = useRef(null);
    var seq = useRef(0);          // 请求序号：先发后到的旧响应不许盖新结果
    var busyRef = useRef(false);  // 写操作在途：连点只发一次
    var loadRef = useRef(null);   // 始终指向最新的 load（写后重拉用）

    var load = useCallback(function () {
      var my = ++seq.current;
      var url = API + '/items?status=' + encodeURIComponent(tab)
        + '&q=' + encodeURIComponent(q) + '&limit=500';
      return fetchJSON(url).then(function (d) {
        if (my !== seq.current) return;      // 过期响应直接丢
        setData(d); setErr('');
      }).catch(function (e) {
        if (my !== seq.current) return;
        setErr('读取失败：' + String((e && e.message) || e));
      });
    }, [tab, q]);
    loadRef.current = load;

    useEffect(function () { load(); }, [load]);

    // 项目下拉：一次拉全量选项（Hermes 未归档项目 + 待办已用项目）；失败只留「无项目」
    useEffect(function () {
      fetchJSON(API + '/projects').then(function (d) {
        setProjects((d && d.projects) || []);
      }).catch(function () { /* 下拉不可用不影响主流程 */ });
    }, []);

    // 搜索防抖：输入立刻回显，查询词 250ms 后才生效
    useEffect(function () {
      if (q === qIn) return undefined;
      var t = setTimeout(function () { setQ(qIn); }, 250);
      return function () { clearTimeout(t); };
    }, [qIn, q]);

    useEffect(function () {
      if (!auto) return undefined;
      var id = setInterval(load, 15000);
      return function () { clearInterval(id); };
    }, [auto, load]);

    function send(method, path, body) {
      if (busyRef.current) return Promise.resolve(false);
      busyRef.current = true;
      var opts = { method: method };
      if (body !== undefined) {
        opts.headers = { 'Content-Type': 'application/json' };
        opts.body = JSON.stringify(body);
      }
      return fetchJSON(API + path, opts).then(function () {
        setErr('');
        return loadRef.current().then(function () { return true; });
      }).catch(function (e) {
        setErr('操作失败：' + String((e && e.message) || e));
        return false;                       // 失败要能被调用方看见，别静默当成功
      }).then(function (ok) {
        busyRef.current = false;
        return ok;
      });
    }

    function itemOf(id) {
      var list = (data && data.items) || [];
      for (var i = 0; i < list.length; i += 1) if (list[i].id === id) return list[i];
      return null;
    }

    function startEdit(it) {
      // 列表只回摘要：打开编辑器前先取全文，避免把截断文本当全文写回
      fetchJSON(API + '/items/' + it.id).then(function (d) {
        var full = (d && d.item) || {};
        setEditing(it.id);
        setDraft({
          title: full.title || it.title || '', detail: full.detail || '',
          priority: full.priority || it.priority || 'normal', kind: full.kind || it.kind || 'action',
          due_date: (full.due_at || it.due_at) ? fmtDate(full.due_at || it.due_at) : ''
        });
      }).catch(function (e) {
        setErr('读取详情失败：' + String((e && e.message) || e));
      });
    }

    function draftField(key, value) {
      setDraft(function (prev) {
        var next = {};
        for (var k in prev) if (Object.prototype.hasOwnProperty.call(prev, k)) next[k] = prev[k];
        next[key] = value;
        return next;
      });
    }

    function save() {
      var body = { title: draft.title, detail: draft.detail, priority: draft.priority, kind: draft.kind };
      if (draft.due_date === '') body.due_at = null;
      else body.due_at = draft.due_date;
      send('PATCH', '/items/' + editing, body).then(function (ok) {
        if (ok) setEditing(null);           // 失败就留着编辑器，别丢用户输入
      });
    }

    function toggle(it) {
      if (it.status === 'done') send('POST', '/items/' + it.id + '/reopen');
      else send('POST', '/items/' + it.id + '/complete');
    }

    function del(it) {
      if (confirmId !== it.id) {
        setConfirmId(it.id);
        if (confirmTimer.current) clearTimeout(confirmTimer.current);
        confirmTimer.current = setTimeout(function () { setConfirmId(null); }, 3000);
        return;
      }
      if (confirmTimer.current) clearTimeout(confirmTimer.current);
      setConfirmId(null);
      send('DELETE', '/items/' + it.id);
    }

    function add() {
      var title = String(newTitle || '').trim();
      if (!title) return;
      var body = { title: title };
      if (pickProject) body.project = pickProject;   // 可选项：不选=无项目（沿用旧行为）
      send('POST', '/items', body).then(function (ok) {
        if (ok) setNewTitle('');
      });
    }

    var counts = (data && data.counts) || { open: 0, done: 0, archived: 0, total: 0 };
    var rows = (data && data.items) || [];

    var header = h('div', { key: 'head', style: { display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' } },
      TABS.map(function (t) {
        return h(Tab, {
          key: t[0], name: t[0], label: t[1], count: counts[t[0]] === undefined ? 0 : counts[t[0]],
          active: tab === t[0], onClick: function () { setTab(t[0]); setEditing(null); }
        });
      }).concat([
        h('input', {
          key: 'q', value: qIn, placeholder: '搜索标题/详情…', 'aria-label': '搜索待办',
          onChange: function (e) { setQIn(e.target.value); },
          style: { marginLeft: 'auto', padding: '4px 8px', width: '200px', borderRadius: '6px', border: '1px solid ' + C.border, background: 'transparent', color: C.text }
        }),
        h('label', { key: 'auto', style: { display: 'flex', alignItems: 'center', gap: '4px', color: C.muted, fontSize: '12px' } }, [
          h('input', {
            key: 'cb', type: 'checkbox', checked: !!auto,
            onChange: function (e) { var on = !!e.target.checked; setAuto(on); writePref(on); }
          }),
          '自动刷新 15s'
        ]),
        h('button', { key: 'reload', type: 'button', 'data-act': 'reload', onClick: load, style: btn(false) }, '刷新')
      ])
    );

    var adder = h('div', { key: 'add', style: { display: 'flex', gap: '6px', marginTop: '8px' } }, [
      h('input', {
        key: 'i', value: newTitle, placeholder: '加一条待办（回车提交）',
        onChange: function (e) { setNewTitle(e.target.value); },
        onKeyDown: function (e) { if (e.key === 'Enter') add(); },
        style: { flex: '1 1 auto', padding: '5px 8px', borderRadius: '6px', border: '1px solid ' + C.border, background: 'transparent', color: C.text }
      }),
      h('select', {
        key: 'p', value: pickProject, 'data-act': 'pick-project', 'aria-label': '归属项目（可选）',
        title: '归属项目（可留空）',
        onChange: function (e) { setPickProject(e.target.value); },
        style: { padding: '5px 8px', borderRadius: '6px', border: '1px solid ' + C.border, background: C.card, color: C.text, maxWidth: '180px' }
      }, [h('option', { key: '', value: '', style: { background: C.card, color: C.text } }, '（无项目）')].concat(projects.map(function (p) {
        return h('option', { key: p, value: p, style: { background: C.card, color: C.text } }, p);
      }))),
      h('button', { key: 'b', type: 'button', 'data-act': 'add', onClick: add, style: btn(true) }, '添加')
    ]);

    var thead = h('thead', { key: 'th' }, h('tr', { style: { color: C.muted, fontSize: '12px', textAlign: 'left' } },
      ['', '标题', '类型', '优先级', '项目', '会话', '截止', '来源', '操作'].map(function (label, i) {
        return h('th', { key: 'h' + i, style: { padding: '6px 8px', fontWeight: 500, whiteSpace: 'nowrap' } }, label);
      })
    ));

    var filteredTotal = (data && typeof data.total === 'number') ? data.total : rows.length;
    var emptyText = err ? ''
      : (data === null ? '加载中…'
        : (q ? '没有匹配「' + q + '」的待办' : (tab === 'open' ? '还没有待办' : '暂无')));
    var bodyRows = rows.length
      ? rows.map(function (it) {
        return h(Row, {
          key: it.id, item: it,
          editing: editing === it.id, draft: editing === it.id ? draft : null,
          confirm: confirmId === it.id,
          onEdit: function () { startEdit(it); },
          onToggle: function () { toggle(it); },
          onArchive: function () { send('POST', '/items/' + it.id + '/archive'); },
          onReopen: function () { send('POST', '/items/' + it.id + '/reopen'); },
          onDelete: function () { del(it); },
          onDraft: draftField,
          onSave: save,
          onCancel: function () { setEditing(null); }
        });
      })
      : (emptyText ? [h('tr', { key: 'empty' }, h('td', {
        colSpan: 9,
        style: { padding: '16px 8px', color: C.muted, textAlign: 'center', fontSize: '13px' }
      }, emptyText))] : []);

    return h('div', { style: { padding: '12px 4px', color: C.text } }, [
      h('div', { key: 'title', style: { display: 'flex', alignItems: 'baseline', gap: '8px', marginBottom: '8px' } }, [
        h('h2', { key: 'h', style: { fontSize: '16px', fontWeight: 600, margin: 0 } }, '我的待办'),
        h('span', { key: 's', style: { color: C.muted, fontSize: '12px' } },
          '共 ' + counts.total + ' 条 · 待办 ' + counts.open + ' · 完成 ' + counts.done + ' · 归档 ' + counts.archived
          + (filteredTotal > rows.length ? ' · 当前只显示前 ' + rows.length + ' 条' : ''))
      ]),
      header,
      adder,
      err ? h('div', { key: 'err', role: 'alert', style: { color: C.danger, fontSize: '12px', marginTop: '8px' } }, err) : null,
      h('div', { key: 'wrap', style: { marginTop: '10px', overflowX: 'auto' } }, h('table', {
        style: { width: '100%', borderCollapse: 'collapse', fontSize: '13px' }
      }, [thead, h('tbody', { key: 'tb' }, bodyRows)]))
    ]);
  }

  window.__HERMES_PLUGINS__.register('user-todo', Page);
})();
