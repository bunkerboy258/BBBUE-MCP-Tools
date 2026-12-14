import json
import math
from pathlib import Path

import unreal
from BBBMcpCapabilities import mcp_tool, register_activity
from toolset_registry.registration import Registration

MCP_INPUTS = {
    'render_shot': {
        'appearance_variants_json': {'type': 'array', 'maxItems': 256,
            'items': {'type': 'object', 'additionalProperties': True}},
    },
}


_render = {"status": "idle"}
_executor = None
_hide_handle = None
_take_owned = False
_take_source = None
_take_source_added = False
_take_previous_sources = []
_take_previous_rate = None
_motion_debug_handle = None
_motion_debug_previous_aim = 0
_motion_debug_error = ""
_motion_debug_actor_name = ""


@unreal.uclass()
class BBBCinematicToolset(unreal.ToolsetDefinition):
    """/** 在当前编辑器制作与渲染明确的摄影序列 */"""

    @mcp_tool
    @staticmethod
    def inspect_take_actor(sequence_path: str, binding_name: str) -> str:
        """
        /**
         * @param sequence_path	录制的演员子序列
         * @param binding_name	演员绑定名称
         * @return 生成模板的骨骼网格 显隐及绑定轨道
         */
        """
        sequence = unreal.load_asset(sequence_path)
        if not isinstance(sequence, unreal.LevelSequence):
            raise RuntimeError("需要有效演员子序列")
        bindings = sequence.get_bindings()
        templates = [binding.get_object_template() for binding in bindings if binding.get_name() == binding_name]
        if len(templates) != 1 or not isinstance(templates[0], unreal.Actor):
            raise RuntimeError("需要唯一的可生成演员绑定")
        actor = templates[0]
        components = []
        for binding in bindings:
            component = unreal.find_object(actor, binding.get_name())
            if not isinstance(component, unreal.SkeletalMeshComponent):
                continue
            mesh = component.get_editor_property("skeletal_mesh_asset")
            leader = component.get_editor_property("leader_pose_component")
            parent = component.get_attach_parent()
            components.append({"name": component.get_name(), "mesh": mesh.get_path_name() if mesh else "",
                "visible": component.get_editor_property("visible"), "hidden": component.get_editor_property("hidden_in_game"),
                "leader": leader.get_name() if leader else "", "parent": parent.get_name() if parent else "",
                "socket": str(component.get_attach_socket_name()),
                "relative_location": list(component.get_relative_transform().translation.to_tuple())})
        motion = {}
        root = next(binding for binding in bindings if binding.get_name() == binding_name)
        tracks = root.find_tracks_by_type(unreal.MovieScene3DTransformTrack)
        if tracks:
            channels = tracks[0].get_sections()[0].get_all_channels()[:3]
            keys = [channel.get_keys() for channel in channels]
            if all(keys):
                motion = {"start": [values[0].get_value() for values in keys],
                    "end": [values[-1].get_value() for values in keys]}
        return json.dumps({"actor": actor.get_class().get_path_name(), "components": components, "root_motion": motion,
            "tracks": {binding.get_name(): [track.get_class().get_name() for track in binding.get_tracks()]
                       for binding in bindings}}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def configure_motion_demo_debug(action: str, recorded_actor_sequence: str = "") -> str:
        """
        /**
         * 在当前 PIE 或 MRQ 世界临时绘制 MM 轨迹 屏幕中心射线和 BBB Aim
         * @param action	start status stop
         * @param recorded_actor_sequence	MRQ 录制角色子序列 普通 PIE 留空
         * @return 调试回调状态与最近一次错误
         */
        """
        global _motion_debug_handle, _motion_debug_previous_aim, _motion_debug_error, _motion_debug_actor_name
        if action not in ("start", "status", "stop"):
            raise ValueError("调试动作必须为 start status 或 stop")
        subsystem = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)

        def current_world():
            world = subsystem.get_game_world()
            if world is None:
                worlds = unreal.EditorLevelLibrary.get_pie_worlds(False)
                world = worlds[0] if worlds else None
            return world

        def current_pawn(world):
            if not _motion_debug_actor_name:
                return unreal.GameplayStatics.get_player_pawn(world, 0) if world else None
            actors = unreal.GameplayStatics.get_all_actors_of_class(world, unreal.BBBCharacter) if world else []
            actors = [actor for actor in actors if actor.get_name().startswith(_motion_debug_actor_name)]
            actors = [actor for actor in actors if actor.get_controller() is None]
            return actors[-1] if actors else None

        def close():
            global _motion_debug_handle, _motion_debug_previous_aim, _motion_debug_actor_name
            if _motion_debug_handle is not None:
                unreal.unregister_slate_pre_tick_callback(_motion_debug_handle)
                _motion_debug_handle = None
            world = current_world() or subsystem.get_editor_world()
            unreal.SystemLibrary.execute_console_command(world, "bbb.AimDebug " + str(_motion_debug_previous_aim))
            unreal.SystemLibrary.execute_console_command(world, "showflag.Collision 0")
            _motion_debug_actor_name = ""

        if action == "stop":
            close()
        if action == "start":
            from bisect import bisect_right
            if _motion_debug_handle is not None:
                raise RuntimeError("运动演示调试已经开启")
            world = current_world()
            source = None
            curves = []
            if recorded_actor_sequence:
                source = unreal.load_asset(recorded_actor_sequence)
                if not isinstance(source, unreal.LevelSequence):
                    raise RuntimeError("需要有效录制角色子序列")
                bindings = [binding for binding in source.get_bindings() if isinstance(binding.get_object_template(), unreal.Character)]
                if len(bindings) != 1:
                    raise RuntimeError("需要唯一的录制角色绑定")
                _motion_debug_actor_name = bindings[0].get_name()
                tracks = bindings[0].find_tracks_by_type(unreal.MovieScene3DTransformTrack)
                sections = tracks[0].get_sections() if len(tracks) == 1 else []
                if len(sections) != 1:
                    raise RuntimeError("录制角色需要唯一根变换轨道")
                for channel in sections[0].get_all_channels()[:9]:
                    points = []
                    for key in channel.get_keys():
                        time = key.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE)
                        points.append((time.frame_number.value + time.sub_frame, key.get_value()))
                    points = sorted(points)
                    if not points and channel.has_default():
                        points = [(source.get_playback_start(), channel.get_default())]
                    if not points:
                        raise RuntimeError("录制角色根变换通道为空")
                    curves.append(([point[0] for point in points], [point[1] for point in points]))
                if len(curves) != 9:
                    raise RuntimeError("录制角色需要完整九通道根变换")
            pawn = current_pawn(world)
            if not isinstance(pawn, unreal.BBBCharacter):
                _motion_debug_actor_name = ""
                raise RuntimeError("需要当前 PIE 玩家或已定位的 MRQ 回放角色")
            _motion_debug_previous_aim = unreal.SystemLibrary.get_console_variable_int_value("bbb.AimDebug")
            _motion_debug_error = ""
            unreal.SystemLibrary.execute_console_command(world, "bbb.AimDebug 1")
            unreal.SystemLibrary.execute_console_command(world, "showflag.Collision 0")

            def evaluate(curve, frame):
                times, values = curve
                index = bisect_right(times, frame)
                if index == 0:
                    return values[0]
                if index == len(times):
                    return values[-1]
                alpha = (frame - times[index - 1]) / (times[index] - times[index - 1])
                return values[index - 1] + alpha * (values[index] - values[index - 1])

            def recorded_trajectory(game):
                actors = unreal.GameplayStatics.get_all_actors_of_class(game, unreal.LevelSequenceActor)
                players = [actor for actor in actors if getattr(actor, "sequence_player", None) is not None]
                if len(players) != 1:
                    raise RuntimeError("MRQ 需要唯一序列播放器计算轨迹时钟")
                master = players[0].get_sequence()
                clock = players[0].sequence_player.get_current_time()
                rate = source.get_display_rate()
                frame = clock.time.frame_number.value * clock.rate.denominator * rate.numerator / (clock.rate.numerator * rate.denominator)
                frame += clock.time.sub_frame + source.get_playback_start() - master.get_playback_start()
                fps = rate.numerator / rate.denominator
                offsets = [-0.04 * index for index in range(10, 0, -1)] + [0.0] + [0.2 * index for index in range(1, 9)]
                samples = []
                for seconds in offsets:
                    values = [evaluate(curve, frame + seconds * fps) for curve in curves]
                    facing = unreal.Rotator(roll=values[3], pitch=values[4], yaw=values[5]).quaternion()
                    samples.append(unreal.TransformTrajectorySample(facing=facing,
                        position=unreal.Vector(values[0], values[1], values[2]), time_in_seconds=seconds))
                return unreal.TransformTrajectory(samples=samples), int(frame)

            last_sequence_frame = None

            def draw(delta):
                global _motion_debug_error
                nonlocal last_sequence_frame
                try:
                    game = current_world()
                    pawn = current_pawn(game)
                    manager = unreal.GameplayStatics.get_player_camera_manager(game, 0) if game else None
                    if not isinstance(pawn, unreal.BBBCharacter):
                        return
                    if source is not None:
                        trajectory, sequence_frame = recorded_trajectory(game)
                        if sequence_frame == last_sequence_frame:
                            return
                        last_sequence_frame = sequence_frame
                    else:
                        animation = pawn.get_editor_property("mesh").get_anim_instance()
                        trajectory = animation.get_editor_property("trajectory")
                    unreal.PoseSearchTrajectoryLibrary.draw_transform_trajectory(game, trajectory, 1.0, 2.0)
                    if manager is not None:
                        start = manager.get_camera_location()
                        forward = unreal.MathLibrary.get_forward_vector(manager.get_camera_rotation())
                    else:
                        cameras = unreal.GameplayStatics.get_all_actors_of_class(game, unreal.CineCameraActor)
                        if len(cameras) != 1:
                            return
                        start = cameras[0].get_actor_location()
                        forward = unreal.MathLibrary.get_forward_vector(cameras[0].get_actor_rotation())
                    start = start + forward * 200.0
                    end = start + forward * 10000.0
                    hit = unreal.SystemLibrary.line_trace_single(game, start, end, unreal.TraceTypeQuery.TRACE_TYPE_QUERY1,
                        True, [pawn], unreal.DrawDebugTrace.NONE, True)
                    if hit is not None:
                        fields = hit.to_tuple()
                        if len(fields) > 5:
                            end = fields[5]
                    unreal.SystemLibrary.draw_debug_line(game, start, end, unreal.LinearColor(0, 1, 1, 1), 0.0, 1.0)
                    unreal.SystemLibrary.draw_debug_sphere(game, end, 8.0, 16, unreal.LinearColor(1, 0.5, 0, 1), 0.0, 1.0)
                except Exception as error:
                    if not _motion_debug_error:
                        _motion_debug_error = str(error)
                        unreal.log_error("MotionDemoDebug: " + str(error))

            _motion_debug_handle = unreal.register_slate_pre_tick_callback(draw)
        return json.dumps({"active": _motion_debug_handle is not None, "error": _motion_debug_error,
            "actor": _motion_debug_actor_name,
            "aim_debug": unreal.SystemLibrary.get_console_variable_int_value("bbb.AimDebug")}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def snapshot_pie_appearance(component_names: list[str]) -> str:
        """
        /**
         * @param component_names	需要采样的角色骨骼组件名称
         * @return 当前玩家的实际骨骼网格 附着状态与材质参数
         */
        """
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
        pawn = unreal.GameplayStatics.get_player_pawn(world, 0) if world else None
        if pawn is None:
            raise RuntimeError("需要当前 PIE 玩家")
        components = {component.get_name(): component
                      for component in pawn.get_components_by_class(unreal.SkeletalMeshComponent)}
        if not component_names or set(component_names) - components.keys():
            raise RuntimeError("找不到明确的外观组件")
        result = {}
        for name in component_names:
            component = components[name]
            mesh = component.get_editor_property("skeletal_mesh_asset")
            parent = component.get_attach_parent()
            leader = component.get_editor_property("leader_pose_component")
            transform = component.get_relative_transform()
            materials = []
            for material in component.get_editor_property("override_materials"):
                if material is None:
                    materials.append(None)
                    continue
                if isinstance(material, unreal.MaterialInstanceDynamic):
                    base = material.get_editor_property("parent")
                    scalar = {str(value.parameter_info.name): value.parameter_value
                              for value in material.get_editor_property("scalar_parameter_values")}
                    vector = {}
                    for value in material.get_editor_property("vector_parameter_values"):
                        color = value.parameter_value
                        vector[str(value.parameter_info.name)] = [color.r, color.g, color.b, color.a]
                    materials.append({"asset": base.get_path_name(), "scalar": scalar, "vector": vector})
                else:
                    materials.append({"asset": material.get_path_name()})
            result[name] = {"mesh": mesh.get_path_name() if mesh else "", "parent": parent.get_name() if parent else "",
                "leader": leader.get_name() if leader else "", "socket": str(component.get_attach_socket_name()),
                "location": list(transform.translation.to_tuple()), "rotation": list(transform.rotation.to_tuple()),
                "scale": list(transform.scale3d.to_tuple()), "visible": component.get_editor_property("visible"),
                "hidden": component.get_editor_property("hidden_in_game"), "materials": materials}
        return json.dumps(result)

    @mcp_tool
    @staticmethod
    def record_player_take(action: str) -> str:
        """
        /**
         * 在当前 PIE 使用原生 Take Recorder 记录玩家
         * @param action\tstart status stop
         * @return 录制状态与结果序列 不修改已有录制源
         */
        """
        global _take_owned, _take_source, _take_source_added, _take_previous_sources, _take_previous_rate
        library = unreal.TakeRecorderBlueprintLibrary
        if action not in ("start", "status", "stop"):
            raise ValueError("录制动作必须为 start status 或 stop")
        if action == "start":
            if _take_owned or library.is_recording():
                raise RuntimeError("已有录制正在进行")
            world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
            if world is None or unreal.GameplayStatics.get_player_pawn(world, 0) is None:
                raise RuntimeError("需要当前 PIE 中的本地玩家")
            panel = library.open_take_recorder_panel()
            if panel is None:
                raise RuntimeError("无法打开 Take Recorder")
            sources = panel.get_sources()
            if sources is None:
                raise RuntimeError("录制面板没有来源容器")
            previous = [(item, item.get_editor_property("enabled")) for item in sources.get_sources_copy()]
            previous_rate = panel.get_frame_rate()
            players = [item for item, enabled in previous if isinstance(item, unreal.TakeRecorderPlayerSource)]
            if len(players) > 1:
                raise RuntimeError("录制面板存在多个玩家来源 无法安全选择")
            source = players[0] if players else sources.add_source(unreal.TakeRecorderPlayerSource)
            source_added = not players
            if source is None:
                raise RuntimeError("无法添加玩家录制来源")
            try:
                for item, enabled in previous:
                    item.set_editor_property("enabled", False)
                source.set_editor_property("enabled", True)
                panel.set_frame_rate(unreal.FrameRate(30, 1))
                parameters = library.get_default_parameters()
                user = parameters.get_editor_property("user")
                user.set_editor_property("auto_lock", False)
                parameters.set_editor_property("user", user)
                project = parameters.get_editor_property("project")
                project.set_editor_property("root_take_save_dir", unreal.DirectoryPath("/Game/_Project/Test/VideoTakes"))
                parameters.set_editor_property("project", project)
                recorder = library.start_recording(panel.get_level_sequence(), sources,
                    panel.get_take_meta_data(), parameters)
                if recorder is None:
                    raise RuntimeError("Take Recorder 未开始录制")
            except Exception:
                if source_added:
                    sources.remove_source(source)
                for item, enabled in previous:
                    item.set_editor_property("enabled", enabled)
                panel.set_frame_rate(previous_rate)
                raise
            _take_owned = True
            _take_source = source
            _take_source_added = source_added
            _take_previous_sources = previous
            _take_previous_rate = previous_rate
            register_activity("cinematic:take", lambda: _take_owned, blocking=True, wait=True)
        if action == "stop":
            if not _take_owned:
                raise RuntimeError("没有本会话启动的录制")
            library.stop_recording()
            _take_owned = False
            panel = library.get_take_recorder_panel()
            if panel and _take_source and _take_source_added:
                panel.get_sources().remove_source(_take_source)
            for item, enabled in _take_previous_sources:
                item.set_editor_property("enabled", enabled)
            if panel and _take_previous_rate:
                panel.set_frame_rate(_take_previous_rate)
            _take_source = None
            _take_source_added = False
            _take_previous_sources = []
            _take_previous_rate = None
        panel = library.get_take_recorder_panel()
        sequence = panel.get_last_recorded_level_sequence() if panel else None
        active = library.get_active_recorder()
        return json.dumps({"recording": library.is_recording(), "owned": _take_owned,
            "state": str(active.get_state()) if active else "idle",
            "last_sequence": sequence.get_path_name() if sequence else ""}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def create_shot(asset_path: str, location: list[float], rotation: list[float],
                    dolly_cm: float = 45.0, fov: float = 75.0, frames: int = 60, fps: int = 30, replace_existing: bool = False) -> str:
        """
        /**
         * @param asset_path	新建摄影序列
         * @param location	用户指定世界位置
         * @param rotation	Pitch Yaw Roll 朝向
         * @param dolly_cm	沿视线推进距离
         * @param fov	水平视场角
         * @param frames	输出帧数
         * @param fps	输出帧率
         * @param replace_existing	明确重建已存在的序列
         * @return 保存后序列与摄影机证据
         */
        """
        if unreal.EditorAssetLibrary.does_asset_exist(asset_path) and not replace_existing:
            raise RuntimeError("目标序列已存在 禁止静默覆盖")
        if len(location) != 3 or len(rotation) != 3 or not 10 <= fov <= 120 or not 1 <= frames <= 900 or not 1 <= fps <= 60:
            raise ValueError("摄影参数超出范围")
        if not all(math.isfinite(v) for v in location + rotation + [dolly_cm]):
            raise ValueError("摄影参数必须为有限值")
        folder, name = asset_path.rsplit("/", 1)
        seq = unreal.load_asset(asset_path) if replace_existing else None
        if seq is None:
            seq = unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, folder, unreal.LevelSequence, unreal.LevelSequenceFactoryNew())
        if not isinstance(seq, unreal.LevelSequence):
            raise RuntimeError("目标不是 LevelSequence")
        for old_binding in seq.get_bindings():
            old_binding.remove()
        for old_track in seq.get_tracks():
            seq.remove_track(old_track)
        seq.set_display_rate(unreal.FrameRate(fps, 1))
        seq.set_playback_start(0)
        seq.set_playback_end(frames)
        actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
        camera = actors.spawn_actor_from_class(unreal.CineCameraActor, unreal.Vector(*location), unreal.Rotator(pitch=rotation[0], yaw=rotation[1], roll=rotation[2]), transient=True)
        component = camera.get_cine_camera_component()
        filmback = component.get_editor_property("filmback")
        filmback.sensor_width = 36.0
        filmback.sensor_height = 20.25
        component.set_editor_property("filmback", filmback)
        component.set_editor_property("current_focal_length", 18.0 / math.tan(math.radians(fov / 2.0)))
        component.set_editor_property("current_aperture", 8.0)
        focus = component.get_editor_property("focus_settings")
        focus.focus_method = unreal.CameraFocusMethod.DISABLE
        component.set_editor_property("focus_settings", focus)
        binding = seq.add_spawnable_from_instance(camera)
        actors.destroy_actor(camera)
        direction = unreal.MathLibrary.get_forward_vector(unreal.Rotator(pitch=rotation[0], yaw=rotation[1], roll=rotation[2]))
        end = [location[0] + direction.x * dolly_cm, location[1] + direction.y * dolly_cm, location[2] + direction.z * dolly_cm]
        section = binding.add_track(unreal.MovieScene3DTransformTrack).add_section()
        section.set_range(0, frames)
        channels = section.get_all_channels()
        start_values = location + [rotation[2], rotation[0], rotation[1]] + [1.0, 1.0, 1.0]
        end_values = end + [rotation[2], rotation[0], rotation[1]] + [1.0, 1.0, 1.0]
        unreal.log("Cinematic: authoring transform keys")
        for index, channel in enumerate(channels[:9]):
            channel.add_key(unreal.FrameNumber(0), start_values[index], interpolation=unreal.MovieSceneKeyInterpolation.LINEAR)
            channel.add_key(unreal.FrameNumber(frames), end_values[index], interpolation=unreal.MovieSceneKeyInterpolation.LINEAR)
        unreal.log("Cinematic: transform keyed; creating camera cut")
        cut = seq.add_track(unreal.MovieSceneCameraCutTrack).add_section()
        cut.set_range(0, frames)
        unreal.log("Cinematic: setting camera cut binding")
        cut.set_camera_binding_id(seq.get_binding_id(binding))
        unreal.EditorAssetLibrary.save_loaded_asset(seq)
        return json.dumps({"asset": seq.get_path_name(), "start": list(location), "end": end, "rotation": list(rotation), "fov": fov, "frames": frames, "fps": fps})

    @mcp_tool
    @staticmethod
    def configure_take_camera(sequence_path: str, location: list[float], target: list[float],
                              fov: float = 48.0, follow_sequence: str = "", replace_existing: bool = False,
                              track_subject: bool = False) -> str:
        """
        /**
         * @param sequence_path\t已添加单一生成式摄影机的录制序列
         * @param location\t摄影机世界坐标
         * @param target\t摄影机朝向目标世界坐标
         * @param fov\t水平视场角
         * @param follow_sequence\t可选 跟拍角色的子序列
         * @param replace_existing\t清除同一摄影机现有变换关键帧后重新配置
         * @param track_subject\t逐帧保持跟拍角色处于原有构图中心
         * @return 相机和序列范围回读
         */
        """
        from BBBAssetWritePolicy import require_write_access
        sequence = unreal.load_asset(sequence_path)
        if not isinstance(sequence, unreal.LevelSequence):
            raise RuntimeError("需要有效录制序列")
        require_write_access(sequence)
        if len(location) != 3 or len(target) != 3 or not 10 <= fov <= 120:
            raise ValueError("摄影参数无效")
        if list(location) == list(target) or not all(math.isfinite(value) for value in list(location) + list(target)):
            raise ValueError("摄影位置和目标需要不同且有限")
        cameras = [(binding, binding.get_object_template()) for binding in sequence.get_bindings()]
        cameras = [(binding, actor) for binding, actor in cameras if isinstance(actor, unreal.CineCameraActor)]
        if len(cameras) != 1:
            raise RuntimeError("需要单一生成式摄影机")
        binding, camera = cameras[0]
        component = camera.get_cine_camera_component() or unreal.find_object(camera, "CameraComponent")
        if not isinstance(component, unreal.CineCameraComponent):
            raise RuntimeError("摄影机模板缺少电影相机组件 " + camera.get_path_name())
        tracks = binding.find_tracks_by_type(unreal.MovieScene3DTransformTrack)
        if len(tracks) > 1 or (tracks and len(tracks[0].get_sections()) > 1):
            raise RuntimeError("摄影机已有多段变换轨道")
        track = tracks[0] if tracks else binding.add_track(unreal.MovieScene3DTransformTrack)
        sections = track.get_sections()
        section = sections[0] if sections else track.add_section()
        channels = section.get_all_channels()[:9]
        if len(channels) != 9 or (not replace_existing and any(channel.get_keys() for channel in channels)):
            raise RuntimeError("需要九个空变换通道")
        if replace_existing:
            for channel in channels:
                for key in channel.get_keys():
                    channel.remove_key(key)
        start, end = sequence.get_playback_start(), sequence.get_playback_end()
        if end <= start:
            raise RuntimeError("录制序列范围为空")
        positions = []
        moving = []
        if follow_sequence:
            from bisect import bisect_right
            source = unreal.load_asset(follow_sequence)
            if not isinstance(source, unreal.LevelSequence):
                raise RuntimeError("需要有效跟拍子序列")
            actors = [entry for entry in source.get_bindings() if isinstance(entry.get_object_template(), unreal.Character)]
            tracks = actors[0].find_tracks_by_type(unreal.MovieScene3DTransformTrack) if len(actors) == 1 else []
            sections = tracks[0].get_sections() if len(tracks) == 1 else []
            if len(sections) != 1:
                raise RuntimeError("需要单一跟拍角色变换")
            curves = []
            for channel in sections[0].get_all_channels()[:3]:
                points = []
                for key in channel.get_keys():
                    time = key.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE)
                    points.append((time.frame_number.value + time.sub_frame, key.get_value()))
                if not points and not channel.has_default():
                    raise RuntimeError("跟拍角色缺少位置曲线")
                points = sorted(points) or [(source.get_playback_start(), channel.get_default())]
                curves.append(([point[0] for point in points], [point[1] for point in points]))

            def evaluate(frame, times, samples):
                index = bisect_right(times, frame)
                if index == 0:
                    return samples[0]
                if index == len(times):
                    return samples[-1]
                alpha = (frame - times[index - 1]) / (times[index] - times[index - 1])
                return samples[index - 1] + alpha * (samples[index] - samples[index - 1])

            offset = source.get_playback_start() - start
            for frame in range(start, end):
                positions.append([evaluate(frame + offset, times, samples) for times, samples in curves])
            moving = [start + index for index in range(1, len(positions))
                      if math.dist(positions[index - 1], positions[index]) >= 5.0]
        angle = unreal.MathLibrary.find_look_at_rotation(unreal.Vector(*location), unreal.Vector(*target))
        values = list(location) + [angle.roll, angle.pitch, angle.yaw] + [1.0, 1.0, 1.0]
        section.set_range(start, end)
        for channel, value in zip(channels, values):
            channel.set_default(value)
        if positions:
            for frame, position in enumerate(positions, start=start):
                frame_location = [value + current - initial for value, initial, current in zip(location, positions[0], position)]
                if track_subject:
                    frame_target = [value + current - initial for value, initial, current in zip(target, positions[0], position)]
                    frame_angle = unreal.MathLibrary.find_look_at_rotation(unreal.Vector(*frame_location), unreal.Vector(*frame_target))
                    frame_values = frame_location + [frame_angle.roll, frame_angle.pitch, frame_angle.yaw] + [1.0, 1.0, 1.0]
                    for channel, value in zip(channels, frame_values):
                        channel.add_key(unreal.FrameNumber(frame), value, interpolation=unreal.MovieSceneKeyInterpolation.LINEAR)
                    continue
                for channel, value, initial, current in zip(channels[:3], location, positions[0], position):
                    channel.add_key(unreal.FrameNumber(frame), value + current - initial, interpolation=unreal.MovieSceneKeyInterpolation.LINEAR)
        component.modify()
        filmback = component.get_editor_property("filmback")
        filmback.sensor_width = 36.0
        filmback.sensor_height = 20.25
        component.set_editor_property("filmback", filmback)
        component.set_editor_property("current_focal_length", 18.0 / math.tan(math.radians(fov / 2.0)))
        focus = component.get_editor_property("focus_settings")
        focus.focus_method = unreal.CameraFocusMethod.DISABLE
        component.set_editor_property("focus_settings", focus)
        return json.dumps({"camera": binding.get_name(), "start": start, "end": end, "location": list(location),
            "target": list(target), "fov": fov, "focus_method": str(component.get_editor_property("focus_settings").focus_method),
            "track_subject": track_subject,
            "moving_frames": [moving[0], moving[-1] + 1] if moving else [],
            "tracked_distance": math.dist(positions[0], positions[-1]) if positions else 0.0})

    @mcp_tool
    @staticmethod
    def render_shot(asset_path: str, expected_level: str, file_prefix: str,
                    width: int = 3840, height: int = 2160, temporal_samples: int = 8, warmup_frames: int = 120,
                    excluded_actor_names: list[str] = [], recorded_actor_sequence: str = "",
                    sample_frames: list[int] = [], appearance_variants_json: str = "",
                    appearance_variant_frames: list[int] = [], motion_demo_debug: bool = False,
                    fill_light: bool = False, outline_material: str = "") -> str:
        """
        /**
         * @param asset_path	已保存摄影序列
         * @param expected_level	当前拍摄地图
         * @param file_prefix	任务输出目录名称
         * @param width	输出宽度
         * @param height	输出高度
         * @param temporal_samples	原生时间采样次数
         * @param warmup_frames	渲染前实际预热帧数
         * @param excluded_actor_names	仅在渲染世界隐藏的演员名称
         * @param recorded_actor_sequence	含单个可生成角色的子序列 用于固定回放人物的录制外观
         * @param sample_frames	可选的起止显示帧 两个整数 结束帧不含
         * @param appearance_variants_json	当前角色外观快照数组 默认按显示区间均分
         * @param appearance_variant_frames	可选的各外观生效显示帧 与外观数组等长且严格递增
         * @param motion_demo_debug	在渲染世界内启用 MM 轨迹和屏幕中心射线可视化
         * @param fill_light	在渲染世界添加正面补光与背部照明
         * @param outline_material	可选 CustomStencil 外描边后处理材质 仅描边录制角色及附着装备
         * @return 原生 MRQ 任务状态
         */
        """
        global _executor, _render, _hide_handle, _motion_debug_handle
        import re
        if _render["status"] == "running" or not re.fullmatch(r"[A-Za-z0-9_-]+", file_prefix):
            raise RuntimeError("渲染仍在运行或任务目录无效")
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        if world is None or world.get_outermost().get_path_name() != expected_level:
            raise RuntimeError("当前地图与摄影目标不符")
        if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
            raise RuntimeError("请先结束 PIE 再启动 MRQ")
        if not 64 <= width <= 4096 or not 64 <= height <= 2160 or not 1 <= temporal_samples <= 16 or not 48 <= warmup_frames <= 600:
            raise ValueError("渲染规格超出范围")
        if sample_frames and (len(sample_frames) != 2 or sample_frames[1] <= sample_frames[0]):
            raise ValueError("样片需要有效的起止帧")
        variants = json.loads(appearance_variants_json) if appearance_variants_json else []
        if not isinstance(variants, list) or (variants and (not recorded_actor_sequence or not sample_frames)):
            raise ValueError("外观切换需要已录制角色与明确的显示帧范围")
        if appearance_variant_frames:
            valid = len(appearance_variant_frames) == len(variants) and appearance_variant_frames[0] == sample_frames[0]
            valid = valid and appearance_variant_frames[-1] < sample_frames[1]
            valid = valid and all(b > a for a, b in zip(appearance_variant_frames, appearance_variant_frames[1:]))
            if not valid:
                raise ValueError("外观生效帧必须从样片首帧开始严格递增且位于样片范围内")
        output = Path(unreal.Paths.project_saved_dir()).resolve() / "temp" / file_prefix
        if output.exists():
            raise RuntimeError("输出目录必须不存在")
        seq = unreal.load_asset(asset_path)
        if not isinstance(seq, unreal.LevelSequence):
            raise RuntimeError("需要有效摄影序列")
        recorded_actor = None
        recorded_binding_name = ""
        recorded_components = {}
        if recorded_actor_sequence:
            source = unreal.load_asset(recorded_actor_sequence)
            if not isinstance(source, unreal.LevelSequence):
                raise RuntimeError("需要有效演员子序列")
            bindings = source.get_bindings()
            character_bindings = [binding for binding in bindings if isinstance(binding.get_object_template(), unreal.Character)]
            if len(character_bindings) != 1:
                raise RuntimeError("需要唯一的可生成角色绑定")
            recorded_binding_name = character_bindings[0].get_name()
            recorded_actor = character_bindings[0].get_object_template()
            for binding in bindings:
                component = unreal.find_object(recorded_actor, binding.get_name())
                if isinstance(component, unreal.SkeletalMeshComponent):
                    recorded_components[component.get_name()] = component
            if not recorded_components:
                raise RuntimeError("角色子序列中没有已绑定骨骼组件")
        outline_asset = unreal.load_asset(outline_material) if outline_material else None
        if outline_material and not isinstance(outline_asset, unreal.Material):
            raise RuntimeError("需要有效角色外描边后处理材质")
        look_assets = {"": None}
        for look in variants:
            if not look or not isinstance(look, dict) or set(look) - recorded_components.keys():
                raise ValueError("外观快照包含未绑定组件")
            for component in look.values():
                paths = [component["mesh"]] + [item["asset"] for item in component["materials"] if item]
                for path in paths:
                    if path not in look_assets:
                        asset = unreal.load_asset(path)
                        if asset is None:
                            raise RuntimeError("无法加载外观资产 " + path)
                        look_assets[path] = asset
        subsystem = unreal.get_editor_subsystem(unreal.MoviePipelineQueueSubsystem)
        if subsystem.is_rendering():
            raise RuntimeError("电影渲染队列正被占用")
        queue = subsystem.get_queue()
        if queue.get_jobs():
            raise RuntimeError("队列已有用户任务 请先交接")
        job = queue.allocate_new_job(unreal.MoviePipelineExecutorJob)
        try:
            job.set_editor_property("sequence", unreal.SoftObjectPath(seq.get_path_name()))
            job.set_editor_property("map", unreal.SoftObjectPath(expected_level))
            config = job.get_configuration()
            config.find_or_add_setting_by_class(unreal.MoviePipelineDeferredPassBase)
            config.find_or_add_setting_by_class(unreal.MoviePipelineImageSequenceOutput_PNG)
            settings = config.find_or_add_setting_by_class(unreal.MoviePipelineOutputSetting)
            settings.set_editor_property("output_resolution", unreal.IntPoint(width, height))
            settings.set_editor_property("output_directory", unreal.DirectoryPath(str(output)))
            settings.set_editor_property("file_name_format", "frame_{frame_number}")
            settings.set_editor_property("zero_pad_frame_numbers", 4)
            settings.set_editor_property("use_custom_frame_rate", True)
            settings.set_editor_property("output_frame_rate", seq.get_display_rate())
            if sample_frames:
                settings.set_editor_property("use_custom_playback_range", True)
                settings.set_editor_property("custom_start_frame", sample_frames[0])
                settings.set_editor_property("custom_end_frame", sample_frames[1])
            aa = config.find_or_add_setting_by_class(unreal.MoviePipelineAntiAliasingSetting)
            aa.set_editor_property("spatial_sample_count", 1)
            aa.set_editor_property("temporal_sample_count", temporal_samples)
            aa.set_editor_property("override_anti_aliasing", True)
            aa.set_editor_property("anti_aliasing_method", unreal.AntiAliasingMethod.AAM_NONE)
            aa.set_editor_property("engine_warm_up_count", warmup_frames)
            aa.set_editor_property("render_warm_up_count", 32)
            overrides = config.find_or_add_setting_by_class(unreal.MoviePipelineGameOverrideSetting)
            overrides.set_editor_property("cinematic_quality_settings", True)
            overrides.set_editor_property("texture_streaming", unreal.MoviePipelineTextureStreamingMethod.NONE)
            overrides.set_editor_property("use_high_quality_shadows", False)
            overrides.set_editor_property("override_view_distance_scale", False)
            overrides.set_editor_property("use_lod_zero", False)
            overrides.set_editor_property("disable_hlo_ds", False)
            overrides.set_editor_property("override_grass_cull_distance_scale", False)
            overrides.set_editor_property("flush_grass_streaming", True)
            _render = {"status": "running", "directory": str(output), "asset": asset_path, "errors": []}
            excluded = set(excluded_actor_names)
            prepared = set()
            prepared_actor = None
            look_index = -1
            debug_ready = False
            outline_ready = False
            fill_actors = []

            def update_look(game):
                nonlocal look_index
                if not variants or prepared_actor is None or len(_render["errors"]):
                    return
                players = []
                for actor in unreal.GameplayStatics.get_all_actors_of_class(game, unreal.LevelSequenceActor):
                    if actor.get_sequence() != seq:
                        continue
                    player = getattr(actor, "sequence_player", None)
                    if player is None:
                        player = actor.get_editor_property("sequence_player")
                    players.append(player)
                if len(players) != 1 or players[0] is None:
                    return
                clock = players[0].get_current_time()
                rate = seq.get_display_rate()
                frame = clock.time.frame_number.value * clock.rate.denominator * rate.numerator / (clock.rate.numerator * rate.denominator)
                if appearance_variant_frames:
                    from bisect import bisect_right
                    index = bisect_right(appearance_variant_frames, frame) - 1
                    index = min(len(variants) - 1, max(0, index))
                else:
                    index = min(len(variants) - 1, max(0, int((frame - sample_frames[0]) * len(variants) / (sample_frames[1] - sample_frames[0]))))
                if index == look_index:
                    return
                components = {part.get_name(): part for part in prepared_actor.get_components_by_class(unreal.SceneComponent)}
                for name, value in variants[index].items():
                    part = components.get(name) or unreal.find_object(prepared_actor, name)
                    transform = unreal.Transform(location=unreal.Vector(*value["location"]),
                        rotation=unreal.Quat(*value["rotation"]).rotator(), scale=unreal.Vector(*value["scale"]))
                    part.set_relative_transform(transform, False, True)
                    mesh = look_assets[value["mesh"]]
                    if part.get_editor_property("skeletal_mesh_asset") != mesh:
                        part.set_skeletal_mesh_asset(mesh)
                    leader = components.get(value["leader"]) or unreal.find_object(prepared_actor, value["leader"]) if value["leader"] else None
                    part.set_leader_pose_component(leader)
                    part.set_visibility(value["visible"])
                    part.set_hidden_in_game(value["hidden"])
                    for slot in range(part.get_num_materials()):
                        material = value["materials"][slot] if slot < len(value["materials"]) else None
                        base = look_assets[material["asset"]] if material else None
                        if material and (material.get("scalar") or material.get("vector")):
                            instance = part.create_dynamic_material_instance(slot, base)
                            for parameter, number in material.get("scalar", {}).items():
                                instance.set_scalar_parameter_value(parameter, number)
                            for parameter, color in material.get("vector", {}).items():
                                instance.set_vector_parameter_value(parameter, unreal.LinearColor(*color))
                        else:
                            part.set_material(slot, base)
                look_index = index
                seen = _render.setdefault("appearance_variants", [])
                if index not in seen:
                    seen.append(index)

            def update_gameplay(delta):
                nonlocal prepared_actor, look_index
                game = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
                nonlocal debug_ready, outline_ready
                if game is None:
                    worlds = unreal.EditorLevelLibrary.get_pie_worlds(False)
                    game = worlds[0] if worlds else None
                if game is None:
                    return
                _render["game_world"] = game.get_path_name()
                if fill_light and not fill_actors:
                    center = recorded_actor.get_actor_location() if recorded_actor else unreal.Vector(0, 0, 0)
                    for offset, intensity, radius in [
                        ((0, 300, 300), 4500.0, 900.0),
                        ((-300, -200, 250), 6500.0, 700.0),
                    ]:
                        transform = unreal.Transform(location=center + unreal.Vector(*offset))
                        light = unreal.BBBBlueprintEditorLibrary.begin_transient_pie_actor(game, unreal.PointLight, transform)
                        light.point_light_component.set_intensity(intensity)
                        light.point_light_component.set_attenuation_radius(radius)
                        light.point_light_component.set_cast_shadows(False)
                        light.point_light_component.set_editor_property("source_radius", 50.0)
                        unreal.BBBBlueprintEditorLibrary.finish_transient_pie_actor(light, transform)
                        fill_actors.append(light)
                if excluded:
                    for actor in unreal.GameplayStatics.get_all_actors_of_class(game, unreal.Actor):
                        if actor.get_name() in excluded:
                            actor.destroy_actor()
                if recorded_actor is not None:
                    for actor in unreal.GameplayStatics.get_all_actors_of_class(game, unreal.Pawn):
                        if actor.get_controller() is not None:
                            actor.set_actor_hidden_in_game(True)
                            actor.set_actor_tick_enabled(False)
                if recorded_actor is None:
                    return
                # 时间采样回放可能非单调 seek 导致 spawnable 重新生成：逐个实例恢复，不可凭 prepared 提前返回
                _render["template_name"] = recorded_actor.get_name()
                _render["binding_name"] = recorded_binding_name
                actors = unreal.GameplayStatics.get_all_actors_of_class(game, unreal.Character)
                _render["actor_names"] = [actor.get_name() for actor in actors]
                unreal.log("RecordedTemplate: " + recorded_actor.get_name())
                for actor in actors:
                    unreal.log("CinematicActor: " + actor.get_name())
                    if actor.get_name() in prepared:
                        continue
                    if not actor.get_name().startswith(recorded_binding_name):
                        if "BBBC_UA" in actor.get_name():
                            unreal.log("CinematicCandidate: " + actor.get_name() + " " + actor.get_class().get_path_name())
                        continue
                    actor.set_actor_tick_enabled(False)
                    actor.set_actor_hidden_in_game(False)
                    components = {c.get_name(): c for c in actor.get_components_by_class(unreal.SceneComponent)}
                    changes = []
                    attached = {}
                    for name, template in recorded_components.items():
                        component = components.get(name) or unreal.find_object(actor, name)
                        if component is None:
                            continue
                        mesh = template.get_editor_property("skeletal_mesh_asset")
                        current = component.get_editor_property("skeletal_mesh_asset")
                        visible = template.get_editor_property("visible")
                        hidden = template.get_editor_property("hidden_in_game")
                        parent = template.get_attach_parent()
                        parent_name = parent.get_name() if parent else ""
                        parent = components.get(parent_name) or unreal.find_object(actor, parent_name) if parent_name else None
                        socket = template.get_attach_socket_name()
                        if name != "CharacterMesh0" and parent and (component.get_attach_parent() != parent or component.get_attach_socket_name() != socket):
                            keep = unreal.AttachmentRule.KEEP_RELATIVE
                            if component.attach_to_component(parent, socket, keep, keep, keep, False):
                                component.set_relative_transform(template.get_relative_transform(), False, True)
                                attached[name] = str(socket)
                        if current != mesh or component.get_editor_property("visible") != visible or component.get_editor_property("hidden_in_game") != hidden:
                            changes.append(name)
                            if current != mesh:
                                component.set_skeletal_mesh_asset(mesh)
                            component.set_visibility(visible)
                            component.set_hidden_in_game(hidden)
                        leader = template.get_editor_property("leader_pose_component")
                        leader_name = leader.get_name() if leader else ""
                        leader = components.get(leader_name) or unreal.find_object(actor, leader_name) if leader_name else None
                        if component.get_editor_property("leader_pose_component") != leader:
                            component.set_leader_pose_component(leader)
                    prepared.add(actor.get_name())
                    prepared_actor = actor
                    look_index = -1  # 新实例需重新应用当前区间外观
                    _render["recorded_actor"] = {"name": actor.get_name(), "components": len(recorded_components),
                        "restored": changes, "attachments": attached, "instances": len(prepared)}
                if outline_asset is not None and prepared_actor is not None:
                    outlined = [prepared_actor]
                    for candidate in unreal.GameplayStatics.get_all_actors_of_class(game, unreal.Actor):
                        if candidate.get_attach_parent_actor() == prepared_actor:
                            outlined.append(candidate)
                    for candidate in outlined:
                        for component in candidate.get_components_by_class(unreal.PrimitiveComponent):
                            component.set_render_custom_depth(True)
                            component.set_custom_depth_stencil_value(251)
                    if not outline_ready:
                        cameras = unreal.GameplayStatics.get_all_actors_of_class(game, unreal.CineCameraActor)
                        if len(cameras) != 1:
                            raise RuntimeError("角色外描边需要唯一电影摄影机")
                        component = cameras[0].get_cine_camera_component()
                        settings = component.get_editor_property("post_process_settings")
                        blend = unreal.WeightedBlendable(weight=1.0, object=outline_asset)
                        settings.set_editor_property("weighted_blendables", unreal.WeightedBlendables(array=[blend]))
                        component.set_editor_property("post_process_settings", settings)
                        _render["outline"] = {"material": outline_material, "stencil": 251,
                            "actors": [candidate.get_name() for candidate in outlined]}
                        outline_ready = True
                if motion_demo_debug and not debug_ready and prepared_actor is not None:
                    if _motion_debug_handle is not None:
                        BBBCinematicToolset.configure_motion_demo_debug("stop")
                    BBBCinematicToolset.configure_motion_demo_debug("start", recorded_actor_sequence)
                    debug_ready = True
                if prepared:
                    update_look(game)

            def hide_gameplay(delta):
                try:
                    update_gameplay(delta)
                except Exception as error:
                    message = "渲染世界更新失败: " + str(error)
                    if message not in _render["errors"]:
                        _render["errors"].append(message)
                    import traceback
                    unreal.log_error(traceback.format_exc())

            def finished(executor, success):
                global _hide_handle
                nonlocal debug_ready
                debug_status = {"active": _motion_debug_handle is not None, "error": _motion_debug_error,
                    "actor": _motion_debug_actor_name,
                    "aim_debug": unreal.SystemLibrary.get_console_variable_int_value("bbb.AimDebug")}
                if motion_demo_debug and (not debug_status["active"] or debug_status["error"]):
                    _render["errors"].append("运动可视化未持续运行: " + json.dumps(debug_status, ensure_ascii=False))
                if debug_ready:
                    BBBCinematicToolset.configure_motion_demo_debug("stop")
                    debug_ready = False
                if variants and len(_render.get("appearance_variants", [])) != len(variants):
                    _render["errors"].append("部分外观未在渲染期间应用")
                if recorded_actor is not None and not prepared:
                    _render["errors"].append("未定位到回放角色")
                _render["motion_debug"] = debug_status
                _render["status"] = "completed" if success and not _render["errors"] else "failed"
                _render["frames"] = len(list(output.glob("*.png")))
                if _hide_handle is not None:
                    unreal.unregister_slate_pre_tick_callback(_hide_handle)
                    _hide_handle = None
                queue.delete_job(job)

            def errored(executor, pipeline, fatal, message):
                _render["errors"].append(str(message))

            if excluded or recorded_actor is not None or motion_demo_debug:
                _hide_handle = unreal.register_slate_pre_tick_callback(hide_gameplay)
            _executor = unreal.MoviePipelinePIEExecutor()
            _executor.on_executor_finished_delegate.add_callable(finished)
            _executor.on_executor_errored_delegate.add_callable(errored)
            register_activity("cinematic:render", lambda: _render, blocking=True, wait=True)
            subsystem.render_queue_with_executor_instance(_executor)
            return json.dumps(_render)
        except Exception:
            if debug_ready:
                BBBCinematicToolset.configure_motion_demo_debug("stop")
            if _hide_handle is not None:
                unreal.unregister_slate_pre_tick_callback(_hide_handle)
                _hide_handle = None
            _render["status"] = "failed"
            queue.delete_job(job)
            import traceback
            unreal.log_error(traceback.format_exc())
            raise

    @mcp_tool
    @staticmethod
    def inspect_render() -> str:
        """/** @return 最近一次原生电影渲染的状态与输出数量 */"""
        return json.dumps(_render)

    @mcp_tool
    @staticmethod
    def create_media_ui_material(asset_path: str, texture_path: str, uv_offset: list[float], uv_scale: list[float],
                                 ink_mask: bool = False, ink_reference: float = 0.75, replace_existing: bool = False) -> str:
        """
        /**
         * @param asset_path	新建 UI 材质
         * @param texture_path	明确的原始纹理或媒体纹理
         * @param ink_mask	将纹理亮度和透明度作为墨迹覆盖度
         * @param ink_reference	线性采样中完整墨迹的亮度
         * @param uv_offset	采样区域起点
         * @param uv_scale	采样区域尺寸
         * @param replace_existing	明确重建未通过的材质
         * @return 保存与编译后的 UI 材质
         */
        """
        if not 0.01 <= ink_reference <= 1.0:
            raise ValueError("墨迹参考亮度必须在零与一之间")
        if unreal.EditorAssetLibrary.does_asset_exist(asset_path) and not replace_existing:
            raise RuntimeError("目标 UI 材质已存在")
        texture = unreal.load_asset(texture_path)
        if not isinstance(texture, unreal.Texture):
            raise RuntimeError("需要已导入纹理")
        folder, name = asset_path.rsplit("/", 1)
        material = unreal.load_asset(asset_path) if replace_existing else None
        if material is None:
            material = unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, folder, unreal.Material, unreal.MaterialFactoryNew())
        if not isinstance(material, unreal.Material):
            raise RuntimeError("目标不是材质")
        unreal.MaterialEditingLibrary.delete_all_material_expressions(material)
        material.set_editor_property("material_domain", unreal.MaterialDomain.MD_UI)
        material.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT if ink_mask else unreal.BlendMode.BLEND_OPAQUE)
        library = unreal.MaterialEditingLibrary
        sample = library.create_material_expression(material, unreal.MaterialExpressionTextureSampleParameter2D, -350, 0)
        sample.set_editor_property("texture", texture)
        sample.set_editor_property("parameter_name", "ImageTexture" if ink_mask else "VideoTexture")
        sample.set_editor_property("sampler_type", unreal.MaterialSamplerType.SAMPLERTYPE_COLOR)
        connections = []
        if ink_mask:
            coordinates = library.create_material_expression(material, unreal.MaterialExpressionTextureCoordinate, -1000, 0)
            scale = library.create_material_expression(material, unreal.MaterialExpressionConstant2Vector, -1000, 140)
            scale.set_editor_property("r", uv_scale[0])
            scale.set_editor_property("g", uv_scale[1])
            offset = library.create_material_expression(material, unreal.MaterialExpressionConstant2Vector, -800, 220)
            offset.set_editor_property("r", uv_offset[0])
            offset.set_editor_property("g", uv_offset[1])
            multiply = library.create_material_expression(material, unreal.MaterialExpressionMultiply, -800, 0)
            add = library.create_material_expression(material, unreal.MaterialExpressionAdd, -600, 0)
            connections.append(library.connect_material_expressions(coordinates, "", multiply, "A"))
            connections.append(library.connect_material_expressions(scale, "", multiply, "B"))
            connections.append(library.connect_material_expressions(multiply, "", add, "A"))
            connections.append(library.connect_material_expressions(offset, "", add, "B"))
            connections.append(library.connect_material_expressions(add, "", sample, "UVs"))
            white = library.create_material_expression(material, unreal.MaterialExpressionConstant3Vector, -350, 500)
            white.set_editor_property("constant", unreal.LinearColor(1.0, 1.0, 1.0, 1.0))
            coefficients = library.create_material_expression(material, unreal.MaterialExpressionConstant3Vector, -350, 300)
            coefficients.set_editor_property("constant", unreal.LinearColor(0.2126, 0.7152, 0.0722, 1.0))
            luminance = library.create_material_expression(material, unreal.MaterialExpressionDotProduct, -100, 100)
            divide = library.create_material_expression(material, unreal.MaterialExpressionDivide, 100, 100)
            divide.set_editor_property("const_b", ink_reference)
            saturate = library.create_material_expression(material, unreal.MaterialExpressionSaturate, 300, 100)
            coverage = library.create_material_expression(material, unreal.MaterialExpressionMultiply, 500, 100)
            connections.append(library.connect_material_expressions(sample, "RGB", luminance, "A"))
            connections.append(library.connect_material_expressions(coefficients, "", luminance, "B"))
            connections.append(library.connect_material_expressions(luminance, "", divide, "A"))
            connections.append(library.connect_material_expressions(divide, "", saturate, ""))
            connections.append(library.connect_material_expressions(saturate, "", coverage, "A"))
            connections.append(library.connect_material_expressions(sample, "A", coverage, "B"))
            connections.append(library.connect_material_property(white, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR))
            connections.append(library.connect_material_property(coverage, "", unreal.MaterialProperty.MP_OPACITY))
        if not ink_mask:
            connections.append(library.connect_material_property(sample, "RGB", unreal.MaterialProperty.MP_EMISSIVE_COLOR))
        if not all(connections):
            raise RuntimeError("UI 材质存在未连接的图节点 禁止保存")
        library.recompile_material(material)
        unreal.EditorAssetLibrary.save_loaded_asset(material)
        return json.dumps({"asset": material.get_path_name(), "domain": "UI", "ink_mask": ink_mask})


_registration = Registration([BBBCinematicToolset])
