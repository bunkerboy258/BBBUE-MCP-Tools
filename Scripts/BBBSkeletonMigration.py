import gc
import json
import os
import uuid

import unreal

from BBBAssetWritePolicy import require_asset_write, require_write_access


def _load_skeleton(path):
    asset = unreal.load_asset(path)
    if not isinstance(asset, unreal.Skeleton):
        raise RuntimeError("目标骨架无效: " + str(path))
    return asset


def inspect_skeletal_meshes_batch(mesh_paths):
    if not mesh_paths or len(mesh_paths) > 64:
        raise RuntimeError("每批必须提供 1 至 64 个骨骼网格路径")
    subsystem = unreal.get_editor_subsystem(unreal.SkeletalMeshEditorSubsystem)
    items = []
    for path in mesh_paths:
        mesh = unreal.load_asset(path)
        if not isinstance(mesh, unreal.SkeletalMesh):
            items.append({"asset": path, "valid": False})
            continue
        skel = mesh.skeleton
        phys = mesh.physics_asset
        mats = [str(m.material_slot_name) for m in mesh.materials]
        morphs = sorted(str(n) for n in mesh.get_all_morph_target_names())
        items.append({
            "asset": mesh.get_path_name().split(".")[0],
            "valid": True,
            "skeleton": skel.get_path_name().split(".")[0] if skel else "",
            "boneCount": len(skel.get_reference_pose().get_bone_names()) if skel else 0,
            "lodCount": subsystem.get_lod_count(mesh),
            "vertsLod0": subsystem.get_num_verts(mesh, 0),
            "morphTargets": morphs,
            "materialSlots": mats,
            "socketCount": mesh.num_sockets(),
            "physicsAsset": phys.get_path_name().split(".")[0] if phys else "",
        })
    return json.dumps({"count": len(items), "items": items}, ensure_ascii=False)


def setup_compatible_skeletons(skeleton_path, compatible_skeleton_paths, preview_mesh_path=""):
    skeleton = _load_skeleton(skeleton_path)
    require_write_access(skeleton)
    skeleton.modify()
    added = []
    for compat_path in compatible_skeleton_paths:
        other = _load_skeleton(compat_path)
        skeleton.add_compatible_skeleton(other)
        added.append(other.get_path_name().split(".")[0])
    if preview_mesh_path:
        mesh = unreal.load_asset(preview_mesh_path)
        if not isinstance(mesh, unreal.SkeletalMesh):
            raise RuntimeError("预览骨骼网格无效: " + str(preview_mesh_path))
        skeleton.set_skeleton_preview_mesh(mesh)
    if not unreal.EditorAssetLibrary.save_loaded_asset(skeleton, False):
        raise RuntimeError("骨架保存失败: " + skeleton_path)
    return json.dumps({
        "skeleton": skeleton.get_path_name().split(".")[0],
        "compatibleAdded": added,
        "previewMesh": preview_mesh_path,
        "saved": True,
    }, ensure_ascii=False)


def set_skeleton_sockets(skeleton_path, sockets_json):
    skeleton = _load_skeleton(skeleton_path)
    require_write_access(skeleton)
    specs = json.loads(sockets_json)
    if not isinstance(specs, list) or not specs:
        raise RuntimeError("sockets_json 必须为非空数组")
    valid_bones = {str(n).casefold(): str(n) for n in skeleton.get_reference_pose().get_bone_names()}
    preview_mesh = skeleton.get_skeleton_preview_mesh()
    if preview_mesh is None:
        raise RuntimeError("目标骨架未设置预览骨骼网格，无法定位骨架插槽子对象: " + skeleton_path)
    skeleton.modify()
    updated = []
    for spec in specs:
        name = str(spec["name"])
        bone_key = str(spec["boneName"]).casefold()
        if bone_key not in valid_bones:
            raise RuntimeError(f"目标骨架缺少插槽父骨: {spec['boneName']} (socket={name})")
        bone_name = valid_bones[bone_key]
        loc = spec["location"]
        rot = spec["rotation"]
        scl = spec.get("scale", [1.0, 1.0, 1.0])
        sock = preview_mesh.find_socket(unreal.Name(name))
        if sock is None:
            raise RuntimeError(f"目标骨架未找到插槽 {name}，请先通过 copy_animation_skeleton_metadata 复制插槽")
        sock.modify()
        cur_bone = str(sock.get_editor_property("bone_name"))
        if cur_bone.casefold() != bone_key:
            sock.set_editor_property("bone_name", unreal.Name(bone_name))
        sock.set_editor_property("relative_location", unreal.Vector(float(loc[0]), float(loc[1]), float(loc[2])))
        sock.set_editor_property("relative_rotation", unreal.Rotator(float(rot[0]), float(rot[1]), float(rot[2])))
        sock.set_editor_property("relative_scale", unreal.Vector(float(scl[0]), float(scl[1]), float(scl[2])))
        sock.set_editor_property("force_always_animated", bool(spec.get("forceAlwaysAnimated", True)))
        updated.append(name)
    if not unreal.EditorAssetLibrary.save_loaded_asset(skeleton, False):
        raise RuntimeError("骨架插槽保存失败: " + skeleton_path)
    return json.dumps({
        "skeleton": skeleton.get_path_name().split(".")[0],
        "updatedSockets": updated,
        "saved": True,
    }, ensure_ascii=False)


