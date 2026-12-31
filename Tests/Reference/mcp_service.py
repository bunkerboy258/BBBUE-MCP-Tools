import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import argparse
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import subprocess
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, build_opener, ProxyHandler

from MCP.mcp_source_version import install_source_loader

install_source_loader()

from BBBMcpCapabilities import TOOL_DOMAINS, ToolCatalog, source_index
from Tests.Reference.mcp_clients import ClientRegistry
from MCP.mcp_host_registry import HostRegistry, RegistryGuard, atomic_json, private_directory, process_identity, project_key, service_directory
from MCP.mcp_project_host import project_identity
from MCP.mcp_result import McpBusinessError
from MCP.mcp_response import response
from Tests.Reference.mcp_decision import require_control
from Tests.Reference.mcp_events import McpEventJournal
from Tests.Reference.mcp_task_gateway import TaskGateway, UnrealBackend, public_tools
from MCP.mcp_source_version import source_version

from MCP.mcp_service import CachedCatalog, _loaded_source_version, ensure_service, service_health


class ProjectRuntime:
    """/** 服务进程内持续存在的项目连接与调度上下文 */"""

    def __init__(self, project_file, registry, event_journal=None):
        """/** @param project_file 项目 @param registry 进程登记 @return 项目上下文 */"""
        self.project_file = Path(project_file).resolve()
        self.project = project_identity(project_file)
        self.project_key = project_key(self.project)
        self.event_journal = event_journal
        self.registry = registry
        self.lock = threading.RLock()
        self.progress = threading.Condition()
        self.progress_revision = 0
        self.state = "offline"
        self.error = None
        self.identity = None
        self.backend = None
        self.gateway = None
        self.revision = 0
        self.view_signature = None
        self.view_revision = 0
        self.retry_at = 0
        self.dialog_lock = threading.Lock()
        self.dialog_checked_at = 0
        self.dialog_state = {"status": "unknown"}
        state = private_directory(self.project_file.parent / "Saved/McpState")
        self.clients = ClientRegistry(state_path=state / "gateway.sqlite", project_key=self.project_key)
        self.clients.operators.work_source = self.operator_jobs
        self.catalog = CachedCatalog(state / "catalog.json")
        self.protocol = object.__new__(TaskGateway)
        self.protocol.catalog = self.catalog
        self.protocol.clients = self.clients
        self.protocol.jobs = self
        self.protocol.tools = {row["name"]: row for row in public_tools()}
        self.protocol.event_journal = event_journal
        self.protocol.project_key = self.project_key

    def source_state(self, backend=None):
        """/** @return 磁盘与两个执行进程的源码版本 */"""
        expected = source_version()
        target = backend if backend is not None else self.backend
        host = getattr(target, "loaded_source_version", None)
        return {"expected": expected, "service": _loaded_source_version, "host": host, "current": expected == _loaded_source_version == host}

    def catalog_state(self):
        """/** @return 契约版本和当前执行端是否已核验 */"""
        current = self.state == "ready" and self.source_state()["current"]
        return {"version": self.catalog.version(), "state": "current" if current else "cached"}

    def notify_progress(self):
        """/** @return 唤醒等候项目或批次变化的请求 */"""
        with self.progress:
            self.progress_revision += 1
            self.progress.notify_all()

    def require_current(self, backend=None):
        """/** @return 版本一致时允许发现与新任务 */"""
        state = self.source_state(backend)
        if not state["current"]:
            if self.backend is None:
                raise McpBusinessError({"status": "waiting", "code": "EDITOR_OFFLINE", "next": None,
                    "hint": "启动项目编辑器后重新提交"})
            components = [name for name in ("service", "host") if state[name] != state["expected"]]
            raise McpBusinessError({"status": "rejected", "code": "TOOLSET_UPDATE_REQUIRED", "source": state,
                "restart": components, "hint": "交接已接收批次后重启 restart 所列进程，再查询 source.current",
                "next": None})

    def _inspect_dialog(self, force=False):
        """/** @param force 立即读取 @return 独立于编辑队列的弹窗状态 */"""
        from Tests.Reference.mcp_dialogs import inspect_dialog
        with self.dialog_lock:
            if not force and time.monotonic() - self.dialog_checked_at < 0.5:
                return self.dialog_state
            row = self.registry.candidate(self.project)
            if row is None:
                return {"status": "offline"}
            try:
                RegistryGuard(self.registry, self.project, row["process_id"]).verify()
                self.dialog_state = inspect_dialog(row)
            except (OSError, ValueError, RuntimeError):
                self.dialog_state = {"status": "unknown", "code": "DIALOG_INSPECTION_UNAVAILABLE"}
            self.dialog_checked_at = time.monotonic()
            return self.dialog_state

    def connect(self, resume_key=None):
        """/** @param resume_key 客户端恢复凭据 @return 已登记身份 */"""
        with self.lock:
            if self.gateway:
                return self.gateway.jobs.connect(resume_key)
            return self.clients.connect(resume_key)

    def touch(self, client):
        """/** @param client 私有客户端身份 @return 已续期 */"""
        self.clients.touch(client)

    def reconcile(self):
        """/** @return 核验登记连接并在空闲边界接续新宿主 */"""
        row = self.registry.candidate(self.project)
        if row is None:
            if self.state != "offline":
                self.state = "offline"
                self.revision += 1
            return
        identity = (row["process_id"], row["created"])
        if identity == self.identity and self.backend is not None:
            queue = self.gateway.jobs
            if queue.call_active:
                return
            try:
                queue.observe(force=True)
                if not queue.activity.get("host_verified"):
                    raise RuntimeError("HOST_RESPONSE_TIMEOUT")
                self.registry.mark(row["process_id"], "ready")
                if self.state != "ready":
                    self.state = "ready"
                    self.revision += 1
            except Exception:
                self.state = "unresponsive"
                self.registry.mark(row["process_id"], "unresponsive", "HOST_RESPONSE_TIMEOUT")
                self.backend.close()
            return
        if time.monotonic() < self.retry_at:
            return
        self.retry_at = time.monotonic() + 5
        if self.gateway and (self.gateway.jobs.call_active or self.gateway.jobs.writer):
            return
        self.state = "connecting"
        self.registry.mark(row["process_id"], "connecting")
        backend = UnrealBackend(row["backend_url"], self.project, row["process_id"])
        backend.guard = RegistryGuard(self.registry, self.project, row["process_id"])
        try:
            backend.probe()
            catalog = ToolCatalog(backend)
            backend.remap = True
            with self.lock:
                if self.gateway is not None:
                    old = self.gateway.jobs
                    old.close()
                    if old.worker and old.worker.is_alive():
                        raise RuntimeError("PREVIOUS_EXECUTION_SETTLING")
                self.catalog.install(catalog, backend)
                previous_backend = self.backend
                self.backend = backend
                self.identity = identity
                if self.gateway is None:
                    self.gateway = TaskGateway(backend, catalog=self.catalog, clients=self.clients,
                        event_journal=self.event_journal, project_key=self.project_key)
                if previous_backend is not None:
                    from Tests.Reference.mcp_jobs import JobQueue
                    self.gateway.jobs = JobQueue(backend, self.catalog, clients=self.clients,
                        event_journal=self.event_journal, project_key=self.project_key)
                    for client in list(self.clients):
                        if not client.startswith("@"):
                            self.gateway.jobs.connect(client)
                    previous_backend.close()
                self.gateway.jobs.on_change = self.notify_progress
                self.backend = backend
                self.identity = identity
                self.state = "ready"
                self.error = None
                self.revision += 1
            self.registry.mark(row["process_id"], "ready")
            logging.info("host_connected project=%s pid=%s", project_key(self.project), row["process_id"])
        except Exception as error:
            backend.close()
            self.state = "connecting"
            self.error = type(error).__name__
            self.registry.mark(row["process_id"], "connecting", self.error)
            logging.warning("host_connect_failed project=%s pid=%s type=%s", project_key(self.project), row["process_id"], type(error).__name__)

    def identity_row(self):
        """/** @return 当前共享宿主的已登记身份 */"""
        row = self.registry.candidate(self.project)
        if row is None or (row["process_id"], row["created"]) != self.identity:
            raise RuntimeError("HOST_EPOCH_CHANGED")
        return row

    def submit(self, client, operations, label=""):
        """/** @param client 所属客户端 @param operations 操作 @param label 用途 @return 已提交批次 */"""
        with self.lock:
            if self.gateway is None or self.state != "ready":
                raise McpBusinessError({"status": "waiting", "code": "EDITOR_CONNECTING" if self.state == "connecting" else "EDITOR_OFFLINE",
                    "revision": self.view_revision, "retry_after_seconds": 2, "hint": "编辑器接入后重新提交"})
            self.require_current()
            return self.gateway.jobs.submit(client, operations, label)

    def inspect(self, client, batch=None, detail=False, after_revision=None, wait_seconds=0):
        """/** @param client 所属客户端 @param batch 批次 @param detail 详细信息 @param after_revision 上次版本 @param wait_seconds 等待上限 @return 项目与连接状态 */"""
        deadline = time.monotonic() + wait_seconds
        while True:
            with self.progress:
                observed = self.progress_revision
            dialog = self._inspect_dialog()
            if dialog.get("code") == "EDITOR_DIALOG_OPEN" and (batch is None or (self.gateway is not None and batch in self.gateway.jobs.jobs)):
                result = dict(dialog)
                result["next"] = {"tool": "control", "arguments": {"action": "inspect_dialog"}}
                result["host"] = {"process_id": self.identity[0] if self.identity else None, "verified": True}
                if batch is not None and self.gateway is not None:
                    editor = self.gateway.jobs
                    with editor.changed:
                        job = editor.jobs.get(batch)
                        if job is not None and job["owner"] == client:
                            result.update(batch=batch, completed=job["completed"])
                return result
            with self.lock:
                gateway = self.gateway
            if gateway:
                value = gateway.jobs.inspect(client, batch, detail)
            with self.lock:
                if gateway is not self.gateway:
                    continue
                if gateway is None:
                    value = {"revision": 0, "host": {"process_id": None, "verified": False, "exclusive": False},
                        "queued": 0, "pie": False, "activities": 0, "dirty": 0, "asset_occupancy": [],
                        "owned_activities": []}
                    if batch:
                        stored = self.clients.stored_job(batch, client)
                        if stored is None:
                            raise McpBusinessError({"status": "rejected", "code": "BATCH_OWNERSHIP"})
                        value = {"batch": batch, "status": stored["status"], "completed": stored["completed"],
                                 **self.clients.result_view(stored, detail), "next": None}
                if batch is None:
                    if detail and self.catalog.scope_errors:
                        value["tool_scope_errors"] = dict(self.catalog.scope_errors)
                    value["source"] = self.source_state()
                    value["connection"] = self.state
                    value["service"] = "ready"
                    value["hosts"] = self.registry.public()
                    if self.state == "ready" and not value["host"].get("exclusive", False):
                        value.update(status="waiting", code="HOST_HANDOVER_PENDING",
                                     hint="检查同一项目的编辑器进程与登记状态", available=["inspect", "find"])
                    if self.state != "ready":
                        value.update(status=self.state, available=["prepare", "inspect"], next=None, retry_after_seconds=2)
                        value["host"] = {**value["host"], "verified": False}
                        if self.state == "offline":
                            value["host"]["process_id"] = None
                            if gateway is not None and gateway.jobs.shutdown_requested:
                                process_id = gateway.jobs.activity["process_id"]
                                current = process_identity(process_id)
                                same_process = current is not None and self.identity == (process_id, current["created"])
                                value["shutdown"] = {"status": "exit_pending" if same_process else "exited", "process_id": process_id}
                        value["stale"] = gateway is not None
                    if self.state == "ready" and value.get("status") == "ready" and not value["source"]["current"]:
                        value.update(status="update_required", available=["inspect", "recover"],
                            code="TOOLSET_UPDATE_REQUIRED")
                    signature = (value.get("revision", 0), self.revision, self.registry.revision,
                        self.clients.operators.revision, tuple(value["source"].values()))
                    if signature != self.view_signature:
                        self.view_signature = signature
                        self.view_revision += 1
                    value["revision"] = self.view_revision
                revision = value.get("revision", 0)
            if after_revision is None or after_revision != revision or time.monotonic() >= deadline:
                return response(value)
            interval = 0.5 if gateway and gateway.jobs.call_active else 3
            with self.progress:
                if observed == self.progress_revision:
                    self.progress.wait(min(interval, max(0, deadline - time.monotonic())))

    def wake(self):
        """/** @return 唤醒已连接宿主调度 */"""
        with self.lock:
            gateway = self.gateway
        if gateway:
            gateway.jobs.wake()
        self.notify_progress()

    def operator_jobs(self):
        """/** @return 已连接的当前干员任务 */"""
        with self.lock:
            gateway = self.gateway
        if gateway:
            return gateway.jobs.operator_jobs()
        return [{"owner": "@" + owner, "status": "recovering"}
                for owner in self.clients.stored_recovery_owners()]

    def control(self, client, action, batch=None, operator=None, lease_seconds=60, host=None, dialog=None, button=None):
        """/** @param client 所属客户端 @param action 控制动作 @param batch 批次 @return 归属范围内的结果 */"""
        pool = self.clients.operators
        require_control(pool, client, action)
        if action == "inspect_dialog":
            return self._inspect_dialog(force=True)
        if action == "respond_dialog":
            from Tests.Reference.mcp_dialogs import respond_dialog
            pool.require(client)
            row = self.registry.candidate(self.project)
            if row is None:
                raise McpBusinessError({"status": "rejected", "code": "EDITOR_OFFLINE"})
            owned = False
            if self.gateway is not None:
                editor = self.gateway.jobs
                with editor.changed:
                    running = [item for item in editor.jobs.values() if item["status"] == "running"]
                    owned = bool(running) and all(item["owner"] == client for item in running)
            if not owned:
                pool.require(client, level=0)
            RegistryGuard(self.registry, self.project, row["process_id"]).verify()
            with self.dialog_lock:
                result = respond_dialog(row, dialog, button)
                self.dialog_checked_at = 0
            pool.record(client, action, dialog, result=result.get("status", "unknown"))
            return result
        if action == "pause_operator":
            value = pool.pause(client, operator, lease_seconds)
            self.wake()
            return value
        if action == "resume_operator":
            value = pool.resume(client, operator)
            self.wake()
            return value
        if action == "terminate_host":
            pool.record(client, action, host, result="requested")
            try:
                value = self.registry.terminate(self.project, host)
            except Exception as error:
                pool.record(client, action, host, result="failed", code=str(error))
                raise
            pool.record(client, action, host, result=value["status"])
            return value
        with self.lock:
            gateway = self.gateway
        if gateway is None:
            raise McpBusinessError({"status": "waiting", "code": "EDITOR_OFFLINE", "next": None})
        return gateway.jobs.control(client, action, batch)


