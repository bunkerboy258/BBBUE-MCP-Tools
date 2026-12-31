import os
from pathlib import Path
import secrets
import socket
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Scripts"))
from MCP import mcp_service
from MCP.mcp_call import McpSession
from MCP.mcp_host_registry import project_key

BIN = Path(os.environ.get("BBB_TEST_BIN", ROOT / "Binaries"))


@unittest.skipUnless((BIN / "BBBMcpService.exe").is_file(), "原生服务待构建")
class SupervisorTests(unittest.TestCase):
    def test_enrollment_crash_recovery_and_stop(self):
        import ctypes
        import psutil
        with tempfile.TemporaryDirectory() as temp, patch.object(mcp_service, "NATIVE_DIRECTORY", BIN):
            with socket.socket() as reserve:
                reserve.bind(("127.0.0.1", 0))
                port = reserve.getsockname()[1]
            url = f"http://127.0.0.1:{port}/mcp"
            directory = Path(temp) / "service"
            project = Path(temp) / "Game.uproject"
            project.write_text("{}")
            parent = None
            try:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    results = list(pool.map(lambda _: mcp_service.ensure_service(project, port, directory=directory), range(2)))
                first = results[0]["process_id"]
                self.assertEqual(first, results[1]["process_id"])
                child = psutil.Process(first)
                self.assertEqual(Path(child.exe()), BIN / "BBBMcpService.exe")
                parent = child.parent()
                self.assertEqual(Path(parent.exe()), BIN / "BBBMcpSupervisor.exe")
                self.assertIn(str(directory / "native.json"), parent.cmdline())
                key = secrets.token_hex(24)
                with McpSession(url, 5, client_key=key) as client:
                    state = client.inspect_tasks()
                    self.assertEqual(state["connection"], "offline")
                child.terminate()
                child.wait(5)
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    try:
                        current = mcp_service.service_health(url)
                    except OSError:
                        time.sleep(0.1)
                        continue
                    if current["process_id"] != first:
                        break
                else:
                    self.fail("SUPERVISOR_RESTART")
                with McpSession(url, 5, client_key=key) as client:
                    self.assertTrue(client._identity_recovered)
                    self.assertEqual(client.inspect_tasks()["service"], "ready")
                other = Path(temp) / "Other" / "Other.uproject"
                other.parent.mkdir()
                other.write_text("{}")
                health = mcp_service.ensure_service(other, port, directory=directory)
                self.assertEqual(current["process_id"], health["process_id"])
                self.assertEqual(health["indexed"], {project_key(project):None,project_key(other):None})
                kernel = ctypes.WinDLL("kernel32")
                kernel.OpenEventW.restype = ctypes.c_void_p
                signal = ctypes.c_void_p(kernel.OpenEventW(2, False, "Local\\BBBMcpStop_" + str(health["process_id"])))
                self.assertTrue(signal)
                try:
                    self.assertTrue(kernel.SetEvent(signal))
                finally:
                    kernel.CloseHandle(signal)
                self.assertEqual(parent.wait(5), 0)
            finally:
                if parent is not None and parent.is_running() and str(directory / "native.json") in parent.cmdline():
                    children = parent.children()
                    parent.terminate()
                    parent.wait(5)
                    for worker in children:
                        if worker.is_running() and Path(worker.exe()) == BIN / "BBBMcpService.exe":
                            worker.terminate()
                            worker.wait(5)


if __name__ == "__main__":
    unittest.main()
