import uuid
import hashlib
import json
import math

import unreal

from BBBAssetWritePolicy import require_asset_write
from BBBControlRigAuthoringToolset import _asset
from BBBWeaponSequencePreview import export_animation, mesh_binding as _mesh_binding
from BBBManualActionAuthoring import _source, _save, _digest


def _smoothing_digest(sequence, excluded=()):
    """/** @param sequence	序列 @param excluded	明确允许修改的通道 @return	范围与逐通道数值切线摘要 */"""
    rows = [str(sequence.get_display_rate()), str(sequence.get_tick_resolution()),
            sequence.get_playback_start(), sequence.get_playback_end()]
    getters = ('get_interpolation_mode', 'get_tangent_mode', 'get_tangent_weight_mode',
               'get_arrive_tangent', 'get_leave_tangent', 'get_arrive_tangent_weight', 'get_leave_tangent_weight')
    for binding in sequence.get_bindings():
        rows.append(binding.get_id().export_text())
        for track in binding.get_tracks():
            rows.append(track.get_class().get_name())
            for section in track.get_sections():
                rows.append([section.get_start_frame() if section.has_start_frame() else None,
                             section.get_end_frame() if section.has_end_frame() else None,
                             str(section.get_blend_type()), section.get_is_locked()])
                for channel in section.get_all_channels():
                    name = str(channel.channel_name)
                    if (section.get_path_name(), name) in excluded:
                        continue
                    keys = []
                    for key in channel.get_keys():
                        time = key.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE)
                        keys.append([time.frame_number.value, time.sub_frame, str(key.get_value()),
                                     [str(getattr(key, getter)()) for getter in getters if hasattr(key, getter)]])
                    default = None
                    if hasattr(channel, 'has_default') and channel.has_default():
                        default = str(channel.get_default())
                    rows.append([name, default, keys])
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def smooth_sequence_keys(path, data, write_paths):
    """/** @param path 制作源路径 @param data 当前动作制作源 @param write_paths 明确LS范围 @return 左侧原生切线平滑及轨迹对比 不改变关键姿势 */"""
    from BBBControlRigAuthoringToolset import _pose
    from BBBKeyframeSmoothing import anchor_frames, motion_metrics, quality_failures
    if set(write_paths) != {data['sequence']} or unreal.EditorLevelLibrary.get_pie_worlds(False):
        raise RuntimeError('SMOOTH_LEFT_SCOPE_OR_PIE')
    sequence = _asset(data['sequence'], unreal.LevelSequence)
    request = data['smooth_keys_request']
    controls = set(request.get('control_names', []))
    bones = request.get('validation_bones', [])
    include_base = bool(request.get('include_base'))
    if request.get('apply') and (not controls or not bones):
        raise RuntimeError('SMOOTH_EXPLICIT_CONTROLS_AND_BONES_REQUIRED')
    def layer(target):
        sections = [s for t in _mesh_binding(target, _asset(data['mesh'], unreal.SkeletalMesh)).get_tracks()
                    if isinstance(t, unreal.MovieSceneControlRigParameterTrack) for s in t.get_sections()
                    if s.get_blend_type().blend_type == unreal.MovieSceneBlendType.ADDITIVE]
        if len(sections) != 1:
            raise RuntimeError('SMOOTH_LEFT_SINGLE_OFFSET')
        return sections[0]
    def selected(channel):
        name = str(channel.channel_name)
        control = name.split('.')[0]
        return (not controls or control in controls) and ('.Location.' in name or '.Rotation.' in name)
    def editable_sections(target):
        if not include_base:
            return [layer(target)]
        return [s for t in _mesh_binding(target, _asset(data['mesh'], unreal.SkeletalMesh)).get_tracks()
                if isinstance(t, unreal.MovieSceneControlRigParameterTrack) for s in t.get_sections()]
    def snapshot(target):
        values = {}
        for index, section in enumerate(editable_sections(target)):
            for channel in section.get_all_channels():
                if selected(channel):
                    values[str(index)+':'+str(channel.channel_name)] = [(k.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE).frame_number.value,
                        k.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE).sub_frame, float(k.get_value())) for k in channel.get_keys()]
        return values
    section = layer(sequence)
    summary = []
    for channel in section.get_all_channels():
        if selected(channel) and channel.get_keys():
            keys = channel.get_keys()
            summary.append({'channel': str(channel.channel_name), 'keys': len(keys),
                            'modes': sorted({str(k.get_interpolation_mode()) for k in keys}),
                            'tangents': sorted({str(k.get_tangent_mode()) for k in keys})})
    if not request.get('apply'):
        jumps = []
        for binding in sequence.get_bindings():
            for track in binding.get_tracks():
                if not isinstance(track, unreal.MovieSceneControlRigParameterTrack):
                    continue
                for section in track.get_sections():
                    for channel in section.get_all_channels():
                        name = str(channel.channel_name)
                        if '.Rotation.' not in name or not selected(channel):
                            continue
                        keys = channel.get_keys()
                        for a,b in zip(keys,keys[1:]):
                            if abs(float(b.get_value())-float(a.get_value())) > 180:
                                jumps.append({'channel': name, 'frame': b.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE).frame_number.value,
                                              'from': float(a.get_value()), 'to': float(b.get_value())})
        return {'channels': summary, 'anchors': snapshot(sequence), 'rotation_jumps': jumps,
                'modified': False, 'sequence': data['sequence'], 'display_rate': str(sequence.get_display_rate())}
    source = _asset(data['finger_animation'], unreal.AnimSequence)
    mesh = _asset(data['mesh'], unreal.SkeletalMesh)
    available = {str(channel.channel_name).split('.')[0] for channel in section.get_all_channels()}
    if controls - available:
        raise RuntimeError('SMOOTH_UNKNOWN_CONTROLS: ' + str(sorted(controls - available)))
    signature = _smoothing_digest(sequence)
    parameters = {key: value for key, value in request.items() if key != 'apply'}
    previous = data.get('key_smoothing', {})
    if previous.get('version') == 2 and previous.get('signature') == signature and previous.get('parameters') == parameters:
        data.pop('smooth_keys_request')
        _save(path, data)
        return {'unchanged': True, 'sequence': data['sequence'], 'previous': previous}
    rate = sequence.get_display_rate()
    display_fps = rate.numerator / rate.denominator
    anchor_values = anchor_frames([[key.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE).frame_number.value +
                                  key.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE).sub_frame
                                  for key in channel.get_keys()] for channel in section.get_all_channels() if selected(channel)],
                                  request.get('protected_frames', []))
    if len(anchor_values) < 2:
        raise RuntimeError('SMOOTH_AT_LEAST_TWO_AUTHORED_ANCHORS')
    if anchor_values[0] < sequence.get_playback_start() or anchor_values[-1] >= sequence.get_playback_end():
        raise RuntimeError('SMOOTH_ANCHORS_OUTSIDE_PLAYBACK')
    anchors = [unreal.FrameTime(frame_number=unreal.FrameNumber(value=math.floor(value)),
                                sub_frame=value-math.floor(value)) for value in anchor_values]
    plans = {}
    if request.get('consolidate'):
        include_base = True
        edits = {str(c.channel_name): c for c in layer(sequence).get_all_channels()}
        bases = [s for s in editable_sections(sequence) if s != layer(sequence)]
        if len(bases) != 1:
            raise RuntimeError('SMOOTH_LEFT_SINGLE_BASE')
        base_channels = {str(c.channel_name): c for c in bases[0].get_all_channels()}
        canonical = {name.casefold(): name for name in base_channels}
        def evaluate(channel, time):
            if not channel.get_keys():
                return float(channel.get_default()) if channel.has_default() else 0.0
            frame_value = time.frame_number.value + time.sub_frame
            for key in channel.get_keys():
                stamp = key.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE)
                if abs(stamp.frame_number.value+stamp.sub_frame-frame_value) < 0.000001:
                    return float(key.get_value())
            seconds = (time.frame_number.value + time.sub_frame) * rate.denominator/rate.numerator
            bounds = channel.compute_effective_range()
            bounds.set_start_seconds(seconds)
            bounds.set_end_seconds(seconds + rate.denominator/rate.numerator)
            return float(channel.evaluate_keys(bounds, sequence.get_tick_resolution())[0])
        for control in sorted(controls):
            for kind in ('Location','Rotation'):
                for axis in ('X','Y','Z'):
                    name = control+'.'+kind+'.'+axis
                    name = canonical.get(name.casefold(), name)
                    if name not in base_channels or name not in edits:
                        continue
                    fixed = evaluate(base_channels[name], anchors[0])
                    totals = [(time, evaluate(base_channels[name], time)+evaluate(edits[name], time)) for time in anchors]
                    plans[name] = (fixed, totals)
    def write(target):
        for edit in editable_sections(target):
            for channel in edit.get_all_channels():
                if selected(channel):
                    rows = [(key.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE), key.get_value()) for key in channel.get_keys()]
                    for key in list(channel.get_keys()):
                        channel.remove_key(key)
                    for time, number in rows:
                        channel.add_key(time.frame_number, number, time.sub_frame, unreal.MovieSceneTimeUnit.DISPLAY_RATE,
                                        unreal.MovieSceneKeyInterpolation.SMART_AUTO)
        if plans:
            edit = layer(target)
            base = [s for s in editable_sections(target) if s != edit][0]
            bc = {str(c.channel_name): c for c in base.get_all_channels()}
            ec = {str(c.channel_name): c for c in edit.get_all_channels()}
            for name, (fixed, totals) in plans.items():
                for key in list(bc[name].get_keys()):
                    bc[name].remove_key(key)
                bc[name].set_default(fixed)
                for key in list(ec[name].get_keys()):
                    ec[name].remove_key(key)
                for time, total in totals:
                    ec[name].add_key(time.frame_number, total-fixed, time.sub_frame, unreal.MovieSceneTimeUnit.DISPLAY_RATE,
                                     unreal.MovieSceneKeyInterpolation.SMART_AUTO)
    def verify(target, original):
        if not plans:
            return snapshot(target) == original
        edit = layer(target)
        base = [s for s in editable_sections(target) if s != edit][0]
        bc = {str(c.channel_name): c for c in base.get_all_channels()}
        ec = {str(c.channel_name): c for c in edit.get_all_channels()}
        return all(abs(evaluate(bc[name], time)+evaluate(ec[name], time)-total) < 0.0001
                   for name, (_,totals) in plans.items() for time,total in totals)
    def metrics(animation):
        result = {}
        count = animation.data_model_interface.get_number_of_keys()
        sample_rate = animation.data_model_interface.get_frame_rate()
        fps = sample_rate.numerator / sample_rate.denominator
        for bone in bones:
            poses = [unreal.AnimPoseExtensions.get_bone_pose(_pose(animation, mesh, i / fps), bone,
                     unreal.AnimPoseSpaces.WORLD) for i in range(count)]
            result[bone] = motion_metrics([pose.translation.to_tuple() for pose in poses],
                                         [pose.rotation.to_tuple() for pose in poses], fps, display_fps)
        return result
    def key_pose_errors(first, second):
        maximum_position = 0.0
        maximum_rotation = 0.0
        for frame in anchor_values:
            time = frame / display_fps
            if time > min(first.get_play_length(), second.get_play_length()) + 0.00001:
                raise RuntimeError('SMOOTH_EXPORT_MISSES_ANCHOR')
            left = _pose(first, mesh, time)
            right = _pose(second, mesh, time)
            for bone in bones:
                a = unreal.AnimPoseExtensions.get_bone_pose(left, bone, unreal.AnimPoseSpaces.WORLD)
                b = unreal.AnimPoseExtensions.get_bone_pose(right, bone, unreal.AnimPoseSpaces.WORLD)
                position = (a.translation - b.translation).length()
                dot = abs(sum(x * y for x, y in zip(a.rotation.to_tuple(), b.rotation.to_tuple())))
                angle = math.degrees(2 * math.acos(min(1.0, dot)))
                maximum_position = max(maximum_position, position)
                maximum_rotation = max(maximum_rotation, angle)
        return {'position_cm': maximum_position, 'rotation_deg': maximum_rotation}
    def protected_digest(target):
        excluded = set()
        for edit in editable_sections(target):
            for channel in edit.get_all_channels():
                if selected(channel):
                    excluded.add((edit.get_path_name(), str(channel.channel_name)))
        return _smoothing_digest(target, excluded)
    scope = unreal.new_object(unreal.LevelSequence, name='BBBLeftSmartAuto_' + uuid.uuid4().hex)
    try:
        bone_names = {str(name) for name in source.data_model_interface.get_bone_track_names()}
        if set(bones) - bone_names:
            raise RuntimeError('SMOOTH_UNKNOWN_VALIDATION_BONES')
        before = _export(sequence, source, mesh, scope, 'Before')
        candidate = _copy_sequence(sequence, scope, 'Candidate')
        _export(candidate, source, mesh, scope, 'Initialize', False)
        write(candidate)
        after = _export(candidate, source, mesh, scope, 'After')
        original = snapshot(sequence)
        if not verify(candidate, original):
            raise RuntimeError('SMOOTH_LEFT_KEY_POSES_CHANGED')
        errors = key_pose_errors(before, after)
        if errors['position_cm'] > 0.05 or errors['rotation_deg'] > 0.25:
            raise RuntimeError('SMOOTH_EXPORTED_ANCHOR_CHANGED: ' + json.dumps(errors))
        before_metrics, after_metrics = metrics(before), metrics(after)
        failures = quality_failures(before_metrics, after_metrics)
        if failures:
            return {'modified': False, 'status': 'rejected_quality', 'failures': failures,
                    'before': before_metrics, 'after': after_metrics, 'anchor_pose_errors': errors}
        preserved = protected_digest(sequence)
        if protected_digest(candidate) != preserved:
            raise RuntimeError('SMOOTH_CANDIDATE_UNRELATED_CHANNEL_CHANGED')
        require_asset_write([sequence])
        write(sequence)
        if not verify(sequence, original) or protected_digest(sequence) != preserved:
            raise RuntimeError('SMOOTH_LEFT_UNRELATED_KEYS_CHANGED')
        if not unreal.EditorAssetLibrary.save_loaded_asset(sequence, False):
            raise RuntimeError('SMOOTH_LEFT_SAVE')
        data.pop('smooth_keys_request')
        result = {'version': 2, 'parameters': parameters, 'signature': _smoothing_digest(sequence),
                  'anchor_frames': anchor_values, 'anchor_pose_errors': errors,
                  'validation': '120fps_export_sampled_poses', 'interpolation': 'UE_SMART_AUTO', 'key_times_and_values_preserved': not bool(plans),
                  'keyed_control_poses_preserved': True, 'consolidated_left_controls': sorted(plans),
                  'keyed_poses_and_attachments_preserved': True, 'include_base': include_base, 'channels': summary,
                  'before': before_metrics, 'after': after_metrics}
        data.pop('left_smoothing', None)
        data['key_smoothing'] = result
        data['runtime_applied'] = False
        _save(path, data)
        return result
    finally:
        unreal.purge_object_references(scope, True)


