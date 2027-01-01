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


def _remove_curve(seq, name):
    identifier = unreal.AnimationCurveIdentifier()
    identifier.set_curve_identifier(name, unreal.RawCurveTrackTypes.RCT_FLOAT)
    return bool(seq.controller.remove_curve(identifier, False))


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


def _foot_pose(seq):
    # 烘焙骨盆相对脚掌位置 运行时从已混合的曲线取值
    options = unreal.AnimPoseEvaluationOptions()
    options.evaluation_type = unreal.AnimDataEvalType.RAW
    options.should_retarget = False
    paths = [[], []]
    wrists = []
    frames = seq.data_model_interface.get_number_of_keys()
    for i in range(frames):
        pose = seq.get_anim_pose_at_frame(i, options)
        def at(name):
            return pose.get_bone_pose(name, unreal.AnimPoseSpaces.WORLD).translation
        center = at('pelvis')
        for path, name in zip(paths, ('ball_l', 'ball_r')):
            point = at(name) - center
            path.append((point.x, point.y, point.z))
        if i in (0, frames // 2, frames-1):
            point = at('hand_r') - center
            wrists.append([round(v, 2) for v in (point.x, point.y, point.z)])
    if frames < 2 or not all(math.isfinite(v) for path in paths for p in path for v in p):
        raise RuntimeError('脚掌坐标无效')
    seq.controller.open_bracket("双脚相对骨盆位置", False)
    try:
        for path, side in zip(paths, ('L', 'R')):
            for index, axis in enumerate('XYZ'):
                _curve(seq, 'Ball' + side + axis, [point[index] for point in path])
    finally:
        seq.controller.close_bracket(False)
    return {'keys': frames, 'wrist': wrists}


def _clip(seq, row):
    mode = row['mode']
    if mode == 'feet':
        return _foot_pose(seq)
    if mode == 'turn':
        source = _load(row['motion'], unreal.AnimSequence)
        return json.loads(unreal.BBBBiomechanicsRecorder.extract_real_turn_yaw_curve(source, seq))
    if mode == 'stop_settle':
        # 按原动画根位移与目标 Idle 姿势误差自动计算精准切片区间，再走标准 stop 曲线烘焙
        idle = _load(row['idle_clip'], unreal.AnimSequence)
        src = _load(row['motion'], unreal.AnimSequence)
        n = seq.data_model_interface.get_number_of_keys()
        dt = seq.get_play_length() / max(n - 1, 1)
        opts = unreal.AnimPoseEvaluationOptions()
        opts.evaluation_type = unreal.AnimDataEvalType.RAW
        opts.should_retarget = False
        idle_pose = idle.get_anim_pose_at_frame(0, opts)
        ip = idle_pose.get_bone_pose('pelvis', unreal.AnimPoseSpaces.WORLD).translation
        ifl = idle_pose.get_bone_pose('foot_l', unreal.AnimPoseSpaces.WORLD).translation
        ifr = idle_pose.get_bone_pose('foot_r', unreal.AnimPoseSpaces.WORLD).translation
        idle_spread = math.hypot(ifl.x - ifr.x, ifl.y - ifr.y)
        track = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(src, 'root')
        end_r = track[-1].translation
        f_start = next((i for i in range(len(track)) if math.hypot(track[i].translation.x - end_r.x, track[i].translation.y - end_r.y) <= 185.0), 0)
        f_end = n - 1
        for i in range(min(f_start + 15, n - 1), n):
            p = seq.get_anim_pose_at_frame(i, opts)
            pel = p.get_bone_pose('pelvis', unreal.AnimPoseSpaces.WORLD).translation
            fl = p.get_bone_pose('foot_l', unreal.AnimPoseSpaces.WORLD).translation
            fr = p.get_bone_pose('foot_r', unreal.AnimPoseSpaces.WORLD).translation
            rdist = math.hypot(track[min(i, len(track) - 1)].translation.x - end_r.x, track[min(i, len(track) - 1)].translation.y - end_r.y)
            if rdist < 1.0 and abs(math.hypot(fl.x - fr.x, fl.y - fr.y) - idle_spread) < 1.8 and math.hypot(pel.x - ip.x, pel.y - ip.y) < 3.5:
                f_end = min(n - 1, i + int(round(0.15 / dt)))
                break
        row = dict(row, mode='stop', frames=n - 1, range=[f_start, f_end], in_place=True, foot_pose=True)
        mode = 'stop'
    if mode == 'cycle':
        direction = row.get('direction', [])
        if len(direction) != 2 or not math.isfinite(math.hypot(*direction)) or math.hypot(*direction) <= 0.0001:
            raise RuntimeError("循环需要骨架空间平面方向")
        if not math.isfinite(row.get('speed', 0)) or row.get('speed', 0) <= 0:
            raise RuntimeError("循环需要参考速度")
    if mode not in ('cycle', 'stop', 'start', 'pivot', 'pose', 'idle', 'jump'):
        raise RuntimeError("未知动作类型")
    model = seq.data_model_interface
    frames = model.get_number_of_keys() - 1
    start, end = row.get('range', [0, frames])
    take = _load(row['source_clip'], unreal.AnimSequence) if row.get('source_clip') else seq
    if take != seq:
        full = take.data_model_interface
        if ('range' not in row or take.get_skeleton() != seq.get_skeleton()
                or full.get_frame_rate() != model.get_frame_rate()
                or set(full.get_bone_track_names()) != set(model.get_bone_track_names())
                or take.get_editor_property("additive_anim_type") != seq.get_editor_property("additive_anim_type")
                or A.get_animation_notify_events(seq) or A.get_animation_sync_markers(seq)):
            raise RuntimeError("重切需要同骨架同轨道同帧率原片及无通知和标记的目标")
    if 'range' in row and (take != seq or frames != end - start):
        source_frames = take.data_model_interface.get_number_of_keys() - 1
        if source_frames != row['frames'] or not 0 <= start < end <= source_frames:
            raise RuntimeError("切片帧数不符 " + str([seq.get_name(), source_frames, start, end]))
        ctrl = seq.controller
        ctrl.open_bracket("截取有效动作", False)
        try:
            # 时间范围修改不会移动控制绑定的骨轨 先按原始区间采样再写入
            samples = {}
            for bone in model.get_bone_track_names():
                keys = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(take, bone)
                if len(keys) != source_frames + 1:
                    raise RuntimeError("骨轨关键帧数错误 " + str(bone))
                samples[bone] = [keys[i] for i in range(start, end+1)]
            if take != seq:
                if frames != end - start:
                    ctrl.set_number_of_frames(unreal.FrameNumber(end - start), False)
            else:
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
    # 脚掌轨迹先去掉源动画根平移 再按角色实际使用的方向与路程还原到地面
    duration = seq.get_play_length()
    if mode == 'cycle':
        length = math.hypot(*direction)
        axis = [v / length for v in direction]
        travel = [duration * row['speed'] * i / frames for i in range(frames+1)]
    else:
        origin = points[turn] if mode == 'pivot' else points[0]
        offset = [a - b for a, b in zip(points[-1], origin)]
        length = math.hypot(*offset)
        if length < 0.001:
            raise RuntimeError('缺少根位移方向')
        axis = [v / length for v in offset]
        travel = distance
    feet = [[], []]
    heights = []
    for i in range(frames+1):
        pose = seq.get_anim_pose_at_frame(i, options)
        def bone(name):
            return pose.get_bone_pose(name, unreal.AnimPoseSpaces.WORLD).translation
        root = bone('root')
        heights.append([bone('foot_l').z, bone('foot_r').z])
        for path, name in zip(feet, ('ball_l', 'ball_r')):
            toe = bone(name)
            path.append((toe.x - root.x, toe.y - root.y, toe.z - root.z))
    diff = [r-l for l, r in heights]
    speeds = [[], []]
    for path, speed in zip(feet, speeds):
        for i in range(frames+1):
            left, right = max(0, i-1), min(frames, i+1)
            delta = travel[right] - travel[left]
            if mode == 'pivot' and i * (len(points)-1) < turn * frames:
                delta = -delta
            velocity = [path[right][d] - path[left][d] + delta * v for d, v in enumerate((*axis, 0))]
            speed.append(math.hypot(*velocity) * frames / ((right - left) * duration))
        if mode == 'cycle':
            speed[0] = speed[-1] = (speed[0] + speed[-1]) * 0.5

    # 以摆动脚经过支撑脚为四分之一周期 侧移时扣除两脚本身的站距
    stride = [sum((r[d] - l[d]) * v for d, v in enumerate(axis)) for l, r in zip(*feet)]
    if mode == 'cycle':
        # 取一阶谐波的相位 避免脚尖离地峰值滞后于换脚时刻
        sine = sum(v * math.sin(math.tau * i / frames) for i, v in enumerate(stride[:-1]))
        cosine = sum(v * math.cos(math.tau * i / frames) for i, v in enumerate(stride[:-1]))
        first = (math.atan2(sine, -cosine) / math.tau) % 1.0
        phase = [first + i / frames for i in range(frames+1)]
    else:
        center = (min(stride) + max(stride)) * 0.5 if abs(axis[0]) > 0.9 else 0.0
        phase = []
        # 相位角由步幅和沿行进方向的两脚相对速度确定
        angular_speed = max(abs(b - a) for a, b in zip(stride, stride[1:])) * frames / duration / max(1, (max(stride) - min(stride)) * 0.5)
        for i, value in enumerate(stride):
            left, right = max(0, i-1), min(frames, i+1)
            velocity = (stride[right] - stride[left]) * frames / ((right - left) * duration)
            angle = math.atan2(velocity, (center - value) * angular_speed) / math.tau
            phase.append(angle + (round(phase[-1] - angle) if phase else 1))
    if not all(math.isfinite(v) for keys in (*speeds, diff, phase) for v in keys):
        raise RuntimeError("脚掌曲线无效")
    peak = min(range(frames), key=lambda i: abs((phase[i] + 0.25) % 1 - 0.5))
    trough = min(range(frames), key=lambda i: abs((phase[i] - 0.25) % 1 - 0.5))
    seq.controller.open_bracket("距离和落脚相位", False)
    try:
        if distance:
            _curve(seq, 'Distance', distance)
        if mode == 'cycle' and row.get('speed', 0.0) > 0.0:
            _curve(seq, 'GroundSpeed', [row['speed'], row['speed']])
        _curve(seq, 'FootSpeed_L', speeds[0])
        _curve(seq, 'FootSpeed_R', speeds[1])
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
    return {'frames': frames, 'mode': mode, 'plants': [sum(v < 55 for v in side) for side in speeds], 'support': [peak, trough], 'distance': [round(distance[0], 2), round(distance[-1], 2)] if distance else []}


def _motion_sequence(seq, row):
    """把动作探针输出写入独立的正式序列 可按时间采样校正根骨直系轨道。"""
    source = _load(row.get('source', seq.get_path_name()), unreal.AnimSequence)
    if seq.get_skeleton() != source.get_skeleton():
        raise RuntimeError('原片与目标骨架不同')
    preview = _load(row['preview_mesh'], unreal.SkeletalMesh) if row.get('preview_mesh') else None
    if preview and preview.get_editor_property('skeleton') != seq.get_skeleton():
        raise RuntimeError('预览网格与序列骨架不同')
    curves = row.get('curves', {})
    if any(not name or len(samples) < 2 or not all(math.isfinite(v) for v in samples)
           for name, samples in curves.items()):
        raise RuntimeError('曲线名或采样不是有效数值')
    frames = source.data_model_interface.get_number_of_keys()
    key = row.get('hold_frame')
    if key is not None and (not isinstance(key, int) or not 0 <= key < frames or seq == source):
        raise RuntimeError('固定姿势需要独立目标与有效帧')
    correction = row.get('yaw_correction')
    if any(not label or not 0.0 <= fraction < 1.0 for label, fraction in row.get('markers', [])):
        raise RuntimeError('接触标记需要名称和一个周期内的相位')
    if correction is not None and (key is not None or seq == source or len(correction) != frames or not all(math.isfinite(v) for v in correction)):
        raise RuntimeError('骨盆校正必须由原片逐帧生成')
    if row.get('in_place', True):
        seq.set_editor_properties({'enable_root_motion': False, 'force_root_lock': True,
                                   'root_motion_root_lock': unreal.RootMotionRootLock.ZERO,
                                   'loop': bool(row.get('loop'))})
    if row.get('base'):
        base = _load(row['base'], unreal.AnimSequence)
        if base == seq or base.get_skeleton() != seq.get_skeleton():
            raise RuntimeError('加法基准必须是同骨架的独立序列')
        kind = (unreal.AdditiveAnimationType.AAT_LOCAL_SPACE_BASE if row.get('local_space')
                else unreal.AdditiveAnimationType.AAT_ROTATION_OFFSET_MESH_SPACE)
        seq.set_editor_properties({'ref_pose_seq': base, 'ref_frame_index': 0,
                                   'ref_pose_type': unreal.AdditiveBasePoseType.ABPT_ANIM_FRAME,
                                   'additive_anim_type': kind})
    if preview:
        seq.set_preview_skeletal_mesh(preview)
    if row.get('compression'):
        seq.set_editor_property('curve_compression_settings', _load(row['compression'], unreal.AnimCurveCompressionSettings))
    ctrl = seq.controller
    ctrl.open_bracket('写入动作采样与接触数据', False)
    try:
        if key is not None or correction:
            bones = list(source.data_model_interface.get_bone_track_names())
            if key is not None:
                ctrl.set_number_of_frames(unreal.FrameNumber(value=1), False)
            for bone in bones:
                # 修正去根后仍存在的身体转角 骨架的多个根级子树使用同一份变换
                if correction and str(bone) not in row.get('root_children', ('pelvis', 'ik_foot_root', 'ik_hand_root')):
                    continue
                keys = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(source, bone)
                if len(keys) != frames:
                    raise RuntimeError('源骨轨采样数异常 ' + str(bone))
                if key is not None:
                    keys = [keys[key], keys[key]]
                positions = [v.translation for v in keys]
                rotations = [v.rotation for v in keys]
                if correction:
                    for i, angle in enumerate(correction):
                        yaw = math.radians(angle)
                        c, s = math.cos(yaw), math.sin(yaw)
                        v, q = positions[i], rotations[i]
                        positions[i] = unreal.Vector(c*v.x - s*v.y, s*v.x + c*v.y, v.z)
                        a, b = math.sin(yaw / 2), math.cos(yaw / 2)
                        rotations[i] = unreal.Quat(b*q.x - a*q.y, b*q.y + a*q.x, b*q.z + a*q.w, b*q.w - a*q.z)
                if not ctrl.set_bone_track_keys(bone, positions, rotations, [v.scale3d for v in keys], False):
                    raise RuntimeError('骨轨写入失败 ' + str(bone))
        for name, samples in curves.items():
            _curve(seq, name, samples)
    finally:
        ctrl.close_bracket(False)
    if 'markers' in row:
        names = {str(name) for name in A.get_animation_notify_track_names(seq)}
        if 'Support' in names:
            A.remove_animation_notify_track(seq, 'Support')
        A.add_animation_notify_track(seq, 'Support')
        for label, fraction in row['markers']:
            A.add_animation_sync_marker(seq, label, seq.get_play_length()*fraction, 'Support')
        if len(A.get_animation_sync_markers(seq)) < len(row['markers']):
            raise RuntimeError('接触标记回读失败')
    if key is not None and seq.data_model_interface.get_number_of_keys() != 2:
        raise RuntimeError('冲量姿势长度错误')
    if row.get('base') and seq.get_editor_property('ref_pose_seq') != base:
        raise RuntimeError('加法基准回读失败')
    existing = {str(n).casefold() for n in A.get_animation_curve_names(seq, unreal.RawCurveTrackTypes.RCT_FLOAT)}
    if any(n.casefold() not in existing for n in curves):
        raise RuntimeError('动作曲线回读失败')
    return {'curves': len(curves), 'markers': len(A.get_animation_sync_markers(seq)),
            'keys': seq.data_model_interface.get_number_of_keys(), 'length': seq.get_play_length()}


def _motion_montage(obj, row):
    """按真实接触时刻重排一个槽位的片段 复用模板中的声音和显示通知实例。"""
    seq = _load(row['sequence'], unreal.AnimSequence)
    if obj.get_skeleton() != seq.get_skeleton():
        raise RuntimeError('蒙太奇与片段骨架不同')
    slot = str(row['slot'])
    slots = list(obj.get_editor_property('slot_anim_tracks'))
    if len(slots) != 1 or str(slots[0].get_editor_property('slot_name')) != slot:
        raise RuntimeError('需要匹配的单一槽位模板')
    anchors = row.get('anchors', [[0.0, 0.0], [seq.get_play_length(), seq.get_play_length()]])
    if (len(anchors) < 2 or anchors[0] != [0, 0] or abs(anchors[-1][0] - seq.get_play_length()) > 0.0001
            or any(not math.isfinite(x) for point in anchors for x in point)
            or any(b[0] <= a[0] or b[1] <= a[1] for a, b in zip(anchors, anchors[1:]))):
        raise RuntimeError('时间锚点必须覆盖原片并严格递增')
    starts, ends, rates = [], [], []
    for a, b in zip(anchors, anchors[1:]):
        starts.append(a[0])
        ends.append(b[0])
        rates.append((b[0] - a[0]) / (b[1] - a[1]))
    length = anchors[-1][1]
    trigger = float(row.get('out_trigger', 0.0))
    if not 0.0 <= trigger <= min(length, float(row.get('out', 0.08))):
        raise RuntimeError('退出触发时间必须位于淡出区间内')
    tracks = list(A.get_animation_notify_track_names(obj))
    retain = []
    for name, timings in row.get('retain', {}).items():
        events = list(A.get_animation_notify_events_for_track(obj, name))
        if len(events) != len(timings):
            raise RuntimeError('通知数量与模板不符 ' + name)
        for event, times in zip(events, timings):
            state = event.get_editor_property('notify_state_class')
            notify = state or event.get_editor_property('notify')
            if (not notify or len(times) != (2 if state else 1) or not all(math.isfinite(t) for t in times)
                    or (state and times[-1] <= times[0]) or times[0] < 0 or times[-1] > length + 0.00001):
                raise RuntimeError('模板通知无效 ' + name)
            retain.append((name, times, notify, state is not None))
    additions = []
    for name, class_path, start, end in row.get('states', []):
        if not class_path.startswith('/Script/ABBB_Evac.') or not 0 <= start < end <= length + 0.00001:
            raise RuntimeError('动作通知类型或区间无效')
        notify_class = unreal.load_class(None, class_path)
        if not notify_class:
            raise RuntimeError('动作通知类不存在 ' + class_path)
        additions.append((name, notify_class, start, end))
    for name in tracks:
        A.remove_animation_notify_events_by_track(obj, name)
    result = json.loads(unreal.BBBAssetRepairEditorLibrary.configure_action_montage(
        obj, [seq]*len(starts), starts, ends, rates, -1, float(row.get('in', 0.1)), float(row.get('out', 0.08))))
    if not result.get('success') or abs(obj.get_play_length()-length) > 0.0001:
        raise RuntimeError('动作时间轴写入失败 ' + str(result))
    obj.set_editor_property('blend_out_trigger_time', trigger)
    wanted = set(row.get('retain', {})) | {a[0] for a in additions}
    for name in tracks:
        if str(name) not in wanted and str(name) != '1':
            A.remove_animation_notify_track(obj, name)
    existing = {str(t) for t in A.get_animation_notify_track_names(obj)}
    for name in sorted(wanted - existing):
        A.add_animation_notify_track(obj, name)
    for name, times, notify, is_state in retain:
        if is_state:
            A.add_animation_notify_state_event_object(obj, times[0], times[1]-times[0], notify, name)
        else:
            A.add_animation_notify_event_object(obj, times[0], notify, name)
    for name, notify_class, start, end in additions:
        A.add_animation_notify_state_event(obj, name, start, end-start, notify_class)
    for name, _, notify, _ in retain:
        if not unreal.BBBBlueprintEditorLibrary.set_animation_notify_instance_track(obj, notify, name):
            raise RuntimeError('通知轨道分配失败 ' + name)
    for name in wanted:
        count = sum(t == name for t, _, _, _ in retain + additions)
        if len(A.get_animation_notify_events_for_track(obj, name)) != count:
            raise RuntimeError('通知轨道回读不一致 ' + name)
    result = json.loads(unreal.BBBHandPoseLayerEditorLibrary.inspect_animation_notify_timing(obj))['events']
    expected = sorted([(t[0], t[-1]) for _, t, _, _ in retain] + [(s, e) for _, _, s, e in additions])
    actual = sorted((ev['nativeTriggerTime'], ev['nativeEndTriggerTime'] if ev['nativeDuration'] > 0.0 else ev['nativeTriggerTime'])
                    for ev in result)
    if len(actual) != len(expected) or any(abs(a-c) > 0.002 or abs(b-d) > 0.002
                                            for (a, b), (c, d) in zip(actual, expected)):
        raise RuntimeError('动作通知回读不一致 ' + str((expected, actual)))
    return {'slot': slot, 'segments': len(starts), 'length': obj.get_play_length(), 'events': actual}


def _configure_set(asset, row):
    expected = {}
    for name, value in row['fields'].items():
        if isinstance(value, dict):
            direction = asset.get_editor_property(name)
            try:
                for key, path in value.items():
                    direction.set_editor_property(key, _load(path, unreal.AnimSequence))
            except Exception:
                parts = []
                for key, path in value.items():
                    camel = ''.join(w.capitalize() for w in key.split('_'))
                    loaded = _load(path, unreal.AnimSequence)
                    parts.append(f'{camel}="{loaded.get_path_name()}"')
                direction.import_text('(' + ','.join(parts) + ')')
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


def _unwrap_root_yaw_deg(track):
    """连续解包根骨每帧相对首帧的偏航角（右正左负，度）。"""
    if not track:
        return []
    yaws = [0.0]
    prev = float(track[0].rotation.rotator().yaw)
    for t in track[1:]:
        cur = float(t.rotation.rotator().yaw)
        delta = (cur - prev + 180.0) % 360.0 - 180.0
        yaws.append(yaws[-1] + delta)
        prev = cur
    return yaws


def _bake_sprint_clip(seq, row, compression=None):
    """为冲刺周期、弧线、转身起步与急停烘焙完整运行曲线并回读速度参数。"""
    kind = row['kind']
    model = seq.data_model_interface
    keys_count = model.get_number_of_keys()
    frames = max(keys_count - 1, 1)
    duration = max(seq.get_play_length(), 1e-4)
    dt = duration / frames

    seq.set_editor_properties({
        'enable_root_motion': False,
        'force_root_lock': True,
        'root_motion_root_lock': unreal.RootMotionRootLock.ZERO,
        'loop': kind in ('cycle', 'curve'),
    })
    if compression is not None:
        seq.set_editor_property('curve_compression_settings', compression)

    motion_path = row.get('motion')
    motion_seq = _load(motion_path, unreal.AnimSequence) if motion_path else None
    track = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(motion_seq, 'root') if motion_seq else []

    measured_speed = float(row.get('speed', 0.0))
    measured_yaw_rate = float(row.get('yaw_rate', 0.0))
    distance = []
    turn_yaw = []
    brake_window = []
    travel = [0.0] * (frames + 1)
    axis = [0.0, 1.0]

    if track and len(track) >= 2:
        pts = [(p.translation.x, p.translation.y) for p in track]
        m_dur = max(motion_seq.get_play_length(), 1e-4)
        seg = [0.0]
        for a, b in zip(pts, pts[1:]):
            seg.append(seg[-1] + math.dist(a, b))
        total_dist = seg[-1]
        if kind in ('cycle', 'curve') and measured_speed <= 0.0:
            measured_speed = total_dist / m_dur
        if kind == 'curve':
            yaws = _unwrap_root_yaw_deg(track)
            if measured_yaw_rate <= 0.0:
                measured_yaw_rate = abs(yaws[-1] - yaws[0]) / m_dur
        if kind == 'turn_start':
            yaws = _unwrap_root_yaw_deg(track)
            target_angle = float(row.get('angle', yaws[-1]))
            # 按标定角符号对齐连续偏航角（右正左负）
            sign = 1.0 if (target_angle == 0.0 or yaws[-1] * target_angle >= 0.0) else -1.0
            for i in range(frames + 1):
                k = i * (len(yaws) - 1) / frames
                j = min(int(k), len(yaws) - 2)
                turn_yaw.append(sign * (yaws[j] + (yaws[j + 1] - yaws[j]) * (k - j)))
        if kind in ('start', 'turn_start', 'stop'):
            end_pt = pts[-1]
            stop_idx = next((i for i in range(len(pts)) if all(math.dist(v, end_pt) < 1.5 for v in pts[i:])), len(pts) - 1) if kind == 'stop' else 0
            zero = seg[stop_idx]
            for i in range(frames + 1):
                k = i * (len(seg) - 1) / frames
                j = min(int(k), len(seg) - 2)
                distance.append(seg[j] + (seg[j + 1] - seg[j]) * (k - j) - zero)
            travel = distance
            dx, dy = pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1]
            nrm = math.hypot(dx, dy)
            if nrm > 1e-3:
                axis = [dx / nrm, dy / nrm]
    else:
        if kind in ('cycle', 'curve') and measured_speed <= 0.0:
            # 若无 Root_Motion 源则尝试回读已有 GroundSpeed 曲线
            if 'groundspeed' in {str(k).casefold() for k in A.get_animation_curve_names(seq, unreal.RawCurveTrackTypes.RCT_FLOAT)}:
                existing_times, existing_vals = A.get_float_keys(seq, 'GroundSpeed')
                if existing_vals:
                    measured_speed = float(sum(existing_vals) / len(existing_vals))
        if kind in ('start', 'stop') and 'distance' in {str(k).casefold() for k in A.get_animation_curve_names(seq, unreal.RawCurveTrackTypes.RCT_FLOAT)}:
            _, dvals = A.get_float_keys(seq, 'Distance')
            if len(dvals) >= 2:
                for i in range(frames + 1):
                    k = i * (len(dvals) - 1) / frames
                    j = min(int(k), len(dvals) - 2)
                    distance.append(float(dvals[j] + (dvals[j + 1] - dvals[j]) * (k - j)))
                travel = distance

    if kind in ('cycle', 'curve'):
        if measured_speed <= 1.0:
            raise RuntimeError('无法确定冲刺循环参考速度 ' + seq.get_name())
        travel = [duration * measured_speed * i / frames for i in range(frames + 1)]
        axis = [0.0, 1.0]

    options = unreal.AnimPoseEvaluationOptions()
    options.evaluation_type = unreal.AnimDataEvalType.RAW
    options.should_retarget = False

    ball_rel = [[], []]
    feet = [[], []]
    heights = []
    for i in range(frames + 1):
        pose = seq.get_anim_pose_at_frame(i, options)
        def _pos(name):
            return pose.get_bone_pose(name, unreal.AnimPoseSpaces.WORLD).translation
        pelvis = _pos('pelvis')
        root = _pos('root')
        heights.append([_pos('foot_l').z, _pos('foot_r').z])
        for bp, fp, name in zip(ball_rel, feet, ('ball_l', 'ball_r')):
            b = _pos(name)
            bp.append((b.x - pelvis.x, b.y - pelvis.y, b.z - pelvis.z))
            fp.append((b.x - root.x, b.y - root.y, b.z - root.z))

    speeds = [[], []]
    for path, out in zip(feet, speeds):
        for i in range(frames + 1):
            l_i, r_i = max(0, i - 1), min(frames, i + 1)
            delta = travel[r_i] - travel[l_i]
            vel = [path[r_i][d] - path[l_i][d] + delta * v for d, v in enumerate((*axis, 0.0))]
            out.append(math.hypot(*vel) / max((r_i - l_i) * dt, 1e-4))
        if kind in ('cycle', 'curve'):
            out[0] = out[-1] = 0.5 * (out[0] + out[-1])

    stride = [sum((r[d] - l[d]) * v for d, v in enumerate(axis)) for l, r in zip(*feet)]
    if kind in ('cycle', 'curve'):
        sine = sum(v * math.sin(math.tau * i / frames) for i, v in enumerate(stride[:-1]))
        cosine = sum(v * math.cos(math.tau * i / frames) for i, v in enumerate(stride[:-1]))
        first = (math.atan2(sine, -cosine) / math.tau) % 1.0
        phase = [first + i / frames for i in range(frames + 1)]
    else:
        span = max(max(stride) - min(stride), 1.0)
        center = 0.5 * (min(stride) + max(stride))
        ang_spd = max(abs(b - a) for a, b in zip(stride, stride[1:])) / max(dt * span * 0.5, 1e-4)
        phase = []
        for i, val in enumerate(stride):
            l_i, r_i = max(0, i - 1), min(frames, i + 1)
            vel = (stride[r_i] - stride[l_i]) / max((r_i - l_i) * dt, 1e-4)
            ang = math.atan2(vel, (center - val) * ang_spd) / math.tau
            phase.append(ang + (round(phase[-1] - ang) if phase else 1.0))

    phase_x = [math.cos(math.tau * p) for p in phase]
    phase_y = [math.sin(math.tau * p) for p in phase]
    diff = [r - l for l, r in heights]

    if kind == 'stop':
        # 正值表示可切入制动窗，0 为末段收脚过渡，负值表示双脚已稳停（退出 Stop）
        rem = [abs(v) for v in distance] if distance else [0.0] * (frames + 1)
        settle_idx = frames
        for i in range(frames + 1):
            if rem[i] < 2.0 and speeds[0][i] < 28.0 and speeds[1][i] < 28.0:
                if i >= int(frames * 0.25):
                    settle_idx = i
                    break
        entry_end = max(1, min(settle_idx - max(2, int(round(0.18 / dt))), int(frames * 0.72)))
        for i in range(frames + 1):
            if i <= entry_end and rem[i] > 8.0:
                brake_window.append(1.0)
            elif i < settle_idx:
                brake_window.append(0.0)
            else:
                brake_window.append(-1.0)

    seq.controller.open_bracket('烘焙冲刺完整曲线', False)
    try:
        for path, side in zip(ball_rel, ('L', 'R')):
            for axis_i, axis_name in enumerate('XYZ'):
                _curve(seq, 'Ball' + side + axis_name, [pt[axis_i] for pt in path])
        _curve(seq, 'FootSpeed_L', speeds[0])
        _curve(seq, 'FootSpeed_R', speeds[1])
        _curve(seq, 'RightFootUp', diff)
        _curve(seq, 'StridePhase', phase)
        _curve(seq, 'FootPhaseX', phase_x)
        _curve(seq, 'FootPhaseY', phase_y)
        if kind in ('cycle', 'curve'):
            _curve(seq, 'GroundSpeed', [measured_speed, measured_speed])
        if distance:
            _curve(seq, 'Distance', distance)
        if brake_window:
            _curve(seq, 'BrakeWindow', brake_window)
        if turn_yaw:
            _curve(seq, 'TurnYaw', turn_yaw)
        if 'carry_grip' in row:
            cg = float(row['carry_grip'])
            _curve(seq, 'CarryGrip', [cg, cg])
    finally:
        seq.controller.close_bracket(False)

    if kind in ('cycle', 'curve'):
        peak = min(range(frames), key=lambda i: abs((phase[i] + 0.25) % 1.0 - 0.5))
        trough = min(range(frames), key=lambda i: abs((phase[i] - 0.25) % 1.0 - 0.5))
        names = {str(name) for name in A.get_animation_notify_track_names(seq)}
        if 'Support' in names:
            A.remove_animation_notify_track(seq, 'Support')
        A.add_animation_notify_track(seq, 'Support')
        for label, fr in [('LeftPlant', peak), ('RightPlant', trough)]:
            A.add_animation_sync_marker(seq, label, duration * fr / frames, 'Support')

    if not E.save_loaded_asset(seq, False):
        raise RuntimeError('冲刺序列保存失败 ' + seq.get_path_name())
    return {
        'asset': seq.get_path_name().split('.')[0],
        'kind': kind,
        'frames': frames,
        'length': round(duration, 3),
        'speed': round(measured_speed, 2),
        'yaw_rate': round(measured_yaw_rate, 2),
        'turn_end': round(turn_yaw[-1], 2) if turn_yaw else 0.0,
    }