class McpService:
    """/** 与 UE 生命周期独立的本机服务 */"""

    def __init__(self, projects, registry=None, config_path=None):
        """/** @param projects 项目文件列表 @param registry 进程发现 @return 常驻服务 */"""
        self.registry = registry or HostRegistry(projects)
        self.event_journal = McpEventJournal()
        self.projects = {project_key(path): ProjectRuntime(path, self.registry, self.event_journal) for path in projects}
        self.default = next(iter(self.projects))
    def close(self):
        """/** @return 停止服务调度并保留 UE 进程 */"""
        for context in self.projects.values():
            if context.gateway:
                context.gateway.jobs.detach()
            if context.backend:
                context.backend.close()


class LocalServiceServer(ThreadingHTTPServer):
    """/** 回环端口独占与请求容量保护 */"""

    allow_reuse_address = False
    allow_reuse_port = False
    request_queue_size = 32

    def __init__(self, address, handler):
        self._requests = threading.BoundedSemaphore(32)
        super().__init__(address, handler)

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def process_request(self, request, address):
        request.settimeout(5)
        if not self._requests.acquire(blocking=False):
            try:
                request.settimeout(0.1)
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\nRetry-After: 1\r\nContent-Length: 0\r\n\r\n")
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self._requests.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self._requests.release()


