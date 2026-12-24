"""user-todo 核心单测。运行：
   "$VENV" tests/test_todo_core.py     # 末行应为 FAILED: none
"""
import importlib.util
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="user-todo-core-"))
os.environ["USER_TODO_DB"] = str(TMP / "todos.db")     # 必须早于装载（db_path 每次读 env，但保险）

spec = importlib.util.spec_from_file_location("todo_core", ROOT / "todo_core.py")
core = importlib.util.module_from_spec(spec)
sys.modules["todo_core"] = core
spec.loader.exec_module(core)

failures = []


def check(name, cond, detail: object = ""):
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")
    if not cond:
        failures.append(name)


# ① schema / 幂等
core.ensure_db()
core.ensure_db()
with core.connect(core.db_path()) as conn:
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
check("① items+meta 建好", {"items", "meta"} <= tables)
check("① schema_ready", core.schema_ready() is True)

# ② add / 校验
a = core.add_item("等你确认发布分支", detail="dev 已 squash，等你点头再推 main",
                  priority="high", kind="decision", session_id="s1",
                  conversation_id="c1", cwd="/repo/hermes_plugins")
check("② id 回填", isinstance(a.get("id"), int) and a["id"] > 0)
check("② 默认 status=open", a["status"] == "open")
check("② project 由 cwd 推出", a["project"] == "hermes_plugins", a.get("project"))
check("② source 默认 user", a["source"] == "user")
for bad in ("", "   ", None):
    try:
        core.add_item(bad); check(f"② 空 title 被拒 {bad!r}", False)
    except ValueError:
        check(f"② 空 title 被拒 {bad!r}", True)
try:
    core.add_item("x" * 201); check("② 超长 title 被拒", False)
except ValueError:
    check("② 超长 title 被拒", True)
try:
    core.add_item("x", priority="urgent"); check("② 非法 priority 被拒", False)
except ValueError:
    check("② 非法 priority 被拒", True)

# ③ list / 排序 / 过滤
b = core.add_item("补一份 CHANGELOG", priority="low", project="hermes_plugins")
c = core.add_item("给我一份生产库只读账号", priority="high", project="zhongzi")
rows = core.list_items(status="open")["items"]
check("③ open 三条", len(rows) == 3, [r["id"] for r in rows])
check("③ high 排前", [r["priority"] for r in rows[:2]] == ["high", "high"], [r["priority"] for r in rows])
check("③ project 过滤", len(core.list_items(project="zhongzi")["items"]) == 1)
core.update_item(b["id"], detail="Keep a Changelog 格式")
check("③ 关键词过滤", len(core.list_items(q="Changelog")["items"]) == 1)
check("③ counts 正确", core.counts() == {"open": 3, "done": 0, "archived": 0, "total": 3},
      core.counts())

# ④ 状态机
core.set_status(a["id"], "done")
done = core.get_item(a["id"])
check("④ done 有 done_at", done["status"] == "done" and done["done_at"])
core.set_status(a["id"], "archived")
arch = core.get_item(a["id"])
check("④ archived 清 done_at", arch["status"] == "archived" and arch["archived_at"] and not arch["done_at"])
core.set_status(a["id"], "open")
re_open = core.get_item(a["id"])
check("④ reopen 清两时间戳", re_open["status"] == "open" and not re_open["done_at"] and not re_open["archived_at"])
check("④ unknown id 返回 None", core.update_item(9999, title="x") is None)

# ⑤ due_at 解析
n = core.add_item("交季度报告", due_at="2026-12-01")
check("⑤ ISO 日期可解析", isinstance(n["due_at"], float) and n["due_at"] > 1_700_000_000)
try:
    core.add_item("坏日期", due_at="not-a-date"); check("⑤ 坏日期被拒", False)
except ValueError:
    check("⑤ 坏日期被拒", True)

# ⑥ 删除
check("⑥ delete 命中", core.delete_item(n["id"]) is True)
check("⑥ delete 不存在", core.delete_item(n["id"]) is False)

