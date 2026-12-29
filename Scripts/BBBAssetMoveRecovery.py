import importlib
import json
import os

import unreal

import BBBAssetMaintenanceToolset as maintenance
from MCP.mcp_result import McpExecutionError


def _object_path(package):
    """/** @param package	已核验的包路径 @return 主资产对象路径 */"""
    return package + "." + package.rsplit("/", 1)[-1]


def _inspect_sources(assets, registry, scope, saved_sources, audio_residue=None):
    """
    /**
     * 核对已保存目标并区分旧副本 重定向器和已清理路径
     * @param assets	原批次已改名的映射
     * @param registry	已扫描的资产注册表
     * @param scope	原批次明确的写入范围
     * @return 待合并副本 已登记重定向器和真正空的原包
     */
    """
    copies = {}
    redirectors = []
    empty = []
    for item in assets:
        source = item["source"]
        destination = item["destination"]
        target = list(maintenance._move_primary_assets(registry.get_assets_by_package_name(destination)))
        if (not os.path.isfile(maintenance._move_existing_filename(destination)) or len(target) != 1
                or str(target[0].asset_name) != destination.rsplit("/", 1)[-1]
                or maintenance._move_class_path(target[0].asset_class_path) != item["class_path"]):
            raise McpExecutionError("rejected", "MOVE_TARGET_CHANGED", "正式目标路径或类型变化", {"package": destination})
        refs = set(maintenance._move_referencers(registry, source))
        if refs - scope:
            raise McpExecutionError("rejected", "MOVE_REFERENCER_REQUIRED", "旧包出现原批次范围外引用", {"package": source, "referencers": sorted(refs - scope)})
        records = list(registry.get_assets_by_package_name(source))
        filename = maintenance._move_existing_filename(source)
        if not os.path.isfile(filename):
            if records or refs:
                raise McpExecutionError("rejected", "MOVE_SOURCE_STATE_REQUIRED", "缺失旧文件仍有注册对象或引用", {"package": source})
            continue
        if records and all(maintenance._move_class_path(row.asset_class_path) == "/Script/CoreUObject.ObjectRedirector" for row in records):
            for row in records:
                tag = str(row.get_tag_value("DestinationObject") or "")
                actual = tag.split("'", 1)[1].rstrip("'") if "'" in tag else tag
                # 包迁移允许同时改名 生成类和默认对象必须与原来的对象角色一一对应
                old = source.rsplit("/", 1)[-1]
                new = destination.rsplit("/", 1)[-1]
                names = {old: new, old + "_C": new + "_C", "Default__" + old + "_C": "Default__" + new + "_C"}
                name = names.get(str(row.asset_name))
                if name is None:
                    raise McpExecutionError("rejected", "MOVE_SOURCE_CHANGED", "旧包包含无法识别的跳转对象", {"package": source})
                expected = destination + "." + name
                if actual.casefold() != expected.casefold():
                    raise McpExecutionError("rejected", "MOVE_SOURCE_CHANGED", "旧重定向器不指向正式目标对象", {"package": source})
                if expected != item["destination_object"]:
                    blueprint = unreal.load_object(None, item["destination_object"], follow_redirectors=False)
                    generated = blueprint.generated_class() if isinstance(blueprint, unreal.Blueprint) else None
                    default = unreal.get_default_object(generated) if generated is not None else None
                    if expected.casefold() not in {obj.get_path_name().casefold() for obj in (generated, default) if obj is not None}:
                        raise McpExecutionError("rejected", "MOVE_SOURCE_CHANGED", "重定向器的蓝图子对象身份不符", {"package": source})
            redirectors.append(source)
            continue
        expected_hash = saved_sources.get(source, item["source_sha256"]) if records else item["source_sha256"]
        if maintenance._move_file_sha256(filename) != expected_hash:
            raise McpExecutionError("rejected", "MOVE_SOURCE_CHANGED", "旧副本摘要与原批次不符", {"package": source})
        primary = list(maintenance._move_primary_assets(records))
        if (audio_residue is not None and source in saved_sources and not refs
                and source.startswith("/Game/_Project/") and len(records) == 1
                and item["class_path"] == maintenance._move_class_path(records[0].asset_class_path) == "/Script/Engine.SoundWave"
                and str(records[0].asset_name) == "SoundWave_0" and not source.endswith("/SoundWave_0")):
            audio_residue.append(item)
            continue
        if not records:
            empty.append(source)
            continue
        if (len(primary) != 1 or str(primary[0].asset_name) != source.rsplit("/", 1)[-1]
                or maintenance._move_class_path(primary[0].asset_class_path) != item["class_path"]
                or item["class_path"] in {"/Script/Engine.World", "/Script/Engine.MapBuildDataRegistry"}):
            raise McpExecutionError("rejected", "MOVE_SOURCE_STATE_REQUIRED", "旧副本对象身份不符", {"package": source})
        copies[source] = (item, refs)
    return copies, redirectors, empty