def sync_weapon_attachment(path, data, write_paths):
    """/** @param path 制作源 @param data 动作配置 @param write_paths 唯一序列 @return 最新挂接基准及原有相对运动保持结果 */"""
    from BBBControlRigAuthoringToolset import _transform, _read_transform
    if set(write_paths) != {data['sequence']}:
        raise RuntimeError('SYNC_ATTACHMENT_SEQUENCE_SCOPE')
    sequence = _asset(data['sequence'], unreal.LevelSequence)
    definition = _asset(data['definition'], unreal.DataAsset)
    old = _transform(data['weapon_preview']['spawn_offset'])
    new = definition.get_editor_property('spawn_offset')
    bindings = [b for b in sequence.get_bindings() if b.get_name() == 'Weapon']
    tracks = bindings[0].find_tracks_by_type(unreal.MovieScene3DTransformTrack) if len(bindings) == 1 else []
    if len(tracks) != 1 or len(tracks[0].get_sections()) != 1:
        raise RuntimeError('SYNC_ATTACHMENT_SINGLE_TRANSFORM')
    section = tracks[0].get_sections()[0]
    channels = list(section.get_all_channels())
    keys = [list(c.get_keys()) for c in channels]
    times = [[(k.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE).frame_number.value,
               k.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE).sub_frame) for k in row] for row in keys]
    if len(channels) != 9 or any(t != times[0] for t in times):
        raise RuntimeError('SYNC_ATTACHMENT_ALIGNED_TRANSFORM_KEYS_REQUIRED')
    def convert(values):
        value = unreal.Transform(location=unreal.Vector(*values[:3]),
            rotation=unreal.Rotator(roll=values[3], pitch=values[4], yaw=values[5]), scale=unreal.Vector(*values[6:9]))
        value = value.make_relative(old) * new
        angles = value.rotation.rotator()
        return list(value.translation.to_tuple()) + [angles.roll, angles.pitch, angles.yaw] + list(value.scale3d.to_tuple())
    defaults = convert([float(c.get_default()) for c in channels])
    rows = [convert([float(row[i].get_value()) for row in keys]) for i in range(len(keys[0]))]
    protected = _channel_digest(sequence, [section])
    require_asset_write([sequence])
    for index, channel in enumerate(channels):
        channel.set_default(defaults[index])
        for key, values in zip(keys[index], rows):
            key.set_value(values[index])
    if _channel_digest(sequence, [section]) != protected:
        raise RuntimeError('SYNC_ATTACHMENT_OTHER_TRACKS_CHANGED')
    if not unreal.EditorAssetLibrary.save_loaded_asset(sequence, False):
        raise RuntimeError('SYNC_ATTACHMENT_SAVE')
    data['weapon_preview']['spawn_offset'] = _read_transform(new)
    data.pop('sync_weapon_attachment_request')
    data['runtime_applied'] = False
    _save(path, data)
    return {'spawn_offset': _read_transform(new), 'relative_motion_preserved': True,
            'transform_key_times_preserved': True, 'other_tracks_preserved': True, 'keys_per_channel': len(keys[0])}


def inspect_editor_grip(path, data, write_paths):
    """/** @param path 制作源路径 @param data 制作源 @param write_paths 明确序列范围 @return 当前编辑器实例的真实手枪关系 不创建另一播放器 */"""
    from BBBControlRigAuthoringToolset import _read_transform, _key
    sequence = _asset(data['sequence'], unreal.LevelSequence)
    if set(write_paths) != {data['sequence']}:
        raise RuntimeError('EDITOR_GRIP_SCOPE')
    if unreal.LevelSequenceEditorBlueprintLibrary.get_current_level_sequence() != sequence:
        raise RuntimeError('EDITOR_GRIP_SEQUENCE_NOT_OPEN')
    rows = []
    for binding in sequence.get_bindings():
        identifier = unreal.MovieSceneObjectBindingID()
        identifier.set_editor_property('guid', binding.get_id())
        for actor in unreal.LevelSequenceEditorBlueprintLibrary.get_bound_objects(identifier):
            if not isinstance(actor, unreal.SkeletalMeshActor):
                continue
            component = actor.skeletal_mesh_component
            sockets = ['hand_r', 'hand_l', 'WeaponGrip_R', 'LeftHand', 'Root_joint']
            rows.append({'binding': binding.get_name(), 'world': _read_transform(actor.get_actor_transform()),
                         'relative': _read_transform(actor.root_component.get_relative_transform()),
                         'sockets': {n: _read_transform(component.get_socket_transform(n, unreal.RelativeTransformSpace.RTS_WORLD))
                                     for n in sockets if component.does_socket_exist(n)}})
    rigs = []
    for proxy in unreal.ControlRigSequencerLibrary.get_control_rigs(sequence):
        hierarchy = proxy.control_rig.get_hierarchy()
        rigs.append({n: _read_transform(hierarchy.get_global_transform(_key(n))) for n in ('hand_l','hand_r')})
    tracks = []
    request = data['inspect_editor_grip_request']
    paths = request.get('root_tracks', []) if isinstance(request, dict) else []
    for animation_path in paths:
        if not animation_path.startswith(data['weapon_root'] + '/Animation/Sequence/'):
            raise RuntimeError('EDITOR_GRIP_ROOT_TRACK_SCOPE')
        animation = _asset(animation_path, unreal.AnimSequence)
        bones = list(animation.data_model_interface.get_bone_track_names())
        root = str(bones[0])
        values = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(animation, root)
        tracks.append({'animation': animation_path, 'bone': root, 'keys': [_read_transform(v) for v in values]})
    finger_check = None
    if isinstance(request, dict) and request.get('verify_fingers'):
        from BBBControlRigAuthoringToolset import _pose
        mesh = _asset(data['mesh'], unreal.SkeletalMesh)
        frame = unreal.LevelSequenceEditorBlueprintLibrary.get_current_time()
        rate = sequence.get_display_rate()
        reference = _pose(_asset(data['finger_animation'], unreal.AnimSequence), mesh,
                          frame * rate.denominator / rate.numerator)
        errors = []
        for binding in sequence.get_bindings():
            identifier = unreal.MovieSceneObjectBindingID()
            identifier.set_editor_property('guid', binding.get_id())
            for actor in unreal.LevelSequenceEditorBlueprintLibrary.get_bound_objects(identifier):
                if not isinstance(actor, unreal.SkeletalMeshActor):
                    continue
                component = actor.skeletal_mesh_component
                displayed = component.get_skeletal_mesh_asset()
                if displayed.get_editor_property('skeleton') != mesh.get_editor_property('skeleton'):
                    continue
                for side in ('l', 'r'):
                    for finger in ('thumb', 'index', 'middle', 'ring', 'pinky'):
                        for joint in (1, 2, 3):
                            bone = f'{finger}_{joint:02}_{side}'
                            parent = component.get_parent_bone(bone)
                            local = component.get_socket_transform(bone, unreal.RelativeTransformSpace.RTS_COMPONENT).make_relative(
                                component.get_socket_transform(parent, unreal.RelativeTransformSpace.RTS_COMPONENT))
                            expected = unreal.AnimPoseExtensions.get_bone_pose(reference, bone, unreal.AnimPoseSpaces.LOCAL)
                            dot = abs(sum(a*b for a,b in zip(local.rotation.to_tuple(), expected.rotation.to_tuple())))
                            errors.append({'bone': bone, 'degrees': math.degrees(2*math.acos(min(1.0, dot)))})
        if len(errors) != 30:
            raise RuntimeError('EDITOR_FINGER_COMPONENT_COUNT')
        finger_check = {'bones': len(errors), 'maximum_rotation_error_degrees': max(row['degrees'] for row in errors),
                        'worst': sorted(errors, key=lambda row: row['degrees'], reverse=True)[:3]}
    data.pop('inspect_editor_grip_request')
    _save(path, data)
    return {'frame': unreal.LevelSequenceEditorBlueprintLibrary.get_current_time(), 'editor_bound_actors': rows,
            'rigs': rigs, 'root_tracks': tracks, 'live_finger_check': finger_check}



