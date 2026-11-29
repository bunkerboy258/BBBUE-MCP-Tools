import json
import math
import os
import builtins

import unreal
from BBBAssetWritePolicy import require_asset_write


def recoil_envelope(time, peak_time, settle_time):
    """
    /**
     * @param time		取样秒数
     * @param peak_time	最大受力时刻
     * @param settle_time	完全恢复时刻
     * @return 首尾速度为零的标准受力幅度
     */
    """
    if time <= 0 or time >= settle_time:
        return 0.0
    if time <= peak_time:
        phase = time / peak_time
        return phase * phase * (3.0 - 2.0 * phase)
    phase = (time - peak_time) / (settle_time - peak_time)
    return 1.0 - phase * phase * (3.0 - 2.0 * phase)


def _angle(first, second):
    """/** @param first 基准四元数 @param second 当前四元数 @return 最短夹角度数 */"""
    dot = abs(first.x * second.x + first.y * second.y + first.z * second.z + first.w * second.w)
    return math.degrees(2.0 * math.acos(min(1.0, dot)))


def _length(value):
    """/** @param value 位移向量 @return 厘米长度 */"""
    return math.sqrt(value.x ** 2 + value.y ** 2 + value.z ** 2)


def _weighted_rotation(original, animated, alpha):
    """/** @param original 基准旋转 @param animated 目标旋转 @param alpha 强度 @return 局部加法混合旋转 */"""
    delta = animated * original.inversed()
    if delta.w < 0:
        delta = unreal.Quat(-delta.x, -delta.y, -delta.z, -delta.w)
    weighted = unreal.Quat(delta.x * alpha, delta.y * alpha, delta.z * alpha, 1.0 + (delta.w - 1.0) * alpha)
    weighted = weighted.normalized()
    return weighted * original


def _alpha_hand_pose(baseline, animated, side, alpha):
    """/** @param baseline 基准姿势 @param animated 受力姿势 @param side 左右侧 @param alpha 强度 @return 层级合成后的双手位置和朝向 */"""
    body_original = baseline.get_bone_pose("spine_03", unreal.AnimPoseSpaces.WORLD)
    body_animated = animated.get_bone_pose("spine_03", unreal.AnimPoseSpaces.WORLD)
    body_delta = (body_animated.translation - body_original.translation) * alpha
    clavicle = baseline.get_bone_pose("clavicle_" + side, unreal.AnimPoseSpaces.WORLD)
    parent_position = clavicle.translation + body_delta
    parent_rotation = clavicle.rotation
    for bone in ("upperarm_" + side, "lowerarm_" + side, "hand_" + side):
        original = baseline.get_bone_pose(bone, unreal.AnimPoseSpaces.LOCAL)
        target = animated.get_bone_pose(bone, unreal.AnimPoseSpaces.LOCAL)
        local_position = original.translation + (target.translation - original.translation) * alpha
        local_rotation = _weighted_rotation(original.rotation, target.rotation, alpha)
        parent_position = parent_position + parent_rotation.rotate_vector(local_position)
        parent_rotation = parent_rotation * local_rotation
    return parent_position, parent_rotation


def _context(source_path, definition_path):
    """/** @param source_path 持枪动画 @param definition_path 装备定义 @return 基准姿势与真实枪口轴 */"""
    source = unreal.load_asset(source_path)
    definition = unreal.load_asset(definition_path)
    if not isinstance(source, unreal.AnimSequence) or definition is None:
        raise RuntimeError("持枪基准动画或装备定义无效")
    mesh = definition.get_editor_property("equipment_mesh")
    muzzle_name = definition.get_editor_property("muzzle_socket_name")
    muzzle_socket = mesh.find_socket(muzzle_name)
    if muzzle_socket is None:
        raise RuntimeError("装备网格缺少枪口插槽")
    weapon_pose = mesh.get_editor_property("skeleton").get_reference_pose()
    muzzle_parent = weapon_pose.get_bone_pose(muzzle_socket.get_editor_property("bone_name"), unreal.AnimPoseSpaces.WORLD)
    muzzle_rotation = muzzle_parent.rotation * muzzle_socket.get_editor_property("relative_rotation").quaternion()
    options = unreal.AnimPoseEvaluationOptions()
    options.evaluation_type = unreal.AnimDataEvalType.RAW
    options.should_retarget = False
    options.retrieve_additive_as_full_pose = True
    pose = source.get_anim_pose_at_frame(0, options)
    hand = pose.get_bone_pose("hand_r", unreal.AnimPoseSpaces.WORLD)
    offset = definition.get_editor_property("spawn_offset")
    forward = (hand.rotation * offset.rotation * muzzle_rotation).rotate_vector(unreal.Vector(1.0, 0.0, 0.0))
    forward = forward / _length(forward)
    return source, definition, pose, forward


def inspect_recoil_context(source_path, definition_path):
    """
    /**
     * @param source_path	持枪基准动画
     * @param definition_path	包含挂接变换和枪口的装备定义
     * @return 真实枪口轴与骨骼基准 仅只读
     */
    """
    source, definition, pose, forward = _context(source_path, definition_path)
    bones = ["root", "pelvis", "spine_02", "spine_03", "clavicle_l", "clavicle_r", "upperarm_l", "lowerarm_l", "hand_l", "upperarm_r", "lowerarm_r", "hand_r"]
    return {"source": source.get_path_name(), "forward": [forward.x, forward.y, forward.z], "fireInterval": definition.get_editor_property("fire_interval"), "bones": {bone: pose.get_bone_pose(bone, unreal.AnimPoseSpaces.WORLD).export_text() for bone in bones}}