def _make_key(key_name):
    """构造有效 UE5 FKey 并验证回读名称。"""
    for attempt in (
        lambda: unreal.Key(key_name=key_name),
        lambda: _import_key(f'(KeyName="{key_name}")'),
        lambda: _import_key(key_name),
    ):
        try:
            k = attempt()
            if k and key_name in k.export_text():
                return k
        except Exception:
            pass
    k = unreal.Key()
    k.set_editor_property('key_name', key_name)
    return k


def _import_key(text):
    k = unreal.Key()
    k.import_text(text)
    return k


def _input_gait(row):
    """创建或更新 IA_Walk、将 IMC_Default 蹲伏切为仅保留 C 并将 LeftControl 绑定给 IA_Walk，同步更新玩家控制器配置。"""
    walk_path = row['walk_action']
    crouch_path = row['crouch_action']
    imc_path = row['imc']
    ctrl_path = row['controller_bp']
    walk_key_name = row.get('walk_key', 'LeftControl')
    crouch_keep_key = row.get('crouch_keep_key', 'C')
    remove_crouch_keys = row.get('crouch_remove_keys', ['LeftControl'])

    if E.does_asset_exist(walk_path):
        walk_action = _load(walk_path, unreal.InputAction)
    else:
        folder, name = walk_path.rsplit('/', 1)
        factory = unreal.InputAction_Factory()
        walk_action = unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, folder, unreal.InputAction, factory)
        if not isinstance(walk_action, unreal.InputAction):
            raise RuntimeError('创建 IA_Walk 失败')
    walk_action.modify()
    walk_action.set_editor_property('value_type', unreal.InputActionValueType.BOOLEAN)
    if not E.save_loaded_asset(walk_action, False):
        raise RuntimeError('保存 IA_Walk 失败')

    crouch_action = _load(crouch_path, unreal.InputAction)
    imc = _load(imc_path, unreal.InputMappingContext)
    imc.modify()

    for key_name in remove_crouch_keys:
        imc.unmap_key(crouch_action, _make_key(key_name))
    ck = _make_key(crouch_keep_key)
    imc.unmap_key(crouch_action, ck)
    imc.map_key(crouch_action, ck)

    wk = _make_key(walk_key_name)
    imc.unmap_key(walk_action, wk)
    imc.map_key(walk_action, wk)

    mappings = list(imc.get_editor_property('default_key_mappings').get_editor_property('mappings'))
    crouch_keys = [m.key.export_text() for m in mappings if m.action == crouch_action]
    walk_keys = [m.key.export_text() for m in mappings if m.action == walk_action]
    if any(rk in crouch_keys for rk in remove_crouch_keys) or crouch_keep_key not in crouch_keys or walk_key_name not in walk_keys:
        raise RuntimeError(f'IMC 映射回读异常 crouch={crouch_keys} walk={walk_keys}')
    if not E.save_loaded_asset(imc, False):
        raise RuntimeError('保存 IMC_Default 失败')

    ctrl_bp = _load(ctrl_path, unreal.Blueprint)
    ctrl_bp.modify()
    cdo = unreal.get_default_object(ctrl_bp.generated_class())
    input_comp = None
    for comp in cdo.get_components_by_class(unreal.ActorComponent):
        if comp.get_class().get_name() == 'BBBPlayerInputSystem':
            input_comp = comp
            break
    if not input_comp:
        raise RuntimeError('控制器蓝图缺少 BBBPlayerInputSystem 组件')
    input_comp.modify()
    cfg = input_comp.get_editor_property('config')
    cfg.set_editor_property('walk_action', walk_action)
    input_comp.set_editor_property('config', cfg)
    unreal.BlueprintEditorLibrary.compile_blueprint(ctrl_bp)
    if ctrl_bp.get_editor_property('status') != unreal.BlueprintStatus.BS_UP_TO_DATE:
        raise RuntimeError('控制器蓝图编译失败 ' + str(ctrl_bp.get_editor_property('status')))
    if not E.save_loaded_asset(ctrl_bp, False):
        raise RuntimeError('保存控制器蓝图失败')
    cdo_after = unreal.get_default_object(ctrl_bp.generated_class())
    verified_walk = None
    for comp in cdo_after.get_components_by_class(unreal.ActorComponent):
        if comp.get_class().get_name() == 'BBBPlayerInputSystem':
            verified_walk = comp.get_editor_property('config').get_editor_property('walk_action')
            break
    if verified_walk != walk_action:
        raise RuntimeError('控制器 WalkAction 回读失败')
    return {'walk_action': walk_path, 'crouch_keys': crouch_keys, 'walk_keys': walk_keys, 'controller_compiled': True}


