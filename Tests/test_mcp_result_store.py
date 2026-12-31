from pathlib import Path
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from Tests.Reference.mcp_clients import ClientRegistry
from Tests.Reference.mcp_jobs import JobQueue
from MCP.mcp_result import McpBusinessError
from Tests.test_mcp_task_gateway import fixtures, operation


class ResultStoreTests(unittest.TestCase):
    """/** 大结果只落盘一次，回收和重放均受归属限制 */"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "state.sqlite"
        self.clients = ClientRegistry(state_path=self.path)
        self.addCleanup(self.clients.close)
        self.key = self.clients.connect()
        self.owner = self.clients.digest(self.key)

    def test_replay_results_survive_close_and_expire(self):
        backend, catalog, unused = fixtures()
        unused.close()
        large = {"rows": [{"asset": "A", "samples": list(range(15000))}, {"asset": "B"}]}
        backend.invoke = lambda contract, arguments: large
        queue = JobQueue(backend, catalog, clients=self.clients, start_worker=False)
        self.addCleanup(queue.close)
        batch = queue.submit(self.key, [operation("read")])["batch"]
        queue.run_once()
        job = queue.jobs[batch]
        self.assertEqual(job["results"], [])
        reply = self.clients.replay(self.key, "r", {}, lambda: queue.inspect(self.key, batch))
        self.assertEqual(reply["result"], batch)
        self.assertLess(len(json.dumps(reply)), 1024)
        self.assertEqual(queue.inspect(self.key, batch, detail=True)["results"], [large])
        self.assertFalse(self.clients.requests)
        cached = self.clients.replay(self.key, "r", {}, self.fail)
        self.assertEqual(cached, reply)
        queue.control(self.key, "close", batch)
        self.assertEqual(self.clients.read_result(self.key, batch, view="full")["value"], large)
        with self.assertRaises(McpBusinessError):
            self.clients.read_result(self.clients.connect(), batch)
        page = self.clients.read_result(self.key, batch, path=["rows"], fields=["asset"], limit=1)
        self.assertEqual(page["items"], [{"asset": "A"}])
        self.assertEqual(self.clients.database.execute("SELECT COUNT(*) FROM outputs").fetchone()[0], 1)
        with self.clients.database:
            self.clients.database.execute("DELETE FROM requests")
        self.assertEqual(self.clients.database.execute("SELECT COUNT(*) FROM outputs").fetchone()[0], 0)

    def test_concurrent_replay_one_invocation(self):
        entered = threading.Event()
        release = threading.Event()
        calls = []

        def invoke():
            calls.append(1)
            entered.set()
            release.wait(2)
            return {"batch": "b1", "results": [{"count": 6}]}

        with ThreadPoolExecutor(max_workers=4) as executor:
            futures = [executor.submit(self.clients.replay, self.key, "same", {}, invoke) for _ in range(4)]
            self.assertTrue(entered.wait(2))
            release.set()
            for future in futures:
                self.assertEqual(future.result(3)["results"], [{"count": 6}])
        self.assertEqual(calls, [1])
        self.clients.close()
        fresh = ClientRegistry(state_path=self.path)
        self.addCleanup(fresh.close)
        self.assertEqual(fresh.replay(self.key, "same", {}, self.fail)["results"], [{"count": 6}])
        with fresh.database:
            fresh.database.execute("UPDATE outputs SET body = x'00'")
        with self.assertRaises(McpBusinessError):
            fresh.replay(self.key, "same", {}, self.fail)

    def test_migrate_and_deduplicate(self):
        clients = self.clients
        clients.close()
        self.path.unlink()
        original = {"batch": "b", "results": [{"x": [1, 2]}]}
        db = sqlite3.connect(self.path)
        with db:
            db.execute("CREATE TABLE jobs(identity TEXT PRIMARY KEY, owner TEXT, payload TEXT, updated REAL)")
            db.execute("CREATE TABLE requests(owner TEXT, identity TEXT, fingerprint TEXT, outcome TEXT, finished REAL, PRIMARY KEY(owner,identity))")
            db.execute("INSERT INTO jobs VALUES('b',?,?,?)", (self.owner, json.dumps(dict(original, id="b", environment="editor")), time.time()))
            db.execute("INSERT INTO requests VALUES(?,?,?,?,?)", (self.owner, "r", "f", json.dumps({"result": original}), time.time()))
        db.close()
        fresh = ClientRegistry(state_path=self.path)
        self.addCleanup(fresh.close)
        self.assertEqual(fresh.database.execute("SELECT COUNT(*) FROM outputs").fetchone()[0], 1)
        self.assertEqual(fresh.result_view(fresh.stored_job("b", self.key))["results"], original["results"])
        fresh.delete_job("b")
        self.assertEqual(fresh.read_result(self.key, "b", view="full")["value"], original["results"][0])

    def test_owner_transition_is_atomic_and_durable(self):
        other = self.clients.connect()
        row = {"id": "b", "owner": self.owner, "results": [{"asset": "/Game/A"}]}
        keys = self.clients.store_job(row)
        update = {"id": "b", "owner": self.clients.digest(other), "result_keys": keys}
        with self.assertRaises(ValueError):
            self.clients.store_job(update)
        self.assertEqual(self.clients.read_result(self.key, "b", view="full")["value"], row["results"][0])
        self.clients.store_job(dict(update, previous_owner=self.owner))
        self.clients.close()
        fresh = ClientRegistry(state_path=self.path)
        self.addCleanup(fresh.close)
        self.assertEqual(fresh.read_result(other, "b", view="full")["value"], row["results"][0])
        with self.assertRaises(McpBusinessError):
            fresh.read_result(self.key, "b")

    def test_old_test_hosts_are_excluded_from_editor_recovery(self):
        self.clients.store_job({"id": "old", "owner": self.owner, "environment": "test", "host_active": True, "status": "queued"})
        self.assertEqual(self.clients.stored_recovery_owners(), [])
        self.clients.store_job({"id": "active", "owner": self.owner, "environment": "editor", "status": "running"})
        self.assertEqual(self.clients.stored_recovery_owners(), [self.owner])
        self.assertIsNotNone(self.clients.stored_job("old", self.key))

    def test_workflow_one_job_and_bounded_steps(self):
        from Tests.Reference.mcp_task_gateway import TaskGateway
        backend, catalog, unused = fixtures()
        unused.close()
        name = "skeleton_migration.inspect_sequence_channels"
        catalog.add({"id": name, "name": "inspect_sequence_channels", "toolset": "test",
                     "definition": "Test", "access": "read", "world": "any",
                     "parameters": {"type": "object", "required": ["sequence_paths"], "properties": {
                         "sequence_paths": {"type": "array", "items": {"type": "string"}}}}})
        gateway = TaskGateway(backend, catalog=catalog, clients=self.clients, start_worker=False)
        self.addCleanup(gateway.jobs.close)
        targets = ["/Game/Anim" + str(index) for index in range(1000)]
        self.clients.store_job({"owner": self.owner, "id": "previous", "results": [{"paths": targets}]})
        args = {"workflow": "animation.channels", "args": {"sequence_paths": {"$result": "previous", "path": ["paths"]}},
                "await_seconds": 0}
        with self.assertRaises(McpBusinessError):
            gateway.run(self.clients.connect(), args)
        batch = gateway.run(self.key, args)["batch"]
        for _ in range(20):
            if not gateway.jobs.run_once():
                break
        result = gateway.jobs.inspect(self.key, batch)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["progress"]["processed"], 1000)
        self.assertEqual([path for _, query in backend.calls for path in query["sequence_paths"]], targets)
        self.assertTrue(all(len(query["sequence_paths"]) <= 64 for _, query in backend.calls))
        self.assertEqual(len(gateway.jobs.jobs), 1)

    def test_cross_batch_references_never_evaluate_returned_data(self):
        backend, catalog, queue = fixtures()
        queue.close()
        self.clients.store_job({"owner": self.owner, "id": "previous", "results": [{"$ref": "x.secret"}]})
        queue = JobQueue(backend, catalog, clients=self.clients, start_worker=False)
        self.addCleanup(queue.close)
        with self.assertRaises(ValueError):
            queue.submit(self.key, [operation("read", asset={"$result": "previous"})])
        self.assertEqual(backend.calls, [])
