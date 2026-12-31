import ast
import json
from pathlib import Path
import re
import sys
import threading
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from BBBMcpCapabilities import TOOL_DOMAINS
from MCP.mcp_contracts import TOOL_POLICIES
from MCP.mcp_call import McpSession
from MCP import mcp_pipeline
from MCP.mcp_response import next_call
from MCP.mcp_project_host import project_identity
from MCP.mcp_result import McpBusinessError


def public_tools():
    """/** @return 唯一公开工具目录 */"""
    text = {"type": "string", "minLength": 1}
    flag = {"type": "boolean"}
    index = {"type": "integer", "minimum": 0}
    task = {**text, "maxLength": 20}
    operation = {"type": "object", "required": ["tool", "arguments"], "additionalProperties": False,
                 "properties": {"tool": text, "arguments": {"type": "object"}, "id": text}}
    schemas = {
        "find": ("query 搜任务，tool 查精确契约", {
            "query": text, "tool": text, "limit": {"type": "integer", "minimum": 1, "maximum": 3}}),
        "run": ("执行 tool / operations / workflow。args 可引用前序只读步骤 {$ref:步骤.字段} 或 {$result:批次,step:0,path:[]}。自动登记、保存回读", {
            "task": task, "tool": text, "args": {"type": "object"},
            "workflow": {"enum": sorted([*mcp_pipeline.COLLECTIONS, *mcp_pipeline.ROUTINES])},
            "operations": {"type": "array", "minItems": 1, "maxItems": 16, "items": operation},
            "await_seconds": {"type": "number", "minimum": 0, "maximum": 10, "default": 2},
            "label": {"type": "string", "maxLength": 120}}),
        "inspect": ("查状态、batch 进度或 result 数据。step 从 0 开始", {
            "batch": text, "operators": flag, "detail": flag, "after_revision": index,
            "wait_seconds": {"type": "number", "minimum": 0, "maximum": 60},
            "result": text, "step": index, "offset": index,
            "view": {"enum": ["summary", "items", "exceptions", "full"]},
            "limit": {"type": "integer", "minimum": 1, "maximum": 256},
            "fields": {"type": "array", "items": text, "maxItems": 64},
            "path": {"type": "array", "items": {"anyOf": [text, index]}, "maxItems": 32}}),
        "control": ("管理干员、批次、弹窗及编辑器。正常退出用 shutdown_host", {
            "action": {"enum": ["join", "update", "finish", "cancel", "close", "recover", "shutdown_host",
                                "inspect_dialog", "respond_dialog", "pause_operator", "resume_operator",
                                "cancel_blocker", "terminate_host"]},
            "task": task, "level": {"type": "integer", "enum": [0, 1, 2]},
            "operator": text, "batch": text, "host": text, "dialog": text, "button": text,
            "lease_seconds": {"type": "number", "minimum": 1, "maximum": 300}}),
    }
    entries = []
    for name, (description, properties) in schemas.items():
        schema = {"type": "object", "properties": properties, "additionalProperties": False}
        if name == "control":
            schema["required"] = ["action"]
        if name in {"find", "run"}:
            fields = ("query", "tool") if name == "find" else ("tool", "operations", "workflow")
            schema["oneOf"] = [{"required": [key]} for key in fields]
        entries.append({"name": name, "description": description, "inputSchema": schema})
    return entries


def annotation_schema(node):
    """/** @param node Python 类型 @return 参数类型 */"""
    if node is None:
        return {}
    if isinstance(node, ast.Name):
        name = node.id
        return {"type": {"str": "string", "int": "integer", "float": "number", "bool": "boolean", "dict": "object", "list": "array"}.get(name)} if name in {"str", "int", "float", "bool", "dict", "list"} else {}
    if isinstance(node, ast.Subscript):
        name = ast.unparse(node.value).rsplit(".", 1)[-1].lower()
        if name == "optional":
            return {"anyOf": [annotation_schema(node.slice), {"type": "null"}]}
        values = list(node.slice.elts) if isinstance(node.slice, ast.Tuple) else [node.slice]
        if name in {"union"}:
            return {"anyOf": [annotation_schema(value) for value in values]}
        if name in {"list", "sequence"}:
            return {"type": "array", "items": annotation_schema(values[0])}
        if name in {"dict", "mapping"}:
            return {"type": "object", "additionalProperties": annotation_schema(values[-1])}
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return {"anyOf": [annotation_schema(node.left), annotation_schema(node.right)]}
    if isinstance(node, ast.Constant) and node.value is None:
        return {"type": "null"}
    return {}