# ⑦ 会话标题：self / 压缩子会话 / 子代理父会话 / 未知
state = TMP / "state.db"
conn = sqlite3.connect(str(state))
conn.executescript("""
CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, parent_session_id TEXT);
INSERT INTO sessions VALUES ('s1', '重写 README', NULL);
INSERT INTO sessions VALUES ('s2', NULL, NULL);
INSERT INTO sessions VALUES ('s2-child', '压缩后才有的标题', 's2');
INSERT INTO sessions VALUES ('sub-1', NULL, 's1');
INSERT INTO sessions VALUES ('s5', NULL, NULL);
""")
conn.commit(); conn.close()
titles = core.session_titles(state, ["s1", "s2", "sub-1", "s5", "missing"])
check("⑦ self", titles["s1"] == {"title": "重写 README", "via": "self"}, titles.get("s1"))
check("⑦ 压缩向下", titles["s2"] == {"title": "压缩后才有的标题", "via": "child"}, titles.get("s2"))
check("⑦ 子代理向上", titles["sub-1"] == {"title": "重写 README", "via": "parent"}, titles.get("sub-1"))
check("⑦ 解析不到就不出现", "s5" not in titles and "missing" not in titles, list(titles))

items = [{"session_id": "s1"}, {"session_id": "zzz"}]
core.decorate(items, state)
check("⑦ decorate 补标题", items[0]["session_title"] == "重写 README" and items[1]["session_title"] == "")

# ⑧ 坏 state.db 不炸：① 有库但没有 sessions 表 ② 根本不是 SQLite 文件
bad = TMP / "bad.db"
_c = sqlite3.connect(str(bad)); _c.executescript("CREATE TABLE other(x)"); _c.commit(); _c.close()
check("⑧ 少了 sessions 表 → {}", core.session_titles(bad, ["s1"]) == {})
raw = TMP / "raw.db"
raw.write_bytes(b"this is not a sqlite database")
check("⑧ 非 SQLite 文件 → {}", core.session_titles(raw, ["s1"]) == {})

# ⑨ schema 迁移：老库只建了 id+title，ensure_db 要把缺列补齐并能读
old_db = TMP / "old.db"
_c = sqlite3.connect(str(old_db))
_c.executescript("CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL);"
                 "INSERT INTO items(title) VALUES ('老行');")
_c.commit(); _c.close()
check("⑨ 老库未就绪", core.schema_ready(old_db) is False)
core.ensure_db(old_db)
check("⑨ 迁移后就绪", core.schema_ready(old_db) is True)
with core.connect(old_db, readonly=True) as _conn:
    _cols = {r["name"] for r in _conn.execute("PRAGMA table_info(items)")}
check("⑨ 缺列已补齐", set(core._COLUMNS) <= _cols, sorted(set(core._COLUMNS) - _cols))
check("⑨ 老行可读", (core.get_item(1, old_db) or {}).get("title") == "老行")

# ⑩ 外来库护栏：USER_TODO_DB 覆盖时，不往别人的库里建表
foreign = TMP / "foreign.db"
_c = sqlite3.connect(str(foreign)); _c.executescript("CREATE TABLE other(x)"); _c.commit(); _c.close()
try:
    core.ensure_db(foreign)
    check("⑩ 外来库被拒", False)
except RuntimeError:
    check("⑩ 外来库被拒", True)

# ⑪ 会话标题：委派子会话（source=subagent）不能被当成压缩续写
state2 = TMP / "state2.db"
_c = sqlite3.connect(str(state2))
_c.executescript("""
CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, parent_session_id TEXT,
                       source TEXT, started_at REAL);
INSERT INTO sessions VALUES ('p', NULL, NULL, 'cli', 10);
INSERT INTO sessions VALUES ('p-sub', 'Subagent: 调研方案', 'p', 'subagent', 20);
INSERT INTO sessions VALUES ('p-cont', '压缩续写标题', 'p', 'cli', 30);
INSERT INTO sessions VALUES ('p-cont2', '更新一代标题', 'p-cont', 'cli', 40);
INSERT INTO sessions VALUES ('q', NULL, NULL, 'cli', 10);
INSERT INTO sessions VALUES ('q-sub', 'Subagent: 别的活', 'q', 'subagent', 20);
""")
_c.commit(); _c.close()
t2 = core.session_titles(state2, ["p", "q"])
check("⑪ 跳过 subagent 子会话，取最新续写",
      t2.get("p") == {"title": "更新一代标题", "via": "child"}, t2.get("p"))
