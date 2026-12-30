import json
import math

import unreal
from BBBMcpCapabilities import mcp_tool
from toolset_registry.registration import Registration


MCP_INPUTS = {
    "set_retarget_pose_bone_rotations": {
        "rotations_json": {
            "type": "object",
            "minProperties": 1,
            "additionalProperties": {
                "type": "array",
                "items": {"type": "number"},
                "minItems": 4,
                "maxItems": 4,
            },
        },
    },
}


def _asset(path, expected_type):
    """/** @param path 资产路径 @param expected_type 类型 @return 已核对的资产 */"""
    value = unreal.load_asset(path)
    if not isinstance(value, expected_type):
        raise RuntimeError("资产类型无效: " + path)
    return value


def _distance(first, second):
    """/** @param first 位置 @param second 位置 @return 厘米距离 */"""
    return (first - second).length()


def _retarget_sequence_contract(animation):
    import BBBAnimationCurveTools

    model = animation.data_model_interface
    tracks = [str(name) for name in model.get_bone_track_names()]
    root_name = next((name for name in tracks if name.casefold() == "root"), None)
    if root_name is None:
        raise RuntimeError("动画缺少根骨轨道: " + animation.get_path_name())
    root_keys = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(animation, root_name)
    if not root_keys:
        raise RuntimeError("动画根骨轨道为空: " + animation.get_path_name())
    properties = (
        "enable_root_motion",
        "force_root_lock",
        "root_motion_root_lock",
        "additive_anim_type",
        "ref_pose_type",
        "ref_pose_seq",
        "rate_scale",
        "interpolation",
        "compression_error_threshold_scale",
        "curve_compression_settings",
        "bone_compression_settings",
    )
    return {
        "properties": {name: animation.get_editor_property(name) for name in properties},
        "curves": BBBAnimationCurveTools._curve_values(animation),
        "tracks": tracks,
        "root": [(tuple(transform.translation.to_tuple()), tuple(transform.rotation.to_tuple())) for transform in root_keys],
        "length": animation.get_play_length(),
        "notifies": len(unreal.AnimationLibrary.get_animation_notify_events(animation)),
        "markers": len(unreal.AnimationLibrary.get_animation_sync_markers(animation)),
        "transform_curves": len(unreal.AnimationLibrary.get_animation_curve_names(animation, unreal.RawCurveTrackTypes.RCT_TRANSFORM)),
    }


def _root_track_delta(before, after, asset_path):
    if len(before) != len(after):
        raise RuntimeError("根骨关键帧数量改变: " + asset_path)
    largest_position = 0.0
    largest_rotation = 0.0
    for first, second in zip(before, after):
        largest_position = max(largest_position, math.dist(first[0], second[0]))
        first_norm = math.sqrt(sum(value * value for value in first[1]))
        second_norm = math.sqrt(sum(value * value for value in second[1]))
        if first_norm < 0.999 or second_norm < 0.999:
            raise RuntimeError("根骨四元数无效: " + asset_path)
        dot = abs(sum(left * right for left, right in zip(first[1], second[1]))) / (first_norm * second_norm)
        largest_rotation = max(largest_rotation, math.degrees(2.0 * math.acos(min(1.0, dot))))
    return {"positionCm": largest_position, "rotationDegrees": largest_rotation}


def _compare_root_tracks(before, after, asset_path):
    delta = _root_track_delta(before, after, asset_path)
    if delta["positionCm"] > 0.01 or delta["rotationDegrees"] > 0.01:
        raise RuntimeError("根骨轨道偏差超过 0.01 厘米或 0.01 度: " + asset_path + " " + str(delta))
    return delta