def _extract_baked_tracks(baked):
    model = baked.data_model_interface
    names = [str(n) for n in model.get_bone_track_names()]
    count = model.get_number_of_keys()
    prepared = []
    for name in names:
        keys = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(baked, name)
        if len(keys) != count:
            raise RuntimeError(f"烘焙骨骼帧数不匹配: {name} ({len(keys)} != {count})")
        positions = []
        rotations = []
        scales = []
        for k in keys:
            p, r, s = k.translation, k.rotation, k.scale3d
            positions.append(p)
            rotations.append(r)
            scales.append(s)
        prepared.append((name, positions, rotations, scales))
    return prepared


def _matching_source_mesh(asset_data, skeleton, preview):
    """同一套骨架分包发布时，验证原片网格后只在本批使用该网格。"""
    tag = str(asset_data.get_tag_value("PreviewSkeletalMesh") or "")
    path = tag.split("'")[1] if "'" in tag else tag
    mesh = unreal.load_asset(path) if path.startswith("/") else None
    if not isinstance(mesh, unreal.SkeletalMesh) or mesh.skeleton != skeleton:
        raise RuntimeError("原片没有同骨架的预览网格: " + tag)
    # Skeleton 可以收录其他网格的骨骼。批处理真正使用的是两个预览网格的参考骨树。
    components = [unreal.SkeletalMeshComponent(), unreal.SkeletalMeshComponent()]
    for component, asset in zip(components, (preview, mesh)):
        component.set_skinned_asset_and_update(asset)
    trees = [[component.get_bone_name(i) for i in range(component.get_num_bones())]
             for component in components]
    names = [name for name in trees[0] if not str(name).startswith("VB ")]
    if not names or any(tree[:len(names)] != names or
                        any(not str(name).startswith("VB ") for name in tree[len(names):])
                        for tree in trees):
        raise RuntimeError("原片网格与重定向器源骨序不同: " + path)
    for index, name in enumerate(names):
        if components[0].get_parent_bone(name) != components[1].get_parent_bone(name):
            raise RuntimeError("源网格骨骼父级不同: " + str(name))
        a, b = [component.get_ref_pose_transform(index) for component in components]
        if ((a.translation - b.translation).length() > 0.001
                or (a.scale3d - b.scale3d).length() > 0.0001
                or abs(sum(x * y for x, y in zip(a.rotation.to_tuple(), b.rotation.to_tuple()))) < 0.999999):
            raise RuntimeError("源网格参考姿势不同: " + str(name))
    return mesh


