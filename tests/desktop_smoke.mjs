/* user-todo 桌面半冒烟：临时 node_modules 桩 + 真 ESM 装载 → register() → 渲染一次。
 * 跑法：node tests/desktop_smoke.mjs desktop/plugin.js
 * 期望末行：DESKTOP: PASS
 *
 * 为什么需要它：`node --check` 只查语法，抓不到「import 解析不到」「register 不是函数」
 * 「组件一渲染就 ReferenceError」这类真问题。这里用最小桩把 import 解析通。
 */
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, copyFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const srcFile = path.resolve(process.argv[2] || 'desktop/plugin.js');
const results = [];
const check = (name, cond, detail = '') => {
  results.push({ name, ok: !!cond });
  console.log(`${cond ? 'PASS' : 'FAIL'}  ${name}${detail ? '  ' + detail : ''}`);
};

// ---------------------------------------------------------------- 桩模块
const root = mkdtempSync(path.join(tmpdir(), 'ut-desktop-'));

function writeModule(file, code) {
  const full = path.join(root, 'node_modules', file);
  mkdirSync(path.dirname(full), { recursive: true });
  writeFileSync(full, code, 'utf8');
}

writeModule('@hermes/plugin-sdk/package.json', JSON.stringify({ name: '@hermes/plugin-sdk', type: 'module', main: 'index.js', exports: { '.': './index.js' } }));
writeModule('@hermes/plugin-sdk/index.js', `
export const invalidates = [];
export const queryClient = { invalidateQueries: async (arg) => { invalidates.push(arg); } };
export const queries = [];
export const ROUTES_AREA = 'routes';
export const SIDEBAR_NAV_AREA = 'sidebar.nav';
export const PALETTE_AREA = 'palette';
// UI kit 只用于真实 App；冒烟里给最小可遍历的占位组件。
export const Badge = (props) => ({ type: 'span', props: props || {} });
export const Button = (props) => ({ type: 'button', props: props || {} });
export const useValue = (atom) => atom && typeof atom.get === 'function' ? atom.get() : atom;
export const host = {
  navigate: (p) => { globalThis.__nav = p; },
  revealPane: (id) => { globalThis.__revealed = id; },
  state: {
    focusedStoredSessionId: { get: () => 's1' },
    focusedSessionOwner: { get: () => ({ connectionId: 'local', profile: globalThis.__ownerProfile === undefined ? 'default' : globalThis.__ownerProfile }) },
    gatewayProfile: { get: () => 'default' }
  }
};
const LIST = { items: [
  { id: 7, title: '等你确认发布', detail: 'dev 已 squash 成 1 个提交', status: 'open',
    priority: 'high', kind: 'decision', due_at: 1796112000, source: 'agent',
    session_id: 's1', conversation_id: 'c1', project: 'hermes_plugins',
    cwd: '/repo/hermes_plugins', created_at: 1796110000, updated_at: 1796110000,
    done_at: null, archived_at: null, session_title: '重写 README', session_title_via: 'self' }
], counts: { open: 1, done: 0, archived: 0, total: 1 }, total: 1, projects: ['hermes_plugins'] };
export function useQuery(opts) {
  // 关键：**真的调用 queryFn** —— 旧版桩直接返回固定数据，取数 URL 写错也测不出来。
  if (opts && typeof opts.queryFn === 'function') {
    queries.push(opts.queryKey);
    try {
      const p = opts.queryFn();
      if (p && typeof p.catch === 'function') p.catch(() => {});
    } catch (e) { /* 取数失败不影响渲染断言 */ }
  }
  if (globalThis.__queryError) {
    return { data: undefined, isLoading: false, error: new Error('401 Unauthorized'), isError: true };
  }
  return { data: LIST, isLoading: false, error: null, isError: false };
}
`);

