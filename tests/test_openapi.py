"""openapi.yaml ↔ 真实路由 / 字段 / 枚举 的漂移闸门。
运行："$VENV" tests/test_openapi.py   → 末行 FAILED: none
"""
import importlib.util
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("USER_TODO_DB",
                      str(Path(tempfile.mkdtemp(prefix="ut-openapi-")) / "todos.db"))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


core = _load("user_todo_core", ROOT / "todo_core.py")
api = _load("user_todo_api", ROOT / "dashboard" / "plugin_api.py")
doc = yaml.safe_load((ROOT / "openapi.yaml").read_text(encoding="utf-8"))
item = doc["components"]["schemas"]["Item"]["properties"]

failures = []


def check(name, cond, detail=""):
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")
    if not cond:
        failures.append(name)


check("① openapi 3.1", str(doc.get("openapi", "")).startswith("3.1"), doc.get("openapi"))

routes = {(m.lower(), r.path) for r in api.router.routes
          for m in getattr(r, "methods", set()) if m not in {"HEAD", "OPTIONS"}}
spec_routes = {(m.lower(), p) for p, ops in doc["paths"].items()
               for m in ops if m != "parameters"}
check("② 路由集合相等", routes == spec_routes, sorted(routes ^ spec_routes))
check("② 无前缀（前缀在 servers.url）",
      all(p.startswith("/") and not p.startswith("/api/") for p in doc["paths"]))

expected = set(core._COLUMNS) | {"session_title", "session_title_via"}
check("③ Item 字段集", set(item) == expected, sorted(set(item) ^ expected))

for field, allow in (("status", core.STATUSES), ("priority", core.PRIORITIES),
                     ("kind", core.KINDS), ("source", core.SOURCES)):
    check(f"④ {field} 枚举", item[field]["enum"] == list(allow), item[field]["enum"])

for field in ("due_at", "done_at", "archived_at"):
    check(f"⑤ {field} 可空", item[field].get("type") == ["number", "null"], item[field].get("type"))

check("⑥ create 必填", doc["components"]["schemas"]["ItemCreate"]["required"] == ["title"],
      doc["components"]["schemas"]["ItemCreate"]["required"])

def _has_example(resp):
    """OpenAPI 的 example 在 Media Type Object 里（`content.<media>.example`），不在 Response 上。"""
    if resp.get("example") or resp.get("examples"):
        return True
    for media in (resp.get("content") or {}).values():
        if isinstance(media, dict) and (media.get("example") or media.get("examples")):
            return True
    return False


missing = []
codes = set()
for path, ops in doc["paths"].items():
    for method, op in ops.items():
        if method == "parameters":
            continue
        for code, resp in (op.get("responses") or {}).items():
            codes.add(str(code))
            if str(code).startswith("2") and not _has_example(resp):
                missing.append(f"{method.upper()} {path} → {code}")
check("⑦ 每个 2xx 都有 example", not missing, missing)
check("⑦ 错误码覆盖 400/404", {"400", "404"} <= codes, sorted(codes))


def _refs(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                yield value
            else:
                yield from _refs(value)
    elif isinstance(node, list):
        for value in node:
            yield from _refs(value)


bad = []
for ref in _refs(doc):
    if not ref.startswith("#/"):
        bad.append(ref)
        continue
    cursor = doc
    try:
        for part in ref.lstrip("#/").split("/"):
            cursor = cursor[part]
    except Exception:
        bad.append(ref)
check("⑧ $ref 全部可解析", not bad, bad)

texts = [(ROOT / "openapi.yaml").read_text(encoding="utf-8")]
if (ROOT / "API.md").is_file():          # TDD 第 2 步时还没有 API.md，不能因此判红
    texts.append((ROOT / "API.md").read_text(encoding="utf-8"))
blob = "\n".join(texts)
check("⑨ 无长十六进制串", not re.search(r"[0-9a-fA-F]{32,}", blob))
check("⑨ 无 sk- 形态 key", "sk-" not in blob)

# ⑩ 请求体字段集 == 代码里的可写字段（少写一个可用字段 = 客户端漏功能）
patch_props = set(doc["components"]["schemas"]["ItemPatch"]["properties"])
check("⑩ ItemPatch 字段 == core.EDITABLE", patch_props == set(core.EDITABLE),
      sorted(patch_props ^ set(core.EDITABLE)))
create_props = set(doc["components"]["schemas"]["ItemCreate"]["properties"])
check("⑩ ItemCreate 字段 == add_item 的参数",
      create_props == {"title", "detail", "priority", "kind", "due_at", "project"},
      sorted(create_props))

# ⑪ query 边界与代码一致（limit 1..500、offset >= 0）
params = {p["name"]: p for p in doc["paths"]["/items"]["get"]["parameters"]}
check("⑪ limit 边界", params["limit"]["schema"].get("minimum") == 1
      and params["limit"]["schema"].get("maximum") == 500, params["limit"]["schema"])
check("⑪ offset 下界", params["offset"]["schema"].get("minimum") == 0, params["offset"]["schema"])

# ⑫ 503 覆盖：除 /health 与 /projects（只读、不依赖待办库）外每个 operation 都要声明
no_busy = []
for path, ops in doc["paths"].items():
    if path in {"/health", "/projects"}:
        continue
    for method, op in ops.items():
        if method == "parameters":
            continue
        if "503" not in (op.get("responses") or {}):
            no_busy.append(f"{method.upper()} {path}")
check("⑫ 除 /health 外都有 503", not no_busy, no_busy)

# ⑬ 版本三处一致（openapi / plugin.yaml / manifest.json）
manifest = json.loads((ROOT / "dashboard" / "manifest.json").read_text(encoding="utf-8"))
plugin_yaml = yaml.safe_load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
want = str(plugin_yaml.get("version"))
check("⑬ 版本三处一致",
      doc["info"]["version"] == want and manifest.get("version") == want,
      f"spec={doc['info']['version']} yaml={want} manifest={manifest.get('version')}")

print()
print("FAILED: none" if not failures else "FAILED: " + ", ".join(failures))
sys.exit(1 if failures else 0)