def retarget_sequences_to_skeleton(sequence_paths, retargeter_path, target_skeleton_path, target_mesh_path, source_paths=None):
    if source_paths and len(source_paths) != len(sequence_paths):
        raise RuntimeError("原始动作和目标数量不符")
    if not sequence_paths or len(sequence_paths) > 64 or len(set(sequence_paths)) != len(sequence_paths):
        raise RuntimeError("每批必须提供 1 至 64 条互不重复的动画序列")
    if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
        raise RuntimeError("PIE 期间禁止迁移骨架")
    target_skeleton = _load_skeleton(target_skeleton_path)
    target_mesh = unreal.load_asset(target_mesh_path)
    if not isinstance(target_mesh, unreal.SkeletalMesh) or target_mesh.skeleton != target_skeleton:
        raise RuntimeError("目标预览网格无效或与目标骨架不一致")
    retargeter = unreal.load_asset(retargeter_path)
    if not isinstance(retargeter, unreal.IKRetargeter):
        raise RuntimeError("重定向器无效: " + str(retargeter_path))
    rig = unreal.IKRetargeterController.get_controller(retargeter)
    source_mesh = rig.get_preview_mesh(unreal.RetargetSourceOrTarget.SOURCE)
    if source_mesh is None:
        raise RuntimeError("重定向器缺少源预览网格")

    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    targets = []
    asset_datas = []
    skipped = []
    for index, path in enumerate(sequence_paths):
        seq = unreal.load_asset(path)
        if not isinstance(seq, unreal.AnimSequence):
            raise RuntimeError("资产不是 AnimSequence: " + str(path))
        if not source_paths and seq.get_skeleton() == target_skeleton:
            skipped.append(seq.get_path_name().split(".")[0])
            continue
        source = unreal.load_asset(source_paths[index]) if source_paths else seq
        if not isinstance(source, unreal.AnimSequence) or source.get_name() != seq.get_name():
            raise RuntimeError("源与目标必须为同名动画: " + path)
        if source_paths and abs(source.get_play_length() - seq.get_play_length()) > 0.0001:
            raise RuntimeError("原始动画时长不匹配: " + path)
        ad = registry.get_asset_by_object_path(unreal.Name(source.get_path_name()))
        if not ad.is_valid():
            raise RuntimeError("动画注册信息无效: " + str(path))
        if source_paths and source.get_skeleton() != source_mesh.skeleton:
            if index:
                raise RuntimeError("同批原始动画使用了多套骨架: " + path)
            source_mesh = _matching_source_mesh(ad, source.get_skeleton(), source_mesh)
        targets.append(seq)
        asset_datas.append(ad)

    if not targets:
        return json.dumps({"migrated": 0, "skipped": len(skipped), "items": []}, ensure_ascii=False)

    require_asset_write(targets, [])

    if not source_paths:
        for t in targets:
            if not unreal.BBBAssetRepairEditorLibrary.synchronize_animation_samples(t):
                raise RuntimeError("无法同步源采样数量: " + t.get_path_name())

    temp_root = "/Game/_Project/Test/Animation/SkelMigTmp"
    temp_folder = temp_root + "/" + uuid.uuid4().hex
    temp_dir = os.path.join(
        unreal.Paths.project_content_dir(),
        "_Project", "Test", "Animation", "SkelMigTmp",
        temp_folder.rsplit("/", 1)[-1],
    )

    inputs = unreal.IKRetargetBatchOperationInputs()
    inputs.assets_to_retarget = asset_datas
    inputs.source_mesh = source_mesh
    inputs.target_mesh = target_mesh
    inputs.ik_retarget_asset = retargeter
    inputs.target_path = temp_folder
    inputs.include_referenced_assets = False
    inputs.overwrite_existing_files = False
    inputs.retain_additive_flags = True

    created_paths = []
    reports = []
    failure = ""
    try:
        created = list(unreal.IKRetargetBatchOperation.run_batch_retarget(inputs))
        created_paths = [str(r.package_name) for r in created]
        by_name = {p.rsplit("/", 1)[-1]: p for p in created_paths}

        for target in targets:
            tname = target.get_name()
            baked_path = by_name.get(tname)
            if not baked_path:
                raise RuntimeError("重定向批次未产出对应动画: " + target.get_path_name())
            baked = unreal.load_asset(baked_path)
            if not isinstance(baked, unreal.AnimSequence):
                raise RuntimeError("临时烘焙动画加载失败: " + baked_path)

            notify_count_before = len(unreal.AnimationLibrary.get_animation_notify_events(target))
            play_len_before = target.get_play_length()
            prepared = _extract_baked_tracks(baked)

            target.modify()
            if (
                target.get_editor_property("additive_anim_type") != unreal.AdditiveAnimationType.AAT_NONE
                and target.get_editor_property("ref_pose_seq") == target
            ):
                # 防止自引用加法序列在异步压缩与缩略图保存期间产生递归死锁
                target.set_editor_property("ref_pose_type", unreal.AdditiveBasePoseType.ABPT_LOCAL_ANIM_FRAME)
                target.set_editor_property("ref_pose_seq", None)
            if not unreal.BBBAssetRepairEditorLibrary.replace_animation_asset_skeleton(target, target_skeleton, target_mesh):
                raise RuntimeError("原生 ReplaceSkeleton 切换动画骨架失败: " + target.get_path_name())
            baked_model = baked.data_model_interface
            target_model = target.data_model_interface
            controller = target.controller
            controller.open_bracket("迁移骨架并替换骨骼轨道", False)
            try:
                if baked_model.get_frame_rate() != target_model.get_frame_rate():
                    controller.set_frame_rate(baked_model.get_frame_rate(), False)
                if baked_model.get_number_of_frames() != target_model.get_number_of_frames():
                    controller.set_number_of_frames(baked_model.get_number_of_frames(), False)
                controller.remove_all_bone_tracks(False)
                for bone_name, positions, rotations, scales in prepared:
                    controller.add_bone_curve(unreal.Name(bone_name), False)
                    if not controller.set_bone_track_keys(unreal.Name(bone_name), positions, rotations, scales, False):
                        raise RuntimeError("骨骼轨道写入失败: " + bone_name)
            finally:
                controller.close_bracket(False)

            if not unreal.BBBAssetRepairEditorLibrary.synchronize_animation_samples(target) or abs(target.get_play_length() - play_len_before) > 0.0001:
                raise RuntimeError("重定向后采样或时长异常: " + target.get_path_name())
            if target.get_skeleton() != target_skeleton:
                raise RuntimeError("目标骨架未生效: " + target.get_path_name())
            notify_count_after = len(unreal.AnimationLibrary.get_animation_notify_events(target))
            if notify_count_after != notify_count_before:
                raise RuntimeError(f"通知数量变化: {target.get_path_name()} ({notify_count_before} -> {notify_count_after})")

            reports.append({
                "asset": target.get_path_name().split(".")[0],
                "tracks": len(prepared),
                "notifies": notify_count_after,
                "length": round(play_len_before, 4),
            })

        pkgs = [t.get_outermost() for t in targets]
        if not unreal.EditorLoadingAndSavingUtils.save_packages(pkgs, False):
            raise RuntimeError(f"批量保存 {len(pkgs)} 条迁移后动画失败")
    except Exception as err:
        failure = str(err)
    finally:
        gc.collect()
        temporary = [unreal.load_asset(p) for p in created_paths if p.startswith(temp_folder + "/")]
        if temporary and not unreal.EditorAssetLibrary.delete_loaded_assets(temporary):
            raise RuntimeError("未清理全部临时动画: " + temp_folder)
        if os.path.isdir(temp_dir):
            try:
                os.rmdir(temp_dir)
            except OSError:
                pass

    if failure:
        raise RuntimeError(f"已迁移 {len(reports)}/{len(targets)} 条，失败: {failure}")

    return json.dumps({
        "migrated": len(reports),
        "skipped": len(skipped),
        "items": reports,
    }, ensure_ascii=False)



