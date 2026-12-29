import json
import math
import unreal
from BBBAssetWritePolicy import require_asset_write

E = unreal.EditorAssetLibrary
A = unreal.AnimationLibrary


def _load(path, kind):
    value = unreal.load_asset(path)
    if not isinstance(value, kind):
        raise RuntimeError("资产类型错误 " + path)
    return value


def _curve(seq, name, values):
    identifier = unreal.AnimationCurveIdentifier()
    identifier.set_curve_identifier(name, unreal.RawCurveTrackTypes.RCT_FLOAT)
    if name.casefold() not in {str(k).casefold() for k in A.get_animation_curve_names(seq, unreal.RawCurveTrackTypes.RCT_FLOAT)}:
        if not seq.controller.add_curve(identifier, 4, False):
            raise RuntimeError("不能增加曲线 " + name)
    keys = []
    for i, value in enumerate(values):
        key = unreal.RichCurveKey()
        key.set_editor_property("time", seq.get_play_length() * i / (len(values) - 1))
        key.set_editor_property("value", float(value))
        key.set_editor_property("interp_mode", unreal.RichCurveInterpMode.RCIM_LINEAR)
        keys.append(key)
    if not seq.controller.set_curve_keys(identifier, keys, False):
        raise RuntimeError("曲线写入失败 " + name)