class UnrealBackend:
    """/** 当前原项目官方后端 查询与执行分别复用私有连接 */"""

    def __init__(self, url, project, process_id):
        """/** @param url 私有端口 @param project 原项目 @param process_id 宿主编号 @return 后端 */"""
        self.url = url
        self.project = project_identity(project)
        self.process_id = process_id
        self.guard = None
        self.sessions = {}
        self.session_lock = threading.Lock()
        self.names = None
        self.task_name = None
        self.external_name = None
        self.remap = False
        self.loaded_source_version = None
        self.unavailable_native = None

    def _call(self, name, arguments):
        if self.guard is not None and hasattr(self.guard, "verify"):
            self.guard.verify()
        inspection = name != "call_tool" or arguments.get("tool_name") in {"inspect_editor_activity", "inspect_saved_test_inputs"}
        channel = "inspection" if inspection else "operations"
        with self.session_lock:
            session = self.sessions.get(channel)
            if session is None:
                session = McpSession(self.url, 30 if inspection else 600, private_backend=True)
                self.sessions[channel] = session
        for attempt in range(5):
            try:
                return session.request(name, arguments)
            except McpBusinessError as error:
                message = error.value.get("error", "")
                if not isinstance(message, str):
                    raise
                if message.startswith("Not run: the Unreal Editor is showing a modal dialog,"):
                    raise McpBusinessError({"status": "rejected", "code": "EDITOR_DIALOG_OPEN",
                        "execution": {"state": "rejected"}, "next": next_call("control", action="inspect_dialog")}) from error
                if not message.startswith("Not run: the Unreal Editor is running a slow task,"):
                    raise
                if attempt == 4:
                    raise McpBusinessError({"status": "rejected", "code": "EDITOR_SLOW_TASK",
                        "execution": {"state": "rejected"}}) from error
                time.sleep(0.25 * (attempt + 1))

    def _toolsets(self):
        if self.names is None:
            value = self._call("list_toolsets", {})
            self.names = sorted(set(re.findall(r"(?m)^- ([A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)+)(?=[:\s]|$)", value)))
            tasks = []
            external = []
            for name in self.names:
                definition = re.sub(r"_0x[0-9a-fA-F]{8}$", "", name.rsplit(".", 1)[-1])
                if definition == "BBBMcpTaskToolset":
                    tasks.append(name)
                if definition == "BBBExternalToolset":
                    external.append(name)
            if len(tasks) != 1 or len(external) != 1:
                raise RuntimeError("ACTIVITY_TOOL_REQUIRED")
            self.task_name = tasks[0]
            self.external_name = external[0]
        return self.names

    def descriptors(self):
        """/** @return 注册工具参数 */"""
        names = []
        for name in self._toolsets():
            definition = re.sub(r"_0x[0-9a-fA-F]{8}$", "", name.rsplit(".", 1)[-1])
            known = definition in TOOL_DOMAINS or not definition.startswith("BBB")
            if known and definition not in {"BBBExternalToolset", "ProgrammaticToolset", "AgentSkillToolset"}:
                names.append(name)
        for offset in range(0, len(names), 4):
            group = names[offset:offset + 4]
            value = self._call("describe_toolsets", {"toolset_names": group, "include_schemas": True})
            if isinstance(value, str):
                value = json.loads(value)
            if value.get("errors") or set(value["toolsets"]) != set(group):
                raise RuntimeError("TOOLSET_DESCRIPTOR_UNAVAILABLE")
            for name in group:
                yield name, value["toolsets"][name]["tools"]

    def external_contracts(self):
        """/** @return 第三方动作的明确参数契约 */"""
        if self.external_name is None:
            return
        root = Path(__file__).resolve().parents[1]
        tree = ast.parse((root / "BBBExternalToolset.py").read_text(encoding="utf-8-sig"))
        values = {node.targets[0].id: ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id in {"_DOMAIN_MODULES", "_DOMAIN_ACTIONS"}}
        for domain, actions in values["_DOMAIN_ACTIONS"].items():
            source = ast.parse((root / "MCP" / "ThirdParty" / "GenOrca" / (values["_DOMAIN_MODULES"][domain] + ".py")).read_text(encoding="utf-8-sig"))
            functions = {node.name: node for node in source.body if isinstance(node, ast.FunctionDef)}
            for action in sorted(actions):
                if action in {"execute_console_command", "save_all_dirty", "get_open_assets", "save_all_levels"}:
                    continue
                function = functions["ue_" + action]
                parameters = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
                default_start = len(function.args.args) - len(function.args.defaults)
                for index, argument in enumerate(function.args.args):
                    field = annotation_schema(argument.annotation)
                    if index < default_start:
                        parameters["required"].append(argument.arg)
                    if index >= default_start:
                        field["default"] = ast.literal_eval(function.args.defaults[index - default_start])
                        if field["default"] is None and field:
                            field = {"anyOf": [field, {"type": "null"}], "default": None}
                    parameters["properties"][argument.arg] = field
                access = TOOL_POLICIES.get("external." + domain + "." + action, {}).get("access", "write")
                world = "any" if access == "read" else "editor"
                if action in {"start_pie", "stop_pie"}:
                    access, world = "pie", "any"
                description = ast.get_docstring(function) or action
                yield {"id": "external." + domain + "." + action, "toolset": self.external_name, "name": domain, "action": action, "definition": "BBBExternalToolset", "parameters": parameters, "summary": description.strip().split("\n")[0][:100], "access": access, "world": world}

    def probe(self):
        """/** @return 实际宿主证据 */"""
        self._toolsets()
        value = self._call("call_tool", {"toolset_name": self.task_name, "tool_name": "inspect_editor_activity", "arguments": {}})
        self.loaded_source_version = value.get("source_version")
        if value["process_id"] != self.process_id or project_identity(value["project_root"]) != self.project:
            raise RuntimeError("HOST_IDENTITY_CHANGED")
        unavailable = value.get("unavailable_native")
        if isinstance(unavailable, list):
            self.unavailable_native = frozenset(unavailable)
        if self.guard is not None:
            value["project_hosts"] = self.guard.inspect()
        return value

    def close(self):
        """/** @return 关闭本后端连接 */"""
        with self.session_lock:
            sessions = list(self.sessions.values())
            self.sessions.clear()
        for session in sessions:
            session.close()