def _save_checked(asset):
    if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
        raise RuntimeError("保存失败 " + asset.get_path_name())


def inspect_sequence_channels(sequence_paths):
    """/** @param sequence_paths 序列路径 @return 每条动作的原始浮点曲线键摘要和时序信息 */"""
    import hashlib
    if not 1 <= len(sequence_paths) <= 64:
        raise RuntimeError("每批一至六十四个动画包")
    records = []
    library = unreal.AnimationLibrary
    for path in sequence_paths:
        seq = unreal.load_asset(path)
        if not isinstance(seq, unreal.AnimSequence):
            raise RuntimeError("需要动画序列 " + path)
        curves = {}
        for name in library.get_animation_curve_names(seq, unreal.RawCurveTrackTypes.RCT_FLOAT):
            times, values = library.get_float_keys(seq, name)
            data = json.dumps([list(times), list(values)], allow_nan=False).encode("utf-8")
            curves[str(name)] = [len(times), hashlib.sha256(data).hexdigest()]
        events = [[str(event.get_editor_property("notify_name")),
                   library.get_anim_notify_event_trigger_time(event),
                   library.get_anim_notify_event_duration(event)]
                  for event in library.get_animation_notify_events(seq)]
        records.append({"asset": seq.get_path_name().split(".")[0], "curves": curves, "notifies": events,
                        "sync": [m.export_text() for m in library.get_animation_sync_markers(seq)],
                        "rate": seq.get_editor_property("rate_scale"),
                        "keys": seq.data_model_interface.get_number_of_keys(),
                        "skeleton": seq.get_skeleton().get_path_name().split(".")[0]})
    return json.dumps({"items": records})


