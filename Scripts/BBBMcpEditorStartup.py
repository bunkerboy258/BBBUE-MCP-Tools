import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import threading
import time
from urllib.request import build_opener, ProxyHandler

import unreal

from MCP.mcp_source_version import install_source_loader

install_source_loader()

from MCP.mcp_host_registry import publish_host, write_host, project_key, HostRegistry


_startup = None
_single_editor_mutex = None
_pending_tick = None
_next_attempt = 0.0


def _acquire_single_editor_mutex(project_file):
    """/** @param project_file 项目文件 @return 项目级单编辑器互斥句柄，已被其他实例持有时返回 None */"""
    if os.name != "nt":
        return True
    normalized = os.path.normcase(str(Path(project_file).resolve()))
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.CreateMutexW(None, False, "Local\\BBBMcpSingleEditor_" + digest)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:
        kernel32.CloseHandle(handle)
        return None
    return handle


def _is_automated_editor_launch(command):
    """/** @param command 编辑器命令行 @return 是否为脚本或 AI 拉起的自动化/无头副本 */"""
    return re.search(r'(?:^|\s)-(?:Unattended|NullRHI|RenderOffscreen|BBBMcpServicePort=|BBBMcpHostRole=)', command, re.I) is not None


def _argument(command, name, default):
    """/** @param command 启动参数 @param name 参数名称 @param default 默认值 @return 完整参数值 */"""
    match = re.search(r'(?:^|\s)-' + re.escape(name) + r'=(?:"([^"\r\n]+)"|([^\s"]+))', command, re.I)
    if match is not None:
        return match.group(1) or match.group(2)
    return default


def _port_available(port):
    """/** @param port 需要核验的本机端口 @return 当前可绑定的端口 */"""
    candidates = [port]
    if port == 0:
        start = 54000 + secrets.randbelow(6000)
        candidates.extend(54000 + (start - 54000 + offset) % 6000 for offset in range(128))
    last_error = None
    for candidate in candidates:
        try:
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", candidate))
                return probe.getsockname()[1]
        except OSError as error:
            last_error = error
    raise last_error


