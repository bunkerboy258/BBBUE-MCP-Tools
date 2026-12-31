import os
from pathlib import Path
import json
import sqlite3
import tempfile
import re
import hashlib
from MCP.mcp_discovery import ALIASES, HINTS


def search_terms(contract):
    """/** @param contract 经校验工具声明 @return 中英文候选及匹配权重 */"""
    identity = contract["id"].casefold()
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", contract["name"]).casefold()
    hints = HINTS.get(identity, "").casefold()
    scores = {term: 11 for term in re.findall("[a-z0-9]+", identity)}
    scores.update({term: 12 for term in re.findall("[a-z0-9]+", words)})
    scores.update({term: 13 for term in hints.split()})
    for key, values in ALIASES.items():
        weight = max([scores.get(key, 0)] + [scores.get(value, 0) + (2 if i == 0 else 0)
                                            for i, value in enumerate(values) if value in scores])
        if weight or key in contract["summary"]:
            scores[key] = weight or 4
    if contract["access"] == "read":
        for word in ("读取", "查询", "检查", "获取", "查看", "列出"):
            scores[word] = scores.get(word, 0) + 5
    for term in hints.split():
        if not term.isascii():
            scores[term] = scores.get(term, 0) + 3 + max(0, len(term) - 3) * 9
    verbs = words.replace("_", " ").split()
    if verbs:
        for key, aliases in ALIASES.items():
            if verbs[0] == aliases[0] and len(verbs) == 2 and key in scores:
                scores[key] += 8
    if "acceptance" in scores:
        scores["验收"] = 24
    action_name = contract.get("action") or contract["name"]
    scores[action_name.casefold()] = 100 if "_" in action_name else 14
    scores[identity] = 100
    return [(term, contract["id"], weight) for term, weight in scores.items() if len(term) > 1]