check("⑪ 只有 subagent 子会话时不编标题", "q" not in t2, list(t2))

# ⑫ PATCH 的空串不再被当成默认值（不能静默把已完成的条目改回 open）
done_id = core.add_item("已完成的条目")["id"]
core.set_status(done_id, "done")
try:
    core.update_item(done_id, status="")
    check("⑫ status='' 被拒", False)
except ValueError:
    check("⑫ status='' 被拒", True)
check("⑫ 状态没被改回 open", (core.get_item(done_id) or {}).get("status") == "done")

# ⑬ LIKE 通配符转义：搜 "%" 不能等于搜全部
core.add_item("进度 50% 的那条")
core.add_item("普通条目甲")
core.add_item("普通条目乙")
hits = core.list_items(q="50%")["items"]
check("⑬ 含 % 的搜索只命中一条", len(hits) == 1 and "50%" in hits[0]["title"],
      [h["title"] for h in hits])

# ⑭ 没有标题的会话（oneshot）：回退到「首条用户消息摘录」，仍然能定位
state3 = TMP / "state3.db"
_c = sqlite3.connect(str(state3))
_c.executescript("""
CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, parent_session_id TEXT,
                       source TEXT, started_at REAL);
CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT);
INSERT INTO sessions VALUES ('one', NULL, NULL, 'oneshot', 10);
INSERT INTO sessions VALUES ('empty', NULL, NULL, 'oneshot', 20);
INSERT INTO messages (session_id, role, content) VALUES ('one', 'user', '帮我确认一下发布分支能否合并');
INSERT INTO messages (session_id, role, content) VALUES ('one', 'assistant', '好的');
INSERT INTO messages (session_id, role, content) VALUES ('one', 'user', '第二条不该被取到');
""")
_c.commit(); _c.close()
t3 = core.session_titles(state3, ["one", "empty"])
check("⑭ 无标题会话回退到首条用户消息",
      t3.get("one") == {"title": "帮我确认一下发布分支能否合并", "via": "excerpt"}, t3.get("one"))
check("⑭ 一条消息都没有就不编", "empty" not in t3, list(t3))

# ⑮ messages 表不存在也不能炸（很老的 state.db）
state4 = TMP / "state4.db"
_c = sqlite3.connect(str(state4))
_c.executescript("CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, parent_session_id TEXT);"
                 "INSERT INTO sessions VALUES ('x', NULL, NULL);")
_c.commit(); _c.close()
check("⑮ 缺 messages 表 → 返回空而不是异常", core.session_titles(state4, ["x"]) == {})

# ⑯ schema_version：缺版本要迁移补章；版本比代码新要拒绝（不许静默降级）
no_ver = TMP / "nover.db"
_c = sqlite3.connect(str(no_ver))
_c.executescript(core._SCHEMA)
_c.execute("DELETE FROM meta WHERE key='schema_version'")
_c.commit(); _c.close()
check("⑯ 列齐但缺版本 → 未就绪", core.schema_ready(no_ver) is False)
core.ensure_db(no_ver)
check("⑯ 迁移后补上版本", core.schema_ready(no_ver) is True)

newer = TMP / "newer.db"
_c = sqlite3.connect(str(newer))
_c.executescript(core._SCHEMA)
_c.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', '2')")
_c.commit(); _c.close()
try:
    core.ensure_db(newer)
    check("⑯ 库版本比代码新 → 拒绝降级", False)
except RuntimeError:
    check("⑯ 库版本比代码新 → 拒绝降级", True)
with core.connect(newer, readonly=True) as _conn:
    _v = _conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]
check("⑯ 版本戳没被盖回旧值", str(_v) == "2", _v)

