"""Measure the isolated native service with a local catalog and synthetic results."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Scripts"))
from BBBMcpCapabilities import ToolCatalog
from MCP.mcp_call import McpSession
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Tests.Reference.mcp_clients import ClientRegistry
from MCP.mcp_native_catalog import write_catalog
from MCP.mcp_result import McpBusinessError
from benchmark_mcp_cases import FULL_DISCOVERY_CASES, NATURAL_CASES


@contextmanager
def start(binary, folder, project=None):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}/mcp"
    db = sqlite3.connect(folder / "index.sqlite")
    try:
        meta = dict(db.execute("SELECT name,value FROM metadata"))
    finally:
        db.close()
    manifest = folder / "manifest.json"
    entry = {"key": meta["project"], "catalog": str(folder / "index.sqlite"),
             "state": str(folder / "state.sqlite"), "file": str(project or "")}
    manifest.write_text(json.dumps({"projects": [entry], "source": meta["source"], "port": port}), encoding="utf8")
    child = subprocess.Popen([binary, "--manifest", manifest, "--port", str(port)], creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for _ in range(100):
            if child.poll() is not None:
                raise RuntimeError("CANDIDATE_EXIT " + str(child.returncode))
            with socket.socket() as sock:
                sock.settimeout(.05)
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(.02)
        else:
            raise TimeoutError("START_TIMEOUT")
        yield url, psutil.Process(child.pid)
    finally:
        workers = psutil.Process(child.pid).children() if child.poll() is None and binary.name.startswith("BBBMcpSupervisor") else []
        if child.poll() is None:
            child.terminate()
        child.wait(5)
        for worker in workers:
            if worker.is_running():
                worker.terminate()
            worker.wait(5)


def measure(process, label, samples=None):
    infos = [p.memory_info() for p in [process, *process.children()]]
    data = dict(name=label, processes=len(infos), rss=sum(i.rss for i in infos), private=sum(i.private for i in infos),
                peak_rss=sum(i.peak_wset for i in infos), peak_private=sum(i.peak_pagefile for i in infos))
    if samples:
        values = sorted(samples)
        data.update(n=len(values), **{"p" + str(p): round(values[int(len(values) * p / 100)], 3) for p in [50, 95, 99]})
    print(json.dumps(data), flush=True)
    return data


def check_stream(session):
    query = {"method": "tools/call", "jsonrpc": "2.0", "id": 3, "params": {
        "name": "inspect", "arguments": {"result": "large", "view": "full"}}}
    started = time.monotonic()
    with session._http.post(session.url, headers=session._headers(), json=query, stream=True, timeout=15) as reply:
        reply.raise_for_status()
        assert sum(part.count(b"Z") for part in reply.iter_content(32768)) == 100_000_000
    print("100 MB stream seconds", round(time.monotonic() - started, 3), flush=True)


def benchmark(binary, snapshot, folder):
    catalog = object.__new__(ToolCatalog)
    catalog.tools = json.loads(snapshot.read_text("utf-8"))["tools"]
    catalog.scope_errors = {}
    catalog.backend = None
    write_catalog(folder / "index.sqlite", catalog, "f" * 16, "isolation")
    registry = ClientRegistry(state_path=folder / "state.sqlite", project_key="f" * 16)
    try:
        key = registry.connect()
        example = {"items": ['quotes " slash \\ newline \n', "核验结果"]}
        registry.store_job({"owner": registry.digest(key), "id": "small", "results": [example]})
        chunk = b"Z" * 1_000_000
        digest = hashlib.sha256(b'"')
        for _ in range(100):
            digest.update(chunk)
        digest.update(b'"')
        with registry.database as db:
            row = db.execute("INSERT INTO outputs VALUES(?,zeroblob(100000002),'{}')", (digest.hexdigest(),))
            with db.blobopen("outputs", "body", row.lastrowid) as blob:
                blob.write(b'"')
                for _ in range(100):
                    blob.write(chunk)
                blob.write(b'"')
            db.execute("INSERT INTO output_links VALUES('jobs',?,'large',0,?)", (registry.digest(key), digest.hexdigest()))
    finally:
        registry.close()
    with start(binary, folder) as (url, process):
        with McpSession(url, 10, client_key=key, task="隔离权限检查") as first, McpSession(url, 10, task="隔离调度", level=0, client_key="x"*48) as lead:
            assert first.operator["level"] == 2 and lead.operator["level"] == 0
            assert len(first.inspect_tasks(operators=True)["operators"]["items"]) == 2
            try:
                first.manage_operator(action="update", operator=lead.operator["id"], level=2)
            except McpBusinessError as error:
                assert error.value["code"] == "OPERATOR_LEVEL_REQUIRED"
            else:
                raise AssertionError("OPERATOR_LEVEL")
            target = first.operator["id"]
            lead.manage_operator(action="update", operator=target, level=1)
            lead.control_task("pause_operator", operator=target, lease_seconds=3)
            paused = next(row for row in first.inspect_tasks(operators=True)["operators"]["items"] if row["id"] == target)
            assert paused["level"] == 1 and paused["state"] == "paused"
            lead.control_task("resume_operator", operator=target)
            with lead._http.get(url.replace("/mcp", "/events"), timeout=3) as response:
                feed = response.json()
                assert feed["schema"] == "ue-mcp-events/v1"
                assert any(row.get("code") == "OPERATOR_LEVEL_REQUIRED" for row in feed["events"])
                assert all("arguments" not in row and "client_key" not in row for row in feed["events"])
            with lead._http.get(url.replace("/mcp", "/events?after=" + str(feed["cursor"])), timeout=3) as response:
                assert response.json()["events"] == []
        with McpSession(url, 10, client_key=key) as client:
            assert client.inspect_tasks(operators=True)["operators"]["count"] == 0
            offline = client.request("run", {"task": "隔离只读", "tool": "editor.inspect_dirty_packages"})
            assert offline["status"] == "failed" and offline["code"] == "EDITOR_OFFLINE", offline
            assert client.inspect_tasks(batch=offline["batch"]) == offline
            assert client._identity_recovered
            assert client.request("inspect", {"result": "small", "view": "full"})["value"] == example
            assert client.request("inspect", {"result": "small", "view": "summary"})["items"] == 2
            check_stream(client)
            measure(process, "stream")
        with McpSession(url, 10) as client:
            try:
                client.request("inspect", {"result": "small", "view": "full"})
            except McpBusinessError as error:
                assert error.value["code"] == "RESULT_UNAVAILABLE"
            else:
                raise AssertionError("FOREIGN_RESULT")
            for label, cases in [("standard", FULL_DISCOVERY_CASES), ("natural", NATURAL_CASES)]:
                misses = []
                timings = []
                for query, targets in cases:
                    t = time.perf_counter()
                    found = client.find_tools(query)
                    timings.append((time.perf_counter() - t) * 1000)
                    if not found or found[0]["id"] not in targets:
                        misses.append([query, found[0]["id"] if found else "", targets[0]])
                print(label, len(cases) - len(misses), len(cases), json.dumps(misses, ensure_ascii=False))
                measure(process, label, timings)

        def exact(names):
            with McpSession(url, 10) as client:
                timings = []
                for name in names:
                    t = time.perf_counter()
                    assert client.request("find", {"tool": name})["id"] == name
                    timings.append((time.perf_counter() - t) * 1000)
                return timings

        for workers in [1, 2, 4, 16]:
            with ThreadPoolExecutor(workers) as pool:
                timings = sum(pool.map(exact, [list(catalog.tools)[i:1000:workers] for i in range(workers)]), [])
            measure(process, "exact-" + str(workers), timings)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("temporary", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=args.temporary) as root:
        benchmark(args.binary, args.snapshot, Path(root))