@unreal.uclass()
class BBBRetargetAssetAuditToolset(unreal.ToolsetDefinition):
    """/** 核验动画姿势并准备独立根运动重定向资产 */"""

    @mcp_tool
    @staticmethod
    def configure_hand_contact_retargeters(retargeter_paths: list[str], source_rig_paths: list[str], target_rig_path: str) -> str:
        """
        /**
         * @param retargeter_paths\t明确持枪重定向器
         * @param source_rig_paths\t只读复用的源 Rig
         * @param target_rig_path\t共用自有目标 Rig
         * @return\t保留根运动和当前姿态的双手约束配置
         */
        """
        from BBBHandContactRetarget import configure_hand_contact_retargeters
        return configure_hand_contact_retargeters(retargeter_paths, source_rig_paths, target_rig_path)

    @mcp_tool
    @staticmethod
    def retarget_sequences(source_paths: list[str], retargeter_path: str, target_folder: str, overwrite: bool = False,
                           reference_content_directory: str = "", reference_skeleton_path: str = "", dry_run: bool = False,
                           preserve_target_metadata: bool = False, rebuild_work_folder: str = "",
                           referencer_paths: list[str] = []) -> str:
        """
        /**
         * @param source_paths 源动画序列
         * @param retargeter_path 已核验的重定向器
         * @param target_folder 自有资产目标目录
         * @param overwrite 是否重建同名目标 现有目标必须已签出或打开添加
         * @param reference_content_directory 外部来源 Content 目录 空值读取本项目
         * @param reference_skeleton_path 外部来源的骨架包路径
         * @param dry_run 只核对来源与旧目标 不写入
         * @param preserve_target_metadata 原位更新旧目标骨轨并保留其动画数据
         * @param rebuild_work_folder 非空时用原生包替换重建全部骨轨 在此目录暂存曲线
         * @param referencer_paths 重建目标以外的完整引用者列表
         * @return 官方批量重定向结果与逐条元数据核验
         */
        """
        if rebuild_work_folder:
            if not overwrite or preserve_target_metadata or reference_content_directory or reference_skeleton_path:
                raise RuntimeError("删包重建需要本项目来源和明确覆盖授权 不能与原位更新混用")
            import importlib
            import BBBRetargetPackageRebuild
            return importlib.reload(BBBRetargetPackageRebuild).run(
                source_paths, retargeter_path, target_folder, referencer_paths, rebuild_work_folder, dry_run)
        if preserve_target_metadata:
            if not overwrite:
                raise RuntimeError("原位替换需要 overwrite")
            import importlib
            if reference_content_directory:
                import BBBAnimationRecoveryTools
                return json.dumps(importlib.reload(BBBAnimationRecoveryTools).preview_retarget(source_paths, retargeter_path,
                                  target_folder + '/' + source_paths[0].rsplit('/', 1)[1], not dry_run,
                                  reference_content_directory, reference_skeleton_path), ensure_ascii=False)
            import BBBRetargetInPlaceBatch
            return importlib.reload(BBBRetargetInPlaceBatch).run(source_paths, retargeter_path, target_folder, dry_run)
        from BBBAssetWritePolicy import require_asset_write
        if not source_paths or len(source_paths) > 32 or len(set(source_paths)) != len(source_paths):
            raise RuntimeError("源动画不能为空或重复")
        if not target_folder.startswith("/Game/_Project/") or target_folder.endswith("/"):
            raise RuntimeError("目标必须为自有资产目录")
        retargeter = _asset(retargeter_path, unreal.IKRetargeter)
        controller = unreal.IKRetargeterController.get_controller(retargeter)
        source_mesh = controller.get_preview_mesh(unreal.RetargetSourceOrTarget.SOURCE)
        target_mesh = controller.get_preview_mesh(unreal.RetargetSourceOrTarget.TARGET)
        if not source_mesh or not target_mesh:
            raise RuntimeError("重定向器缺少源或目标网格")
        registry = unreal.AssetRegistryHelpers.get_asset_registry()
        reference_sources = []
        if reference_content_directory:
            if not reference_skeleton_path.startswith("/Game/"):
                raise RuntimeError("外部来源必须提供骨架包路径")
            inspection = json.loads(unreal.BBBMotionMatchingEditorLibrary.inspect_configuration(
                reference_content_directory, [reference_skeleton_path]))
            if not inspection.get("objects"):
                raise RuntimeError("外部来源骨架预加载失败: " + str(inspection)[:500])
            reference_sources = list(unreal.BBBMotionMatchingEditorLibrary.load_reference_animation_sequences(
                reference_content_directory, source_paths))
            if len(reference_sources) != len(source_paths):
                raise RuntimeError("外部来源加载数量不一致")
        sources = []
        existing = []
        destinations = []
        expected = []
        contracts = {}
        preflight = []
        for index, path in enumerate(source_paths):
            animation = reference_sources[index] if reference_sources else _asset(path, unreal.AnimSequence)
            if animation.get_editor_property("skeleton") != source_mesh.get_editor_property("skeleton"):
                if not reference_content_directory:
                    raise RuntimeError("源动画与源网格骨架不同: " + path)
                source_pose = unreal.AnimPoseExtensions.get_reference_pose(animation.get_editor_property("skeleton"))
                mesh_pose = unreal.AnimPoseExtensions.get_reference_pose(source_mesh.get_editor_property("skeleton"))
                source_bones = [str(name) for name in unreal.AnimPoseExtensions.get_bone_names(source_pose)]
                mesh_bones = [str(name) for name in unreal.AnimPoseExtensions.get_bone_names(mesh_pose)]
                if source_bones != mesh_bones:
                    raise RuntimeError("外部来源与预览网格骨骼顺序不同: " + path + " 来源=" + str(len(source_bones))
                                       + " 预览=" + str(len(mesh_bones)) + " 来源独有=" + str(sorted(set(source_bones) - set(mesh_bones))[:12])
                                       + " 预览独有=" + str(sorted(set(mesh_bones) - set(source_bones))[:12])
                                       + " 首项=" + str(list(zip(source_bones, mesh_bones))[:8]))
            target = target_folder + "/" + animation.get_name()
            if target == path or target in expected:
                raise RuntimeError("目标存在命名冲突: " + target)
            expected.append(target)
            if unreal.EditorAssetLibrary.does_asset_exist(target):
                if not overwrite:
                    raise RuntimeError("目标已存在 未授权覆盖: " + target)
                old = _asset(target, unreal.AnimSequence)
                existing.append(old)
                contract = _retarget_sequence_contract(old)
                source_contract = _retarget_sequence_contract(animation)
                if abs(contract["length"] - source_contract["length"]) > 0.00001:
                    raise RuntimeError("来源与旧目标时长不同: " + target)
                if contract["curves"] != source_contract["curves"]:
                    raise RuntimeError("来源与旧目标浮点曲线不同: " + target)
                if contract["notifies"] or contract["markers"] or contract["transform_curves"]:
                    raise RuntimeError("旧目标含需单独保留的通知 标记或非浮点曲线: " + target)
                contracts[target] = contract
                preflight.append({"asset": target, "rootKeys": len(contract["root"]), "curves": len(contract["curves"]),
                                  "notifies": contract["notifies"], "markers": contract["markers"]})
            else:
                destinations.append(target)
            data = registry.get_asset_by_object_path(unreal.Name(animation.get_path_name()))
            if not data.is_valid():
                raise RuntimeError("源动画注册信息无效: " + path)
            sources.append(data)
        if dry_run:
            return json.dumps({"dryRun": True, "assets": preflight, "reference": bool(reference_content_directory)}, ensure_ascii=False)
        require_asset_write(existing, destinations)
        inputs = unreal.IKRetargetBatchOperationInputs()
        inputs.assets_to_retarget = sources
        inputs.source_mesh = source_mesh
        inputs.target_mesh = target_mesh
        inputs.ik_retarget_asset = retargeter
        temporary_folder = "/Game/_Project/Characters/BBBC_UA/Animation/OtherAnimation/GameAnimationSample/RetargetBatchWorking" if existing else target_folder
        inputs.target_path = temporary_folder
        inputs.include_referenced_assets = False
        inputs.overwrite_existing_files = False
        inputs.retain_additive_flags = True
        if reference_content_directory:
            mounted = list(unreal.BBBRetargetReferenceSession.begin_reference_retarget_session(
                reference_content_directory, reference_skeleton_path, source_paths))
            if len(mounted) != len(source_paths):
                raise RuntimeError("外部来源持久挂载失败")
            inputs.assets_to_retarget = [registry.get_asset_by_object_path(unreal.Name(asset.get_path_name())) for asset in mounted]
            if any(not item.is_valid() for item in inputs.assets_to_retarget):
                unreal.BBBRetargetReferenceSession.end_reference_retarget_session()
                raise RuntimeError("外部来源挂载注册信息无效")
        try:
            results = unreal.IKRetargetBatchOperation.run_batch_retarget(inputs)
        finally:
            if reference_content_directory and not unreal.BBBRetargetReferenceSession.end_reference_retarget_session():
                raise RuntimeError("外部来源挂载未正常关闭")
        created = [str(result.package_name) for result in results]
        baked_expected = [temporary_folder + "/" + path.rsplit("/", 1)[-1] for path in expected]
        if sorted(created) != sorted(baked_expected):
            raise RuntimeError("重定向输出与明确目标不一致: " + str(created))
        verified = []
        try:
            for target, baked_path in zip(expected, baked_expected):
                baked = _asset(baked_path, unreal.AnimSequence)
                if target in contracts:
                    import BBBAnimationTrajectoryTools

                    old = contracts[target]
                    before_copy = _retarget_sequence_contract(baked)
                    if before_copy["tracks"] != old["tracks"] or abs(before_copy["length"] - old["length"]) > 0.00001:
                        raise RuntimeError("烘焙骨轨或时长与旧目标不同: " + target)
                    if before_copy["curves"] != old["curves"]:
                        import BBBAnimationCurveTools
                        BBBAnimationCurveTools.copy(target, [baked_path], False)
                        before_copy = _retarget_sequence_contract(baked)
                        if before_copy["curves"] != old["curves"]:
                            raise RuntimeError("临时烘焙浮点曲线无法恢复旧目标语义: " + target)
                    baked_root_delta = _root_track_delta(old["root"], before_copy["root"], target)
                    baked.modify()
                    for name, value in old["properties"].items():
                        baked.set_editor_property(name, value)
                    baked.set_editor_property("ref_frame_index", _asset(target, unreal.AnimSequence).get_editor_property("ref_frame_index"))
                    unreal.AnimationLibrary.remove_all_animation_notify_tracks(baked)
                    BBBAnimationTrajectoryTools.replace_tracks(target, "{}", baked_path, True)
                    actual = _retarget_sequence_contract(_asset(target, unreal.AnimSequence))
                    if actual["properties"] != old["properties"] or actual["curves"] != old["curves"]:
                        raise RuntimeError("旧目标属性或浮点曲线未保留: " + target)
                    if actual["tracks"] != old["tracks"] or abs(actual["length"] - old["length"]) > 0.00001:
                        raise RuntimeError("旧目标骨轨或时长未保留: " + target)
                    if actual["notifies"] or actual["markers"]:
                        raise RuntimeError("旧目标通知或同步标记改变: " + target)
                    preserved_root_delta = _compare_root_tracks(old["root"], actual["root"], target)
                    verified.append({"asset": target, "bakedRootDelta": baked_root_delta,
                                     "preservedRootDelta": preserved_root_delta, "curveCount": len(actual["curves"])})
                else:
                    baked.set_preview_skeletal_mesh(target_mesh)
                    if not unreal.EditorAssetLibrary.save_loaded_asset(baked, False):
                        raise RuntimeError("重定向动画保存失败: " + baked_path)
        finally:
            if existing:
                for baked_path in baked_expected:
                    if unreal.EditorAssetLibrary.does_asset_exist(baked_path) and not unreal.EditorAssetLibrary.delete_asset(baked_path):
                        raise RuntimeError("临时烘焙动画删除失败: " + baked_path)
        return json.dumps({"saved": expected, "mesh": target_mesh.get_path_name(), "verified": verified}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def configure_root_motion_retargeter(asset_path: str, source_mesh_path: str) -> str:
        """
        /**
         * @param asset_path 已独占签出或打开添加的独立重定向器
         * @param source_mesh_path 与本批源动画骨架一致的预览网格
         * @return 根骨设置与辅助骨映射的写后核验
         */
        """
        from BBBAssetWritePolicy import require_asset_write
        asset = _asset(asset_path, unreal.IKRetargeter)
        require_asset_write([asset])
        asset.modify()
        controller = unreal.IKRetargeterController.get_controller(asset)
        controller.set_preview_mesh(unreal.RetargetSourceOrTarget.SOURCE, _asset(source_mesh_path, unreal.SkeletalMesh))
        for index in reversed(range(controller.get_num_retarget_ops())):
            op = controller.get_op_controller(index)
            if op.get_class().get_name() in {"IKRetargetRunIKRigController", "IKRetargetPinBoneController"}:
                controller.remove_retarget_op(index)
        roots = []
        for index in range(controller.get_num_retarget_ops()):
            op = controller.get_op_controller(index)
            if op.get_class().get_name() == "IKRetargetRootMotionController":
                op.set_source_root_bone("root")
                op.set_target_root_bone("root")
                settings = op.get_settings()
                settings.root_motion_source = unreal.RootMotionSource.COPY_FROM_SOURCE_ROOT
                settings.root_height_source = unreal.RootMotionHeightSource.COPY_HEIGHT_FROM_SOURCE
                op.set_settings(settings)
                if str(op.get_source_root_bone()).casefold() != "root":
                    raise RuntimeError("源根骨设置未生效")
                roots.append(index)
        if len(roots) != 1:
            raise RuntimeError("独立重定向器需要唯一根运动操作")
        index = controller.add_retarget_op("/Script/IKRig.IKRetargetPinBoneOp")
        if index < 0:
            raise RuntimeError("辅助骨操作创建失败")
        controller.set_op_name("Traversal IK Bones", index)
        pin = controller.get_op_controller(index)
        for source_bone, target_bone in (("root", "ik_foot_root"), ("root", "ik_hand_root"), ("hand_r", "ik_hand_gun"), ("foot_l", "ik_foot_l"), ("foot_r", "ik_foot_r"), ("hand_l", "ik_hand_l"), ("hand_r", "ik_hand_r")):
            pin.set_bone_pair(source_bone, target_bone)
        pairs = {str(key): str(value) for key, value in pin.get_all_bone_pairs().items()}
        if len(pairs) != 7:
            raise RuntimeError("辅助骨映射不完整")
        asset.modify()
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError("独立重定向器配置保存失败")
        return json.dumps({"saved": True, "asset": asset_path, "root": "root", "ikPairs": pairs}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def open_new_assets_for_add(asset_paths: list[str]) -> str:
        """
        /**
         * @param asset_paths 已存在但尚未纳入 Perforce 的自有资产包
         * @return 已打开添加的资产 不提交
         */
        """
        if unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).is_in_play_in_editor():
            raise RuntimeError("PIE 期间禁止变更资产版本控制")
        if not asset_paths or any(not path.startswith("/Game/_Project/") for path in asset_paths):
            raise RuntimeError("必须明确提供自有资产包")
        control = unreal.SourceControl
        if not control.is_available() or str(control.current_provider()) != "Perforce":
            raise RuntimeError("Perforce 未连接")
        states = list(control.query_file_states(asset_paths, silent=True, use_source_control_state_cache=False))
        if len(states) != len(asset_paths):
            raise RuntimeError("Perforce 状态不完整")
        for path, state in zip(asset_paths, states):
            _asset(path, unreal.Object)
            if state.is_added:
                continue
            if not state.is_valid or not state.can_add or state.is_source_controlled:
                raise RuntimeError("只允许打开添加新资产: " + path)
        for path, state in zip(asset_paths, states):
            if state.is_added:
                continue
            if not control.mark_file_for_add(path, silent=True):
                raise RuntimeError("打开添加失败: " + path)
        return json.dumps({"openedForAdd": list(asset_paths)}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def configure_fk_retargeter(asset_path: str, align_source_pose: bool = True) -> str:
        """
        /**
         * @param asset_path\t已建立身体与手指链的重定向器
         * @param align_source_pose\t按目标参考姿势自动对齐源姿势
         * @return\t精确链映射 根骨模式及辅助骨配置 不导出动画
         */
        """
        from BBBAssetWritePolicy import require_asset_write

        asset = _asset(asset_path, unreal.IKRetargeter)
        require_asset_write([asset])
        controller = unreal.IKRetargeterController.get_controller(asset)
        source_side = unreal.RetargetSourceOrTarget.SOURCE
        target_side = unreal.RetargetSourceOrTarget.TARGET
        source_rig = controller.get_ik_rig(source_side)
        target_rig = controller.get_ik_rig(target_side)
        if source_rig is None or target_rig is None:
            raise RuntimeError("源或目标 Rig 缺失")
        source = unreal.IKRigController.get_controller(source_rig)
        target = unreal.IKRigController.get_controller(target_rig)
        source_mesh = source.get_skeletal_mesh()
        target_mesh = target.get_skeletal_mesh()
        def bones(mesh):
            pose = unreal.AnimPoseExtensions.get_reference_pose(mesh.get_editor_property("skeleton"))
            return {str(name).casefold(): str(name) for name in unreal.AnimPoseExtensions.get_bone_names(pose)}
        source_bones = bones(source_mesh)
        target_bones = bones(target_mesh)
        source_chains = {str(chain.chain_name) for chain in source.get_retarget_chains()}
        target_chains = [str(chain.chain_name) for chain in target.get_retarget_chains()]
        missing = set(target_chains) - source_chains
        if missing:
            raise RuntimeError("目标链缺少同名源链: " + str(sorted(missing)))
        pairs = (("root", "ik_foot_root"), ("root", "ik_hand_root"), ("hand_r", "ik_hand_gun"), ("foot_l", "ik_foot_l"), ("foot_r", "ik_foot_r"), ("hand_l", "ik_hand_l"), ("hand_r", "ik_hand_r"))
        for parent, helper in pairs:
            if parent not in target_bones or helper not in target_bones:
                raise RuntimeError("目标缺少身体或辅助骨: " + helper)
        asset.modify()
        controller.set_preview_mesh(source_side, source_mesh)
        controller.set_preview_mesh(target_side, target_mesh)
        controller.auto_map_chains(unreal.AutoMapChainType.EXACT, True)
        mappings = {name: str(controller.get_source_chain(name)) for name in target_chains}
        if any(name != value for name, value in mappings.items()):
            raise RuntimeError("精确链映射回读失败")
        if align_source_pose:
            controller.auto_align_all_bones(source_side, unreal.RetargetAutoAlignMethod.CHAIN_TO_CHAIN)
        for index in reversed(range(controller.get_num_retarget_ops())):
            op = controller.get_op_controller(index)
            if op.get_class().get_name() in {"IKRetargetRunIKRigController", "IKRetargetPinBoneController"}:
                controller.remove_retarget_op(index)
        root_mode = None
        fk_count = 0
        root_count = 0
        curve_count = 0
        for index in range(controller.get_num_retarget_ops()):
            op = controller.get_op_controller(index)
            kind = op.get_class().get_name()
            if kind == "IKRetargetFKChainsController":
                settings = op.get_settings()
                chains = list(settings.chains_to_retarget)
                for chain in chains:
                    chain.enable_fk = True
                    chain.rotation_alpha = 1.0
                    chain.translation_mode = unreal.FKChainTranslationMode.NONE
                    chain.rotation_mode = unreal.FKChainRotationMode.ONE_TO_ONE
                    if str(chain.target_chain_name) in {"Spine", "Neck"}:
                        chain.rotation_mode = unreal.FKChainRotationMode.INTERPOLATED
                settings.chains_to_retarget = chains
                op.set_settings(settings)
                fk_count += 1
            if kind == "IKRetargetRootMotionController":
                source_root = source_bones.get("root", str(source.get_retarget_root()))
                op.set_source_root_bone(source_root)
                op.set_target_root_bone(target_bones["root"])
                op.set_target_pelvis_bone(target.get_retarget_root())
                settings = op.get_settings()
                settings.root_motion_source = unreal.RootMotionSource.COPY_FROM_SOURCE_ROOT
                settings.root_height_source = unreal.RootMotionHeightSource.COPY_HEIGHT_FROM_SOURCE
                if "root" not in source_bones:
                    settings.root_motion_source = unreal.RootMotionSource.GENERATE_FROM_TARGET_PELVIS
                    settings.root_height_source = unreal.RootMotionHeightSource.SNAP_TO_GROUND
                op.set_settings(settings)
                root_mode = str(op.get_settings().root_motion_source)
                root_count += 1
            if kind == "IKRetargetCurveRemapController":
                settings = op.get_settings()
                settings.copy_all_source_curves = True
                settings.remap_curves = False
                op.set_settings(settings)
                curve_count += 1
        if fk_count != 1 or root_count != 1 or curve_count != 1:
            raise RuntimeError("需要唯一 FK 链 根骨和曲线复制操作")
        index = controller.add_retarget_op("/Script/IKRig.IKRetargetPinBoneOp")
        controller.set_op_name("Utility IK Bones", index)
        pin = controller.get_op_controller(index)
        for parent, helper in pairs:
            pin.set_bone_pair(target_bones[parent], target_bones[helper])
        actual_pairs = {str(key): str(value) for key, value in pin.get_all_bone_pairs().items()}
        if len(actual_pairs) != len(pairs):
            raise RuntimeError("辅助 IK 骨配置不完整")
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError("重定向器保存失败")
        return json.dumps({"asset": asset_path, "saved": True, "mappings": mappings, "sourcePelvis": str(source.get_retarget_root()), "alignedSource": align_source_pose, "rootMode": root_mode, "ikPairs": actual_pairs, "exportedAnimations": 0}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def set_retarget_pose_bone_rotations(asset_path: str, skeleton_side: str, rotations_json: str) -> str:
        """Set absolute bone rotation offsets in the current source or target retarget pose."""
        from BBBAssetWritePolicy import require_asset_write

        if not asset_path.startswith("/Game/_Project/"):
            raise RuntimeError("重定向器必须是自有资产")
        if skeleton_side not in {"source", "target"}:
            raise RuntimeError("skeleton_side 必须为 source 或 target")
        rotations = json.loads(rotations_json)
        if not isinstance(rotations, dict) or not rotations:
            raise RuntimeError("rotations_json 必须是非空骨骼到四元数对象")
        retargeter = _asset(asset_path, unreal.IKRetargeter)
        require_asset_write([retargeter])
        controller = unreal.IKRetargeterController.get_controller(retargeter)
        side = unreal.RetargetSourceOrTarget.SOURCE if skeleton_side == "source" else unreal.RetargetSourceOrTarget.TARGET
        mesh = controller.get_preview_mesh(side)
        if mesh is None:
            raise RuntimeError("重定向器缺少预览网格")
        reference = unreal.AnimPoseExtensions.get_reference_pose(mesh.get_editor_property("skeleton"))
        actual_names = {str(name).casefold(): str(name) for name in unreal.AnimPoseExtensions.get_bone_names(reference)}
        updates = []
        for name, values in rotations.items():
            if not isinstance(name, str) or not isinstance(values, list) or len(values) != 4:
                raise RuntimeError("骨骼或四元数格式无效")
            actual = actual_names.get(name.casefold())
            if actual is None:
                raise RuntimeError("骨骼或四元数无效: " + name)
            numbers = [float(value) for value in values]
            if not all(math.isfinite(value) for value in numbers) or abs(sum(value * value for value in numbers) - 1.0) > 0.001:
                raise RuntimeError("四元数必须为有限单位旋转: " + name)
            updates.append((actual, unreal.Quat(*numbers)))
        retargeter.modify()
        for name, rotation in updates:
            controller.set_rotation_offset_for_retarget_pose_bone(name, rotation, side)
        if not unreal.EditorAssetLibrary.save_loaded_asset(retargeter, False):
            raise RuntimeError("重定向姿势保存失败")
        readback = {}
        for name, _ in updates:
            value = controller.get_rotation_offset_for_retarget_pose_bone(name, side)
            readback[name] = [value.x, value.y, value.z, value.w]
        return json.dumps({"asset": asset_path, "side": skeleton_side, "pose": str(controller.get_current_retarget_pose_name(side)), "rotations": readback, "saved": True}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def inspect_retargeter(asset_path: str) -> str:
        """
        /**
         * @param asset_path 重定向器路径
         * @return 操作栈设置及版本控制连接状态 不修改资产
         */
        """
        asset = _asset(asset_path, unreal.IKRetargeter)
        controller = unreal.IKRetargeterController.get_controller(asset)
        operations = []
        for index in range(controller.get_num_retarget_ops()):
            op = controller.get_op_controller(index)
            settings = None
            if hasattr(op, "get_settings"):
                settings = str(op.get_settings().export_text())
            operations.append({
                "index": index,
                "name": str(controller.get_op_name(index)),
                "enabled": controller.get_retarget_op_enabled(index),
                "controllerClass": op.get_class().get_path_name(),
                "settings": settings,
            })
        meshes = {}
        for label, side in (("source", unreal.RetargetSourceOrTarget.SOURCE), ("target", unreal.RetargetSourceOrTarget.TARGET)):
            mesh = controller.get_preview_mesh(side)
            rig = controller.get_ik_rig(side)
            reference_bones = {}
            pose_rotations = {}
            if mesh:
                reference = mesh.skeleton.get_reference_pose()
                for bone in reference.get_bone_names():
                    name = str(bone)
                    transform = reference.get_bone_pose(bone, unreal.AnimPoseSpaces.WORLD)
                    position = transform.translation
                    reference_bones[name] = [position.x, position.y, position.z]
                    rotation = controller.get_rotation_offset_for_retarget_pose_bone(bone, side)
                    if abs(rotation.w) < 0.999999:
                        pose_rotations[name] = [rotation.x, rotation.y, rotation.z, rotation.w]
            meshes[label] = {
                "mesh": mesh.get_path_name() if mesh else None,
                "rig": rig.get_path_name() if rig else None,
                "currentPose": str(controller.get_current_retarget_pose_name(side)),
                "referencePositions": reference_bones,
                "poseRotations": pose_rotations,
            }
        return json.dumps({
            "asset": asset_path,
            "meshes": meshes,
            "operations": operations,
            "sourceControl": {
                "provider": str(unreal.SourceControl.current_provider()),
                "available": unreal.SourceControl.is_available(),
                "lastError": str(unreal.SourceControl.last_error_msg()),
            },
        }, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def inspect_animation_poses(asset_paths: list[str], mesh_path: str = "", sample_count: int = 13) -> str:
        """
        /**
         * @param asset_paths 动画序列路径
         * @param mesh_path 明确预览网格 空字符串使用动画骨架
         * @param sample_count 均匀采样数 二至一百零一 零表示所有帧
         * @return 根轨迹与组件空间手脚关系 不保存文件或修改资产
         */
        """
        if (sample_count != 0 and not 2 <= sample_count <= 101) or not asset_paths or len(asset_paths) > 16:
            raise RuntimeError("动画数量或采样数无效")
        mesh = None
        if mesh_path:
            mesh = _asset(mesh_path, unreal.SkeletalMesh)
        options = unreal.AnimPoseEvaluationOptions()
        options.evaluation_type = unreal.AnimDataEvalType.RAW
        options.should_retarget = False
        options.incorporate_root_motion_into_pose = True
        if mesh:
            options.optional_skeletal_mesh = mesh
        reports = []
        pairs = (("foot_l", "ik_foot_l"), ("foot_r", "ik_foot_r"), ("hand_l", "ik_hand_l"), ("hand_r", "ik_hand_r"))
        required = ("root", "pelvis", "ik_foot_root", "ik_hand_root", "ik_hand_gun", "upperarm_l", "lowerarm_l", "upperarm_r", "lowerarm_r")
        required += ("thigh_l", "calf_l", "ball_l", "thigh_r", "calf_r", "ball_r")
        required += tuple(name for pair in pairs for name in pair)
        for path in asset_paths:
            animation = _asset(path, unreal.AnimSequence)
            skeleton = animation.get_editor_property("skeleton")
            if mesh and skeleton != mesh.get_editor_property("skeleton"):
                raise RuntimeError("预览骨架不一致: " + path)
            count = animation.data_model_interface.get_number_of_keys()
            track_names = {str(name).casefold() for name in animation.data_model_interface.get_bone_track_names()}
            frames = sorted({round(index * (count - 1) / (sample_count - 1)) for index in range(sample_count)})
            if sample_count == 0:
                frames = list(range(count))
            samples = []
            for frame in frames:
                pose = animation.get_anim_pose_at_frame(frame, options)
                available = {str(name).casefold() for name in pose.get_bone_names()}
                missing = sorted(set(required) - available)
                if missing:
                    raise RuntimeError("姿势缺少骨骼: " + path + " " + str(missing))
                bones = {}
                for name in required:
                    transform = pose.get_bone_pose(name, unreal.AnimPoseSpaces.WORLD)
                    vector = transform.translation
                    quat = transform.rotation
                    values = [vector.x, vector.y, vector.z, quat.x, quat.y, quat.z, quat.w]
                    if not all(math.isfinite(value) for value in values):
                        raise RuntimeError("骨骼数据包含无效数值: " + path + " " + name)
                    bones[name] = values
                errors = {}
                for fk_name, ik_name in pairs:
                    fk = pose.get_bone_pose(fk_name, unreal.AnimPoseSpaces.WORLD)
                    ik = pose.get_bone_pose(ik_name, unreal.AnimPoseSpaces.WORLD)
                    dot = abs(fk.rotation.x * ik.rotation.x + fk.rotation.y * ik.rotation.y + fk.rotation.z * ik.rotation.z + fk.rotation.w * ik.rotation.w)
                    errors[ik_name] = {
                        "positionCm": _distance(fk.translation, ik.translation),
                        "rotationDegrees": math.degrees(2.0 * math.acos(min(1.0, dot))),
                    }
                samples.append({"frame": frame, "bones": bones, "ikErrors": errors})
            reports.append({
                "asset": path,
                "skeleton": skeleton.get_path_name(),
                "keys": count,
                "seconds": animation.get_play_length(),
                "rootMotion": animation.get_editor_property("enable_root_motion"),
                "forceRootLock": animation.get_editor_property("force_root_lock"),
                "missingTracks": sorted(set(required) - track_names),
                "samples": samples,
            })
        return json.dumps({"mesh": mesh_path, "assets": reports}, ensure_ascii=False)


_registration = Registration([BBBRetargetAssetAuditToolset])