def rebuild_backward_recoil(source_path, animation_path, definition_path, maximum_distance_cm=8.0):
    """
    /**
     * 原位制作只沿真实枪口轴后退的双臂与肩部加法动作
     * @param source_path	持枪基准动画
     * @param animation_path	已独占签出的后坐力序列
     * @param definition_path	轴向及射击间隔来源
     * @param maximum_distance_cm	Alpha 为一时的最大后退厘米数
     * @return 全帧写入与恢复校验 未通过不保存
     */
    """
    if not math.isfinite(maximum_distance_cm) or not 0 < maximum_distance_cm <= 12:
        raise RuntimeError("最大后退幅度必须在零到十二厘米之间")
    source, definition, pose, forward = _context(source_path, definition_path)
    animation = unreal.load_asset(animation_path)
    if not isinstance(animation, unreal.AnimSequence) or animation.get_skeleton() != source.get_skeleton():
        raise RuntimeError("后坐力序列及基准骨架不一致")
    require_asset_write([animation])
    if unreal.AnimationLibrary.get_animation_notify_events(animation) or unreal.AnimationLibrary.get_animation_curve_names(animation, unreal.RawCurveTrackTypes.RCT_FLOAT):
        raise RuntimeError("后坐力序列含事件或曲线 拒绝覆盖")
    tracks = [str(name) for name in source.data_model_interface.get_bone_track_names()]
    required = {"spine_02", "spine_03", "clavicle_l", "clavicle_r", "upperarm_l", "lowerarm_l", "hand_l", "upperarm_r", "lowerarm_r", "hand_r"}
    if not required.issubset(tracks):
        raise RuntimeError("持枪基准缺少肩部或双臂轨道")
    duration = 0.2
    frames = 48
    settle_time = min(0.09, float(definition.get_editor_property("fire_interval")) * 0.9)
    if not math.isfinite(settle_time) or settle_time <= 0:
        raise RuntimeError("装备射击间隔必须为有限正数")
    peak_time = min(0.020833333333333332, settle_time * 0.25)
    backward = forward * -maximum_distance_cm
    body_fraction = 0.25
    values = {bone: [] for bone in tracks}
    baseline = {bone: pose.get_bone_pose(bone, unreal.AnimPoseSpaces.LOCAL) for bone in tracks}
    spine_parent = pose.get_bone_pose("spine_02", unreal.AnimPoseSpaces.WORLD)
    for frame in range(frames + 1):
        weight = recoil_envelope(frame * duration / frames, peak_time, settle_time)
        local = {bone: transform.copy() for bone, transform in baseline.items()}
        body_delta = backward * (weight * body_fraction)
        local["spine_03"].translation = baseline["spine_03"].translation + spine_parent.rotation.inversed().rotate_vector(body_delta)
        for side in ("l", "r"):
            upper_name = "upperarm_" + side
            lower_name = "lowerarm_" + side
            hand_name = "hand_" + side
            upper = pose.get_bone_pose(upper_name, unreal.AnimPoseSpaces.WORLD)
            lower = pose.get_bone_pose(lower_name, unreal.AnimPoseSpaces.WORLD)
            hand = pose.get_bone_pose(hand_name, unreal.AnimPoseSpaces.WORLD)
            clavicle = pose.get_bone_pose("clavicle_" + side, unreal.AnimPoseSpaces.WORLD)
            target = hand.translation + backward * weight
            joint, end = unreal.AnimGraphLibrary.two_bone_ik(upper.translation + body_delta, lower.translation + body_delta, hand.translation + body_delta, lower.translation + body_delta, target, False, 1.0, 1.0)
            if _length(end - target) > 0.001:
                raise RuntimeError("最大受力超出手臂可达范围 不允许拉伸")
            upper_rotation = unreal.MathLibrary.quat_find_between_vectors(lower.translation - upper.translation, joint - upper.translation - body_delta) * upper.rotation
            lower_rotation = unreal.MathLibrary.quat_find_between_vectors(hand.translation - lower.translation, end - joint) * lower.rotation
            local[upper_name].rotation = clavicle.rotation.inversed() * upper_rotation
            local[lower_name].rotation = upper_rotation.inversed() * lower_rotation
            local[hand_name].rotation = lower_rotation.inversed() * hand.rotation
        if weight == 0:
            local = {bone: transform.copy() for bone, transform in baseline.items()}
        for bone in tracks:
            values[bone].append(local[bone])
    controller = animation.controller
    controller.open_bracket("重做最大轴向后坐力双臂动画", False)
    try:
        controller.set_frame_rate(unreal.FrameRate(240, 1), False)
        controller.set_number_of_frames(unreal.FrameNumber(frames), False)
        for bone in list(animation.data_model_interface.get_bone_track_names()):
            if str(bone) not in values:
                controller.remove_bone_track(bone, False)
        existing = {str(name) for name in animation.data_model_interface.get_bone_track_names()}
        for bone, keys in values.items():
            if bone not in existing:
                controller.add_bone_track(bone, False)
            if not controller.set_bone_track_keys(bone, [key.translation for key in keys], [key.rotation for key in keys], [key.scale3d for key in keys], False):
                raise RuntimeError("后坐力轨道写入失败 尚未保存: " + bone)
    finally:
        controller.close_bracket(False)
    animation.set_editor_property("additive_anim_type", unreal.AdditiveAnimationType.AAT_LOCAL_SPACE_BASE)
    animation.set_editor_property("ref_pose_type", unreal.AdditiveBasePoseType.ABPT_ANIM_FRAME)
    animation.set_editor_property("ref_pose_seq", source)
    animation.set_editor_property("ref_frame_index", 0)
    report = validate_backward_recoil(source_path, animation_path, definition_path)
    if not report["passed"]:
        raise RuntimeError("后坐力验证失败 尚未保存: " + json.dumps(report))
    if not unreal.EditorAssetLibrary.save_loaded_asset(animation, False):
        raise RuntimeError("后坐力资产保存失败")
    report.update({"saved": True, "maximumDistanceCm": maximum_distance_cm, "peakTime": peak_time, "settleTime": settle_time, "keys": frames + 1})
    return report


def validate_backward_recoil(source_path, animation_path, definition_path):
    """
    /**
     * @param source_path	持枪基准动画
     * @param animation_path	待验证加法序列
     * @param definition_path	真实枪口轴来源
     * @return 全帧轴向 双手朝向 握持 首尾与下半身误差
     */
    """
    source, definition, baseline, forward = _context(source_path, definition_path)
    animation = unreal.load_asset(animation_path)
    options = unreal.AnimPoseEvaluationOptions()
    options.evaluation_type = unreal.AnimDataEvalType.RAW
    options.should_retarget = False
    options.retrieve_additive_as_full_pose = True
    count = animation.data_model_interface.get_number_of_keys()
    maximum_axis_error = 0.0
    maximum_rotation = 0.0
    maximum_grip_error = 0.0
    maximum_lower_body_error = 0.0
    peak_distance = 0.0
    endpoint_error = 0.0
    alpha_reports = {alpha: {"peakBackwardCm": 0.0, "maxOffAxisCm": 0.0, "maxHandRotationDegrees": 0.0, "maxGripSeparationErrorCm": 0.0} for alpha in (0.0, 0.5, 1.0)}
    first_right = baseline.get_bone_pose("hand_r", unreal.AnimPoseSpaces.WORLD)
    first_left = baseline.get_bone_pose("hand_l", unreal.AnimPoseSpaces.WORLD)
    initial_separation = first_left.translation - first_right.translation
    lower_bones = ["root", "pelvis", "thigh_l", "thigh_r", "calf_l", "calf_r", "foot_l", "foot_r"]
    for frame in range(count):
        pose = animation.get_anim_pose_at_frame(frame, options)
        right = pose.get_bone_pose("hand_r", unreal.AnimPoseSpaces.WORLD)
        left = pose.get_bone_pose("hand_l", unreal.AnimPoseSpaces.WORLD)
        for alpha, metrics in alpha_reports.items():
            right_position, right_rotation = _alpha_hand_pose(baseline, pose, "r", alpha)
            left_position, left_rotation = _alpha_hand_pose(baseline, pose, "l", alpha)
            metrics["maxGripSeparationErrorCm"] = max(metrics["maxGripSeparationErrorCm"], _length(left_position - right_position - initial_separation))
            for original, position, rotation in ((first_right, right_position, right_rotation), (first_left, left_position, left_rotation)):
                delta = position - original.translation
                axial = unreal.MathLibrary.dot_vector_vector(delta, forward)
                metrics["peakBackwardCm"] = max(metrics["peakBackwardCm"], -axial)
                metrics["maxOffAxisCm"] = max(metrics["maxOffAxisCm"], _length(delta - forward * axial))
                metrics["maxHandRotationDegrees"] = max(metrics["maxHandRotationDegrees"], _angle(original.rotation, rotation))
        maximum_grip_error = max(maximum_grip_error, _length(left.translation - right.translation - initial_separation))
        for bone, original, current in (("hand_r", first_right, right), ("hand_l", first_left, left)):
            delta = current.translation - original.translation
            axial = unreal.MathLibrary.dot_vector_vector(delta, forward)
            maximum_axis_error = max(maximum_axis_error, _length(delta - forward * axial))
            maximum_rotation = max(maximum_rotation, _angle(original.rotation, current.rotation))
            peak_distance = max(peak_distance, -axial)
            if frame in (0, count - 1):
                endpoint_error = max(endpoint_error, _length(delta))
        for bone in lower_bones:
            original = baseline.get_bone_pose(bone, unreal.AnimPoseSpaces.WORLD)
            current = pose.get_bone_pose(bone, unreal.AnimPoseSpaces.WORLD)
            maximum_lower_body_error = max(maximum_lower_body_error, _length(current.translation - original.translation), _angle(original.rotation, current.rotation))
    full_pose_passed = max(maximum_axis_error, maximum_rotation, maximum_grip_error, maximum_lower_body_error, endpoint_error) < 0.01 and peak_distance > 0.0
    alpha_passed = all(metrics["maxOffAxisCm"] < 0.3 and metrics["maxHandRotationDegrees"] < 0.15 and metrics["maxGripSeparationErrorCm"] < 0.35 for metrics in alpha_reports.values())
    passed = full_pose_passed and alpha_passed
    return {"animation": animation_path, "passed": passed, "peakBackwardCm": peak_distance, "maxOffAxisCm": maximum_axis_error, "maxHandRotationDegrees": maximum_rotation, "maxGripSeparationErrorCm": maximum_grip_error, "lowerBodyMaxError": maximum_lower_body_error, "endpointErrorCm": endpoint_error, "framesAudited": count, "alphaAudit": alpha_reports}


def _unique(nodes, predicate, description):
    """/** @param nodes 候选对象 @param predicate 判定函数 @param description 报错上下文 @return 唯一对象 */"""
    matches = [node for node in nodes if predicate(node)]
    if len(matches) != 1:
        raise RuntimeError(description + "必须唯一 实际数量: " + str(len(matches)))
    return matches[0]


def _link(output, input_pin):
    """/** @param output 输出引脚 @param input_pin 输入引脚 @return 连线成功时无返回值 */"""
    if not output.is_valid() or not input_pin.is_valid() or not output.try_create_connection(input_pin):
        raise RuntimeError("后坐力合并连线失败 尚未保存")


