import hashlib
import json
import os
import sqlite3
import time

from MCP.mcp_result import McpBusinessError


INLINE_BYTES = 32768


def encode(value):
    """/** @param value	业务值 @return 紧凑的原始执行结果 */"""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def summary(value):
    """/** @param value	原始结果 @return 可内联的统计 */"""
    if isinstance(value, list):
        return {"count": len(value)}
    if isinstance(value, dict):
        fields = ("success", "status", "code", "count", "total", "failed", "passed", "completed")
        result = {key: value[key] for key in fields if key in value and
                  (type(value[key]) in (int, float, bool) or isinstance(value[key], str) and len(value[key]) <= 96)}
        for key in ("items", "assets", "results", "errors", "samples", "exceptions"):
            if isinstance(value.get(key), list):
                result[key] = len(value[key])
        return result
    return {}


def ended_activity(record):
    """/** @return 已退出宿主中完成且交接完毕的历史采样 */"""
    if (record.get("environment") != "editor" or record.get("status") != "completed"
            or record.get("execution") != "completed" or not record.get("activities")
            or record.get("coordination") != {"packages": [], "phase": "released"}
            or any(record.get(key) for key in ("pie","owned_dirty","dirty","uncertain","save_pending","move_recovery"))):
        return False
    host = record.get("host")
    if not (os.name == "nt" and isinstance(host, list) and host and type(host[0]) is int and 0 < host[0] < 2**32):
        return False
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x1000, False, host[0])
    if handle:
        kernel.CloseHandle(ctypes.c_void_p(handle))
        return False
    return ctypes.get_last_error() == 87


class ResultStore:
    """/** 同一数据库事务中保存不可变结果及其批次和请求引用 */"""

    def __init__(self, database):
        self.db = database
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA cache_size=-512")
        if self.db.execute("PRAGMA user_version").fetchone()[0] == 1:
            return
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version == 1:
                return
            if version != 0:
                raise ValueError("RESULT_SCHEMA_VERSION")
            self.db.execute("DROP INDEX IF EXISTS jobs_recovery_owner")
            self.db.execute("""CREATE TABLE outputs(
                digest TEXT PRIMARY KEY, body BLOB NOT NULL, summary TEXT NOT NULL)""")
            self.db.execute("""CREATE TABLE output_links(
                kind TEXT, owner TEXT, identity TEXT, step INTEGER, digest TEXT NOT NULL REFERENCES outputs,
                PRIMARY KEY(kind, owner, identity, step)) WITHOUT ROWID""")
            self.db.execute("CREATE INDEX output_refs ON output_links(digest)")
            self.db.execute("""CREATE TABLE request_batches(
                owner TEXT, identity TEXT, batch TEXT, PRIMARY KEY(owner, identity),
                FOREIGN KEY(owner, identity) REFERENCES requests(owner, identity) ON DELETE CASCADE) WITHOUT ROWID""")
            self.db.execute("CREATE INDEX batch_owners ON request_batches(owner,batch)")
            self.db.execute("CREATE INDEX IF NOT EXISTS request_expiry ON requests(finished)")
            for table in ("jobs", "requests"):
                self.db.execute(f"""CREATE TRIGGER unlink_{table} AFTER DELETE ON {table} BEGIN
                    DELETE FROM output_links WHERE kind='{table}' AND owner=OLD.owner AND identity=OLD.identity;
                    END""")
            self.db.execute("""CREATE TRIGGER reclaim_output AFTER DELETE ON output_links BEGIN
                DELETE FROM outputs WHERE digest=OLD.digest AND NOT EXISTS
                    (SELECT 1 FROM output_links WHERE digest=OLD.digest);
                END""")
            self._migrate()
            self.db.execute("PRAGMA user_version=1")

    def _migrate(self):
        """/** @return 逐行迁移既有结果，任意失败回滚整个版本 */"""
        self.db.execute("DELETE FROM requests WHERE outcome IS NOT NULL AND finished<?", (time.time() - 3600,))
        for table, field in (("jobs", "payload"), ("requests", "outcome")):
            rows = self.db.execute(f"SELECT owner, identity, {field} FROM {table} WHERE {field} IS NOT NULL ORDER BY rowid")
            for owner, identity, payload in rows:
                document = json.loads(payload)
                if table == "jobs" and ended_activity(document):
                    document.setdefault("proof", {})["finished_activities"] = document["activities"]
                    document["activities"] = []
                    self.db.execute("UPDATE jobs SET payload=? WHERE owner=? AND identity=?",
                                    (encode(document).decode(), owner, identity))
                result = document if table == "jobs" else document.get("result")
                if not isinstance(result, dict) or not isinstance(result.get("results"), list):
                    continue
                values = result.pop("results")
                document["result_keys"] = [self.put(table, owner, identity, i, value)
                                           for i, value in enumerate(values)]
                if table == "requests" and isinstance(result.get("batch"), str):
                    self.db.execute("INSERT INTO request_batches VALUES (?,?,?)", (owner, identity, result["batch"]))
                self.db.execute(f"UPDATE {table} SET {field}=? WHERE owner=? AND identity=?",
                                (encode(document).decode(), owner, identity))
        if self.db.execute("PRAGMA foreign_key_check").fetchone():
            raise sqlite3.IntegrityError("RESULT_MIGRATION_INVALID")

    def put(self, kind, owner, identity, step, value):
        """/** @param kind	记录表 @param owner	归属摘要 @param identity	记录号 @param step	步骤 @param value	工具结果 @return 内容索引 */"""
        data = encode(value)
        digest = hashlib.sha256(data).hexdigest()
        self.db.execute("INSERT OR IGNORE INTO outputs VALUES (?,?,?)", (digest, data, encode(summary(value)).decode()))
        self.db.execute("INSERT INTO output_links VALUES (?,?,?,?,?)", (kind, owner, identity, step, digest))
        return digest
