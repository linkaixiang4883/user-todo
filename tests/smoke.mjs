/* user-todo 前端冒烟：桩 SDK + 迷你 hook 运行时 → 跑 bundle、渲染、点按钮、断言。
 * 跑法：node tests/smoke.mjs dashboard/dist/index.js
 * 期望末行：SMOKE: PASS
 */
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const src = readFileSync(process.argv[2], 'utf8');

// ---------------------------------------------------------------- 迷你 React 运行时
const h = (type, props, ...children) => {
  const p = Object.assign({}, props || {});
  const kids = children.length === 0 ? undefined : children.length === 1 ? children[0] : children;
  if (kids !== undefined) p.children = kids;
  return { $el: true, type, props: p };
};

let slots = [];
let slotIdx = 0;
let dirty = false;
let cleanups = [];

const React = { createElement: h, Fragment: 'Fragment' };

function useState(init) {
  const i = slotIdx++;
  if (!slots[i]) slots[i] = { value: typeof init === 'function' ? init() : init };
  const slot = slots[i];
  return [slot.value, (next) => {
    slot.value = typeof next === 'function' ? next(slot.value) : next;
    dirty = true;
  }];
}

function depsChanged(prev, next) {
  if (!prev) return true;
  if (!next) return true;
  if (prev.length !== next.length) return true;
  return prev.some((v, k) => v !== next[k]);
}

function useCallback(fn, deps) {
  const i = slotIdx++;
  const slot = slots[i];
  if (!slot || depsChanged(slot.deps, deps)) slots[i] = { deps: deps || [], fn };
  return slots[i].fn;
}

function useEffect(fn, deps) {
  const i = slotIdx++;
  const slot = slots[i];
  if (!slot || depsChanged(slot.deps, deps)) slots[i] = { deps: deps || [], fn, run: true };
}

function useRef(init) {
  const i = slotIdx++;
  if (!slots[i]) slots[i] = { current: init };
  return slots[i];
}

function flushEffects() {
  for (const slot of slots) {
    if (slot && slot.run) {
      slot.run = false;
      const out = slot.fn();
      if (typeof out === 'function') cleanups.push(out);
    }
  }
}

// ---------------------------------------------------------------- 假后端
const store = [];
let nextId = 1;
const calls = [];
const failing = { patch: false, post: false, get: false };   // 可按用例注入「下一次写失败」

function counts() {
  const c = { open: 0, done: 0, archived: 0, total: 0 };
  for (const it of store) { c[it.status] += 1; c.total += 1; }
  return c;
}

function listOf(status, q) {
  let rows = store.slice();
  if (status !== 'all') rows = rows.filter((r) => r.status === status);
  if (q) rows = rows.filter((r) => (r.title + r.detail).includes(q));
  return {
    items: rows.map((r) => {
      const item = Object.assign({}, r, { session_title: '', session_title_via: '' });
      const full = item.detail || '';
      delete item.detail;
      item.detail_excerpt = full.slice(0, 200);
      item.detail_len = full.length;
      return item;
    }),
    counts: counts(), total: rows.length
  };
}

function makeItem(payload) {
  const now = Math.floor(Date.now() / 1000);
  return {
    id: nextId++, title: payload.title || '', detail: payload.detail || '',
    status: payload.status || 'open', priority: payload.priority || 'normal',
    kind: payload.kind || 'action', due_at: payload.due_at == null ? null : payload.due_at,
    source: 'user', session_id: '', conversation_id: '', project: payload.project || '', cwd: '',
    created_at: now, updated_at: now, done_at: null, archived_at: null
  };
}