def bind_recoil_additive_inputs(blueprint, animation):
    """
    /**
     * 维护已有加法层中的后坐力输入 不重新创建图表或落地状态机
     * @param blueprint	基础动画层
     * @param animation	最大受力加法序列
     * @return 输入绑定成功时无返回值 结构不匹配则报错
     */
    """
    graph = unreal.BlueprintEditorLibrary.find_graph(blueprint, "FullBodyAdditives")
    if graph is None:
        raise RuntimeError("原有 FullBodyAdditives 层不存在")
    editor = unreal.BlueprintGraphEditor.get_graph_editor(graph)
    nodes = list(editor.list_all_nodes())
    root = _unique(nodes, lambda node: node.get_class().get_name() == "AnimGraphNode_Root", "后坐力输出")
    identity = _unique(nodes, lambda node: node.get_class().get_name() == "AnimGraphNode_IdentityPose", "后坐力零姿势")
    connected = list(identity.find_output_pin("Pose").list_connected_pins())
    if len(connected) != 1 or str(connected[0].get_pin_name()) != "Base":
        raise RuntimeError("后坐力首层基础姿势异常 尚未保存")
    blend = connected[0].get_owning_node()
    additive = list(blend.find_input_pin("Additive").list_connected_pins())
    if len(additive) != 1:
        raise RuntimeError("后坐力首层序列输入异常 尚未保存")
    evaluator = additive[0].get_owning_node()
    connected = list(evaluator.find_output_pin("Pose").list_connected_pins())
    if len(connected) != 1 or str(connected[0].get_pin_name()) != "Additive":
        raise RuntimeError("后坐力播放器必须接入唯一加法输入")
    if blend.get_class().get_name() != "AnimGraphNode_ApplyAdditive":
        raise RuntimeError("后坐力权重节点类型错误")
    library = unreal.BBBBlueprintEditorLibrary
    if len(nodes) not in (7, 12):
        raise RuntimeError("后坐力层包含未识别结构 尚未保存")
    if len(nodes) == 7:
        from BBBWeaponHandlingTools import _Graph
        g = _Graph(graph)
        sources = {}
        for pin_name, source_node in (("Sequence", evaluator), ("ExplicitTime", evaluator), ("Alpha", blend)):
            links = list(source_node.find_input_pin(pin_name).list_connected_pins())
            if len(links) != 1:
                raise RuntimeError("后坐力输入必须具有唯一属性访问 " + pin_name)
            sources[pin_name] = links[0]
        extra_evaluator = library.create_native_animation_node(graph, unreal.AnimGraphNode_SequenceEvaluator.static_class(), unreal.IntPoint(2200, 500))
        extra_blend = library.create_native_animation_node(graph, unreal.AnimGraphNode_ApplyAdditive.static_class(), unreal.IntPoint(2800, 0))
        if extra_evaluator is None or extra_blend is None:
            raise RuntimeError("超额后坐力节点创建失败 尚未保存")
        extra_evaluator.set_editor_property("node", evaluator.get_editor_property("node"))
        extra_blend.set_editor_property("node", blend.get_editor_property("node"))
        for pin_name, path in (("Sequence", ["GetWeaponRecoilAnimation"]), ("ExplicitTime", ["GetWeaponRecoilTime"])):
            if not library.bind_animation_node_input(extra_evaluator, pin_name, path):
                raise RuntimeError("超额后坐力输入展开失败 " + pin_name)
            pin = extra_evaluator.find_input_pin(pin_name)
            generated = [link.get_owning_node() for link in pin.list_connected_pins()]
            pin.break_pin_links()
            _link(sources[pin_name], pin)
            editor.remove_nodes(generated)
        first = g.call("FClamp", inputs={"Value": sources["Alpha"], "Min": 0, "Max": 1})
        residual = g.call("Subtract_DoubleDouble", inputs={"A": sources["Alpha"], "B": 1})
        second = g.call("FClamp", inputs={"Value": g.out(residual), "Min": 0, "Max": 1})
        blend.find_input_pin("Alpha").break_pin_links()
        _link(g.out(first), blend.find_input_pin("Alpha"))
        _link(g.out(second), extra_blend.find_input_pin("Alpha"))
        root.find_input_pin("Result").break_pin_links()
        _link(blend.find_output_pin("Pose"), extra_blend.find_input_pin("Base"))
        _link(extra_evaluator.find_output_pin("Pose"), extra_blend.find_input_pin("Additive"))
        _link(extra_blend.find_output_pin("Pose"), root.find_input_pin("Result"))
        for node, position in ((first, (1600, 750)), (residual, (2000, 900)), (second, (2400, 900)), (root, (3200, 0))):
            node.set_node_pos(unreal.IntPoint(*position))
    evaluators = [node for node in editor.list_all_nodes() if node.get_class().get_name() == "AnimGraphNode_SequenceEvaluator"]
    if len(evaluators) != 2 or len(list(editor.list_all_nodes())) != 12:
        raise RuntimeError("后坐力双层倍率结构不完整 尚未保存")
    for player in evaluators:
        for name, path in (("Sequence", ["GetWeaponRecoilAnimation"]), ("ExplicitTime", ["GetWeaponRecoilTime"])):
            links = list(player.find_input_pin(name).list_connected_pins())
            if len(links) != 1 or list(library.get_property_access_path(links[0].get_owning_node())) != path:
                raise RuntimeError("后坐力播放器绑定不一致 尚未保存 " + name)



def _create_node(editor, ending, position):
    """/** @param editor 目标图编辑器 @param ending 可用节点名 @param position 坐标 @return 新节点 */"""
    available = list(editor.list_available_nodes([]))
    name = _unique(available, lambda item: str(item).rsplit("|", 1)[-1] == ending, "节点类型 " + ending)
    node = editor.create_node_from_name(str(name), unreal.Vector2D(*position), [])
    if node is None:
        raise RuntimeError("创建加法节点失败: " + ending)
    return node


