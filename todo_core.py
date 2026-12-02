"""user-todo 共享核心：schema、CRUD、校验、会话标题解析、项目标签。

两个半边共用这一份：
  · agent 半  `__init__.py`            → `from . import todo_core as core`
  · 后端半    `dashboard/plugin_api.py` → 按路径 spec_from_file_location 装载
只依赖标准库 + `hermes_constants`（公开面）。测试用环境变量 `USER_TODO_DB` 指向临时库。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

PLUGIN = "user-todo"
DB_ENV = "USER_TODO_DB"
SCHEMA_VERSION = "1"

STATUSES = ("open", "done", "archived")
PRIORITIES = ("low", "normal", "high")
KINDS = ("action", "decision")
SOURCES = ("agent", "user")

MAX_TITLE = 200
MAX_DETAIL = 2000
MAX_PROJECT = 64

_SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    title           TEXT    NOT NULL,
    detail          TEXT    NOT NULL DEFAULT '',
    status          TEXT    NOT NULL DEFAULT 'open',
    priority        TEXT    NOT NULL DEFAULT 'normal',
    kind            TEXT    NOT NULL DEFAULT 'action',
    due_at          REAL,
    source          TEXT    NOT NULL DEFAULT 'user',
    session_id      TEXT    NOT NULL DEFAULT '',
    conversation_id TEXT    NOT NULL DEFAULT '',
    project         TEXT    NOT NULL DEFAULT '',
    cwd             TEXT    NOT NULL DEFAULT '',
    created_at      REAL    NOT NULL,
    updated_at      REAL    NOT NULL,
    done_at         REAL,
    archived_at     REAL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""

# 索引单独一份：全新库建表后执行；**老库**在 ensure_db 的早退分支也要补建
# （_schema_ok 只校验列/版本，不校验索引，否则升级后新索引永远不存在）。
_INDEX_DDL = """
CREATE INDEX IF NOT EXISTS idx_items_status  ON items(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_items_session ON items(session_id);
CREATE INDEX IF NOT EXISTS idx_items_status_updated ON items(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_items_project_status ON items(project, status);
"""

_INIT_LOCK = threading.Lock()
_COLUMNS = ("id", "title", "detail", "status", "priority", "kind", "due_at", "source",
            "session_id", "conversation_id", "project", "cwd", "created_at", "updated_at",
            "done_at", "archived_at")

# 每个可加列的定义（`id` 是主键，SQLite 不能 ALTER 加主键，所以不在表里）。
# 老库缺哪列就补哪列：`_migrate()` 按这张表幂等 ALTER TABLE ADD COLUMN。
_COLUMN_DDL = {
    "title": "TEXT NOT NULL DEFAULT ''",
    "detail": "TEXT NOT NULL DEFAULT ''",
    "status": "TEXT NOT NULL DEFAULT 'open'",
    "priority": "TEXT NOT NULL DEFAULT 'normal'",
    "kind": "TEXT NOT NULL DEFAULT 'action'",
    "due_at": "REAL",
    "source": "TEXT NOT NULL DEFAULT 'user'",
    "session_id": "TEXT NOT NULL DEFAULT ''",
    "conversation_id": "TEXT NOT NULL DEFAULT ''",
    "project": "TEXT NOT NULL DEFAULT ''",
    "cwd": "TEXT NOT NULL DEFAULT ''",
    "created_at": "REAL NOT NULL DEFAULT 0",
    "updated_at": "REAL NOT NULL DEFAULT 0",
    "done_at": "REAL",
    "archived_at": "REAL",
}

# PATCH 能改的字段：代码、openapi.yaml、API.md 三处共用这一个集合。
EDITABLE = ("title", "detail", "priority", "kind", "due_at", "status")


# ---------------------------------------------------------------- 路径
def db_path() -> Path:
    """`USER_TODO_DB` 覆盖优先（测试/探针），否则 plugin-data/user-todo/todos.db。

    只算路径、**不建目录**：GET /health 这类只读探针不该有文件系统副作用。
    """
    override = (os.environ.get(DB_ENV) or "").strip()
    if override:
        return Path(override)
    from hermes_constants import get_hermes_home
    return get_hermes_home() / "plugin-data" / PLUGIN / "todos.db"


def describe_path(p: Optional[Path] = None) -> str:
    """给人看的库位置：优先相对 HERMES_HOME（不把用户主目录泄给客户端），否则只给文件名。"""
    target = Path(p or db_path())
    try:
        from hermes_constants import get_hermes_home
        return target.relative_to(get_hermes_home()).as_posix()
    except Exception:
        return target.name


def default_state_db() -> Path:
    from hermes_constants import get_hermes_home
    return get_hermes_home() / "state.db"


def session_cwd(state_db: Optional[Path] = None, session_id: str = "") -> str:
    """会话行里的 cwd（建会话时就写入，与标题无关）；读不到返回空串。

    Hermes 在创建会话时就把 ``cwd`` 落进 ``sessions`` 行
    （``persistence/sqlite/authority/_local.py::_row_cwd``），标题则是首轮之后才生成。
    判项目归属要用它，而不是进程当前的 cwd（后者可能回退到 TERMINAL_CWD 配置默认目录）。
    """
    sid = str(session_id or "").strip()
    state = Path(state_db or default_state_db())
    if not sid or not state.is_file():
        return ""
    try:
        conn = sqlite3.connect(_uri(state, True), uri=True, timeout=1.0)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error:
        return ""
    try:
        row = conn.execute("SELECT cwd FROM sessions WHERE id=?", (sid,)).fetchone()
        return str((row["cwd"] if row else "") or "").strip()
    except sqlite3.Error:
        return ""
    finally:
        conn.close()


def session_workspace(state_db: Optional[Path] = None,
                      session_id: str = "") -> Dict[str, str]:
    """会话行里的 cwd + git_repo_root（桌面/REST 用的是同一对字段）。

    老库没有 ``git_repo_root`` 列时自动退回只读 cwd；任何异常都返回空串。
    """
    sid = str(session_id or "").strip()
    state = Path(state_db or default_state_db())
    if not sid or not state.is_file():
        return {"cwd": "", "git_repo_root": ""}
    try:
        conn = sqlite3.connect(_uri(state, True), uri=True, timeout=1.0)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error:
        return {"cwd": "", "git_repo_root": ""}
    try:
        try:
            row = conn.execute(
                "SELECT cwd, git_repo_root FROM sessions WHERE id=?", (sid,)).fetchone()
        except sqlite3.OperationalError:      # 老库没有 git_repo_root 列
            row = conn.execute("SELECT cwd FROM sessions WHERE id=?", (sid,)).fetchone()
        if not row:
            return {"cwd": "", "git_repo_root": ""}
        keys = row.keys()
        return {"cwd": str(row["cwd"] or "").strip(),
                "git_repo_root": str(row["git_repo_root"] or "").strip() if "git_repo_root" in keys else ""}
    except sqlite3.Error:
        return {"cwd": "", "git_repo_root": ""}
    finally:
        conn.close()


def _uri(p: Path, readonly: bool) -> str:
    base = "file:" + str(p).replace("\\", "/")
    return base + ("?mode=ro" if readonly else "")


@contextmanager
def connect(path: Optional[Path] = None, *, readonly: bool = False):
    p = Path(path or db_path())
    if readonly:
        conn = sqlite3.connect(_uri(p, True), uri=True, timeout=5.0)
    else:
        conn = sqlite3.connect(str(p), timeout=5.0)
        # 每条写连接都要 busy_timeout；journal_mode=WAL 只在 ensure_db 里设一次 —— 它是落盘属性，
        # 而每条连接重设会在多进程同时首建库时抢独占锁（实测出现 database is locked）。
        conn.execute("PRAGMA busy_timeout=5000")
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        if not readonly:
            conn.commit()
    finally:
        conn.close()


def _enable_wal(conn: sqlite3.Connection, attempts: int = 6) -> None:
    """把库切成 WAL。多进程同时首建时该 pragma 要独占锁 —— 按退避重试，别直接抛。"""
    for i in range(attempts):
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError:
            if i == attempts - 1:
                raise
            time.sleep(0.05 * (i + 1))


def _table_columns(conn: sqlite3.Connection, table: str) -> set:
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}


def _schema_ok(p: Path) -> bool:
    """全列 + schema_version 双检：只有能直接服务的库才返回 True。

    只查部分列的话，以后加列会被判「就绪」并跳过迁移，读路径直接 500。
    """
    if not p.is_file():
        return False
    try:
        with connect(p, readonly=True) as conn:
            if not set(_COLUMNS) <= _table_columns(conn, "items"):
                return False
            row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            return row is not None and str(row["value"]) == SCHEMA_VERSION
    except sqlite3.Error:
        return False


def schema_ready(path: Optional[Path] = None) -> bool:
    return _schema_ok(Path(path or db_path()))


def _foreign_db(p: Path) -> bool:
    """已有内容但不像我们的库（没有 items/meta）→ 不往里建表。

    只在 `USER_TODO_DB` 覆盖时启用：防止一个遗留的测试变量把 items/meta 建进别的插件的库。
    """
    try:
        conn = sqlite3.connect(_uri(p, True), uri=True, timeout=1.0)
    except sqlite3.Error:
        return False
    try:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    except sqlite3.Error:
        return False
    finally:
        conn.close()
    if not names or ({"items", "meta"} & names):
        return False
    return bool(names - {"sqlite_sequence"})


def _migrate(conn: sqlite3.Connection) -> None:
    """幂等补列：SQLite 只能 ADD COLUMN，老库缺哪列就补哪列（带默认值）。

    多进程同时在迁移同一个库时，另一个赢家可能已经加过这列 —— `duplicate column name`
    视为成功（进程内 `_INIT_LOCK` 挡不住别的进程；实测 8 进程并发迁移会撞上）。
    """
    cols = _table_columns(conn, "items")
    for name, ddl in _COLUMN_DDL.items():
        if name in cols:
            continue
        try:
            conn.execute(f"ALTER TABLE items ADD COLUMN {name} {ddl}")
        except sqlite3.OperationalError as exc:
            if "duplicate column name" not in str(exc).lower():
                raise


def _stored_version(p: Path) -> str:
    """库里记的 schema_version；读不到（没表/没行/坏库）返回空串。"""
    try:
        with connect(p, readonly=True) as conn:
            row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            return str(row["value"]) if row else ""
    except sqlite3.Error:
        return ""


def _ensure_indexes(p: Path) -> None:
    """幂等补索引；失败不阻塞（索引只影响查询计划，不影响正确性）。"""
    try:
        with connect(p) as conn:
            conn.executescript(_INDEX_DDL)
    except sqlite3.Error:
        pass


def ensure_db(path: Optional[Path] = None) -> Path:
    p = Path(path or db_path())
    with _INIT_LOCK:
        if _schema_ok(p):
            _ensure_indexes(p)      # 老库升级：列/版本没变不代表索引已建
            return p
        stored = _stored_version(p) if p.is_file() else ""
        if stored.isdigit() and stored.isascii() and int(stored) > int(SCHEMA_VERSION):
            raise RuntimeError(
                f"待办库的 schema_version={stored} 比本插件（{SCHEMA_VERSION}）新，拒绝降级写入: {p}")

        if (os.environ.get(DB_ENV) or "").strip() and p.is_file() and _foreign_db(p):
            raise RuntimeError(
                f"{DB_ENV} 指向的库不属于 user-todo（缺少 items/meta 表），拒绝初始化: {p}")
        p.parent.mkdir(parents=True, exist_ok=True)
        with connect(p) as conn:
            _enable_wal(conn)
            if _table_columns(conn, "items"):
                _migrate(conn)          # 老库先补列，否则下面的 CREATE INDEX 会因缺列失败
            conn.executescript(_SCHEMA + _INDEX_DDL)
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('app', ?)", (PLUGIN,))
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', ?)",
                         (SCHEMA_VERSION,))
    return p


# ---------------------------------------------------------------- 校验
def _norm_title(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("title 必须是字符串")
    text = value.strip()
    if not text:
        raise ValueError("title 不能为空")
    if len(text) > MAX_TITLE:
        raise ValueError(f"title 超过 {MAX_TITLE} 字")
    return text


def _norm_detail(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("detail 必须是字符串")
    if len(value) > MAX_DETAIL:
        raise ValueError(f"detail 超过 {MAX_DETAIL} 字")
    return value.strip()


def _norm_project(value: Any) -> str:
    """项目标签：与 project_label 的 64 字上限一致；空串表示「无项目」。"""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("project 必须是字符串")
    return value.strip()[:MAX_PROJECT]


def _norm_choice(value: Any, allowed: Iterable[str], field: str, default: str,
                 *, strict: bool = False) -> str:
    """`strict=True` 时空串 / null 都报错 —— PATCH 传 status="" / null 不能静默把条目改回 open。"""
    if value is None:
        if strict:
            raise ValueError(f"{field} 不能为 null")
        return default
    if value == "":
        if strict:
            raise ValueError(f"{field} 不能为空")
        return default
    text = str(value).strip().lower()
    allowed = tuple(allowed)
    if text not in allowed:
        raise ValueError(f"{field} 必须是 {'/'.join(allowed)}")
    return text


def _norm_due(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("due_at 不合法")
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    try:
        return float(text)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError as exc:
        raise ValueError("due_at 需要 epoch 秒或 ISO 日期（如 2026-12-01）") from exc


def _like_escape(text: Any) -> str:
    """把 LIKE 的通配符当普通字符：\\ → \\\\，% → \\%，_ → \\_。"""
    return str(text).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# ---------------------------------------------------------------- 项目标签
def _project_hit(target_path: str) -> tuple[str, int]:
    """projects.db 最长前缀命中的 (项目名, 文件夹长度)；未命中返回 ("", -1)。"""
    try:
        from hermes_constants import get_hermes_home
        p = get_hermes_home() / "projects.db"
        if not p.is_file():
            return "", -1
        conn = sqlite3.connect(_uri(p, True), uri=True, timeout=1.0)
        try:
            rows = conn.execute(
                "SELECT p.name, f.path FROM project_folders f "
                "JOIN projects p ON p.id = f.project_id WHERE p.archived = 0"
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        return "", -1
    target = str(target_path or "").replace("\\", "/").rstrip("/").lower()
    if not target:
        return "", -1
    best, best_len = "", -1
    for name, path in rows:
        base = str(path or "").replace("\\", "/").rstrip("/").lower()
        if base and (target == base or target.startswith(base + "/")) and len(base) > best_len:
            best, best_len = str(name or ""), len(base)
    return best, best_len


def _project_from_projects_db(cwd: str) -> str:
    """只读探测 projects.db（内部 schema，防御式；失败一律返回空）。"""
    return _project_hit(cwd)[0]


def _git_root(path: str, max_up: int = 16) -> str:
    """向上找 `.git`（目录，或 worktree/submodule 的 `.git` 文件）所在的根目录。

    纯文件系统探测，不跑 git 子进程（prompt 渲染路径上不能有重 IO）。
    找不到返回空串；最多上溯 16 层，遇权限错误立即停。
    """
    try:
        p = Path(str(path or "")).expanduser()
    except Exception:
        return ""
    if not p.is_absolute():
        return ""
    for _ in range(max_up):
        try:
            if (p / ".git").exists():
                return str(p)
        except OSError:
            return ""
        parent = p.parent
        if parent == p:
            break
        p = parent
    return ""


def project_label(cwd: str, repo_root: str = "") -> str:
    """项目名：与 Hermes 桌面同一来源 —— 会话的 cwd + git_repo_root。

    1. 两个锚点分别做 projects.db 最长前缀匹配，**更长的文件夹胜出**（cwd 先试，平手保持 cwd）；
    2. 都没命中时，用 git_repo_root（桌面已探好的 `--git-common-dir` 根，能折叠 worktree）；
       没有就用 cwd 向上找 `.git` 根；
    3. 仍无则用根的目录名（不是 cwd 末段）。
    """
    cwd = str(cwd or "").strip()
    repo = str(repo_root or "").strip()
    candidates = [c for c in dict.fromkeys((cwd, repo)) if c]
    if not candidates:
        return ""
    best, best_len = "", -1
    for cand in candidates:
        name, length = _project_hit(cand)
        if length > best_len:
            best, best_len = name, length
    if best:
        return best
    root = repo or _git_root(cwd)
    if root and root != cwd:
        name = _project_from_projects_db(root)
        if name:
            return name
    base_src = root or cwd
    base = base_src.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    return base if base and len(base) <= 64 else ""


def list_project_options(path: Optional[Path] = None) -> List[str]:
    """项目下拉选项：projects.db 里未归档的项目名 + 待办里用过的项目名（并集、去重、排序）。

    只读、防御式：projects.db 读不到就只回待办里用过的；待办库未就绪就只回 projects.db 的。
    """
    names = set()
    try:
        from hermes_constants import get_hermes_home
        p = get_hermes_home() / "projects.db"
        if p.is_file():
            conn = sqlite3.connect(_uri(p, True), uri=True, timeout=1.0)
            try:
                for (name,) in conn.execute(
                        "SELECT name FROM projects WHERE archived = 0 ORDER BY name"):
                    text = str(name or "").strip()
                    if text:
                        names.add(text[:MAX_PROJECT])
            finally:
                conn.close()
    except Exception:
        pass
    try:
        target = Path(path or db_path())
        if _schema_ok(target):
            with connect(target, readonly=True) as conn:
                for (name,) in conn.execute(
                        "SELECT DISTINCT project FROM items WHERE project <> ''"):
                    text = str(name or "").strip()
                    if text:
                        names.add(text)
    except sqlite3.Error:
        pass
    return sorted(names)


# ---------------------------------------------------------------- 行 → dict
def _row(r: sqlite3.Row) -> Dict[str, Any]:
    out = {k: r[k] for k in _COLUMNS}
    out["due_at"] = r["due_at"]
    return out


# ---------------------------------------------------------------- CRUD
def add_item(title: Any, *, detail: Any = "", priority: Any = "normal", kind: Any = "action",
             due_at: Any = None, source: str = "user", session_id: str = "",
             conversation_id: str = "", cwd: str = "", project: Optional[str] = None) -> Dict[str, Any]:
    ensure_db()
    now = time.time()
    priority_norm = _norm_choice(priority, PRIORITIES, "priority", "normal")
    values = (
        _norm_title(title),
        _norm_detail(detail),
        priority_norm,
        _norm_choice(kind, KINDS, "kind", "action"),
        _norm_due(due_at),
        _norm_choice(source, SOURCES, "source", "user"),
        str(session_id or ""),
        str(conversation_id or ""),
        _norm_project(project) if project is not None else project_label(cwd),
        str(cwd or ""),
        now,
        now,
    )
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO items(title, detail, priority, kind, due_at, source, session_id, "
            "conversation_id, project, cwd, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", values)
        item_id = int(cur.lastrowid)
    return get_item(item_id) or {}


def get_item(item_id: int, path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    with connect(path) as conn:
        r = conn.execute("SELECT * FROM items WHERE id=?", (int(item_id),)).fetchone()
    return _row(r) if r else None


def update_item(item_id: int, **fields: Any) -> Optional[Dict[str, Any]]:
    allowed = set(EDITABLE)
    patch: Dict[str, Any] = {}
    if "title" in fields:
        patch["title"] = _norm_title(fields["title"])
    if "detail" in fields:
        patch["detail"] = _norm_detail(fields["detail"])
    if "priority" in fields:
        patch["priority"] = _norm_choice(fields["priority"], PRIORITIES, "priority",
                                          "normal", strict=True)
    if "kind" in fields:
        patch["kind"] = _norm_choice(fields["kind"], KINDS, "kind", "action", strict=True)
    if "due_at" in fields:
        patch["due_at"] = _norm_due(fields["due_at"])
    if "status" in fields:
        patch["status"] = _norm_choice(fields["status"], STATUSES, "status", "open",
                                          strict=True)
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"不支持的字段: {', '.join(sorted(unknown))}")
    if not patch:
        raise ValueError("没有任何可更新字段")
    ensure_db()
    now = time.time()
    sets = [f"{k}=?" for k in patch] + ["updated_at=?"]
    params: List[Any] = list(patch.values()) + [now]
    if patch.get("status") == "done":
        sets.append("done_at=?"); params.append(now); sets.append("archived_at=NULL")
    elif patch.get("status") == "archived":
        sets.append("archived_at=?"); params.append(now); sets.append("done_at=NULL")
    elif patch.get("status") == "open":
        sets.append("done_at=NULL"); sets.append("archived_at=NULL")
    params.append(int(item_id))
    with connect() as conn:
        cur = conn.execute(f"UPDATE items SET {', '.join(sets)} WHERE id=?", params)
        if cur.rowcount == 0:
            return None
    return get_item(int(item_id))


def set_status(item_id: int, status: str) -> Optional[Dict[str, Any]]:
    return update_item(item_id, status=status)


def delete_item(item_id: int) -> bool:
    ensure_db()
    with connect() as conn:
        cur = conn.execute("DELETE FROM items WHERE id=?", (int(item_id),))
        return cur.rowcount > 0


def _counts_from(rows: Iterable[Any]) -> Dict[str, int]:
    out = {"open": 0, "done": 0, "archived": 0, "total": 0}
    for status, n in rows:
        out[str(status)] = int(n)
        out["total"] += int(n)
    return out


def injection_items(*, session_id: str = "", project: str = "", max_items: int = 12,
                    scope_caps: Optional[Mapping[str, int]] = None,
                    path: Optional[Path] = None) -> Dict[str, Any]:
    """系统提示注入用：**只取当前项目的 open 条目**（`project=''` = 无项目）。

    返回 ``{"items": [...], "counts": {"project", "open"}, "truncated": bool}``。
    排序：high→normal→low，再按 created_at 升序（最久的先提醒）。
    `session_id` 保留仅为兼容旧调用，不再参与取数（跨会话只看项目）。
    """
    empty = {"items": [], "counts": {"project": 0, "open": 0},
             "truncated": False, "available": False}
    target = Path(path or db_path())
    if not _schema_ok(target):
        return empty          # 未就绪：不 ensure_db（prompt 构建期不许有副作用）
    label = str(project or "").strip()
    try:
        with connect(target, readonly=True) as conn:
            rows = conn.execute(
                "SELECT * FROM items WHERE status='open' AND project=? "
                "ORDER BY CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, "
                "created_at ASC LIMIT 1000",
                (label,)).fetchall()
            total_open = int(conn.execute(
                "SELECT COUNT(*) FROM items WHERE status='open'").fetchone()[0])
    except sqlite3.Error:
        return empty
    items = [_row(r) for r in rows]
    picked = items[:max(0, int(max_items))]
    for item in picked:
        item["_scope"] = "project"          # 渲染层统一标签（保留字段，避免下游 KeyError）
    return {"items": picked,
            "counts": {"project": len(items), "open": total_open},
            "truncated": len(items) > len(picked),
            "available": True}


def counts(path: Optional[Path] = None, project: Optional[str] = None) -> Dict[str, int]:
    """状态计数。`project=None` = 全部；`project=''` = 无项目；其它 = 精确匹配。"""
    target = Path(path or db_path())
    if not _schema_ok(target):
        return {"open": 0, "done": 0, "archived": 0, "total": 0}
    clause, params = "", []
    if project is not None:
        clause = " WHERE project=?"
        params = [str(project)]
    with connect(path, readonly=True) as conn:
        return _counts_from(conn.execute(
            f"SELECT status, COUNT(*) FROM items{clause} GROUP BY status", params))


_ORDER = {
    "open": ("CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, "
             "COALESCE(due_at, 9e18), created_at DESC"),
    "done": "updated_at DESC",
    "archived": "updated_at DESC",
}


def list_items(*, status: str = "open", project: Optional[str] = None, q: Optional[str] = None,
               limit: int = 200, offset: int = 0, path: Optional[Path] = None) -> Dict[str, Any]:
    status = _norm_choice(status, STATUSES + ("all",), "status", "open")
    limit = max(1, min(int(limit), 500))
    offset = max(0, int(offset))
    target = Path(path or db_path())
    if not _schema_ok(target):
        ensure_db(path)
    where, params = [], []
    if status != "all":
        where.append("status=?")
        params.append(status)
    if project is not None:          # None=全部；''=无项目；其它=精确匹配
        where.append("project=?")
        params.append(str(project))
    if q:
        # LIKE 的 % / _ 是通配符：搜「50%」时必须转义，否则等于搜全部
        where.append("(title LIKE ? ESCAPE '\\' OR detail LIKE ? ESCAPE '\\')")
        needle = "%" + _like_escape(q) + "%"
        params += [needle, needle]
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    order = _ORDER.get(status, "updated_at DESC")
    with connect(path, readonly=True) as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM items {clause}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM items {clause} ORDER BY {order} LIMIT ? OFFSET ?",
            params + [limit, offset]).fetchall()
        counts_rows = list(conn.execute("SELECT status, COUNT(*) FROM items GROUP BY status"))
    items = []
    for r in rows:
        item = _row(r)
        detail = str(item.pop("detail", "") or "")
        item["detail_excerpt"] = detail[:200]
        item["detail_len"] = len(detail)
        items.append(item)
    return {"items": items, "counts": _counts_from(counts_rows), "total": int(total)}


# ---------------------------------------------------------------- 会话标题
_TITLE_COLUMNS = ("id", "title", "parent_session_id")


def _rows_by(conn: sqlite3.Connection, column: str, values: List[str],
             *, with_meta: bool = True) -> Dict[str, Dict[str, Any]]:
    """{id: {"title", "parent", "source", "started"}}；column 只接受白名单里的两个字面量。

    批量语义：单批 ≤400 个占位符、一次 IN 查询，**绝不 per-row 往返**。
    `with_meta=False` 用于很老的 state.db（没有 source / started_at 列）。
    """
    if column not in ("id", "parent_session_id"):
        raise ValueError(f"unsupported column: {column!r}")
    out: Dict[str, Dict[str, Any]] = {}
    vals = [str(v) for v in values if v]
    extra = ", source, started_at" if with_meta else ""
    order = " ORDER BY started_at DESC" if with_meta else ""
    for i in range(0, len(vals), 400):
        chunk = vals[i:i + 400]
        marks = ",".join("?" * len(chunk))
        for r in conn.execute(
                f"SELECT id, title, parent_session_id{extra} FROM sessions "
                f"WHERE {column} IN ({marks}){order}", chunk):
            out[str(r["id"])] = {
                "title": str(r["title"] or "").strip(),
                "parent": str(r["parent_session_id"] or ""),
                "source": str(r["source"] or "") if with_meta else "",
                "started": float(r["started_at"] or 0) if with_meta else 0.0,
            }
    return out


_EXCERPT_CHARS = 60
_EXCERPT_SOURCE_CHARS = 4000     # SQL 侧限长：别把整段正文（可能是 base64）拉进内存
_INJECTION_PREFIXES = ("[CONTEXT COMPACTION", "[Continuing toward", "[IMPORTANT:", "[SYSTEM", "[REMINDER")


def _excerpt_from_content(raw: Any) -> str:
    """把一条消息 content 变成一行摘要。

    · Hermes 的多模态消息存成 `\x00json:[{"type":"text",...}]` —— 解出 text 部分；
    · 压缩摘要 / auto-continue / 系统注入这类「伪装成 user 的行」直接丢掉（不是人写的）。
    """
    text = str(raw or "")
    if text.startswith("\x00json:"):
        try:
            payload = json.loads(text[6:])
        except Exception:
            return ""
        parts: List[str] = []
        if isinstance(payload, list):
            for part in payload:
                if isinstance(part, dict) and part.get("type") == "text" and part.get("text"):
                    parts.append(str(part["text"]))
        elif isinstance(payload, dict) and payload.get("text"):
            parts.append(str(payload["text"]))
        text = " ".join(parts)
    text = " ".join(text.split())
    if not text or text.startswith(_INJECTION_PREFIXES):
        return ""
    return text[:_EXCERPT_CHARS] + ("…" if len(text) > _EXCERPT_CHARS else "")


def _first_user_excerpts(conn: sqlite3.Connection, ids: List[str]) -> Dict[str, str]:
    """{session_id: 首条用户消息摘录} —— 给没有标题的会话（oneshot 等）一个能定位的标签。

    只读；排除 Hermes 自己写的「user 角色」行（压缩摘要 / inactive / 注入前缀）。
    表不存在 / 查询失败一律返回 {}（标题空着，不影响清单本体）。
    """
    out: Dict[str, str] = {}
    vals = [str(i) for i in ids if i]
    if not vals:
        return out
    cols = _table_columns(conn, "messages")
    if not {"session_id", "role", "content"} <= cols:
        return out
    where = ["role='user'", "content<>''"]
    if "active" in cols:
        where.append("COALESCE(active, 1) = 1")
    if "_compressed_summary" in cols:
        where.append("COALESCE(_compressed_summary, 0) = 0")
    clause = " AND ".join(where)
    # 逐会话取前 10 条候选：SQL 层过滤不掉的注入前缀行（如 "[CONTEXT COMPACTION"）要在 Python 里跳过，
    # 所以不能只取 MIN(id) 一条。未解析到的会话通常是个位数，200 条上限下这点查询可忽略。
    for sid in vals:
        try:
            rows = conn.execute(
                f"SELECT substr(content, 1, {_EXCERPT_SOURCE_CHARS}) AS content FROM messages "
                f"WHERE session_id=? AND {clause} ORDER BY id LIMIT 10", (sid,)).fetchall()
        except sqlite3.Error:
            return {}
        for r in rows:
            text = _excerpt_from_content(r["content"])
            if text:
                out[sid] = text
                break
    return out


def session_titles(state_db: Optional[Path] = None, ids: Iterable[str] = (),
                   *, max_down: int = 10, max_up: int = 4) -> Dict[str, Dict[str, str]]:
    """{session_id: {"title": ..., "via": "self"|"child"|"parent"|"excerpt"}}；解析不到的不出现在结果里。

    顺序固定：self → 向下（压缩产生的新会话）→ 向上（子代理会话）→ 首条用户消息摘录（oneshot 等没标题的）。
    每层一条 `IN (...)`：200 行列表量级 ~2ms。只读，任何异常都只降级为 {}。
    """
    state = Path(state_db or default_state_db())
    wanted = [str(i) for i in dict.fromkeys(ids) if str(i or "").strip()]
    if not wanted or not state.is_file():
        return {}
    try:
        conn = sqlite3.connect(_uri(state, True), uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error:
        return {}
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(sessions)")}
        if not set(_TITLE_COLUMNS) <= cols:
            return {}
        with_meta = {"source", "started_at"} <= cols   # 老库没有这两列时退化为基本查询
        out: Dict[str, Dict[str, str]] = {}
        known = _rows_by(conn, "id", wanted, with_meta=with_meta)
        for sid in wanted:
            title = (known.get(sid) or {}).get("title", "")
            if title:
                out[sid] = {"title": title, "via": "self"}

        # ① 向下：压缩 = 父会话 title 被清空、子会话继承标题
        #    origin 把每一代子孙映射回「最初那个 session_id」；只沿我们自己的链下探。
        #    **排除 source='subagent'**：委派子会话也挂 parent_session_id，还自带
        #    「Subagent: <goal>」标题；不排除就会把子代理标题当成本会话标题。
        #    同一父下有多条带标题的续写时，取 started_at 最新的那条（压缩链的尖端）。
        origin = {sid: sid for sid in wanted if sid not in out}
        seen = set(origin)
        frontier: List[str] = list(origin)
        best: Dict[str, tuple] = {}
        for _ in range(max_down):
            if not frontier:
                break
            kids = _rows_by(conn, "parent_session_id", frontier[:500], with_meta=with_meta)
            next_frontier: List[str] = []
            for cid, info in kids.items():
                if cid in seen:
                    continue
                seen.add(cid)
                src = origin.get(info["parent"], "")
                if not src or info.get("source") == "subagent":
                    continue
                if info["title"]:
                    prev = best.get(src)
                    if prev is None or info.get("started", 0) >= prev[0]:
                        best[src] = (info.get("started", 0), info["title"])
                origin[cid] = src
                next_frontier.append(cid)
            frontier = next_frontier
        for src, (_started, title) in best.items():
            out.setdefault(src, {"title": title, "via": "child"})

        # ② 向上：子代理会话没有自己的标题 → 取最近祖先（≤4 层，每层一条 IN）
        node_of = {sid: (known.get(sid) or {}).get("parent", "")
                   for sid in wanted if sid not in out}
        for _ in range(max_up):
            active = {sid: node for sid, node in node_of.items() if node}
            if not active:
                break
            known.update(_rows_by(conn, "id", sorted(set(active.values())), with_meta=with_meta))
            next_node_of: Dict[str, str] = {}
            for sid, node in active.items():
                title = (known.get(node) or {}).get("title", "")
                if title:
                    out[sid] = {"title": title, "via": "parent"}
                else:
                    parent = (known.get(node) or {}).get("parent", "")
                    if parent:
                        next_node_of[sid] = parent
            node_of = next_node_of

        # ③ 兜底：还没有标题的（典型是 oneshot / 未生成标题的会话）用「首条用户消息」当定位标签。
        #    Hermes 对 oneshot 会话不写 title（sessions.title 为 NULL），只靠 id 前 8 位没法定位。
        unresolved = [sid for sid in wanted if sid not in out]
        if unresolved:
            try:
                excerpts = _first_user_excerpts(conn, unresolved)
            except Exception:
                excerpts = {}          # 摘录只是兜底：它坏了不能连坐已经解析好的标题
            for sid, text in excerpts.items():
                out[sid] = {"title": text, "via": "excerpt"}
        return out
    except Exception:
        return {}
    finally:
        conn.close()


def decorate(items: List[Dict[str, Any]], state_db: Optional[Path] = None) -> List[Dict[str, Any]]:
    """就地补 session_title / session_title_via。"""
    titles = session_titles(state_db, [str(i.get("session_id") or "") for i in items])
    for row in items:
        info = titles.get(str(row.get("session_id") or "")) or {}
        row["session_title"] = info.get("title", "")
        row["session_title_via"] = info.get("via", "")
    return items