def make_service_server(service, port):
    if port != 0:
        raise ValueError("TEST_PORT_REQUIRED")
    """/** @param service 常驻上下文 @param port 回环端口 @return 本机 HTTP 入口 */"""
    class Handler(BaseHTTPRequestHandler):
        def local_request(self):
            host = urlparse("//" + self.headers.get("Host", ""))
            return host.hostname in {"127.0.0.1", "localhost"} and host.port == self.server.server_address[1] and not self.headers.get("Origin")

        def do_GET(self):
            if not self.local_request():
                self.send_error(403)
                return
            route = urlparse(self.path)
            if route.path == "/health":
                self.send_value(200, {}, {"service": "BBB-MCP", "protocol": 7, "process_id": os.getpid(),
                    "projects": list(service.projects), "default": service.default, "source_version": _loaded_source_version})
                return
            if route.path == "/events" or (route.path.startswith("/projects/") and route.path.endswith("/events")):
                try:
                    query = parse_qs(route.query, strict_parsing=True)
                    after = int(query.get("after", ["0"])[0])
                    limit = int(query.get("limit", ["100"])[0])
                    if set(query) - {"after", "limit"} or any(len(values) != 1 for values in query.values()):
                        raise ValueError("EVENT_QUERY")
                    key = service.default
                    if route.path.startswith("/projects/") and route.path.endswith("/events"):
                        key = route.path[len("/projects/"):-len("/events")].rstrip("/")
                    if len(key) != 16 or any(character not in "0123456789abcdef" for character in key) or key not in service.projects:
                        self.send_error(404)
                        return
                    journal = getattr(service, "event_journal", None)
                    value = journal.read(after, limit, project=key) if journal else {
                        "schema": "ue-mcp-events/v1", "epoch": "", "cursor": 0, "gap": False, "events": []}
                except (ValueError, TypeError):
                    self.send_error(400)
                    return
                self.send_value(200, {}, value)
                return
            mcp_path = route.path
            project_key = service.default
            if mcp_path.startswith("/projects/") and mcp_path.endswith("/mcp"):
                project_key = mcp_path[len("/projects/"):-len("/mcp")]
                mcp_path = "/mcp"
            if mcp_path == "/mcp":
                if project_key not in service.projects:
                    self.send_error(404)
                    return
                self.send_value(405, {"Allow": "POST, DELETE"}, {"error": "SSE_UNSUPPORTED"})
                return
            self.send_error(404)

        def do_POST(self):
            self.dispatch()

        def do_DELETE(self):
            self.dispatch()

        def send_value(self, status, headers, value):
            data = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8") if value is not None else b""
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def dispatch(self):
            route = self.path
            key = service.default
            if route.startswith("/projects/") and route.endswith("/mcp"):
                key = route[len("/projects/"):-len("/mcp")]
                route = "/mcp"
            if route != "/mcp" or not self.local_request() or key not in service.projects:
                self.send_error(403)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= length <= 1048576:
                    self.send_error(413)
                    return
                body = json.loads(self.rfile.read(length)) if length else {}
                if not isinstance(body, dict):
                    raise ValueError("REQUEST_OBJECT")
            except (ValueError, UnicodeError):
                self.send_error(400)
                return
            try:
                self.send_value(*service.projects[key].protocol.handle(self.command, self.headers, body))
            except Exception as error:
                logging.error("request_failed type=%s", type(error).__name__)
                self.send_value(500, {}, {"error": "SERVICE_REQUEST_FAILED"})

        def log_message(self, format, *arguments):
            return

    return LocalServiceServer(("127.0.0.1", port), Handler)
