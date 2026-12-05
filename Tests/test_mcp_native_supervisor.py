import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


ROOT = Path(__file__).resolve().parents[1]
EXECUTABLE = ROOT / "Binaries/BBBMcpSupervisor.exe"


@unittest.skipUnless(sys.platform == "win32" and EXECUTABLE.exists(), "需要已构建的 Windows 原生守护程序")
class NativeSupervisorTests(unittest.TestCase):
    """/** 原生守护程序只接受明确的本机健康身份 */"""

    def probe(self, payload, status=200):
        """/** @param payload 健康响应 @param status HTTP 状态 @return 原生检查退出码 */"""
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(status)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *arguments):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            return subprocess.run([
                str(EXECUTABLE), "--python", sys.executable, "--script",
                str(ROOT / "Scripts/MCP/mcp_service.py"), "--directory", str(ROOT),
                "--port", str(server.server_port), "--once",
            ], timeout=8, creationflags=subprocess.CREATE_NO_WINDOW).returncode
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_healthy_protocol(self):
        self.assertEqual(0, self.probe(json.dumps({"service": "BBB-MCP", "protocol": 6}).encode()))

    def test_rejects_foreign_service(self):
        self.assertEqual(1, self.probe(b'{"service":"other","protocol":6}'))

    def test_rejects_wrong_protocol_type(self):
        self.assertEqual(1, self.probe(b'{"service":"BBB-MCP","protocol":"6"}'))

    def test_rejects_malformed_json(self):
        self.assertEqual(1, self.probe(b'{"service":"BBB-MCP","protocol":6'))

    def test_rejects_http_error(self):
        self.assertEqual(1, self.probe(b'{"service":"BBB-MCP","protocol":6}', 503))

    def test_rejects_oversized_response(self):
        self.assertEqual(1, self.probe(b' ' * 65537))

    def test_rejects_invalid_port(self):
        result = subprocess.run([str(EXECUTABLE), "--port", "65536"], timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(2, result.returncode)

    def test_recovers_with_quoted_paths(self):
        temporary_root = Path(r"E:\BBB_Evac\Saved\temp")
        with tempfile.TemporaryDirectory(prefix="McpNativeRecovery-", dir=temporary_root) as temporary:
            directory = Path(temporary) / "原生守护 路径检查"
            directory.mkdir()
            script = directory / "ensure service.py"
            script.write_text(
                "import json,sys\nfrom pathlib import Path\n"
                "root=Path(sys.argv[sys.argv.index('--directory')+1])\n"
                "(root/'started.tmp').write_text(json.dumps(sys.argv),encoding='utf-8')\n"
                "(root/'started.tmp').replace(root/'started.json')\n",
                encoding="utf-8")
            server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
            port = server.server_port
            server.server_close()
            process = subprocess.Popen([
                str(EXECUTABLE), "--python", sys.executable, "--script", str(script),
                "--directory", str(directory) + "\\", "--port", str(port),
            ], creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                report = directory / "started.json"
                deadline = time.monotonic() + 8
                while not report.exists() and time.monotonic() < deadline:
                    if process.poll() is not None:
                        self.fail("原生守护进程提前退出")
                    time.sleep(0.05)
                self.assertTrue(report.exists())
                arguments = json.loads(report.read_text(encoding="utf-8"))
                self.assertEqual(str(script), arguments[0])
                self.assertEqual("--ensure", arguments[1])
                self.assertEqual(str(directory) + "\\", arguments[3])
                self.assertEqual(str(port), arguments[5])
            finally:
                process.terminate()
                process.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