def _finger_channel_digest(sequence):
    """/** @param sequence	动作制作序列 @return	全部手指通道摘要 用于禁止位置对齐改写指骨 */"""
    rows = []
    for binding in sequence.get_bindings():
        for track in binding.get_tracks():
            for section in track.get_sections():
                for channel in section.get_all_channels():
                    if not str(channel.channel_name).startswith('fk_'):
                        continue
                    keys = [(key.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE).frame_number.value,
                             key.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE).sub_frame, str(key.get_value()))
                            for key in channel.get_keys()]
                    default = str(channel.get_default()) if channel.has_default() else None
                    rows.append([str(channel.channel_name), default, keys])
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def match_grip_endpoints(path, data, write_paths):
    """/** @param path 制作源路径 @param data 动作制作源 @param write_paths 明确序列范围 @return 原生叠加首尾握姿匹配与导出回读 */"""
    from BBBControlRigAuthoringToolset import _pose, _key
    request = data['grip_endpoints_request']
    required = {data['sequence']}
    if data.get('runtime_right_wrist_preview'):
        required.add(data['rig'])
    if set(write_paths) != required:
        raise RuntimeError('GRIP_ENDPOINT_WRITE_SCOPE')
    sequence = _asset(data['sequence'], unreal.LevelSequence)
    prepare_right_wrist_preview(data, sequence)
    mesh = _asset(data['mesh'], unreal.SkeletalMesh)
    source = _asset(data['finger_animation'], unreal.AnimSequence)
    reference = _asset(request['animation'], unreal.AnimSequence)
    if not request['animation'].startswith(data['weapon_root'] + '/Animation/Sequence/'):
        raise RuntimeError('GRIP_ENDPOINT_REFERENCE_SCOPE')
    frames = request['frames']
    if len(frames) not in (2, 4):
        raise RuntimeError('GRIP_ENDPOINT_WINDOW_COUNT')
    last = sequence.get_playback_end()-1
    first, release = frames[:2]
    acquire = frames[2] if len(frames) == 4 else last+1
    endpoints = (first, last) if len(frames) == 4 else (first,)
    boundaries = (release, acquire) if len(frames) == 4 else (release,)
    if request.get('end_only'):
        if len(frames) != 4:
            raise RuntimeError('GRIP_ENDPOINT_END_WINDOW_REQUIRED')
        endpoints = (last,)
        boundaries = (acquire,)
    if len(frames) == 4 and frames[3] != last:
        raise RuntimeError('GRIP_ENDPOINT_LAST_FRAME')
    if len(frames) == 2 and not 0 < release < last:
        raise RuntimeError('GRIP_ENDPOINT_ENTRY_FRAMES')
    if first != 0 or (len(frames) == 4 and not first < release < acquire < last):
        raise RuntimeError('GRIP_ENDPOINT_FRAMES')
    def layers(target):
        sections = [s for b in target.get_bindings() for t in b.get_tracks()
                    if isinstance(t, unreal.MovieSceneControlRigParameterTrack) for s in t.get_sections()]
        base = [s for s in sections if s.get_blend_type().blend_type == unreal.MovieSceneBlendType.ABSOLUTE]
        edit = [s for s in sections if s.get_blend_type().blend_type == unreal.MovieSceneBlendType.ADDITIVE]
        if len(base) != 1 or len(edit) != 1:
            raise RuntimeError('GRIP_ENDPOINT_SINGLE_OFFSET')
        return base[0], edit[0]
    base, edit = layers(sequence)
    base_channels = {str(c.channel_name): c for c in base.get_all_channels()}
    edit_channels = {str(c.channel_name): c for c in edit.get_all_channels()}
    rate = sequence.get_display_rate()
    def value(channel, frame):
        if not channel.get_keys():
            return float(channel.get_default()) if channel.has_default() else 0.0
        bounds = channel.compute_effective_range()
        bounds.set_start_seconds(frame * rate.denominator / rate.numerator)
        bounds.set_end_seconds((frame+1) * rate.denominator / rate.numerator)
        return float(channel.evaluate_keys(bounds, rate)[0])
    reference_pose = _pose(reference, mesh, 0.0)
    get = lambda pose, name: unreal.AnimPoseExtensions.get_bone_pose(pose, name, unreal.AnimPoseSpaces.WORLD)
    relative = get(reference_pose, 'hand_l').make_relative(get(reference_pose, 'hand_r'))
    asset = _asset(data['rig'], unreal.ControlRigBlueprint)
    hierarchy = asset.hierarchy
    hand_offset = hierarchy.get_global_control_offset_transform(_key('hand_l_ik_ctrl', 'CONTROL'), True)
    sides = request.get('finger_sides', [])
    if set(sides)-{'l', 'r'}:
        raise RuntimeError('GRIP_ENDPOINT_FINGER_SIDES')
    fingers = [f'{f}_{j:02}_{s}' for s in sides for f in ('thumb', 'index', 'middle', 'ring', 'pinky') for j in (1,2,3)]
    local_reference = {n: unreal.AnimPoseExtensions.get_bone_pose(reference_pose, n, unreal.AnimPoseSpaces.LOCAL) for n in fingers}
    if request.get('grip_recipe_path'):
        from pathlib import Path
        from BBBGripAuthoringToolset import _safe_file, _recipe, _transform
        project = Path(unreal.Paths.project_dir()).resolve()
        grip_path = _safe_file(project, data['weapon_root'], request['grip_recipe_path'])
        grip = _recipe(grip_path, data['weapon_root'])
        if grip['animation'] != request['animation'] or not grip.get('manual_edit', {}).get('definitionApplied'):
            raise RuntimeError('GRIP_ENDPOINT_MANUAL_REFERENCE_REQUIRED')
        values = grip['solution']
        relative = _transform(values['component_pose']['hand_l']).make_relative(_transform(values['component_pose']['hand_r']))
        local_reference = {n: _transform(values['local_pose'][n]) for n in fingers}
    encoded = unreal.EditorAssetLibrary.get_metadata_tag(sequence, 'BBB_RuntimeRightWristPreview')
    delta = unreal.Quat(*json.loads(encoded)) if encoded else unreal.Quat(0.0, 0.0, 0.0, 1.0)
    scope = unreal.new_object(unreal.LevelSequence, name='BBBGripEndpoints_' + uuid.uuid4().hex)
    try:
        before = _export(sequence, source, mesh, scope, 'Before')
        targets = {}
        expected = {}
        for frame in endpoints:
            pose = _pose(before, mesh, frame * rate.denominator / rate.numerator)
            right = get(pose, 'hand_r')
            parent = get(pose, 'lowerarm_r').rotation
            right.rotation = (parent * delta * parent.inversed() * right.rotation).normalized()
            desired = relative * right
            expected[frame] = desired
            control = desired.make_relative(hand_offset)
            euler = control.rotation.rotator()
            numbers = list(control.translation.to_tuple()) + [euler.roll, euler.pitch, euler.yaw]
            names = ['hand_l_ik_ctrl.' + kind + '.' + axis for kind in ('Location', 'Rotation') for axis in ('X','Y','Z')]
            for name, number in zip(names, numbers):
                targets.setdefault(name, {})[frame] = number - value(base_channels[name], frame)
            for bone in fingers:
                key = _key('fk_' + bone, 'CONTROL')
                parent_key = hierarchy.get_parents(key)[0]
                offset = hierarchy.get_global_control_offset_transform(key, True).make_relative(hierarchy.get_global_transform(parent_key, True))
                rotation = (offset.rotation.inversed() * local_reference[bone].rotation).normalized().rotator()
                for axis, number in zip(('X','Y','Z'), (rotation.roll, rotation.pitch, rotation.yaw)):
                    name = 'fk_' + bone + '.Rotation.' + axis
                    targets.setdefault(name, {})[frame] = number - value(base_channels[name], frame)
        for name, points in targets.items():
            for frame in boundaries:
                points[frame] = value(edit_channels[name], frame)
        def write(target):
            _, layer = layers(target)
            layer.set_is_locked(False)
            channels = {str(c.channel_name): c for c in layer.get_all_channels()}
            for name, points in targets.items():
                channel = channels[name]
                for key in list(channel.get_keys()):
                    frame = key.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE).frame_number.value
                    if (first in endpoints and frame <= release) or (last in endpoints and frame >= acquire):
                        channel.remove_key(key)
                for frame in sorted(points):
                    channel.add_key(unreal.FrameNumber(value=frame), points[frame], 0.0,
                                    unreal.MovieSceneTimeUnit.DISPLAY_RATE, unreal.MovieSceneKeyInterpolation.AUTO)
        preserved = _channel_digest(sequence, [edit])
        finger_signature = _finger_channel_digest(sequence)
        candidate = _copy_sequence(sequence, scope, 'Candidate')
        _export(candidate, source, mesh, scope, 'Initialize', False)
        write(candidate)
        if not sides and _finger_channel_digest(candidate) != finger_signature:
            raise RuntimeError('GRIP_ENDPOINT_FINGER_CHANNELS_CHANGED')
        after = _export(candidate, source, mesh, scope, 'After')
        maximum, angle = 0.0, 0.0
        positions = []
        for frame in endpoints:
            pose = _pose(after, mesh, frame * rate.denominator / rate.numerator)
            actual, target = get(pose, 'hand_l'), expected[frame]
            maximum = max(maximum, (actual.translation-target.translation).length())
            positions.append({'frame': frame, 'actual': list(actual.translation.to_tuple()), 'target': list(target.translation.to_tuple())})
            cosine = abs(sum(a*b for a,b in zip(actual.rotation.to_tuple(), target.rotation.to_tuple())))
            angle = max(angle, math.degrees(2*math.acos(min(1.0,cosine))))
            for name in fingers:
                actual = unreal.AnimPoseExtensions.get_bone_pose(pose, name, unreal.AnimPoseSpaces.LOCAL)
                cosine = abs(sum(a*b for a,b in zip(actual.rotation.to_tuple(), local_reference[name].rotation.to_tuple())))
                angle = max(angle, math.degrees(2*math.acos(min(1.0,cosine))))
        if maximum > 0.03 or angle > 0.1:
            raise RuntimeError('GRIP_ENDPOINT_POSE cm=%f degrees=%f positions=%s' % (maximum, angle, positions))
        require_asset_write([sequence])
        write(sequence)
        if not sides and _finger_channel_digest(sequence) != finger_signature:
            raise RuntimeError('GRIP_ENDPOINT_FINGER_CHANNELS_CHANGED')
        if _channel_digest(sequence, [edit]) != preserved:
            raise RuntimeError('GRIP_ENDPOINT_UNRELATED_LAYERS_CHANGED')
        if not unreal.EditorAssetLibrary.save_loaded_asset(sequence, False):
            raise RuntimeError('GRIP_ENDPOINT_SAVE')
        data.pop('grip_endpoints_request')
        result = {'reference': request['animation'], 'frames': request['frames'], 'position_error_cm': maximum,
                  'rotation_error_degrees': angle, 'native_offset_keys': True, 'middle_keys_preserved': True}
        data['grip_endpoints'] = result
        data['runtime_applied'] = False
        _save(path, data)
        unreal.LevelSequenceEditorBlueprintLibrary.open_level_sequence(sequence)
        unreal.LevelSequenceEditorBlueprintLibrary.set_current_time(0)
        unreal.LevelSequenceEditorBlueprintLibrary.force_update()
        return result
    finally:
        unreal.purge_object_references(scope, True)


def inspect_timeline_window(sequence):
    """/** @param sequence 当前序列 @return 时间范围与轨道边界 供跨帧核验 */"""
    sections = []
    for binding in sequence.get_bindings():
        for track in binding.get_tracks():
            for section in track.get_sections():
                sections.append({'binding': binding.get_name(), 'track': track.get_class().get_name(),
                    'start': section.get_start_frame() if section.has_start_frame() else None,
                    'end': section.get_end_frame() if section.has_end_frame() else None})
    ranges = {'view': [str(sequence.get_view_range_start()), str(sequence.get_view_range_end())],
              'work': [str(sequence.get_work_range_start()), str(sequence.get_work_range_end())],
              'sections': sections, 'rate': str(sequence.get_display_rate()),
              'tick': str(sequence.get_tick_resolution())}
    ranges['current_frame'] = unreal.LevelSequenceEditorBlueprintLibrary.get_current_time()
    native = getattr(unreal, 'BBBSequencerViewEditorLibrary', None)
    if native is not None:
        ranges['instance'] = json.loads(native.inspect_timeline(sequence.get_path_name(), False))
    slate = unreal.load_class(None, '/Script/SlateInspectorToolset.SlateInspectorToolset')
    if slate is not None:
        toolset = unreal.get_default_object(slate)
        ranges['windows'] = toolset.call_method('Snapshot', ('', 0, False))
    return ranges


def repair_timeline_range(sequence, reopen=True):
    """Repair invalid editor ranges without altering animation channels or valid zoom."""
    before = {'view': [sequence.get_view_range_start(), sequence.get_view_range_end()],
              'work': [sequence.get_work_range_start(), sequence.get_work_range_end()]}
    invalid = any(not all(math.isfinite(v) for v in bounds) or bounds[1] <= bounds[0]
                  for bounds in before.values())
    if not invalid:
        return {'repaired': False, **before}
    signature = _channel_digest(sequence)
    playback = [sequence.get_playback_start(), sequence.get_playback_end()]
    rate = sequence.get_display_rate()
    start, end = [frame * rate.denominator / rate.numerator for frame in playback]
    if end <= start:
        raise RuntimeError('TIMELINE_INVALID_PLAYBACK_RANGE')
    margin = max((end - start) * 0.05, rate.denominator / rate.numerator)
    bounds = [start - margin, end + margin]
    require_asset_write([sequence])
    native = getattr(unreal, 'BBBSequencerViewEditorLibrary', None)
    if native is not None and reopen:
        instance = json.loads(native.inspect_timeline(sequence.get_path_name(), True))
        if 'error' not in instance:
            if not instance.get('viewFinite'):
                raise RuntimeError('TIMELINE_INSTANCE_STILL_INVALID')
            if _channel_digest(sequence) != signature or playback != [sequence.get_playback_start(), sequence.get_playback_end()]:
                raise RuntimeError('TIMELINE_CHANNELS_CHANGED')
            return {'repaired': True, 'instance': instance,
                    'channels_preserved': True, 'playback_preserved': True}
    editors = unreal.get_editor_subsystem(unreal.AssetEditorSubsystem)
    closed_editors = editors.close_all_editors_for_asset(sequence)
    unreal.LevelSequenceEditorBlueprintLibrary.close_level_sequence()
    sequence.set_work_range_start(bounds[0])
    sequence.set_work_range_end(bounds[1])
    sequence.set_view_range_start(bounds[0])
    sequence.set_view_range_end(bounds[1])
    if not unreal.EditorAssetLibrary.save_loaded_asset(sequence, False):
        raise RuntimeError('TIMELINE_RANGE_SAVE')
    if reopen:
        unreal.LevelSequenceEditorBlueprintLibrary.open_level_sequence(sequence)
        unreal.LevelSequenceEditorBlueprintLibrary.set_current_time(playback[0])
        unreal.LevelSequenceEditorBlueprintLibrary.refresh_current_level_sequence()
        unreal.LevelSequenceEditorBlueprintLibrary.force_update()
    after = {'view': [sequence.get_view_range_start(), sequence.get_view_range_end()],
             'work': [sequence.get_work_range_start(), sequence.get_work_range_end()]}
    if any(not all(math.isfinite(v) for v in values) or values[1] <= values[0] for values in after.values()):
        raise RuntimeError('TIMELINE_RANGE_READBACK')
    if _channel_digest(sequence) != signature or playback != [sequence.get_playback_start(), sequence.get_playback_end()]:
        raise RuntimeError('TIMELINE_CHANNELS_CHANGED')
    return {'repaired': True, 'before': {key: [v if math.isfinite(v) else str(v) for v in values]
                                        for key, values in before.items()},
            **after, 'closed_asset_editors': closed_editors,
            'channels_preserved': True, 'playback_preserved': True, 'reopened': reopen}