async function fetchJSON(url, init) {
  const method = (init && init.method) || 'GET';
  const body = init && init.body ? JSON.parse(init.body) : undefined;
  calls.push({ method, url, body });
  if (method === 'GET' && failing.get) { failing.get = false; throw new Error('503 boom'); }
  if (method === 'PATCH' && failing.patch) { failing.patch = false; throw new Error('400 title 不能为空'); }
  if (method === 'POST' && failing.post) { failing.post = false; throw new Error('500 boom'); }
  const m = url.match(/^\/api\/plugins\/user-todo(\/[^?]*)?(\?.*)?$/);
  if (!m) throw new Error('unexpected url ' + url);
  const path = m[1] || '';
  const qs = new URLSearchParams((m[2] || '').replace(/^\?/, ''));
  await new Promise((r) => setTimeout(r, 0));

  if (method === 'GET' && path === '/items') return listOf(qs.get('status') || 'open', qs.get('q') || '');
  if (method === 'GET' && path === '/counts') return counts();
  const one0 = path.match(/^\/items\/(\d+)$/);
  if (method === 'GET' && one0) {
    const it = store.find((r) => r.id === Number(one0[1]));
    if (!it) throw new Error('404');
    return { ok: true, item: Object.assign({}, it) };
  }
  if (method === 'GET' && path === '/projects') {
    const used = [...new Set(store.map((r) => r.project).filter(Boolean))];
    return { ok: true, projects: [...new Set(used.concat(['hermes_plugins', 'hermes-android']))].sort() };
  }
  if (method === 'POST' && path === '/items') { const it = makeItem(body || {}); store.push(it); return { ok: true, item: it }; }
  const patch = path.match(/^\/items\/(\d+)$/);
  if (method === 'PATCH' && patch) {
    const it = store.find((r) => r.id === Number(patch[1]));
    if (!it) throw new Error('404');
    Object.assign(it, body || {});
    if (body && body.status === 'done') { it.done_at = Date.now() / 1000; it.archived_at = null; }
    if (body && body.status === 'open') { it.done_at = null; it.archived_at = null; }
    if (body && body.status === 'archived') { it.archived_at = Date.now() / 1000; it.done_at = null; }
    return { ok: true, item: it };
  }
  const act = path.match(/^\/items\/(\d+)\/(complete|reopen|archive)$/);
  if (method === 'POST' && act) {
    const it = store.find((r) => r.id === Number(act[1]));
    if (!it) throw new Error('404');
    const map = { complete: 'done', reopen: 'open', archive: 'archived' };
    it.status = map[act[2]];
    it.done_at = it.status === 'done' ? Date.now() / 1000 : null;
    it.archived_at = it.status === 'archived' ? Date.now() / 1000 : null;
    return { ok: true, item: it };
  }
  if (method === 'DELETE' && patch) {
    const i = store.findIndex((r) => r.id === Number(patch[1]));
    if (i < 0) throw new Error('404');
    store.splice(i, 1);
    return { ok: true, deleted: true, counts: counts() };
  }
  throw new Error('unhandled ' + method + ' ' + url);
}

// ---------------------------------------------------------------- 装载 bundle
let registered = null;
const SDK = {
  sdkVersion: '1.1.0',
  React,
  hooks: { useState, useEffect, useCallback, useMemo: (fn) => fn(), useRef },
  components: new Proxy({}, { get: (_t, k) => (props) => h(String(k), props) }),
  fetchJSON,
  api: {},
  utils: { cn: (...a) => a.filter(Boolean).join(' '), timeAgo: () => '5m ago' }
};

const sandbox = {
  window: {
    __HERMES_PLUGIN_SDK__: SDK,
    __HERMES_PLUGINS__: { register: (name, comp) => { registered = { name, comp }; } },
    sessionStorage: { getItem: () => null, setItem: () => {} }
  },
  setInterval: (fn, ms) => setInterval(fn, ms),
  clearInterval,
  setTimeout,
  clearTimeout,
  Date,
  console
};
sandbox.globalThis = sandbox;
sandbox.window.window = sandbox.window;
vm.createContext(sandbox);
new vm.Script(src, { filename: 'index.js' }).runInContext(sandbox);

// ---------------------------------------------------------------- 断言工具
const results = [];
const check = (name, cond, detail = '') => {
  results.push({ name, ok: !!cond });
  console.log(`${cond ? 'PASS' : 'FAIL'}  ${name}${detail ? '  ' + detail : ''}`);
};

// ---------------------------------------------------------------- 渲染一次
// 迷你运行时只执行**无 hook** 的子组件（Tab / Row）；带 hook 的组件必须留在顶层。
function expand(node) {
  if (node === null || node === undefined || typeof node !== 'object') return node;
  if (Array.isArray(node)) return node.map(expand);
  if (node.$el && typeof node.type === 'function') return expand(node.type(node.props));
  if (node.$el) {
    return { $el: true, type: node.type, props: Object.assign({}, node.props, { children: expand(node.props.children) }) };
  }
  return node;
}