def add_pose_followers(blueprint_path, component_names):
    bp = unreal.load_asset(blueprint_path)
    if not isinstance(bp, unreal.Blueprint):
        raise RuntimeError("角色蓝图无效")
    require_write_access(bp)
    count = unreal.BBBAssetRepairEditorLibrary.add_pose_followers(bp, component_names)
    if count != len(component_names):
        raise RuntimeError("名称冲突或组件编译失败")
    _save_checked(bp)
    return json.dumps({"count": count, "status": str(bp.get_editor_property("status"))})


def copy_slot_groups(source_skeleton_path, target_skeleton_path, slots):
    source = _load_skeleton(source_skeleton_path)
    target = _load_skeleton(target_skeleton_path)
    require_write_access(target)
    groups = unreal.BBBAssetRepairEditorLibrary.copy_slot_groups(source, target, slots)
    if not slots or len(groups) != len(slots):
        raise RuntimeError("来源没有请求的槽位")
    _save_checked(target)
    return json.dumps(dict(zip(slots, map(str, groups))))


def rebuild_authored_poses(sequence_paths, target_mesh_path, bone_map, pins):
    if not 1 <= len(sequence_paths) <= 32 or len(sequence_paths) != len(set(sequence_paths)):
        raise RuntimeError("每批 1 至 32 条不同的手工序列")
    mesh = unreal.load_asset(target_mesh_path)
    targets = [unreal.load_asset(p) for p in sequence_paths]
    if not isinstance(mesh, unreal.SkeletalMesh) or any(
            not isinstance(s, unreal.AnimSequence) or s.get_skeleton() == mesh.skeleton for s in targets):
        raise RuntimeError("目标网格或动作无效 或动作已使用目标骨架")
    require_asset_write(targets, [])
    items = []
    for seq in targets:
        count = unreal.BBBAssetRepairEditorLibrary.rebuild_authored_pose(seq, mesh, bone_map, pins)
        if count <= 0 or seq.get_skeleton() != mesh.skeleton:
            raise RuntimeError("手工轨道重建失败 " + seq.get_path_name())
        _save_checked(seq)
        items.append({"asset": seq.get_path_name().split(".")[0], "tracks": count,
                      "keys": seq.data_model_interface.get_number_of_keys(),
                      "notifies": len(unreal.AnimationLibrary.get_animation_notify_events(seq))})
    return json.dumps({"items": items})


def _rebind_bone_rig(asset, mesh):
    """
    /**
     * 按预览网格重导纯骨骼绑定的参考层级
     * @param asset	已有控制绑定
     * @param mesh	与目标骨架一致的预览网格
     * @return		校验通过的骨骼数量
     */
    """
    if mesh is None or not asset.get_path_name().startswith("/Game/_Project/"):
        raise RuntimeError("控制绑定需要自有资产与明确预览网格")
    hierarchy = asset.hierarchy
    original = list(hierarchy.get_all_keys())
    if not original or any(key.type != unreal.RigElementType.BONE for key in original):
        raise RuntimeError("仅支持纯骨骼控制绑定 " + asset.get_path_name())

    modifier = unreal.SkeletonModifier()
    if not modifier.set_skeletal_mesh(mesh):
        raise RuntimeError("无法读取预览网格的参考骨骼")
    expected = set(modifier.get_all_bone_names())
    if not expected or not expected.issubset({key.name for key in original}):
        raise RuntimeError("目标骨架不是原绑定的骨骼子集")
    graph = asset.get_controller().get_graph()
    for node in graph.get_nodes():
        for pin in node.get_pins():
            if str(pin.get_cpp_type()) != "FRigElementKey":
                continue
            key = unreal.RigElementKey()
            if not key.import_text(pin.get_default_value()):
                raise RuntimeError("无法读取绑定节点的骨骼 " + pin.get_pin_path())
            if key.type == unreal.RigElementType.BONE and key.name not in expected:
                raise RuntimeError("绑定节点仍使用目标不存在的骨骼 " + str(key.name))

    hierarchy.get_controller().import_bones_from_skeletal_mesh(mesh, "", True, True, False)
    asset.set_preview_mesh(mesh)
    asset.recompile_vm()
    keys = list(asset.hierarchy.get_all_keys())
    if {key.name for key in keys} != expected or asset.get_preview_mesh() != mesh:
        raise RuntimeError("绑定骨骼或预览网格回读不一致")
    subsystem = unreal.get_editor_subsystem(unreal.SkeletalMeshEditorSubsystem)
    for key in keys:
        parents = asset.hierarchy.get_parents(key)
        actual = str(parents[0].name) if parents else "None"
        if len(parents) > 1 or actual.casefold() != str(subsystem.get_bone_parent(mesh, key.name)).casefold():
            raise RuntimeError("控制绑定父骨不一致 " + str(key.name))
    return len(keys)


