"""user-todo 后端半单测：裸 FastAPI + TestClient（不带任何 dashboard 会话）。

运行：  "$VENV" tests/test_plugin_api.py      → 末行 FAILED: none
覆盖：  健康/计数 / 新建+校验 / 列表过滤与排序 / 三个状态端点 / 局部更新 / 删除 /
      会话标题解析（self + 压缩向下）/ 契约自证（无鉴权依赖、纯 JSON、错误体）。
"""
import importlib.util
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="user-todo-api-"))
os.environ["USER_TODO_DB"] = str(TMP / "todos.db")  # 必须早于装载

_spec = importlib.util.spec_from_file_location(
    "user_todo_api_under_test", ROOT / "dashboard" / "plugin_api.py")
assert _spec is not None and _spec.loader is not None
m = importlib.util.module_from_spec(_spec)
sys.modules["user_todo_api_under_test"] = m
_spec.loader.exec_module(m)
core = m.core

app = FastAPI()
app.include_router(m.router)
client = TestClient(app)

failures = []


def check(name, cond, detail: object = ""):
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")
    if not cond:
        failures.append(name)


# ---------------------------------------------------------------- ① health / counts
r = client.get("/health")
body = r.json()
check("① /health 200", r.status_code == 200, r.status_code)
check("① health ok", body.get("ok") is True, body)
check("① db 只回相对/文件名（不泄绝对路径）",
      isinstance(body.get("db"), str) and body["db"] == Path(body["db"]).name
      and body["db"].endswith(".db"), body.get("db"))
check("① 未写入前 initialized=False（health 是只读探针）", body.get("initialized") is False)
r = client.get("/counts")
check("① /counts 全 0", r.json() == {"open": 0, "done": 0, "archived": 0, "total": 0}, r.json())

# ---------------------------------------------------------------- ② 新建 + 校验
ids = []
for payload in (
    {"title": "等你确认 dev 合并到 main", "priority": "high", "kind": "decision"},
    {"title": "补一份 CHANGELOG", "priority": "low"},
    {"title": "给我一份生产库只读账号", "priority": "high", "due_at": "2026-12-01"},
):
    r = client.post("/items", json=payload)
    check(f"② POST 200 · {payload['title'][:6]}", r.status_code == 200, r.status_code)
    item = (r.json() or {}).get("item") or {}
    ids.append(item.get("id"))
    check("② 回整行且 source=user", item.get("source") == "user" and item.get("status") == "open")
check("② id 递增", ids == sorted(ids) and all(isinstance(i, int) for i in ids), ids)

r = client.post("/items", json={"title": "   "})
check("② 空 title → 400", r.status_code == 400, r.status_code)
check("② 400 体是 {detail}", isinstance((r.json() or {}).get("detail"), str), r.json())
r = client.post("/items", json={"title": "x", "priority": "urgent"})
check("② 非法 priority → 400", r.status_code == 400, r.status_code)
r = client.post("/items", json={"title": "x" * 201})
check("② 超长 title → 400", r.status_code == 400, r.status_code)

# ---------------------------------------------------------------- ③ 列表：过滤/排序/计数
r = client.get("/items", params={"status": "open"})
data = r.json()
rows = data.get("items") or []
check("③ open 3 条", len(rows) == 3, len(rows))
check("③ high 排前", [x["priority"] for x in rows[:2]] == ["high", "high"],
      [x["priority"] for x in rows])
check("③ 每行带 session_title 键", all("session_title" in x for x in rows))
check("③ counts 正确", data.get("counts") == {"open": 3, "done": 0, "archived": 0, "total": 3},
      data.get("counts"))
check("③ total 字段", data.get("total") == 3, data.get("total"))
check("③ 列表不再返回 projects 字段", "projects" not in data, list(data))
check("③ 列表行是摘要（detail_excerpt/detail_len，无 detail）",
      all("detail_excerpt" in x and "detail_len" in x and "detail" not in x for x in rows),
      sorted(rows[0]))
r = client.get("/items", params={"q": "CHANGELOG"})
check("③ 关键词过滤命中 1", len(r.json().get("items") or []) == 1, r.json().get("total"))
r = client.get("/items", params={"status": "all"})
check("③ status=all 全返", len(r.json().get("items") or []) == 3)