def merge_recoil_additives(interface_path, base_path, main_path, dependent_paths, animation_path):
    """
    /**
     * 将独立后坐力合入原有加法输出 保留落地状态机及其它图
     * @param interface_path	动画层接口
     * @param base_path	基础动画层
     * @param main_path	主动画蓝图
     * @param dependent_paths	需要同步编译的派生层
     * @param animation_path	标准最大受力加法动画
     * @return 结构回读和编译保存结果
     */
    """
    interface, base, main = [unreal.load_asset(path) for path in (interface_path, base_path, main_path)]
    dependents = [unreal.load_asset(path) for path in dependent_paths]
    if any(not isinstance(item, unreal.AnimBlueprint) for item in [interface, base, main] + dependents):
        raise RuntimeError("动画蓝图资产无效")
    animation = unreal.load_asset(animation_path)
    if not isinstance(animation, unreal.AnimSequence) or animation.get_editor_property("additive_anim_type") != unreal.AdditiveAnimationType.AAT_LOCAL_SPACE_BASE:
        raise RuntimeError("需要局部空间后坐力加法序列")
    require_asset_write([interface, base, main] + dependents)
    layer = unreal.BlueprintEditorLibrary.find_graph(base, "FullBodyAdditives")
    old = unreal.BlueprintEditorLibrary.find_graph(base, "FullBodyRecoil")
    graph = unreal.BlueprintEditorLibrary.find_graph(main, "AnimGraph")
    if layer is None or old is None or graph is None:
        raise RuntimeError("预期的现有动画层不存在 拒绝重复或不完整合并")
    editor = unreal.BlueprintGraphEditor.get_graph_editor(layer)
    nodes = list(editor.list_all_nodes())
    state = _unique(nodes, lambda node: node.get_class().get_name() == "AnimGraphNode_StateMachine", "落地恢复状态机")
    root = _unique(nodes, lambda node: node.get_class().get_name() == "AnimGraphNode_Root", "原有层输出")
    if len(list(root.find_input_pin("Result").list_connected_pins())) != 1:
        raise RuntimeError("原有加法层输出结构异常")
    main_editor = unreal.BlueprintGraphEditor.get_graph_editor(graph)
    main_nodes = list(main_editor.list_all_nodes())
    snapshot = json.loads(unreal.BBBBlueprintEditorLibrary.inspect_blueprint_graph_logical_snapshot(graph))
    layer_record = _unique(snapshot["nodes"], lambda node: node.get("animNode", {}).get("properties", {}).get("Layer") == "FullBodyRecoil", "主图后坐力调用")
    old_layer = _unique(main_nodes, lambda node: node.get_path_name() == layer_record["path"], "主图后坐力节点")
    old_blend = old_layer.find_output_pin("Pose").list_connected_pins()[0].get_owning_node()
    original_blend = old_blend.find_input_pin("Base").list_connected_pins()[0].get_owning_node()
    if old_blend.get_class().get_name() != "AnimGraphNode_ApplyAdditive" or original_blend.get_class().get_name() != "AnimGraphNode_ApplyAdditive":
        raise RuntimeError("主图加法链结构与预期不一致")
    landing_alpha = float(original_blend.find_input_pin("Alpha").get_pin_value())
    if abs(landing_alpha - 0.65) > 0.0001:
        raise RuntimeError("落地恢复原权重已变化 拒绝覆盖")
    downstream = list(old_blend.find_output_pin("Pose").list_connected_pins())
    if len(downstream) != 1:
        raise RuntimeError("后坐力输出必须有唯一后继")
    zero = _create_node(editor, "Additive标识姿势", (-950, -100))
    landing = _create_node(editor, "应用Additive动画", (-600, 0))
    evaluator = _create_node(editor, "计算“" + animation.get_name() + "”（additive）", (-600, 330))
    recoil = _create_node(editor, "应用Additive动画", (-150, 100))
    evaluator_data = evaluator.get_editor_property("node")
    evaluator_data.import_text(evaluator_data.export_text().replace("bShouldLoop=True", "bShouldLoop=False").replace("bTeleportToExplicitTime=False", "bTeleportToExplicitTime=True"))
    evaluator.set_editor_property("node", evaluator_data)
    library = unreal.BBBBlueprintEditorLibrary
    if not library.bind_animation_node_input(evaluator, "ExplicitTime", ["GetWeaponRecoilTime"]):
        raise RuntimeError("后坐力时间绑定失败")
    if not library.bind_animation_node_input(recoil, "Alpha", ["GetWeaponBackwardRecoilStrength"]):
        raise RuntimeError("后坐力权重绑定失败")
    recoil_data = recoil.get_editor_property("node")
    clamp = recoil_data.get_editor_property("alpha_scale_bias_clamp")
    clamp.set_editor_property("interp_result", True)
    clamp.set_editor_property("interp_speed_increasing", 80.0)
    clamp.set_editor_property("interp_speed_decreasing", 40.0)
    recoil_data.set_editor_property("alpha_scale_bias_clamp", clamp)
    recoil.set_editor_property("node", recoil_data)
    landing.find_input_pin("Alpha").set_pin_value(str(landing_alpha))
    root.find_input_pin("Result").break_pin_links()
    _link(zero.find_output_pin("Pose"), landing.find_input_pin("Base"))
    _link(state.find_output_pin("Pose"), landing.find_input_pin("Additive"))
    _link(landing.find_output_pin("Pose"), recoil.find_input_pin("Base"))
    _link(evaluator.find_output_pin("Pose"), recoil.find_input_pin("Additive"))
    _link(recoil.find_output_pin("Pose"), root.find_input_pin("Result"))
    state.set_node_pos(unreal.IntPoint(-950, 120))
    root.set_node_pos(unreal.IntPoint(250, 100))
    for pin in downstream:
        pin.break_pin_links()
        _link(original_blend.find_output_pin("Pose"), pin)
    original_blend.find_input_pin("Alpha").set_pin_value("1.0")
    main_editor.remove_nodes([old_blend, old_layer])
    unreal.BlueprintEditorLibrary.remove_graph(base, old)
    for dependent in dependents:
        dependent_old = unreal.BlueprintEditorLibrary.find_graph(dependent, "FullBodyRecoil")
        if dependent_old is not None:
            unreal.BlueprintEditorLibrary.remove_graph(dependent, dependent_old)
    interface_old = unreal.BlueprintEditorLibrary.find_graph(interface, "FullBodyRecoil")
    if interface_old is None:
        raise RuntimeError("接口缺少待移除的后坐力层")
    unreal.BlueprintEditorLibrary.remove_graph(interface, interface_old)
    results = []
    for asset in [interface, base] + dependents + [main]:
        unreal.BlueprintToolset.compile_blueprint(asset, warnings_as_errors=True)
        if unreal.BlueprintEditorLibrary.find_graph(asset, "FullBodyRecoil") is not None:
            raise RuntimeError("独立后坐力层移除后重新生成 尚未保存")
        results.append({"asset": asset.get_path_name(), "status": str(asset.get_editor_property("status"))})
    for asset in [interface, base] + dependents + [main]:
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError("动画蓝图保存失败: " + asset.get_path_name())
    return {"saved": True, "landingAlpha": landing_alpha, "mainAlpha": 1.0, "recoilAlphaPath": ["GetWeaponBackwardRecoilStrength"], "compiled": results}


