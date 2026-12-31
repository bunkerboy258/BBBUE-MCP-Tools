import copy
import hashlib
import json
import secrets
import threading
import time
import sqlite3
import re
from pathlib import Path
from collections.abc import MutableMapping

from MCP.mcp_result import McpBusinessError
from MCP.mcp_result_store import ResultStore, encode


from MCP.mcp_clients import open_state, RECOVERY_JOBS
from Tests.Reference.mcp_result_store import ReferenceStore


class ClientRegistry(MutableMapping):
    """/** 客户端身份 会话引用与请求重放的唯一维护来源 */"""

    def __init__(self, clock=time.monotonic, state_path=None, project_key=None):
        """/** @param clock\t单调时间来源 @return 客户端登记簿 */"""
        self.clock = clock
        self.condition = threading.Condition(threading.RLock())
        self.deadlines = {}
        self.sessions = {}
        self.requests = {}
        self.database = None
        self.outputs = None
        if state_path is not None:
            self.database, self.outputs = open_state(state_path, project_key, ReferenceStore)
        from Tests.Reference.mcp_operators import OperatorPool
        self.operators = OperatorPool(self)

    def digest(self, key):
        """/** @param key\t私有凭证 @return 日志与持久状态使用的单向身份 */"""
        return hashlib.sha256(key.encode()).hexdigest()

    def known(self, key):
        """/** @param key\t恢复凭证 @return 已登记身份 */"""
        with self.condition:
            if not isinstance(key, str):
                return False
            if key in self.deadlines:
                return True
            if self.database is not None:
                return self.database.execute("SELECT 1 FROM clients WHERE digest=?", (self.digest(key),)).fetchone() is not None
            return False

    def store_job(self, payload):
        """/** @param payload\t批次恢复证据 @return 已原子记录的业务边界 */"""
        if self.database is None:
            return
        with self.condition, self.database:
            record = dict(payload)
            keys = list(record.get("result_keys", ()))
            previous = record.pop("previous_owner", None)
            if previous is not None:
                changed = self.database.execute("UPDATE jobs SET owner=? WHERE identity=? AND owner=?",
                                                (record["owner"], record["id"], previous))
                if changed.rowcount != 1:
                    raise ValueError("BATCH_OWNERSHIP")
                self.database.execute("UPDATE output_links SET owner=? WHERE kind='jobs' AND owner=? AND identity=?",
                                      (record["owner"], previous, record["id"]))
            if not keys and record.get("completed") and not record.get("results"):
                self.database.execute("DELETE FROM output_links WHERE kind='jobs' AND owner=? AND identity=?",
                                      (record["owner"], record["id"]))
            for value in record.pop("results", ()):
                keys.append(self.outputs.put("jobs", record["owner"], record["id"], len(keys), value))
            record["result_keys"] = keys
            self.database.execute("""INSERT INTO jobs VALUES (?,?,?,?) ON CONFLICT(identity)
                DO UPDATE SET payload=excluded.payload, updated=excluded.updated WHERE owner=excluded.owner""",
                (record["id"], record["owner"], encode(record).decode(), time.time()))
            if self.database.execute("SELECT changes()").fetchone()[0] != 1:
                raise ValueError("BATCH_OWNERSHIP")
            return keys

    def result_bytes(self, job):
        """/** @param job 已完成一步的任务 @return 最近一步的输出字节数 */"""
        if self.outputs is None:
            return len(encode(job["results"][-1]))
        with self.condition:
            return self.database.execute("SELECT length(body) FROM outputs WHERE digest=?", (job["result_keys"][-1],)).fetchone()[0]

    def result_view(self, job, full=False):
        """/** @param job	已核验批次 @param full	完整读取 @return 批次结果 */"""
        with self.condition:
            if self.outputs is None:
                return {"results": copy.deepcopy(job["results"])}
            return self.outputs.describe(job["result_keys"], job["id"], full)

    def read_result(self, client, result, **options):
        """/** @param client	会话凭证 @param result	所属批次 @param options	读取范围 @return 指定步骤的结果 */"""
        with self.condition:
            if self.outputs is None:
                raise McpBusinessError({"status": "rejected", "code": "RESULT_UNAVAILABLE", "next": None})
            return self.outputs.read(self.digest(client), result, **options)

    def stored_editor_jobs(self):
        if self.database is None:
            return []
        with self.condition:
            rows = self.database.execute(
                "SELECT payload FROM jobs WHERE json_extract(payload,'$.environment')='editor' ORDER BY updated")
            return [json.loads(row[0]) for row in rows]

    def stored_job(self, identity, client):
        if self.database is None:
            return None
        with self.condition:
            row = self.database.execute("SELECT payload FROM jobs WHERE identity=? AND owner=?",
                                        (identity, self.digest(client))).fetchone()
            return json.loads(row[0]) if row is not None else None

    def stored_recovery_owners(self):
        if self.database is None:
            return []
        with self.condition:
            rows = self.database.execute("SELECT DISTINCT owner FROM jobs WHERE " + RECOVERY_JOBS)
            return [row[0] for row in rows]

    def delete_job(self, identity):
        """/** @param identity\t完成交接的批次 @return 已回收的恢复记录 */"""
        if self.database is None:
            return
        with self.condition, self.database:
            self.database.execute("DELETE FROM jobs WHERE identity=?", (identity,))

    def __getitem__(self, key):
        with self.condition:
            return self.deadlines[key]

    def __setitem__(self, key, value):
        with self.condition:
            self.deadlines[key] = value

    def __delitem__(self, key):
        with self.condition:
            del self.deadlines[key]

    def __iter__(self):
        with self.condition:
            return iter(tuple(self.deadlines))

    def __len__(self):
        with self.condition:
            return len(self.deadlines)

    def connect(self, resume_key=None, owners=()):
        """/** @param resume_key\t原客户端凭证 @param owners\t业务归属引用 @return 私有客户端凭证 */"""
        with self.condition:
            referenced = set(owners) | set(self.sessions.values())
            for key, deadline in list(self.deadlines.items()):
                if key != resume_key and key not in referenced and deadline + 86400 < self.clock():
                    del self.deadlines[key]
            if resume_key is not None and (not isinstance(resume_key, str) or re.fullmatch(r"[A-Za-z0-9_-]{32,128}", resume_key) is None):
                raise McpBusinessError({"status": "rejected", "code": "CLIENT_KEY_INVALID", "next": None})
            if resume_key not in self.deadlines and len(self.deadlines) >= 4096:
                raise McpBusinessError({"status": "rejected", "code": "CLIENT_CAPACITY"})
            key = resume_key or secrets.token_urlsafe(32)
            self.deadlines[key] = self.clock() + 300
            self.operators.touch(key)
            if self.database is not None:
                self.database.execute("INSERT OR REPLACE INTO clients VALUES (?,?)", (self.digest(key), time.time()))
                self.database.execute("DELETE FROM clients WHERE touched < ? AND digest NOT IN (SELECT owner FROM jobs)", (time.time() - 86400,))
                self.database.commit()
            return key

    def touch(self, key, operator=True):
        """/** @param key\t客户端凭证 @return 续期完成 */"""
        with self.condition:
            if key not in self.deadlines:
                raise McpBusinessError({"status": "rejected", "code": "CLIENT_KEY_INVALID", "next": None})
            self.deadlines[key] = self.clock() + 300
            if operator:
                self.operators.touch(key)
            if self.database is not None:
                self.database.execute("UPDATE clients SET touched=? WHERE digest=? AND touched < ?", (time.time(), self.digest(key), time.time() - 60))
                self.database.commit()

    def bind(self, key):
        """/** @param key\t客户端凭证 @return HTTP 会话身份 */"""
        self.touch(key)
        with self.condition:
            session = secrets.token_urlsafe(24)
            self.sessions[session] = key
            return session

    def unbind(self, session):
        """/** @param session\tHTTP 会话身份 @return 释放传输引用 */"""
        with self.condition:
            key = self.sessions.pop(session, None)
            final = key is not None and key not in self.sessions.values()
        if final and self.operators.identity(key) is not None:
            self.operators.manage(key, action="finish")
            self.operators.collect()

    def resolve(self, session):
        """/** @param session\tHTTP 会话身份 @return 客户端凭证 */"""
        with self.condition:
            return self.sessions.get(session)

    def replay(self, owner, identity, arguments, invoke):
        """/** @param owner\t客户端 @param identity\t稳定请求身份 @param arguments\t请求内容 @param invoke\t首次派发 @return 原请求的唯一结果 */"""
        fingerprint = hashlib.sha256(json.dumps(arguments, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        key = (owner, identity)
        with self.condition:
            for cached, record in list(self.requests.items()):
                if record.get("finished") is not None and self.clock() - record["finished"] > 3600:
                    del self.requests[cached]
            record = self.requests.get(key)
            if record is None and self.database is not None:
                stored = self.database.execute("""SELECT fingerprint,outcome FROM requests WHERE owner=? AND identity=?
                    AND (finished>=? OR outcome IS NULL)""", (self.digest(owner), identity, time.time() - 3600)).fetchone()
                if stored is not None:
                    if fingerprint != stored[0]:
                        raise McpBusinessError({"status": "rejected", "code": "REQUEST_ID_REUSED"})
                    outcome = json.loads(stored[1]) if stored[1] else {"error": {"status": "failed", "code": "GATEWAY_RESTARTED", "next": None}}
                    if "error" in outcome:
                        raise McpBusinessError(outcome["error"])
                    if "result_keys" in outcome:
                        outcome["result"]["results"] = [self.outputs.load(digest) for digest in outcome["result_keys"]]
                    return outcome["result"]
            if record is not None:
                if record["fingerprint"] != fingerprint:
                    raise McpBusinessError({"status": "rejected", "code": "REQUEST_ID_REUSED"})
                while "result" not in record and "error" not in record:
                    self.condition.wait(1)
                if "error" in record:
                    raise McpBusinessError(copy.deepcopy(record["error"]))
                return copy.deepcopy(record["result"])
            if len(self.requests) >= 4096:
                raise McpBusinessError({"status": "rejected", "code": "REQUEST_CAPACITY"})
            record = {"fingerprint": fingerprint}
            if self.database is not None:
                with self.database:
                    self.database.execute("DELETE FROM requests WHERE finished < ? AND outcome IS NOT NULL", (time.time() - 3600,))
                    if self.database.execute("SELECT COUNT(*) FROM requests").fetchone()[0] >= 4096:
                        raise McpBusinessError({"status": "rejected", "code": "REQUEST_CAPACITY"})
                    self.database.execute("INSERT INTO requests VALUES (?,?,?,?,?)", (self.digest(owner), identity, fingerprint, None, time.time()))
            self.requests[key] = record
        try:
            result = invoke()
        except BaseException as error:
            with self.condition:
                record["error"] = copy.deepcopy(error.value) if isinstance(error, McpBusinessError) else {"status": "failed", "code": "EXECUTION_UNVERIFIED", "next": None}
                if isinstance(error, (ValueError, KeyError, TypeError)):
                    record["error"] = {"status": "rejected", "code": "ARGUMENT_INVALID", "details": str(error), "next": None}
                record["finished"] = self.clock()
                self._store_request(owner, identity, record)
            raise
        with self.condition:
            record.update(result=result if self.database is not None else copy.deepcopy(result), finished=self.clock())
            self._store_request(owner, identity, record)
            return result

    def _store_request(self, owner, identity, record):
        """/** @param owner\t客户端 @param identity\t请求身份 @param record\t唯一结果 @return 已持久化的重放边界 */"""
        if self.database is None:
            self.condition.notify_all()
            return
        try:
            digest = self.digest(owner)
            outcome = {key: record[key] for key in ("result", "error") if key in record}
            result = outcome.get("result")
            with self.database:
                if isinstance(result, dict):
                    outcome = self.outputs.link_request(digest, identity, result)
                self.database.execute("UPDATE requests SET outcome=?,finished=? WHERE owner=? AND identity=?",
                                      (encode(outcome).decode(), time.time(), digest, identity))
        except Exception:
            record.pop("result", None)
            record["error"] = {"status": "failed", "code": "EXECUTION_UNVERIFIED", "next": None}
            raise
        finally:
            del self.requests[(owner, identity)]
            self.condition.notify_all()

    def close(self):
        """/** @return 关闭本登记簿的恢复存储 */"""
        with self.condition:
            if self.database is not None:
                self.database.close()
                self.database = None
