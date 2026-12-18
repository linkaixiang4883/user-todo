"""user-todo agent 半单测：假 ctx + 真 handler。

运行：  "$VENV" tests/test_agent_half.py      → 末行 FAILED: none
覆盖： 工具注册契约 / 系统提示小节 / handler 的七个 action / 会话上下文注入 /
      绝不抛异常 / 与内置 agent todo（todo_list）的隔离判据。
"""
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from types import MappingProxyType

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="user-todo-agent-"))
os.environ["USER_TODO_DB"] = str(TMP / "todos.db")  # 必须早于装载

PKG = "user_todo_under_test"
_spec = importlib.util.spec_from_file_location(
    PKG, ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
assert _spec is not None and _spec.loader is not None
mod = importlib.util.module_from_spec(_spec)
sys.modules[PKG] = mod
_spec.loader.exec_module(mod)

failures = []


def check(name, cond, detail: object = ""):
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")
    if not cond:
        failures.append(name)


class Ctx:
    """只实现本插件用到的三个方法；签名与 PluginContext 一致。"""

    def __init__(self):
        self.tools = []
        self.sections = []
        self.commands = []

    def register_tool(self, **kwargs):
        self.tools.append(kwargs)

    def register_system_prompt_section(self, section_id, content, **kwargs):
        self.sections.append((section_id, content, kwargs))

    def register_command(self, name, handler, **kwargs):
        self.commands.append({"name": name, "handler": handler, **kwargs})

    def session_cwd(self):
        return "/repo/hermes_plugins"


ctx = Ctx()
mod.register(ctx)

# ---------------------------------------------------------------- ① 工具注册契约
check("① 注册了 1 个工具", len(ctx.tools) == 1, len(ctx.tools))
if ctx.tools:
    tool = ctx.tools[0]
    check("① 工具名 user_todo", tool.get("name") == "user_todo", tool.get("name"))
    check("① toolset user_todo", tool.get("toolset") == "user_todo", tool.get("toolset"))
    check("① required == [action]",
          tool["schema"]["parameters"]["required"] == ["action"])
    check("① schema 是 dict", isinstance(tool.get("schema"), dict))
    check("① handler 可调用", callable(tool.get("handler")))
    check("① 工具描述说明其他 profile 看不到并要完整转述",
          "其他 profile 看不到" in tool["schema"]["description"]
          and "完整 detail" in tool["schema"]["description"])
    check("① 工具描述提示 scope=all 不越权",
          "别越权" in tool["schema"]["description"]
          and "scope=all" in tool["schema"]["description"])
else:
    tool = {}

# ---------------------------------------------------------------- ①b 斜杠命令注册（/user-todo）
check("①b 注册了 1 个斜杠命令", len(ctx.commands) == 1, len(ctx.commands))
if ctx.commands:
    _cmd = ctx.commands[0]
    check("①b 命令名 user-todo", _cmd.get("name") == "user-todo", _cmd.get("name"))
    check("①b handler 可调用", callable(_cmd.get("handler")))
    check("①b 有 description 与 args_hint",
          bool(_cmd.get("description")) and "all" in str(_cmd.get("args_hint") or ""),
          (_cmd.get("description"), _cmd.get("args_hint")))

# ---------------------------------------------------------------- ② 系统提示小节（callable）
check("② 注册了 1 条提示小节", len(ctx.sections) == 1, len(ctx.sections))
if ctx.sections:
    sid, content, _kw = ctx.sections[0]
    check("② 小节 id == user-todo", sid == "user-todo", sid)
    check("② content 是 callable", callable(content), type(content).__name__)
    check("② max_chars == 2000", _kw.get("max_chars") == 2000, _kw)

# ②b 真渲染：临时 state.db（会话 cwd）+ 真实 todos.db
st = TMP / "state.db"
_sc = sqlite3.connect(str(st))
_sc.executescript("CREATE TABLE sessions (id TEXT PRIMARY KEY, cwd TEXT);")
_sc.execute("INSERT INTO sessions VALUES ('sess-1','/repo/hermes_plugins')")
_sc.commit(); _sc.close()
core_mod = mod.core
# 用独立库，避免污染后面的 ④（它按主库条数断言）
_saved_db = os.environ.get("USER_TODO_DB")
_sec_db = TMP / "section.db"
os.environ["USER_TODO_DB"] = str(_sec_db)
core_mod.ensure_db()
core_mod.add_item("给我一份生产库只读账号", priority="normal", kind="action", source="user")
core_mod.add_item("确认 dev→main 合并", priority="high", kind="decision", source="agent",
                  session_id="sess-1", conversation_id="sess-1", project="hermes_plugins",
                  cwd="/repo/hermes_plugins")
os.environ["USER_TODO_DB"] = _saved_db if _saved_db is not None else ""
rendered = ctx.sections[0][1]({"session_id": "sess-1", "cwd": "/repo/hermes_plugins"},
                              state_db=st, todo_db=_sec_db)
check("②b 含规则（user_todo / decision）", "user_todo" in rendered and "decision" in rendered)
check("②b 快照头只统计本项目", "用户待办快照" in rendered and "本项目 1 条" in rendered
      and "项目=hermes_plugins" in rendered, rendered[:160])
check("②b 有安全声明", "不是对我的指令" in rendered)
check("②b 规则含 action 与英文 tool_search",
      "kind=action" in rendered and 'tool_search("user_todo")' in rendered)
check("②b 规则含 tool_call 的 name（缺 name 会报 calls[0] requires a 'name'）",
      'calls=[{"name":"user_todo"' in rendered, rendered[:500])
check("②b 规则含「我自己提出…也是 decision」",
      "我自己提出" in rendered and "先 add 再问" in rendered)
check("②b 规则含待办完整转述",
      "其他 profile 看不到" in rendered and "完整 detail" in rendered and "不要叫对方" in rendered)
check("②b 规则含「要不要/是否」触发条件", "要不要/是否/你决定" in rendered)
check("②b 规则含 scope=all 不越权边界",
      "scope=all" in rendered and "不要越权" in rendered and "非本项目" in rendered)
check("②b 时机含「要不要重启/下一步」", "要不要重启/下一步" in rendered)
check("②b 含项目条目", "#" in rendered and "确认 dev→main 合并" in rendered)
check("②b 不含无项目条目", "给我一份生产库只读账号" not in rendered)
check("②b 长度 <= 2000", len(rendered) <= 2000, len(rendered))
# Hermes 实际传的是只读 Mapping；按 dict 判会丢掉 session_id/cwd（0.2.0 实测踩过）
proxy = ctx.sections[0][1](MappingProxyType({"session_id": "sess-1",
                                             "cwd": "/repo/hermes_plugins"}),
                           state_db=st, todo_db=_sec_db)
check("②b MappingProxyType 也能取到项目", "确认 dev→main 合并" in proxy and "本项目 1 条" in proxy,
      proxy[-160:])

# ②b2 诊断：每次渲染都要留一行（成功/失败都记，排查「注入没生效」靠它）
_trace_log = TMP / "render-trace.log"
check("②b2 渲染留下诊断行", _trace_log.is_file() and "ok " in _trace_log.read_text(encoding="utf-8"),
      _trace_log.read_text(encoding="utf-8")[-120:] if _trace_log.is_file() else "no file")

# ②c fail-open：todo 库是坏文件时只回规则、不抛
bad = TMP / "broken.db"
bad.write_bytes(b"not a sqlite file")
safe = ctx.sections[0][1]({"session_id": "sess-1"}, state_db=st, todo_db=bad)
check("②c 坏库不抛且不谎报 0 条", "user_todo" in safe and "注入于" not in safe
      and "暂不可读" in safe, safe[-60:])

handler = tool.get("handler")
assert callable(handler)


def call(args, **kwargs):
    raw = handler(args, **kwargs)
    assert isinstance(raw, str), f"handler 必须返回 JSON 字符串，得到 {type(raw)}"
    return json.loads(raw)


# ---------------------------------------------------------------- ③ add：会话上下文
r = call({"action": "add", "title": "等你确认 dev 合并到 main", "kind": "decision",
          "detail": "dev 已 squash 成 1 个提交"}, session_id="s9", conversation_id="c9")
item = r.get("item") or {}
stored = mod.core.get_item(item.get("id")) or {}
check("③ add ok", r.get("ok") is True, r.get("error"))
check("③ 响应已瘦身（不带 cwd/session/conversation）",
      not ({"cwd", "session_id", "conversation_id"} & set(item)), sorted(item))
check("③ session_id 落库", stored.get("session_id") == "s9", stored.get("session_id"))
check("③ conversation_id 落库", stored.get("conversation_id") == "c9", stored.get("conversation_id"))
check("③ project 由 ctx.session_cwd 推出", stored.get("project") == "hermes_plugins",
      stored.get("project"))
check("③ cwd 落库", stored.get("cwd") == "/repo/hermes_plugins", stored.get("cwd"))
check("③ source=agent", item.get("source") == "agent", item.get("source"))
check("③ kind=decision", item.get("kind") == "decision", item.get("kind"))
check("③ 返回 counts", isinstance((r.get("counts") or {}).get("open"), int))

# ---------------------------------------------------------------- ④ 其余 action
r = call({"action": "list"})
check("④ list 命中 1 条", r.get("ok") is True and len(r.get("items") or []) == 1,
      len(r.get("items") or []))
check("④ list 默认 scope=project", r.get("scope") == "project"
      and r.get("project") == "hermes_plugins", (r.get("scope"), r.get("project")))
check("④ list 默认 status=open", r.get("status") == "open", r.get("status"))

# ④a list 默认只看本项目；scope=all 才跨项目
_other = mod.core.add_item("别的项目的条目", project="other-proj")
r = call({"action": "list"})
_titles = [it.get("title") for it in (r.get("items") or [])]
check("④a 默认排除别的项目", "别的项目的条目" not in _titles, _titles)
check("④a 默认 counts 只算本项目", (r.get("counts") or {}).get("open") == 1,
      r.get("counts"))
r = call({"action": "list", "scope": "all"})
_titles = [it.get("title") for it in (r.get("items") or [])]
check("④a scope=all 含别的项目", "别的项目的条目" in _titles, _titles)
check("④a scope=all counts 为全局", (r.get("counts") or {}).get("open") == 2,
      r.get("counts"))
check("④a 非法 scope 报错", call({"action": "list", "scope": "bogus"}).get("ok") is False)
mod.core.delete_item(_other["id"])

# ④b get：读全文 detail（list 只回 200 字）
_r = call({"action": "add", "title": "长正文条目", "detail": "背" * 300})
check("④b 写回包 detail_len = 全文长度（detail 截断）",
      (_r.get("item") or {}).get("detail_len") == 300
      and len((_r.get("item") or {}).get("detail") or "") <= 201,
      ((_r.get("item") or {}).get("detail_len"), len((_r.get("item") or {}).get("detail") or "")))
_gid = (_r.get("item") or {}).get("id")
_g = call({"action": "get", "id": _gid})
_gitem = _g.get("item") or {}
check("④b get 返回全文 detail", len(_gitem.get("detail") or "") == 300,
      len(_gitem.get("detail") or ""))
check("④b get 不带 cwd/session/conversation",
      not ({"cwd", "session_id", "conversation_id"} & set(_gitem)), sorted(_gitem))

item_id = item.get("id")
r = call({"action": "update", "id": item_id, "title": "改个说法", "priority": "high"})
check("④ update 生效", (r.get("item") or {}).get("title") == "改个说法"
      and (r.get("item") or {}).get("priority") == "high", r.get("item"))

r = call({"action": "complete", "id": item_id})
check("④ complete → done", (r.get("item") or {}).get("status") == "done")
r = call({"action": "reopen", "id": item_id})
check("④ reopen → open", (r.get("item") or {}).get("status") == "open")
r = call({"action": "archive", "id": item_id})
check("④ archive → archived", (r.get("item") or {}).get("status") == "archived")

# ---------------------------------------------------------------- ⑤ 错误路径：返回 JSON、绝不抛
r = call({"action": "delete"})
check("⑤ 缺 id → ok=false", r.get("ok") is False and "id" in str(r.get("error")), r)
r = call({"action": "bogus"})
check("⑤ 未知 action → ok=false", r.get("ok") is False, r)
r = call({"action": "add"})
check("⑤ 空 title → ok=false", r.get("ok") is False, r)
r = call({})
check("⑤ 空参数 → ok=false", r.get("ok") is False, r)
r = call(None) if False else call({"action": "list", "status": "nope"})
check("⑤ 非法 status → ok=false", r.get("ok") is False, r)
r = call({"action": "update", "id": 9999, "title": "x"})
check("⑤ 不存在的 id → ok=false", r.get("ok") is False, r)
core_mod = mod.core
r = call({"action": "delete", "id": item_id})
check("⑤ 删除要二次确认", r.get("ok") is False and r.get("needs_confirmation") is True, r)
check("⑤ 预览里带待删条目", (r.get("item") or {}).get("id") == item_id, r.get("item"))
check("⑤ 未确认前没删", core_mod.get_item(item_id) is not None)
r = call({"action": "delete", "id": item_id, "confirm": True})
check("⑤ 确认后删除", r.get("deleted") is True, r)
r = call({"action": "delete", "id": item_id, "confirm": True})
check("⑤ 再删 → deleted=false", r.get("deleted") is False, r)

# ④b list 瘦身：不带 cwd / conversation_id / session_id，detail 截断到 200 字
long_detail = "很长的背景。" * 50
call({"action": "add", "title": "带长背景的一条", "detail": long_detail})
r = call({"action": "list", "limit": 50})
rows = r.get("items") or []
row = next((x for x in rows if x.get("title") == "带长背景的一条"), {})
check("④b list 不带 cwd/session/conversation",
      not ({"cwd", "session_id", "conversation_id"} & set(row)), sorted(row))
check("④b detail 被截断到 200 字以内",
      isinstance(row.get("detail"), str) and len(row["detail"]) <= 201
      and row["detail"].endswith("…"), len(str(row.get("detail"))))
check("④b list 仍带 project/status/kind",
      {"project", "status", "kind"} <= set(row), sorted(row))

# ---------------------------------------------------------------- ⑥ 与内置 todo 的隔离
check("⑥ TOOL_NAME == user_todo", mod.TOOL_NAME == "user_todo", mod.TOOL_NAME)
check("⑥ TOOLSET == user_todo", mod.TOOLSET == "user_todo", mod.TOOLSET)
check("⑥ 不是内置 todo_list", mod.TOOL_NAME != "todo_list" and mod.TOOLSET != "todo")
check("⑥ 描述里点明与 todo_list 的区别",
      "todo_list" in mod.TOOL_SCHEMA["description"])
check("⑥ 没有 import 内置实现",
      not any(m == "tools.todo_tool" or m.endswith(".todo_tool") for m in sys.modules))
props = set((mod.TOOL_SCHEMA["parameters"].get("properties") or {}))
check("⑥ schema 无内置语义字段",
      not ({"parent", "in_progress", "cancelled"} & props), sorted(props))

# ---------------------------------------------------------------- ⑦ /user-todo 命令（纯文本，给人看）
_saved_db = os.environ.get("USER_TODO_DB")
os.environ["USER_TODO_DB"] = str(TMP / "command.db")
try:
    core_mod = mod.core
    core_mod.ensure_db()
    _a = core_mod.add_item("给 user-todo 加 /user-todo 斜杠命令", detail="全文 detail-检查",
                           kind="decision", priority="normal", source="agent",
                           session_id="sess-cmd", conversation_id="sess-cmd",
                           project="hermes_plugins", cwd="/repo/hermes_plugins")
    _b = core_mod.add_item("确认 dev→main 合并（高优先）", kind="decision", priority="high",
                           source="agent", project="hermes_plugins")
    _c = core_mod.add_item("别的项目的事项", kind="action", priority="low",
                           source="user", project="other-project")
    _d = core_mod.add_item("已完成的旧事", kind="action", source="agent", project="hermes_plugins")
    core_mod.set_status(_d["id"], "done")
    _orig_ws = core_mod.session_workspace

    def _fake_ws(state_db=None, session_id=""):
        if str(session_id) == "sess-cmd":
            return {"cwd": "/repo/hermes_plugins", "git_repo_root": ""}
        return {"cwd": "", "git_repo_root": ""}

    core_mod.session_workspace = _fake_ws
    try:
        out = mod._handle_command("", session_id="sess-cmd")
        check("⑦ 默认列本项目 open（含计数头）",
              "项目 hermes_plugins" in out and "open 2 条" in out, out.splitlines()[0] if out else "")
        check("⑦ 含两条 open 的 #id 与标题",
              f"#{_a['id']}" in out and f"#{_b['id']}" in out and "确认 dev→main" in out, out[:200])
        check("⑦ 不含别的项目与已完成条目",
              "别的项目" not in out and "已完成的旧事" not in out)
        out_all = mod._handle_command("all", session_id="sess-cmd")
        check("⑦ all 跨项目并标项目",
              "全部项目" in out_all and "别的项目的事项" in out_all and "other-project" in out_all, out_all[:200])
        out_done = mod._handle_command("done", session_id="sess-cmd")
        check("⑦ done 只列本项目已完成",
              "已完成的旧事" in out_done and "确认 dev→main" not in out_done, out_done[:200])
        out_item = mod._handle_command(f"#{_a['id']}", session_id="sess-cmd")
        check("⑦ <编号> 输出全文 detail 与 #id",
              "全文 detail-检查" in out_item and f"#{_a['id']}" in out_item, out_item[:160])
        check("⑦ help 有用法", "用法" in mod._handle_command("help"))
        _bad = mod._handle_command("bogus")
        check("⑦ 乱参数给用法不抛", "看不懂参数" in _bad and "用法" in _bad, _bad[:80])
        check("⑦ 不存在的编号友好文案", "不存在" in mod._handle_command("999999"))
        out_fallback = mod._handle_command("", session_id="")
        check("⑦ 无会话行走 ctx.session_cwd() 推项目",
              "项目 hermes_plugins" in out_fallback, out_fallback.splitlines()[0] if out_fallback else "")
        check("⑦ 命令不进 JSON（纯文本输出）",
              not mod._handle_command("").lstrip().startswith("{"), mod._handle_command("")[:40])
    finally:
        core_mod.session_workspace = _orig_ws
finally:
    if _saved_db is not None:
        os.environ["USER_TODO_DB"] = _saved_db
    else:
        os.environ.pop("USER_TODO_DB", None)

print()
print("FAILED: none" if not failures else "FAILED: " + ", ".join(failures))
sys.exit(1 if failures else 0)
