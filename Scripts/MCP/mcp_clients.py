import sqlite3
from pathlib import Path
from MCP.mcp_result_store import ResultStore


RECOVERY_JOBS = """
    json_extract(payload, '$.environment')='editor' AND (
    json_extract(payload, '$.status') IN ('queued', 'running')
    OR json_extract(payload, '$.pie') = 1
    OR json_array_length(payload, '$.activities') > 0
    OR json_array_length(payload, '$.owned_dirty') > 0
    OR json_array_length(payload, '$.coordination.packages') > 0
    )
"""


def open_state(state_path, project_key, store=ResultStore):
    """/** @return 一次性创建或迁移服务数据库 */"""
    path = Path(state_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("CLIENT_STATE_PATH_REQUIRED")
    db = sqlite3.connect(path, check_same_thread=False)
    db.execute("PRAGMA journal_mode=WAL")
    if project_key:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS service_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
            db.execute("INSERT OR IGNORE INTO service_meta VALUES('project',?)", (project_key,))
            if db.execute("SELECT value FROM service_meta WHERE key='project'").fetchone()[0] != project_key:
                raise ValueError("STATE_PROJECT")
    db.execute("CREATE TABLE IF NOT EXISTS clients (digest TEXT PRIMARY KEY, touched REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS requests (owner TEXT, identity TEXT, fingerprint TEXT, outcome TEXT, finished REAL, PRIMARY KEY(owner, identity))")
    db.execute("CREATE TABLE IF NOT EXISTS jobs (identity TEXT PRIMARY KEY, owner TEXT, payload TEXT, updated REAL)")
    db.execute(
        "CREATE INDEX IF NOT EXISTS jobs_environment_updated ON jobs(json_extract(payload,'$.environment'),updated)")
    db.execute("CREATE INDEX IF NOT EXISTS editor_recovery_owner ON jobs(owner) WHERE " + RECOVERY_JOBS)
    db.commit()
    outputs = store(db)
    db.execute("""CREATE INDEX IF NOT EXISTS editor_schedule ON jobs(
        json_extract(payload,'$.status'),owner) WHERE json_extract(payload,'$.environment')='editor'""")
    db.execute("CREATE TABLE IF NOT EXISTS operators (owner TEXT PRIMARY KEY, payload TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS operator_pauses (target TEXT PRIMARY KEY, payload TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS operator_audit (sequence INTEGER PRIMARY KEY AUTOINCREMENT, payload TEXT)")
    db.commit()
    return db, outputs