def _sprint_pack(asset, row):
    """重定向缺失的冲刺片段、烘焙全部运行曲线并装配到运动集的 Sprint 与 SpeedScale 字段。"""
    retargeter_path = row.get('retargeter')
    target_folder = row.get('target_folder')
    source_clips = row.get('retarget_sources', [])
    if retargeter_path and target_folder and source_clips:
        missing_srcs = []
        for src in source_clips:
            dst = target_folder.rstrip('/') + '/' + src.rsplit('/', 1)[1]
            if not E.does_asset_exist(dst):
                missing_srcs.append(src)
        if missing_srcs:
            rtg = _load(retargeter_path, unreal.IKRetargeter)
            rig = unreal.IKRetargeterController.get_controller(rtg)
            src_mesh = rig.get_preview_mesh(unreal.RetargetSourceOrTarget.SOURCE)
            dst_mesh = rig.get_preview_mesh(unreal.RetargetSourceOrTarget.TARGET)
            registry = unreal.AssetRegistryHelpers.get_asset_registry()
            src_datas = []
            for p in missing_srcs:
                s_obj = _load(p, unreal.AnimSequence)
                ad = registry.get_asset_by_object_path(unreal.Name(s_obj.get_path_name()))
                if not ad.is_valid():
                    raise RuntimeError('源动画注册信息无效 ' + p)
                src_datas.append(ad)
            inputs = unreal.IKRetargetBatchOperationInputs()
            inputs.assets_to_retarget = src_datas
            inputs.source_mesh = src_mesh
            inputs.target_mesh = dst_mesh
            inputs.ik_retarget_asset = rtg
            inputs.target_path = target_folder.rstrip('/')
            inputs.include_referenced_assets = False
            inputs.overwrite_existing_files = False
            inputs.retain_additive_flags = True
            unreal.IKRetargetBatchOperation.run_batch_retarget(inputs)

    compression = _load(row['compression'], unreal.AnimCurveCompressionSettings) if row.get('compression') else None
    baked = {}
    for clip_row in row.get('bake_clips', []):
        seq = _load(clip_row['asset'], unreal.AnimSequence)
        info = _bake_sprint_clip(seq, clip_row, compression)
        baked[clip_row['asset']] = info

    sprint_cfg = row.get('sprint')
    if sprint_cfg:
        def _obj_ref(path):
            return _load(path, unreal.AnimSequence).get_path_name()

        dir_texts = []
        for d in sprint_cfg.get('directions', []):
            cyc_ref = _obj_ref(d['cycle'])
            spd = float(d.get('speed') or baked.get(d['cycle'], {}).get('speed', 0.0))
            if spd <= 1.0:
                raise RuntimeError('冲刺速度无效 ' + d['cycle'])
            fields = [f'Direction={d["direction"]}', f'Cycle="{cyc_ref}"', f'Speed={spd:.4f}']
            if d.get('start'):
                fields.append(f'Start="{_obj_ref(d["start"])}"')
            if d.get('second_start'):
                fields.append(f'SecondStart="{_obj_ref(d["second_start"])}"')
            if d.get('stop'):
                fields.append(f'Stop="{_obj_ref(d["stop"])}"')
            if d.get('second_stop'):
                fields.append(f'SecondStop="{_obj_ref(d["second_stop"])}"')
            dir_texts.append('(' + ','.join(fields) + ')')

        turn_texts = []
        for t in sprint_cfg.get('turning_starts', []):
            clip_ref = _obj_ref(t['clip'])
            settle = float(t.get('settle_time', 0.0))
            turn_texts.append(f'(Angle={float(t["angle"]):.4f},Clip="{clip_ref}",SettleTime={settle:.4f})')

        parts = [f'Directions=({",".join(dir_texts)})', f'TurningStarts=({",".join(turn_texts)})']
        if sprint_cfg.get('curve_left'):
            cl_ref = _obj_ref(sprint_cfg['curve_left'])
            cspd = float(sprint_cfg.get('curve_speed') or baked.get(sprint_cfg['curve_left'], {}).get('speed', 0.0))
            crate = float(sprint_cfg.get('curve_rate') or baked.get(sprint_cfg['curve_left'], {}).get('yaw_rate', 0.0))
            parts.append(f'CurveLeft="{cl_ref}"')
            parts.append(f'CurveSpeed={cspd:.4f}')
            parts.append(f'CurveRate={crate:.4f}')
        if sprint_cfg.get('curve_right'):
            parts.append(f'CurveRight="{_obj_ref(sprint_cfg["curve_right"])}"')

        stride_set = unreal.BBBStrideSet()
        stride_set.import_text('(' + ','.join(parts) + ')')
        asset.set_editor_property('sprint', stride_set)

    if 'speed_scale' in row:
        asset.set_editor_property('speed_scale', float(row['speed_scale']))

    actual_scale = float(asset.get_editor_property('speed_scale'))
    actual_dirs = list(asset.get_editor_property('sprint').get_editor_property('directions'))
    actual_turns = list(asset.get_editor_property('sprint').get_editor_property('turning_starts'))
    if sprint_cfg and len(actual_dirs) != len(sprint_cfg.get('directions', [])):
        raise RuntimeError(f'Sprint Directions 回读数量不符: {len(actual_dirs)}')
    return {
        'baked': list(baked.values()),
        'speed_scale': round(actual_scale, 3),
        'sprint_directions': len(actual_dirs),
        'sprint_turning_starts': len(actual_turns),
    }


