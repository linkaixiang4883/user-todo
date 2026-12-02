"""user-todo 后端半：/api/plugins/user-todo/*（读 + 写，SQLite WAL 与 agent 半共存）。

被 web server 用 spec_from_file_location 当**独立模块**装载 → 不能相对导入，
共享核心必须按路径加载。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, HTTPException, Query

_ROOT = Path(__file__).resolve().parent.parent


def _load_core() -> Any:
    path = _ROOT / "todo_core.py"
    name = "user_todo_core"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


core = _load_core()
router = APIRouter()


def _ready() -> None:
    """首次请求时建库（幂等）。失败 → 503，不 500。"""
    try:
        core.ensure_db()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"待办库不可用: {exc}") from exc


def _with_titles(items):
    return core.decorate(items, core.default_state_db())


@router.get("/health")
def health() -> Dict[str, Any]:
    # 只回相对 HERMES_HOME 的路径：绝对路径会带出用户名 / HOME 布局，对探针没有价值。
    db = core.db_path()
    return {"ok": True, "db": core.describe_path(db), "initialized": core.schema_ready(db),
            "counts": core.counts()}


@router.get("/counts")
def get_counts() -> Dict[str, Any]:
    _ready()
    return core.counts()


@router.get("/projects")
def get_projects() -> Dict[str, Any]:
    """项目下拉选项（Hermes 未归档项目 + 待办已用项目）；只读，未初始化也返回可用列表。"""
    return {"projects": core.list_project_options(), "ok": True}


@router.get("/items")
def get_items(status: str = Query("open"), project: Optional[str] = None,
                    q: Optional[str] = None, limit: int = Query(200),
                    offset: int = Query(0)) -> Dict[str, Any]:
    if not 1 <= limit <= 500:
        raise HTTPException(status_code=400, detail="limit out of range")
    if offset < 0:
        raise HTTPException(status_code=400, detail="offset out of range")
    _ready()
    try:
        data = core.list_items(status=status, project=project, q=q, limit=limit, offset=offset)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _with_titles(data["items"])
    return data


@router.get("/items/{item_id}")
def get_item(item_id: int) -> Dict[str, Any]:
    """单条全文：列表只回 detail_excerpt，编辑器打开前必须走这里取全文。"""
    _ready()
    item = core.get_item(item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="not found")
    return {"ok": True, "item": _with_titles([item])[0]}


@router.post("/items")
def create_item(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    _ready()
    try:
        item = core.add_item(body.get("title"), detail=body.get("detail") or "",
                             priority=body.get("priority") or "normal",
                             kind=body.get("kind") or "action",
                             due_at=body.get("due_at"), source="user",
                             project=body.get("project"))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "item": _with_titles([item])[0]}


@router.patch("/items/{item_id}")
def patch_item(item_id: int, body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    fields = {k: v for k, v in (body or {}).items()
              if k in {"title", "detail", "priority", "kind", "due_at", "status"}}
    if not fields:
        raise HTTPException(status_code=400, detail="no updatable fields")
    _ready()
    try:
        item = core.update_item(item_id, **fields)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(status_code=404, detail="not found")
    return {"ok": True, "item": _with_titles([item])[0]}


def _status_endpoint(status: str):
    def _run(item_id: int) -> Dict[str, Any]:
        _ready()
        item = core.set_status(item_id, status)
        if item is None:
            raise HTTPException(status_code=404, detail="not found")
        return {"ok": True, "item": _with_titles([item])[0]}
    return _run


router.add_api_route("/items/{item_id}/complete", _status_endpoint("done"), methods=["POST"])
router.add_api_route("/items/{item_id}/reopen", _status_endpoint("open"), methods=["POST"])
router.add_api_route("/items/{item_id}/archive", _status_endpoint("archived"), methods=["POST"])


@router.delete("/items/{item_id}")
def remove_item(item_id: int) -> Dict[str, Any]:
    _ready()
    if not core.delete_item(item_id):
        raise HTTPException(status_code=404, detail="not found")
    return {"ok": True, "deleted": True, "counts": core.counts()}