def sync_reload_timing(path, data, write_paths):
    """Apply explicit magazine frame timing to both configured montages, retaining notify instances."""
    if data['action'] != 'reload' or unreal.EditorLevelLibrary.get_pie_worlds(False):
        raise RuntimeError('RELOAD_TIMING_EDITOR_ONLY')
    single = data.get('single_reload_application_timing')
    timing = single or data['rifle_reload_timing']
    fps = float(timing['display_fps'])
    out_time, in_time = ((timing['held_object_frames'][0] / fps, timing['load_frame'] / fps) if single
                         else (timing['magazine_out_frame'] / fps, timing['magazine_in_frame'] / fps))
    duration = _asset(data['output_animation'], unreal.AnimSequence).get_play_length() if single else None
    if single and (not data.get('runtime_applied') or in_time >= duration):
        raise RuntimeError('SINGLE_RELOAD_REQUIRES_APPLIED_BAKE')
    scale = float(data['source_time_scale']) if timing.get('time_space') == 'common_source' else 1.0
    if not math.isfinite(scale) or scale <= 0:
        raise RuntimeError('RELOAD_TIMING_SOURCE_SCALE')
    out_time, in_time = out_time / scale, in_time / scale
    if not 0 < out_time < in_time or not all(math.isfinite(v) for v in (out_time, in_time)):
        raise RuntimeError('RELOAD_TIMING_FRAME_RANGE')
    definition = _asset(data['definition'], unreal.DataAsset)
    owners = [definition.get_editor_property(name) for name in ('character_reload_montage', 'equipment_reload_montage')]
    if set(write_paths) != {owner.get_path_name().split('.')[0] for owner in owners}:
        raise RuntimeError('RELOAD_TIMING_WRITE_SCOPE')
    from BBBManualActionAuthoring import _single_segment
    library = unreal.AnimationLibrary
    reports = []
    metadata = ('TriggerWeightThreshold', 'MontageTickType', 'NotifyTriggerChance',
                'NotifyFilterType', 'NotifyFilterLOD', 'bCanBeFilteredViaRequest',
                'bTriggerOnDedicatedServer', 'bTriggerOnFollower')
    for role, owner in zip(('character', 'weapon'), owners):
        segment = _single_segment(owner)
        if role == 'character' and abs(segment.get_editor_property('anim_play_rate') - 1.0) > 1e-6:
            raise RuntimeError('RELOAD_TIMING_REQUIRES_UNIT_RATE')
        original = list(library.get_animation_notify_events(owner))
        native = json.loads(unreal.BBBHandPoseLayerEditorLibrary.inspect_animation_notify_timing(owner))['events']
        track_names = list(library.get_animation_notify_track_names(owner))
        plans = []
        time_scale = duration / owner.get_play_length() if single and role == 'weapon' else 1.0
        for event, row in zip(original, native):
            state = event.get_editor_property('notify_state_class')
            notify = state or event.get_editor_property('notify')
            name = notify.get_class().get_name() if notify else ''
            matches = [str(t) for t in track_names if any(
                (e.get_editor_property('notify_state_class') or e.get_editor_property('notify')) == notify
                for e in library.get_animation_notify_events_for_track(owner, t))]
            if len(matches) != 1:
                raise RuntimeError('RELOAD_TIMING_TRACK_IDENTITY')
            track = matches[0]
            start, end = row['nativeTriggerTime'], row['nativeEndTriggerTime']
            new_start, new_end = start * time_scale, end * time_scale
            if single and role == 'character' and name == 'BBBCharacterHeldObjectDisplayAnimNotifyState':
                new_start, new_end = out_time, in_time
            elif role == 'character' and name == 'BBBCharacterOldMagazineDisplayAnimNotifyState':
                new_start = out_time
            elif role == 'character' and name == 'BBBCharacterNewMagazineDisplayAnimNotifyState':
                new_end = in_time
            elif role == 'weapon' and name == 'BBBEquipmentBoneVisibilityDisplayAnimNotifyState':
                new_start, new_end = (start * time_scale if single else out_time), in_time
            elif role == 'weapon' and name in ('BBBRifleLoadMagazineLogicAnimNotifyState', 'BBBEquipmentLoadAmmoLogicAnimNotifyState'):
                new_start, new_end = in_time, min(duration, in_time + 1/fps) if single else in_time + (end - start)
            elif single and role == 'weapon' and name in (
                    'BBBEquipmentReloadLifecycleLogicAnimNotifyState', 'BBBRifleReloadLifecycleLogicAnimNotifyState'):
                new_end = duration
            elif single and role == 'weapon' and name == 'BBBEquipmentBlockFireLogicAnimNotifyState':
                new_end = duration - 1/fps
            elif single and role == 'weapon' and name == 'BBBEquipmentAllowFireLogicAnimNotify':
                new_start = new_end = duration - 1/fps
            elif role == 'weapon' and 'reload_end_seconds' in timing and name in (
                    'BBBRifleReloadLifecycleLogicAnimNotifyState', 'BBBEquipmentReloadLifecycleLogicAnimNotifyState',
                    'BBBEquipmentBlockFireLogicAnimNotifyState'):
                new_end = float(timing['reload_end_seconds'])
            elif role == 'weapon' and 'reload_end_seconds' in timing and name == 'BBBEquipmentAllowFireLogicAnimNotify':
                new_start = new_end = float(timing['reload_end_seconds'])
            elif not single and track == 'BBB_MagazineOutAudio':
                new_start = new_end = out_time
            elif track == 'BBB_MagazineInAudio':
                new_start = new_end = in_time
            if new_end < new_start or new_end > (duration if single else owner.get_play_length()) + 1e-5:
                raise RuntimeError('RELOAD_TIMING_NOTIFY_RANGE')
            plans.append((event, notify, state is not None, track, new_start, new_end,
                          abs(new_start-start)>1e-5 or abs(new_end-end)>1e-5))
        kinds = [p[1].get_class().get_name() for p in plans if p[1] is not None]
        required_kinds = (('BBBCharacterOldMagazineDisplayAnimNotifyState', 'BBBCharacterNewMagazineDisplayAnimNotifyState')
                          if role == 'character' else ('BBBEquipmentBoneVisibilityDisplayAnimNotifyState',))
        if single and role == 'character':
            if not kinds or any(kind != 'BBBCharacterHeldObjectDisplayAnimNotifyState' for kind in kinds):
                raise RuntimeError('SINGLE_RELOAD_HELD_OBJECT_NOTIFIES_REQUIRED')
        elif any(kinds.count(kind) != 1 for kind in required_kinds):
            raise RuntimeError('RELOAD_TIMING_REQUIRES_MAGAZINE_RELOAD')
        if role == 'weapon' and sum(kinds.count(kind) for kind in
                ('BBBRifleLoadMagazineLogicAnimNotifyState', 'BBBEquipmentLoadAmmoLogicAnimNotifyState')) != 1:
            raise RuntimeError('RELOAD_TIMING_LOAD_EVENT_REQUIRED')
        changed_tracks = {p[3] for p in plans if p[6]}
        require_asset_write([owner])
        if changed_tracks or (single and role == 'weapon'):
            owner.modify()
            if single and role == 'weapon':
                slots = list(owner.get_editor_property('slot_anim_tracks'))
                slot = slots[0]
                anim_track = slot.get_editor_property('anim_track')
                segments = list(anim_track.get_editor_property('anim_segments'))
                segments[0].set_editor_property('anim_play_rate',
                    segments[0].get_editor_property('anim_reference').get_play_length() / duration)
                anim_track.set_editor_property('anim_segments', segments)
                slot.set_editor_property('anim_track', anim_track)
                owner.set_editor_property('slot_anim_tracks', slots)
                output = _asset(data['output_animation'], unreal.AnimSequence)
                owner.controller.set_frame_rate(output.data_model_interface.get_frame_rate())
                owner.controller.set_number_of_frames(unreal.FrameNumber(value=output.data_model_interface.get_number_of_keys()-1))
                if abs(owner.get_play_length() - duration) > 0.00001:
                    raise RuntimeError('SINGLE_RELOAD_WEAPON_LENGTH')
            for track in changed_tracks:
                library.remove_animation_notify_events_by_track(owner, track)
                for event, notify, is_state, event_track, start, end, changed in plans:
                    if event_track != track:
                        continue
                    if is_state:
                        library.add_animation_notify_state_event_object(owner, start, end-start, notify, track)
                    else:
                        library.add_animation_notify_event_object(owner, start, notify, track)
            actual = list(library.get_animation_notify_events(owner))
            for event, notify, is_state, track, start, end, changed in plans:
                matches = [e for e in actual if (e.get_editor_property('notify_state_class') or e.get_editor_property('notify')) == notify]
                if len(matches) != 1:
                    raise RuntimeError('RELOAD_TIMING_INSTANCE_IDENTITY')
                if track in changed_tracks:
                    for prop in metadata:
                        if matches[0].get_editor_property(prop) != event.get_editor_property(prop):
                            raise RuntimeError('RELOAD_TIMING_METADATA_CHANGED: ' + prop)
            if not unreal.EditorAssetLibrary.save_loaded_asset(owner, False):
                raise RuntimeError('RELOAD_TIMING_SAVE')
        after = json.loads(unreal.BBBHandPoseLayerEditorLibrary.inspect_animation_notify_timing(owner))['events']
        if len(after) != len(plans):
            raise RuntimeError('RELOAD_TIMING_EVENT_COUNT')
        for event, notify, is_state, track, start, end, changed in plans:
            rows = [r for r in after if r['notifyInstance'] == notify.get_path_name()]
            if len(rows) != 1 or abs(rows[0]['nativeTriggerTime']-start)>1e-5 or abs(rows[0]['nativeEndTriggerTime']-end)>1e-5:
                raise RuntimeError('RELOAD_TIMING_READBACK')
        reports.append({'montage': owner.get_path_name(), 'changed_tracks': sorted(changed_tracks),
                        'notify_instances_preserved': True, 'events': after})
    data.pop('reload_timing_request', None)
    data['reload_timing_applied'] = {'out_frame': out_time * fps, 'in_frame': in_time * fps, 'fps': fps}
    if single:
        single['weapon_timing_sync_pending'] = False
        data['reload_timing_applied'].update(single_load=True, seconds=duration)
    _save(path, data)
    return {'timing': data['reload_timing_applied'], 'montages': reports, 'manual_keys_modified': False}


def set_right_wrist_preview_delta(asset, delta):
    """配置编辑预览使用的右腕增量。"""
    graph = asset.get_controller()
    names = ('RuntimeWristRead', 'RuntimeWristRotation', 'RuntimeWristApply')
    existing = graph.get_graph().find_node_by_name(names[2])
    if existing is None:
        specs = [(names[0], '/Script/ControlRig.RigUnit_GetTransform', {'Item': '(Type=Bone,Name="hand_r")', 'Space': 'LocalSpace'}),
                 (names[1], '/Script/RigVM.RigVMFunction_MathQuaternionMul', {}),
                 (names[2], '/Script/ControlRig.RigUnit_SetTransform', {'Item': '(Type=Bone,Name="hand_r")', 'Space': 'LocalSpace', 'bPropagateToChildren': 'True'})]
        for name, struct, defaults in specs:
            if graph.add_unit_node_from_struct_path(struct, 'Execute', unreal.Vector2D(1600, 1000), name, False, False) is None:
                raise RuntimeError('WRIST_PREVIEW_NODE: ' + name)
            for prop, value in defaults.items():
                if not graph.set_pin_default_value(name + '.' + prop, value, True, False, False, False):
                    raise RuntimeError('WRIST_PREVIEW_PIN: ' + prop)
        graph.break_link('Apply_ik_hand_l.ExecutePin', 'FKApply_thumb_01_l.ExecutePin', False)
        links = [('Apply_ik_hand_l.ExecutePin', names[2]+'.ExecutePin'),
                 (names[2]+'.ExecutePin', 'FKApply_thumb_01_l.ExecutePin'),
                 (names[0]+'.Transform.Rotation', names[1]+'.B'),
                 (names[1]+'.Result', names[2]+'.Value.Rotation'),
                 (names[0]+'.Transform.Translation', names[2]+'.Value.Translation'),
                 (names[0]+'.Transform.Scale3D', names[2]+'.Value.Scale3D')]
        for start, end in links:
            if not graph.add_link(start, end, False, False):
                raise RuntimeError('WRIST_PREVIEW_LINK: ' + start + ' -> ' + end)
    value = '(X=%s,Y=%s,Z=%s,W=%s)' % delta.to_tuple()
    if not graph.set_pin_default_value(names[1]+'.A', value, True, False, False, False):
        raise RuntimeError('WRIST_PREVIEW_DELTA')
    graph.set_pin_default_value('RuntimeWristApply.Weight', '1.0', True, False, False, False)
    asset.recompile_vm()


