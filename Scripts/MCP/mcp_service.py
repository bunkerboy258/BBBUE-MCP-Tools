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
import os
import subprocess
import socket
import threading
import time
from urllib.parse import urlparse
from urllib.request import Request, build_opener, ProxyHandler

from MCP.mcp_source_version import install_source_loader

install_source_loader()

from BBBMcpCapabilities import TOOL_DOMAINS, ToolCatalog, source_index
from MCP.mcp_host_registry import atomic_json, private_directory, project_key, service_directory
from MCP.mcp_project_host import project_identity
from MCP.mcp_source_version import source_version

_loaded_source_version = source_version()


def configuration(project_file=None, port=8000, directory=None):
    """/** @param project_file 首次接入项目 @param port 服务端口 @param directory 配置目录 @return 当前配置 */"""
    directory = private_directory(directory or service_directory())
    path = directory / "service.json"
    if path.is_symlink():
        raise ValueError("SERVICE_CONFIG_LINK")
    exists = path.exists()
    value = json.loads(path.read_text(encoding="utf-8")) if exists else {"port": port, "projects": []}
    changed = not exists
    if project_file is not None:
        project = str(Path(project_file).resolve())
        if not Path(project).is_file() or Path(project).suffix.lower() != ".uproject":
            raise ValueError("PROJECT_FILE_REQUIRED")
        if project_identity(project) not in {project_identity(item) for item in value["projects"]}:
            value["projects"].append(project)
            changed = True
    if not value["projects"] or value["port"] != port:
        raise ValueError("SERVICE_CONFIGURATION_REQUIRED")
    if changed:
        atomic_json(path, value)
    return value


def service_health(url):
    """/** @param url 本机 MCP 地址 @return 已验证服务的公开身份 */"""
    endpoint = urlparse(url)
    opener = build_opener(ProxyHandler({}))
    with opener.open(Request(endpoint._replace(path="/health", query="", fragment="").geturl()), timeout=2) as response:
        value = json.load(response)
    if value.get("service") != "BBB-MCP" or value.get("protocol") != 7:
        raise RuntimeError("SERVICE_HANDOVER_REQUIRED")
    return value


@contextmanager
def service_lock(directory, port):
    """/** @param directory 用户配置目录 @param port 服务端口 @return 串行化服务启动与项目登记 */"""
    import hashlib
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    key = hashlib.sha256((str(Path(directory).resolve()) + ":" + str(port)).encode()).hexdigest()
    handle = kernel.CreateMutexW(None, False, "Local\\BBBMcpServiceStart_" + key)
    if not handle:
        raise RuntimeError("SERVICE_START_LOCK_FAILED")
    acquired = kernel.WaitForSingleObject(handle, 30000) in {0, 0x80}
    try:
        if not acquired:
            raise RuntimeError("SERVICE_START_WAITING")
        yield
    finally:
        if acquired:
            kernel.ReleaseMutex(handle)
        kernel.CloseHandle(handle)


NATIVE_DIRECTORY = Path(__file__).resolve().parents[2] / "Binaries"


def ensure_service(project_file=None, port=8000, timeout=15, directory=None, refresh=False):
    """/** @return 当前项目已登记的原生服务身份 */"""
    directory = Path(directory or service_directory()).resolve()
    with service_lock(directory, port):
        return _ensure_service(project_file, port, timeout, directory, refresh)


def _ensure_service(project_file, port, timeout, directory, refresh):
    from MCP.mcp_native_catalog import publish_manifest
    url = f"http://127.0.0.1:{port}/mcp"
    key = project_key(project_file) if project_file else None
    health = None
    try:
        health = service_health(url)
    except Exception:
        try:
            with socket.socket() as probe:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                probe.bind(("127.0.0.1", port))
        except OSError as error:
            raise RuntimeError("SERVICE_HANDOVER_REQUIRED: port unavailable") from error
    if health and not refresh and (not key or key in health["projects"]) and health["source_version"] == _loaded_source_version:
        return health
    binaries = NATIVE_DIRECTORY
    supervisor = binaries / "BBBMcpSupervisor.exe"
    if not health and not (supervisor.is_file() and (binaries / "BBBMcpService.exe").is_file()):
        raise RuntimeError("NATIVE_BUILD_REQUIRED: Start-BBBMcpService.ps1")
    config = configuration(project_file, port, directory)
    manifest = publish_manifest(config, directory, _loaded_source_version, CachedCatalog, project_file if refresh else None)
    expected = {item["key"]:item.get("host") for item in json.loads(manifest.read_text("utf8"))["projects"]}
    process = None
    if not health:
        process = subprocess.Popen([supervisor, "--manifest", manifest, "--port", str(port)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        threading.Thread(target=process.wait, daemon=True, name="BBB-MCP-supervisor").start()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            health = service_health(url)
        except OSError:
            if process and process.poll() not in (None, 0):
                raise RuntimeError("SERVICE_START_FAILED: supervisor-native.log")
        else:
            if health["source_version"] == _loaded_source_version and health.get("indexed") == expected:
                return health
        time.sleep(0.1)
    raise RuntimeError("PROJECT_ENROLLMENT_WAITING")


class CachedCatalog(ToolCatalog):
    """/** 编辑器暂时离线时继续提供上次核验的工具目录 */"""

    def __init__(self, path):
        """/** @param path 已核验契约快照 @return 可离线查询的目录 */"""
        self.path = Path(path)
        self.tools = {}
        self.scope_errors = {}
        self.backend = None
        if self.path.exists():
            try:
                value = json.loads(self.path.read_text(encoding="utf-8"))
                current = value.get("source") == _loaded_source_version
                for contract in value["tools"].values():
                    definition = contract["definition"]
                    if not current and definition in TOOL_DOMAINS and definition.startswith("BBB") and contract["name"] not in source_index(definition)["public_tools"]:
                        continue
                    self.add(contract, verified_dependencies=current and isinstance(contract.get("dependencies"), list))
                self.version()
            except (OSError, ValueError, KeyError, TypeError):
                self.tools = {}
                logging.warning("catalog_snapshot_invalid")

    def install(self, catalog, backend):
        """/** @param catalog	已解析目录 @param backend	登记宿主 @return 已更新服务快照 */"""
        version = catalog.version()
        snapshot = {}
        for identity, contract in catalog.tools.items():
            definition = contract["definition"]
            if definition in TOOL_DOMAINS and definition.startswith("BBB") and contract["name"] not in source_index(definition)["public_tools"]:
                continue
            snapshot[identity] = contract
        stamp = _loaded_source_version if getattr(backend, "loaded_source_version", None) == _loaded_source_version else None
        atomic_json(self.path, {"tools": snapshot, "version": version, "source": stamp})
        self.tools = catalog.tools
        self.scope_errors = catalog.scope_errors
        self.backend = backend
        self._search_cache = None
        self._version_cache = version


def main():
    """/** @return 启动当前用户的独立 MCP 服务 */"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-file")
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--ensure", required=True, action="store_true")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    print(json.dumps(ensure_service(args.project_file, args.port, directory=args.directory, refresh=args.refresh)))


if __name__ == "__main__":
    main()