let tree = null;
function renderOnce() {
  slotIdx = 0;
  dirty = false;
  tree = expand(registered.comp());
  flushEffects();
}
function settle(max = 25) {
  for (let i = 0; i < max; i += 1) {
    if (!dirty) return;
    renderOnce();
  }
}

// 等待所有已排队的 Promise/定时器落地并重渲染：单次 10ms 会偶发抢跑（fetch 链要两个 tick）。
async function flush(rounds = 8, ms = 5) {
  for (let i = 0; i < rounds; i += 1) {
    await new Promise((r) => setTimeout(r, ms));
    settle();
  }
}

// 渲染树里的可见文本（用来断言「页面到底显示了什么」，而不是桩 store 的状态）
function texts(node, out = []) {
  if (node === null || node === undefined || node === false) return out;
  if (Array.isArray(node)) { for (const n of node) texts(n, out); return out; }
  if (typeof node === 'string' || typeof node === 'number') { out.push(String(node)); return out; }
  if (node.props) texts(node.props.children, out);
  return out;
}
const pageText = () => texts(tree).join(' ');
function* walk(node) {
  if (node === null || node === undefined || node === false) return;
  if (Array.isArray(node)) { for (const n of node) yield* walk(n); return; }
  if (typeof node === 'object' && node.$el) {
    yield node;
    yield* walk(node.props ? node.props.children : undefined);
  }
}
const all = (pred) => [...walk(tree)].filter(pred);
const one = (pred) => [...walk(tree)].find(pred);
const byAct = (act) => all((n) => n.props && n.props['data-act'] === act && typeof n.props.onClick === 'function');
const typeInto = (el, value) => el.props.onChange({ target: { value } });

check('① bundle 调用了 register', !!registered, registered && registered.name);
check('① 注册名 = user-todo', registered && registered.name === 'user-todo');

renderOnce();
check('② 首次渲染成功', !!tree);
await flush();
check('② 首屏取数走 /items?status=open', calls.some((c) => c.method === 'GET' && c.url.includes('/items?status=open')));

// ③ 新增
const addInput = one((n) => n.type === 'input' && String(n.props.placeholder || '').indexOf('加一条待办') >= 0);
check('③ 找到新增输入框', !!addInput);
typeInto(addInput, '先把发布流程拍下来');
settle();
const addBtn = byAct('add')[0];
check('③ 找到新增按钮', !!addBtn);
addBtn.props.onClick();
settle();
await flush();
settle();
const postAdd = calls.find((c) => c.method === 'POST' && c.url.endsWith('/items'));
check('③ 发出 POST /items', !!postAdd, postAdd && JSON.stringify(postAdd.body));
check('③ POST body.title 正确', postAdd && postAdd.body && postAdd.body.title === '先把发布流程拍下来');
check('③ 列表里出现新行', store.length === 1, 'store=' + store.length);
check('③ 列表标题显示 #id', pageText().includes('#' + store[0].id), pageText().slice(-120));

// ④ 勾完成
settle();
const toggleBtn = byAct('toggle')[0];
check('④ 找到勾选按钮', !!toggleBtn);
if (toggleBtn) toggleBtn.props.onClick();
settle();
await flush();
settle();
check('④ 发出 POST /items/1/complete',
  calls.some((c) => c.method === 'POST' && /\/items\/\d+\/complete$/.test(c.url)),
  JSON.stringify(calls.map((c) => c.method + ' ' + c.url)));
check('④ 状态落为 done', store[0] && store[0].status === 'done', store[0] && store[0].status);

// ⑤ 切 tab
const doneTab = byAct('tab').find((b) => b.props['data-tab'] === 'done');
check('⑤ 找到「完成」tab', !!doneTab);
if (doneTab) doneTab.props.onClick();
settle();
await flush();
settle();
check('⑤ 切换后按 status=done 取数',
  calls.some((c) => c.method === 'GET' && c.url.includes('status=done')));
