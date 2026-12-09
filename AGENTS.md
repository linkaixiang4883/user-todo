# user-todo

Hermes Agent 插件。**本目录就是插件根**；本文件位于该仓库的 git 根，Hermes 会在本仓库任意子目录作为 cwd 时自动把它（以及路径上的嵌套 `AGENTS.md`）拼进系统提示词。其他 agent 也可读取本文件。

## Layout

`__init__.py`（`user_todo` 工具 + 系统提示小节）· `todo_core.py`（共享核心）· `dashboard/plugin_api.py`（REST）· `dashboard/dist/index.js`（页面）· `desktop/plugin.js`（侧栏 + 面板）· `tests/`。

## Commands

```bash
VENV="${HERMES_HOME}/hermes-agent/venv/Scripts/python.exe"
PYTHONPATH= "$VENV" tests/test_todo_core.py
PYTHONPATH="$LOCALAPPDATA/hermes/hermes-agent" "$VENV" tests/test_agent_half.py   # Windows 示例
PYTHONPATH= "$VENV" tests/test_plugin_api.py
PYTHONPATH= "$VENV" tests/test_openapi.py
node tests/smoke.mjs dashboard/dist/index.js
node tests/desktop_smoke.mjs desktop/plugin.js
hermes plugins validate .
```

## 实现要点

- 列表是摘要视图（`detail_excerpt` + `detail_len`），全文走 `GET /items/{id}`；改 REST 必须三处同改（plugin_api/openapi/API.md）。
- `list` 默认 `scope=project` + `status=open`；`counts` 含三态，`items` 只按 status 过滤。
- 桌面面板 `uncloseable`；单 pane 关闭 = 停用插件。
- 项目推导只用 `cwd + git_repo_root` → `projects.db`，不 import 私有模块。

## Rules

- 只记用户本人要做/拍板的事；同一条不要按 profile 复制。
- user_todo 是当前 profile 私有，其他 profile 看不到；相关待办要在群里直接说明标题 + 完整 detail（含验收标准），不要叫对方“看 #id”。
- 不修改 Hermes 源码；插件能力只走公开插件面。
- 不读取、不打印、不提交任何密钥；key 由用户写入 `$HERMES_HOME/.env`，模型 provider 走框架凭据。
- 状态只写 `$HERMES_HOME/plugin-data/user-todo/`（或文档写明的缓存目录），不写本仓库。
- 改代码/文档后跑对应测试与 `hermes plugins validate .`；改插件文件后重算 `AGENT-INSTALL.md` 附录 A 哈希。
- **发版红线（2026-12-09）**：任何 `version` bump、`main` 更新、`git push`、公开发布前，必须先听到用户说「走git流程发版」；「开整」「重启好了」「改页面 / 加图表 / 修 bug」都不是授权。未批准只改 `dev` / 工作区并跑测试。
- `CHANGELOG.md` 的 `## [Unreleased]` 记录改动；版本号只在发布时统一 bump。
- 全仓 LF；不提交 `__pycache__/`、`data/`、`.venv/`。