def _bake_turn_clip(seq, row, compression=None):
    """按真实 Root_Motion 根骨旋转烘焙 Lyra 标准 RemainingTurnYaw / TurnYawWeight / DisableLock / FootSpeed / Ball 曲线。"""
    angle = float(row['angle'])
    model = seq.data_model_interface
    keys_count = model.get_number_of_keys()
    frames = max(keys_count - 1, 1)
    duration = max(seq.get_play_length(), 1e-4)
    dt = duration / frames

    seq.set_editor_properties({
        'enable_root_motion': False,
        'force_root_lock': True,
        'root_motion_root_lock': unreal.RootMotionRootLock.ZERO,
        'loop': False,
    })
    if compression is not None:
        seq.set_editor_property('curve_compression_settings', compression)

    motion_path = row.get('motion')
    motion_seq = _load(motion_path, unreal.AnimSequence) if motion_path else None
    track = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(motion_seq, 'root') if motion_seq else []

    if track and len(track) >= 2:
        raw_yaws = _unwrap_root_yaw_deg(track)
        end_yaw = raw_yaws[-1]
        sign = 1.0 if (angle == 0.0 or end_yaw * angle >= 0.0) else -1.0
        signed = [sign * y for y in raw_yaws]
        yaws = []
        for i in range(frames + 1):
            k = i * (len(signed) - 1) / frames
            j = min(int(k), len(signed) - 2)
            yaws.append(signed[j] + (signed[j + 1] - signed[j]) * (k - j))
    else:
        # 无独立 Root_Motion 源时回退读取既有 TurnYaw 或 RemainingTurnYaw 曲线
        existing = {str(n).casefold(): str(n) for n in A.get_animation_curve_names(seq, unreal.RawCurveTrackTypes.RCT_FLOAT)}
        if 'remainingturnyaw' in existing:
            _, vals = A.get_float_keys(seq, existing['remainingturnyaw'])
            if len(vals) >= 2:
                yaws = []
                for i in range(frames + 1):
                    k = i * (len(vals) - 1) / frames
                    j = min(int(k), len(vals) - 2)
                    v = float(vals[j] + (vals[j + 1] - vals[j]) * (k - j))
                    yaws.append(angle - v)
            else:
                yaws = [angle * i / frames for i in range(frames + 1)]
        elif 'turnyaw' in existing:
            _, vals = A.get_float_keys(seq, existing['turnyaw'])
            if len(vals) >= 2:
                yaws = []
                for i in range(frames + 1):
                    k = i * (len(vals) - 1) / frames
                    j = min(int(k), len(vals) - 2)
                    yaws.append(float(vals[j] + (vals[j + 1] - vals[j]) * (k - j)))
            else:
                yaws = [angle * i / frames for i in range(frames + 1)]
        else:
            raise RuntimeError('转身序列缺少 Root_Motion 源及既有偏航曲线 ' + seq.get_name())

    final_yaw = yaws[-1]
    if abs(final_yaw) < 10.0:
        raise RuntimeError(f'转身根骨偏航角异常 {seq.get_name()} final={final_yaw:.2f}')

    # Lyra RemainingTurnYaw：右转 +Angle -> 0，左转 -Angle -> 0，单调收敛避免反冲
    rem = []
    for y in yaws:
        r = final_yaw - y
        if angle > 0.0:
            r = max(0.0, r)
        elif angle < 0.0:
            r = min(0.0, r)
        rem.append(r)
    rem[-1] = 0.0
    # 单调清理：从后往前不增（右转）或不减（左转），消除动捕微抖引起的回退
    if angle > 0.0:
        for i in range(frames - 1, -1, -1):
            if rem[i] < rem[i + 1]:
                rem[i] = rem[i + 1]
    elif angle < 0.0:
        for i in range(frames - 1, -1, -1):
            if rem[i] > rem[i + 1]:
                rem[i] = rem[i + 1]

    options = unreal.AnimPoseEvaluationOptions()
    options.evaluation_type = unreal.AnimDataEvalType.RAW
    options.should_retarget = False

    ball_rel = [[], []]
    world_balls = [[], []]
    foot_z = [[], []]
    for i in range(frames + 1):
        pose = seq.get_anim_pose_at_frame(i, options)
        def _pos(name):
            return pose.get_bone_pose(name, unreal.AnimPoseSpaces.WORLD).translation
        pelvis = _pos('pelvis')
        root = _pos('root')
        rad = math.radians(yaws[i])
        cs, sn = math.cos(rad), math.sin(rad)
        for side_i, (bname, fname) in enumerate((('ball_l', 'foot_l'), ('ball_r', 'foot_r'))):
            bp = _pos(bname)
            fp = _pos(fname)
            ball_rel[side_i].append((bp.x - pelvis.x, bp.y - pelvis.y, bp.z - pelvis.z))
            rx, ry, rz = bp.x - root.x, bp.y - root.y, bp.z - root.z
            world_balls[side_i].append((cs * rx - sn * ry, sn * rx + cs * ry, rz))
            foot_z[side_i].append(fp.z - root.z)

    speeds = [[], []]
    for side_i in range(2):
        wb = world_balls[side_i]
        for i in range(frames + 1):
            l_i, r_i = max(0, i - 1), min(frames, i + 1)
            dist = math.dist(wb[r_i], wb[l_i])
            speeds[side_i].append(dist / max((r_i - l_i) * dt, 1e-4))

    disable_lock = [[], []]
    for side_i in range(2):
        min_z = min(foot_z[side_i])
        raw_unlock = [
            1.0 if (speeds[side_i][i] > 20.0 or (foot_z[side_i][i] - min_z) > 2.0) else 0.0
            for i in range(frames + 1)
        ]
        # 前后扩 1 帧安全裕量，确保抬脚前提前释放 FootPlacement 锁脚
        padded = []
        for i in range(frames + 1):
            val = max(raw_unlock[max(0, i - 1)], raw_unlock[i], raw_unlock[min(frames, i + 1)])
            padded.append(val)
        disable_lock[side_i] = padded

    # 倒序扫描定位最后一次根旋转或双脚移动结束后的真实站稳帧，防止在两步之间的短暂停顿提前截断
    last_active = int(frames * 0.35)
    for i in range(frames, int(frames * 0.25) - 1, -1):
        if abs(rem[i]) > 1.5 or speeds[0][i] > 20.0 or speeds[1][i] > 20.0:
            last_active = i
            break
    settle_idx = min(frames, last_active + max(1, int(round(0.06 / dt))))
    settle_time = duration * settle_idx / frames

    turn_gate = [1.0 if (i * dt >= 0.12 and i <= settle_idx) else 0.0 for i in range(frames + 1)]

    seq.controller.open_bracket('烘焙 Lyra 原地转身标准曲线', False)
    try:
        # 顺手清理旧头部驱动方案残留的 DisableHeadLook 曲线
        for cname in list(A.get_animation_curve_names(seq, unreal.RawCurveTrackTypes.RCT_FLOAT)):
            if str(cname).casefold() == 'disableheadlook':
                _remove_curve(seq, str(cname))
        _curve(seq, 'RemainingTurnYaw', rem)
        _curve(seq, 'TurnYawWeight', [1.0, 1.0])
        _curve(seq, 'TurnYaw', [final_yaw - r for r in rem])
        _curve(seq, 'TurnGate', turn_gate)
        _curve(seq, 'FootSpeed_L', speeds[0])
        _curve(seq, 'FootSpeed_R', speeds[1])
        _curve(seq, 'DisableLock_L', disable_lock[0])
        _curve(seq, 'DisableLock_R', disable_lock[1])
        for path, side in zip(ball_rel, ('L', 'R')):
            for axis_i, axis_name in enumerate('XYZ'):
                _curve(seq, 'Ball' + side + axis_name, [pt[axis_i] for pt in path])
        if 'carry_grip' in row:
            cg = float(row['carry_grip'])
            _curve(seq, 'CarryGrip', [cg, cg])
    finally:
        seq.controller.close_bracket(False)

    if not E.save_loaded_asset(seq, False):
        raise RuntimeError('转身序列保存失败 ' + seq.get_path_name())
    return {
        'asset': seq.get_path_name().split('.')[0],
        'angle': angle,
        'measured_yaw': round(final_yaw, 2),
        'rem_start': round(rem[0], 2),
        'rem_end': round(rem[-1], 2),
        'settle_time': round(settle_time, 3),
        'length': round(duration, 3),
    }