# ⑰ 摘录只取「首条用户消息」：assistant 行、压缩摘要、inactive 行都要跳过
state5 = TMP / "state5.db"
_c = sqlite3.connect(str(state5))
_c.executescript("""
CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, parent_session_id TEXT,
                       source TEXT, started_at REAL);
CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT,
                       content TEXT, active INTEGER DEFAULT 1, _compressed_summary INTEGER DEFAULT 0);
INSERT INTO sessions VALUES ('m', NULL, NULL, 'oneshot', 10);
INSERT INTO messages (session_id, role, content) VALUES ('m', 'assistant', '助手先说话');
INSERT INTO messages (session_id, role, content) VALUES ('m', 'user', '[CONTEXT COMPACTION — REFERENCE ONLY] 摘要');
INSERT INTO messages (session_id, role, content) VALUES ('m', 'user', '被压缩掉的旧用户行');
UPDATE messages SET _compressed_summary=1 WHERE content='被压缩掉的旧用户行';
INSERT INTO messages (session_id, role, content) VALUES ('m', 'user', '这条也是旧的');
UPDATE messages SET active=0 WHERE content='这条也是旧的';
INSERT INTO messages (session_id, role, content) VALUES ('m', 'user', '真正要显示的那句');
""")
_c.commit(); _c.close()
t5 = core.session_titles(state5, ["m"])
check("⑰ 跳过 assistant/压缩摘要/inactive，取真正首条用户消息",
      t5.get("m") == {"title": "真正要显示的那句", "via": "excerpt"}, t5.get("m"))

# ⑱ session_cwd：按会话读 cwd（建会话时就写好，与标题无关）
st = TMP / "state_cwd.db"
_c = sqlite3.connect(str(st))
_c.executescript("CREATE TABLE sessions (id TEXT PRIMARY KEY, cwd TEXT, title TEXT);")
_c.execute("INSERT INTO sessions VALUES ('s1','/repo/hermes_plugins',NULL)")
_c.execute("INSERT INTO sessions VALUES ('s2','', 'has title')")
_c.commit(); _c.close()
check("⑱ 读到会话 cwd", core.session_cwd(st, "s1") == "/repo/hermes_plugins")
check("⑱ 空 cwd 原样返回空", core.session_cwd(st, "s2") == "")
check("⑱ 会话不存在 → 空", core.session_cwd(st, "nope") == "")
check("⑱ state.db 不存在 → 空", core.session_cwd(TMP / "no-such.db", "s1") == "")

# ⑱b session_workspace：cwd + git_repo_root（桌面用同一对字段）
ws = core.session_workspace(st, "s1")
check("⑱b 老库无 git_repo_root 列也能读", ws == {"cwd": "/repo/hermes_plugins", "git_repo_root": ""}, ws)
st2 = TMP / "state_git.db"
_c2 = sqlite3.connect(str(st2))
_c2.executescript("CREATE TABLE sessions (id TEXT PRIMARY KEY, cwd TEXT, git_repo_root TEXT);")
_c2.execute("INSERT INTO sessions VALUES ('g1','D:/repo/proj/src','D:/repo/proj')")
_c2.commit(); _c2.close()
ws2 = core.session_workspace(st2, "g1")
check("⑱b 读到 cwd 与 git_repo_root", ws2 == {"cwd": "D:/repo/proj/src", "git_repo_root": "D:/repo/proj"}, ws2)
check("⑱b 会话不存在 → 全空", core.session_workspace(st2, "nope") == {"cwd": "", "git_repo_root": ""})

# ⑱c project_label 接受 repo_root（即使 cwd 自己没有 .git）
plain_repo = TMP / "repo_from_root"
(plain_repo / "sub").mkdir(parents=True)
check("⑱c repo_root 作为第二锚点", core.project_label(str(plain_repo / "sub"), str(plain_repo)) == "repo_from_root",
      core.project_label(str(plain_repo / "sub"), str(plain_repo)))


def _use_db(path):
    """临时把默认库指到 path（add_item/injection_items 都读 env）。"""
    saved = os.environ.get("USER_TODO_DB")
    os.environ["USER_TODO_DB"] = str(path)
    return saved


def _restore_db(saved):
    if saved is None:
        os.environ.pop("USER_TODO_DB", None)
    else:
        os.environ["USER_TODO_DB"] = saved


# ⑲ 分桶：本会话 → 本项目 → 无项目；其他项目排除
inj_db = TMP / "inj.db"
saved = _use_db(inj_db)
try:
    core.ensure_db()
    core.add_item("会话内低优", priority="low", kind="decision", source="agent",
                  session_id="S1", conversation_id="S1", project="projA", cwd="/a")
    core.add_item("项目内高优", priority="high", kind="action", source="agent",
                  session_id="S0", conversation_id="S0", project="projA", cwd="/a")
    core.add_item("用户自建", priority="normal", kind="action", source="user")
    core.add_item("别的项目", priority="high", kind="action", source="agent",
                  session_id="S9", conversation_id="S9", project="projB", cwd="/b")
    data = core.injection_items(session_id="S1", project="projA", path=inj_db)
