"""在临时目录中模拟编辑器通信和进程重启。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import socket
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
from unittest.mock import patch

from benchmark_mcp_memory import ClientRegistry, McpBusinessError, McpSession, ToolCatalog, measure, start, write_catalog
from MCP.mcp_host_registry import process_identity, project_key
from MCP.mcp_result import decode_tool_result

DESCRIPTION = ("a" * 865) + '检查 🎬 "动画" \\ 路径\n'


@contextmanager
def backend(folder):
    operations = []
    activity = dict(process_id=os.getpid(), project_root=str(folder.resolve()), source_version="isolation", disk_version="isolation",
                    dirty_packages=[], activities=[], pie_active=False, host_instance="fixture-1")

    class Endpoint(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def handle(self):
            try:
                super().handle()
            except ConnectionResetError:
                pass

        def log_message(self, *args):
            pass

        def do_POST(self):
            message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            method = message["method"]
            if method == "notifications/initialized":
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if method == "initialize":
                value = {"protocolVersion": "2025-11-25"}
            else:
                assert method == "tools/call"
                params = message["params"]
                if params["name"] == "list_toolsets":
                    text = "".join(f"- PythonTypes.{name}_0x1234abcd: tools\n" for name in
                                   ["BBBMcpTaskToolset", "BBBGenericEditorToolset", "BBBAnimationMigrationToolset",
                                    "BBBSkeletonMigrationToolset", "AssetToolset", "BBBAssetMaintenanceToolset", "BlueprintToolset",
                                    "EditorAppToolset", "ObjectToolset", "BBBBlueprintGraphToolset", "BBBMcpRuntimeToolset"])
                else:
                    assert params["name"] == "call_tool"
                    detail = params["arguments"]
                    name = detail["tool_name"]
                    if name == "inspect_editor_activity":
                        text = json.dumps(activity)
                    else:
                        operations.append(detail)
                        args = detail["arguments"]
                        if name == "inspect_sequence_channels":
                            text = json.dumps({"items": detail["arguments"]["sequence_paths"]})
                            if args["sequence_paths"] == ["/Game/Large"]:
                                text = json.dumps({"items": [{"id": i, "description": DESCRIPTION, "success": i != 1998}
                                                             for i in range(2000)]})
                        elif name == "inspect_blueprint_graph":
                            text = json.dumps({"snapshot":"snapshot-A", "view":args["view"]})
                        elif name == "start_pie_character_motion_capture":
                            activity["activities"] = [{"id":"capture:test"}]
                            text = '{"status":"pending"}'
                        elif name == "IsPIERunning":
                            text = json.dumps(activity["pie_active"])
                        elif name == "probe_pie_character_animation_runtime":
                            text = json.dumps({"success":not activity.get("fail_probe"), "code":"SAMPLE_FAILED"})
                        elif name == "profile_scene_gpu":
                            state = {"prepare":"prepared", "capture":"requested", "restore":"restored"}
                            text = json.dumps({"status":state[args["action"]]})
                        elif name == "SaveAsset":
                            activity["dirty_packages"].append(args["assetPath"])
                            text = '{"success":true}'
                        elif name in ("StartPIE", "StopPIE"):
                            activity["pie_active"] = name == "StartPIE"
                            activity["pie_generation"] = activity.get("pie_generation", 0) + 1
                            text = '{"success":true}'
                        elif name == "request_editor_shutdown":
                            text = json.dumps({"status": "shutdown_requested", **args})
                        elif name == "inspect_asset_properties":
                            text = json.dumps({"assets": [{"assetPath": p + "." + p.rsplit("/", 1)[1],
                                "classPath": "Engine.Blueprint", "propertyErrors": {},
                                "properties": {"status": "BS_UP_TO_DATE" if activity.get("compiled") else "BS_DIRTY"}}
                                for p in args["asset_paths"]]})
                        elif name == "CompileBlueprint":
                            activity["compiled"] = True
                            text = '{"success":true}'
                        elif name == "GetPropertySchema":
                            text = json.dumps({"Weight": {"type": "number"}, "Source": {"type": "object",
                                               "properties": {"refPath": {"type": "string"}}}})
                        elif name == "SetProperties":
                            activity["values"] = json.loads(args["values"])
                            activity["dirty_packages"].append("/Game/Target")
                            text = '{"success":true}'
                        elif name == "GetProperties":
                            text = json.dumps(activity["values"])
                        elif name == "resave_assets":
                            paths = args["asset_paths"]
                            if "/Game/Failure" in paths and not activity.get("allow_retry"):
                                text = '{"resaved":[]}'
                            else:
                                activity["dirty_packages"] = [p for p in activity["dirty_packages"] if p not in paths]
                                text = json.dumps({"resaved": paths})
                        else:
                            text = json.dumps({"packages": []})
                value = {"content": [{"type": "text", "text": text}]}
            body = json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": value}).encode()
            self.send_response(200)
            self.send_header("Mcp-Session-Id", "fixture")
            if method == "tools/call" and params["name"] == "call_tool" and name == "inspect_sequence_channels":
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                frame = b': heartbeat\r\n\r\ndata: {"jsonrpc":"2.0","method":"notifications/progress"}\n\ndata: ' + body + b"\r\n\r\n"
                parts = [frame[:2], frame[2:83], frame[83:-3], frame[-3:]]
                self.wfile.write(b"".join(b"%x\r\n" % len(block) + block + b"\r\n" for block in parts) + b"0\r\n\r\n")
                return
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    project = folder / "Fixture.uproject"
    project.write_text("{}", encoding="utf8")
    with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
        port = server.server_port
        entry = dict(process_identity(os.getpid()), project_file=str(project), role="editor",
                     backend_url=f"http://127.0.0.1:{port}/bbb-mcp-" + "b" * 32)
        record = folder / "Saved" / "McpState" / "hosts" / f"{os.getpid()}.json"
        record.parent.mkdir(parents=True)
        record.write_text(json.dumps(entry), encoding="utf8")
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield project, operations, activity
        finally:
            server.shutdown()
            worker.join()


def invoke(session, arguments):
    return decode_tool_result(session._post("tools/call", {"name": "run", "arguments": arguments,
                                                          "_meta": {"bbb/request_id": "stable"}}))


def expect(code, action):
    try:
        action()
    except McpBusinessError as exc:
        assert exc.value["code"] == code, exc.value
    else:
        raise AssertionError(code)


def check_project_isolation(folder, catalog, url, key, batch):
    other = folder / "Another project"
    other.mkdir()
    project = other / "Second.uproject"
    project.write_text("{}", encoding="utf8")
    identity = project_key(project)
    registry = ClientRegistry(state_path=other / "state.sqlite", project_key=identity)
    registry.close()
    write_catalog(other / "index.sqlite", catalog, identity, "isolation")
    manifest = folder / "manifest.json"
    config = json.loads(manifest.read_text("utf8"))
    config["projects"].append({"key": identity, "catalog": str(other / "index.sqlite"),
                               "state": str(other / "state.sqlite"), "file": str(project)})
    temporary = folder / "updated.json"
    temporary.write_text(json.dumps(config), encoding="utf8")
    temporary.replace(manifest)
    time.sleep(.55)
    with McpSession(url.replace("/mcp", f"/projects/{identity}/mcp"), 10, client_key=key, task="隔离核验") as peer:
        assert not peer._identity_recovered
        expect("BATCH_OWNERSHIP", lambda: peer.request("inspect", {"batch": batch}))
        expect("RESULT_UNAVAILABLE", lambda: peer.request("inspect", {"result": batch, "view": "full"}))
        assert peer.inspect_tasks()["status"] == "offline"


def benchmark(binary, snapshot, folder):
    assert binary.name == "BBBMcpSupervisorFixture.exe"
    with backend(folder) as (project, operations, activity):
        catalog = object.__new__(ToolCatalog)
        catalog.tools = json.loads(snapshot.read_text("utf-8"))["tools"]
        catalog.scope_errors = {}
        catalog.backend = None
        write_catalog(folder / "index.sqlite", catalog, project_key(project), "isolation")
        registry = ClientRegistry(state_path=folder / "state.sqlite", project_key=project_key(project))
        key = registry.connect()
        registry.close()
        args = {"tool": "editor.inspect_dirty_packages"}
        with start(binary, folder, project) as (url, proc):
            with McpSession(url, 10, client_key=key, task="模拟读取") as client:
                state = client.inspect_tasks()
                assert state.get("host", {}).get("verified"), state
                assert state["source"]["current"] and state["hosts"][0]["state"] == "ready", state
                result = invoke(client, args)
                assert result["status"] == "completed" and result["results"] == [{"packages": []}], result
                assert invoke(client, args) == result
                assert client.request("inspect", {"batch": result["batch"]}) == result
                assert len(operations) == 1
                check_project_isolation(folder, catalog, url, key, result["batch"])
                assert invoke(client, args) == result
                measure(proc, "two-projects")
                expect("REQUEST_ID_REUSED", lambda: invoke(client, dict(args, await_seconds=0)))
                expect("ARGUMENT_INVALID", lambda: client.request("run", dict(args, args={"bogus": 1})))
                with McpSession(url, 10, client_key="z" * 48, task="独立读取") as peer:
                    expect("BATCH_OWNERSHIP", lambda: peer.request("inspect", {"batch": result["batch"]}))
                durations = []
                for _ in range(100):
                    begin = time.perf_counter()
                    reply = client.request("run", args)
                    assert reply["status"] == "completed", reply
                    durations.append((time.perf_counter() - begin) * 1000)
                measurement = measure(proc, "run", durations)
                assert measurement["processes"] == 2
                activity["source_version"] = "stale"
                reply = client.request("run", args)
                assert reply.get("code") == "TOOLSET_UPDATE_REQUIRED", reply
                assert len(operations) == 101
            child, = proc.children()
            assert Path(child.exe()) == binary.with_name("BBBMcpServiceFixture.exe").resolve()
            child.terminate()
            child.wait(5)
            for _ in range(150):
                if proc.children():
                    with socket.socket() as sock:
                        if sock.connect_ex(("127.0.0.1", int(url.split(":")[-1].split("/")[0]))) == 0:
                            break
                time.sleep(.02)
            else:
                raise AssertionError("SUPERVISOR_TIMEOUT")
            with McpSession(url, 10, client_key=key, task="守护恢复") as client:
                assert invoke(client, args) == result
                assert len(operations) == 101
                measure(proc, "recovered")
                activity["source_version"] = "isolation"
                channel = "skeleton_migration.inspect_sequence_channels"
                paths = ["/Game/Example_" + str(i) for i in range(131)]
                chain = [{"id": "a", "tool": channel, "arguments": {"sequence_paths": paths[:2]}},
                         {"tool": channel, "arguments": {"sequence_paths": [{"$ref": "a.items.1"}]}}]
                pair = client.request("run", {"operations": chain})
                assert pair["results"] == [{"items": paths[:2]}, {"items": paths[1:2]}], pair
                ref = {"$result": pair["batch"], "step": 1, "path": ["items"]}
                replay = client.request("run", {"tool": channel, "args": {"sequence_paths": ref}})
                assert replay["results"] == pair["results"][1:], replay
                size = len(operations)
                expect("EARLIER_STEP_REQUIRED", lambda: client.request("run", {"operations": chain[::-1]}))
                with McpSession(url, 10, client_key="x" * 48, task="归属测试") as peer:
                    expect("RESULT_UNAVAILABLE", lambda: peer.request("run", {"tool": channel, "args": {"sequence_paths": ref}}))
                assert len(operations) == size
                chunks = client.request("run", {"workflow": "animation.channels", "args": {"sequence_paths": paths}})
                assert chunks["status"] == "completed" and chunks["completed"] == 3, chunks
                assert [item for part in chunks["results"] for item in part["items"]] == paths
                assert [len(op["arguments"]["sequence_paths"]) for op in operations[size:]] == [64, 64, 3]
                page = client.request("inspect", {"result": chunks["batch"], "view": "items", "offset": 62, "limit": 2})
                assert page == {"total": 64, "offset": 62, "items": paths[62:64]}, page
                summary = client.request("inspect", {"result": chunks["batch"], "step": 2, "view": "summary"})
                assert summary == {"items": 3}, summary
                item = client.request("inspect", {"result": chunks["batch"], "step": 1, "view": "full", "path": ["items", 0]})
                assert item == {"value": paths[64]}, item
                assert len(list(__import__("MCP.mcp_pipeline",fromlist=["routines"]).routines(catalog.tools))) == 12
                try:
                    client.request("run",{"tool":"skeleton_migration.inspect_sequence_channels","args":{}})
                except McpBusinessError as error:
                    assert error.value["needs"] == [{"path":"/args/sequence_paths","rule":"required"}], error.value
                else:
                    raise AssertionError("ARGUMENT_INVALID")
                exact = client.request("find", {"tool":"runtime.verify"})
                assert exact["steps"][0] == "app.StartPIE", exact
                def workflow(name, inputs=None):
                    return client.request("run", {"workflow":name, "args":inputs or {}, "await_seconds": 5})
                graph = workflow("blueprint.inspect", {"graph_path":"/Game/Actor.Actor:EventGraph"})
                assert graph["status"] == "completed" and graph["completed"] == 2, graph
                assert operations[-1]["arguments"]["expected_snapshot"] == "snapshot-A"
                preview = workflow("asset.move", {"moves":[{"source":"/Game/A","destination":"/Game/B"}]})
                assert preview["status"] == "completed" and preview["completed"] == 1, preview
                assert operations[-1]["arguments"]["dry_run"] is True
                for name in ("runtime.verify","runtime.profile"):
                    finished = workflow(name)
                    assert finished["status"] == "completed" and not activity["pie_active"], finished
                capture = client.request("run", {"workflow":"runtime.capture","await_seconds":0.4,
                     "args":{"camera_offset":[1,2,3],"file_prefix":"isolated"}})
                assert capture["status"] == "queued", capture
                assert client.inspect_tasks()["owned_activities"] == ["capture:test"]
                with McpSession(url, 5, client_key="t"*48, task="采样间读") as peer:
                    assert peer.inspect_tasks()["owned_activities"] == []
                    assert peer.request("run",args)["status"] == "completed"
                activity["activities"] = []
                assert client.wait_batch(capture["batch"],5)["status"] == "completed"
                assert not activity["pie_active"]
                activity["fail_probe"] = True
                failed = workflow("runtime.verify")
                assert failed["code"] == "SAMPLE_FAILED" and not activity["pie_active"], failed
                activity["fail_probe"] = False
                measure(proc, "workflow")
                size = len(operations)
                def find(index):
                    with McpSession(url, 10, client_key=f"peer{index:032d}") as peer:
                        times = []
                        for tool in list(catalog.tools)[index:1024:16]:
                            begin = time.perf_counter()
                            assert peer.request("find", {"tool": tool})["id"] == tool
                            times.append((time.perf_counter() - begin) * 1000)
                        return times
                with ThreadPoolExecutor(16) as pool:
                    durations = sum(pool.map(find, range(16)), [])
                measure(proc, "connected-16", durations)
                def save(path):
                    return client.request("run", {"tool": "asset.save_asset", "args": {"assetPath": path}})
                activity["dirty_packages"] = ["/Game/Unrelated"]
                expect("ASSET_SCOPE_REQUIRED", lambda: save("bad"))
                saved = save("/Game/First")
                assert saved["status"] == "completed", saved
                assert saved["proof"] == {"saved": ["/Game/First"], "compiled": ["/Game/First"], "readback": True}, saved
                assert activity["dirty_packages"] == ["/Game/Unrelated"]
                fail = save("/Game/Failure")
                assert fail["status"] == "failed" and fail["code"] == "SAVE_RESULT_INCOMPLETE", fail
                expect("ASSET_SAVE_REQUIRED", lambda: client.control_task("cancel",batch=fail["batch"]))
                overview = client.inspect_tasks()
                assert overview["asset_occupancy_count"] == 1 and overview["asset_occupancy"][0]["packages"] == ["/Game/Failure"], overview
                assert overview["next"]["arguments"]["batch"] == fail["batch"]
                second = save("/Game/Second")
                assert second["status"] == "completed" and second["proof"]["saved"] == ["/Game/Second"], second
                assert activity["dirty_packages"] == ["/Game/Unrelated", "/Game/Failure"]
                query = {"instance": "/Game/Target", "limit": 1}
                first = client.request("run", {"tool": "object.list_properties", "args": query})["results"][0]
                assert first["properties"]["Source"]["format"] == "unreal-object-path"
                last = client.request("run", {"tool": "object.list_properties", "args": {**query, **first["next_page"]}})
                assert list(last["results"][0]["properties"]) == ["Weight"]
                changed = client.request("run", {"tool": "object.set_properties", "args": {
                    "instance": "/Game/Target", "values": {"Weight": 0.5, "Source": "/Game/Original"}}})
                assert changed["status"] == "completed" and changed["proof"]["saved"] == ["/Game/Target"], changed
                assert activity["values"]["Source"] == {"refPath": "/Game/Original.Original"}
                measure(proc, "save")
                report = client.request("run", {"tool": channel, "args": {"sequence_paths": ["/Game/Large"]}})
                assert report.get("result") == report["batch"] and "results" not in report, str(report)[:250]
                errors = client.request("inspect", {"result": report["batch"], "view": "exceptions", "fields": ["id"]})
                assert errors == {"total": 1, "offset": 0, "items": [{"id": 1998}]}, errors
                page = client.request("inspect", {"result": report["batch"], "path": ["items", 1999, "description"], "view": "full"})
                assert page["value"] == DESCRIPTION
                step = {"$result":report["batch"],"path":["items",1999,"description"]}
                referenced = client.request("run", {"tool":channel,"args":{"sequence_paths":[step]}})
                assert referenced["results"][0]["items"] == [DESCRIPTION], referenced
                expect("ARGUMENT_TOO_LARGE", lambda: client.request("run", {"tool":channel,
                       "args":{"sequence_paths":{"$result":report["batch"],"path":["items"]}}}))
                assert not list((folder / "Saved/temp/McpResults").glob("*.part"))
                measure(proc, "large-input")
                size = len(operations)
        with start(binary, folder, project) as (url, proc):
            with McpSession(url, 10, client_key=key, task="重连核验") as client:
                assert client.recovery["next"]["arguments"]["batch"] == fail["batch"]
                assert invoke(client, args) == result
                assert len(operations) == size
                activity["allow_retry"] = True
                with McpSession(url, 10, client_key="x" * 48, task="归属验证") as peer:
                    expect("OPERATOR_LEVEL_REQUIRED", lambda: peer.control_task("recover", batch=fail["batch"]))
                restored = client.control_task("recover", batch=fail["batch"])
                assert restored["status"] == "recovered" and restored["proof"]["saved"] == ["/Game/Failure"], restored
                assert activity["dirty_packages"] == ["/Game/Unrelated"]
                assert not any(op["tool_name"] == "SaveAsset" for op in operations[size:])
                client.manage_operator(action="join", task="交接完成")
                client.control_task("close", batch=fail["batch"])
                start_pie = {"tool": "app.StartPIE"}
                stop_pie = {"tool": "app.StopPIE"}
                started = client.request("run", start_pie)
                assert started["status"] == "completed" and activity["pie_active"], started
                with McpSession(url, 10, client_key="y" * 48, task="并发测试") as peer:
                    blocked = peer.request("run", dict(stop_pie, await_seconds=0.2))
                    assert blocked["status"] == "queued" and blocked["code"] == "PIE_OWNED", blocked
                    info = peer.inspect_tasks()
                    assert info["queued"] == 1 and info["pie_owner"] == "other" and info["occupant"]["status"] == "pie", info
                    assert peer.control_task("cancel", batch=blocked["batch"])["status"] == "cancelled"
                    assert activity["pie_active"]
                assert client.request("run", stop_pie)["status"] == "completed" and not activity["pie_active"]
                assert client.request("run", start_pie)["status"] == "completed"
            deadline = time.monotonic() + 5
            while activity["pie_active"] and time.monotonic() < deadline:
                time.sleep(0.05)
            assert not activity["pie_active"]
            with McpSession(url, 10, client_key=key, task="退出检查") as client:
                expect("HOST_BUSY", lambda: client.control_task("shutdown_host"))
                expect("OPERATOR_LEVEL_REQUIRED", lambda: client.control_task("terminate_host", host="0:0"))
                expect("OPERATOR_LEVEL_REQUIRED", lambda: client.control_task("respond_dialog", dialog="old", button="old"))
                with McpSession(url, 10, client_key="w"*48, level=0, task="身份检查") as lead:
                    expect("HOST_IDENTITY_REQUIRED", lambda: lead.control_task("terminate_host", host="0:0"))
                activity["dirty_packages"].clear()
                assert client.control_task("shutdown_host")["status"] == "shutdown_requested"
                expect("HOST_DRAINING", lambda: client.request("run", args))
            measure(proc, "pie-release")
        db = sqlite3.connect(folder / "state.sqlite")
        try:
            assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            assert not db.execute("SELECT 1 FROM requests WHERE outcome IS NULL").fetchone()
        finally:
            db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("temp", type=Path)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=options.temp) as root, patch("MCP.mcp_service.ensure_service", side_effect=AssertionError):
        benchmark(options.binary, options.snapshot, Path(root).resolve())