def rebind_animation_assets_skeleton(asset_paths, target_skeleton_path, preview_mesh_path=""):
    if not asset_paths or len(asset_paths) > 64:
        raise RuntimeError("每批必须提供 1 至 64 个动画资产路径")
    target_skeleton = _load_skeleton(target_skeleton_path)
    preview_mesh = None
    if preview_mesh_path:
        preview_mesh = unreal.load_asset(preview_mesh_path)
        if not isinstance(preview_mesh, unreal.SkeletalMesh) or preview_mesh.skeleton != target_skeleton:
            raise RuntimeError("预览网格无效: " + str(preview_mesh_path))

    loaded = []
    for p in asset_paths:
        a = unreal.load_asset(p)
        if a is None:
            raise RuntimeError("资产不存在: " + str(p))
        loaded.append(a)
    require_asset_write(loaded, [])

    reports = []
    for asset in loaded:
        cls = asset.get_class().get_name()
        pkg = asset.get_path_name().split(".")[0]
        asset.modify()
        status_note = "ok"

        if isinstance(asset, unreal.AnimMontage):
            bp_in = asset.get_editor_property("blend_profile_in")
            bp_out = asset.get_editor_property("blend_profile_out")
            in_name = bp_in.get_name() if bp_in else ""
            out_name = bp_out.get_name() if bp_out else ""
            if not unreal.BBBAssetRepairEditorLibrary.replace_animation_asset_skeleton(asset, target_skeleton, preview_mesh):
                raise RuntimeError("蒙太奇切换骨架失败: " + pkg)
            if in_name:
                new_in = target_skeleton.get_blend_profile(unreal.Name(in_name))
                asset.set_editor_property("blend_profile_in", new_in)
            if out_name:
                new_out = target_skeleton.get_blend_profile(unreal.Name(out_name))
                asset.set_editor_property("blend_profile_out", new_out)
            unreal.BBBAssetRepairEditorLibrary.refresh_montage_links(asset)
        elif isinstance(asset, (unreal.BlendSpace, unreal.PoseAsset, unreal.AnimSequence)):
            if not unreal.BBBAssetRepairEditorLibrary.replace_animation_asset_skeleton(asset, target_skeleton, preview_mesh):
                raise RuntimeError("动画资产切换骨架失败: " + pkg)
        elif isinstance(asset, unreal.ControlRigBlueprint):
            status_note = "bones=" + str(_rebind_bone_rig(asset, preview_mesh))
        elif isinstance(asset, unreal.AnimBlueprint):
            asset.set_editor_property("target_skeleton", target_skeleton)
            unreal.BBBBlueprintEditorLibrary.remap_animation_blend_profiles(asset, target_skeleton)
            if preview_mesh:
                unreal.BBBBlueprintEditorLibrary.set_animation_blueprint_preview_mesh(asset, preview_mesh)
            unreal.BlueprintEditorLibrary.compile_blueprint(asset)
            status_note = str(asset.get_editor_property("status"))
        elif cls == "PoseSearchSchema":
            roled = list(asset.get_editor_property("skeletons"))
            for entry in roled:
                entry.set_editor_property("skeleton", target_skeleton)
            asset.set_editor_property("skeletons", roled)
        elif cls == "PoseSearchDatabase":
            # Re-saving after schema skeleton switch triggers re-index
            pass
        else:
            raise RuntimeError(f"不支持的动画资产类型: {cls} ({pkg})")

        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError("保存失败: " + pkg)
        reports.append({"asset": pkg, "class": cls, "status": status_note})

    return json.dumps({"count": len(reports), "items": reports}, ensure_ascii=False)