writeModule('react/package.json', JSON.stringify({ name: 'react', type: 'module', main: 'index.js', exports: { '.': './index.js', './jsx-runtime': './jsx-runtime.js' } }));
writeModule('react/index.js', `
const slots = [];
let i = 0;
export function useState(init) {
  const k = i++;
  if (!(k in slots)) slots[k] = typeof init === 'function' ? init() : init;
  return [slots[k], (next) => {
    slots[k] = typeof next === 'function' ? next(slots[k]) : next;
    globalThis.__dirty = true;
  }];
}
export function useRef(init) { const k = i++; if (!(k in slots)) slots[k] = { current: init }; return slots[k]; }
export function useEffect(fn, deps) {
  const k = i++;
  const s = slots[k];
  const changed = !s || !deps || !s.deps
    || s.deps.length !== deps.length || deps.some((d, n) => d !== s.deps[n]);
  if (changed) slots[k] = { deps: deps || [], fn, run: true };
}
export function __flushEffects() {
  for (const s of slots) {
    if (s && s.run) {
      s.run = false;
      try {
        const out = s.fn();
        if (typeof out === 'function') s.cleanup = out;
      } catch (e) { globalThis.__effectError = String((e && e.message) || e); }
    }
  }
}
export function __reset() { i = 0; slots.length = 0; globalThis.__dirty = false; }
export function __beginRender() { i = 0; }
export default { useState, useRef, useEffect };
`);

writeModule('react/jsx-runtime.js', `
export function jsx(type, props, key) { return { type, props: props || {}, key }; }
export function jsxs(type, props, key) { return { type, props: props || {}, key }; }
export const Fragment = 'Fragment';
`);

const target = path.join(root, 'plugin.mjs');
copyFileSync(srcFile, target);

// ---------------------------------------------------------------- 装载 + 注册
const mod = await import(pathToFileURL(target).href);
check('① 默认导出存在', !!mod.default, typeof mod.default);
check('② id = user-todo', mod.default && mod.default.id === 'user-todo', mod.default && mod.default.id);
check('③ register 是函数', mod.default && typeof mod.default.register === 'function');

const restCalls = [];
const registered = [];
const ctx = {
  rest: async (p, opts) => {
    restCalls.push({ path: p, method: (opts && opts.method) || 'GET', body: opts && opts.body });
    if (p === '/projects') return { projects: ['hermes_plugins', 'hermes-android'], ok: true };
    const one = String(p).match(/^\/items\/(\d+)$/);
    if (one) {
      return { ok: true, item: {
        id: Number(one[1]), title: '等你确认发布', detail: '完整正文（列表只回摘要）',
        status: 'open', priority: 'high', kind: 'decision', due_at: 1796112000, project: 'hermes_plugins'
      } };
    }
    return {};
  },
  register: (contrib) => { registered.push(contrib); return () => {}; }
};
mod.default.register(ctx);

check('④ 注册了 4 个贡献', registered.length === 4, registered.length);
const pane = registered.find((c) => c.area === 'panes') || {};
const pageC = registered.find((c) => c.area === 'routes') || {};
const navC = registered.find((c) => c.area === 'sidebar.nav') || {};
const palC = registered.find((c) => c.area === 'palette') || {};
check('④a 路由页 /user-todo', !!(pageC.data && pageC.data.path === '/user-todo' && typeof pageC.render === 'function'), JSON.stringify(pageC.data));
check('④b 侧栏「待办」指到同一路由', !!(navC.data && navC.data.path === '/user-todo' && navC.data.label === '待办' && navC.data.codicon === 'checklist'), JSON.stringify(navC.data));
check('④c ⌘K 命令存在', !!(palC.data && typeof palC.data.run === 'function'));
const navBefore = globalThis.__nav;
try { palC.data.run(); } catch (e) { /* 命令失败单独断言 */ }
check('④c2 命令唤出待办面板', globalThis.__revealed === 'user-todo:user-todo-pane', String(globalThis.__revealed));
check('④c3 命令不离开当前视图', globalThis.__nav === navBefore, String(globalThis.__nav));
check('④d 面板不可关闭（单 pane 关闭=停用插件）', !!(pane.data && pane.data.uncloseable === true), JSON.stringify(pane.data));
check('⑤ area = panes', pane.area === 'panes', pane.area);
check('⑥ placement = right', !!(pane.data && pane.data.placement === 'right'), JSON.stringify(pane.data));
check('⑦ 有 render', typeof pane.render === 'function');

