"""使用 UE 原生同名替换重建动画包 在新动画上还原项目属性和曲线。"""
import json
import re
import math
import uuid

import unreal
import BBBAnimationCurveTools as curves
from BBBAssetMaintenanceToolset import _move_dirty_packages, _move_referencers
from BBBAssetWritePolicy import require_asset_write
from BBBRetargetInPlaceBatch import _animation, _rate

A = unreal.AnimationLibrary
E = unreal.EditorAssetLibrary
FEET = {'ball' + side + axis for side in 'lr' for axis in 'xyz'}


def _markers(seq):
    tracks = list(A.get_animation_notify_track_names(seq))
    result = []
    for marker in A.get_animation_sync_markers(seq):
        index = re.search(r'TrackIndex=(\d+)', marker.export_text())
        result.append((str(marker.marker_name), marker.time, str(tracks[int(index.group(1)) if index else 0])))
    return sorted(result)


def _timing(seq):
    return seq.data_model_interface.get_number_of_keys(), _rate(seq), seq.get_play_length()


def _metadata(seq):
    from BBBRetargetAssetAuditToolset import _retarget_sequence_contract
    data = _retarget_sequence_contract(seq)
    if data['notifies'] or data['transform_curves']:
        raise RuntimeError('重建不接受含通知事件或变换曲线的动画 ' + seq.get_path_name())
    props = data['properties']
    props.update({k: seq.get_editor_property(k) for k in ('loop', 'ref_frame_index')})
    base = props.pop('ref_pose_seq')
    return props, base.get_path_name() if base else '', data['curves'], _markers(seq)


def _check_curves(expected, actual, full_length):
    if set(expected) != set(actual):
        raise RuntimeError('曲线名称不一致')
    if full_length:
        return 0.0
    peak = 0.0
    # UE 控制器会将切线换算到帧单位再转回秒 只允许该字段的单精度舍入
    tangent = re.compile(r'((?:Arrive|Leave)Tangent=)([-+.0-9eE]+)')
    for name, original in expected.items():
        current = actual[name]
        if original == current:
            continue
        values = lambda text: [float(m[1]) for m in tangent.findall(text)]
        if (tangent.sub(r'\1', original) != tangent.sub(r'\1', current)
                or not all(math.isclose(x, y, rel_tol=1e-5, abs_tol=1e-5)
                           for x, y in zip(values(original), values(current), strict=True))):
            pos = next((i for i, (a, b) in enumerate(zip(original, current)) if a != b), 0)
            raise RuntimeError(f'曲线 {name} 回读不同 {original[pos:pos+70]} / {current[pos:pos+70]}')
        peak = max(peak, max((abs(x-y) for x, y in zip(values(original), values(current))), default=0.0))
    return peak


def _restore(seq, template, mesh, expected, full_length):
    props, base, original, markers = expected
    seq.set_preview_skeletal_mesh(mesh)
    seq.set_editor_properties(dict(props, ref_pose_seq=unreal.load_asset(base) if base else None))
    if full_length:
        # 裁过帧的片段恢复为原包全长时 沿用源曲线 逐帧重算脚掌相对骨盆坐标
        from BBBGroundedAnimation import _foot_pose
        _foot_pose(seq)
    elif original != curves._curve_values(seq):
        source = _animation(template)
        if unreal.BBBBlueprintEditorLibrary.copy_animation_float_curves(source, seq) != len(original):
            raise RuntimeError('曲线数量不一致 ' + template)
        for name, curve in zip(A.get_animation_curve_names(source, unreal.RawCurveTrackTypes.RCT_FLOAT), curves._curves(source)):
            identifier = unreal.AnimationCurveIdentifier()
            identifier.set_curve_identifier(name, unreal.RawCurveTrackTypes.RCT_FLOAT)
            exported = curve.export_text()
            color = re.search(r'Color=\(R=([^,]+),G=([^,]+),B=([^,]+),A=([^\)]+)\)', exported)
            if color:
                seq.controller.set_curve_color(identifier, unreal.LinearColor(*map(float, color.groups())), False)
            comment = re.search(r'Comment=("(?:\\.|[^"\\])*")', exported)
            if comment:
                seq.controller.set_curve_comment(identifier, json.loads(comment.group(1)), False)
    if markers and _markers(seq) != markers:
        if _markers(seq):
            raise RuntimeError('目标存在不匹配的标记')
        for name, time, track in markers:
            if track not in [str(n) for n in A.get_animation_notify_track_names(seq)]:
                A.add_animation_notify_track(seq, track)
            A.add_animation_sync_marker(seq, name, time, track)
    if not E.save_loaded_asset(seq, False):
        raise RuntimeError('重建保存失败 ' + seq.get_path_name())
    actual = _metadata(_animation(seq.get_path_name().split('.')[0]))
    if actual[:2] != expected[:2] or actual[3] != markers:
        raise RuntimeError('重建属性或同步标记改变 ' + seq.get_path_name())
    return _check_curves(original, actual[2], full_length)


