# user-todo 插件接口（REST）

> 面向人（以及下一个接手的人）的用法说明。机器可读版是同目录的 [`openapi.yaml`](openapi.yaml)。
> **改接口必须三处同改**：`dashboard/plugin_api.py`（代码 → 源真相）· `openapi.yaml`（机器契约）· 本文件，
> 并跑 `tests/test_openapi.py`。只增不改：改名 / 改语义 / 把可选变必填都算 breaking。

---

## 1. 这是什么 / 谁能调

这是 Hermes「用户待办」插件暴露的 JSON API：agent 通过 `user_todo` 工具往里写，人在桌面停靠面板与仪表盘页里读改，
任何**同源、带同一份鉴权**的客户端（脚本、手机 App、其它 UI）也能直接调。

三条前提，缺一条就会 404/401，先看这里再怀疑接口：

1. **插件已启用**：`user-todo` 在该 profile 的 `plugins.enabled` 里。
   0.23.x 起，进程启动时挂载已启用的插件；**之后才 enable 的插件会在首个请求上热挂载**
   （`_PluginApiHotMount` → `Hot-mounted plugin API routes on first request`），不需要重启。
   只有热挂载失败（插件目录不可读 / 旧进程）才拿到 404 `{"detail": "Not Found"}`。
2. **请求带凭据**：与 `/api/sessions`、`/api/cron/jobs` 同一道鉴权门 —— 裸 `curl` 一定 401（或 302 到 `/login`）。
3. **数据按 profile 隔离**：库在 `<HERMES_HOME>/plugin-data/user-todo/todos.db`，读到的就是当前 profile 的清单。

## 2. Base URL 与鉴权

```text
<仪表盘或网关的地址>/api/plugins/user-todo
```

本机示例（`hermes dashboard` 默认 9119）：

```bash
# 把 <dashboard-session-token> 换成你自己的（登录态 cookie 亦可，见下表）
curl -s -H "X-Hermes-Session-Token: <dashboard-session-token>"   http://127.0.0.1:9119/api/plugins/user-todo/health
```

三种调用方（都是同一套接口）：

| 调用方 | 鉴权方式 | 备注 |
|---|---|---|
| 仪表盘页面（`dashboard/dist/index.js`） | 浏览器同源 + 登录态 cookie | 页面里的 `fetchJSON` 自带 |
| 桌面 App（`desktop/plugin.js`） | `ctx.rest()` 自动附带原生凭据 | 只能打自己命名空间，天然带前缀 |
| 任意同源客户端（脚本 / 手机 App） | `X-Hermes-Session-Token: <token>` 或登录后的 cookie | 与 `/api/sessions` 完全一致 |

**401 与 302 的判据**：`/api/*` 无凭据 → **401**（JSON `{"detail": "Unauthorized"}`）；
浏览器访问 `/` 无登录 → **302 `/login`**。两者都不是「插件没装」。

## 3. 数据模型

一条待办（`Item`）。**18 个字段**，其中 15 个永远非空；`due_at` / `done_at` / `archived_at` 可为 `null`。

| 字段 | 类型 | 可空 | 说明 |
|---|---|---|---|
| `id` | integer | 否 | 主键，只读 |
| `title` | string | 否 | 一句人能看懂的行动项，≤200 字 |
| `detail` | string | 否 | 背景 / 验收标准，≤2000 字（可空串） |
| `status` | enum | 否 | `open` / `done` / `archived` |
| `priority` | enum | 否 | `low` / `normal` / `high` |
| `kind` | enum | 否 | `action`（用户要动手）/ `decision`（用户要拍板） |
| `due_at` | number | **是** | epoch 秒 |
| `source` | enum | 否 | `agent`（agent 记的）/ `user`（人建的） |
| `session_id` | string | 否 | 创建时所在会话；REST 新建为空串 |
| `conversation_id` | string | 否 | 会话首段 id（压缩后不变）；REST 新建为空串 |
| `project` | string | 否 | 项目名（agent 侧由 cwd 推出；REST 新建可显式传，留空=无项目） |
| `cwd` | string | 否 | 创建时会话的工作目录 |
| `created_at` | number | 否 | epoch 秒，只读 |
| `updated_at` | number | 否 | epoch 秒，只读 |
| `done_at` | number | **是** | 完成时刻；`open`/`archived` 时为 `null` |
| `archived_at` | number | **是** | 归档时刻；`open`/`done` 时为 `null` |
| `session_title` | string | 否 | **读时解析**的会话标题，只读，可能为空串 |
| `session_title_via` | enum | 否 | 标题来源：`self` / `child`（压缩子会话）/ `parent`（子代理取父）/ `excerpt`（没有标题的会话，如 oneshot，取**首条用户消息**前 60 字）/ `""`（解析不到） |