const doneToggle = byAct('toggle')[0];
check('④ done 行在「完成」tab 里显示 ✓',
  !!doneToggle && String(doneToggle.props.children) === '✓',
  doneToggle && String(doneToggle.props.children));

// ⑥ 删除两段式（回到待办 tab，先造一条 open）
store.length = 0;
store.push(makeItem({ title: '待删的一条' }));
const openTab = byAct('tab').find((b) => b.props['data-tab'] === 'open');
openTab.props.onClick();
settle();
await flush();
settle();
const delTarget = store[0];
const delBtn = byAct('delete')[0];
check('⑥ 找到删除按钮', !!delBtn);
const before = calls.filter((c) => c.method === 'DELETE').length;
delBtn.props.onClick();           // 第一次：只变文案
settle();
check('⑥ 第一次点不删', calls.filter((c) => c.method === 'DELETE').length === before);
const delBtn2 = byAct('delete')[0];
check('⑥ 文案变成「确认删除」', delBtn2 && String(delBtn2.props.children) === '确认删除',
  delBtn2 && String(delBtn2.props.children));
delBtn2.props.onClick();          // 第二次：真删
settle();
await flush();
settle();
check('⑥ 第二次点发出 DELETE', calls.some((c) => c.method === 'DELETE' && /\/items\/\d+$/.test(c.url)));
check('⑥ 行已消失（桩后端）', store.length === 0, 'store=' + store.length);
check('⑥ 渲染树里也没有这一行',
  all((n) => n.props && String(n.props['data-row']) === String(delTarget.id)).length === 0,
  'data-row=' + delTarget.id);
check('⑥ 空态文案出现', pageText().includes('还没有待办'), pageText().slice(0, 80));

// ⑦ 写失败：编辑器不关、错误可见、草稿与服务端数据都没丢
store.length = 0;
store.push(makeItem({ title: '原始标题', detail: '原始背景' }));
byAct('reload')[0].props.onClick();     // 同 tab 下 setState 不会触发重渲染，直接点刷新
await flush();
const editBtn = byAct('edit')[0];
check('⑦ 找到编辑入口', !!editBtn);
if (editBtn) editBtn.props.onClick();
await flush();          // 编辑器先 GET /items/{id} 取全文
settle();
const titleInput = one((n) => n.type === 'input' && n.props.value === '原始标题');
check('⑦ 进入编辑态', !!titleInput);
if (titleInput) titleInput.props.onChange({ target: { value: '改过的标题' } });
settle();
const saveBtn = byAct('save')[0];
check('⑦ 找到保存按钮', !!saveBtn);
failing.patch = true;
if (saveBtn) saveBtn.props.onClick();
await flush();
check('⑦ 失败后编辑器还开着', !!one((n) => n.type === 'textarea'));
check('⑦ 失败后显示错误', pageText().includes('操作失败'), pageText().slice(0, 120));
check('⑦ 草稿还在', !!one((n) => n.type === 'input' && n.props.value === '改过的标题'));
check('⑦ 服务端数据没被改', store[0].title === '原始标题', store[0].title);

// ⑧ 搜索：输入即时回显、250ms 后生效；无结果 ≠ 空清单
const search = one((n) => n.type === 'input' && String(n.props.placeholder || '').indexOf('搜索标题') >= 0);
check('⑧ 找到搜索框', !!search);
if (search) search.props.onChange({ target: { value: 'zzz' } });
settle();
check('⑧ 输入立刻回显', !!one((n) => n.type === 'input' && n.props.value === 'zzz'));
await flush(4, 120);   // 覆盖 250ms 防抖
check('⑧ 无匹配文案', pageText().includes('没有匹配'), pageText().slice(0, 160));
check('⑧ 不再误报「还没有待办」', !pageText().includes('还没有待办'));