def configure_continuous_body_recoil(base_path, main_path, animation_path, source_path, definition_path):
    """
    /**
     * @param base_path	原有基础动画层
     * @param main_path	原有主动画蓝图
     * @param animation_path	共享加法序列
     * @param source_path	角色握姿基准
     * @param definition_path	枪口轴参考配置
     * @return 编译和后震姿势保存结果
     */
    """
    base, main, animation = [unreal.load_asset(path) for path in (base_path, main_path, animation_path)]
    source, _, pose, forward = _context(source_path, definition_path)
    if not isinstance(base, unreal.AnimBlueprint) or not isinstance(main, unreal.AnimBlueprint):
        raise RuntimeError("后震需要既有基础层与主动画蓝图")
    if not isinstance(animation, unreal.AnimSequence) or animation.get_skeleton() != source.get_skeleton():
        raise RuntimeError("共享后震序列与基准骨架不一致")
    if unreal.AnimationLibrary.get_animation_notify_events(animation) or unreal.AnimationLibrary.get_animation_curve_names(animation, unreal.RawCurveTrackTypes.RCT_FLOAT):
        raise RuntimeError("共享后震序列包含事件或曲线")
    require_asset_write([base, main, animation])

    edits = unreal.BlueprintEditorLibrary
    source_graph = edits.find_graph(base, "FullBodyAdditives")
    graph = edits.find_graph(base, "FullBody_SkeletalControls")
    main_graph = edits.find_graph(main, "AnimGraph")
    if not source_graph or not graph or not main_graph:
        raise RuntimeError("找不到当前角色后震链")
    source_editor, editor, main_editor = [unreal.BlueprintGraphEditor.get_graph_editor(g) for g in (source_graph, graph, main_graph)]
    library = unreal.BBBBlueprintEditorLibrary
    snapshot = lambda g: json.loads(library.inspect_blueprint_graph_logical_snapshot(g))
    old_layer_record = _unique(snapshot(main_graph)["nodes"], lambda n: n.get("animNode", {}).get("properties", {}).get("Layer") == "FullBodyAdditives", "原后震调用")
    old_layer = unreal.load_object(None, old_layer_record["path"])
    old_apply = old_layer.find_output_pin("Pose").list_connected_pins()[0].get_owning_node()
    if old_apply.get_class().get_name() != "AnimGraphNode_ApplyAdditive":
        raise RuntimeError("原后震叠加连接异常")
    original_pose = _unique(list(old_apply.find_input_pin("Base").list_connected_pins()), lambda _: True, "原姿势")
    next_pose = _unique(list(old_apply.find_output_pin("Pose").list_connected_pins()), lambda _: True, "后震原后继")
    fabrik = _unique(list(editor.list_all_nodes()), lambda n: n.get_class().get_name() == "AnimGraphNode_Fabrik", "左手求解")
    convert = _unique(list(fabrik.find_input_pin("ComponentPose").list_connected_pins()), lambda _: True, "左手输入").get_owning_node()
    if convert.get_class().get_name() != "AnimGraphNode_LocalToComponentSpace":
        raise RuntimeError("左手求解前缺少局部姿势入口")
    destination = convert.find_input_pin("LocalPose")
    prior = _unique(list(destination.list_connected_pins()), lambda _: True, "瞄准后输出")
    source_nodes = list(source_editor.list_all_nodes())
    evaluator = next(n for n in source_nodes if n.get_class().get_name() == "AnimGraphNode_SequenceEvaluator")
    apply = next(n for n in source_nodes if n.get_class().get_name() == "AnimGraphNode_ApplyAdditive")
    copied_nodes = [evaluator, apply]
    copied_paths = {n.get_path_name() for n in copied_nodes}
    guids = {n["path"]: n["guid"] for n in snapshot(source_graph)["nodes"] if n["path"] in copied_paths}
    root = _unique(source_nodes, lambda n: n.get_class().get_name() == "AnimGraphNode_Root", "原加法层输出")
    identity = _unique(source_nodes, lambda n: n.get_class().get_name() == "AnimGraphNode_IdentityPose", "原加法层中性姿势")

    with unreal.ScopedEditorTransaction("迁移连续身体后震"):
        for name in ("Sequence", "ExplicitTime"):
            evaluator.find_input_pin(name).break_pin_links()
        evaluator.find_output_pin("Pose").break_pin_links()
        for name in ("Base", "Additive", "Alpha"):
            apply.find_input_pin(name).break_pin_links()
        apply.find_output_pin("Pose").break_pin_links()
        copied = json.loads(library.copy_blueprint_graph_nodes(source_graph, graph,
            [guids[n.get_path_name()] for n in copied_nodes], {}, False))
        if copied.get("error") or len(copied.get("created", [])) != 2:
            raise RuntimeError("复制后震节点失败 " + str(copied))
        by_guid = {row["sourceGuid"].lower(): unreal.load_object(None, row["path"]) for row in copied["created"]}
        eval_node, blend_node = [by_guid[guids[n.get_path_name()].lower()] for n in copied_nodes]
        position = convert.get_node_pos()
        eval_node.set_node_pos(unreal.IntPoint(position.x - 330, position.y + 220))
        blend_node.set_node_pos(unreal.IntPoint(position.x - 225, position.y + 65))
        eval_node.find_input_pin("ExplicitTime").set_pin_value("0.0")
        if not library.bind_animation_node_input(eval_node, "Sequence", ["GetWeaponRecoilAnimation"]):
            raise RuntimeError("后震序列绑定失败")
        if not library.bind_animation_node_input(blend_node, "Alpha", ["GetWeaponBackwardRecoilStrength"]):
            raise RuntimeError("后震强度绑定失败")
        destination.break_pin_links()
        _link(prior, blend_node.find_input_pin("Base"))
        _link(eval_node.find_output_pin("Pose"), blend_node.find_input_pin("Additive"))
        _link(blend_node.find_output_pin("Pose"), destination)
        next_pose.break_pin_links()
        _link(original_pose, next_pose)
        main_editor.remove_nodes([old_layer, old_apply])
        source_editor.remove_nodes([node for node in source_nodes if node not in (root, identity)])
        _link(identity.find_output_pin("Pose"), root.find_input_pin("Result"))

    for blueprint in (base, main):
        unreal.BlueprintToolset.compile_blueprint(blueprint, warnings_as_errors=True)
        if blueprint.get_editor_property("status") != unreal.BlueprintStatus.BS_UP_TO_DATE:
            raise RuntimeError("连续后震蓝图编译失败 " + blueprint.get_path_name())

    space = unreal.AnimPoseSpaces
    pelvis, spine, parent, chest = [pose.get_bone_pose(name, space.WORLD)
        for name in ("pelvis", "spine_01", "spine_02", "spine_03")]
    lever = chest.translation - spine.translation
    bend = unreal.MathLibrary.quat_find_between_vectors(lever, lever - forward * 3.0)
    spine_rotation = (pelvis.rotation.inversed() * bend * spine.rotation).normalized()
    chest_rotation = ((bend * parent.rotation).inversed() * chest.rotation).normalized()
    controller = animation.controller
    controller.open_bracket("写入由胸肩整体承担的后震姿势", False)
    try:
        controller.set_number_of_frames(unreal.FrameNumber(1), False)
        for bone in animation.data_model_interface.get_bone_track_names():
            value = pose.get_bone_pose(bone, space.LOCAL)
            if str(bone).lower() == "spine_01":
                value.rotation = spine_rotation
            if str(bone).lower() == "spine_03":
                value.rotation = chest_rotation
            if not controller.set_bone_track_keys(bone, [value.translation] * 2, [value.rotation] * 2, [value.scale3d] * 2, False):
                raise RuntimeError("共享后震骨轨写入失败 " + str(bone))
    finally:
        controller.close_bracket(False)
    if animation.get_editor_property("ref_pose_seq") != source or animation.data_model_interface.get_number_of_keys() != 2:
        raise RuntimeError("共享后震加法基准或关键帧异常")
    for asset in (animation, base, main):
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError("连续后震保存失败 " + asset.get_path_name())
    return {"saved": True, "peakDistanceCm": 3.0, "sampleTime": 0.0, "nodes": [eval_node.get_path_name(), blend_node.get_path_name()]}