def write_catalog(path, catalog, project, source):
    """/** @param path	目录文件 @param catalog	已核验目录 @param project	项目键 @param source	源码版本 @return 原子发布的只读目录 */"""
    from MCP.mcp_task_gateway import public_tools
    from MCP.mcp_pipeline import COLLECTIONS, routines

    path = Path(path)
    fd, temporary = tempfile.mkstemp(dir=path.parent, suffix=".sqlite")
    os.close(fd)
    try:
        database = sqlite3.connect(temporary)
        try:
            with database:
                database.execute("CREATE TABLE metadata(name TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID")
                database.execute("CREATE TABLE tools(id TEXT PRIMARY KEY, description TEXT NOT NULL) WITHOUT ROWID")
                database.execute("CREATE TABLE dispatch(id TEXT PRIMARY KEY, contract TEXT NOT NULL) WITHOUT ROWID")
                database.execute("CREATE TABLE terms(term TEXT, id TEXT, weight INTEGER, PRIMARY KEY(term,id)) WITHOUT ROWID")
                database.execute("CREATE TABLE intents(phrase TEXT PRIMARY KEY,value TEXT) WITHOUT ROWID")
                for phrase in ("关闭编辑器", "退出编辑器", "关编辑器", "关闭ue", "退出ue", "shutdown_host",
                               "close editor", "quit editor", "干员", "会话占用", "operator", "session occupancy",
                               "当前任务与占用", "编辑器当前状态"):
                    hit = catalog.find(phrase)[0]
                    database.execute("INSERT INTO intents VALUES (?,?)", (phrase, json.dumps(hit, ensure_ascii=False)))
                public = public_tools()
                workflows = dict(routines(catalog.tools))
                for name, (tool, field, maximum) in COLLECTIONS.items():
                    if tool in catalog.tools:
                        workflows[name] = {"tool":tool,"field":field,"maximum":maximum,
                                           "parameters":catalog.tools[tool]["parameters"]}
                for name, rule in workflows.items():
                    database.execute("INSERT INTO metadata VALUES (?,?)", ("workflow." + name,
                        json.dumps(rule, separators=(",", ":"))))
                    info = {"id":name,"workflow":name, "parameters":rule["parameters"],
                            "steps":[item["tool"] for item in rule.get("steps", [])] or [rule["tool"]]}
                    database.execute("INSERT INTO tools VALUES (?,?)", (name,json.dumps(info,ensure_ascii=False)))
                run_schema = next(item["inputSchema"] for item in public if item["name"] == "run")
                if workflows:
                    run_schema["properties"]["workflow"]["enum"] = sorted(workflows)
                else:
                    run_schema["properties"].pop("workflow")
                database.executemany("INSERT INTO metadata VALUES (?, ?)", (
                    ("project", project), ("source", source), ("version", catalog.version()),
                    ("public", json.dumps(public, ensure_ascii=False, separators=(",", ":")))))
                for contract in public:
                    database.execute("INSERT INTO tools VALUES (?, ?)", (contract["name"],
                        json.dumps(contract, ensure_ascii=False, separators=(",", ":"))))
                for identity in catalog.tools:
                    database.execute("INSERT INTO dispatch VALUES (?,?)", (identity, json.dumps(
                        {key: value for key, value in catalog.tools[identity].items() if key not in {"toolset", "summary"}},
                        ensure_ascii=False, separators=(",", ":"))))
                    database.executemany("INSERT INTO terms VALUES (?,?,?)", search_terms(catalog.tools[identity]))
                    database.execute("INSERT INTO tools VALUES (?, ?)", (identity,
                        json.dumps(catalog.describe(identity), ensure_ascii=False, separators=(",", ":"))))
                database.execute("CREATE TABLE vocabulary AS SELECT DISTINCT term FROM terms WHERE term NOT GLOB '*[a-zA-Z0-9]*'")
        finally:
            database.close()
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def stage_project(project, source, registry, cached_type):
    """/** @param project 项目文件 @param source 当前源码版本 @param registry 宿主登记 @param cached_type 离线目录 @return 已校验项目入口 */"""
    from BBBMcpCapabilities import ToolCatalog
    from MCP.mcp_clients import open_state
    from MCP.mcp_host_registry import RegistryGuard, private_directory, project_key
    from MCP.mcp_task_gateway import UnrealBackend

    project = Path(project).resolve(strict=True)
    if project.suffix.lower() != ".uproject":
        raise ValueError("PROJECT_FILE_REQUIRED")
    key = project_key(project)
    root = private_directory(project.parent / "Saved/McpState")
    state = root / "gateway.sqlite"
    snapshot = root / "catalog.json"
    if snapshot.is_symlink() or state.is_symlink():
        raise ValueError("STATE_FILE_LINK")
    row = registry.candidate(project)
    if row is not None:
        backend = UnrealBackend(row["backend_url"], project, row["process_id"])
        backend.guard = RegistryGuard(registry, project, row["process_id"])
        try:
            if not backend.guard.inspect()["exclusive"]:
                raise RuntimeError("HOST_HANDOVER_PENDING")
            backend.probe()
            if backend.loaded_source_version != source:
                raise RuntimeError("TOOLSET_UPDATE_REQUIRED")
            catalog = ToolCatalog(backend)
            if not catalog.tools or catalog.scope_errors:
                raise RuntimeError("TOOLSET_INVALID")
            backend.guard.verify()
            cached_type(snapshot).install(catalog,backend)
        finally:
            backend.close()
    if row is None:
        catalog = cached_type(snapshot)
    version = hashlib.sha256((source + ":" + catalog.version()).encode()).hexdigest()[:24]
    index = root / f"catalog-{version}.sqlite"
    if index.is_symlink():
        raise ValueError("CATALOG_LINK")
    if not index.is_file():
        write_catalog(index,catalog,key,source)
    with sqlite3.connect(index.as_uri()+"?mode=ro",uri=True) as db:
        meta = dict(db.execute("SELECT name,value FROM metadata WHERE name IN ('project','source','version')"))
        if meta != {"project":key,"source":source,"version":catalog.version()}:
            raise RuntimeError("CATALOG_IDENTITY")
        if db.execute("SELECT count(*) FROM dispatch").fetchone()[0] != len(catalog.tools):
            raise RuntimeError("CATALOG_INCOMPLETE")
    db.close()
    db, _ = open_state(state,key)
    db.close()
    return {"key":key,"file":str(project),"state":str(state),"catalog":str(index),
            "host":registry.host_id(row) if row else None,"tools":len(catalog.tools)}


def publish_manifest(config, root, source, cached_type, refresh=None):
    """/** @param config 已配置入口 @param root 用户目录 @param source 当前源码版本 @param cached_type 离线目录 @param refresh 登记项目 @return 原子发布的调度清单 */"""
    from MCP.mcp_host_registry import HostRegistry, atomic_json, project_key
    from MCP.mcp_source_version import source_version

    target = Path(root) / "native.json"
    if target.is_symlink():
        raise ValueError("MANIFEST_LINK")
    old = json.loads(target.read_text("utf8")) if target.exists() else {}
    previous = {entry["key"]:entry for entry in old.get("projects", [])} if old.get("source") == source else {}
    registry = HostRegistry(config["projects"])
    registry.refresh()
    if registry.error:
        raise RuntimeError(registry.error)
    entries = []
    for project in config["projects"]:
        key = project_key(project)
        existing = previous.get(key)
        row = registry.candidate(project)
        if existing and Path(existing["catalog"]).is_file() and Path(existing["state"]).is_file():
            if (refresh is None or project_key(refresh) != key) and (not row or registry.host_id(row) == existing.get("host")):
                entries.append(existing)
                continue
        entries.append(stage_project(project,source,registry,cached_type))
    manifest = {"source":source, "port":config["port"], "projects":entries}
    if source != source_version(force=True):
        raise RuntimeError("TOOLSET_UPDATE_REQUIRED")
    if manifest != old:
        atomic_json(target,manifest)
    return target