def _clip(seq, row):
    mode = row['mode']
    if mode not in ('cycle', 'stop', 'start', 'pivot', 'pose', 'idle', 'jump'):
        raise RuntimeError("未知动作类型")
    model = seq.data_model_interface
    frames = model.get_number_of_keys() - 1
    start, end = row.get('range', [0, frames])
    if row.get('uncut_keys') and frames == end - start:
        seq.controller.set_number_of_frames(unreal.FrameNumber(row['frames']), False)
        frames = model.get_number_of_keys() - 1
    if 'range' in row and frames != end - start:
        if frames != row['frames'] or not 0 <= start < end <= frames:
            raise RuntimeError("切片帧数不符 " + str([seq.get_name(), frames, start, end]))
        ctrl = seq.controller
        ctrl.open_bracket("截取有效动作", False)
        try:
            # 时间范围修改不会移动控制绑定的骨轨 先按原始区间采样再写入
            samples = {}
            for bone in model.get_bone_track_names():
                keys = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(seq, bone)
                if len(keys) != frames + 1:
                    raise RuntimeError("骨轨关键帧数错误 " + str(bone))
                samples[bone] = [keys[i] for i in range(start, end+1)]
            if end < frames:
                ctrl.resize_in_frames(unreal.FrameNumber(end), unreal.FrameNumber(end), unreal.FrameNumber(frames), False)
            if start > 0:
                ctrl.resize_in_frames(unreal.FrameNumber(end-start), unreal.FrameNumber(0), unreal.FrameNumber(start), False)
            for bone, keys in samples.items():
                if mode == 'cycle':
                    keys[-1] = keys[0]
                if not ctrl.set_bone_track_keys(bone, [k.translation for k in keys], [k.rotation for k in keys],
                                                [k.scale3d for k in keys], False):
                    raise RuntimeError("切片骨轨写入失败 " + str(bone))
        finally:
            ctrl.close_bracket(False)
        frames = model.get_number_of_keys() - 1
        if frames != end - start:
            raise RuntimeError("切片长度回读失败")
    if row.get('in_place'):
        seq.set_editor_properties({'enable_root_motion': False, 'force_root_lock': True,
                                   'root_motion_root_lock': unreal.RootMotionRootLock.ZERO,
                                   'loop': mode in ('idle', 'cycle')})
    if mode == 'pose':
        base = _load(row['base'], unreal.AnimSequence)
        if base == seq or base.get_editor_property('skeleton') != seq.get_editor_property('skeleton'):
            raise RuntimeError("加法基准不匹配")
        seq.set_editor_properties({'ref_pose_seq': base, 'ref_frame_index': 0,
                                   'ref_pose_type': unreal.AdditiveBasePoseType.ABPT_ANIM_FRAME,
                                   'additive_anim_type': unreal.AdditiveAnimationType.AAT_ROTATION_OFFSET_MESH_SPACE})
    if mode in ('pose', 'idle', 'jump'):
        return {'frames': frames, 'mode': mode}
    distance = []
    if mode != 'cycle':
        source = _load(row['motion'], unreal.AnimSequence)
        track = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(source, 'root')
        if not row.get('range'):
            start, end = 0, len(track) - 1
        if end >= len(track) or end <= start:
            raise RuntimeError("根轨范围不符")
        points = [(p.translation.x, p.translation.y) for p in track[start:end+1]]
        if mode == 'pivot':
            turn = min(range(len(points)), key=lambda i: math.hypot(*points[i]))
            if not 0 < turn < len(points)-1:
                raise RuntimeError("无法确定转折点 " + source.get_name())
        elif mode == 'stop':
            turn = next((i for i in range(len(points)) if all(math.dist(v, points[-1]) < 1.0 for v in points[i:])), len(points)-1)
        else:
            turn = 0
        # 以转折帧或制动结束帧为零 对齐不同采样率的原地片段
        dist = [0.0]
        for before, after in zip(points, points[1:]):
            dist.append(dist[-1] + max(0.0001, math.dist(before, after)))
        zero = dist[turn]
        for i in range(frames+1):
            k = i * (len(dist)-1) / frames
            j = min(int(k), len(dist)-2)
            distance.append(dist[j] + (dist[j+1]-dist[j]) * (k-j) - zero)
        if distance[-1] - distance[0] < 1.0:
            raise RuntimeError("根位移无效 " + source.get_name())
        settings = _load(row['compression'], unreal.AnimCurveCompressionSettings)
        seq.set_editor_property('curve_compression_settings', settings)
    options = unreal.AnimPoseEvaluationOptions()
    options.evaluation_type = unreal.AnimDataEvalType.RAW
    options.should_retarget = False
    heights = []
    for i in range(frames+1):
        pose = seq.get_anim_pose_at_frame(i, options)
        heights.append([pose.get_bone_pose(b, unreal.AnimPoseSpaces.WORLD).translation.z for b in ('foot_l', 'foot_r')])
    diff = [r-l for l, r in heights]
    if not all(math.isfinite(v) for v in diff):
        raise RuntimeError("脚部高度无效")
    peak = max(range(frames), key=lambda i: diff[i])
    trough = min(range(frames), key=lambda i: diff[i])
    phase = [((0.25 - peak / frames) % 1.0) + i / frames for i in range(frames+1)]
    if mode != 'cycle':
        phase = [0.25 if v > 0 else 0.75 for v in diff]
    seq.controller.open_bracket("距离和落脚相位", False)
    try:
        if distance:
            _curve(seq, 'Distance', distance)
        if mode == 'cycle' and row.get('speed', 0.0) > 0.0:
            _curve(seq, 'GroundSpeed', [row['speed'], row['speed']])
        _curve(seq, 'RightFootUp', diff)
        _curve(seq, 'StridePhase', phase)
    finally:
        seq.controller.close_bracket(False)
    if mode == 'cycle' and row.get('markers'):
        names = {str(name) for name in A.get_animation_notify_track_names(seq)}
        if 'Support' in names:
            A.remove_animation_notify_track(seq, 'Support')
        A.add_animation_notify_track(seq, 'Support')
        for label, frame in [('LeftPlant', peak), ('RightPlant', trough)]:
            A.add_animation_sync_marker(seq, label, seq.get_play_length()*frame/frames, 'Support')
    return {'frames': frames, 'mode': mode, 'support': [peak, trough], 'distance': [round(distance[0], 2), round(distance[-1], 2)] if distance else []}