def move_split_recoil_to_layers(main_path, base_path, dry_run):
    """/** @param main_path 主动画蓝图 @param base_path 公共武器层 @param dry_run 只核对原链 @return 图层连线和编译保存结果 */"""
    main, base = [unreal.load_asset(path) for path in (main_path, base_path)]
    if main == base or not all(isinstance(asset, unreal.AnimBlueprint) for asset in (main, base)):
        raise RuntimeError("需要不同的角色和基础动画蓝图")
    if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
        raise RuntimeError("PIE 期间禁止重构角色动画层")

    api = unreal.BBBBlueprintEditorLibrary
    find = unreal.BlueprintEditorLibrary.find_graph
    main_graph = find(main, "AnimGraph")
    weapon_graph = find(base, "FullBody_SkeletalControls")
    head_layer_name = "HeadPoseCorrection"
    if not main_graph or not weapon_graph or find(main, head_layer_name):
        raise RuntimeError("要求已有主图和骨骼控制层 头部修正层尚未建立")

    def snapshot(graph):
        return json.loads(api.inspect_blueprint_graph_logical_snapshot(graph))["nodes"]

    def node(rows, predicate, label):
        return unreal.load_object(None, _unique(rows, predicate, label)["path"])

    def source(target, pin_name, node_class=None):
        pin = _unique(list(target.find_input_pin(pin_name).list_connected_pins()), lambda _: True, pin_name + "来源")
        if node_class and pin.get_owning_node().get_class().get_name() != node_class:
            raise RuntimeError(pin_name + "来源类型变化 预期 " + node_class)
        return pin

    def consumers(output, expected):
        actual = {(pin.get_owning_node().get_path_name(), str(pin.get_pin_name())) for pin in output.list_connected_pins()}
        named = {(owner.get_path_name(), pin_name) for owner, pin_name in expected}
        if actual != named:
            raise RuntimeError("后坐力输出仍被其他节点使用 " + output.get_owning_node().get_path_name())

    main_nodes = snapshot(main_graph)
    weapon_nodes = snapshot(weapon_graph)
    skeletal = node(main_nodes, lambda row: row.get("animNodeProperties", {}).get("layer") == "FullBody_SkeletalControls",
                    "主图武器控制调用")
    weapon_aim = node(weapon_nodes, lambda row: row["nodeClass"].endswith(".AnimGraphNode_AimIK"), "枪口 AimIK")
    weapon_input = source(weapon_aim, "ComponentPose", "AnimGraphNode_LocalToComponentSpace").get_owning_node()
    weapon_pose = source(weapon_input, "LocalPose", "AnimGraphNode_LinkedInputPose")
    body = source(skeletal, "InPose", "AnimGraphNode_ApplyAdditive").get_owning_node()
    body_input = source(body, "Base", "AnimGraphNode_LinkedAnimLayer")
    body_mask = source(body, "Additive", "AnimGraphNode_LayeredBoneBlend").get_owning_node()
    head_aim = node(main_nodes, lambda row: row["nodeClass"].endswith(".AnimGraphNode_AimIK"), "头部 AimIK")
    to_component = source(head_aim, "ComponentPose", "AnimGraphNode_LocalToComponentSpace").get_owning_node()
    head_input = source(to_component, "LocalPose", "AnimGraphNode_ControlRig")
    to_local = _unique(list(head_aim.find_output_pin("Pose").list_connected_pins()), lambda _: True, "头部转回局部").get_owning_node()
    head = _unique(list(to_local.find_output_pin("Pose").list_connected_pins()), lambda _: True, "头部加法").get_owning_node()
    head_output = _unique(list(head.find_output_pin("Pose").list_connected_pins()), lambda _: True, "头部下游")
    head_mask = source(head, "Additive", "AnimGraphNode_LayeredBoneBlend").get_owning_node()
    evaluator = source(body_mask, "BlendPoses_0", "AnimGraphNode_SequenceEvaluator").get_owning_node()
    neutral = source(body_mask, "BasePose", "AnimGraphNode_IdentityPose").get_owning_node()
    alpha = source(body, "Alpha", "K2Node_PropertyAccess").get_owning_node()
    sequence = source(evaluator, "Sequence", "K2Node_PropertyAccess").get_owning_node()
    target = source(head_aim, "AimTarget", "K2Node_PropertyAccess").get_owning_node()
    head_alpha = source(head_aim, "Alpha", "K2Node_PropertyAccess").get_owning_node()
    rows = {row["path"]: row for row in main_nodes}
    for reader, method in ((alpha, "GetWeaponBackwardRecoilStrength"), (sequence, "GetWeaponRecoilAnimation"),
                           (target, "GetAimTargetComponentSpace"), (head_alpha, "Get_HeadLookAlpha")):
        if rows[reader.get_path_name()].get("propertyAccessPath") != [method]:
            raise RuntimeError("后坐力或头部属性来源已变化 " + method)
    if (head.get_class().get_name() != "AnimGraphNode_ApplyAdditive"
        or to_local.get_class().get_name() != "AnimGraphNode_ComponentToLocalSpace"
        or str(head_output.get_pin_name()) != "BlendPose_1"
        or head_output.get_owning_node().get_class().get_name() != "AnimGraphNode_BlendListByBool"
        or abs(float(evaluator.find_input_pin("ExplicitTime").get_pin_value())) > 0.000001):
        raise RuntimeError("头部后坐力链或固定采样时间已变化")

    consumers(evaluator.find_output_pin("Pose"), [(body_mask, "BlendPoses_0"), (head_mask, "BlendPoses_0")])
    consumers(neutral.find_output_pin("Pose"), [(body_mask, "BasePose"), (head_mask, "BasePose")])
    consumers(alpha.find_output_pin("Value"), [(body, "Alpha"), (head, "Alpha")])
    consumers(body_mask.find_output_pin("Pose"), [(body, "Additive")])
    consumers(body.find_output_pin("Pose"), [(skeletal, "InPose")])
    consumers(head_mask.find_output_pin("Pose"), [(head, "Additive")])
    consumers(target.find_output_pin("Value"), [(head_aim, "AimTarget")])
    consumers(head_alpha.find_output_pin("Value"), [(head_aim, "Alpha")])
    consumers(sequence.find_output_pin("Value"), [(evaluator, "Sequence")])
    report = {"headLayer": head_layer_name, "bodyLayer": weapon_graph.get_path_name(),
              "sourceNodes": [rows[value.get_path_name()]["guid"] for value in (body, head, head_aim)],
              "dryRun": dry_run}
    if dry_run:
        return report
    require_asset_write([main, base])

    def copy_nodes(graph, placements):
        guids = [rows[original.get_path_name()]["guid"] for original, _, _ in placements]
        result = json.loads(api.copy_blueprint_graph_nodes(main_graph, graph, guids, {}, False))
        if result.get("error") or len(result.get("created", [])) != len(placements):
            raise RuntimeError("复制后坐力节点失败 " + str(result))
        copies = {item["sourceGuid"].lower(): unreal.load_object(None, item["path"]) for item in result["created"]}
        for (_, x, y), guid in zip(placements, guids):
            copies[guid.lower()].set_node_pos(unreal.IntPoint(x, y))
        return {original.get_path_name(): copies[guid.lower()] for (original, _, _), guid in zip(placements, guids)}

    with unreal.ScopedEditorTransaction("后坐力分层并保留求解顺序"):
        call = api.create_local_animation_layer(main_graph, head_layer_name, to_component.get_node_pos())
        if not call:
            raise RuntimeError("创建角色自己的头部修正层失败")
        head_graph = find(main, head_layer_name)
        head_rows = snapshot(head_graph)
        root = node(head_rows, lambda row: row["nodeClass"].endswith(".AnimGraphNode_Root"), "头部层输出")
        layer_input = source(root, "Result", "AnimGraphNode_LinkedInputPose")
        root.set_node_pos(unreal.IntPoint(1472, 0))

        for item, pin in ((body, "Base"), (skeletal, "InPose"), (head_mask, "BasePose"),
                          (head_mask, "BlendPoses_0"), (head, "Alpha")):
            item.find_input_pin(pin).break_pin_links()
        start = weapon_input.get_node_pos()
        x, y = start.x, start.y
        body_nodes = copy_nodes(weapon_graph, [
            (sequence, x - 1488, y + 420), (evaluator, x - 1120, y + 420), (neutral, x - 1120, y + 288),
            (body_mask, x - 768, y + 288), (alpha, x - 768, y + 608), (body, x - 416, y),
        ])
        body_copy = body_nodes[body.get_path_name()]
        weapon_input.find_input_pin("LocalPose").break_pin_links()
        weapon_pose.get_owning_node().set_node_pos(unreal.IntPoint(x - 800, y))
        _link(weapon_pose, body_copy.find_input_pin("Base"))
        _link(body_copy.find_output_pin("Pose"), weapon_input.find_input_pin("LocalPose"))
        _link(body_input, skeletal.find_input_pin("InPose"))

        for item, pin in ((body_mask, "BasePose"), (body_mask, "BlendPoses_0"), (body, "Alpha"),
                          (to_component, "LocalPose")):
            item.find_input_pin(pin).break_pin_links()
        head_output.break_pin_links()
        _link(neutral.find_output_pin("Pose"), head_mask.find_input_pin("BasePose"))
        _link(evaluator.find_output_pin("Pose"), head_mask.find_input_pin("BlendPoses_0"))
        _link(alpha.find_output_pin("Value"), head.find_input_pin("Alpha"))
        head_nodes = copy_nodes(head_graph, [
            (to_component, 0, 0), (head_aim, 448, 0), (to_local, 832, 0), (target, 0, 176), (head_alpha, 0, 336),
            (sequence, -480, 672), (evaluator, 0, 672), (neutral, 0, 528),
            (head_mask, 448, 528), (alpha, 448, 848), (head, 1104, 0),
        ])
        root.find_input_pin("Result").break_pin_links()
        _link(layer_input, head_nodes[to_component.get_path_name()].find_input_pin("LocalPose"))
        _link(head_nodes[head.get_path_name()].find_output_pin("Pose"), root.find_input_pin("Result"))
        _link(head_input, call.find_input_pin("InPose"))
        _link(call.find_output_pin("Pose"), head_output)
        unreal.BlueprintGraphEditor.get_graph_editor(main_graph).remove_nodes([
            body, body_mask, sequence, evaluator, neutral, alpha,
            to_component, head_aim, to_local, target, head_alpha, head_mask, head,
        ])

        for asset in (base, main):
            unreal.BlueprintToolset.compile_blueprint(asset, warnings_as_errors=True)
            if asset.get_editor_property("status") != unreal.BlueprintStatus.BS_UP_TO_DATE:
                raise RuntimeError("后坐力重构编译失败 " + asset.get_path_name())

    report["saved"] = []
    for asset in (base, main):
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError("后坐力重构保存失败 已保存 " + str(report["saved"]))
        report["saved"].append(asset.get_path_name())
    return report