def prepare_right_wrist_preview(data, sequence):
    """Show the runtime parent-bone wrist correction; export removes it to avoid double application."""
    if not data.get('runtime_right_wrist_preview'):
        return
    definition = _asset(data['definition'], unreal.DataAsset)
    delta = definition.get_editor_property('right_hand_grip_rotation_offset').quaternion().normalized()
    tag = 'BBB_RuntimeRightWristPreview'
    asset = _asset(data['rig'], unreal.ControlRigBlueprint)
    graph = asset.get_controller()
    names = ('RuntimeWristRead', 'RuntimeWristRotation', 'RuntimeWristApply')
    existing = graph.get_graph().find_node_by_name(names[2])
    encoded = json.dumps(list(delta.to_tuple()))
    if (existing is not None and unreal.EditorAssetLibrary.get_metadata_tag(sequence, tag) == encoded
            and float(graph.get_graph().find_pin('RuntimeWristApply.Weight').get_default_value()) == 1.0):
        return
    require_asset_write([asset, sequence])
    signature = _channel_digest(sequence)
    source = _asset(data['finger_animation'], unreal.AnimSequence)
    mesh = _asset(data['mesh'], unreal.SkeletalMesh)
    scope = unreal.new_object(unreal.LevelSequence, name='BBBWristPreview_' + uuid.uuid4().hex)
    try:
        before = _export(sequence, source, mesh, scope, 'BeforeWrist')
        set_right_wrist_preview_delta(asset, delta)
        unreal.EditorAssetLibrary.set_metadata_tag(sequence, tag, encoded)
        unreal.LevelSequenceEditorBlueprintLibrary.refresh_current_level_sequence()
        after = _export(sequence, source, mesh, scope, 'AfterWrist')
        error = _compare(before, after)
        if _channel_digest(sequence) != signature:
            raise RuntimeError('WRIST_PREVIEW_KEYS_CHANGED')
        for item in (asset, sequence):
            if not unreal.EditorAssetLibrary.save_loaded_asset(item, False):
                raise RuntimeError('WRIST_PREVIEW_SAVE')
        data['right_wrist_preview'] = {'runtime_delta': list(delta.to_tuple()), 'raw_bake_error_cm': error,
                                      'all_channel_keys_preserved': True, 'export_compensation': 'inverse_parent_bone_delta'}
    finally:
        unreal.purge_object_references(scope, True)


def refresh_magazine_preview_timing(data, sequence):
    """Refresh existing magazine lifetime ranges without rebuilding bindings or authored transforms."""
    if not data.pop('preview_timing_request', False):
        return
    from BBBManualActionAuthoring import _notify_events, _single_segment, _weapon_preview_animation
    definition = _asset(data['definition'], unreal.DataAsset)
    character = definition.get_editor_property('character_reload_montage')
    weapon = definition.get_editor_property('equipment_reload_montage')
    segment = _single_segment(weapon)
    signature = _channel_digest(sequence)
    require_asset_write([sequence])
    rate = sequence.get_display_rate()
    fps = rate.numerator / rate.denominator
    updated = []
    for state, start, end in _notify_events(character):
        if state is None:
            continue
        kind = state.get_class().get_name()
        label = {'BBBCharacterOldMagazineDisplayAnimNotifyState': 'OldMagazine',
                 'BBBCharacterNewMagazineDisplayAnimNotifyState': 'NewMagazine'}.get(kind)
        if label is None:
            continue
        bindings = [b for b in sequence.get_bindings() if b.get_name() == label]
        if len(bindings) != 1:
            raise RuntimeError('PREVIEW_MAGAZINE_BINDING')
        sections = [s for t in bindings[0].find_tracks_by_type(unreal.MovieSceneBindingLifetimeTrack) for s in t.get_sections()]
        if len(sections) != 1:
            raise RuntimeError('PREVIEW_MAGAZINE_LIFETIME')
        bounds = [math.ceil(start*fps-0.0001), math.ceil(end*fps-0.0001)]
        sections[0].set_range(*bounds)
        for row in data['weapon_preview']['magazines']:
            if row['label'] == label:
                row['ranges'] = [bounds]
        updated.append({'label': label, 'frames': bounds})
    _, visibility = _weapon_preview_animation(data, segment.get_editor_property('anim_reference'), weapon,
                                              segment.get_editor_property('anim_play_rate'))
    data['weapon_preview']['bone_visibility'] = visibility
    if _channel_digest(sequence) != signature:
        raise RuntimeError('PREVIEW_MAGAZINE_KEYS_CHANGED')
    if not unreal.EditorAssetLibrary.save_loaded_asset(sequence, False):
        raise RuntimeError('PREVIEW_MAGAZINE_SAVE')
    data['preview_timing_refresh'] = {'lifetimes': updated, 'all_control_and_transform_keys_preserved': True}


def apply_baked_animation(path, data, write_paths):
    """Apply a confirmed bake to the existing single montage segment without resetting blend/notify settings."""
    if unreal.EditorLevelLibrary.get_pie_worlds(False):
        raise RuntimeError('ACTION_APPLY_PIE_FORBIDDEN')
    if data.get('bake_result', {}).get('animation') != data['output_animation']:
        raise RuntimeError('ACTION_APPLY_REQUIRES_BAKE_RESULT')
    definition = _asset(data['definition'], unreal.DataAsset)
    from BBBManualActionAuthoring import ACTION_MONTAGE_FIELDS
    montage = definition.get_editor_property(ACTION_MONTAGE_FIELDS[data['action']][0])
    if set(write_paths) != {montage.get_path_name().split('.')[0]}:
        raise RuntimeError('ACTION_APPLY_WRITE_SCOPE')
    output = _asset(data['output_animation'], unreal.AnimSequence)
    if output.get_editor_property('skeleton') != montage.get_editor_property('skeleton'):
        raise RuntimeError('ACTION_APPLY_SKELETON')
    from BBBManualActionAuthoring import _single_segment
    _single_segment(montage)
    require_asset_write([montage])
    montage.modify()
    slots = list(montage.get_editor_property('slot_anim_tracks'))
    slot = slots[0]
    track = slot.get_editor_property('anim_track')
    segments = list(track.get_editor_property('anim_segments'))
    segment = segments[0]
    segment.set_editor_property('anim_reference', output)
    segment.set_editor_property('anim_start_time', 0.0)
    segment.set_editor_property('anim_end_time', output.get_play_length())
    segment.set_editor_property('anim_play_rate', 1.0)
    track.set_editor_property('anim_segments', segments)
    slot.set_editor_property('anim_track', track)
    montage.set_editor_property('slot_anim_tracks', slots)
    rate = output.data_model_interface.get_frame_rate()
    montage.controller.set_frame_rate(rate)
    montage.controller.set_number_of_frames(unreal.FrameNumber(value=output.data_model_interface.get_number_of_keys()-1))
    if abs(montage.get_play_length()-output.get_play_length()) > 1e-5:
        raise RuntimeError('ACTION_APPLY_LENGTH')
    if not unreal.BBBAssetRepairEditorLibrary.refresh_montage_links(montage):
        raise RuntimeError('ACTION_APPLY_NOTIFY_LINK_REFRESH')
    if not unreal.EditorAssetLibrary.save_loaded_asset(montage, False):
        raise RuntimeError('ACTION_APPLY_SAVE')
    data.pop('apply_baked_request', None)
    data['runtime_applied'] = True
    data['runtime_montage'] = montage.get_path_name().split('.')[0]
    data['bake_result']['visualAcceptance'] = 'user_confirmed'
    data['bake_result']['runtimeReferenceChanged'] = True
    _save(path, data)
    return {'animation': output.get_path_name(), 'montage': montage.get_path_name(),
            'length': montage.get_play_length(), 'existing_blend_settings_preserved': True}


def reset_unkeyed_finger_offsets(data, sequence):
    """Reset explicitly requested unkeyed finger rotation offsets, retaining every key."""
    if not data.pop('reset_unkeyed_finger_offsets_request', False):
        return
    require_asset_write([sequence])
    sections = [s for b in sequence.get_bindings() for t in b.get_tracks() for s in t.get_sections()]
    def capture():
        result = {}
        for section in sections:
            for channel in section.get_all_channels():
                keys = []
                for key in channel.get_keys():
                    time = key.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE)
                    keys.append([time.frame_number.value, time.sub_frame, str(key.get_value())])
                result[section.get_path_name() + ':' + str(channel.channel_name)] = {
                    'default': str(channel.get_default()) if hasattr(channel, 'has_default') and channel.has_default() else None,
                    'keys': keys}
        return result
    expected = capture()
    changed = []
    for section in sections:
        if section.get_blend_type().blend_type != unreal.MovieSceneBlendType.ADDITIVE:
            continue
        for channel in section.get_all_channels():
            name = str(channel.channel_name)
            if name.startswith('fk_') and '.Rotation.' in name and not channel.get_keys() and channel.has_default():
                value = channel.get_default()
                if abs(float(value)) > 0.0001:
                    changed.append({'channel': name, 'before': value, 'after': 0.0})
                    channel.set_default(0.0)
                    expected[section.get_path_name() + ':' + name]['default'] = str(channel.get_default())
    if capture() != expected:
        raise RuntimeError('FINGER_OFFSET_UNRELATED_CHANNEL_CHANGED')
    if not unreal.EditorAssetLibrary.save_loaded_asset(sequence, False):
        raise RuntimeError('FINGER_OFFSET_SAVE')
    unreal.LevelSequenceEditorBlueprintLibrary.refresh_current_level_sequence()
    unreal.LevelSequenceEditorBlueprintLibrary.force_update()
    data['finger_offset_repair'] = {'defaults_reset': changed, 'all_keys_and_other_defaults_preserved': True}