def _consolidation_order(copies):
    """/** @param copies	已核验副本与引用者 @return 优先处理依赖旧包的副本 */"""
    remaining = set(copies)
    while remaining:
        package = min(remaining, key=lambda path: (len((copies[path][1] & remaining) - {path}), path))
        remaining.remove(package)
        yield copies[package][0]


def _save_consolidated_targets(assets):
    """/** @param assets 已核实改名的精确映射 @return 保存合并操作改动的正式目标 */"""
    targets = {row["destination"]: row for row in assets}
    pending = maintenance._move_dirty_packages(set(targets))
    if not pending:
        return
    maintenance.require_asset_write(pending)
    for path in pending:
        item = targets[path]
        obj = unreal.find_object(None, item["destination_object"], follow_redirectors=False)
        if obj is None or obj.get_path_name() != item["destination_object"] or maintenance._move_class_path(obj.get_class().get_class_path_name()) != item["class_path"]:
            raise McpExecutionError("rejected", "MOVE_TARGET_CHANGED", "合并目标与批次记录不符", {"package": path})
        if not unreal.EditorLoadingAndSavingUtils.save_packages([obj.get_outermost()], False):
            raise McpExecutionError("partial", "MOVE_RECOVERY_GUARD", "合并目标无法保存", {"package": path})