def _turn_pack(asset, row):
    """批量烘焙原地转身 Lyra 曲线并更新运动集各姿态的 Turns 离散表（清理旧连续循环项）。"""
    compression = _load(row['compression'], unreal.AnimCurveCompressionSettings) if row.get('compression') else None
    baked = {}
    for clip_row in row.get('bake_clips', []):
        seq = _load(clip_row['asset'], unreal.AnimSequence)
        baked[clip_row['asset']] = _bake_turn_clip(seq, clip_row, compression)

    posture_counts = {}
    for posture_prop, entries in row.get('postures', {}).items():
        posture_struct = asset.get_editor_property(posture_prop)
        turn_texts = []
        for item in entries:
            clip_obj = _load(item['clip'], unreal.AnimSequence)
            settle = float(item.get('settle_time') or baked.get(item['clip'], {}).get('settle_time', 0.0))
            turn_texts.append(f'(Angle={float(item["angle"]):.4f},Clip="{clip_obj.get_path_name()}",SettleTime={settle:.4f})')
        # 仅重写 Turns 字段，保留该姿态其余字段（Idle/Alternate/Fidgets/ChangeGrip/ChangeHeight/View）
        exported = posture_struct.export_text()
        import re as _re
        turns_kv = f'Turns=({",".join(turn_texts)})'
        if 'Turns=(' in exported:
            # 替换顶层 Turns=(...) 段
            start = exported.index('Turns=(')
            depth = 0
            end = start + len('Turns=')
            for pos in range(end, len(exported)):
                ch = exported[pos]
                if ch == '(':
                    depth += 1
                elif ch == ')':
                    depth -= 1
                    if depth == 0:
                        end = pos + 1
                        break
            updated = exported[:start] + turns_kv + exported[end:]
        else:
            updated = exported[:-1] + (',' if len(exported) > 2 else '') + turns_kv + ')'
        posture_struct.import_text(updated)
        asset.set_editor_property(posture_prop, posture_struct)
        actual_turns = list(asset.get_editor_property(posture_prop).get_editor_property('turns'))
        if len(actual_turns) != len(entries):
            raise RuntimeError(f'{posture_prop}.Turns 回读数量不符: {len(actual_turns)} vs {len(entries)}')
        posture_counts[posture_prop] = len(actual_turns)

    return {'baked': list(baked.values()), 'postures': posture_counts}