def freeze_right_wrist_rotation(data, sequence):
    """Hold the displayed initial wrist orientation using native Offset rotation keys only."""
    if not data.get('freeze_right_wrist_rotation_request'):
        return
    from BBBControlRigAuthoringToolset import _pose, _key
    mesh = _asset(data['mesh'], unreal.SkeletalMesh)
    source = _asset(data['finger_animation'], unreal.AnimSequence)
    sections = [s for b in sequence.get_bindings() for t in b.get_tracks()
                if isinstance(t, unreal.MovieSceneControlRigParameterTrack) for s in t.get_sections()]
    bases = [s for s in sections if s.get_blend_type().blend_type == unreal.MovieSceneBlendType.ABSOLUTE]
    layers = [s for s in sections if s.get_blend_type().blend_type == unreal.MovieSceneBlendType.ADDITIVE]
    if len(bases) != 1 or len(layers) != 1:
        raise RuntimeError('WRIST_HOLD_SINGLE_BASE_OFFSET')
    channels = {str(c.channel_name): c for c in bases[0].get_all_channels()}
    targets = ['hand_r_ik_ctrl.Rotation.' + axis for axis in ('X', 'Y', 'Z')]
    rate = sequence.get_display_rate()
    count = sequence.get_playback_end()
    rig = _asset(data['rig'], unreal.ControlRigBlueprint)
    offset = rig.hierarchy.get_global_control_offset_transform(_key('hand_r_ik_ctrl', 'CONTROL'), True)
    encoded = unreal.EditorAssetLibrary.get_metadata_tag(sequence, 'BBB_RuntimeRightWristPreview')
    delta = unreal.Quat(*json.loads(encoded)) if encoded else unreal.Quat()
    scope = unreal.new_object(unreal.LevelSequence, name='BBBWristHold_' + uuid.uuid4().hex)
    try:
        before = _export(sequence, source, mesh, scope, 'Before')
        first = _pose(before, mesh, 0.0)
        parent = unreal.AnimPoseExtensions.get_bone_pose(first, 'lowerarm_r', unreal.AnimPoseSpaces.WORLD).rotation
        hand = unreal.AnimPoseExtensions.get_bone_pose(first, 'hand_r', unreal.AnimPoseSpaces.WORLD).rotation
        desired = (parent * delta * parent.inversed() * hand).normalized()
        rows = []
        for frame in range(count):
            time = min(frame * rate.denominator / rate.numerator, source.get_play_length())
            pose = _pose(before, mesh, time)
            parent = unreal.AnimPoseExtensions.get_bone_pose(pose, 'lowerarm_r', unreal.AnimPoseSpaces.WORLD).rotation
            raw = (parent * delta.inversed() * parent.inversed() * desired).normalized()
            local = unreal.Transform(rotation=raw.rotator()).make_relative(offset).rotation.rotator()
            values = [local.roll, local.pitch, local.yaw]
            for i, name in enumerate(targets):
                channel = channels[name]
                bounds = channel.compute_effective_range()
                bounds.set_start_seconds(time)
                bounds.set_end_seconds(time + rate.denominator / rate.numerator)
                sampled = channel.evaluate_keys(bounds, rate)
                if not sampled:
                    raise RuntimeError('WRIST_HOLD_BASE_EVALUATION')
                values[i] -= float(sampled[0])
                if rows:
                    values[i] += 360 * round((rows[-1][i] - values[i]) / 360)
            rows.append(values)
        def unrelated(target):
            values = []
            for b in target.get_bindings():
                for t in b.get_tracks():
                    for s in t.get_sections():
                        additive = isinstance(t, unreal.MovieSceneControlRigParameterTrack) and s.get_blend_type().blend_type == unreal.MovieSceneBlendType.ADDITIVE
                        for c in s.get_all_channels():
                            if additive and str(c.channel_name) in targets:
                                continue
                            values.append((str(c.channel_name), str(c.get_default()) if hasattr(c, 'get_default') else None,
                                [(k.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE).frame_number.value, k.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE).sub_frame, str(k.get_value())) for k in c.get_keys()]))
            return values
        def write(target):
            layer = [s for b in target.get_bindings() for t in b.get_tracks()
                     if isinstance(t, unreal.MovieSceneControlRigParameterTrack) for s in t.get_sections()
                     if s.get_blend_type().blend_type == unreal.MovieSceneBlendType.ADDITIVE][0]
            layer.set_is_locked(False)
            channels = {str(c.channel_name): c for c in layer.get_all_channels()}
            for i, name in enumerate(targets):
                channel = channels[name]
                for key in list(channel.get_keys()):
                    channel.remove_key(key)
                channel.set_default(rows[0][i])
                for frame, row in enumerate(rows):
                    channel.add_key(unreal.FrameNumber(value=frame), row[i], 0.0,
                                    unreal.MovieSceneTimeUnit.DISPLAY_RATE, unreal.MovieSceneKeyInterpolation.LINEAR)
        candidate = _copy_sequence(sequence, scope, 'WristDraft')
        _export(candidate, source, mesh, scope, 'Initialize', False)
        write(candidate)
        after = _export(candidate, source, mesh, scope, 'After')
        maximum, position = 0.0, 0.0
        for frame in range(count):
            time = min(frame * rate.denominator / rate.numerator, source.get_play_length())
            a, b = _pose(before, mesh, time), _pose(after, mesh, time)
            parent = unreal.AnimPoseExtensions.get_bone_pose(b, 'lowerarm_r', unreal.AnimPoseSpaces.WORLD).rotation
            hand = unreal.AnimPoseExtensions.get_bone_pose(b, 'hand_r', unreal.AnimPoseSpaces.WORLD).rotation
            actual = (parent * delta * parent.inversed() * hand).normalized()
            cosine = abs(sum(x*y for x, y in zip(actual.to_tuple(), desired.to_tuple())))
            maximum = max(maximum, math.degrees(2*math.acos(min(1.0, cosine))))
            for bone in ('hand_r', 'hand_l', 'lowerarm_l', 'upperarm_l'):
                pa = unreal.AnimPoseExtensions.get_bone_pose(a, bone, unreal.AnimPoseSpaces.WORLD)
                pb = unreal.AnimPoseExtensions.get_bone_pose(b, bone, unreal.AnimPoseSpaces.WORLD)
                position = max(position, (pa.translation - pb.translation).length())
            if maximum > 0.1 or position > 0.02:
                raise RuntimeError('WRIST_HOLD_POSE: frame=%d degrees=%f cm=%f' % (frame, maximum, position))
        preserved = unrelated(sequence)
        require_asset_write([sequence])
        write(sequence)
        if unrelated(sequence) != preserved:
            raise RuntimeError('WRIST_HOLD_UNRELATED_KEYS_CHANGED')
        if not unreal.EditorAssetLibrary.save_loaded_asset(sequence, False):
            raise RuntimeError('WRIST_HOLD_SAVE')
        data.pop('freeze_right_wrist_rotation_request')
        data['right_wrist_rotation_hold'] = {'reference_frame': 0, 'frames': count,
            'display_rotation_error_degrees': maximum, 'preserved_position_error_cm': position,
            'only_offset_rotation_changed': True, 'native_keys': True}
    finally:
        unreal.purge_object_references(scope, True)


def configure_visible_controls(data, sequence):
    """/** @param data\t显式可见控制器列表 @param sequence\t当前制作序列 @return\t保留全部关键帧的控制器显示过滤 */"""
    if 'visible_controls' not in data:
        return None
    asset = _asset(data['rig'], unreal.ControlRigBlueprint)
    allowed = set(data['visible_controls'])
    keys = asset.hierarchy.get_controls()
    names = {str(key.name) for key in keys}
    if not allowed or not allowed <= names or any(name.startswith('source_') for name in allowed):
        raise RuntimeError('ACTION_VISIBLE_CONTROLS_SCOPE')
    signature = _channel_digest(sequence)
    require_asset_write([asset])
    hierarchies = [asset.hierarchy] + [p.control_rig.get_hierarchy() for p in unreal.ControlRigSequencerLibrary.get_control_rigs(sequence)]
    for hierarchy in hierarchies:
        for key in keys:
            settings = hierarchy.get_control_settings(key)
            settings.shape_visible = str(key.name) in allowed
            hierarchy.set_control_settings(key, settings, False, True, False)
        actual = {str(key.name) for key in keys if hierarchy.get_control_settings(key).shape_visible}
        if actual != allowed:
            raise RuntimeError('ACTION_VISIBLE_CONTROLS_READBACK')
    if _channel_digest(sequence) != signature:
        raise RuntimeError('ACTION_VISIBLE_CONTROLS_CHANGED_KEYS')
    if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
        raise RuntimeError('ACTION_VISIBLE_CONTROLS_SAVE')
    return {'visible_controls': sorted(allowed), 'all_keys_preserved': True, 'controls_deleted': False}


def _channel_digest(sequence, excluded_sections=(), relative_paths=False):
    """/** @param sequence\t现有制作序列 @return\t全部通道时间值及默认值摘要 */"""
    rows = []
    for binding in sequence.get_bindings():
        for track in binding.get_tracks():
            for section in track.get_sections():
                if section in excluded_sections:
                    continue
                channels = []
                for channel in section.get_all_channels():
                    keys = []
                    for key in channel.get_keys():
                        stamp = key.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE)
                        keys.append([stamp.frame_number.value, stamp.sub_frame, str(key.get_value())])
                    default = None
                    if hasattr(channel, 'get_default'):
                        default = str(channel.get_default())
                    channels.append([str(channel.channel_name), default, keys])
                path = section.get_path_name()
                if relative_paths:
                    path = path.split(':', 1)[-1]
                rows.append([binding.get_id().export_text(), path, channels])
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def copy_offset_keys(path, data, sequence):
    """/** @param path\t目标制作源 @param data\t显式Offset输入 @param sequence\t目标LS @return\t只复制原生叠加键及切线 不烘焙 */"""
    if not data.get('offset_source_recipe'):
        return None
    if data.get('offset_copy'):
        return data['offset_copy']
    _, source_data = _source(data['offset_source_recipe'])
    if source_data['action'] != data['action'] or source_data['animation'] != data['animation'] or source_data['sequence'] == data['sequence']:
        raise RuntimeError('OFFSET_COPY_ACTION_SOURCE')
    source = _asset(source_data['sequence'], unreal.LevelSequence)
    for getter in ('get_display_rate', 'get_tick_resolution'):
        left, right = getattr(source, getter)(), getattr(sequence, getter)()
        if left.numerator * right.denominator != right.numerator * left.denominator:
            raise RuntimeError('OFFSET_COPY_FRAME_RATE: ' + getter)
    def layer(target):
        sections = [s for b in target.get_bindings() for t in b.get_tracks()
                    if isinstance(t, unreal.MovieSceneControlRigParameterTrack) for s in t.get_sections()
                    if s.get_blend_type().blend_type == unreal.MovieSceneBlendType.ADDITIVE]
        if len(sections) != 1:
            raise RuntimeError('OFFSET_COPY_SINGLE_LAYER')
        return sections[0]
    fields = ('interpolation_mode', 'tangent_mode', 'tangent_weight_mode', 'arrive_tangent', 'leave_tangent', 'arrive_tangent_weight', 'leave_tangent_weight')
    def snapshot(section):
        values = {}
        for channel in section.get_all_channels():
            keys = []
            for key in channel.get_keys():
                time = key.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE)
                keys.append({'frame': time.frame_number.value, 'sub': time.sub_frame, 'value': key.get_value(),
                             **{f: getattr(key, 'get_' + f)() for f in fields}})
            values[str(channel.channel_name)] = {'default': channel.get_default() if channel.has_default() else None, 'keys': keys}
        return values
    source_layer, target_layer = layer(source), layer(sequence)
    values = snapshot(source_layer)
    signature = hashlib.sha256(json.dumps(values, default=str, sort_keys=True).encode()).hexdigest()
    channels = {str(c.channel_name): c for c in target_layer.get_all_channels()}
    if set(values) != set(channels) or source_layer.get_start_frame() != target_layer.get_start_frame() or source_layer.get_end_frame() != target_layer.get_end_frame():
        raise RuntimeError('OFFSET_COPY_CHANNELS_OR_RANGE')
    preserved = _channel_digest(sequence, [target_layer])
    require_asset_write([sequence])
    target_layer.set_is_locked(False)
    for name, row in values.items():
        channel = channels[name]
        for key in list(channel.get_keys()):
            channel.remove_key(key)
        if row['default'] is None:
            channel.remove_default()
        else:
            channel.set_default(row['default'])
        for row_key in row['keys']:
            key = channel.add_key(unreal.FrameNumber(value=row_key['frame']), row_key['value'], row_key['sub'], unreal.MovieSceneTimeUnit.DISPLAY_RATE)
            for field in fields:
                getattr(key, 'set_' + field)(row_key[field])
    if snapshot(target_layer) != values or _channel_digest(sequence, [target_layer]) != preserved:
        raise RuntimeError('OFFSET_COPY_READBACK_OR_BASE_CHANGED')
    if not unreal.EditorAssetLibrary.save_loaded_asset(sequence, False):
        raise RuntimeError('OFFSET_COPY_SAVE')
    result = {'source_sequence': source_data['sequence'], 'source_digest': signature,
              'key_count': sum(len(r['keys']) for r in values.values()),
              'keyed_channels': sum(bool(r['keys']) for r in values.values()),
              'tangents_preserved': True, 'base_and_attachments_preserved': True, 'baked': False}
    data['offset_copy'] = result
    data['runtime_applied'] = False
    _save(path, data)
    unreal.LevelSequenceEditorBlueprintLibrary.refresh_current_level_sequence()
    return result