> `session_title*` 不是库里的列，是列表接口按 `session_id` 现算出来的：`sessions.title` → 压缩续写子会话 → 子代理的父会话 →
> **首条用户消息摘录**（`excerpt`，给 oneshot / cli 这类 Hermes 不生成标题的会话；会跳过压缩摘要、inactive 与系统注入行）。
> 都拿不到才是空串。解析全程只读 `state.db`，失败只降级为「标题空」，不影响清单本体。

## 4. 端点

10 个 operation，全部返回 `application/json`。

### `GET /health`

自检。**只读探针，不建库**：库里还没有表时 `initialized=false`、`counts` 全 0。

```bash
curl -s -H "X-Hermes-Session-Token: <dashboard-session-token>" "http://127.0.0.1:9119/api/plugins/user-todo/health"
```

```json
{"ok": true, "db": "plugin-data/user-todo/todos.db", "initialized": true,
 "counts": {"open": 3, "done": 1, "archived": 0, "total": 4}}
```

`db` 只回**相对 `HERMES_HOME` 的路径**（拿不到相对位置时只回文件名）—— 不回显绝对路径，避免把用户名 / HOME 布局带给客户端。

### `GET /counts`

只要计数，用于轻量轮询。

```json
{"open": 3, "done": 1, "archived": 0, "total": 4}
```

### `GET /projects`

项目下拉选项：**Hermes 未归档项目名**（`projects.db`）∪ **待办里用过的项目名**，去重排序。只读，待办库未初始化也能调（此时只回 Hermes 项目）。

```bash
curl -s -H "X-Hermes-Session-Token: <dashboard-session-token>" \
  "http://127.0.0.1:9119/api/plugins/user-todo/projects"
```

```json
{"ok": true, "projects": ["hermes-android", "hermes_plugins"]}
```

### `GET /items`

列出待办。参数：`status`（`open`｜`done`｜`archived`｜`all`，默认 `open`）、`project`（不传=全部；传空串=无项目）、`q`（标题/详情模糊匹配）、
`limit`（1–500，默认 200）、`offset`（≥0）。

**列表是摘要视图**：每行只回 `detail_excerpt`（≤200 字）+ `detail_len`，**不含全文 `detail`**；要全文用 `GET /items/{id}`。列表也不再返回 `projects` 聚合（用 `GET /projects`）。

```bash
curl -s -H "X-Hermes-Session-Token: <dashboard-session-token>" "http://127.0.0.1:9119/api/plugins/user-todo/items?status=open&limit=50"
```

```json
{"items": [{"id": 12, "title": "等你确认 dev 合并到 main", "status": "open", "priority": "high",
            "kind": "decision", "due_at": null, "source": "agent",
            "session_id": "20261128_165729_a1b2c3", "conversation_id": "20261120_090000_d4e5f6",
            "detail_excerpt": "dev 已 squash 成 1 个提交，你点头后我推 main", "detail_len": 45,
            "project": "hermes_plugins", "cwd": "/repo/hermes_plugins",
            "created_at": 1796110000, "updated_at": 1796110000, "done_at": null, "archived_at": null,
            "session_title": "重写 README 并统一 CHANGELOG", "session_title_via": "self"}],
 "counts": {"open": 3, "done": 1, "archived": 0, "total": 4}, "total": 3}
```

错误：`400`（`limit`/`offset`/`status` 越界）。

### `GET /items/{item_id}`

读单条**全文**（列表只有 `detail_excerpt`；仪表盘/桌面打开编辑器前先调它，避免把摘要写回）。

```bash
curl -s -H "X-Hermes-Session-Token: <dashboard-session-token>"   http://127.0.0.1:9119/api/plugins/user-todo/items/12
```

返回 `{"ok": true, "item": {…完整 Item，含 detail…}}`；不存在 → `404`，库不可用 → `503`。

### `POST /items`

新建一条，`source=user`，无会话字段。

```bash
curl -s -X POST -H "X-Hermes-Session-Token: <dashboard-session-token>" -H 'Content-Type: application/json' \
  -d '{"title":"给我一份生产库只读账号","priority":"high","kind":"action","due_at":"2026-12-01","project":"hermes_plugins"}' \
  "http://127.0.0.1:9119/api/plugins/user-todo/items"
```

```json
{"ok": true, "item": {"id": 13, "title": "给我一份生产库只读账号", "status": "open", "source": "user", "project": "hermes_plugins"}}
```