def _configure_set(asset, row):
    expected = {}
    for name, value in row['fields'].items():
        if isinstance(value, dict):
            direction = asset.get_editor_property(name)
            for key, path in value.items():
                direction.set_editor_property(key, _load(path, unreal.AnimSequence))
            asset.set_editor_property(name, direction)
            expected[name] = value
        elif isinstance(value, str):
            asset.set_editor_property(name, _load(value, unreal.AnimationAsset))
            expected[name] = value
        else:
            asset.set_editor_property(name, value)
            expected[name] = value
    for name, value in expected.items():
        actual = asset.get_editor_property(name)
        if isinstance(value, dict):
            if any(actual.get_editor_property(k).get_path_name().split('.')[0] != v for k, v in value.items()):
                raise RuntimeError("方向引用回读不一致 " + name)
        elif isinstance(value, str):
            if actual.get_path_name().split('.')[0] != value:
                raise RuntimeError("资产引用回读不一致 " + name)
        elif abs(actual - value) > 0.001:
            raise RuntimeError("参数回读不一致 " + name)
    return {'fields': len(expected)}


def run(paths, recipe):
    """根据显式的目标列表写入并验证地面动画 不推断输出包名。"""
    paths = [str(p) for p in paths]
    if isinstance(recipe, str):
        recipe = json.loads(recipe)
    rows = recipe['rows']
    if not 0 < len(paths) <= 32 or len(paths) != len(set(paths)) or len(rows) != len(paths):
        raise RuntimeError("每批需一至三十二个互不重复的目标及对应配置")
    if any(not p.startswith('/Game/_Project/') or '..' in p or '.' in p for p in paths):
        raise RuntimeError("只接受自有资产包")
    action = recipe['action']
    existing = [_load(p, unreal.Object) if E.does_asset_exist(p) else None for p in paths]
    if action != 'aim' and not all(existing):
        raise RuntimeError("目标不存在 " + str([p for p, obj in zip(paths, existing) if not obj]))
    require_asset_write([v for v in existing if v], [p for p, obj in zip(paths, existing) if not obj])
    result = []
    for path, obj, row in zip(paths, existing, rows):
        if obj:
            obj.modify()
        if action == 'clip' and isinstance(obj, unreal.AnimSequence):
            report = _clip(obj, row)
        elif action == 'set' and isinstance(obj, unreal.DataAsset):
            report = _configure_set(obj, row)
        elif action == 'aim':
            samples = [_load(p, unreal.AnimSequence) for p in row['samples']]
            if len(samples) not in (9, 15):
                raise RuntimeError("网格必须为三行三列或三行五列")
            if not obj:
                factory = unreal.AimOffsetBlendSpaceFactoryNew()
                factory.set_editor_property('target_skeleton', samples[0].get_editor_property('skeleton'))
                folder, name = path.rsplit('/', 1)
                obj = unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, folder, unreal.AimOffsetBlendSpace, factory)
            if not unreal.BBBAnimationGraphEditorLibrary.configure_aim_offset9_way(obj, samples):
                raise RuntimeError("瞄准偏移网格写入失败")
            if len(obj.get_editor_property('sample_data')) != len(samples):
                raise RuntimeError("瞄准偏移样本数错误")
            report = {'samples': len(samples)}
        elif action == 'graph' and isinstance(obj, unreal.AnimBlueprint):
            if not row.get('compile_only'):
                status = unreal.BBBAnimationGraphEditorLibrary.configure_grounded_graph(obj, row['layer'])
                if status != ('Layer' if row['layer'] else 'Grounded'):
                    raise RuntimeError("构图失败 " + status)
            unreal.BlueprintEditorLibrary.compile_blueprint(obj)
            if obj.get_editor_property('status') != unreal.BlueprintStatus.BS_UP_TO_DATE:
                raise RuntimeError("蓝图编译失败 " + str(obj.get_editor_property('status')))
            report = {'compiled': True}
        else:
            raise RuntimeError("操作和资产类型不符 " + path)
        if not E.save_loaded_asset(obj, False) or E.load_asset(path) != obj:
            raise RuntimeError("资产保存回读失败 " + path)
        if action == 'clip' and report.get('distance'):
            curves = {str(k).casefold() for k in A.get_animation_curve_names(obj, unreal.RawCurveTrackTypes.RCT_FLOAT)}
            if not {'distance', 'rightfootup', 'stridephase'}.issubset(curves):
                raise RuntimeError("曲线回读失败 " + path)
        result.append(dict(report, asset=path))
    return json.dumps({'saved': paths, 'verified': result}, ensure_ascii=False)