def match_reload_phase_offset(data, sequence):
    """/** @param data\t分段换弹制作源 @param sequence\t原生目标序列 @return\t继承开始末帧修正及真实循环接缝核验 */"""
    if not data.get('phase_handoff_recipe'):
        return
    _, start_data = _source(data['phase_handoff_recipe'])
    if (data['action'], start_data['action']) not in (('reload_insert', 'reload_start'), ('reload_end', 'reload_insert')) or start_data['weapon_root'] != data['weapon_root']:
        raise RuntimeError('RELOAD_HANDOFF_SOURCE_SCOPE')
    from BBBControlRigAuthoringToolset import _pose
    start = _asset(start_data['sequence'], unreal.LevelSequence)
    prior = data.get('phase_handoff')
    if prior and prior.get('source_channel_digest') == _channel_digest(start):
        return
    def layer(target):
        sections = [s for b in target.get_bindings() for t in b.get_tracks()
                    if isinstance(t, unreal.MovieSceneControlRigParameterTrack) for s in t.get_sections()
                    if s.get_blend_type().blend_type == unreal.MovieSceneBlendType.ADDITIVE]
        if len(sections) != 1:
            raise RuntimeError('RELOAD_HANDOFF_SINGLE_OFFSET_REQUIRED')
        return sections[0]
    source_layer = layer(start)
    target_layer = layer(sequence)
    source_channels = {str(c.channel_name): c for c in source_layer.get_all_channels()}
    target_channels = {str(c.channel_name): c for c in target_layer.get_all_channels()}
    if set(source_channels) != set(target_channels):
        raise RuntimeError('RELOAD_HANDOFF_CHANNELS')
    rate = start.get_display_rate()
    duration = _asset(start_data['finger_animation'], unreal.AnimSequence).get_play_length()
    values = {}
    for name, channel in source_channels.items():
        value = 1.0 if name == 'Weight' else 0.0
        if channel.has_default():
            value = float(channel.get_default())
        if channel.get_keys():
            bounds = channel.compute_effective_range()
            bounds.set_start_seconds(duration)
            bounds.set_end_seconds(duration + rate.denominator / rate.numerator)
            samples = channel.evaluate_keys(bounds, rate)
            if not samples:
                raise RuntimeError('RELOAD_HANDOFF_CHANNEL_EVALUATION: ' + name)
            value = float(samples[0])
        if not math.isfinite(value):
            raise RuntimeError('RELOAD_HANDOFF_NONFINITE_OFFSET')
        values[name] = value
    for name, channel in target_channels.items():
        neutral = 1.0 if name == 'Weight' else 0.0
        numbers = [float(k.get_value()) for k in channel.get_keys()]
        if channel.has_default():
            numbers.append(float(channel.get_default()))
        if not prior and any(abs(v - neutral) > 0.00001 for v in numbers):
            raise RuntimeError('RELOAD_HANDOFF_TARGET_ALREADY_EDITED: ' + name)
    source_signature = _channel_digest(start)
    preserved = _channel_digest(sequence, [target_layer])
    finger_signature = _finger_channel_digest(sequence)
    changed = {n: v for n, v in values.items() if not n.startswith('fk_') and abs(v - (1.0 if n == 'Weight' else 0.0)) > 0.00001}
    last = sequence.get_playback_end() - 1
    release = data.get('handoff_release_frames')
    if data['action'] == 'reload_end':
        if not isinstance(release, list) or len(release) != 2 or not 0 < release[0] < release[1] < last:
            raise RuntimeError('RELOAD_HANDOFF_RELEASE_FRAMES')
    elif release is not None:
        raise RuntimeError('RELOAD_HANDOFF_UNEXPECTED_RELEASE')
    def write(target):
        target_layer = layer(target)
        target_layer.set_is_locked(False)
        channels = {str(c.channel_name): c for c in target_layer.get_all_channels()}
        if prior:
            if prior.get('release_frames') != release:
                raise RuntimeError('RELOAD_HANDOFF_RELEASE_WINDOW_CHANGED')
            inherited = prior.get('inherited_offset_channels', {})
            for name, channel in channels.items():
                if name.startswith('fk_'):
                    continue
                neutral = 1.0 if name == 'Weight' else 0.0
                delta = values[name] - inherited.get(name, neutral)
                if abs(delta) < 0.000001:
                    continue
                if channel.has_default():
                    channel.set_default(float(channel.get_default()) + delta)
                for key in channel.get_keys():
                    factor = 1.0
                    if release:
                        stamp = key.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE)
                        frame = stamp.frame_number.value + stamp.sub_frame
                        factor = max(0.0, min(1.0, (release[1]-frame) / (release[1]-release[0])))
                    key.set_value(float(key.get_value()) + delta * factor)
            return
        for name, value in changed.items():
            channel = channels[name]
            for key in list(channel.get_keys()):
                channel.remove_key(key)
            channel.set_default(value)
            points = [(0, value), (last, value)]
            if release:
                points = [(0, value), (release[0], value), (release[1], 0.0), (last, 0.0)]
            for frame, keyed_value in points:
                channel.add_key(unreal.FrameNumber(value=frame), keyed_value, 0.0,
                                unreal.MovieSceneTimeUnit.DISPLAY_RATE, unreal.MovieSceneKeyInterpolation.LINEAR)
    mesh = _asset(data['mesh'], unreal.SkeletalMesh)
    source = _asset(data['finger_animation'], unreal.AnimSequence)
    scope = unreal.new_object(unreal.LevelSequence, name='BBBReloadHandoff_' + uuid.uuid4().hex)
    try:
        expected_animation = _export(start, _asset(start_data['finger_animation'], unreal.AnimSequence),
                                     _asset(start_data['mesh'], unreal.SkeletalMesh), scope, 'Start')
        expected = _pose(expected_animation, mesh, expected_animation.get_play_length())
        copied = _copy_sequence(sequence, scope, 'InsertDraft')
        _export(copied, source, mesh, scope, 'Initialize', False)
        original_animation = _export(copied, source, mesh, scope, 'Neutral')
        final_expected = _pose(original_animation, mesh, original_animation.get_play_length())
        write(copied)
        if _finger_channel_digest(copied) != finger_signature:
            raise RuntimeError('RELOAD_HANDOFF_FINGER_CHANNELS_CHANGED')
        actual_animation = _export(copied, source, mesh, scope, 'Insert')
        maximum = 0.0
        angle = 0.0
        names = ['clavicle_' + s for s in ('l', 'r')]
        names += [b + '_' + s for s in ('l', 'r') for b in ('upperarm', 'lowerarm', 'hand')]
        for time in (0.0, actual_animation.get_play_length()):
            actual = _pose(actual_animation, mesh, time)
            endpoint_expected = final_expected if release and time > 0 else expected
            for name in names:
                a = unreal.AnimPoseExtensions.get_bone_pose(endpoint_expected, name, unreal.AnimPoseSpaces.WORLD)
                b = unreal.AnimPoseExtensions.get_bone_pose(actual, name, unreal.AnimPoseSpaces.WORLD)
                error = (a.translation - b.translation).length()
                cosine = abs(sum(x * y for x, y in zip(a.rotation.to_tuple(), b.rotation.to_tuple())))
                degrees = math.degrees(2 * math.acos(min(1.0, cosine)))
                maximum = max(maximum, error)
                angle = max(angle, degrees)
                if error > 0.03 or degrees > 0.05:
                    raise RuntimeError('RELOAD_HANDOFF_ENDPOINT: %s time=%f cm=%f degrees=%f' % (name, time, error, degrees))
        require_asset_write([sequence])
        write(sequence)
        if _finger_channel_digest(sequence) != finger_signature:
            raise RuntimeError('RELOAD_HANDOFF_FINGER_CHANNELS_CHANGED')
        if _channel_digest(sequence, [target_layer]) != preserved or _channel_digest(start) != source_signature:
            raise RuntimeError('RELOAD_HANDOFF_UNRELATED_KEYS_CHANGED')
        if not unreal.EditorAssetLibrary.save_loaded_asset(sequence, False):
            raise RuntimeError('RELOAD_HANDOFF_SAVE')
        data['phase_handoff'] = {'source_sequence': start_data['sequence'], 'source_channel_digest': source_signature,
                                        'inherited_offset_channels': changed, 'release_frames': release, 'endpoint_position_error_cm': maximum,
                                        'endpoint_rotation_error_degrees': angle, 'base_and_attachments_preserved': True,
                                        'source_keys_preserved': True, 'runtime_applied': False}
    finally:
        unreal.purge_object_references(scope, True)


def prepare_preview_mesh(data, sequence):
    """/** @param data\t正式制作源 @param sequence\t保留手调的序列 @return\t同骨架完整手臂预览更新证据 */"""
    from BBBWeaponSequencePreview import prepare as prepare_full_character
    result = prepare_full_character(sequence, _asset(data['mesh'], unreal.SkeletalMesh),
                                    _asset(data['finger_animation'], unreal.AnimSequence))
    data['character_preview'] = result


def _copy_sequence(sequence, scope, name):
    """/** @param sequence\t正式序列 @param scope\t瞬态容器 @param name\t副本名 @return\t携带运行预览语义的瞬态副本 */"""
    copied = unreal.SystemLibrary.duplicate_object(sequence, scope, name)
    for tag in ('BBB_RuntimeRightWristPreview', 'BBB_WeaponCharacterPreview'):
        encoded = unreal.EditorAssetLibrary.get_metadata_tag(sequence, tag)
        if encoded:
            unreal.EditorAssetLibrary.set_metadata_tag(copied, tag, encoded)
    return copied


def _export(sequence, source, mesh, scope, name, duplicate=True, require_source_tracks=True, keep_visible_wrist=False):
    """/** @param sequence\t制作序列 @param source\t源动画 @param mesh\t网格 @param scope\t瞬态作用域 @param name\t名称 @return\t官方直接导出结果 */"""
    copied = sequence
    if duplicate:
        copied = _copy_sequence(sequence, scope, name + 'Sequence')
    result = unreal.SystemLibrary.duplicate_object(source, scope, name + 'Animation')
    if duplicate:
        original_rate = copied.get_display_rate()
        original_end_seconds = copied.get_playback_end()*original_rate.denominator/original_rate.numerator
        copied.set_display_rate(unreal.FrameRate(numerator=120, denominator=1))
        copied.set_playback_start(0)
        copied.set_playback_end(round(source.get_play_length() * 120))
        if source.get_play_length() >= original_end_seconds-0.00001:
            for binding in copied.get_bindings():
                for track in binding.get_tracks():
                    for section in track.get_sections():
                        if section.has_end_frame() and section.get_end_frame() == copied.get_playback_end():
                            section.set_end_frame(copied.get_playback_end()+1)
    options = unreal.AnimSeqExportOption()
    options.export_transforms = True
    options.export_morph_targets = False
    options.export_attribute_curves = False
    options.export_material_curves = False
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    try:
        binding = _mesh_binding(copied, mesh)
    except RuntimeError as error:
        raise RuntimeError('NATIVE_ACTION_EXPORT_BINDING: ' + copied.get_path_name() + ' mesh=' + mesh.get_path_name()) from error
    if not export_animation(world, copied, result, options, binding):
        raise RuntimeError('NATIVE_ACTION_EXPORT_FAILED')
    expected_bones = set(source.data_model_interface.get_bone_track_names())
    exported_bones = set(result.data_model_interface.get_bone_track_names())
    if not exported_bones or (require_source_tracks and not expected_bones) or not expected_bones.issubset(exported_bones):
        raise RuntimeError('NATIVE_ACTION_EXPORT_MISSING_BONES: expected=' + str(len(expected_bones))
            + ' exported=' + str(len(exported_bones)))
    encoded = unreal.EditorAssetLibrary.get_metadata_tag(sequence, 'BBB_RuntimeRightWristPreview')
    if encoded and not keep_visible_wrist:
        inverse = unreal.Quat(*json.loads(encoded)).inversed()
        values = list(unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(result, 'hand_r'))
        if not values:
            raise RuntimeError('WRIST_PREVIEW_EXPORT_TRACK')
        if not result.controller.set_bone_track_keys('hand_r', [v.translation for v in values],
                [(inverse * v.rotation).normalized() for v in values], [v.scale3d for v in values], False):
            raise RuntimeError('WRIST_PREVIEW_EXPORT_COMPENSATION')
    if duplicate and abs(result.get_play_length() - source.get_play_length()) > 0.0001:
        raise RuntimeError('NATIVE_ACTION_EXPORT_LENGTH: ' + str(result.get_play_length()))
    return result


def _compare(first, second):
    """/** @param first\t预期输出 @param second\t实际输出 @return\t全轨最大位置误差 */"""
    maximum = 0.0
    if not first.data_model_interface.get_bone_track_names():
        raise RuntimeError('NATIVE_ACTION_COMPARE_EMPTY_POSE')
    for name in first.data_model_interface.get_bone_track_names():
        a = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(first, name)
        b = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(second, name)
        if len(a) != len(b):
            raise RuntimeError('NATIVE_ACTION_KEYS: ' + str(name))
        for left, right in zip(a, b):
            error = (left.translation - right.translation).length()
            maximum = max(maximum, error)
            cosine = abs(sum(x * y for x, y in zip(left.rotation.to_tuple(), right.rotation.to_tuple())))
            if error > 0.02 or cosine < 0.99999 or (left.scale3d - right.scale3d).length() > 0.0001:
                raise RuntimeError('NATIVE_ACTION_POSE: ' + str(name) + ' cm=' + str(error))
    return maximum