必填只有 `title`；`detail` / `priority` / `kind` / `due_at` / `project` 可选。`due_at` 收 `"2026-12-01"` 这类 ISO 字符串或 epoch 秒；
`project` 去首尾空格、最长 64 字（超出截断），留空=无项目 —— 选项从 `GET /projects` 取。
错误：`400`（空标题、超长、枚举非法、日期不可解析、`project` 非字符串）。

### `PATCH /items/{item_id}`

局部更新，字段任选其一以上：`title` / `detail` / `priority` / `kind` / `due_at` / `status`。
`due_at` 传 `null` 或空串 = **清空**截止时间；`status` 传 `""` / `null` 会被拒（400），不会静默改回 `open`。

```bash
curl -s -X PATCH -H "X-Hermes-Session-Token: <dashboard-session-token>" -H 'Content-Type: application/json' \
  -d '{"title":"改个说法","status":"done"}' "http://127.0.0.1:9119/api/plugins/user-todo/items/13"
```

```json
{"ok": true, "item": {"id": 13, "title": "改个说法", "status": "done", "done_at": 1796110500}}
```

错误：`400`（无字段 / 校验失败）、`404`（不存在）。`status` 变更会自动维护 `done_at` / `archived_at`。

### `POST /items/{item_id}/complete` · `/reopen` · `/archive`

三个状态迁移，一键式；返回整行。

| 端点 | 结果 |
|---|---|
| `/complete` | `status=done`，写 `done_at`，清 `archived_at` |
| `/reopen` | `status=open`，清两个时间戳 |
| `/archive` | `status=archived`，写 `archived_at`，清 `done_at` |

```bash
curl -s -X POST -H "X-Hermes-Session-Token: <dashboard-session-token>" "http://127.0.0.1:9119/api/plugins/user-todo/items/13/complete"
```

```json
{"ok": true, "item": {"id": 13, "status": "done", "done_at": 1796110500}}
```

错误：`404`（不存在）。

### `DELETE /items/{item_id}`

硬删除（不可恢复；只想收起来请用 `/archive`）。

```json
{"ok": true, "deleted": true, "counts": {"open": 2, "done": 1, "archived": 0, "total": 3}}
```

错误：`404`。

## 5. 分页、排序与计数

- `limit` 上限 **500**（超过 400）、`offset ≥ 0`；`total` 是**过滤后的总数**，与 `items.length` 区分开。
- `status=open` 的排序：**优先级** high → normal → low，再按 `due_at` 升序（空值垫底），再按 `created_at` 降序。
- `done` / `archived` 按 `updated_at` 降序。
- `counts` 永远是**全库**各状态计数，不受本次过滤影响。

## 6. 错误格式与状态码

| 状态码 | 触发 | 响应体 |
|---|---|---|
| `200` | 正常 | 见各端点 |
| `400` | 参数越界、枚举非法、`title` 空/超长、`PATCH` 无字段、日期不可解析 | `{"detail": "title 不能为空"}` |
| `401` | 没带凭据（外层鉴权门返回，不是插件） | `{"detail": "Unauthorized"}` |
| `404` | 条目不存在 → `{"detail": "not found"}`；插件未启用 → 外层 `{"detail": "Plugin not found"}`；热挂载失败 → 外层 `{"detail": "Not Found"}` | 见左 |
| `422` | 参数类型不对（`limit=abc`）或缺 body —— FastAPI 校验，`detail` 是数组 | `{"detail": [{"type": "int_parsing", …}]}` |
| `503` | 本地库打不开（权限 / 磁盘） | `{"detail": "待办库不可用: …"}` |

## 7. 兼容与版本

- **只增不改**：新增字段是兼容变更（客户端按需读）；改名、改语义、把可选变必填都是 breaking。
- breaking 变更必须：bump `plugin.yaml` 的 **minor**、在 `CHANGELOG.md` 的 `### Changed` 写明、并同步更新 `openapi.yaml` 与本文。
- 库内 `meta.schema_version` 记录数据结构版本（当前 `1`）；加列时把列定义加进 `todo_core._COLUMN_DDL`，
  `_migrate()` 会对老库逐列 `ALTER TABLE ADD COLUMN` 补齐，`_schema_ok()` 校验**全列 + 版本**后才算就绪。
- 本文件与 `openapi.yaml` 随插件分发。`tests/test_openapi.py` 是**漂移闸门**，当前校验：路由集合、
  `Item` 字段集 / 枚举 / 可空性、`ItemPatch` 与 `ItemCreate` 的字段集、`limit`/`offset` 边界、
  每个 operation 的 503、2xx example、`$ref` 可解析、版本三处一致（spec / `plugin.yaml` / `manifest.json`）。
  它**不**校验 JSON Schema 的每一处细节（例如单项 `maxLength` 之外的约束），也别把它当 API.md 的校对器。