// 侧栏路由：只做中转 —— effect 里 revealPane，然后回到当前会话（不渲染全页）
{
  const reactR = await import(pathToFileURL(path.join(root, 'node_modules', 'react', 'index.js')).href);
  reactR.__reset();
  let rt = pageC.render();
  if (rt && typeof rt.type === 'function') rt = rt.type(rt.props);
  reactR.__flushEffects();
  check('⑦a 路由唤出待办面板', globalThis.__revealed === 'user-todo:user-todo-pane', String(globalThis.__revealed));
  check('⑦b 唤出后回到当前会话', globalThis.__nav === '/s1', String(globalThis.__nav));
  check('⑦c 路由本身不渲染全页', rt === null, String(rt));
}

// ---------------------------------------------------------------- 渲染一次（含数据行）
let tree = null;
try {
  const react = await import(pathToFileURL(path.join(root, 'node_modules', 'react', 'index.js')).href);
  if (react.__reset) react.__reset();
  tree = pane.render();
  if (tree && typeof tree.type === 'function') tree = tree.type(tree.props); // render 返回的是组件元素
} catch (e) {
  check('⑧ 渲染不抛异常', false, String(e && e.message));
}
check('⑧ 渲染不抛异常', !!tree);
check('⑨ 树是元素', !!(tree && tree.type && tree.props));

// 递归找按钮/文本，证明数据行真的渲染出来了
function* walk(node) {
  if (node === null || node === undefined || node === false) return;
  if (Array.isArray(node)) { for (const n of node) yield* walk(n); return; }
  if (typeof node === 'object' && node.props) { yield node; yield* walk(node.props.children); }
}
function texts(node, out = []) {
  if (node === null || node === undefined || node === false) return out;
  if (Array.isArray(node)) { for (const n of node) texts(n, out); return out; }
  if (typeof node === 'string' || typeof node === 'number') { out.push(String(node)); return out; }
  if (node.props) texts(node.props.children, out);
  return out;
}

await new Promise((r) => setTimeout(r, 0));   // 让 useQuery 里调起的 rest 落地

// 迷你渲染循环：setState 只标脏，这里把组件重渲到稳定（最多 20 轮）
const reactMod = await import(pathToFileURL(path.join(root, 'node_modules', 'react', 'index.js')).href);
function rerender() {
  let guard = 0;
  do {
    globalThis.__dirty = false;
    reactMod.__beginRender();
    tree = pane.render();
    if (tree && typeof tree.type === 'function') tree = tree.type(tree.props);
    if (reactMod.__flushEffects) reactMod.__flushEffects();   // effect 里 setState 也算脏
  } while (globalThis.__dirty && ++guard < 20);
}
const tick = () => new Promise((r) => setTimeout(r, 0));

const first = restCalls[0] || {};
check('⑩ 首屏取数走 /items（带 status/q/limit）',
  first.method === 'GET'
  && String(first.path).indexOf('/items?status=open') === 0
  && String(first.path).includes('limit=200'),
  first.path);

const all = () => [...walk(tree)];
const byAct = (act) => all().filter((n) => n.props && n.props['data-act'] === act
  && typeof n.props.onClick === 'function');
const page = () => texts(tree).join(' ');

check('⑪ 渲染出 tab 计数', page().includes('待办 1'), page().slice(0, 100));
check('⑫ 渲染出标题与明细', page().includes('#7') && page().includes('等你确认发布') && page().includes('dev 已 squash'));
check('⑬ 渲染出项目 / 会话 / 标记',
  page().includes('hermes_plugins') && page().includes('重写 README')
  && page().includes('高优先') && page().includes('待拍板'));
check('⑭ 阅读态就有可见操作入口',
  byAct('edit').length === 1 && byAct('archive').length === 1 && byAct('delete').length === 1,
  `edit=${byAct('edit').length} archive=${byAct('archive').length} delete=${byAct('delete').length}`);

// ⑭b 列表只回摘要：编辑器打开前先 GET 全文
const editBtn0 = byAct('edit')[0];
if (editBtn0) editBtn0.props.onClick();
await tick();
rerender();
check('⑭b 编辑前 GET /items/7 取全文',
  restCalls.some((c) => c.method === 'GET' && c.path === '/items/7'),
  JSON.stringify(restCalls.map((c) => c.method + ' ' + c.path)));