# ---------------------------------------------------------------- ④ 参数边界
check("④ limit=0 → 400", client.get("/items", params={"limit": 0}).status_code == 400)
check("④ limit=501 → 400", client.get("/items", params={"limit": 501}).status_code == 400)
check("④ offset=-1 → 400", client.get("/items", params={"offset": -1}).status_code == 400)
check("④ 非法 status → 400", client.get("/items", params={"status": "nope"}).status_code == 400)

# ---------------------------------------------------------------- ⑤ 状态端点
target = ids[0]
r = client.post(f"/items/{target}/complete")
check("⑤ complete → done", (r.json().get("item") or {}).get("status") == "done", r.status_code)
check("⑤ done_at 非空", bool((r.json().get("item") or {}).get("done_at")))
r = client.post(f"/items/{target}/reopen")
check("⑤ reopen → open", (r.json().get("item") or {}).get("status") == "open")
r = client.post(f"/items/{target}/archive")
check("⑤ archive → archived", (r.json().get("item") or {}).get("status") == "archived")
check("⑤ archived 清 done_at", not (r.json().get("item") or {}).get("done_at"))
check("⑤ 不存在的 id → 404", client.post("/items/9999/complete").status_code == 404)

# ---------------------------------------------------------------- ⑥ PATCH
r = client.patch(f"/items/{target}", json={"title": "改个说法", "priority": "low"})
check("⑥ PATCH 200", r.status_code == 200, r.status_code)
item = r.json().get("item") or {}
check("⑥ 字段生效", item.get("title") == "改个说法" and item.get("priority") == "low", item)
check("⑥ 空 body → 400", client.patch(f"/items/{target}", json={}).status_code == 400)
check("⑥ 只读字段被忽略 → 400（没有可更新字段）",
      client.patch(f"/items/{target}", json={"id": 1, "created_at": 1}).status_code == 400)
check("⑥ 不存在 → 404", client.patch("/items/9999", json={"title": "x"}).status_code == 404)
check("⑥ 非法 status → 400", client.patch(f"/items/{target}", json={"status": "nope"}).status_code == 400)

# ---------------------------------------------------------------- ⑦ 删除
r = client.delete(f"/items/{ids[2]}")
check("⑦ DELETE 200", r.status_code == 200 and r.json().get("deleted") is True, r.json())
check("⑦ 计数回落", r.json().get("counts", {}).get("total") == 2, r.json().get("counts"))
check("⑦ 再删 → 404", client.delete(f"/items/{ids[2]}").status_code == 404)

# ---------------------------------------------------------------- ⑦b 项目字段（可选下拉）
r = client.post("/items", json={"title": "带项目的条目", "project": "  研发中台  "})
check("⑦b POST 带 project → 200", r.status_code == 200, r.status_code)
check("⑦b project 去空格", (r.json().get("item") or {}).get("project") == "研发中台",
      (r.json().get("item") or {}).get("project"))
r = client.post("/items", json={"title": "无项目条目"})
check("⑦b 不传 project → 空串", (r.json().get("item") or {}).get("project") == "",
      (r.json().get("item") or {}).get("project"))
r = client.post("/items", json={"title": "x", "project": 123})
check("⑦b project 非字符串 → 400", r.status_code == 400, r.status_code)
r = client.post("/items", json={"title": "超长项目", "project": "P" * 80})
check("⑦b project 超长截到 64", (r.json().get("item") or {}).get("project") == "P" * 64,
      len((r.json().get("item") or {}).get("project") or ""))

r = client.get("/projects")
check("⑦b GET /projects 200", r.status_code == 200, r.status_code)
projects = (r.json() or {}).get("projects") or []
check("⑦b 选项含已用项目", "研发中台" in projects, projects[:8])
check("⑦b 选项去重且有序", projects == sorted(set(projects)), projects[:8])

# ---------------------------------------------------------------- ⑧ 会话标题
state = TMP / "state.db"
conn = sqlite3.connect(str(state))
conn.executescript("""
CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, parent_session_id TEXT);
INSERT INTO sessions VALUES ('s-live', '重写 README 并统一 CHANGELOG', NULL);
INSERT INTO sessions VALUES ('s-compressed', NULL, NULL);
INSERT INTO sessions VALUES ('s-compressed-child', '压缩后的标题', 's-compressed');
""")
conn.commit()
conn.close()
core.default_state_db = lambda: state  # type: ignore[assignment]

a = core.add_item("来自会话的待办", session_id="s-live", conversation_id="c1",
                  cwd="/repo/hermes_plugins")
