import copy
import secrets
from Tests.Reference import mcp_pipeline
import threading
import time

from MCP.mcp_result import McpBusinessError, public_value, result_artifacts, clean_result_artifacts
from pathlib import Path
from MCP.mcp_asset_scope import asset_targets, conflicting_packages
from Tests.Reference.mcp_clients import ClientRegistry
from Tests.Reference.mcp_asset_coordination import AssetCoordination
from Tests.Reference.mcp_scheduler import ordered
from MCP.mcp_response import response
from Tests.Reference.mcp_decision import assess, require_control


class JobConflict(McpBusinessError):
    """/** 任务操作的明确拒绝 */"""

    def __init__(self, code, details=None):
        """/** @param code 固定原因 @param details 必要证据 @return 拒绝结果 */"""
        super().__init__(response({"status": "rejected", "code": code, "details": details or {}}))


class JobQueue:
    """/** 原项目批次执行槽与活动归属 */"""

    def __init__(self, backend, catalog, clock=time.monotonic, start_worker=True, state_path=None, clients=None, event_journal=None, project_key=""):
        """/** @param backend 官方后端 @param catalog 契约目录 @param clock 时间来源 @param start_worker 启动执行循环 @return 批次调度 */"""
        self.backend = backend
        self.catalog = catalog
        self.event_journal = event_journal
        self.project_key = project_key
        backend.catalog = catalog
        self.clock = clock
        self.changed = threading.Condition(threading.RLock())
        self.on_change = None
        self.jobs = {}
        self.assets = AssetCoordination()
        self.queue = []
        self.clients = clients if clients is not None else ClientRegistry(clock, state_path)
        self.client_owners = set()
        self.writer = None
        self.pie_owner = None
        self.pie_batch = None
        self.pie_pending = False
        self.pie_idle_timeout = 30.0
        self.pie_max_lease = 180.0
        self.pie_started_at = None
        self.pie_last_active_at = None
        self.activity_owners = {}
        self.activity = None
        self.host_identity = None
        self.revision = 0
        self.draining = False
        self.host_changed = False
        self.shutdown_requested = False
        self.closed = False
        self.worker = None
        self.probe_lock = threading.Lock()
        self.observed_at = None
        self.call_active = False
        self.activity_retry_at = 0
        self.observe(force=True)
        self._restore_jobs()
        if self.clients.operators.work_source is None:
            self.clients.operators.work_source = self.operator_jobs
        if start_worker:
            self.worker = threading.Thread(target=self._loop, daemon=True, name="BBB-MCP-batches")
            self.worker.start()

    def connect(self, resume_key=None):
        """/** @param resume_key 原连接凭证 @return 本客户端私有凭证 */"""
        with self.changed:
            owners = {job["owner"] for job in self.jobs.values()} | set(self.activity_owners.values()) | self.client_owners
            if self.pie_owner is not None:
                owners.add(self.pie_owner)
            key = self.clients.connect(resume_key, owners)
            historical = "@" + self.clients.digest(key)
            for job in self.jobs.values():
                if job["owner"] == historical:
                    job["owner"] = key
            if self.pie_owner == historical:
                self.pie_owner = key
            self.activity_owners = {identity: key if owner == historical else owner for identity, owner in self.activity_owners.items()}
            return key

    def touch(self, client):
        """/** @param client 客户端凭证 @return 续期完成 */"""
        with self.changed:
            self.clients.touch(client)

    def _signal(self):
        self.revision += 1
        for job in self.jobs.values():
            signature = (job["owner"], job["status"], job["completed"], job["code"], tuple(job["dirty"]), repr(self.assets.view(job["id"])), repr(job.get("blocked")), job.get("execution"), tuple(sorted(key for key, owner in self.activity_owners.items() if owner == job["owner"])), self.activity.get("host_verified", False))
            if signature != job.get("signature"):
                job["signature"] = signature
                job["revision"] = job.get("revision", 0) + 1
                self._checkpoint(job)
        self.changed.notify_all()
        if self.on_change is not None:
            self.on_change()

    def _checkpoint(self, job):
        """/** @param job\t当前批次 @return 单向身份与执行边界的恢复证据 */"""
        record = {key: copy.deepcopy(job[key]) for key in ("id", "label", "status", "completed", "access", "scoped", "baseline", "dirty", "effects_completed", "code", "failed_index", "timings")}
        record["results"] = job["results"]
        record["result_keys"] = job.get("result_keys", [])
        if "progress" in job:
            record["progress"] = dict(job["progress"])
        if "previous_owner" in job:
            record["previous_owner"] = job["previous_owner"]
        record.update(owner=job["owner"][1:] if job["owner"].startswith("@") else self.clients.digest(job["owner"]),
            operator=job.get("operator"),
            segment_dirty=sorted(job.get("segment_dirty", set(job["baseline"]))), effect_scope=sorted(job.get("effect_scope", set())), save_pending=job.get("save_pending", False),
            environment="editor",
            operations=[{"tool": item["contract"]["id"], "arguments": item["arguments"]} for item in job["operations"]],
            targets=sorted(asset_targets(job["targets"])), owned_dirty=sorted(job["owned_dirty"]),
            coordination=self.assets.view(job["id"]), uncertain=sorted(job["uncertain"]),
            activities=sorted(job["activities"]), pie=job["id"] == self.pie_batch, host=list(job.get("host", self.host_identity)))
        for key in ("proof", "execution", "failure", "yield_versions", "cancel_requested", "move_recovery", "recovery_failure", "save_failure", "save_code"):
            if key in job:
                record[key] = copy.deepcopy(job[key])
        keys = self.clients.store_job(record)
        job.pop("previous_owner", None)
        if keys is not None:
            job["result_keys"] = keys
            job["results"] = []

    def _restore_jobs(self):
        """/** @return 恢复结果与保护范围 以核实流程接续中断写入 */"""
        active = {item["id"] if isinstance(item, dict) else item for item in self.activity.get("activities", [])}
        for record in self.clients.stored_editor_jobs():
            record.setdefault("results", [])
            if "coordination" not in record:
                if record["status"] in {"completed", "rejected", "cancelled", "closed"}:
                    self.clients.delete_job(record["id"])
                    continue
                raise JobConflict("STATE_HANDOVER_REQUIRED", {"batch": record["id"], "next": None})
            claim = record.pop("coordination")
            record.pop("environment")
            owner = "@" + record.pop("owner")
            self.clients[owner] = 0
            prepared = []
            try:
                prepared = self.catalog.prepare(record["operations"])
            except (ValueError, KeyError):
                prepared = [{"contract": {"id": item["tool"], "name": item["tool"].split(".")[-1]}, "arguments": item["arguments"], "access": record["access"], "world": "editor"} for item in record["operations"]]
            pie = record.pop("pie")
            host = tuple(record.pop("host"))
            record["host"] = host
            record.update(owner=owner, operations=prepared, targets=set(record["targets"]), owned_dirty=set(record["owned_dirty"]), activities=set(record["activities"]),
                await_activity=set(), started=True, submitted_at=self.clock(), started_at=self.clock(), uncertain=set(record.pop("uncertain")))
            record["segment_dirty"] = set(record["segment_dirty"])
            record["effect_scope"] = set(record["effect_scope"])
            if record["status"] == "queued" and record["completed"] == 0:
                record.update(status="cancelled", code="INTERRUPTED_BEFORE_DISPATCH")
            interrupted = record["status"] in {"running", "queued"}
            if interrupted:
                code = "GATEWAY_RESTARTED" if host == self.host_identity else "HOST_EPOCH_CHANGED"
                record.update(status="failed", code=code, execution="unknown", failure={"code": code})
            if host == self.host_identity and (interrupted or claim["phase"] == "fault"):
                appeared = set(self.activity.get("dirty_packages", [])) - record["segment_dirty"]
                record["owned_dirty"].update(conflicting_packages(appeared, claim["packages"]))
                record["dirty"] = sorted(record["owned_dirty"] & set(self.activity.get("dirty_packages", [])))
                record["uncertain"].update(claim["packages"])
                self.assets.hold(record["id"], claim["packages"], "fault")
                self.assets.claims[record["id"]]["attempts"] = max(0, claim.get("attempts", 0) - 1)
                self.assets.fault(record["id"], set(claim["packages"]) | set(record["dirty"]), claim.get("code"), self.clock() - 2)
            if host != self.host_identity:
                record["owned_dirty"] = set()
                record["dirty"] = []
                record["uncertain"] = set()
                if interrupted:
                    try:
                        record.setdefault("proof", {})["host_readback"] = self.backend.reconcile(set(claim["packages"]))
                    except Exception as error:
                        record.setdefault("proof", {})["host_readback"] = {"code": "HOST_READBACK_PENDING", "type": type(error).__name__}
                if record.get("move_recovery") and record["status"] not in {"cancelled", "closed"}:
                    self.assets.fault(record["id"], claim["packages"] or record["targets"], "MOVE_HOST_CHANGED", self.clock())
            self.jobs[record["id"]] = record
            self.activity_owners.update({identity: owner for identity in record["activities"] & active})
            if pie and self.activity.get("pie_active"):
                self.pie_owner = owner
                self.pie_batch = record["id"]
        if self.jobs:
            with self.changed:
                self._prune_results()
                self._signal()

    def _prune_results(self):
        """/** @return 回收已交接短批次 保留必要结果重放 */"""
        finished = [job for job in self.jobs.values() if job["status"] in {"completed", "rejected", "failed", "cancelled", "closed"} and job["id"] not in self.assets.claims and job["id"] != self.pie_batch and not job["activities"] & set(self.activity_owners)]
        finished.sort(key=lambda job: job["submitted_at"])
        for job in finished:
            if self.clock() - job["submitted_at"] > 3600 or len(self.jobs) >= 256:
                del self.jobs[job["id"]]
                self.clients.delete_job(job["id"])
                self._clean_outputs(job["id"])

    def _clean_outputs(self, batch):
        """/** @param batch\t本队列批次 @return 回收所属图像输出 */"""
        if hasattr(self.backend, "project"):
            clean_result_artifacts(Path(self.backend.project) / "Saved/temp/McpResults" / batch)

    def observe(self, force=False):
        """/** @param force 边界立即核验 @return 共享实际快照 */"""
        if not force and self.call_active and self.activity is not None:
            return copy.deepcopy(self.activity)
        if not self.probe_lock.acquire(blocking=force):
            return copy.deepcopy(self.activity)
        try:
            if not force and self.observed_at is not None and self.clock() - self.observed_at < 1:
                return copy.deepcopy(self.activity)
            try:
                snapshot = self.backend.probe()
            except Exception:
                if self.activity is None:
                    raise
                with self.changed:
                    previous = self.activity
                    self.activity = {**previous, "host_verified": False}
                    self.draining = True
                    self.observed_at = self.clock()
                    if previous != self.activity:
                        self._signal()
                    return copy.deepcopy(self.activity)
            identity = (snapshot["process_id"], snapshot["host_instance"])
            business = {key: snapshot.get(key) for key in ("process_id", "host_instance", "editor_world", "pie_active", "pie_generation", "worlds", "activities", "dirty_packages")}
            business["shutdown"] = snapshot.get("shutdown", {})
            hosts = snapshot.get("project_hosts", {})
            business["host_exclusive"] = hosts.get("verified", True) and hosts.get("exclusive", True)
            business["host_verified"] = hosts.get("verified", True)
            with self.changed:
                previous = self.activity
                if self.host_identity is None:
                    self.host_identity = identity
                if self.host_identity != identity:
                    self.host_changed = True
                if business["shutdown"].get("status") in {"shutdown_blocked", "shutdown_failed"}:
                    self.shutdown_requested = False
                self.draining = self.shutdown_requested or self.host_changed or not business["host_exclusive"]
                self.activity = business
                self.observed_at = self.clock()
                if previous != business:
                    self._signal()
                active = {item["id"] if isinstance(item, dict) else item for item in business.get("activities", [])}
                self.activity_owners = {key: owner for key, owner in self.activity_owners.items() if key in active}
                if not self.pie_pending and not business.get("pie_active") and not business.get("worlds"):
                    self.pie_owner = None
                    self.pie_batch = None
                    self.pie_started_at = None
                    self.pie_last_active_at = None
                elif business.get("pie_active") and self.pie_started_at is None:
                    now = self.clock()
                    self.pie_started_at = now
                    self.pie_last_active_at = now
                return copy.deepcopy(business)
        finally:
            self.probe_lock.release()

    def _prepare_phase(self, job):
        group = job["phases"].pop(0)
        operations = mcp_pipeline.resolve(group, job["names"], job, self.clients)
        prepared = self.catalog.prepare(operations)
        self.catalog.verify_host(prepared, self.backend)
        for item in prepared:
            if item["contract"].get("scope", {}).get("kind") == "world" and item["access"] != "read":
                item["world_targets"] = sorted(asset_targets(self.activity.get("editor_world")))
                item["targets"] = sorted(set(item["world_targets"]) | asset_targets(item["targets"]))
                item["scoped"] = bool(item["targets"])
                if not item["scoped"]:
                    raise JobConflict("EDITOR_WORLD_REQUIRED", {"hint": "先打开已保存的项目地图"})
        for item in prepared:
            if item["access"] == "write" and item["world"] == "editor" and not item.get("scoped"):
                raise JobConflict("TOOL_SCOPE_INVALID", {"tool": item["contract"]["id"], "hint": "工具范围声明待维护"})
        if job["phases"] and any(item["access"] != "read" for item in prepared):
            raise ValueError("REFERENCE_REQUIRES_READ_PREFIX")
        return prepared

    def _advance(self, job):
        job["failed_index"] = job["completed"]
        try:
            if job.get("collection"):
                size = self.clients.result_bytes(job)
                operations = mcp_pipeline.next_chunk(job["collection"], job["timings"]["operations_seconds"][-1], size, bool(self.queue))
                prepared = self.catalog.prepare(operations)
                self.catalog.verify_host(prepared, self.backend)
                if prepared[0]["access"] != "read":
                    raise ValueError("WORKFLOW_REQUIRES_READ")
            else:
                prepared = self._prepare_phase(job)
        except ValueError as error:
            raise McpBusinessError({"status": "rejected", "code": "ARGUMENT_INVALID",
                "details": str(error), "execution": {"state": "rejected"}}) from error
        with self.changed:
            self.assets.release(job["id"])
            if job.get("cancel_requested") or self.draining:
                job.update(status="cancelled", code="INTERRUPTED_BEFORE_DISPATCH")
            else:
                job["operations"].extend(prepared)
                job.update(status="queued", failed_index=None, code=None,
                    access="read" if all(item["access"] == "read" for item in prepared) else "write",
                    scoped=all(item.get("scoped", item["access"] == "read") for item in prepared),
                    targets=set().union(*(asset_targets(item.get("targets", [])) for item in prepared)))
                self.queue.append(job["id"])
            self._signal()

    def submit(self, client, operations, label=""):
        """/** @param client 客户端 @param operations 完整批次 @param label 阶段用途 @return 即时接收结果 */"""
        self.touch(client)
        registration = self.clients.operators.identity(client)
        event_task = ""
        with self.clients.condition:
            current_operator = self.clients.operators.rows.get(self.clients.operators.owner(client))
            if current_operator and not current_operator.get("ended"):
                event_task = current_operator.get("task", "")
        collection = operations if isinstance(operations, dict) and "workflow" in operations else None
        if collection:
            phases, names = [], {}
            prepared = self.catalog.prepare(mcp_pipeline.next_chunk(collection))
            self.catalog.verify_host(prepared, self.backend)
            if prepared[0]["access"] != "read":
                raise ValueError("WORKFLOW_REQUIRES_READ")
        else:
            phases, names = mcp_pipeline.phases(operations, self.catalog)
            prepared = self._prepare_phase({"phases": phases, "names": names, "owner": client})
        with self.changed:
            if registration is not None:
                current = self.clients.operators.require(client)
                if current["id"] != registration:
                    raise JobConflict("OPERATOR_REQUIRED")
            self._prune_results()
            if self.draining:
                raise JobConflict("HOST_DRAINING")
            if len(self.queue) >= 64 or len(self.jobs) >= 256:
                raise JobConflict("QUEUE_CAPACITY", {"next": None})
            identity = secrets.token_hex(8)
            job = {"id": identity, "owner": client, "label": label, "operations": prepared, "phases": phases, "names": names,
                "status": "queued", "completed": 0, "results": [], "submitted_at": self.clock(),
                "access": "read" if all(item["access"] == "read" for item in prepared) else "write",
                "targets": set().union(*(asset_targets(item.get("targets", [])) for item in prepared)) if all(item.get("scoped", item["access"] == "read") for item in prepared) else set(),
                "scoped": all(item.get("scoped", item["access"] == "read") for item in prepared),
                "baseline": [], "dirty": [], "owned_dirty": set(), "await_activity": set(), "started": False,
                "activities": set(), "effects_completed": 0, "timings": {"operations_seconds": []},
                "code": None, "failed_index": None, "uncertain": set(), "host": self.host_identity,
                "operator": self.clients.operators.identity(client), "event_task": event_task or label,
                "event_source": "panel" if event_task == "面板调度" else "ai"}
            if collection:
                job["collection"] = collection
                job["progress"] = {"workflow": collection["workflow"], "processed": 0, "total": len(collection["targets"])}
            self.jobs[identity] = job
            self.queue.append(identity)
            self._signal()
            return self._job_view(job)

    def _reason(self, job, activity):
        operators = self.clients.operators
        operations = job["operations"][job["completed"]:]
        code, blocked, packages = assess(
            job, activity, self.assets, self.jobs, operators, self.activity_owners,
            self.pie_owner, self.draining, all(self._is_corrective(item) for item in operations))
        job.pop("blocked", None)
        job["prepare_dirty"] = packages
        if blocked:
            job["blocked"] = blocked
        return code

    def _is_corrective(self, operation):
        """/** @param operation 已校验操作 @return 保存 停止或明确授权丢弃的重载收尾操作 */"""
        contract = operation["contract"]
        if contract["name"] in {"save_assets", "StopPIE"} or contract.get("action") == "stop_pie":
            return True

        if contract["id"] != "editor.reload_assets_from_disk":
            return False

        arguments = operation["arguments"]
        targets = asset_targets(arguments.get("asset_paths", []))
        discarded = asset_targets(arguments.get("discard_dirty_packages", []))
        return arguments.get("dry_run", True) is False and bool(targets) and targets == discarded

    def operator_jobs(self):
        """/** @return 批次 保存恢复 持续活动及 PIE 的真实归属 */"""
        with self.changed:
            rows = [dict(row) for row in self.jobs.values()]
            for row in rows:
                if row["id"] in self.assets.claims and row["status"] not in {"queued", "running"}:
                    row["status"] = "recovering"
            rows.extend({"owner": owner, "status": "running"} for owner in self.activity_owners.values())
            if self.pie_owner is not None:
                rows.append({"id": self.pie_batch, "owner": self.pie_owner, "status": "running"})
            return rows

    def wake(self):
        """/** @return 唤醒调度线程 */"""
        with self.changed:
            self.changed.notify_all()

    def detach(self):
        """/** @return 停止本调度循环并保留编辑器宿主 */"""
        self.close()

    def pie_lease_remaining(self):
        """/** @return 当前共享 PIE 距离自动回收的剩余秒数 */"""
        if not self.activity or not self.activity.get("pie_active") or self.pie_started_at is None:
            return None
        now = self.clock()
        max_remaining = self.pie_max_lease - (now - self.pie_started_at)
        owner_busy = (self.pie_owner is not None and (
            any(row["owner"] == self.pie_owner and row["status"] in {"queued", "running"} for row in self.jobs.values())
            or self.pie_owner in self.activity_owners.values()))
        if owner_busy:
            return max(0, int(round(max_remaining)))
        idle_base = self.pie_last_active_at if self.pie_last_active_at is not None else self.pie_started_at
        idle_remaining = self.pie_idle_timeout - (now - idle_base)
        return max(0, int(round(min(max_remaining, idle_remaining))))

    def run_once(self):
        """/** @return 执行一个可调度批次 */"""
        activity = self.observe()
        now = self.clock()
        owner_has_work = (self.pie_owner is not None and (
            any(row["owner"] == self.pie_owner and row["status"] in {"queued", "running"} for row in self.jobs.values())
            or self.pie_owner in self.activity_owners.values()))
        if self.pie_owner is not None and owner_has_work:
            self.pie_last_active_at = now
        closing_pie = self.pie_owner is not None and self.clients.operators.releasing(self.pie_owner) and not owner_has_work
        owner_expired = self.pie_owner is not None and ((now >= self.clients.get(self.pie_owner, 0) and not self.clients.operators.releasing(self.pie_owner)) or self.clients.operators.ended(self.pie_owner))
        pie_idle_expired = (self.pie_owner is not None and bool(activity.get("pie_active")) and not owner_has_work
            and self.pie_last_active_at is not None and now - self.pie_last_active_at >= self.pie_idle_timeout)
        automation_running = any(str(item.get("id") if isinstance(item, dict) else item).startswith("automation:") for item in activity.get("activities", []))
        pie_lease_expired = (self.pie_owner is not None and bool(activity.get("pie_active")) and not automation_running
            and self.writer is None and self.pie_started_at is not None and now - self.pie_started_at >= self.pie_max_lease)
        if self.pie_owner is not None and (closing_pie or owner_expired or pie_idle_expired or pie_lease_expired) and now >= self.activity_retry_at and not self.draining:
            reclaim_code = "PIE_LEASE_EXPIRED" if pie_lease_expired else "PIE_IDLE_TIMEOUT" if pie_idle_expired else "PIE_OWNER_ENDED"
            self.activity_retry_at = now + 15
            try:
                contract = next(item for item in self.catalog.tools.values() if item["name"] == "StopPIE" or item.get("action") == "stop_pie")
                self.call_active = True
                self.backend.invoke(contract, {})
                self._wait_pie(False, self.jobs.get(self.pie_batch))
                self.cleanup_failure = None
                if self.event_journal is not None:
                    self.event_journal.append(project=self.project_key, source="system", task="PIE自动回收", tool="app.StopPIE", kind="complete", code=reclaim_code)
            except Exception as error:
                self.cleanup_failure = {"code": "ACTIVITY_CLEANUP_FAILED", "error": str(error)}
            finally:
                self.call_active = False
            self.observe(force=True)
            return True
        with self.changed:
            if self.writer is not None:
                return False
            now = self.clock()
            for identity in list(self.queue):
                job = self.jobs[identity]
                if (now >= self.clients.get(job["owner"], 0) and not self.clients.operators.releasing(job["owner"])) or self.clients.operators.ended(job["owner"], job.get("operator")):
                    job["status"], job["code"] = "cancelled", "CLIENT_EXPIRED"
                    if job["completed"] or job["owned_dirty"] or job["activities"]:
                        job["status"], job["execution"] = "failed", "partial"
                        job["dirty"] = sorted(job["owned_dirty"] & set(activity.get("dirty_packages", [])))
                        job["failure"] = {"code": "CLIENT_EXPIRED"}
                        self.assets.fault(job["id"], job["dirty"], "CLIENT_EXPIRED", self.clock())
                    if job["status"] == "cancelled":
                        self.assets.release(job["id"])
                    self.queue.remove(identity)
                    self._signal()
            selected = None
            for job in ordered([self.jobs[identity] for identity in self.queue], self.clients.operators):
                reason = self._reason(job, activity)
                if reason is None:
                    selected = job
                    break
                if job["code"] != reason:
                    job["code"] = reason
                    self._event(job, "batch_blocked", "run", code=reason, batch=job["id"])
                    self._signal()
            recoveries = [self.jobs[identity] for identity, claim in self.assets.claims.items()
                if claim["phase"] == "fault" and claim["retry_at"] is not None and claim["retry_at"] <= now
                and not self.clients.operators.paused(self.jobs[identity]["owner"])
                and not activity.get("pie_active") and not activity.get("worlds")]
            if recoveries and not self.draining:
                candidates = recoveries + ([selected] if selected is not None else [])
                selected = ordered(candidates, self.clients.operators)[0]
                if selected in recoveries:
                    self.writer = selected["id"]
            if selected is None:
                return False
        if selected["status"] != "queued":
            self._reconcile(selected)
            return True
        with self.changed:
            if selected["status"] != "queued" or selected["id"] not in self.queue:
                return True
            if self.writer is not None:
                return False
            self.queue.remove(selected["id"])
            selected["status"], selected["code"] = "running", None
            selected.pop("blocked", None)
            if not selected["started"]:
                selected["baseline"] = list(activity.get("dirty_packages", []))
                selected["started"] = True
                selected["started_at"] = self.clock()
                selected["timings"] = {"queue_seconds": self.clock() - selected["submitted_at"], "operations_seconds": []}
            if selected.get("yield_dirty") is not None:
                appeared = set(activity.get("dirty_packages", [])) - set(selected.pop("yield_dirty"))
                if selected["scoped"]:
                    appeared = conflicting_packages(appeared, selected["targets"])
                selected["owned_dirty"].update(appeared)
            selected["await_activity"].clear()
            if selected["access"] != "read":
                self.writer = selected["id"]
                for identity, claim in list(self.assets.claims.items()):
                    if claim["phase"] == "fault" and self.jobs[identity]["owner"] == selected["owner"]:
                        selected["owned_dirty"].update(conflicting_packages(self.jobs[identity]["owned_dirty"], selected["targets"]))
            self.assets.hold(selected["id"], selected["targets"] | selected["owned_dirty"], "executing")
            self._signal()
        self._execute(selected)
        return True

    def _execute(self, job):
        operation = {}
        if not job.get("event_started"):
            job["event_started"] = True
            self._event(job, "batch_start", "run")
        if job.get("yield_versions") is not None and job.pop("yield_versions") != self._saved_versions(job):
            with self.changed:
                job.update(status="failed", code="RESUME_ASSET_CHANGED", execution="partial")
                self.assets.release(job["id"])
                self.writer = None
                self._signal()
            return
        before_dirty = set(self.activity.get("dirty_packages", []))
        job["segment_dirty"] = before_dirty
        job["segment_activities"] = {item["id"] if isinstance(item, dict) else item for item in self.activity.get("activities", [])}
        try:
            if job["access"] != "read":
                current = self.observe(force=True)
                if hasattr(self.backend, "expand_scope"):
                    self.call_active = True
                    try:
                        for item in job["operations"][job["completed"]:]:
                            if item["access"] != "read":
                                job["targets"].update(self.backend.expand_scope(item))
                    finally:
                        self.call_active = False
                    current = self.observe(force=True)
                    job["owned_dirty"].update(set(current.get("dirty_packages", [])) - before_dirty)
                for item in job["operations"][job["completed"]:]:
                    if item["contract"].get("scope", {}).get("kind") == "world" and item["access"] != "read" and asset_targets(item["world_targets"]) != asset_targets(current.get("editor_world")):
                        raise JobConflict("EDITOR_WORLD_CHANGED")
                reason = self._reason(job, current)
                if reason:
                    self._event(job, "batch_blocked", "run", code=reason)
                    with self.changed:
                        job["status"], job["code"] = "queued", reason
                        self.queue.append(job["id"])
                        self.assets.hold(job["id"], job["owned_dirty"], "waiting")
                        self.writer = None
                        self._signal()
                    return
                with self.changed:
                    packages = job.pop("prepare_dirty", set())
                    job["owned_dirty"].update(packages)
                    if packages:
                        job.setdefault("proof", {})["prepared"] = sorted(
                            set(job.get("proof", {}).get("prepared", [])) | packages)
                    self.assets.hold(job["id"], job["targets"] | job["owned_dirty"], "executing")
                    self._checkpoint(job)
                if packages and not self._save_owned(job, current):
                    self._recover(job, job.get("save_code", "SAVE_FAILED"), "partial", settle=False)
                    return
            for index in range(job["completed"], len(job["operations"])):
                if self._yield_operator(job):
                    return
                operation = job["operations"][index]
                job["failed_index"] = index
                job["effect_scope"] = asset_targets(operation.get("targets", []))
                contract = operation["contract"]
                event_step = (index + 1, len(job["operations"]) + sum(map(len, job.get("phases", []))))
                start_pie = contract["name"] == "StartPIE" or contract.get("action") == "start_pie"
                stop_pie = contract["name"] == "StopPIE" or contract.get("action") == "stop_pie"
                if operation["world"] == "pie" and not self.activity.get("pie_active"):
                    raise JobConflict("PIE_REQUIRED")
                if operation["access"] != "read" and operation["world"] == "editor" and (self.activity.get("pie_active") or self.activity.get("worlds")):
                    raise JobConflict("EDITOR_WORLD_REQUIRED")
                if start_pie:
                    with self.changed:
                        if self.activity.get("pie_active") or self.activity.get("worlds"):
                            raise JobConflict("PIE_ALREADY_ACTIVE")
                        if self.pie_owner not in {None, job["owner"]}:
                            raise JobConflict("PIE_OWNED")
                        self.pie_owner = job["owner"]
                        self.pie_batch = job["id"]
                        self.pie_pending = True
                        self.pie_started_at = self.clock()
                        self.pie_last_active_at = self.pie_started_at
                before_activities = {item["id"] if isinstance(item, dict) else item for item in self.activity.get("activities", [])}
                job["segment_activities"] = before_activities
                before_dirty = set(self.activity.get("dirty_packages", []))
                job["segment_dirty"] = before_dirty
                with self.changed:
                    self._checkpoint(job)
                self.call_active = True
                called_at = self.clock()
                event_started_at = time.monotonic()
                self._event(job, "step_start", contract["id"], step=event_step)
                try:
                    result = self.backend.invoke(contract, operation["arguments"])
                finally:
                    self.call_active = False
                if result is False and operation["access"] != "read":
                    raise McpBusinessError({"success": False, "code": "OPERATION_FALSE", "execution": {"state": "unknown"}})
                job["timings"]["operations_seconds"].append(self.clock() - called_at)
                if hasattr(self.backend, "project"):
                    result = result_artifacts(result, Path(self.backend.project) / "Saved/temp/McpResults" / job["id"])
                output = public_value(result)
                del result
                self._event(job, "step_complete", contract["id"], step=event_step,
                    duration_ms=(time.monotonic() - event_started_at) * 1000)
                with self.changed:
                    job["results"].append(output)
                    job["completed"] += 1
                    if job.get("collection"):
                        job["progress"]["processed"] = job["collection"]["offset"]
                    self._checkpoint(job)
                del output
                if operation["access"] != "read":
                    job["effects_completed"] += 1
                if start_pie or stop_pie:
                    self._wait_pie(start_pie, job)
                    self.pie_pending = False
                    if start_pie:
                        self.pie_last_active_at = self.clock()
                    if stop_pie:
                        self.pie_started_at = None
                        self.pie_last_active_at = None
                elif self.pie_owner == job["owner"]:
                    self.pie_last_active_at = self.clock()
                if operation["access"] != "read":
                    snapshot = self.observe(force=True)
                    if not snapshot["host_verified"]:
                        raise RuntimeError("HOST_UNVERIFIED")
                    job["owned_dirty"].update(set(snapshot.get("dirty_packages", [])) - before_dirty)
                    with self.changed:
                        self._checkpoint(job)
                    for item in snapshot.get("activities", []):
                        identity = item["id"] if isinstance(item, dict) else item
                        if identity not in before_activities:
                            self.activity_owners[identity] = job["owner"]
                            job["activities"].add(identity)
                            if not isinstance(item, dict) or (item.get("blocking", True) and item.get("wait", True)):
                                job["await_activity"].add(identity)
                    if job["await_activity"]:
                        self._yield_activity(job, snapshot)
                        return
            if job.get("phases") or (job.get("collection") and job["progress"]["processed"] < job["progress"]["total"]):
                self._advance(job)
                return
            job.pop("collection", None)
            current = self.observe(force=job["access"] != "read")
            if job["access"] != "read" and not current["host_verified"]:
                raise RuntimeError("HOST_UNVERIFIED")
            if not self._save_owned(job, current):
                self._recover(job, job.get("save_code", "SAVE_FAILED"), "partial", settle=False)
                return
            self._finish(job)
        except JobConflict as error:
            step_pending = bool(operation) and isinstance(job.get("failed_index"), int) and job["completed"] <= job["failed_index"]
            self._event(job, "step_blocked" if step_pending else "batch_blocked",
                operation.get("contract", {}).get("id", "run") if step_pending else "run",
                code=error.value.get("code"),
                step=(job["failed_index"] + 1, len(job["operations"])) if step_pending else None)
            if job["effects_completed"]:
                job["failure"] = copy.deepcopy(error.value)
                self._recover(job, error.value["code"], "partial")
                return
            with self.changed:
                job["status"], job["code"] = "rejected", error.value["code"]
                self.assets.release(job["id"])
                if self.writer == job["id"]:
                    self.writer = None
                if not self.activity.get("pie_active"):
                    self.pie_owner = None
                    self.pie_batch = None
                    self.pie_pending = False
                self._signal()
        except McpBusinessError as error:
            state = error.value.get("execution", {}).get("state")
            step_pending = bool(operation) and isinstance(job.get("failed_index"), int) and job["completed"] <= job["failed_index"]
            self._event(job, ("step_blocked" if state == "rejected" else "step_error") if step_pending else "batch_error",
                operation.get("contract", {}).get("id", "run") if step_pending else "run",
                code=error.value.get("code", "TOOL_FAILED"),
                step=(job["failed_index"] + 1, len(job["operations"])) if step_pending else None)
            job["failure"] = copy.deepcopy(error.value)
            job["failure"]["operation"] = job["failed_index"]
            recovery = error.value.get("execution", {}).get("details", {}).get("recovery")
            if recovery is not None and operation.get("contract", {}).get("id") in {"assets.move_assets_batch", "assets.move_assets_preserving_external_actor_references"}:
                paths = [row[key] for row in recovery.get("assets", []) for key in ("source", "destination")]
                paths.extend(recovery.get("referencer_packages", []))
                if conflicting_packages(asset_targets(paths), job["targets"]) != asset_targets(paths):
                    error.value.update(code="MOVE_RECOVERY_INVALID", execution={"state": "unknown"})
                    job["failure"] = copy.deepcopy(error.value)
                if conflicting_packages(asset_targets(paths), job["targets"]) == asset_targets(paths):
                    job["move_recovery"] = copy.deepcopy(recovery)
            for need in job["failure"].get("needs", []):
                if need["path"].startswith("/arguments"):
                    need["path"] = "/operations/" + str(job["failed_index"]) + need["path"]
            if operation.get("access") == "read" and job["effects_completed"]:
                self._recover(job, "READ_FAILED", "partial")
                return
            if job["access"] == "read" or operation.get("access") == "read":
                with self.changed:
                    job["status"], job["code"] = "rejected", "READ_FAILED"
                    self.assets.release(job["id"])
                    if self.writer == job["id"]:
                        self.writer = None
                    self._signal()
                return
            state = error.value.get("execution", {}).get("state", "unknown")
            code = error.value.get("code", "TOOL_FAILED")
            if state == "rejected":
                current = self.observe(force=True)
                if self.pie_batch == job["id"] and contract["name"] == "StartPIE":
                    self.pie_pending = False
                    if not current.get("pie_active") and not current.get("worlds"):
                        self.pie_owner = None
                        self.pie_batch = None
                dirty = sorted((job["owned_dirty"] | (set(current.get("dirty_packages", [])) - before_dirty)) & set(current.get("dirty_packages", [])))
                if dirty or job["effects_completed"]:
                    job["dirty"] = dirty
                    self._recover(job, "REJECTION_STATE_CHANGED", "partial")
                    return
                with self.changed:
                    job["status"], job["code"] = "rejected", code
                    self.assets.release(job["id"])
                    if self.writer == job["id"]:
                        self.writer = None
                    self._signal()
                return
            self._recover(job, code, state)
        except Exception as error:
            step_pending = bool(operation) and isinstance(job.get("failed_index"), int) and job["completed"] <= job["failed_index"]
            self._event(job, "step_error" if step_pending else "batch_error",
                operation.get("contract", {}).get("id", "run") if step_pending else "run",
                code="EXECUTION_UNVERIFIED", step=(job["failed_index"] + 1, len(job["operations"])) if step_pending else None)
            job["failure"] = {"error": str(error), "type": type(error).__name__}
            if operation.get("access") == "read" and job["effects_completed"]:
                self._recover(job, "READ_FAILED", "partial")
                return
            if job["access"] == "read" or operation.get("access") == "read":
                with self.changed:
                    job["status"], job["code"] = "rejected", "READ_FAILED"
                    self.assets.release(job["id"])
                    if self.writer == job["id"]:
                        self.writer = None
                    self._signal()
                return
            self._recover(job, "EXECUTION_UNVERIFIED", "unknown")

    def _wait_pie(self, running, job):
        deadline = self.clock() + 30
        while self.clock() < deadline and not self.closed:
            snapshot = self.observe(force=True)
            if not snapshot["host_verified"]:
                raise RuntimeError("HOST_UNVERIFIED")
            active = bool(snapshot.get("pie_active") or snapshot.get("worlds"))
            if active == running:
                return
            time.sleep(0.1)
        raise McpBusinessError({"success": False, "code": "PIE_TRANSITION_UNVERIFIED", "execution": {"state": "unknown"}})

    def _yield_activity(self, job, snapshot):
        """/** @param job 已派发批次 @param snapshot 活动证据 @return 让出执行槽等待活动 */"""
        with self.changed:
            job["status"], job["code"] = "queued", "ACTIVITY_RUNNING"
            job["yield_dirty"] = list(snapshot.get("dirty_packages", []))
            self.queue.insert(0, job["id"])
            if self.writer == job["id"]:
                self.writer = None
            self._signal()

    def _saved_versions(self, job):
        """/** @param job	当前批次 @return 让行范围的磁盘版本 */"""
        if not hasattr(self.backend, "project"):
            return None
        content = Path(self.backend.project) / "Content"
        values = []
        for package in sorted(job["targets"]):
            if not package.startswith("/Game/"):
                continue
            base = content / package.removeprefix("/Game/")
            if base.is_dir():
                for path in sorted(base.rglob("*")):
                    if path.suffix not in {".uasset", ".umap"} or not path.is_file():
                        continue
                    state = path.stat()
                    values.append((str(path), state.st_size, state.st_mtime_ns))
                continue
            for suffix in (".uasset", ".umap"):
                path = base.with_suffix(suffix)
                state = path.stat() if path.is_file() else None
                values.append((str(path), state.st_size if state else None, state.st_mtime_ns if state else None))
        return values

    def _yield_operator(self, job):
        """/** @param job	当前批次 @return 已保存并让出执行槽 */"""
        operators = self.clients.operators
        cancel = job.get("cancel_requested") or operators.ended(job["owner"], job.get("operator"))
        pause = operators.paused(job["owner"])
        higher = False
        with self.changed:
            for candidate in ordered([self.jobs[identity] for identity in self.queue], operators):
                if operators.level(candidate["owner"]) >= operators.level(job["owner"]):
                    break
                if conflicting_packages(job["targets"], candidate["targets"]):
                    continue
                if self._reason(candidate, self.activity) is None:
                    higher = True
                    break
        if not cancel and not pause and not higher:
            return False
        if not self._save_owned(job):
            self._recover(job, job.get("save_code", "SAVE_FAILED"), "partial", settle=False)
            return True
        with self.changed:
            self.assets.release(job["id"])
            job.update(status="queued", code="OPERATOR_PAUSED" if pause else "PRIORITY_YIELD")
            if cancel:
                job.update(status="cancelled", code="OPERATOR_CANCELLED", execution="partial")
            if not cancel:
                job["yield_versions"] = self._saved_versions(job)
                self.queue.append(job["id"])
            if self.writer == job["id"]:
                self.writer = None
            self._signal()
        return True

    def _save_owned(self, job, current=None):
        """/** @param job	所属批次 @return 自有修改完成保存与回读 */"""
        if not job["owned_dirty"]:
            return True
        for attempt in range(3):
            if current is None:
                current = self.observe(force=True)
            if not current["host_verified"] or self.draining:
                job["save_code"] = "HOST_UNVERIFIED"
                return False
            job["dirty"] = sorted(conflicting_packages(current.get("dirty_packages", []), job["owned_dirty"]))
            if not job["dirty"]:
                return True
            conflicts = self.assets.conflicts(job["id"], job["dirty"])
            if any(self.jobs[item["batch"]]["owner"] != job["owner"] for item in conflicts):
                job["save_code"] = "ASSET_OWNERSHIP_CONFLICT"
                return False
            with self.changed:
                self.assets.hold(job["id"], job["targets"] | job["owned_dirty"], "saving")
                self._signal()
            before = set(current.get("dirty_packages", []))
            started = self.clock()
            try:
                self.call_active = True
                proof = self.backend.finalize(list(job["dirty"]))
                evidence = job.setdefault("proof", {})
                for key in ("saved", "compiled"):
                    evidence[key] = sorted(set(evidence.get(key, [])) | set(proof.get(key, [])))
                evidence["readback"] = proof.get("readback", not proof.get("failures"))
            except Exception as error:
                job["uncertain"].update(job["dirty"])
                job["save_failure"] = copy.deepcopy(error.value) if isinstance(error, McpBusinessError) else {"error": str(error)}
                job["save_code"] = job["save_failure"].get("code", "SAVE_FAILED")
                return False
            finally:
                self.call_active = False
                job["timings"]["finalize_seconds"] = job["timings"].get("finalize_seconds", 0) + self.clock() - started
            current = self.observe(force=True)
            job["owned_dirty"].update(set(current.get("dirty_packages", [])) - before)
            job["dirty"] = sorted(conflicting_packages(current.get("dirty_packages", []), job["owned_dirty"]))
            if proof.get("failures"):
                job["save_failure"] = proof["failures"]
                job["save_code"] = "SAVE_FAILED"
                job["uncertain"].update(item["package"] for item in proof["failures"])
                return False
            if proof.get("readback") is False:
                job["save_code"] = "ASSET_READBACK_FAILED"
                job["uncertain"].update(before & job["owned_dirty"])
                return False
            if not job["dirty"] and current["host_verified"] and not self.draining:
                return True
            current = None
        job["save_code"] = "SAVE_INCOMPLETE"
        return not job["dirty"]

    def _finish(self, job):
        """/** @param job	已完成收尾批次 @return 发布结果并释放资产 */"""
        with self.changed:
            failed = bool(job.get("failure"))
            job["status"] = "failed" if failed else "completed"
            if not failed:
                job["code"] = None
                job["failed_index"] = None
                job["execution"] = "completed"
            job["dirty"] = []
            job["uncertain"].clear()
            job.pop("save_failure", None)
            job.pop("save_code", None)
            job.setdefault("proof", {})["dirty"] = []
            job["timings"]["total_seconds"] = self.clock() - job["submitted_at"]
            self._event(job, "batch_error" if failed else "batch_complete", "run",
                code=job.get("code"), duration_ms=job["timings"]["total_seconds"] * 1000, batch=job["id"])
            self.assets.release(job["id"])
            for identity, claim in list(self.assets.claims.items()):
                if job["access"] != "read" and claim["phase"] == "fault" and self.jobs[identity]["owner"] == job["owner"] and conflicting_packages(claim["packages"], job["targets"] | job["owned_dirty"]) == set(claim["packages"]):
                    previous = self.jobs[identity]
                    previous["dirty"] = []
                    previous["uncertain"].clear()
                    previous.setdefault("proof", {})["resolved_by"] = job["id"]
                    self.assets.release(identity)
            if self.writer == job["id"]:
                self.writer = None
            self._signal()

    def _event(self, job, kind, tool, code=None, duration_ms=None, batch=None, step=None):
        """/** @param job 当前批次 @param kind 事件阶段 @param tool 工具标识 @return 已追加脱敏事件 */"""
        if self.event_journal is None:
            return
        self.event_journal.append(project=self.project_key, source=job.get("event_source", "ai"),
            task=job.get("event_task", job.get("label", "")),
            tool=tool, kind=kind, code=code, duration_ms=duration_ms, batch=batch or job.get("id"), step=step)

    def _recover(self, job, code, execution, settle=True):
        """/** @param job	失败批次 @param code	原因 @param execution	已知执行边界 @param settle	尝试已知修改收尾 @return 精确范围的恢复状态 */"""
        try:
            current = self.observe(force=True)
            job["owned_dirty"].update(set(current.get("dirty_packages", [])) - job.get("segment_dirty", set(job["baseline"])))
            job["dirty"] = sorted(conflicting_packages(current.get("dirty_packages", []), job["owned_dirty"]))
            for item in current.get("activities", []):
                identity = item["id"] if isinstance(item, dict) else item
                if identity not in job.get("segment_activities", set()) and identity not in self.activity_owners:
                    self.activity_owners[identity] = job["owner"]
                    job["activities"].add(identity)
        except Exception:
            current = self.activity
        job["code"] = code
        job["execution"] = execution
        job["save_pending"] = not settle and job["completed"] == len(job["operations"])
        job.setdefault("failure", {"code": code, "execution": {"state": execution}})
        if execution == "unknown":
            job["uncertain"].update(job.get("effect_scope", job["targets"]))
        if settle and execution != "unknown" and not job.get("move_recovery") and not job["activities"] & set(self.activity_owners):
            if self._save_owned(job, current):
                self._finish(job)
                return
        with self.changed:
            job["status"] = "failed"
            recovery_scope = job["targets"] if job.get("move_recovery") else set(job["dirty"]) | job["uncertain"]
            self.assets.fault(job["id"], recovery_scope, code, self.clock())
            if self.writer == job["id"]:
                self.writer = None
            self._signal()
        if (execution == "unknown" or job.get("move_recovery")) and not self.draining and not job["activities"] & set(self.activity_owners):
            self._reconcile(job)

    def _reconcile(self, job):
        """/** @param job	已登记恢复请求 @return 读取实际状态并完成自有资产交接 */"""
        with self.changed:
            self.writer = job["id"]
            job["status"] = "running"
            scope = job["targets"] if job.get("move_recovery") else set(job["dirty"]) | job["uncertain"]
            self.assets.hold(job["id"], scope, "verifying")
            self._signal()
        try:
            if job["activities"] & set(self.activity_owners) or (self.pie_batch == job["id"] and self.activity.get("pie_active")):
                raise JobConflict("OWNED_ACTIVITY_PENDING")
            current = self.observe(force=True)
            if self.draining or not current["host_verified"]:
                raise JobConflict("HOST_UNVERIFIED")
            if current.get("pie_active") or current.get("worlds"):
                raise JobConflict("EDITOR_WORLD_REQUIRED")
            if job.get("move_recovery"):
                self.call_active = True
                try:
                    result = self.backend.recover_asset_moves(copy.deepcopy(job["move_recovery"]))
                    if not isinstance(result, dict) or result.get("success") is not True:
                        raise JobConflict("MOVE_RECOVERY_UNVERIFIED")
                    job.setdefault("proof", {})["move_recovery"] = result
                    job.pop("move_recovery")
                finally:
                    self.call_active = False
                current = self.observe(force=True)
            job["owned_dirty"].update(conflicting_packages(current.get("dirty_packages", []), job["uncertain"]))
            if not self._save_owned(job, current):
                raise JobConflict(job.get("save_code", "SAVE_FAILED"))
            scope = job["uncertain"] | job["owned_dirty"]
            self.call_active = True
            try:
                job.setdefault("proof", {})["reconciled"] = self.backend.reconcile(sorted(scope))
            finally:
                self.call_active = False
            if job.get("save_pending"):
                job["proof"]["recovered_failure"] = job.pop("failure", None)
                job["save_pending"] = False
            self._finish(job)
        except Exception as error:
            job["recovery_failure"] = copy.deepcopy(error.value) if isinstance(error, McpBusinessError) else {"error": str(error)}
            recovery = job["recovery_failure"].get("execution", {}).get("details", {}).get("recovery")
            if recovery is not None and job.get("move_recovery"):
                job["move_recovery"] = copy.deepcopy(recovery)
            with self.changed:
                job["status"] = "failed"
                code = job["recovery_failure"].get("code", "ASSET_READBACK_FAILED")
                scope = job["targets"] if job.get("move_recovery") else set(job["dirty"]) | job["uncertain"]
                self.assets.fault(job["id"], scope, code, self.clock())
                if self.writer == job["id"]:
                    self.writer = None
                self._signal()

    def _cancel_recovery(self, client, job, scope):
        """/** @param client 当前归属 @param job 已保留执行槽的故障批次 @param scope 核验范围 @return 已收尾的批次 */"""
        batch = job["id"]
        try:
            current = self.observe(force=True)
            if self.draining or not current["host_verified"] or current.get("pie_active") or current.get("worlds"):
                raise JobConflict("HOST_UNVERIFIED")
            if conflicting_packages(current.get("dirty_packages", []), scope):
                raise JobConflict("DIRTY_RECOVERY_PACKAGES")
            evidence = self.backend.reconcile(scope)
            current = self.observe(force=True)
            if self.draining or not current["host_verified"]:
                raise JobConflict("HOST_UNVERIFIED")
            if conflicting_packages(current.get("dirty_packages", []), scope):
                raise JobConflict("DIRTY_RECOVERY_PACKAGES")
            with self.changed:
                job.setdefault("proof", {})["cancelled_recovery"] = evidence
                if job.get("move_recovery"):
                    job["proof"]["cancelled_move_recovery"] = job.pop("move_recovery")
                job["uncertain"].clear()
                job["owned_dirty"].clear()
                job.update(status="cancelled", code="RECOVERY_CANCELLED", execution="partial", dirty=[])
                self.assets.release(batch)
                self.clients.operators.record(client, "cancel", batch, result="recovery_cancelled_after_readback")
                self._checkpoint(job)
                return self._job_view(job)
        finally:
            with self.changed:
                self.call_active = False
                self.writer = None
                self._signal()

    def control(self, client, action, batch=None):
        """/** @param client	客户端 @param action	控制动作 @param batch	所属批次 @return 控制结果或恢复请求 */"""
        self.touch(client)
        require_control(self.clients.operators, client, action)
        if action == "cancel_blocker":
            with self.changed:
                job = self.jobs.get(batch)
                if job is None:
                    raise JobConflict("BATCH_UNKNOWN")
                if batch == self.pie_batch and self.activity.get("pie_active"):
                    contract = next(item for item in self.catalog.tools.values() if item["name"] == "StopPIE" or item.get("action") == "stop_pie")
                    self.submit(client, [{"tool": contract["id"], "arguments": {}}], "结束指定PIE")
                    self.clients.operators.record(client, action, batch, result="pie_stop_queued")
                    return {"batch": batch, "status": "cancelling", "next": None}
                if job["status"] == "running":
                    job["cancel_requested"] = True
                    self._checkpoint(job)
                    self.clients.operators.record(client, action, batch, result="boundary_requested")
                    self._signal()
                    return {"batch": batch, "status": "cancelling", "next": None}
                if job["status"] == "queued":
                    if job["owned_dirty"] or job["await_activity"]:
                        job["cancel_requested"] = True
                        self._checkpoint(job)
                        self.clients.operators.record(client, action, batch, result="cleanup_requested")
                        self._signal()
                        return {"batch": batch, "status": "cancelling", "next": None, "hint": "活动完成后自动保存并取消剩余操作"}
                    self.queue.remove(batch)
                    job.update(status="cancelled", code="OPERATOR_CANCELLED")
                    self.assets.release(batch)
                    self.clients.operators.record(client, action, batch, result="cancelled")
                    self._signal()
                    return self._job_view(job)
                raise JobConflict("BATCH_ALREADY_FINISHED", {"next": None})
        if action == "shutdown_host":
            self.observe(force=True)
            with self.changed:
                if self.draining:
                    raise JobConflict("HOST_DRAINING")
                if self.queue or self.writer or self.call_active or any(job["status"] == "running" for job in self.jobs.values()) or self.assets.claims or self.activity.get("pie_active") or self.activity.get("worlds") or self.activity.get("activities") or self.activity.get("dirty_packages"):
                    raise JobConflict("HOST_BUSY")
                self.draining = True
                self.shutdown_requested = True
                self._signal()
            try:
                self.backend.shutdown()
            except Exception:
                with self.changed:
                    self.shutdown_requested = False
                    self.draining = self.host_changed or not self.activity.get("host_exclusive", False)
                    self._signal()
                raise
            return {"status": "shutdown_requested", "process_id": self.activity["process_id"],
                "next": {"tool": "inspect", "arguments": {"wait_seconds": 2}}}
        cancel_scope = None
        with self.changed:
            job = self.jobs.get(batch)
            if job is None:
                raise JobConflict("BATCH_OWNERSHIP")
            foreign = job["owner"] != client
            if foreign and action != "recover":
                raise JobConflict("BATCH_OWNERSHIP")
            if action == "recover":
                if foreign:
                    self.clients.operators.require(client, level=0)
                claim = self.assets.claims.get(batch)
                if claim is None:
                    if foreign:
                        raise JobConflict("BATCH_ALREADY_FINISHED")
                    return self._job_view(job)
                if job["status"] == "running":
                    if foreign:
                        raise JobConflict("BATCH_ACTIVE")
                    return self._job_view(job)
                if self.draining:
                    raise JobConflict("HOST_DRAINING")
                if claim["phase"] != "fault" or job["status"] == "queued" or self.writer == batch:
                    raise JobConflict("BATCH_ACTIVE")
                if foreign:
                    if job["activities"] & set(self.activity_owners) or self.pie_batch == batch:
                        raise JobConflict("OWNED_ACTIVITY_PENDING")
                    previous_operator = job.get("operator")
                    job["previous_owner"] = self.clients.operators.owner(job["owner"])
                    job["owner"] = client
                    job["operator"] = self.clients.operators.identity(client)
                    self.clients.operators.record(client, "takeover_recovery", batch,
                        previous_operator=previous_operator, operator=job["operator"])
                claim.update(attempts=0, retry_at=self.clock())
                self.clients.operators.record(client, action, batch, result="recovery_requested")
                self._signal()
                return self._job_view(job)
            if action == "cancel":
                claim = self.assets.claims.get(batch)
                if job["status"] in {"failed", "cancelled"} and claim is not None and claim["phase"] == "fault":
                    if self.writer is not None or job["activities"] & set(self.activity_owners) or self.pie_batch == batch:
                        raise JobConflict("OWNED_ACTIVITY_PENDING")
                    cancel_scope = sorted(claim["packages"])
                    self.writer = batch
                    self.call_active = True
                else:
                    if job["status"] != "queued" or job["completed"]:
                        raise JobConflict("BATCH_ALREADY_DISPATCHED")
                    self.queue.remove(batch)
                    job["status"] = "cancelled"
                    self.assets.release(batch)
                    self._signal()
                    return self._job_view(job)
            if action == "close":
                if self.pie_batch == batch or job["activities"] & set(self.activity_owners):
                    raise JobConflict("OWNED_ACTIVITY_PENDING")
                if job["status"] not in {"completed", "failed", "rejected", "cancelled", "closed"}:
                    raise JobConflict("BATCH_ACTIVE")
                if batch in self.assets.claims:
                    job["results"] = []
                    job["result_keys"] = []
                    self._checkpoint(job)
                    self._clean_outputs(batch)
                    self._signal()
                    return {"batch": batch, "status": "closed", "asset_recovery": "automatic"}
                del self.jobs[batch]
                self.clients.delete_job(batch)
                self._clean_outputs(batch)
                self._signal()
                return {"batch": batch, "status": "closed"}
        if cancel_scope is not None:
            return self._cancel_recovery(client, job, cancel_scope)
        raise JobConflict("CONTROL_ACTION")

    def _job_view(self, job, detail=False, summary=False):
        result = {"batch": job["id"], "status": job["status"], "completed": job["completed"]}
        result["operator"] = self.clients.operators.identity(job["owner"])
        result["level"] = self.clients.operators.level(job["owner"])
        result["revision"] = job.get("revision", 0)
        if "progress" in job:
            result["progress"] = dict(job["progress"])
        result["owned_activities"] = sorted(key for key, owner in self.activity_owners.items() if owner == job["owner"])
        result["host"] = {"verified": self.activity.get("host_verified", False)}
        if job["code"]:
            result["code"] = job["code"]
        if job.get("blocked"):
            result["blocked"] = copy.deepcopy(job["blocked"])
            packages = result["blocked"].get("packages")
            if packages is not None:
                result["blocked"]["count"] = len(packages)
                result["blocked"]["packages"] = packages if detail else packages[:8]
        failure = job.get("failure")
        if failure:
            result["failure"] = copy.deepcopy(failure)
            result["next"] = failure.get("next")
            result["execution"] = job.get("execution", failure.get("execution", {}).get("state", "unknown"))
        claim = self.assets.view(job["id"])
        if claim["packages"]:
            result["assets"] = {**claim, "count": len(claim["packages"]), "packages": claim["packages"] if detail else claim["packages"][:8]}
        if job["status"] == "queued":
            result["ahead"] = [row["id"] for row in ordered([self.jobs[identity] for identity in self.queue], self.clients.operators)].index(job["id"])
            if job["code"] == "ASSET_BUSY":
                result["hint"] = "冲突资产正在自动协调；本批次将在占用释放后继续。"
        if claim["phase"] == "fault":
            result["hint"] = "网关自动核实并恢复 assets 中的故障包；独立资产任务继续。"
            if job.get("save_failure"):
                result["save_failure"] = copy.deepcopy(job["save_failure"])
            if job.get("recovery_failure"):
                result["recovery_failure"] = copy.deepcopy(job["recovery_failure"])
        if not summary and (detail or job["status"] in {"completed", "failed", "rejected", "cancelled", "closed"}):
            result.update(self.clients.result_view(job, full=detail))
        if detail:
            result.update({"dirty": list(job["dirty"]), "failed_index": job["failed_index"]})
            result["timings"] = copy.deepcopy(job.get("timings", {}))
            result["elapsed_seconds"] = int(self.clock() - job.get("started_at", job["submitted_at"]))
            if job.get("failure"):
                result["failure"] = copy.deepcopy(job["failure"])
            if job.get("execution"):
                result["execution"] = job["execution"]
        if not summary and job.get("proof") and (detail or job["status"] in {"completed", "failed", "rejected", "cancelled", "closed"}):
            result["proof"] = copy.deepcopy(job["proof"])
            if job["proof"].get("move_recovery", {}).get("success") and claim["phase"] == "released":
                result["hint"] = "迁移收尾已核验并释放资产；原执行错误保留，后续按当前资产状态继续"
        if not summary and job["status"] == "completed" and self.pie_owner == job["owner"] and self.activity and self.activity.get("pie_active"):
            remaining = self.pie_lease_remaining()
            if remaining is not None and "hint" not in result:
                result["hint"] = f"共享 PIE 仍在运行（剩余约 {remaining}s 将自动回收），完成采样后请立即调用 app.StopPIE 释放。"
        if "next" not in result:
            result["next"] = None
        return response(result)

    def inspect(self, client, batch=None, detail=False, after_revision=None, wait_seconds=0):
        """/** @param client 客户端 @param batch 批次 @param detail 完整证据 @param after_revision 业务版本 @param wait_seconds 等待上限 @return 状态与下一步 */"""
        self.touch(client)
        deadline = self.clock() + wait_seconds
        while True:
            self.observe()
            with self.changed:
                revision = self.revision
                if batch:
                    job = self.jobs.get(batch)
                    if job is None or job["owner"] != client:
                        raise JobConflict("BATCH_OWNERSHIP")
                    revision = job.get("revision", 0)
                if after_revision is None or revision != after_revision or self.clock() >= deadline:
                    if batch:
                        job = self.jobs.get(batch)
                        if job is None or job["owner"] != client:
                            raise JobConflict("BATCH_OWNERSHIP")
                        return self._job_view(job, detail)
                    result = {"revision": self.revision, "host": {"process_id": self.activity["process_id"], "exclusive": self.activity["host_exclusive"], "verified": self.activity["host_verified"]}, "status": "draining" if self.draining else "ready", "available": ["read", "prepare"], "queued": len(self.queue), "pie": bool(self.activity.get("pie_active")), "activities": len(self.activity.get("activities", [])), "dirty": len(self.activity.get("dirty_packages", [])), "next": None}
                    result["owned_activities"] = sorted(key for key, owner in self.activity_owners.items() if owner == client)
                    if self.activity.get("shutdown"):
                        result["shutdown"] = copy.deepcopy(self.activity["shutdown"])
                    blockers = [job for job in self.jobs.values() if job["status"] in {"running"}]
                    blockers.sort(key=lambda job: job["status"] != "running")
                    if blockers:
                        blocker = blockers[0]
                        result["occupant"] = {"batch": blocker["id"], "label": blocker["label"], "status": blocker["status"], "mine": blocker["owner"] == client}
                    if result["pie"] and not blockers:
                        owner = self.jobs.get(self.pie_batch)
                        if owner is not None:
                            result["occupant"] = {"batch": owner["id"], "label": owner["label"], "status": "pie", "mine": owner["owner"] == client}
                        if owner is None:
                            result["occupant"] = {"status": "pie", "source": "editor", "mine": False}
                    if result["activities"] and not blockers and not result.get("occupant"):
                        active = [job for job in self.jobs.values() if job["activities"] & set(self.activity_owners)]
                        if active:
                            owner = active[0]
                            result["occupant"] = {"batch": owner["id"], "label": owner["label"], "status": "activity", "mine": owner["owner"] == client}
                    if not self.writer and not result["pie"] and not result["activities"] and not self.draining:
                        result["available"].append("edit")
                    occupancy = [{"batch": identity, "phase": claim["phase"], "packages": claim["packages"] if detail else claim["packages"][:8], "count": len(claim["packages"]), "mine": self.jobs[identity]["owner"] == client}
                        for identity, claim in self.assets.claims.items()]
                    result["asset_occupancy"] = occupancy if detail else occupancy[:8]
                    result["asset_occupancy_count"] = len(occupancy)
                    if getattr(self, "cleanup_failure", None):
                        result["activity_fault"] = copy.deepcopy(self.cleanup_failure)
                    if result["pie"]:
                        result["pie_owner"] = "mine" if self.pie_owner == client else "other"
                        remaining = self.pie_lease_remaining()
                        if remaining is not None:
                            result["pie_lease_remaining"] = remaining
                    if self.draining:
                        result["available"] = ["prepare", "inspect"]
                    owned = [job for job in self.jobs.values() if job["owner"] == client and job["status"] in {"queued", "running"}]
                    if not owned:
                        owned = [job for job in self.jobs.values() if job["owner"] == client]
                    if owned:
                        result["batch"] = self._job_view(owned[-1], summary=True)
                        result["next"] = result["batch"]["next"]
                    if detail:
                        result["evidence"] = copy.deepcopy(self.activity)
                        result["batches"] = [{**self._job_view(job, summary=True), "label": job["label"]} for job in self.jobs.values() if job["owner"] == client]
                    if self.draining:
                        result["next"] = None
                    return response(result)
                self.changed.wait(min(1, max(0, deadline - self.clock())))

    def _loop(self):
        while not self.closed:
            try:
                if self.run_once():
                    continue
            except Exception:
                with self.changed:
                    self.draining = True
                    self._signal()
            with self.changed:
                self.changed.wait(0.5 if self.queue or self.activity_owners or self.pie_owner else 2)

    def close(self):
        """/** @return 结束本调度循环 保留实际宿主 */"""
        with self.changed:
            self.closed = True
            self.changed.notify_all()
        if self.worker is not None:
            self.worker.join(2)