def _strip_curves(row):
    """按目录或资产列表批量移除指定浮点曲线并保存回读验证。"""
    targets = {str(n).casefold() for n in row.get('curve_names', []) if str(n).strip()}
    if not targets:
        raise RuntimeError('strip_curves 要求提供非空 curve_names')
    asset_paths = list(row.get('assets', []))
    folder = row.get('folder')
    if folder:
        folder = str(folder).rstrip('/')
        if not folder.startswith('/Game/_Project/'):
            raise RuntimeError('strip_curves 只接受 /Game/_Project/ 目录')
        for p in E.list_assets(folder, recursive=True, include_folder=False):
            pkg = p.split('.')[0]
            if pkg not in asset_paths:
                asset_paths.append(pkg)
    scanned = 0
    modified = 0
    removed_total = 0
    failed = []
    for pkg in asset_paths:
        if not pkg.startswith('/Game/_Project/'):
            continue
        asset_data = E.find_asset_data(pkg)
        if not asset_data or not asset_data.is_valid():
            continue
        cls_name = str(asset_data.asset_class_path.asset_name)
        if cls_name != 'AnimSequence':
            continue
        seq = unreal.load_asset(pkg)
        if not isinstance(seq, unreal.AnimSequence):
            continue
        scanned += 1
        existing = [str(c) for c in A.get_animation_curve_names(seq, unreal.RawCurveTrackTypes.RCT_FLOAT)]
        matched = [c for c in existing if c.casefold() in targets]
        if not matched:
            continue
        seq.modify()
        seq.controller.open_bracket('批量清理废弃动画曲线', False)
        try:
            for cname in matched:
                if _remove_curve(seq, cname):
                    removed_total += 1
        finally:
            seq.controller.close_bracket(False)
        after = [str(c) for c in A.get_animation_curve_names(seq, unreal.RawCurveTrackTypes.RCT_FLOAT)]
        if any(c.casefold() in targets for c in after):
            failed.append(pkg)
            continue
        if not E.save_loaded_asset(seq, False):
            failed.append(pkg)
            continue
        modified += 1
    if failed:
        raise RuntimeError(f'strip_curves 保存或回读失败 ({len(failed)}): {failed[:5]}')
    return {'scanned': scanned, 'modified': modified, 'removed_curves': removed_total}


def _smooth_jump_rotation(step, keys):
    """按局部四元数角速度平滑突变 邻帧加权不移动接触时间"""
    limit = math.cos(math.radians(600.0) * step * 0.5)
    for _ in range(3):
        rotation = [v.rotation for v in keys]
        dots = [abs(a.x*b.x + a.y*b.y + a.z*b.z + a.w*b.w) for a, b in zip(rotation, rotation[1:])]
        if min(dots) >= limit:
            break
        keys = [keys[0]] + [
            keys[k].lerp(keys[k-1].lerp(keys[k+1], 0.5), 0.5)
            if min(dots[k-1:k+1]) < limit else keys[k] for k in range(1, len(keys)-1)
        ] + [keys[-1]]
    return [v.rotation for v in keys]


def _bake_jump_clip(seq, source_path, shouldered, max_tuck_dip=20.0, min_foot_clearance=8.0):
    """从 Root_Motion 跳跃原片烘焙根锁定连续跳跃序列，剥离原片追脚 root.Z 尖峰并保持抛物线骨盆一致性。"""
    source = _load(source_path, unreal.AnimSequence)
    src_model = source.data_model_interface
    n = src_model.get_number_of_keys()
    if n < 6:
        raise RuntimeError('跳跃原片帧数过少 ' + source_path)
    dt = source.get_play_length() / max(n - 1, 1)
    root_keys = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(source, 'root')
    pel_keys = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(source, 'pelvis')
    if len(root_keys) != n or len(pel_keys) != n:
        raise RuntimeError('跳跃原片 root/pelvis 轨长异常 ' + source_path)

    f_peak = max(range(n), key=lambda i: root_keys[i].translation.z)
    f_lift = next((i for i in range(f_peak, -1, -1) if root_keys[i].translation.z <= 1.0), 0)
    f_touch = next((i for i in range(f_peak, n) if root_keys[i].translation.z <= 1.0), n - 1)
    if f_touch <= f_lift + 2:
        raise RuntimeError(f'跳跃原片空中区间无效 {source_path}: lift={f_lift}, peak={f_peak}, touch={f_touch}')

    start = max(0, f_lift - max(2, round(0.16 / dt)))
    end = n - 1
    count = end - start + 1
    rel_lift = f_lift - start
    rel_peak = f_peak - start
    rel_touch = f_touch - start

    opts = unreal.AnimPoseEvaluationOptions()
    opts.evaluation_type = unreal.AnimDataEvalType.RAW
    opts.should_retarget = False
    world_pel_z = []
    leg_drop = []
    orig_pel_z = []
    for k in range(count):
        src_f = start + k
        pose = source.get_anim_pose_at_frame(src_f, opts)
        wp = pose.get_bone_pose('pelvis', unreal.AnimPoseSpaces.WORLD).translation.z
        wfl = pose.get_bone_pose('foot_l', unreal.AnimPoseSpaces.WORLD).translation.z
        wfr = pose.get_bone_pose('foot_r', unreal.AnimPoseSpaces.WORLD).translation.z
        world_pel_z.append(float(wp))
        leg_drop.append(float(wp - min(wfl, wfr)))
        orig_pel_z.append(float(pel_keys[src_f].translation.z))

    z_lift = orig_pel_z[rel_lift]
    z_touch = orig_pel_z[rel_touch]
    stand_drop = leg_drop[rel_lift]
    min_air_drop = min(leg_drop[rel_lift:rel_touch + 1])
    leg_tuck = max(0.0, stand_drop - min_air_drop)
    d_tuck = min(0.30 * leg_tuck, float(max_tuck_dip))

    air_span = max(rel_touch - rel_lift, 1)
    for k in range(rel_lift + 1, rel_touch):
        u = (k - rel_lift) / air_span
        parab = 4.0 * u * (1.0 - u)
        z_base = (1.0 - u) * z_lift + u * z_touch
        if parab > 0.05:
            allowed = max(0.0, (z_base - leg_drop[k] - float(min_foot_clearance)) / parab)
            d_tuck = min(d_tuck, allowed)

    dz = [0.0] * count
    for k in range(rel_lift + 1, rel_touch):
        u = (k - rel_lift) / air_span
        parab = 4.0 * u * (1.0 - u)
        z_base = (1.0 - u) * z_lift + u * z_touch
        z_target = max(z_base - d_tuck * parab, leg_drop[k] + float(min_foot_clearance))
        dz[k] = z_target - orig_pel_z[k]

    target_path = seq.get_path_name()
    if source == seq or seq.get_editor_property('skeleton') != source.get_editor_property('skeleton'):
        raise RuntimeError('跳跃制作源无效 ' + source_path)
    seq.set_editor_properties({
        'enable_root_motion': False,
        'force_root_lock': True,
        'root_motion_root_lock': unreal.RootMotionRootLock.ZERO,
        'loop': False,
    })

    bone_names = list(src_model.get_bone_track_names())
    shift_bones = {'pelvis', 'ik_foot_root', 'ik_hand_root'}
    samples = {}
    for bone in bone_names:
        keys = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(source, bone)
        if len(keys) != n:
            raise RuntimeError(f'骨轨采样数异常 {source_path}:{bone}')
        sliced = keys[start:end + 1]
        if str(bone) in shift_bones:
            pos = [unreal.Vector(v.translation.x, v.translation.y, v.translation.z + dz[k]) for k, v in enumerate(sliced)]
        else:
            pos = [v.translation for v in sliced]
        rotations = _smooth_jump_rotation(dt, sliced) if str(bone) in ('thigh_l', 'thigh_r', 'foot_l', 'foot_r') else [v.rotation for v in sliced]
        samples[bone] = (pos, rotations, [v.scale3d for v in sliced])

    ctrl = seq.controller
    ctrl.open_bracket('烘焙根锁定抛物线跳跃序列', False)
    try:
        cur_frames = seq.data_model_interface.get_number_of_keys() - 1
        if cur_frames != count - 1:
            ctrl.set_number_of_frames(unreal.FrameNumber(value=count - 1), False)
        for bone, (pos, rot, scl) in samples.items():
            if not ctrl.set_bone_track_keys(bone, pos, rot, scl, False):
                raise RuntimeError(f'跳跃骨轨写入失败 {target_path}:{bone}')
        grip_val = 0.0 if shouldered else 1.0
        _curve(seq, 'CarryGrip', [grip_val] * count)
        _curve(seq, 'DisableLock_L', [1.0] * count)
        _curve(seq, 'DisableLock_R', [1.0] * count)
    finally:
        ctrl.close_bracket(False)

    _jump_channels(seq)
    if seq.data_model_interface.get_number_of_keys() != count:
        raise RuntimeError('跳跃帧数回读失败 ' + target_path)

    load_end = min(count, rel_touch + max(1, int(round(0.38 / dt))) + 1)
    rel_load = min(range(rel_touch + 1, load_end), key=lambda k: orig_pel_z[k])
    rel_load = min(count - 2, max(rel_load, rel_touch + round(0.14 / dt)))
    return {
        'asset': target_path,
        'keys': count,
        'entry_end': round(rel_lift * dt, 5),
        'rel_lift': rel_lift,
        'rel_peak': rel_peak,
        'rel_touch': rel_touch,
        'rel_load': rel_load,
        'peak_time': round(rel_peak * dt, 4),
        'touch_time': round(rel_touch * dt, 4),
        'load_time': round(rel_load * dt, 4),
        'd_tuck': round(d_tuck, 2),
        'root_peak_z': round(float(root_keys[f_peak].translation.z), 2),
    }


def _jump_channels(seq):
    """为起跳匹配提取双脚速度及骨盆运动"""
    count = seq.data_model_interface.get_number_of_keys()
    duration = seq.get_play_length()
    if count < 3 or duration <= 0.0:
        raise RuntimeError('跳跃序列无有效时间轴 ' + seq.get_name())
    options = unreal.AnimPoseEvaluationOptions()
    options.evaluation_type = unreal.AnimDataEvalType.RAW
    options.should_retarget = False
    heights = []
    feet = [[], []]
    for frame in range(count):
        pose = seq.get_anim_pose_at_frame(frame, options)
        for path, name in zip(feet, ('ball_l', 'ball_r')):
            point = pose.get_bone_pose(name, unreal.AnimPoseSpaces.WORLD).translation
            path.append((point.x, point.y, point.z))
        pelvis = pose.get_bone_pose('pelvis', unreal.AnimPoseSpaces.WORLD).translation
        root = pose.get_bone_pose('root', unreal.AnimPoseSpaces.WORLD).translation
        heights.append(pelvis.z - root.z)
    step = duration / (count - 1)
    rates = [[], []]
    lift = []
    for frame in range(count):
        a = max(0, frame - 1)
        b = min(count - 1, frame + 1)
        delta = (b - a) * step
        lift.append((heights[b] - heights[a]) / delta)
        for path, values in zip(feet, rates):
            values.append(math.dist(path[a], path[b]) / delta)
    channels = dict(FootSpeed_L=rates[0], FootSpeed_R=rates[1], JumpPelvisHeight=heights, JumpPelvisSpeed=lift)
    seq.controller.open_bracket('跳跃支撑和骨盆运动', False)
    try:
        for name, values in channels.items():
            if not all(math.isfinite(v) for v in values):
                raise RuntimeError('非有限采样 ' + seq.get_name() + ' ' + name)
            _curve(seq, name, values)
    finally:
        seq.controller.close_bracket(False)
    names = {str(k).casefold() for k in A.get_animation_curve_names(seq, unreal.RawCurveTrackTypes.RCT_FLOAT)}
    if any(name.casefold() not in names for name in channels):
        raise RuntimeError('跳跃曲线回读失败 ' + seq.get_name())
    return _foot_pose(seq)


