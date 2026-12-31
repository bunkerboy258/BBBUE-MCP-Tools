import hashlib
import json
import os
import sqlite3
import time

from MCP.mcp_result import McpBusinessError


INLINE_BYTES = 32768


from MCP.mcp_result_store import ResultStore, encode, summary


class ReferenceStore(ResultStore):
    def load(self, digest):
        """/** @param digest	内部内容索引 @return 完整结果 */"""
        row = self.db.execute("SELECT body FROM outputs WHERE digest=?", (digest,)).fetchone()
        if row is None or hashlib.sha256(row[0]).hexdigest() != digest:
            raise McpBusinessError({"status": "failed", "code": "RESULT_INTEGRITY", "next": None})
        return json.loads(row[0])

    def link_request(self, owner, identity, result):
        """/** @param owner	归属摘要 @param identity	请求标识 @param result	原始响应 @return 可重放的轻量响应 */"""
        batch = result.get("batch")
        if not isinstance(batch, str):
            return {"result": result}
        if "results" not in result and result.get("result") != batch:
            return {"result": result}
        self.db.execute("INSERT INTO request_batches VALUES (?,?,?)", (owner, identity, batch))
        if "results" not in result:
            self.db.execute("""INSERT INTO output_links SELECT 'requests',owner,?,step,digest FROM output_links
                WHERE kind='jobs' AND owner=? AND identity=?""", (identity, owner, batch))
            return {"result": result}
        keys = [self.put("requests", owner, identity, index, value) for index, value in enumerate(result["results"])]
        return {"result": {key: value for key, value in result.items() if key != "results"}, "result_keys": keys}

    def describe(self, keys, batch, full=False):
        """/** @param keys	已核验结果 @param batch	批次号 @param full	显式全量读取 @return 内联结果或摘要 */"""
        if not full:
            sizes = [self.db.execute("SELECT length(body),summary FROM outputs WHERE digest=?", (key,)).fetchone()
                     for key in keys]
            if any(row is None for row in sizes):
                raise McpBusinessError({"status": "failed", "code": "RESULT_INTEGRITY", "next": None})
            total = sum(row[0] for row in sizes)
            if total > INLINE_BYTES or len(keys) > 32:
                return {"result": batch, "bytes": total, "step_count": len(keys), "steps": [
                    {"step": i, "bytes": size, **json.loads(info)} for i, (size, info) in enumerate(sizes[:16])],
                    "read": {"tool": "inspect", "arguments": {"result": batch, "step": 0, "view": "summary"}}}
        return {"results": [self.load(key) for key in keys]}

    def read(self, owner, batch, step=0, view="items", offset=0, limit=20, fields=None, path=None):
        """/** @param owner	归属摘要 @param batch	批次号 @param step	步骤 @param view	视图 @param offset	起点 @param limit	页长 @param fields	字段 @param path	数据路径 @return 已授权数据 */"""
        row = self.db.execute("""SELECT digest FROM output_links WHERE kind='jobs'
            AND owner=? AND identity=? AND step=?""", (owner, batch, step)).fetchone()
        if row is None:
            row = self.db.execute("""SELECT l.digest FROM request_batches b
                JOIN output_links l USING(owner,identity) JOIN requests r USING(owner,identity)
                WHERE b.owner=? AND b.batch=? AND l.kind='requests' AND l.step=? AND r.finished>=?
                LIMIT 1""", (owner, batch, step, time.time() - 3600)).fetchone()
        if row is None:
            raise McpBusinessError({"status": "rejected", "code": "RESULT_UNAVAILABLE", "next": None})
        if view == "summary" and not path:
            return json.loads(self.db.execute("SELECT summary FROM outputs WHERE digest=?", (row[0],)).fetchone()[0])
        value = self.load(row[0])
        for key in path or []:
            if isinstance(value, dict) and isinstance(key, str) and key in value:
                value = value[key]
                continue
            if isinstance(value, list) and type(key) is int and 0 <= key < len(value):
                value = value[key]
                continue
            raise ValueError("RESULT_PATH")
        if view == "full":
            return {"value": value}
        if view == "summary":
            return summary(value)
        if view == "exceptions":
            if isinstance(value, dict) and ("exceptions" in value or "errors" in value):
                value = value.get("exceptions", value.get("errors"))
            else:
                if isinstance(value, dict):
                    value = value.get("items", value.get("results", [value]))
                if isinstance(value, list):
                    value = [item for item in value if isinstance(item, dict) and
                             (item.get("success") is False or item.get("error") or item.get("status") in ("failed", "rejected"))]
        if isinstance(value, dict):
            value = value.get("items", value.get("results", value.get("assets", [value])))
        if not isinstance(value, list):
            raise ValueError("RESULT_COLLECTION_REQUIRED")
        items = value[offset:offset + limit]
        if fields:
            if any(not isinstance(item, dict) for item in items):
                raise ValueError("RESULT_FIELDS")
            items = [{key: item[key] for key in fields if key in item} for item in items]
        return {"total": len(value), "offset": offset, "items": items}
