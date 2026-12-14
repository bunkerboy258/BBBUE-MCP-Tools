import json
import math

import unreal


def replace_tracks(animation_path, tracks_json, source_animation_path="", preserve_root=False, match_source_timing=False):
    from BBBAssetWritePolicy import require_write_access

    animation = unreal.load_asset(animation_path)
    if not isinstance(animation, unreal.AnimSequence):
        raise RuntimeError("目标必须是动画序列")
    require_write_access(animation)
    if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
        raise RuntimeError("PIE 期间禁止改写动画轨道")
    count = animation.data_model_interface.get_number_of_keys()
    requests = json.loads(tracks_json)
    if match_source_timing and (not source_animation_path or preserve_root):
        raise RuntimeError("同步源时序必须完整复制源动画")
    metadata_before = None
    if source_animation_path:
        if requests:
            raise RuntimeError("源动画与显式轨道不能同时提供")
        requests, metadata_before = _source_track_request(animation, source_animation_path, preserve_root, match_source_timing)
        count = metadata_before["frames"]
    if metadata_before is None:
        metadata_before = _track_metadata(animation)
    if not isinstance(requests, dict) or not requests or len(requests) > 128 or count > 1200:
        raise RuntimeError("轨道请求范围无效")
    existing = {str(name) for name in animation.data_model_interface.get_bone_track_names()}
    skeleton_bones = {str(name).casefold() for name in animation.get_skeleton().get_reference_pose().get_bone_names()}
    corrections = {str(name).casefold() for name in unreal.AnimationLibrary.get_animation_curve_names(animation, unreal.RawCurveTrackTypes.RCT_TRANSFORM)}
    prepared = {}
    for name, keys in requests.items():
        if name.casefold() not in skeleton_bones or name.casefold() in corrections or len(keys) != count:
            raise RuntimeError("轨道不存在 帧数不符或存在变换修正 " + name)
        positions = []
        rotations = []
        scales = []
        for key in keys:
            if set(key) != {"position", "rotation", "scale"}:
                raise RuntimeError("关键帧必须提供位置 四元数和缩放 " + name)
            position = key["position"]
            rotation = key["rotation"]
            scale = key["scale"]
            if len(position) != 3 or len(rotation) != 4 or len(scale) != 3:
                raise RuntimeError("关键帧维度无效 " + name)
            if any(not isinstance(value, (int, float)) or not math.isfinite(value) for value in position + rotation + scale):
                raise RuntimeError("关键帧包含非有限数值 " + name)
            if abs(sum(value * value for value in rotation) - 1.0) > 0.001 or any(value <= 0.0 for value in scale):
                raise RuntimeError("四元数未归一化或缩放无效 " + name)
            positions.append(unreal.Vector(*position))
            rotations.append(unreal.Quat(*rotation))
            scales.append(unreal.Vector(*scale))
        prepared[name] = (positions, rotations, scales)
    controller = animation.controller
    controller.open_bracket("替换指定骨骼局部轨道", False)
    try:
        if match_source_timing:
            source = unreal.load_asset(source_animation_path)
            rate = source.data_model_interface.get_frame_rate()
            controller.set_frame_rate(rate, False)
            actual_rate = animation.data_model_interface.get_frame_rate()
            if (actual_rate.numerator, actual_rate.denominator) != (rate.numerator, rate.denominator):
                raise RuntimeError("同步源动画帧率失败")
            controller.set_number_of_frames(unreal.FrameNumber(value=count - 1), False)
            if animation.data_model_interface.get_number_of_keys() != count:
                raise RuntimeError("同步源动画帧数失败")
        for name, values in prepared.items():
            if name.casefold() not in {item.casefold() for item in existing} and not controller.add_bone_curve(name, False):
                raise RuntimeError("新增缺失骨轨失败 " + name)
            if not controller.set_bone_track_keys(name, *values, False):
                raise RuntimeError("骨骼轨道替换失败 " + name)
    finally:
        controller.close_bracket(False)
    for name, keys in requests.items():
        actual = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(animation, name)
        if len(actual) != count:
            raise RuntimeError("轨道回读帧数不符 " + name)
        for transform, key in zip(actual, keys):
            if (transform.translation - unreal.Vector(*key["position"])).length() > 0.001 or (transform.scale3d - unreal.Vector(*key["scale"])).length() > 0.001:
                raise RuntimeError("轨道回读位置或缩放不符 " + name)
            dot = sum(a * b for a, b in zip([transform.rotation.x, transform.rotation.y, transform.rotation.z, transform.rotation.w], key["rotation"]))
            if abs(abs(dot) - 1.0) > 0.0001:
                raise RuntimeError("轨道回读旋转不符 " + name)
    if metadata_before is not None and _track_metadata(animation) != metadata_before:
        raise RuntimeError("替换骨骼轨道改变了动画元数据")
    if not unreal.EditorAssetLibrary.save_loaded_asset(animation, False):
        raise RuntimeError("动画保存失败")
    return json.dumps({"asset": animation_path, "bones": list(prepared), "keysPerBone": count, "readback": True})