def _heartbeat(state):
    """/** @param state 本次编辑器接入状态 @return 持续登记并在服务恢复后重新接入 */"""
    opener = build_opener(ProxyHandler({}))
    delay = 2
    while True:
        try:
            write_host(state["registration"])
            try:
                with opener.open(state["endpoint"].replace("/mcp", "/health"), timeout=2) as response:
                    health = json.load(response)
                if health.get("service") != "BBB-MCP" or health.get("protocol") != 7:
                    raise RuntimeError("SERVICE_HANDOVER_REQUIRED")
                registration = state["registration"]
                if health.get("indexed", {}).get(project_key(registration["project_file"])) != HostRegistry.host_id(registration):
                    raise RuntimeError("HOST_INDEX_REQUIRED")
            except Exception:
                command = [state["python"], "-B", str(Path(__file__).parent / "MCP/mcp_service.py"),
                           "--ensure", "--refresh", "--project-file", state["registration"]["project_file"], "--port", str(state["port"])]
                result = subprocess.run(command, capture_output=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
                if result.returncode:
                    raise RuntimeError("SERVICE_START_FAILED")
            state["status"] = "registered"
            state["error"] = None
            delay = 5
        except Exception as error:
            state["status"] = "reconnecting"
            state["error"] = str(error) if isinstance(error, RuntimeError) else type(error).__name__
            delay = min(30, delay * 2)
        time.sleep(delay)


def _report_state(delta):
    """/** @param delta 编辑器帧间隔 @return 在主线程报告接入状态变化 */"""
    state = _startup
    signature = (state["status"], state.get("error"))
    if signature == state.get("reported"):
        return
    state["reported"] = signature
    message = "[BBBMcpEditorStartup]PID {} {} {}".format(os.getpid(), state["status"], state.get("error") or state["endpoint"])
    if state.get("error"):
        unreal.log_warning(message)
        return
    unreal.log(message)


def _retry_registration(delta):
    """/** @param delta 帧间隔 @return 原登记进程退出后由主线程重试接入 */"""
    global _pending_tick, _next_attempt
    now = time.monotonic()
    if now < _next_attempt:
        return
    _next_attempt = now + 3
    try:
        if start_editor_mcp()["status"] == "waiting":
            return
    except Exception as error:
        unreal.log_error("[BBBMcpEditorStartup]接入失败 " + str(error))
    unreal.unregister_slate_post_tick_callback(_pending_tick)
    _pending_tick = None


def start_editor_mcp():
    """
    /**
     * 将正常打开的编辑器登记到独立常驻服务
     * @return 当前接入状态 测试宿主由所属调度登记
     */
    """
    global _startup, _single_editor_mutex, _pending_tick, _next_attempt
    command = unreal.SystemLibrary.get_command_line()
    if _argument(command, "run", None) is not None or re.search(r'(?:^|\s)-(?:game|server)(?:\s|$)', command, re.I):
        return {"status": "skipped"}
    if _startup is not None:
        return {"status": _startup["status"], "endpoint": _startup["endpoint"]}
    from BBBMcpBootstrap import register_mcp_toolsets

    if _pending_tick is None:
        register_mcp_toolsets()
    if not hasattr(unreal, "BBBMcpEditorStartupLibrary"):
        raise RuntimeError("MCP_STARTUP_NATIVE_LIBRARY_REQUIRED")
    identity = json.loads(unreal.BBBMcpEditorStartupLibrary.inspect_private_backend())
    if identity.get("commandlet"):
        return {"status": "skipped"}
    if identity["process_id"] != os.getpid():
        raise RuntimeError("MCP_STARTUP_PROCESS_IDENTITY")
    project_file = Path(identity["project_file"]).resolve()
    editor = Path(identity["editor_path"]).resolve()
    if not project_file.is_file() or project_file.suffix.lower() != ".uproject" or not editor.is_file() or editor.name != "UnrealEditor.exe":
        raise RuntimeError("MCP_STARTUP_PROJECT_IDENTITY")
    mutex = _single_editor_mutex or _acquire_single_editor_mutex(project_file)
    if mutex is None:
        if _is_automated_editor_launch(command):
            unreal.log_error("[BBBMcpEditorStartup] 项目已有共享宿主，重复启动退出 PID {}".format(os.getpid()))
            unreal.SystemLibrary.quit_editor()
            return {"status": "rejected", "code": "DUPLICATE_EDITOR_FORBIDDEN"}
        if _pending_tick is None:
            unreal.log_warning("[BBBMcpEditorStartup] 等待原宿主退出 PID {}".format(os.getpid()))
            _next_attempt = time.monotonic() + 3
            _pending_tick = unreal.register_slate_post_tick_callback(_retry_registration)
        return {"status": "waiting", "code": "HOST_HANDOVER_PENDING"}
    _single_editor_mutex = mutex
    port = int(_argument(command, "BBBMcpServicePort", "8000"))
    if not 1 <= port <= 65535:
        raise RuntimeError("MCP_STARTUP_OPTIONS")
    python = _argument(command, "BBBMcpServicePython", shutil.which("python"))
    if not python or not Path(python).is_file():
        raise RuntimeError("MCP_STARTUP_RUNTIME_REQUIRED")
    key = secrets.token_hex(16)
    backend_port = _port_available(0)
    backend = json.loads(unreal.BBBMcpEditorStartupLibrary.start_private_backend(backend_port, key))
    if not backend.get("success") or not backend.get("owned") or not backend.get("running"):
        raise RuntimeError(backend.get("error", "MCP_STARTUP_BACKEND_FAILED"))
    registration = publish_host(project_file, backend["backend_url"])
    _startup = {"status": "starting", "endpoint": "http://127.0.0.1:{}/mcp".format(port),
                "port": port, "python": str(Path(python).resolve()), "registration": registration}
    _startup["tick"] = unreal.register_slate_post_tick_callback(_report_state)
    threading.Thread(target=_heartbeat, args=(_startup,), daemon=True, name="BBB-MCP-registration").start()
    unreal.log("[BBBMcpEditorStartup]登记开始 PID {}".format(os.getpid()))
    return {"status": "starting", "endpoint": _startup["endpoint"]}