def resume(report):
    """
    /**
     * 使用原批次证据接续保存失败的混合迁移
     * @param report	所属批次的已执行映射与原始摘要
     * @return 正式目标和旧路径均已核验的实际结果
     */
    """
    global maintenance
    maintenance = importlib.reload(maintenance)
    renamed = {row["source"] for row in report["object_results"] if row["renamed"]}
    assets = [item for item in report["assets"] if item["source"] in renamed]
    if not assets or len(assets) > 5000:
        return maintenance._resume_asset_moves(report)

    scope = {maintenance._move_path(p) for p in report["referencer_packages"]}
    sources = set()
    destinations = set()
    for item in assets:
        source = maintenance._move_path(item["source"])
        destination = maintenance._move_path(item["destination"])
        if (item["source_object"] != _object_path(source) or item["destination_object"] != _object_path(destination)
                or source.casefold() in sources or destination.casefold() in destinations):
            raise McpExecutionError("rejected", "MOVE_RECOVERY_INVALID", "迁移对象身份或映射不符", {"package": source})
        sources.add(source.casefold())
        destinations.add(destination.casefold())
        scope.update((source, destination))
    if sources & destinations:
        raise McpExecutionError("rejected", "MOVE_RECOVERY_INVALID", "迁移源和目标包重叠")

    registry = maintenance._move_registry()
    persistence = report.get("persistence", {})
    saved_sources = persistence.get("saved_source_sha256", {})
    failed_sources = {row["package"] for row in persistence.get("failures", [])}
    audio_residue = []
    copies, redirectors, empty = _inspect_sources(assets, registry, scope, saved_sources, audio_residue)
    if redirectors and not copies and not empty:
        _save_consolidated_targets(assets)
    failed_copies = failed_sources.intersection(copies)
    for path in failed_copies:
        if copies[path][1] - {item["source"] for item in assets}:
            raise McpExecutionError("rejected", "MOVE_RECOVERY_GUARD", "保存失败的旧副本仍有批次外引用", {"package": path})
    if not copies and not redirectors and not audio_residue:
        return maintenance._resume_asset_moves(report)
    if empty:
        pending = set(maintenance._move_dirty_packages(scope)) - set(empty) - failed_copies
        if pending:
            raise McpExecutionError("rejected", "MOVE_RECOVERY_GUARD", "混合批次仍有未保存的目标或引用者", {"packages": sorted(pending)})
        maintenance.require_asset_write(scope)
        targets = []
        for item in assets:
            if item["source"] in empty:
                target = unreal.load_object(None, item["destination_object"], follow_redirectors=False)
                if target is None or target.get_path_name() != item["destination_object"]:
                    raise McpExecutionError("rejected", "MOVE_TARGET_CHANGED", "空包对应目标无法精确加载", {"package": item["destination"]})
                targets.append(target)
    if set(maintenance._move_dirty_packages()) - failed_copies - set(empty):
        raise McpExecutionError("rejected", "MOVE_RECOVERY_GUARD", "原生合并前编辑器仍有未保存的项目包")
    maintenance.require_asset_write(scope)

    pairs = []
    for item in _consolidation_order(copies):
        original = unreal.load_object(None, item["source_object"], follow_redirectors=False)
        target = unreal.load_object(None, item["destination_object"], follow_redirectors=False)
        if (original is None or original.get_path_name() != item["source_object"]
                or target is None or target.get_path_name().casefold() != item["destination_object"].casefold()):
            raise McpExecutionError("rejected", "MOVE_SOURCE_STATE_REQUIRED", "无法加载精确的副本与目标", {"package": item["source"]})
        pairs.append((item, original, target))
    if set(maintenance._move_dirty_packages()) - failed_copies - set(empty):
        raise McpExecutionError("rejected", "MOVE_RECOVERY_GUARD", "加载副本产生脏包")

    residue_objects = []
    for item in audio_residue:
        path = item["source"] + ".SoundWave_0"
        obj = unreal.load_object(None, path, follow_redirectors=False)
        target = unreal.load_object(None, item["destination_object"], follow_redirectors=False)
        if (not isinstance(obj, unreal.SoundWave) or obj.get_path_name() != path
                or not isinstance(target, unreal.SoundWave) or target.get_path_name() != item["destination_object"]
                or maintenance._move_referencers(registry, item["source"])
                or maintenance._move_file_sha256(maintenance._move_existing_filename(item["source"])) != saved_sources[item["source"]]):
            raise McpExecutionError("rejected", "MOVE_SOURCE_CHANGED", "音频残留身份或引用变化", {"package": item["source"]})
        residue_objects.append(obj)
    if set(maintenance._move_dirty_packages()) - failed_copies - set(empty):
        raise McpExecutionError("rejected", "MOVE_RECOVERY_GUARD", "加载音频后存在未保存资产")
    completed = []
    try:
        if residue_objects and not unreal.BBBAssetRepairEditorLibrary.delete_unreferenced_asset_packages(residue_objects):
            raise RuntimeError("原生清理无引用音频残留失败")
        for item, original, target in pairs:
            if not unreal.EditorAssetLibrary.consolidate_assets(target, [original]):
                raise RuntimeError("原生合并失败: " + item["source"])
            completed.append(item["source"])
        if completed:
            _save_consolidated_targets(assets)
        if empty:
            files = [maintenance._move_existing_filename(path) for path in completed + redirectors]
            if files:
                registry.scan_files_synchronous(files, force_rescan=True)
            maintenance._cleanup_empty_move_sources(report, empty)
        registry.scan_paths_synchronous(sorted({path.rsplit("/", 1)[0] for path in scope}), force_rescan=True)
        remaining, redirectors, empty = _inspect_sources(assets, registry, scope, saved_sources)
        if remaining or empty or maintenance._move_dirty_packages():
            raise RuntimeError("合并后仍有副本、未知文件或未保存的项目包")
        for start in range(0, len(redirectors), 64):
            group = redirectors[start:start + 64]
            if any(maintenance._move_referencers(registry, path) for path in group):
                maintenance.BBBAssetMaintenanceToolset.fixup_redirector_references(group, False)
        registry.scan_paths_synchronous(sorted({path.rsplit("/", 1)[0] for path in scope}), force_rescan=True)
        if redirectors:
            cleanup = json.loads(maintenance.BBBAssetMaintenanceToolset.delete_asset_redirectors(redirectors, False))
            if not cleanup.get("success"):
                raise RuntimeError("原生重定向器清理失败")
        verification = json.loads(maintenance._verify_asset_moves_json(json.dumps(assets)))
        if not verification["success"] or any(row["old_file_exists"] or row["old_referencers"] for row in verification["results"]):
            raise RuntimeError("旧包磁盘状态或引用回读失败")
    except Exception as error:
        unreal.log_error("[BBBAssetMoveRecovery] 已合并 {} 个旧包: {}".format(len(completed), error))
        raise McpExecutionError("partial", "MOVE_RECOVERY_GUARD", str(error), {"completed": completed}) from error

    unreal.log("[BBBAssetMoveRecovery] 核验 {} 个目标并清除旧包".format(len(assets)))
    return {"success": True, "verification": verification, "consolidated": completed}
