import os
from pathlib import Path
import json
import sqlite3
import tempfile


def write_catalog(path, catalog, project, source):
    """/** @param path	目录文件 @param catalog	已核验目录 @param project	项目键 @param source	源码版本 @return 原子发布的只读目录 */"""
    from MCP.mcp_task_gateway import public_tools

    path = Path(path)
    fd, temporary = tempfile.mkstemp(dir=path.parent, suffix=".sqlite")
    os.close(fd)
    try:
        database = sqlite3.connect(temporary)
        try:
            with database:
                database.execute("CREATE TABLE metadata(name TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID")
                database.execute("CREATE TABLE tools(id TEXT PRIMARY KEY, description TEXT NOT NULL) WITHOUT ROWID")
                public = public_tools()
                database.executemany("INSERT INTO metadata VALUES (?, ?)", (
                    ("project", project), ("source", source), ("version", catalog.version()),
                    ("public", json.dumps(public, ensure_ascii=False, separators=(",", ":")))))
                for contract in public:
                    database.execute("INSERT INTO tools VALUES (?, ?)", (contract["name"],
                        json.dumps(contract, ensure_ascii=False, separators=(",", ":"))))
                for identity in catalog.tools:
                    database.execute("INSERT INTO tools VALUES (?, ?)", (identity,
                        json.dumps(catalog.describe(identity), ensure_ascii=False, separators=(",", ":"))))
        finally:
            database.close()
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