def run(source_paths, retargeter_path, folder, referencers, work_folder, dry_run):
    """预检目标和全部引用者 调用原生替换并核对每个原路径。"""
    if not 1 <= len(source_paths) <= 32 or len(set(source_paths)) != len(source_paths):
        raise RuntimeError('需要一至三十二个不同的源序列')
    if any(not f.startswith('/Game/_Project/') or f.endswith('/') or '..' in f for f in (folder, work_folder)):
        raise RuntimeError('需要明确自有目标文件夹')
    rig = unreal.IKRetargeterController.get_controller(unreal.load_asset(retargeter_path))
    src_mesh = rig.get_preview_mesh(unreal.RetargetSourceOrTarget.SOURCE)
    dst_mesh = rig.get_preview_mesh(unreal.RetargetSourceOrTarget.TARGET)
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    targets = [folder + '/' + path.rsplit('/', 1)[1] for path in source_paths]
    if len(set(targets)) != len(targets) or set(source_paths).intersection(targets):
        raise RuntimeError('重建名称冲突')
    refs = {p: _move_referencers(registry, p) for p in targets}
    outside = set().union(*refs.values()) - set(targets)
    if outside != set(referencers) or any(not p.startswith('/Game/_Project/') for p in outside):
        raise RuntimeError('引用范围变化 ' + str(sorted(outside)))
    resume = bool(re.search(r'/RetargetWork_[0-9a-f]{32}$', work_folder))
    work = work_folder if resume else work_folder + '/RetargetWork_' + uuid.uuid4().hex
    templates = {p: work + '/' + p.rsplit('/', 1)[1] for p in targets}
    if resume and {str(a).split('.')[0] for a in E.list_assets(work)} != set(templates.values()):
        raise RuntimeError('恢复目录与目标组不一致')
    scope = targets + list(outside) + [work]
    if _move_dirty_packages(scope):
        raise RuntimeError('目标或引用者存在未保存内容')
    sources, expected, timing, rows = [], {}, {}, []
    for path, target in zip(source_paths, targets):
        src, old = _animation(path), _animation(templates[target] if resume else target)
        if (src.get_editor_property('skeleton') != src_mesh.get_editor_property('skeleton')
                or old.get_editor_property('skeleton') != dst_mesh.get_editor_property('skeleton')):
            raise RuntimeError('重定向骨架不符 ' + target)
        if A.get_animation_notify_events(src) or A.get_animation_sync_markers(src):
            raise RuntimeError('来源包含事件或标记 ' + path)
        data = registry.get_asset_by_object_path(src.get_path_name())
        if not data.is_valid():
            raise RuntimeError('来源未注册 ' + path)
        sources.append(data)
        timing[target] = _timing(src)
        expected[target] = _metadata(old)
        full = timing[target] != _timing(old)
        names = set(expected[target][2])
        if full and (names != set(curves._curve_values(src)) | FEET or expected[target][3]
                     or src.get_play_length() <= old.get_play_length() or _rate(src) != _rate(old)):
            raise RuntimeError('时长不同且自定义曲线不能自动恢复 ' + target)
        rows.append(dict(asset=target, fullLength=full, curves=len(names), markers=len(expected[target][3])))
    if dry_run:
        return json.dumps(dict(dryRun=True, verified=rows))
    require_asset_write([_animation(p) for p in targets] + [unreal.load_asset(p) for p in outside])
    # 原生覆盖会删除旧包 仅在本次处理期间暂存曲线来源 失败时保留未完成项供恢复
    if not resume:
        for p in targets:
            temp = templates[p]
            copy = E.duplicate_asset(p, temp)
            if not copy or _metadata(copy)[2:] != expected[p][2:] or not E.save_loaded_asset(copy, False):
                raise RuntimeError('重建前曲线暂存失败 ' + temp)
        inputs = unreal.IKRetargetBatchOperationInputs()
        inputs.assets_to_retarget = sources
        inputs.source_mesh = src_mesh
        inputs.target_mesh = dst_mesh
        inputs.ik_retarget_asset = unreal.load_asset(retargeter_path)
        inputs.target_path = folder
        inputs.include_referenced_assets = False
        inputs.overwrite_existing_files = True
        inputs.retain_additive_flags = True
        result = unreal.IKRetargetBatchOperation.run_batch_retarget(inputs)
        if sorted(str(v.package_name) for v in result) != sorted(targets):
            raise RuntimeError('原生包替换不完整 ' + work)
    for row in rows:
        path = row['asset']
        new = _animation(path)
        if _timing(new) != timing[path] or new.get_editor_property('skeleton') != dst_mesh.get_editor_property('skeleton'):
            raise RuntimeError('重建时长或骨架错误 ' + path)
        row['maxTangentDelta'] = _restore(new, templates[path], dst_mesh, expected[path], row['fullLength'])
    for path in sorted(outside.intersection(_move_dirty_packages())):
        if path not in outside or not E.save_asset(path, False):
            raise RuntimeError('引用者保存失败 ' + path)
    if _move_dirty_packages(targets + list(outside)):
        raise RuntimeError('包未保存 ' + work)
    if any(set(_move_referencers(registry, p)) - set(templates.values()) != set(refs[p]) for p in targets):
        raise RuntimeError('重建引用回读不一致 ' + folder)
    if not E.delete_loaded_assets([_animation(p) for p in templates.values()]):
        raise RuntimeError('曲线暂存清理失败 ' + work)
    if E.does_directory_exist(work) and not E.list_assets(work, recursive=True):
        E.delete_directory(work)
    return json.dumps(dict(saved=targets, verified=rows, referencers=sorted(outside)))