def prepare_offset(data, sequence):
    """/** @param data\t制作源 @param sequence\t原序列 @return\t自动建立并选中原生叠加段 保留原键 */"""
    mesh = _asset(data['mesh'], unreal.SkeletalMesh)
    source = _asset(data['finger_animation'], unreal.AnimSequence)
    tracks = _mesh_binding(sequence, mesh).find_tracks_by_type(unreal.MovieSceneControlRigParameterTrack)
    if len(tracks) != 1:
        raise RuntimeError('NATIVE_OFFSET_SINGLE_TRACK')
    track = tracks[0]
    sections = list(track.get_sections())
    layers = [section for section in sections if section.get_blend_type().blend_type == unreal.MovieSceneBlendType.ADDITIVE]
    if len(layers) > 1:
        raise RuntimeError('NATIVE_OFFSET_MULTIPLE_LAYERS')
    if not layers:
        if len(sections) != 1:
            raise RuntimeError('NATIVE_OFFSET_SINGLE_BASE')
        require_asset_write([sequence])
        unreal.LevelSequenceEditorBlueprintLibrary.empty_selection()
        scope = unreal.new_object(unreal.LevelSequence, name='BBBNativeOffset_' + uuid.uuid4().hex)
        layer = None
        try:
            before = _export(sequence, source, mesh, scope, 'Before')
            layer = track.add_section()
            layer.set_blend_type(unreal.MovieSceneBlendType.ADDITIVE)
            layer.set_range(sections[0].get_start_frame(), sections[0].get_end_frame())
            layer.set_row_index(1)
            unreal.LevelSequenceEditorBlueprintLibrary.refresh_current_level_sequence()
            _export(sequence, source, mesh, scope, 'Initialize', False)
            for channel in layer.get_all_channels():
                for key in list(channel.get_keys()):
                    channel.remove_key(key)
                value = 0.0
                if str(channel.channel_name) == 'Weight':
                    value = 1.0
                channel.set_default(value)
            unreal.LevelSequenceEditorBlueprintLibrary.refresh_current_level_sequence()
            after = _export(sequence, source, mesh, scope, 'After')
            error = _compare(before, after)
            data['native_offset'] = {'mode': 'native_additive_section', 'neutral_export_error_cm': error,
                                     'base_keys_preserved': True, 'custom_interpolation': False}
        except Exception:
            if layer is not None:
                track.remove_section(layer)
                unreal.LevelSequenceEditorBlueprintLibrary.refresh_current_level_sequence()
            raise
        finally:
            unreal.purge_object_references(scope, True)
        if not unreal.EditorAssetLibrary.save_loaded_asset(sequence, False):
            raise RuntimeError('NATIVE_OFFSET_SAVE')
        layers = [layer]
    unreal.LevelSequenceEditorBlueprintLibrary.empty_selection()
    unreal.LevelSequenceEditorBlueprintLibrary.select_sections(layers)
    for section in track.get_sections():
        section.set_is_locked(section not in layers)
    if not unreal.EditorAssetLibrary.save_loaded_asset(sequence, False):
        raise RuntimeError('NATIVE_OFFSET_LOCK_SAVE')
    if 'native_offset' not in data:
        data['native_offset'] = {'mode': 'native_additive_section', 'resumed_existing_layer': True,
                                 'custom_interpolation': False}
    if 'probe_left_delta_cm' not in data.get('native_offset', {}):
        scope = unreal.new_object(unreal.LevelSequence, name='BBBNativeProbe_' + uuid.uuid4().hex)
        try:
            neutral = _export(sequence, source, mesh, scope, 'Neutral')
            probe = _copy_sequence(sequence, scope, 'Probe')
            _export(probe, source, mesh, scope, 'InitializeProbe', False)
            probe_track = _mesh_binding(probe, mesh).find_tracks_by_type(unreal.MovieSceneControlRigParameterTrack)[0]
            probe_layer = [item for item in probe_track.get_sections() if item.get_blend_type().blend_type == unreal.MovieSceneBlendType.ADDITIVE][0]
            channels = {str(channel.channel_name): channel for channel in probe_layer.get_all_channels()}
            channels['hand_l_ik_ctrl.Location.X'].set_default(1.0)
            moved = _export(probe, source, mesh, scope, 'Moved')
            from BBBControlRigAuthoringToolset import _pose
            a = _pose(neutral, mesh, 0)
            b = _pose(moved, mesh, 0)
            errors = {}
            for bone in ('hand_l', 'hand_r'):
                errors[bone] = (unreal.AnimPoseExtensions.get_bone_pose(a, bone, unreal.AnimPoseSpaces.WORLD).translation - unreal.AnimPoseExtensions.get_bone_pose(b, bone, unreal.AnimPoseSpaces.WORLD).translation).length()
            if errors['hand_l'] < 0.1 or errors['hand_l'] > 2.0 or errors['hand_r'] > 0.02:
                raise RuntimeError('NATIVE_OFFSET_PROBE: ' + str(errors))
            data['native_offset']['probe_left_delta_cm'] = errors['hand_l']
            data['native_offset']['probe_right_delta_cm'] = errors['hand_r']
        finally:
            unreal.purge_object_references(scope, True)
    return {'mode': 'native_additive_section', 'sections': len(track.get_sections()), 'custom_interpolation': False}


def inspect_manual(recipe_path, write_paths):
    """/** @param recipe_path\t制作源 @param write_paths\t占用范围 @return\t实际段与通道状态 不解释人工修改意图 */"""
    path, data = _source(recipe_path)
    if set(write_paths) != {data['sequence'], data['rig']}:
        raise RuntimeError('NATIVE_ACTION_INSPECT_SCOPE')
    sequence = _asset(data['sequence'], unreal.LevelSequence)
    mesh = _asset(data['mesh'], unreal.SkeletalMesh)
    tracks = _mesh_binding(sequence, mesh).find_tracks_by_type(unreal.MovieSceneControlRigParameterTrack)
    if len(tracks) != 1:
        raise RuntimeError('NATIVE_ACTION_INSPECT_TRACK')
    rows = []
    for section in tracks[0].get_sections():
        rows.append({'blend': str(section.get_blend_type().blend_type), 'row': section.get_row_index(),
                     'channels': [{'name': str(channel.channel_name), 'keys': len(channel.get_keys())}
                                  for channel in section.get_all_channels() if len(channel.get_keys())]})
    source = _asset(data['finger_animation'], unreal.AnimSequence)
    scope = unreal.new_object(unreal.LevelSequence, name='BBBCommonInspect_' + uuid.uuid4().hex)
    evidence = {}
    try:
        baked = _export(sequence, source, mesh, scope, 'Visible')
        evidence['native_sample_keys'] = baked.data_model_interface.get_number_of_keys()
        from BBBCommonActionSources import is_finger
        from BBBControlRigAuthoringToolset import _pose
        maximum = 0.0
        minimum_cosine = 1.0
        rate = sequence.get_display_rate()
        names = [n for n in source.data_model_interface.get_bone_track_names() if is_finger(n)]
        for frame in range(source.data_model_interface.get_number_of_keys()):
            time = frame * rate.denominator / rate.numerator
            expected = _pose(source, mesh, time)
            actual = _pose(baked, mesh, time)
            for name in names:
                a = unreal.AnimPoseExtensions.get_bone_pose(expected, name, unreal.AnimPoseSpaces.LOCAL)
                b = unreal.AnimPoseExtensions.get_bone_pose(actual, name, unreal.AnimPoseSpaces.LOCAL)
                maximum = max(maximum, (a.translation - b.translation).length())
                minimum_cosine = min(minimum_cosine, abs(sum(x * y for x, y in zip(a.rotation.to_tuple(), b.rotation.to_tuple()))))
        evidence['finger_nonzero_additive_defaults'] = []
        for section in tracks[0].get_sections():
            if section.get_blend_type().blend_type != unreal.MovieSceneBlendType.ADDITIVE:
                continue
            for channel in section.get_all_channels():
                if str(channel.channel_name).startswith('fk_') and channel.has_default():
                    value = channel.get_default()
                    if abs(float(value)) > 0.0001:
                        evidence['finger_nonzero_additive_defaults'].append({'channel': str(channel.channel_name), 'default': value, 'keys': len(channel.get_keys())})
        evidence['finger_track_ranges'] = []
        for name in names:
            source_keys = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(source, name)
            actual_keys = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(baked, name)
            evidence['finger_track_ranges'].append({'bone': str(name),
                'source_max_yaw': max(k.rotation.rotator().yaw for k in source_keys),
                'sequence_max_yaw': max(k.rotation.rotator().yaw for k in actual_keys)})
        evidence['finger_source_position_error_cm'] = maximum
        evidence['finger_source_rotation_cosine_min'] = minimum_cosine
        output = unreal.load_asset(data['output_animation'])
        if output is not None:
            try:
                evidence['existing_output_error_cm'] = _compare(baked, output)
                evidence['existing_output_matches_preview'] = True
            except RuntimeError as error:
                evidence['existing_output_matches_preview'] = False
                evidence['difference'] = str(error)
    finally:
        unreal.purge_object_references(scope, True)
    return {'sequence': data['sequence'], 'sections': rows, 'bake_mode': 'official_sequencer_direct',
            'source_matches_preparation': _digest(_asset(data['animation'], unreal.AnimSequence)) == data['source_track_digest'],
            'common_source': data['animation'], 'output_animation': data['output_animation'],
            'native_evidence': evidence, 'custom_interpolation': False, 'assetModified': False}


def bake_animation(recipe_path, write_paths):
    """/** @param recipe_path\t制作源 @param write_paths\t唯一成品 @return\t序列实际求值的直接烘焙及回读 */"""
    if unreal.EditorLevelLibrary.get_pie_worlds(False):
        raise RuntimeError('NATIVE_ACTION_PIE_FORBIDDEN')
    path, data = _source(recipe_path)
    destination = data['output_animation']
    if set(write_paths) != {destination} or destination.rsplit('/', 1)[0] != data['weapon_root'] + '/Animation/Sequence':
        raise RuntimeError('NATIVE_ACTION_WRITE_SCOPE')
    source = _asset(data['finger_animation'], unreal.AnimSequence)
    if _digest(_asset(data['animation'], unreal.AnimSequence)) != data['source_track_digest']:
        raise RuntimeError('NATIVE_ACTION_SOURCE_CHANGED')
    sequence = _asset(data['sequence'], unreal.LevelSequence)
    output = unreal.load_asset(destination)
    existing_output = output is not None
    authored_curves = None
    if data.get('animation_metadata_source') and existing_output:
        from BBBAnimationCurveTools import _curve_values
        authored_curves = _curve_values(output)
    if output is None:
        require_asset_write([], destinations=[destination])
        output = unreal.EditorAssetLibrary.duplicate_asset(data['finger_animation'], destination)
    if not isinstance(output, unreal.AnimSequence):
        raise RuntimeError('NATIVE_ACTION_OUTPUT_TYPE')
    require_asset_write([output])
    scope = unreal.new_object(unreal.LevelSequence, name='BBBNativeBake_' + uuid.uuid4().hex)
    try:
        export_source = source
        if data.get('preserve_authored_end'):
            rate = sequence.get_display_rate()
            keys = [k.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE) for b in sequence.get_bindings()
                    for t in b.get_tracks() if isinstance(t, unreal.MovieSceneControlRigParameterTrack)
                    for s in t.get_sections() if s.get_blend_type().blend_type == unreal.MovieSceneBlendType.ADDITIVE
                    for c in s.get_all_channels() for k in c.get_keys()]
            last_seconds = max((k.frame_number.value+k.sub_frame)*rate.denominator/rate.numerator for k in keys)
            if last_seconds > source.get_play_length()+0.00001:
                export_source = unreal.SystemLibrary.duplicate_object(source, scope, 'ExtendedInput')
                frame_rate = source.data_model_interface.get_frame_rate()
                frame_count = math.ceil(last_seconds*frame_rate.numerator/frame_rate.denominator)
                values = {str(n): list(unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(source,n))
                          for n in source.data_model_interface.get_bone_track_names()}
                export_source.controller.set_number_of_frames(unreal.FrameNumber(value=frame_count), False)
                for bone, transforms in values.items():
                    extended = transforms + [transforms[-1]]*(frame_count+1-len(transforms))
                    if not export_source.controller.set_bone_track_keys(bone, [v.translation for v in extended],
                            [v.rotation for v in extended], [v.scale3d for v in extended], False):
                        raise RuntimeError('NATIVE_REVIEW_END_EXTENSION')
        baked = _export(sequence, export_source, _asset(data['mesh'], unreal.SkeletalMesh), scope, 'Visible')
        controller = output.controller
        controller.open_bracket('直接烘焙序列可见结果', False)
        try:
            controller.remove_all_bone_tracks(False)
            controller.set_frame_rate(baked.data_model_interface.get_frame_rate(), False)
            controller.set_number_of_frames(unreal.FrameNumber(value=baked.data_model_interface.get_number_of_keys() - 1), False)
            for name in baked.data_model_interface.get_bone_track_names():
                values = unreal.BBBBlueprintEditorLibrary.get_animation_bone_track_transforms(baked, name)
                if not controller.add_bone_track(name, False) or not controller.set_bone_track_keys(name, [v.translation for v in values], [v.rotation for v in values], [v.scale3d for v in values], False):
                    raise RuntimeError('NATIVE_ACTION_WRITE_BONE: ' + str(name))
        finally:
            controller.close_bracket(False)
        if data.get('animation_metadata_source') and not existing_output:
            import importlib
            import BBBAnimationMetadataRecovery
            importlib.reload(BBBAnimationMetadataRecovery).apply_profile(output, data['animation_metadata_source'])
        if authored_curves is not None and _curve_values(output) != authored_curves:
            raise RuntimeError('NATIVE_ACTION_AUTHORED_CURVES_CHANGED')
        if not data.get('animation_metadata_source'):
            if unreal.BBBBlueprintEditorLibrary.copy_animation_float_curves(export_source, output) < 0:
                raise RuntimeError('NATIVE_ACTION_CURVES')
        error = _compare(baked, output)
        if not data.get('animation_metadata_source'):
            output.set_preview_skeletal_mesh(_asset(data['mesh'], unreal.SkeletalMesh))
        if not unreal.EditorAssetLibrary.save_loaded_asset(output, False):
            raise RuntimeError('NATIVE_ACTION_SAVE')
        result = {'animation': destination, 'bake_mode': 'official_sequencer_direct', 'custom_interpolation': False,
                  'sample_keys': output.data_model_interface.get_number_of_keys(), 'seconds': output.get_play_length(),
                  'native_track_error_cm': error, 'visualAcceptance': 'pending', 'runtimeReferenceChanged': False}
        data['bake_result'] = result
        data['runtime_applied'] = False
        _save(path, data)
        return result
    finally:
        unreal.purge_object_references(scope, True)