const detailBox = all().find((n) => n.type === 'textarea' && n.props.value === '完整正文（列表只回摘要）');
check('⑭b 编辑器用全文而非摘要', !!detailBox);
const editBtn1 = byAct('edit')[0];
if (editBtn1) editBtn1.props.onClick();   // 关掉编辑器，后面继续测状态流转
await tick();
rerender();

// ---------------------------------------------------------------- 交互 → 请求
const toggle = byAct('toggle')[0];
check('⑮ 找到完成按钮', !!toggle);
if (toggle) toggle.props.onClick();
await tick();
rerender();
check('⑯ 勾完成 → POST /items/7/complete',
  restCalls.some((c) => c.method === 'POST' && c.path === '/items/7/complete'),
  JSON.stringify(restCalls.map((c) => c.method + ' ' + c.path)));

const archive = byAct('archive')[0];
if (archive) archive.props.onClick();
await tick();
rerender();
check('⑰ 归档 → POST /items/7/archive',
  restCalls.some((c) => c.method === 'POST' && c.path === '/items/7/archive'),
  JSON.stringify(restCalls.map((c) => c.method + ' ' + c.path)));

const deleteBtn = byAct('delete')[0];
const before = restCalls.filter((c) => c.method === 'DELETE').length;
if (deleteBtn) deleteBtn.props.onClick();
rerender();                                   // 只变文案，不发请求
check('⑱ 第一次点删除不发请求', restCalls.filter((c) => c.method === 'DELETE').length === before);
const deleteBtn2 = byAct('delete')[0];
check('⑲ 文案变成「确认删除」', deleteBtn2 && String(deleteBtn2.props.children) === '确认删除',
  deleteBtn2 && String(deleteBtn2.props.children));
if (deleteBtn2) deleteBtn2.props.onClick();
await tick();
rerender();
check('⑳ 第二次点 → DELETE /items/7',
  restCalls.some((c) => c.method === 'DELETE' && c.path === '/items/7'),
  JSON.stringify(restCalls.map((c) => c.method + ' ' + c.path)));

// ㉑ 读失败：错误块 + 重试，不显示空态（P2-6 回归）
const sdk = await import(pathToFileURL(path.join(root, 'node_modules', '@hermes/plugin-sdk', 'index.js')).href);
globalThis.__queryError = true;
rerender();
const errPageText = page();
check('㉑ 读失败显示错误块', errPageText.includes('读取失败'), errPageText.slice(0, 120));
check('㉑ 读失败不显示空态', !errPageText.includes('还没有待办'));
check('㉑ 有重试入口', byAct('retry').length === 1);
globalThis.__queryError = false;
rerender();

// ㉒ 写失败后在途锁必须释放（否则之后所有写按钮静默 no-op）
const origRest = ctx.rest;
let failNext = true;
ctx.rest = async (p, opts) => {
  // 只让「写」失败：render 时 useQuery 也会打 GET，不能把失败配额吃掉
  if (failNext && opts && opts.method && opts.method !== 'GET') {
    failNext = false;
    throw new Error('500 boom');
  }
  return origRest(p, opts);
};
rerender();
const t1 = byAct('toggle')[0];
const postsBefore = restCalls.filter((c) => c.method === 'POST').length;
if (t1) t1.props.onClick();
await tick();
rerender();
check('㉒ 写失败显示错误', page().includes('操作失败'), page().slice(0, 120));
const t2 = byAct('toggle')[0];
if (t2) t2.props.onClick();
await tick();
rerender();
check('㉒ 失败后锁已释放（第二次真发出请求）',
  restCalls.filter((c) => c.method === 'POST').length === postsBefore + 1,
  JSON.stringify(restCalls.map((c) => c.method + ' ' + c.path)));
ctx.rest = origRest;

// ㉓ 写成功后确实触发 invalidate（不是假装成功）
check('㉓ 写后调用 invalidateQueries', sdk.invalidates.length > 0, sdk.invalidates.length);