def _track_metadata(animation):
    """/** @param animation 动画对象 @return 原始轨道以外的动画与事件签名 */"""
    import BBBHandRetargetBatchToolset as batch
    reference = animation.get_editor_property("ref_pose_seq")
    reference_path = reference.get_path_name() if reference is not None else ""
    if reference == animation:
        reference_path = "self"
    rate = animation.data_model_interface.get_frame_rate()
    markers = unreal.AnimationLibrary.get_animation_sync_markers(animation)
    return {
        "skeleton": animation.get_editor_property("skeleton").get_path_name(),
        "frames": animation.data_model_interface.get_number_of_keys(),
        "rate": (rate.numerator, rate.denominator),
        "length": round(animation.get_play_length(), 6),
        "root": animation.get_editor_property("enable_root_motion"),
        "loop": animation.get_editor_property("loop"),
        "additive": str(animation.get_editor_property("additive_anim_type")),
        "referenceType": str(animation.get_editor_property("ref_pose_type")),
        "reference": reference_path,
        "referenceFrame": animation.get_editor_property("ref_frame_index"),
        "curves": batch._float_curve_signature(animation),
        "notifies": batch._notify_signature(animation),
        "markers": [(str(marker.marker_name), round(marker.time, 6)) for marker in markers],
    }


def _source_track_request(animation, source_animation_path, preserve_root=False, match_source_timing=False):
    """/** @param animation 现有目标 @param source_animation_path 烘焙源 @return 校验后的完整局部轨道与目标元数据 */"""
    source = unreal.load_asset(source_animation_path)
    if not isinstance(source, unreal.AnimSequence) or source == animation:
        raise RuntimeError("源动画无效或与目标相同")
    before = _track_metadata(animation)
    source_metadata = _track_metadata(source)
    if match_source_timing:
        if any(before[name] or source_metadata[name] for name in ("curves", "notifies", "markers")):
            raise RuntimeError("有曲线 通知或标记的动画禁止自动同步时序")
        before.update({name: source_metadata[name] for name in ("frames", "rate", "length")})
    if source_metadata != before:
        raise RuntimeError("源与目标的骨架 帧率 通知 曲线或参考姿势不一致")
    source_names = [str(name) for name in source.data_model_interface.get_bone_track_names()]
    target_names = [str(name) for name in animation.data_model_interface.get_bone_track_names()]
    if set(source_names) != set(target_names):
        raise RuntimeError("源与目标骨骼轨道集合不一致")
    requests = {}
    for name in source_names:
        if preserve_root and name.casefold() == "root":
            continue
        transforms = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(source, name)
        if len(transforms) != before["frames"]:
            raise RuntimeError("源骨骼轨道帧数不符 " + name)
        requests[name] = [{
            "position": [value.translation.x, value.translation.y, value.translation.z],
            "rotation": [value.rotation.x, value.rotation.y, value.rotation.z, value.rotation.w],
            "scale": [value.scale3d.x, value.scale3d.y, value.scale3d.z],
        } for value in transforms]
    return requests, before