def configure_split_body_recoil(main_path, animation_path, definition_path):
    """
    /**
     * @param main_path        现有角色主动画蓝图
     * @param animation_path   现有共用后震序列
     * @param definition_path  持枪基准的枪械配置
     * @return 骨骼范围 连线和编译保存结果
     */
    """
    main = unreal.load_asset(main_path)
    animation = unreal.load_asset(animation_path)
    if not isinstance(main, unreal.AnimBlueprint) or not isinstance(animation, unreal.AnimSequence):
        raise RuntimeError("角色主蓝图或共用后震序列无效")
    require_asset_write([main, animation])

    source = animation.get_editor_property("ref_pose_seq")
    if source is None or animation.get_editor_property("ref_frame_index") != 0:
        raise RuntimeError("共用后震缺少首帧持枪基准")
    if animation.get_editor_property("additive_anim_type") != unreal.AdditiveAnimationType.AAT_LOCAL_SPACE_BASE:
        raise RuntimeError("共用后震必须是局部空间加法")
    if animation.data_model_interface.get_number_of_keys() != 2:
        raise RuntimeError("预期共用后震为双键固定姿势")
    _, _, reference, forward = _context(source.get_path_name(), definition_path)
    options = unreal.AnimPoseEvaluationOptions()
    options.evaluation_type = unreal.AnimDataEvalType.RAW
    options.should_retarget = False
    options.retrieve_additive_as_full_pose = True
    peak = animation.get_anim_pose_at_frame(0, options)
    space = unreal.AnimPoseSpaces
    pelvis, spine, spine_parent, chest = [
        reference.get_bone_pose(name, space.WORLD)
        for name in ("pelvis", "spine_01", "spine_02", "spine_03")
    ]
    lever = chest.translation - spine.translation
    bend = unreal.MathLibrary.quat_find_between_vectors(lever, lever - forward * 9.0)
    rotations = {
        "spine_01": (pelvis.rotation.inversed() * bend * spine.rotation).normalized(),
        "spine_03": ((bend * spine_parent.rotation).inversed() * chest.rotation).normalized(),
        "head": peak.get_bone_pose("head", space.LOCAL).rotation,
    }

    for side in ("l", "r"):
        upper_name = "upperarm_" + side
        lower_name = "lowerarm_" + side
        upper = reference.get_bone_pose(upper_name, space.WORLD)
        lower = reference.get_bone_pose(lower_name, space.WORLD)
        hand = reference.get_bone_pose("hand_" + side, space.WORLD)
        shoulder = reference.get_bone_pose("clavicle_" + side, space.WORLD)
        joint, end = unreal.AnimGraphLibrary.two_bone_ik(
            upper.translation, lower.translation, hand.translation,
            lower.translation, hand.translation - forward * 1.5, False, 1.0, 1.0)
        upper_rotation = unreal.MathLibrary.quat_find_between_vectors(
            lower.translation - upper.translation, joint - upper.translation) * upper.rotation
        lower_rotation = unreal.MathLibrary.quat_find_between_vectors(
            hand.translation - lower.translation, end - joint) * lower.rotation
        rotations[upper_name] = (shoulder.rotation.inversed() * upper_rotation).normalized()
        rotations[lower_name] = (upper_rotation.inversed() * lower_rotation).normalized()

    tracks = {str(bone).lower(): bone for bone in animation.data_model_interface.get_bone_track_names()}
    if not rotations.keys() <= tracks.keys():
        raise RuntimeError("共用后震缺少必要的脊柱 手臂或头部骨轨")
    neutral_bones = ("hand_l", "hand_r", "ik_hand_root", "ik_hand_l", "ik_hand_r")
    for name in neutral_bones:
        for frame in (0, 1):
            original = reference.get_bone_pose(name, space.LOCAL)
            current = animation.get_anim_pose_at_frame(frame, options).get_bone_pose(name, space.LOCAL)
            if _angle(original.rotation, current.rotation) > 0.02 or _length(original.translation - current.translation) > 0.002:
                raise RuntimeError("原共用后震包含额外手部偏移 " + name)

    library = unreal.BBBBlueprintEditorLibrary
    graph = unreal.BlueprintEditorLibrary.find_graph(main, "AnimGraph")
    if graph is None:
        raise RuntimeError("主动画图缺失")
    snapshot = json.loads(library.inspect_blueprint_graph_logical_snapshot(graph))
    skeletal = _unique(snapshot["nodes"], lambda node: node.get("animNode", {}).get("properties", {}).get("Layer") == "FullBody_SkeletalControls", "骨骼控制层")
    head = _unique(snapshot["nodes"], lambda node: "CR_BBB_HeadStabilization." in node.get("animNodeProperties", {}).get("controlRigAssetReference", {}).get("blueprintRigClass", ""), "头部稳定节点")
    skeletal_node = unreal.load_object(None, skeletal["path"])
    head_node = unreal.load_object(None, head["path"])
    head_apply = _unique(list(head_node.find_output_pin("Pose").list_connected_pins()), lambda _: True, "头部稳定输出").get_owning_node()
    if head_apply.get_class().get_name() != "AnimGraphNode_ApplyAdditive":
        raise RuntimeError("头部稳定之后的共用后震节点不匹配")
    evaluator_pin = _unique(list(head_apply.find_input_pin("Additive").list_connected_pins()), lambda _: True, "共用姿势输出")
    alpha_pin = _unique(list(head_apply.find_input_pin("Alpha").list_connected_pins()), lambda _: True, "共用权重输出")
    if evaluator_pin.get_owning_node().get_class().get_name() != "AnimGraphNode_SequenceEvaluator":
        raise RuntimeError("后震序列评估器不匹配")
    pre_aim_input = skeletal_node.find_input_pin("InPose")
    pre_aim_base = _unique(list(pre_aim_input.list_connected_pins()), lambda _: True, "骨骼控制原输入")
    if pre_aim_base.get_owning_node().get_class().get_name() == "AnimGraphNode_ApplyAdditive":
        raise RuntimeError("骨骼控制之前已存在后震叠加")

    body_filters = (("spine_01", 0), ("neck_01", -1), ("hand_l", -1), ("hand_r", -1))
    head_filters = (("neck_01", 0),)

    def mask_node(filters, position):
        """ /** @param filters 骨骼分支 @param position 图表位置 @return 局部加法筛选节点 */ """
        node = library.create_native_animation_node(graph, unreal.AnimGraphNode_LayeredBoneBlend.static_class(), position)
        runtime = node.get_editor_property("node")
        branches = []
        for name, depth in filters:
            branch = unreal.BranchFilter()
            branch.set_editor_properties({"bone_name": name, "blend_depth": depth})
            branches.append(branch)
        layer = unreal.InputBlendPose()
        layer.set_editor_property("branch_filters", branches)
        runtime.set_editor_property("layer_setup", [layer])
        node.set_editor_property("node", runtime)
        return node

    body_position = skeletal_node.get_node_pos()
    head_position = head_apply.get_node_pos()
    with unreal.ScopedEditorTransaction("分配共用后震骨骼"):
        neutral = library.create_native_animation_node(graph, unreal.AnimGraphNode_IdentityPose.static_class(),
            unreal.IntPoint(head_position.x - 640, head_position.y + 360))
        body_mask = mask_node(body_filters, unreal.IntPoint(body_position.x - 610, body_position.y + 190))
        head_mask = mask_node(head_filters, unreal.IntPoint(head_position.x - 260, head_position.y + 190))
        body_apply = library.create_native_animation_node(graph, unreal.AnimGraphNode_ApplyAdditive.static_class(),
            unreal.IntPoint(body_position.x - 240, body_position.y))
        for mask in (body_mask, head_mask):
            _link(neutral.find_output_pin("Pose"), mask.find_input_pin("BasePose"))
            _link(evaluator_pin, mask.find_input_pin("BlendPoses_0"))

        pre_aim_input.break_pin_links()
        _link(pre_aim_base, body_apply.find_input_pin("Base"))
        _link(body_mask.find_output_pin("Pose"), body_apply.find_input_pin("Additive"))
        _link(alpha_pin, body_apply.find_input_pin("Alpha"))
        _link(body_apply.find_output_pin("Pose"), pre_aim_input)
        head_apply.find_input_pin("Additive").break_pin_links()
        _link(head_mask.find_output_pin("Pose"), head_apply.find_input_pin("Additive"))

        controller = animation.controller
        controller.open_bracket("写入共用躯干 双臂与头部后震", False)
        try:
            for name, rotation in rotations.items():
                value = reference.get_bone_pose(name, space.LOCAL)
                if not controller.set_bone_track_keys(tracks[name], [value.translation] * 2, [rotation] * 2, [value.scale3d] * 2, False):
                    raise RuntimeError("写入后震骨轨失败 " + name)
        finally:
            controller.close_bracket(False)

    actual = {}
    for name in (*rotations, *neutral_bones):
        original = reference.get_bone_pose(name, space.LOCAL)
        actual[name] = []
        for frame in (0, 1):
            pose = animation.get_anim_pose_at_frame(frame, options)
            value = pose.get_bone_pose(name, space.LOCAL)
            angle = _angle(original.rotation, value.rotation)
            expected = rotations.get(name, original.rotation)
            if _angle(expected, value.rotation) > 0.025 or _length(original.translation - value.translation) > 0.002:
                raise RuntimeError("后震轨道回读不一致 " + name)
            actual[name].append(angle)
        if name in rotations and max(actual[name]) < 0.025:
            raise RuntimeError("后震轨道没有有效旋转 " + name)

    unreal.BlueprintToolset.compile_blueprint(main, warnings_as_errors=True)
    if main.get_editor_property("status") != unreal.BlueprintStatus.BS_UP_TO_DATE:
        raise RuntimeError("主动画蓝图编译失败 尚未保存")
    for asset in (animation, main):
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError("后震资产保存失败 " + asset.get_path_name())
    return {"saved": True, "compiled": True, "bodyFilters": body_filters, "headFilters": head_filters,
            "angles": actual, "sequence": animation.get_path_name()}