def replace_blueprint_skeletal_meshes(blueprint_path, mesh_replacements, physics_asset_path=""):
    bp = unreal.load_asset(blueprint_path)
    if not isinstance(bp, unreal.Blueprint):
        raise RuntimeError("目标蓝图无效: " + str(blueprint_path))
    require_write_access(bp)

    resolved_map = {}
    for key, new_path in mesh_replacements.items():
        new_mesh = unreal.load_asset(new_path)
        if not isinstance(new_mesh, unreal.SkeletalMesh):
            raise RuntimeError("替换网格无效: " + str(new_path))
        resolved_map[key.split(".")[0]] = new_mesh

    phys = None
    if physics_asset_path:
        phys = unreal.load_asset(physics_asset_path)
        if not isinstance(phys, unreal.PhysicsAsset):
            raise RuntimeError("物理资产无效: " + str(physics_asset_path))

    bp.modify()
    replaced = []

    # 1. Check CDO SkeletalMeshComponents
    cdo = unreal.get_default_object(bp.generated_class())
    for comp in cdo.get_components_by_class(unreal.SkeletalMeshComponent):
        cur = comp.get_editor_property("skeletal_mesh_asset")
        cur_pkg = cur.get_path_name().split(".")[0] if cur else ""
        cname = comp.get_name()
        target_mesh = resolved_map.get(cname) or resolved_map.get(cur_pkg)
        if target_mesh:
            comp.modify()
            comp.set_editor_property("skeletal_mesh_asset", target_mesh)
            if phys and cname == "CharacterMesh0":
                comp.set_editor_property("physics_asset_override", phys)
            replaced.append({"where": "CDO:" + cname, "from": cur_pkg, "to": target_mesh.get_path_name().split(".")[0]})

    # 2. Check SimpleConstructionScript templates
    scs = bp.get_editor_property("simple_construction_script")
    if scs:
        for node in scs.get_all_nodes():
            tmpl = node.get_editor_property("component_template")
            if isinstance(tmpl, unreal.SkeletalMeshComponent):
                cur = tmpl.get_editor_property("skeletal_mesh_asset")
                cur_pkg = cur.get_path_name().split(".")[0] if cur else ""
                vname = str(node.get_editor_property("internal_variable_name"))
                target_mesh = resolved_map.get(vname) or resolved_map.get(cur_pkg)
                if target_mesh:
                    tmpl.modify()
                    tmpl.set_editor_property("skeletal_mesh_asset", target_mesh)
                    replaced.append({"where": "SCS:" + vname, "from": cur_pkg, "to": target_mesh.get_path_name().split(".")[0]})

    unreal.BlueprintEditorLibrary.compile_blueprint(bp)
    status = str(bp.get_editor_property("status"))
    if not unreal.EditorAssetLibrary.save_loaded_asset(bp, False):
        raise RuntimeError("蓝图保存失败: " + blueprint_path)
    return json.dumps({"blueprint": blueprint_path, "status": status, "replaced": replaced}, ensure_ascii=False)


def rebind_physics_asset_preview_mesh(physics_asset_path, preview_mesh_path):
    phys = unreal.load_asset(physics_asset_path)
    if not isinstance(phys, unreal.PhysicsAsset):
        raise RuntimeError("物理资产无效: " + str(physics_asset_path))
    mesh = unreal.load_asset(preview_mesh_path)
    if not isinstance(mesh, unreal.SkeletalMesh) or mesh.skeleton is None:
        raise RuntimeError("预览骨骼网格无效: " + str(preview_mesh_path))
    require_write_access(phys)
    if not unreal.BBBAssetRepairEditorLibrary.set_physics_asset_preview_mesh(phys, mesh):
        raise RuntimeError("物理资产设置预览骨骼网格失败: " + physics_asset_path)
    if not unreal.EditorAssetLibrary.save_loaded_asset(phys, False):
        raise RuntimeError("物理资产保存失败: " + physics_asset_path)
    return json.dumps({
        "physicsAsset": physics_asset_path,
        "previewMesh": preview_mesh_path,
        "saved": True,
    }, ensure_ascii=False)