def _entry_end(seq, peak):
    """从首帧支撑脚离地幅度限定搜索范围"""
    count = seq.data_model_interface.get_number_of_keys()
    if count < 3 or seq.get_play_length() <= 0.0:
        raise RuntimeError('起跳帧数无效 ' + seq.get_name())
    step = seq.get_play_length() / (count - 1)
    limit = min(0.09, 0.4 * (peak or seq.get_play_length()))
    options = unreal.AnimPoseEvaluationOptions()
    options.evaluation_type = unreal.AnimDataEvalType.RAW
    options.should_retarget = False
    for i in range(min(count, math.ceil(limit / step) + 1)):
        pose = seq.get_anim_pose_at_frame(i, options)
        z = [pose.get_bone_pose(b, unreal.AnimPoseSpaces.WORLD).translation.z for b in ('ball_l', 'ball_r')]
        if i == 0:
            foot = int(z[1] < z[0])
            base = z[foot]
        if z[foot] - base > 8.0:
            return min(limit, (i - 1 + 8.0 / (z[foot] - base)) * step)
    return limit


def _jump_set(asset, row):
    """统一保存起跳搜索窗口并验证资源和事件次序"""
    # 配置字段只在默认对象可写 先独立构造数组再整组提交
    groups = _jump_phrases(row['entries']) if 'entries' in row else [item.copy() for item in asset.get_editor_property('jumps')]
    windows = []
    for group in groups:
        takeoff = group.get_editor_property('takeoff')
        land = group.get_editor_property('landing')
        air = group.get_editor_property('air')
        peak = group.get_editor_property('peak_time')
        touch = group.get_editor_property('touch_time')
        load = group.get_editor_property('load_time')
        if not takeoff or not land or not air or air.data_model_interface.get_number_of_keys() < 3:
            raise RuntimeError('缺少跳跃动作或动态坠落循环 ' + asset.get_name())
        if not 0.0 < touch <= load <= land.get_play_length() + 0.001 or (takeoff == land and not 0.0 < peak < touch):
            raise RuntimeError('跳跃事件次序无效 ' + takeoff.get_name())
        end = group.get_editor_property('entry_end') if takeoff == land else _entry_end(takeoff, peak)
        if takeoff == land and not 0.0 <= end < peak:
            raise RuntimeError('无效蹬地时间 ' + takeoff.get_name())
        group.import_text(f'(EntryEnd={end:.8f})')
        if group.get_editor_property('takeoff') != takeoff or group.get_editor_property('landing') != land:
            raise RuntimeError('入口写入改变了动作引用 ' + takeoff.get_name())
        windows.append(end)
    if not windows:
        raise RuntimeError('空跳跃组 ' + asset.get_name())
    asset.set_editor_property('jumps', groups)
    actual = [g.get_editor_property('entry_end') for g in asset.get_editor_property('jumps')]
    if len(actual) != len(windows) or any(abs(a - b) > 0.00001 for a, b in zip(actual, windows)):
        raise RuntimeError('跳跃入口回读不符 ' + asset.get_name())
    return {'groups': len(windows), 'windows': actual}


def _bake_fall_loop(seq, row):
    """下肢和骨盆使用动态坠落循环 上身保持对应枪姿"""
    lower = _load(row['fall'], unreal.AnimSequence)
    upper = _load(row['upper'], unreal.AnimSequence)
    skeleton = seq.get_editor_property('skeleton')
    if seq in (lower, upper) or any(s.get_editor_property('skeleton') != skeleton for s in (lower, upper)):
        raise RuntimeError('坠落来源或骨架不符 ' + seq.get_name())
    model = lower.data_model_interface
    count = model.get_number_of_keys()
    index = int(row['upper_frame'])
    if count < 3 or not 0 <= index < upper.data_model_interface.get_number_of_keys():
        raise RuntimeError('坠落采样范围无效')
    lower_names = {str(b).lower() for b in model.get_bone_track_names()}
    samples = {}
    for bone in seq.data_model_interface.get_bone_track_names():
        name = str(bone).lower()
        moving = name in ('root', 'pelvis') or name.startswith((
            'thigh', 'calf', 'foot', 'ball', 'ankle', 'ik_foot', 'bigtoe', 'indextoe', 'middletoe', 'ringtoe', 'littletoe'))
        if moving and name in lower_names:
            keys = list(unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(lower, bone))
            if len(keys) != count:
                raise RuntimeError('坠落骨轨帧数异常 ' + name)
            if name == 'root':
                keys = [keys[0]] * count
            keys[-1] = keys[0]
        else:
            source = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(upper, bone)
            keys = [source[index]] * count
        samples[bone] = keys
    ctrl = seq.controller
    seq.set_editor_properties({'loop': True, 'force_root_lock': True, 'enable_root_motion': False,
                               'root_motion_root_lock': unreal.RootMotionRootLock.ZERO})
    ctrl.open_bracket('组合持枪坠落循环', False)
    try:
        # 保留目标采样率 等相位写入完整循环
        ctrl.set_number_of_frames(unreal.FrameNumber(value=count - 1), False)
        for bone, keys in samples.items():
            if not ctrl.set_bone_track_keys(bone, [v.translation for v in keys], [v.rotation for v in keys],
                                            [v.scale3d for v in keys], False):
                raise RuntimeError('坠落写入失败 ' + str(bone))
        _curve(seq, 'CarryGrip', [0.0 if row['shouldered'] else 1.0] * count)
        _curve(seq, 'DisableLock_L', [1.0] * count)
        _curve(seq, 'DisableLock_R', [1.0] * count)
    finally:
        ctrl.close_bracket(False)
    if seq.data_model_interface.get_number_of_keys() != count:
        raise RuntimeError('坠落帧数回读失败 ' + seq.get_name())
    return _jump_channels(seq)


def _align_jump_legs(seq, lateral, longitudinal, mapping):
    """斜向混合保留原片的横向和纵向脚距 不改变腿长和膝关节屈伸"""
    options = unreal.AnimPoseEvaluationOptions()
    options.evaluation_type = unreal.AnimDataEvalType.RAW
    options.should_retarget = False
    world = unreal.AnimPoseSpaces.WORLD
    read = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms
    tracks = {name: list(read(seq, name)) for name in ('thigh_l', 'thigh_r', 'foot_l', 'foot_r')}
    rotations = {name: [] for name in tracks}

    def leg(pose, side):
        return (pose.get_bone_pose('foot_' + side, world).translation
                - pose.get_bone_pose('thigh_' + side, world).translation)

    for k, (index, alpha) in enumerate(mapping):
        blended = seq.get_anim_pose_at_frame(k, options)
        lateral_pose = lateral.get_anim_pose_at_frame(k, options)
        start = longitudinal.get_anim_pose_at_frame(index, options)
        end = longitudinal.get_anim_pose_at_frame(index + 1, options) if alpha else start
        pelvis = blended.get_bone_pose('pelvis', world).rotation
        goals = {}
        for side in ('l', 'r'):
            a = leg(lateral_pose, side)
            b = leg(start, side) * (1.0 - alpha) + leg(end, side) * alpha
            hip = blended.get_bone_pose('thigh_' + side, world).translation
            goals[side] = (hip.x, 0.70 * a.x + 0.30 * b.x, 0.30 * a.y + 0.70 * b.y)
        # 保持双踝在各自一侧 用连续约束防止后斜向收膝时两腿交叉
        left, right = goals['l'], goals['r']
        width = left[0] + left[1] - right[0] - right[1]
        gap = 18.0 - width
        correction = 0.25 * (gap + math.hypot(gap, 5.0))
        for side, (_, x, y) in goals.items():
            current = leg(blended, side)
            x += correction if side == 'l' else -correction
            # 保持自然的垂直伸展 避免横跨时把脚抬到髋部
            z = -math.sqrt(max(current.z ** 2 * 0.55, current.length() ** 2 - x*x - y*y))
            target = unreal.Vector(x, y, z)
            dot = current.x*x + current.y*y + current.z*z
            swing = unreal.Quat(current.y*z - current.z*y, current.z*x - current.x*z,
                                current.x*y - current.y*x, current.length()*target.length() + dot).normalized()
            thigh = 'thigh_' + side
            foot = 'foot_' + side
            calf = blended.get_bone_pose('calf_' + side, world).rotation
            rotations[thigh].append(pelvis.inversed() * swing * pelvis * tracks[thigh][k].rotation)
            rotations[foot].append(calf.inversed() * swing.inversed() * calf * tracks[foot][k].rotation)

    ctrl = seq.controller
    ctrl.open_bracket('斜向腿部空间校正', False)
    try:
        for name, keys in tracks.items():
            for k, key in enumerate(keys):
                key.rotation = rotations[name][k]
            filtered = _smooth_jump_rotation(seq.get_play_length() / (len(keys) - 1), keys)
            if not ctrl.set_bone_track_keys(name, [v.translation for v in keys], filtered, [v.scale3d for v in keys], False):
                raise RuntimeError('腿部骨轨写入失败 ' + name)
    finally:
        ctrl.close_bracket(False)

    # 由实际支撑点反求骨盆高度 前后两帧平滑承重
    offsets = []
    for k in range(len(mapping)):
        pose = seq.get_anim_pose_at_frame(k, options)
        floor = pose.get_bone_pose('root', world).translation.z
        feet = [pose.get_bone_pose(name, world).translation for name in ('foot_l', 'foot_r')]
        if (feet[0] - feet[1]).length() < 10.0:
            raise RuntimeError(f'双踝间距不足 {seq.get_name()}:{k}')
        sole = min(pose.get_bone_pose(name, world).translation.z for name in ('ball_l', 'ball_r'))
        offsets.append(max(0.0, floor + 4.5 - sole))
    heights = [sum(w * offsets[max(0, min(len(offsets)-1, k+i-2))]
                   for i, w in enumerate((1, 4, 6, 4, 1))) / 16.0 for k in range(len(offsets))]
    ctrl.open_bracket('支撑脚净空', False)
    try:
        for name in ('pelvis', 'ik_foot_root', 'ik_hand_root'):
            keys = read(seq, name)
            pos = [v.translation + unreal.Vector(0, 0, heights[k]) for k, v in enumerate(keys)]
            if not ctrl.set_bone_track_keys(name, pos, [v.rotation for v in keys], [v.scale3d for v in keys], False):
                raise RuntimeError('支撑高度校正失败 ' + name)
    finally:
        ctrl.close_bracket(False)