def sample_recoil_runtime(action, seconds, file_prefix):
    """
    /**
     * 只读采集自然更新完成的角色姿势 不主动推进动画
     * @param action	start 或 status
     * @param seconds	游戏采样秒数
     * @param file_prefix	本任务临时报告前缀
     * @return 帧号 开火 时间 权重 播放器和骨骼采样
     */
    """
    state = getattr(builtins, "BBB_BACKWARD_RECOIL_RUNTIME_PROBE", None)
    if action == "status":
        if state is None:
            return {"status": "idle"}
        return {"status": state["status"], "error": state.get("error"), "path": state["path"], "samples": len(state["samples"]), "shots": sorted({item["shot"] for item in state["samples"] if item["shot"] > 0}), "reloadSamples": sum(item["reloading"] for item in state["samples"]), "activeRecoilSamples": sum(bool(item["players"]) for item in state["samples"])}
    if action != "start" or not 0 < seconds <= 30 or not file_prefix.replace("_", "").isalnum():
        raise RuntimeError("采样参数无效")
    if state is not None and state["status"] == "running":
        raise RuntimeError("已有后坐力采样运行中")
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
    pawn = unreal.GameplayStatics.get_player_pawn(world, 0)
    if world is None or pawn is None:
        raise RuntimeError("需要本地玩家 PIE")
    mesh = pawn.get_editor_property("Mesh")
    directory = os.path.join(unreal.Paths.project_saved_dir(), "temp", file_prefix)
    path = os.path.join(directory, "runtime.json")
    if os.path.exists(path):
        raise RuntimeError("采样报告已存在 禁止覆盖")
    os.makedirs(directory, exist_ok=True)
    state = {"status": "running", "path": path, "samples": [], "start": unreal.GameplayStatics.get_time_seconds(world), "lastFrame": -1}
    setattr(builtins, "BBB_BACKWARD_RECOIL_RUNTIME_PROBE", state)
    from BBBMcpCapabilities import register_activity
    register_activity("recoil:probe", lambda: state)

    def finish(error=None):
        """/** @param error 失败原因 @return 结束采样并写入报告 */"""
        state["status"] = "completed"
        if error is not None:
            state["status"] = "failed"
            state["error"] = str(error)
            unreal.log_error("[BBBRecoilRuntime] " + str(error))
        unreal.unregister_slate_post_tick_callback(state["handle"])
        with open(path, "w", encoding="utf-8") as output:
            json.dump({key: value for key, value in state.items() if key != "handle"}, output, ensure_ascii=False, indent=2)

    def tick(delta_seconds):
        """/** @param delta_seconds 编辑器回调间隔 @return 采集已完成的自然游戏帧 */"""
        try:
            if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() != world:
                raise RuntimeError("被测 PIE 已结束")
            snapshot = json.loads(unreal.BBBBlueprintEditorLibrary.probe_character_animation_runtime(pawn))
            if snapshot["status"] != "ok":
                raise RuntimeError("角色自然更新快照失败")
            if snapshot["frame"] == state["lastFrame"]:
                return
            state["lastFrame"] = snapshot["frame"]
            main = mesh.get_anim_instance()
            weapon = main.try_get_weapon_anim_instance()
            layer = None
            for item in snapshot["linkedLayers"]:
                if "LocomotionLayer_Rifle" in item["class"]:
                    layer = unreal.find_object(None, item["path"])
                    break
            players = [player for item in snapshot["linkedLayers"] for player in item["players"] if "ANI_BBB_Rifle_Recoil_Backward" in player.get("asset", "")]
            row = {"frame": snapshot["frame"], "time": snapshot["worldTime"] - state["start"], "delta": snapshot["deltaSeconds"], "shot": 0, "reloading": False, "alpha": 0.0, "recoilTime": None, "players": players, "hands": {bone: mesh.get_socket_transform(bone, unreal.RelativeTransformSpace.RTS_COMPONENT).export_text() for bone in ("hand_l", "hand_r", "spine_03")}, "montages": snapshot["mainInstance"]["montage"]}
            if isinstance(weapon, unreal.BBBRifleAnimInstance):
                row["shot"] = weapon.get_fire_sequence()
                row["reloading"] = bool(weapon.is_reloading)
            if layer is not None:
                row["alpha"] = layer.get_weapon_backward_recoil_strength()
            state["samples"].append(row)
            if row["time"] >= seconds:
                finish()
        except Exception as error:
            finish(error)

    state["handle"] = unreal.register_slate_post_tick_callback(tick)
    return {"status": "running", "path": path}


def capture_recoil_alpha_samples(source_path, animation_path, mesh_path, file_prefix):
    """
    /**
     * 在瞬态普通序列上复现加法合成 避免把差值直接播放到参考姿势
     * @param source_path	加法基准动画
     * @param animation_path	待验证的最大受力动画
     * @param mesh_path	真实骨架网格
     * @param file_prefix	本任务唯一截图前缀
     * @return 三档权重及满权重阶段截图 不创建项目资产
     */
    """
    from BBBAnimationPreviewToolset import BBBAnimationPreviewToolset
    source = unreal.load_asset(source_path)
    animation = unreal.load_asset(animation_path)
    if not file_prefix.replace("_", "").isalnum() or not isinstance(source, unreal.AnimSequence) or not isinstance(animation, unreal.AnimSequence) or source.get_skeleton() != animation.get_skeleton():
        raise RuntimeError("完整姿势截图前缀或序列无效")
    options = unreal.AnimPoseEvaluationOptions()
    options.evaluation_type = unreal.AnimDataEvalType.RAW
    options.should_retarget = False
    options.retrieve_additive_as_full_pose = True
    baseline = source.get_anim_pose_at_frame(0, options)
    tracks = [str(name) for name in animation.data_model_interface.get_bone_track_names()]
    frames = animation.data_model_interface.get_number_of_frames()
    previews = []
    for alpha in (0.0, 0.5, 1.0):
        factory = unreal.AnimSequenceFactory()
        factory.set_editor_property("target_skeleton", source.get_skeleton())
        name = file_prefix + "Alpha" + str(int(alpha * 100))
        preview = unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, "/Engine/Transient", unreal.AnimSequence, factory)
        if preview is None:
            raise RuntimeError("瞬态验证序列创建失败")
        controller = preview.controller
        controller.open_bracket("瞬态后坐力权重姿势验证", False)
        try:
            controller.set_frame_rate(unreal.FrameRate(240, 1), False)
            controller.set_number_of_frames(unreal.FrameNumber(frames), False)
            values = {bone: [] for bone in tracks}
            for frame in range(frames + 1):
                pose = animation.get_anim_pose_at_frame(frame, options)
                for bone in tracks:
                    original = baseline.get_bone_pose(bone, unreal.AnimPoseSpaces.LOCAL)
                    target = pose.get_bone_pose(bone, unreal.AnimPoseSpaces.LOCAL)
                    transform = original.copy()
                    transform.translation = original.translation + (target.translation - original.translation) * alpha
                    transform.rotation = _weighted_rotation(original.rotation, target.rotation, alpha)
                    values[bone].append(transform)
            for bone, keys in values.items():
                controller.add_bone_track(bone, False)
                if not controller.set_bone_track_keys(bone, [key.translation for key in keys], [key.rotation for key in keys], [key.scale3d for key in keys], False):
                    raise RuntimeError("瞬态姿势验证轨道生成失败")
        finally:
            controller.close_bracket(False)
        previews.append(preview)
    report = json.loads(BBBAnimationPreviewToolset.capture_animation_samples(mesh_path, [preview.get_path_name() for preview in previews], [0.10416666666666667], file_prefix))
    stage_report = json.loads(BBBAnimationPreviewToolset.capture_animation_samples(mesh_path, [previews[-1].get_path_name()], [0.0, 0.10416666666666667, 0.5], file_prefix + "_Stages"))
    return {"alphaSamples": report, "stages": stage_report, "projectAssetsCreated": False}