b = core.add_item("压缩前会话的待办", session_id="s-compressed", conversation_id="c2")
r = client.get("/items", params={"status": "open"})
rows = {x["id"]: x for x in (r.json().get("items") or [])}
check("⑧ self 标题", (rows.get(a["id"]) or {}).get("session_title") == "重写 README 并统一 CHANGELOG",
      (rows.get(a["id"]) or {}).get("session_title"))
check("⑧ self via", (rows.get(a["id"]) or {}).get("session_title_via") == "self")
check("⑧ 压缩向下标题", (rows.get(b["id"]) or {}).get("session_title") == "压缩后的标题",
      (rows.get(b["id"]) or {}).get("session_title"))
check("⑧ 压缩 via=child", (rows.get(b["id"]) or {}).get("session_title_via") == "child")
check("⑧ 列表仍带会话标题与项目", (rows.get(a["id"]) or {}).get("project") == "hermes_plugins",
      (rows.get(a["id"]) or {}).get("project"))
check("⑧ 写入后 initialized=True", client.get("/health").json().get("initialized") is True)

# ⑧b GET 单条：列表只有摘要，编辑器靠它取全文
r = client.get(f"/items/{a['id']}")
check("⑧b GET 单条 200", r.status_code == 200, r.status_code)
check("⑧b 单条带全文 detail", "detail" in (r.json().get("item") or {}))
long_item = client.post("/items", json={"title": "长正文", "detail": "背" * 300}).json().get("item") or {}
r = client.get(f"/items/{long_item.get('id')}")
check("⑧b 单条 detail 未截断", len((r.json().get("item") or {}).get("detail") or "") == 300,
      len((r.json().get("item") or {}).get("detail") or ""))
check("⑧b GET 单条 404", client.get("/items/999999").status_code == 404)

# ---------------------------------------------------------------- ⑨ 契约自证
calls = [
    ("get", "/health", None, 200),
    ("get", "/counts", None, 200),
    ("get", "/items", None, 200),
    ("get", f"/items/{a['id']}", None, 200),
    ("get", "/items/999999", None, 404),
    ("get", "/projects", None, 200),
    ("post", "/items", {}, 400),                 # 空 body → title 不能为空
    ("patch", "/items/999999", {"title": "x"}, 404),
    ("delete", "/items/999999", None, 404),
]
observed = []
for method, path, payload, want in calls:
    r = getattr(client, method)(path, json=payload) if payload is not None else getattr(client, method)(path)
    ctype = (r.headers.get("content-type") or "").split(";")[0].strip()
    observed.append((method, path, r.status_code, want, ctype))
check("⑨ 无凭证即可调用，且状态码符合契约",
      all(code == want and ctype == "application/json"
          for _m, _p, code, want, ctype in observed), observed)
check("⑨ 错误体统一 {detail}",
      all(isinstance((r.json() or {}).get("detail"), str)
          for r in [client.post("/items", json={}), client.get("/items", params={"limit": 0}),
                    client.delete("/items/9999")]))

# ---------------------------------------------------------------- ⑩ 不写真实库
check("⑩ 库路径就是临时覆盖", str(core.db_path()).startswith(str(TMP)), core.db_path())

# ---------------------------------------------------------------- ⑪ 库不可用 → 503（不是 500）
_old_db = os.environ.get("USER_TODO_DB")
os.environ["USER_TODO_DB"] = str(TMP)          # 指向目录：sqlite 打不开
try:
    r = client.get("/items")
    check("⑪ 库不可用 → 503", r.status_code == 503, r.status_code)
    check("⑪ 503 体也是 {detail}", isinstance((r.json() or {}).get("detail"), str), r.json())
finally:
    os.environ["USER_TODO_DB"] = _old_db or ""

# ---------------------------------------------------------------- ⑫ 参数类型与空串
check("⑫ 非整数 limit → 422", client.get("/items", params={"limit": "abc"}).status_code == 422)
check("⑫ 缺 body → 422", client.post("/items").status_code == 422)
check("⑫ PATCH status='' → 400（不许静默重开）",
      client.patch(f"/items/{ids[1]}", json={"status": ""}).status_code == 400)
check("⑫ PATCH status=null → 400（同上）",
      client.patch(f"/items/{ids[1]}", json={"status": None}).status_code == 400)

print()
print("FAILED: none" if not failures else "FAILED: " + ", ".join(failures))
sys.exit(1 if failures else 0)