def restore_from_source(source_path, destination_path):
    if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
        raise RuntimeError("PIE 期间禁止恢复动画")
    source = unreal.EditorAssetLibrary.load_asset(source_path)
    if not isinstance(source, unreal.AnimSequence):
        raise RuntimeError("源必须是动画序列")

    # 目标存在时先删后复制 不存在时直接复制 使骨骼轨道 曲线 通知与全部动画设置与源一致
    destination = unreal.EditorAssetLibrary.load_asset(destination_path)
    if destination is not None:
        if not isinstance(destination, unreal.AnimSequence):
            raise RuntimeError("目标必须是动画序列")
        if source.get_editor_property("skeleton") != destination.get_editor_property("skeleton"):
            raise RuntimeError("源与目标骨架不一致")
        from BBBAssetWritePolicy import require_write_access
        require_write_access(destination)
        if not unreal.EditorAssetLibrary.delete_asset(destination_path):
            raise RuntimeError("删除旧目标动画失败 " + destination_path)
    restored = unreal.EditorAssetLibrary.duplicate_asset(source_path, destination_path)
    if restored is None:
        raise RuntimeError("从源复制动画失败 " + source_path)
    if not unreal.EditorAssetLibrary.save_loaded_asset(restored, False):
        raise RuntimeError("恢复后的动画保存失败")

    restored = unreal.EditorAssetLibrary.load_asset(destination_path)
    report = {"source": source_path, "destination": destination_path,
        "skeleton": restored.get_editor_property("skeleton").get_path_name(),
        "length": restored.get_play_length(),
        "lengthMatches": abs(restored.get_play_length() - source.get_play_length()) < 0.0001}
    if not report["lengthMatches"]:
        raise RuntimeError("恢复后的动画时长与源不一致")
    return json.dumps(report, ensure_ascii=False)


def replace_montage_references(montage_path, replacements_json):
    from BBBAssetWritePolicy import require_write_access

    montage = unreal.load_asset(montage_path)
    require_write_access(montage)
    replacements = {}
    for key, value in json.loads(replacements_json).items():
        asset = unreal.load_asset(value)
        if asset is None:
            raise RuntimeError("替换动画不存在 " + value)
        replacements[key] = asset
    slots = list(montage.get_editor_property("slot_anim_tracks"))
    count = 0
    for slot in slots:
        slot_name = str(slot.get_editor_property("slot_name"))
        track = slot.get_editor_property("anim_track")
        segments = list(track.get_editor_property("anim_segments"))
        for segment in segments:
            target = replacements.get("slot:" + slot_name)
            source = segment.get_editor_property("anim_reference")
            if target is None and source is not None:
                path = source.get_path_name().split(".")[0]
                target = replacements.get(path)
            if target is None:
                continue
            if source is not None and abs(source.get_play_length() - target.get_play_length()) > 0.0001:
                raise RuntimeError("替换动画时长不一致")
            segment.set_editor_property("anim_reference", target)
            count += 1
        track.set_editor_property("anim_segments", segments)
        slot.set_editor_property("anim_track", track)
    montage.set_editor_property("slot_anim_tracks", slots)
    if not unreal.EditorAssetLibrary.save_loaded_asset(montage, False):
        raise RuntimeError("蒙太奇保存失败")
    return json.dumps({"replaced": count})


def hold_tracks(animation_path, bone_names, source_frame, identity_transform):
    from BBBAssetWritePolicy import require_write_access

    animation = unreal.load_asset(animation_path)
    require_write_access(animation)
    count = animation.data_model_interface.get_number_of_keys()
    transform_curves = {str(name).casefold(): name for name in unreal.AnimationLibrary.get_animation_curve_names(animation, unreal.RawCurveTrackTypes.RCT_TRANSFORM)}
    float_curves = {str(name).casefold() for name in unreal.AnimationLibrary.get_animation_curve_names(animation, unreal.RawCurveTrackTypes.RCT_FLOAT)}
    if any(str(name).casefold() in transform_curves and str(name).casefold() in float_curves for name in bone_names):
        raise RuntimeError("目标骨骼与浮点曲线重名 禁止模糊删除")
    controller = animation.controller
    controller.open_bracket("固定指定骨骼轨道", False)
    try:
        for name in bone_names:
            values = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(animation, name)
            value = unreal.Transform() if identity_transform else values[min(source_frame, len(values) - 1)]
            # 固定骨骼时同时清除该骨骼的旧变换修正 其它曲线和通知保持不变
            curve = transform_curves.get(str(name).casefold())
            if curve is not None:
                unreal.AnimationLibrary.remove_curve(animation, curve, False)
                remaining = {str(item).casefold() for item in unreal.AnimationLibrary.get_animation_curve_names(animation, unreal.RawCurveTrackTypes.RCT_TRANSFORM)}
                if str(name).casefold() in remaining:
                    raise RuntimeError("固定骨骼的变换修正删除失败 " + str(name))
            if not controller.set_bone_track_keys(name, [value.translation] * count, [value.rotation] * count, [value.scale3d] * count, False):
                raise RuntimeError("固定骨骼轨道失败 " + name)
    finally:
        controller.close_bracket(False)
    if not unreal.EditorAssetLibrary.save_loaded_asset(animation, False):
        raise RuntimeError("动画保存失败")
    return json.dumps({"asset": animation_path, "bones": list(bone_names)})