// ⑨ 防抖：连续两次输入只发一次请求，且用最后一次的查询词
const beforeGets = calls.filter((c) => c.method === 'GET').length;
const s1 = one((n) => n.type === 'input' && String(n.props.placeholder || '').indexOf('搜索标题') >= 0);
if (s1) s1.props.onChange({ target: { value: 'q1' } });
settle();
const s2 = one((n) => n.type === 'input' && String(n.props.placeholder || '').indexOf('搜索标题') >= 0);
if (s2) s2.props.onChange({ target: { value: 'q2' } });
settle();
await flush(6, 80);        // 480ms > 250ms 防抖窗口
const newGets = calls.filter((c) => c.method === 'GET').slice(beforeGets);
check('⑨ 防抖：两次输入只发一次请求', newGets.length === 1, newGets.map((c) => c.url));
check('⑨ 用的是最后一次查询词', !!newGets[0] && newGets[0].url.includes('q=q2'),
  newGets[0] && newGets[0].url);

// ⑩ 读失败：只给「读取失败」，不能再同时给「没有匹配」这种互斥结论
failing.get = true;
byAct('reload')[0].props.onClick();
await flush();
const failText = pageText();
check('⑩ 读失败显示错误', failText.includes('读取失败'), failText.slice(0, 120));
check('⑩ 读失败时不显示「没有匹配」', !failText.includes('没有匹配'), failText.slice(0, 160));

// ⑪ 项目下拉（可选）：选项来自 /projects；选中则随 POST 带 project，不选则不带
store.length = 0;
store.push(makeItem({ title: '写下周计划' }));
const searchReset = one((n) => n.type === 'input' && String(n.props.placeholder || '').indexOf('搜索标题') >= 0);
if (searchReset) searchReset.props.onChange({ target: { value: '' } });
await flush(6, 80);                      // 清掉 ⑧⑨ 留下的查询词（否则行被过滤掉）
byAct('reload')[0].props.onClick();
await flush();
const pick = one((n) => n.props && n.props['data-act'] === 'pick-project');
const pickText = pick ? texts(pick).join(' ') : '';
check('⑪ 项目下拉存在', !!pick);
const opt0 = pick && pick.props.children && pick.props.children[0];
check('⑪ 选项带显式配色（否则暗色主题下白底白字）',
  !!(opt0 && opt0.props && opt0.props.style && opt0.props.style.background && opt0.props.style.color),
  opt0 && JSON.stringify(opt0.props.style));
check('⑪ 选项含「无项目」+ 真实项目',
  pickText.includes('（无项目）') && pickText.includes('hermes_plugins'), pickText);
check('⑪ 选项来自 GET /projects',
  calls.some((c) => c.method === 'GET' && /\/projects$/.test(c.url)));

if (pick) pick.props.onChange({ target: { value: 'hermes-android' } });
const adder = one((n) => n.type === 'input' && String(n.props.placeholder || '').indexOf('加一条待办') >= 0);
if (adder) adder.props.onChange({ target: { value: '带项目的新条目' } });
settle();
byAct('add')[0].props.onClick();
await flush();
const post = calls.filter((c) => c.method === 'POST' && /\/items$/.test(c.url)).pop();
check('⑪ 选中项目 → body 带 project',
  !!(post && post.body && post.body.project === 'hermes-android'), JSON.stringify(post || {}));
check('⑪ 新行显示项目归属', (() => {
  const added = store[store.length - 1];
  const row = one((n) => n.props && String(n.props['data-row']) === String(added && added.id));
  return !!row && texts(row).join(' ').includes('hermes-android');
})(), pageText().slice(0, 160));

const pick2 = one((n) => n.props && n.props['data-act'] === 'pick-project');
if (pick2) pick2.props.onChange({ target: { value: '' } });
const adder2 = one((n) => n.type === 'input' && String(n.props.placeholder || '').indexOf('加一条待办') >= 0);
if (adder2) adder2.props.onChange({ target: { value: '无项目条目' } });
settle();
byAct('add')[0].props.onClick();
await flush();
const post2 = calls.filter((c) => c.method === 'POST' && /\/items$/.test(c.url)).pop();
check('⑪ 不选项目 → body 不带 project',
  !!(post2 && post2.body && !('project' in post2.body)), JSON.stringify(post2 || {}));

const failed = results.filter((r) => !r.ok).map((r) => r.name);
console.log('');
console.log(failed.length ? 'FAILED: ' + failed.join(', ') : 'SMOKE: PASS');
process.exit(failed.length ? 1 : 0);