// ㉔-㉖ 项目下拉（可选）：选项来自 /projects，添加时随 body 带上 project
rerender();
await tick();
rerender();
const select = all().find((n) => n.props && n.props['data-act'] === 'pick-project');
const selectText = select ? texts(select).join(' ') : '';
if (!select) console.log('DEBUG acts:', JSON.stringify(all().map((n) => n.props && n.props['data-act']).filter(Boolean)));
else if (!selectText) console.log('DEBUG select:', select.type, JSON.stringify(Object.keys(select.props)), JSON.stringify(select.props.children));
check('㉔ 项目下拉存在且含「无项目」+ 真实项目',
  !!select && selectText.includes('（无项目）') && selectText.includes('hermes_plugins'), selectText);
const opt0 = select && select.props.children && select.props.children[0];
check('㉔ 选项带显式配色（否则暗色主题下白底白字）',
  !!(opt0 && opt0.props && opt0.props.style && opt0.props.style.background && opt0.props.style.color),
  opt0 && JSON.stringify(opt0.props.style));
check('㉔ 下拉选项来自 GET /projects',
  restCalls.some((c) => c.method === 'GET' && c.path === '/projects'),
  JSON.stringify(restCalls.map((c) => c.method + ' ' + c.path).slice(0, 6)));

const titleInput = all().find((n) => n.type === 'input' && n.props && n.props.placeholder === '加一条待办…');
if (select) select.props.onChange({ target: { value: 'hermes_plugins' } });
if (titleInput) titleInput.props.onChange({ target: { value: '带项目的新条目' } });
rerender();
const addBtn = all().find((n) => n.type === 'button' && String(n.props.children) === '添加');
if (addBtn) addBtn.props.onClick();
await tick();
const addPost = restCalls.filter((c) => c.method === 'POST' && c.path === '/items').pop();
check('㉕ 添加时 body 带选中项目',
  !!(addPost && addPost.body && addPost.body.project === 'hermes_plugins'
     && addPost.body.title === '带项目的新条目'), JSON.stringify(addPost || {}));

// 不选项目时不应带 project 字段（保持旧行为）
const select2 = all().find((n) => n.props && n.props['data-act'] === 'pick-project');
if (select2) select2.props.onChange({ target: { value: '' } });
const titleInput2 = all().find((n) => n.type === 'input' && n.props && n.props.placeholder === '加一条待办…');
if (titleInput2) titleInput2.props.onChange({ target: { value: '无项目的新条目' } });
rerender();
const addBtn2 = all().find((n) => n.type === 'button' && String(n.props.children) === '添加');
if (addBtn2) addBtn2.props.onClick();
await tick();
const addPost2 = restCalls.filter((c) => c.method === 'POST' && c.path === '/items').pop();
check('㉖ 不选项目 → body 不带 project',
  !!(addPost2 && addPost2.body && !('project' in addPost2.body)), JSON.stringify(addPost2 || {}));

// ---------------------------------------------------------------- 多智能体作用域（A 修复）
// queryKey 带当前智能体：切换智能体时不沿用上一个智能体的旧数据
globalThis.__ownerProfile = 'default';
rerender();
const lastKey = () => sdk.queries[sdk.queries.length - 1] || [];
check('㉗ queryKey 带当前智能体（default）', JSON.stringify(lastKey()).includes('"default"'), JSON.stringify(lastKey()));
globalThis.__ownerProfile = 'fabu';
rerender();
check('㉗ 换智能体后 queryKey 跟着变', JSON.stringify(lastKey()).includes('"fabu"'), JSON.stringify(lastKey()));

// 404 Plugin not found（当前智能体没启用插件）→ 人话提示，而不是原样 404
{
  const orig = ctx.rest;
  ctx.rest = async (p, opts) => {
    if (opts && opts.method && opts.method !== 'GET') throw new Error('404: {"detail":"Plugin not found"}');
    return orig(p, opts);
  };
  rerender();
  const arc = byAct('archive')[0];
  if (arc) arc.props.onClick();
  await tick();
  rerender();
  check('㉘ 404 Plugin not found → 提示当前智能体没启用待办',
    page().includes('没有启用') && page().includes('fabu') && !page().includes('操作失败'),
    page().slice(-200));
  ctx.rest = orig;
}
globalThis.__ownerProfile = 'default';
rerender();

const failed = results.filter((r) => !r.ok).map((r) => r.name);
console.log('');
console.log(failed.length ? 'FAILED: ' + failed.join(', ') : 'DESKTOP: PASS');
process.exit(failed.length ? 1 : 0);