finally:
    _restore_db(saved)
titles = [it["title"] for it in data["items"]]
check("⑲ 只注入本项目，且高优在前", titles == ["项目内高优", "会话内低优"], titles)
check("⑲ 无项目/别的项目都不注入", "用户自建" not in titles and "别的项目" not in titles, titles)
check("⑲ counts 只统计本项目", data["counts"] == {"project": 2, "open": 4}, data["counts"])
check("⑲ 同项目跨会话也注入", "会话内低优" in titles, titles)

# ⑳ 上限：只按 max_items 截断（不再分桶配额）
cap_db = TMP / "cap.db"
saved = _use_db(cap_db)
try:
    core.ensure_db()
    for i in range(15):
        core.add_item(f"P{i}", source="agent", session_id="X", conversation_id="X",
                      project="projA", cwd="/a")
    for i in range(6):
        core.add_item(f"U{i}", source="user")
    d2 = core.injection_items(session_id="S1", project="projA", path=cap_db)
finally:
    _restore_db(saved)
check("⑳ 全部是 projA（无项目不混入）",
      all(it["project"] == "projA" for it in d2["items"]), [it["title"] for it in d2["items"]])
check("⑳ 截断到 12 条", len(d2["items"]) == 12, len(d2["items"]))
check("⑳ truncated=True", d2["truncated"] is True)
check("⑳ counts.project=15", d2["counts"]["project"] == 15, d2["counts"])

# ㉑ label 为空 → 只取无项目条目
d3 = core.injection_items(session_id="S1", project="", path=inj_db)
t3 = [it["title"] for it in d3["items"]]
check("㉑ label 空时只取无项目", t3 == ["用户自建"], t3)

# ㉒ 库未就绪 → 空结果，且不产生副作用
missing = TMP / "not-ready.db"
d4 = core.injection_items(session_id="S1", project="projA", path=missing)
check("㉒ 未就绪返回空", d4["items"] == [] and d4["counts"]["open"] == 0)
check("㉒ 不建库（文件仍不存在）", not missing.exists())

# ㉓ 项目字段：显式传入去空格并按 64 截断；非字符串报错；下拉选项并集有序
p1 = core.add_item("显式项目", project="  研发中台  ")
check("㉓ 显式 project 去空格", p1["project"] == "研发中台", p1["project"])
p2 = core.add_item("超长项目", project="P" * 80)
check("㉓ project 截到 64", p2["project"] == "P" * 64, len(p2["project"]))
try:
    core.add_item("坏项目", project=123)
    raised = False
except ValueError:
    raised = True
check("㉓ 非字符串 project → ValueError", raised)

opts = core.list_project_options()
check("㉓ 下拉选项含显式项目", "研发中台" in opts, opts[:6])
check("㉓ 下拉选项去重且有序", opts == sorted(set(opts)), opts[:6])

# ㉔ project 推导：cwd 是子目录时按 .git 根兜底（不跑 git 子进程）
gitdir = TMP / "git_proj"
(gitdir / ".git").mkdir(parents=True, exist_ok=True)
deep = gitdir / "src" / "deep"
deep.mkdir(parents=True, exist_ok=True)
check("㉔ 子目录按 .git 根目录名归项目", core.project_label(str(deep)) == "git_proj",
      core.project_label(str(deep)))

wt = TMP / "worktree_proj"
wt.mkdir()
(wt / ".git").write_text("gitdir: /elsewhere/.git/worktrees/x", encoding="utf-8")
(wt / "a").mkdir()
check("㉔ .git 文件（worktree/submodule）也识别", core.project_label(str(wt / "a")) == "worktree_proj",
      core.project_label(str(wt / "a")))

plain = TMP / "plain_parent" / "plain_sub"
plain.mkdir(parents=True)
check("㉔ 非 git 子目录仍按 cwd 末段", core.project_label(str(plain)) == "plain_sub",
      core.project_label(str(plain)))
