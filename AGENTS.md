# user-todo

Hermes Agent 插件。**本目录就是插件根**；本文件位于该仓库的 git 根，Hermes 会在本仓库任意子目录作为 cwd 时自动把它（以及路径上的嵌套 `AGENTS.md`）拼进系统提示词。其他 agent 也可读取本文件。

## Layout

`__init__.py`（`user_todo` 工具 + `/user-todo` 斜杠命令 + 系统提示小节）· `todo_core.py`（共享核心）· `dashboard/plugin_api.py`（REST）· `dashboard/dist/index.js`（页面）· `desktop/plugin.js`（侧栏 + 面板）· `tests/`。

## Commands

```bash
VENV="${HERMES_HOME}/hermes-agent/venv/Scripts/python.exe"
PYTHONPATH= "$VENV" tests/test_todo_core.py
PYTHONPATH="$HERMES_HOME/hermes-agent" "$VENV" tests/test_agent_half.py
PYTHONPATH= "$VENV" tests/test_plugin_api.py
PYTHONPATH= "$VENV" tests/test_openapi.py
node tests/smoke.mjs dashboard/dist/index.js
node tests/desktop_smoke.mjs desktop/plugin.js
hermes plugins validate .
```

## 实现要点

- 列表是摘要视图（`detail_excerpt` + `detail_len`），全文走 `GET /items/{id}`；改 REST 必须三处同改（plugin_api/openapi/API.md）。
- 列表标题前显示 `#id`（仪表盘 + 桌面两处都要改）；agent 说“#123”时用户能直接对上条目。
- `list` 默认 `scope=project` + `status=open`；`counts` 含三态，`items` 只按 status 过滤。
- 桌面面板 `uncloseable`；单 pane 关闭 = 停用插件。
- 项目推导只用 `cwd + git_repo_root` → `projects.db`，不 import 私有模块。
- 探针/测试覆盖：`USER_TODO_DB` 可指向临时库（`todo_core.py` 的 `db_path()` 优先读它），正式运行不设该变量。

## 文档与技能

- 文档地图：`README.md`（一句话说明 + 安装）· `AGENT-INSTALL.md`（前置核对 → 安装 → 验收 → 故障对照；附录 A 哈希以它为准）· `CHANGELOG.md`（版本变更；dev 期间只写 `## [Unreleased]`）。
- 先加载技能：`user-todo`（工具契约 / 标题链 / 生效顺序）+ `hermes-plugin-development`（后端挂载与验收）。

## 架构、接口与排障