def _bake_diagonal(seq, row):
    """把同脚位纵向动作按离地、腾空、接触和承重事件映射到侧向节奏"""
    lateral = _load(row['source'], unreal.AnimSequence)
    longitudinal = _load(row['longitudinal'], unreal.AnimSequence)
    if seq in (lateral, longitudinal) or any(clip.get_editor_property('skeleton') != seq.get_editor_property('skeleton')
                                            for clip in (lateral, longitudinal)):
        raise RuntimeError('斜跳来源与目标重复或骨架不符 ' + seq.get_name())

    def anchors(clip, events):
        last = clip.data_model_interface.get_number_of_keys() - 1
        points = [0] + [int(events['rel_' + name]) for name in ('lift', 'peak', 'touch', 'load')] + [last]
        if any(a >= b for a, b in zip(points, points[1:])):
            raise RuntimeError('跳跃事件必须严格递增 ' + clip.get_name())
        return points

    a = anchors(lateral, row['lateral_events'])
    b = anchors(longitudinal, row['longitudinal_events'])
    mapping = []
    for i in range(1, len(a)):
        ratio = (b[i] - b[i - 1]) / (a[i] - a[i - 1])
        for k in range(a[i - 1], a[i]):
            pos = b[i - 1] + (k - a[i - 1]) * ratio
            mapping.append((int(pos), pos - int(pos)))
    mapping.append((b[-1], 0.0))

    read = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms
    ctrl = seq.controller
    ctrl.open_bracket('同脚位八向跳跃', False)
    try:
        if seq.data_model_interface.get_number_of_keys() != len(mapping):
            ctrl.set_number_of_frames(unreal.FrameNumber(value=a[-1]), False)
        for bone in lateral.data_model_interface.get_bone_track_names():
            side = read(lateral, bone)
            straight = read(longitudinal, bone)
            if len(side) != len(mapping) or len(straight) != b[-1] + 1:
                raise RuntimeError('斜向来源骨轨缺失 ' + str(bone))
            keys = []
            for k, (index, alpha) in enumerate(mapping):
                other = straight[index]
                if alpha > 0.00001:
                    other = other.lerp(straight[index + 1], alpha)
                keys.append(side[k].lerp(other, 0.5))
            if not ctrl.set_bone_track_keys(bone, [v.translation for v in keys], [v.rotation for v in keys],
                                            [v.scale3d for v in keys], False):
                raise RuntimeError('斜跳写入失败 ' + str(bone))
        _curve(seq, 'CarryGrip', [0.0 if row['shouldered'] else 1.0] * len(mapping))
    finally:
        ctrl.close_bracket(False)
    _align_jump_legs(seq, lateral, longitudinal, mapping)
    _jump_channels(seq)
    return {key: row['lateral_events'][key] for key in ('rel_lift', 'rel_peak', 'rel_touch', 'rel_load',
                                                        'entry_end', 'peak_time', 'touch_time', 'load_time')}


def _jump_phrases(entries):
    """按制作事件一次性构造整组动作"""
    phrases = []
    seen = set()
    for entry in entries:
        clip = _load(entry['target'], unreal.AnimSequence)
        air_clip = _load(entry['air'], unreal.AnimSequence)
        info = entry['events']
        direction = entry['direction']
        flags = ('shouldered', 'stationary', 'running', 'sprinting', 'left_foot_up')
        key = (direction,) + tuple(entry[name] for name in flags)
        if key in seen or direction not in ('Forward', 'Right', 'Backward', 'Left',
                                             'ForwardLeft', 'ForwardRight', 'BackwardLeft', 'BackwardRight'):
            raise RuntimeError('方向重复或无效 ' + str(key))
        seen.add(key)
        fields = [f'Direction={direction}', f'Takeoff="{clip.get_path_name()}"', f'Landing="{clip.get_path_name()}"',
                  f'Air="{air_clip.get_path_name()}"', f"PeakTime={info['peak_time']}", f"EntryEnd={info['entry_end']}",
                  f"TouchTime={info['touch_time']}", f"LoadTime={info['load_time']}"]
        for name in flags:
            field = 'b' + ''.join(word.title() for word in name.split('_'))
            fields.append(f'{field}={entry[name]}')
        phrase = unreal.BBBJumpPhrase()
        phrase.import_text('(' + ','.join(fields) + ')')
        if phrase.get_editor_property('takeoff') != clip or phrase.get_editor_property('air') != air_clip:
            raise RuntimeError('跳跃组合构造失败 ' + clip.get_name())
        phrases.append(phrase)
    return phrases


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
    if action == 'input_gait':
        return json.dumps({'verified': [_input_gait(row) for row in rows]}, ensure_ascii=False)
    if action == 'strip_curves':
        return json.dumps({'verified': [_strip_curves(row) for row in rows]}, ensure_ascii=False)
    existing = [_load(p, unreal.Object) if E.does_asset_exist(p) else None for p in paths]
    if action not in ('aim', 'sequence', 'montage', 'profile', 'jump_clip') and not all(existing):
        raise RuntimeError("目标不存在 " + str([p for p, obj in zip(paths, existing) if not obj]))
    require_asset_write([v for v in existing if v], [p for p, obj in zip(paths, existing) if not obj])
    result = []
    for path, obj, row in zip(paths, existing, rows):
        if not obj and action in ('sequence', 'montage', 'profile', 'jump_clip'):
            source = row.get('source' if action in ('sequence', 'jump_clip') else 'template')
            if not source or not source.startswith('/Game/_Project/'):
                raise RuntimeError('要求显式的自有来源')
            kind = {'sequence': unreal.AnimSequence, 'jump_clip': unreal.AnimSequence, 'montage': unreal.AnimMontage, 'profile': unreal.DataAsset}[action]
            _load(source, kind)
            obj = E.duplicate_asset(source, path)
            if not isinstance(obj, kind):
                raise RuntimeError('目标复制失败 ' + path)
        if obj:
            obj.modify()
        if action == 'sequence' and isinstance(obj, unreal.AnimSequence):
            report = _motion_sequence(obj, row)
        elif action == 'montage' and isinstance(obj, unreal.AnimMontage):
            report = _motion_montage(obj, row)
        elif action == 'profile' and isinstance(obj, unreal.DataAsset):
            from BBBGenericEditorToolset import _materialize_property_value, _serialize_value
            fields = {name: _materialize_property_value(value) for name, value in row['properties'].items()}
            expected = _serialize_value(fields)
            obj.set_editor_properties(fields)
            for name, value in expected.items():
                if _serialize_value(obj.get_editor_property(name)) != value:
                    raise RuntimeError('运动集字段回读不一致 ' + name)
            report = {'fields': len(fields)}
        elif action == 'clip' and isinstance(obj, unreal.AnimSequence):
            report = _clip(obj, row)
            if row.get('foot_pose') and row['mode'] != 'feet':
                report.update(_foot_pose(obj))
        elif action == 'set' and isinstance(obj, unreal.DataAsset):
            report = _configure_set(obj, row)
        elif action == 'sprint_pack' and isinstance(obj, unreal.DataAsset):
            report = _sprint_pack(obj, row)
        elif action == 'turn_pack' and isinstance(obj, unreal.DataAsset):
            report = _turn_pack(obj, row)
        elif action == 'jump_curves' and isinstance(obj, unreal.AnimSequence):
            report = _jump_channels(obj)
        elif action == 'fall_loop' and isinstance(obj, unreal.AnimSequence):
            report = _bake_fall_loop(obj, row)
        elif action == 'jump_set' and isinstance(obj, unreal.DataAsset):
            report = _jump_set(obj, row)
        elif action == 'jump_clip' and isinstance(obj, unreal.AnimSequence):
            if 'longitudinal' in row:
                report = _bake_diagonal(obj, row)
            else:
                report = _bake_jump_clip(obj, row['source'], row['shouldered'])
        elif action == 'aim':
            samples = [_load(p, unreal.AnimSequence) for p in row['samples']]
            points = row.get('points')
            if points and (len(points) != len(samples) or len(points) < 3 or len(set(map(tuple, points))) != len(points)
                           or any(len(point) != 2 or any(not -90.0 <= v <= 90.0 for v in point) for point in points)):
                raise RuntimeError('瞄准坐标必须在 90 度内且与样本一一对应')
            if not points and len(samples) not in (9, 15):
                raise RuntimeError("网格必须为三行三列或三行五列")
            if not obj:
                factory = unreal.AimOffsetBlendSpaceFactoryNew()
                factory.set_editor_property('target_skeleton', samples[0].get_editor_property('skeleton'))
                folder, name = path.rsplit('/', 1)
                obj = unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, folder, unreal.AimOffsetBlendSpace, factory)
            if points:
                ok = unreal.BBBAnimationGraphEditorLibrary.configure_aim_offset_samples(
                    obj, samples, [unreal.Vector(x, y, 0) for x, y in points])
            else:
                ok = unreal.BBBAnimationGraphEditorLibrary.configure_aim_offset9_way(obj, samples)
            if not ok:
                raise RuntimeError("瞄准偏移网格写入失败")
            if len(obj.get_editor_property('sample_data')) != len(samples):
                raise RuntimeError("瞄准偏移样本数错误")
            report = {'samples': len(samples)}
        elif action == 'graph' and isinstance(obj, unreal.AnimBlueprint):
            if row.get('air_only'):
                status = unreal.BBBAnimationGraphEditorLibrary.configure_airborne_graph(obj)
                if status != 'Airborne':
                    raise RuntimeError('空中构图失败 ' + status)
            elif not row.get('compile_only'):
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
        if action == 'clip' and 'wrist' in report:
            curves = {str(k).casefold() for k in A.get_animation_curve_names(obj, unreal.RawCurveTrackTypes.RCT_FLOAT)}
            if any('ball' + side + axis not in curves for side in 'lr' for axis in 'xyz'):
                raise RuntimeError("脚位曲线回读失败 " + path)
        if action == 'clip' and 'plants' in report:
            curves = {str(k).casefold() for k in A.get_animation_curve_names(obj, unreal.RawCurveTrackTypes.RCT_FLOAT)}
            required = {'footspeed_l', 'footspeed_r', 'rightfootup', 'stridephase'}
            required.add('groundspeed' if row['mode'] == 'cycle' else 'distance')
            if not required.issubset(curves):
                raise RuntimeError("曲线回读失败 " + path)
        result.append(dict(report, asset=path))
    return json.dumps({'saved': paths, 'verified': result}, ensure_ascii=False)