check("㉔ 空 cwd 返回空", core.project_label("") == "")

# ㉖ 老库升级：_schema_ok 为真时也要补建索引（否则老用户永远没有新索引）
idx_db = TMP / "idx_upgrade.db"
core.ensure_db(idx_db)
_ci = sqlite3.connect(str(idx_db))
for _name in ("idx_items_status", "idx_items_session", "idx_items_status_updated",
              "idx_items_project_status"):
    _ci.execute(f"DROP INDEX IF EXISTS {_name}")
_ci.commit(); _ci.close()
core.ensure_db(idx_db)
_ci = sqlite3.connect(str(idx_db))
_idx_names = {row[1] for row in _ci.execute("PRAGMA index_list(items)")}
_ci.close()
check("㉖ 老库升级补建新索引",
      {"idx_items_status_updated", "idx_items_project_status"} <= _idx_names, _idx_names)

# ㉕ 开发期 oracle：官方 hermes_cli.projects_db.project_for_path 与 _project_hit 对账
#    插件运行时不 import 它（不在 Public plugin API 里）；这里用动态 import，
#    只为了让「上游改了匹配语义」在升级跑测试时先红，而不是等线上标签错。
import importlib
_projects_db = importlib.import_module("hermes_cli.projects_db")
fix = TMP / "projfix"
fix.mkdir(exist_ok=True)
fix_db = fix / "projects.db"
_cf = sqlite3.connect(str(fix_db))
_cf.row_factory = sqlite3.Row
_cf.executescript("""
CREATE TABLE projects (id TEXT PRIMARY KEY, slug TEXT, name TEXT, description TEXT,
  icon TEXT, color TEXT, board_slug TEXT, primary_path TEXT, created_at REAL, archived INTEGER DEFAULT 0);
CREATE TABLE project_folders (project_id TEXT, path TEXT, label TEXT, is_primary INTEGER, added_at REAL);
CREATE TABLE project_agents (project_id TEXT, profile TEXT, added_at INTEGER, PRIMARY KEY (project_id, profile));
""")
PROJ_A = "D:/work/a".replace("/", os.sep)
PROJ_B = "D:/work/a/nested".replace("/", os.sep)
PROJ_OLD = "D:/work/a/old".replace("/", os.sep)
_cf.execute("INSERT INTO projects(id,slug,name,primary_path,archived) VALUES(?,?,?,?,?)",
            ('p1', 'a', 'ProjA', PROJ_A, 0))
_cf.execute("INSERT INTO projects(id,slug,name,primary_path,archived) VALUES(?,?,?,?,?)",
            ('p2', 'b', 'ProjB', PROJ_B, 0))
_cf.execute("INSERT INTO projects(id,slug,name,primary_path,archived) VALUES(?,?,?,?,?)",
            ('p3', 'c', 'Archived', PROJ_OLD, 1))
_cf.execute("INSERT INTO project_folders VALUES(?,?,?,?,?)", ('p1', PROJ_A, None, 1, 0))
_cf.execute("INSERT INTO project_folders VALUES(?,?,?,?,?)", ('p2', PROJ_B, None, 1, 0))
_cf.execute("INSERT INTO project_folders VALUES(?,?,?,?,?)", ('p3', PROJ_OLD, None, 1, 0))
for _pid in ('p1', 'p2', 'p3'):
    _cf.execute("INSERT INTO project_agents VALUES(?,?,?)", (_pid, 'default', 0))
_cf.commit()
import hermes_constants as _hc
_saved_get_home = _hc.get_hermes_home
_hc.get_hermes_home = lambda: fix
try:
    for _path in ("D:/work/a", "D:/work/a/src", "D:/work/a/nested", "D:/work/a/nested/deep",
                  "D:/work/a/old", "D:/work/other"):
        _mine, _ = core._project_hit(_path)
        _official = _projects_db.project_for_path(_cf, _path)
        _want = _official.name if _official else ""
        check(f"㉕ 与官方一致 {_path}", _mine == _want, (_mine, _want))
finally:
    _hc.get_hermes_home = _saved_get_home
    _cf.close()

print()
print("FAILED: none" if not failures else "FAILED: " + ", ".join(failures))
sys.exit(1 if failures else 0)