- **三半**：`__init__.py`（`user_todo` 工具 + callable 系统提示小节 + `/user-todo` 斜杠命令）· `dashboard/plugin_api.py`（REST，11 个 operation）· `dashboard/dist/index.js`（页面）· `desktop/plugin.js`（侧栏「待办」中转 + 右侧停靠面板）；共享核心 `todo_core.py` 两种导入形态（agent 半包相对导入 / 后端半按路径装载，相对导入在后端必失败）。
- **数据**：`plugin-data/user-todo/todos.db`（16 列 + `meta`；schema 逐列迁移，库版本比代码新时拒绝降级盖戳）；会话标题读时解析、不落快照；项目归属只按 `cwd + git_repo_root` → `projects.db` 最长前缀推导。
- **契约三处同改**：`plugin_api.py`（源真相）→ `openapi.yaml` → `API.md`，改完跑 `tests/test_openapi.py`；列表是摘要视图（只回 `detail_excerpt`），全文走 `GET /items/{id}`，前端编辑器打开前必须先取全文。breaking 变更要 bump minor 并在 CHANGELOG `### Changed` 写明。
- **斜杠命令 `/user-todo`**：`ctx.register_command("user-todo", _handle_command, ...)`，纯文本、不进模型（gateway / CLI / TUI / 桌面共用同一 handler，但客户端是两套：TUI=`ui-tui`、桌面=Electron）。名字带连字符：TUI 与桌面客户端共用 `@hermes/shared/slash`（`_`/`-` 同字符、大小写不敏感、exact 优先）会改写成注册拼写；gateway canonical `slash.exec` 与消息平台入站走 `registered_plugin_command` 折叠（Telegram 菜单把 `-` 转 `_` 显示成 `user_todo`）→ `/user-todo` 与 `/user_todo` 都能命中；`plugin_command_absent_nowait` 的精确名查只属于无 session authority 的 legacy `tui_gateway` 路径。输出约定：默认本项目 open（头行计数 + 每行 `#id [kind·priority] 标题`）、`all` 跨项目并标项目、`open|done|archived` 切状态、`<编号>` 看全文 detail、`help` 用法；项目推导同 `_session_meta`（`session_workspace` 优先，取不到退 `ctx.session_cwd()`）；异常只回一行文案不抛。
- **工具纪律**：`delete` 两段式（先预览、后删）；回给模型的行统一瘦身（不带 `cwd` / 会话 id）；改状态只用 `complete` / `reopen` / `archive`（`update` 带 `status` 不生效）；`list` 默认只看当前项目且 `status=open`；`scope=all` 不是默认动作——非本项目待办不碰，除非用户明确要看全部/别的项目或确需跨项目核对，否则连查都不要查（查询也算插手别人的任务）；确需 `all` 时其它项目条目只作计数/标题参考，不越权 `get` 读非本项目 detail。
- **多智能体（profile）作用域**：桌面半/Webapp 的插件页是 app 级（所有智能体都能看到「待办」入口），但 `ctx.rest` 按「当前智能体」发请求（owner → gatewayProfile，见 Hermes `api/plugins.ts::pluginRequestScope`）。`user-todo` 只在 default 启用时，切到未启用它的智能体会回 `404 {"detail":"Plugin not found"}`；因此数据查询键带当前智能体（切智能体不沿用旧缓存），写/读遇到该 404 显示「当前智能体（<名>）没有启用待办插件」的人话提示（desktop smoke ㉗/㉘ 锁住）。要跨智能体用就给对应 profile 也启用（各自独立 todos.db，数据不共享）。
- **排障**：工具在会话里看不到先查是否被 tool_search 折叠（启动横幅 `🔎 Tool Search … deferred`，用英文名 `tool_search('user_todo')`，中文词搜不到）、插件是否 enabled，系统提示小节只对**新会话**生效；面板空但工具能写先查 `GET /api/plugins/user-todo/health` 的 `db` 路径与桌面连的后端进程（9119 运维 dashboard vs 自起 serve）；标题空时 `session_title_via` 为空只是查不到该 session（被 prune / 跨 profile），清单本体不受影响。
- **已知限制**：读不到桌面 owner map（Hermes 无公开「会话 → 项目」API），手动把会话拖到别的项目后旧条目 `project` 不跟随、需在界面改归属；旧代码可能把条目记成叶子目录名，默认 scope 看不到，用 `scope=all` 找到后改归属。标题链每一层规则、注入验收配方与全部实测坑见技能 `user-todo`，本节不抄第二份。

## Rules

通道锁定：所有改动（含有关联 issue 的）一律走本地开发流程（§3），不开 PR、不建 worktree；唯一例外站主当次明说开 PR。

- 只记用户本人要做/拍板的事；同一条不要按 profile 复制。
- user_todo 是当前 profile 私有，其他 profile 看不到；相关待办要在群里直接说明标题 + 完整 detail（含验收标准），不要叫对方“看 #id”。
- 不修改 Hermes 源码；插件能力只走公开插件面。
- 不读取、不打印、不提交任何密钥；key 由用户写入 `$HERMES_HOME/.env`，模型 provider 走框架凭据。
- 状态只写 `$HERMES_HOME/plugin-data/user-todo/`（或文档写明的缓存目录），不写本仓库。
- 改代码/文档后跑对应测试与 `hermes plugins validate .`；改插件文件后重算 `AGENT-INSTALL.md` 附录 A 哈希。
- **Git 流程铁律（本仓写死；与 `git-workflow` 技能示例冲突时以本条为准）**：稳定分支 `main`、开发分支 `dev`（**仅本地，永不 push**，远端永远只有 `main`）；日常改动只提交 `dev`，`dev` 领先 `main` 是未发版正常状态；**不开 PR、不用 worktree、不打任何 tag、不改名/删除分支**（技能示例里的 PR/annotated tag/push tag/`develop` 占位名对本仓一律不执行）。发版唯一触发是用户原话「走git流程发版」（「发版吧」不算，先请用户说口令）→ `merge --squash dev` 到 `main` 一个 release 提交（五处版本 + CHANGELOG 转正 + 哈希重算）→ `git diff dev --stat` 验空 → `dev reset --hard main` → 只推 `origin main` 并 `ls-remote` 对账。完整编号步骤见主仓 `hermes-plugins` 的 `AGENTS.md` §4.0 / §7.4；不要提议切换流程，不要把技能示例步骤抄成本仓规则。
- **发版红线（2026-12-09）**：任何 `version` bump、`main` 更新、`git push`、公开发布前，必须先听到用户说「走git流程发版」；「开整」「重启好了」「改页面 / 加图表 / 修 bug」都不是授权。未批准只改 `dev` / 工作区并跑测试。
- `CHANGELOG.md` 的 `## [Unreleased]` 记录改动；版本号只在发布时统一 bump。
- 全仓 LF；不提交 `__pycache__/`、`data/`、`.venv/`。

