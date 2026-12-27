import base64
import datetime
import json
import math
import os
import re
import shutil
import struct
from pathlib import Path

import unreal

from BBBMcpCapabilities import mcp_tool
from BBBSoundAssetAudit import inspect_sounds, export_waves
from toolset_registry.registration import Registration


_pie_audio_capture = None
_pie_scheduled_actor_call = None
_pie_view_camera = None
_temporary_test_level = None




MCP_INPUTS = {
    'create_metasound_preset': {
        'object_array_inputs_json': {'type': 'object', 'additionalProperties': {'type': 'array', 'items': {'type': 'string'}}},
        'float_inputs_json': {'type': 'object', 'additionalProperties': {'type': 'number'}},
    },
    'process_animation_fingers': {'profile_json': {'type': 'object', 'additionalProperties': True}},
    'sample_skeletal_mesh_surface': {'local_rotations_json': {'type': 'object', 'additionalProperties': {'type': 'array', 'items': {'type': 'number'}, 'minItems': 4, 'maxItems': 4}}},
    'configure_niagara_particle_stage': {'stage_json': {'type': 'object', 'properties': {'stage': {'type': 'string', 'enum': ['spawn', 'update']}, 'name': {'type': 'string'}, 'code': {'type': 'string'}, 'inputs': {'type': 'array', 'items': {'type': 'object', 'properties': {'name': {'type': 'string'}, 'type': {'type': 'string', 'enum': ['float', 'int', 'bool', 'position', 'vec2', 'vec3', 'color', 'quat']}}, 'required': ['name', 'type'], 'additionalProperties': False}}, 'outputs': {'type': 'array', 'minItems': 1, 'items': {'type': 'object', 'properties': {'name': {'type': 'string'}, 'type': {'type': 'string', 'enum': ['float', 'int', 'bool', 'position', 'vec2', 'vec3', 'color', 'quat']}}, 'required': ['name', 'type'], 'additionalProperties': False}}, 'render': {'type': 'object', 'properties': {'kind': {'type': 'string', 'enum': ['none', 'sprite', 'mesh']}, 'material': {'type': 'string'}, 'mesh': {'type': 'string'}, 'aligned': {'type': 'boolean'}}, 'required': ['kind'], 'additionalProperties': False}, 'modules': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 8}, 'parameters': {'type': 'array', 'items': {'type': 'object', 'properties': {'name': {'type': 'string'}, 'type': {'type': 'string', 'enum': ['float', 'int', 'bool', 'position', 'vec2', 'vec3', 'color', 'quat']}, 'value': {'type': 'string'}}, 'required': ['name', 'type', 'value'], 'additionalProperties': False}}}, 'required': ['stage', 'name', 'code', 'inputs', 'outputs'], 'additionalProperties': False}},
    'configure_asset_properties': {'properties_json': {'type': 'object', 'additionalProperties': True}},
    'configure_niagara_burst_layer': {'layer_json': {'type': 'object', 'properties': {'name': {'type': 'string'}, 'material': {'type': 'string'}, 'count': {'type': 'integer', 'minimum': 1, 'maximum': 256}, 'lifetime': {'type': 'number', 'minimum': 0.01, 'maximum': 5}, 'speed': {'type': 'number', 'minimum': 0, 'maximum': 5000}, 'drag': {'type': 'number', 'minimum': 0, 'maximum': 100}, 'gravity': {'type': 'number', 'minimum': 0, 'maximum': 2000}, 'growth': {'type': 'number', 'minimum': 0, 'maximum': 10}, 'size': {'type': 'array', 'items': {'type': 'number', 'minimum': 0.1, 'maximum': 1000}, 'minItems': 2, 'maxItems': 2}, 'color': {'type': 'array', 'items': {'type': 'number', 'minimum': 0, 'maximum': 100}, 'minItems': 4, 'maxItems': 4}, 'aligned': {'type': 'boolean'}}, 'required': ['name', 'material', 'count', 'lifetime', 'speed', 'drag', 'gravity', 'growth', 'size', 'color', 'aligned'], 'additionalProperties': False}},
    'configure_niagara_parameters': {'changes_json': {'type': 'array', 'items': {'type': 'object', 'properties': {'store': {'type': 'string'}, 'name': {'type': 'string'}, 'value': {'type': 'string'}}, 'required': ['store', 'name', 'value'], 'additionalProperties': False}, 'minItems': 1}},
    'configure_data_asset': {'properties_json': {'type': 'object', 'additionalProperties': True}},
    'repair_blueprint_function_references': {'replacements_json': {'$ref': '#/$defs/StringMap'}},
    'migrate_actor_blueprint': {'defaults_json': {'$ref': '#/$defs/Properties'}},
    'replace_animation_float_curve': {
        'keys_json': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {'time': {'type': 'number'}, 'value': {'type': 'number'}},
                'required': ['time', 'value'],
                'additionalProperties': False,
            },
            'minItems': 2,
        },
    },
    'set_instanced_struct_array': {
        'instances_json': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {'class': {'type': 'string'}, 'properties': {'$ref': '#/$defs/Properties'}},
                'required': ['class'],
                'additionalProperties': False,
            },
            'minItems': 0,
        },
    },
    'create_asset_with_factory': {'factory_properties_json': {'$ref': '#/$defs/Properties'}},
    'spawn_pie_niagara_instances': {'positions_json': {'type': 'array', 'items': {'type': 'array', 'items': {'type': 'number'}, 'minItems': 3, 'maxItems': 3}, 'minItems': 1, 'maxItems': 16}},
    'import_files_from_directory': {'extensions_json': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1}},
    'import_skeletal_animation_set': {'source_files_json': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1}},
    'import_animation_library_batch': {'requests_json': {'type': 'array', 'minItems': 1, 'maxItems': 16, 'items': {'type': 'object', 'properties': {'source_file': {'type': 'string'}, 'asset_path': {'type': 'string'}, 'skeleton_path': {'type': 'string'}, 'mesh_path': {'type': 'string'}, 'import_pitch': {'type': 'number'}, 'import_yaw': {'type': 'number'}, 'import_roll': {'type': 'number'}, 'sample_rate': {'type': 'integer', 'minimum': 1, 'maximum': 240}}, 'required': ['source_file', 'asset_path', 'skeleton_path', 'mesh_path'], 'additionalProperties': False}}},
    'audit_animation_library_batch': {'pairs_json': {'type': 'array', 'minItems': 1, 'maxItems': 16, 'items': {'type': 'object', 'properties': {'source': {'type': 'string'}, 'target': {'type': 'string'}}, 'required': ['source', 'target'], 'additionalProperties': False}}},
    'render_asset_thumbnails': {
        'requests_json': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'source': {'type': 'string'},
                    'destination': {'type': 'string'},
                    'silhouette_destination': {'type': 'string'},
                    'source_png': {'type': 'string'},
                    'silhouette_occupancy': {'type': 'number', 'minimum': 0.65, 'maximum': 0.94},
                    'diagnostic_only': {'type': 'boolean'},
                    'scalar_parameters': {'type': 'object', 'additionalProperties': {'type': 'number'}},
                    'material_overrides': {'$ref': '#/$defs/StringMap'},
                    'scene_options': {
                        'type': 'object',
                        'properties': {
                            'custom_primitive_data': {'type': 'object', 'additionalProperties': {'type': 'number'}},
                            'secondary_skeletal_meshes': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 6},
                            'animation': {'type': 'string'},
                            'animation_time': {'type': 'number', 'minimum': 0},
                            'lod': {'type': 'integer', 'minimum': 0, 'maximum': 7},
                            'focus_center': {'$ref': '#/$defs/Vector3'},
                            'focus_extent': {'$ref': '#/$defs/Vector3'},
                            'cast_shadows': {'type': 'boolean'},
                            'ambient_occlusion': {'type': 'boolean'},
                            'studio_level': {'type': 'string'},
                        },
                        'additionalProperties': False,
                    },
                    'yaw': {'type': 'number'},
                    'excluded_material_slots': {'type': 'string'},
                    'output_directory': {'type': 'string'},
                    'orthographic': {'type': 'boolean'},
                    'pack_sides': {'type': 'boolean'},
                },
                'required': ['source', 'destination'],
                'additionalProperties': False,
            },
            'minItems': 1,
            'maxItems': 100,
        },
    },
    'add_animation_notify_events': {
        'events_json': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'class_path': {'type': 'string'},
                    'time': {'type': 'number'},
                    'duration': {'type': 'number'},
                    'properties': {'$ref': '#/$defs/Properties'},
                },
                'required': ['class_path', 'time'],
                'additionalProperties': False,
            },
            'minItems': 1,
        },
    },
    'replace_animation_notify_track': {
        'events_json': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'class_path': {'type': 'string'},
                    'time': {'type': 'number'},
                    'duration': {'type': 'number'},
                    'properties': {'$ref': '#/$defs/Properties'},
                },
                'required': ['class_path', 'time'],
                'additionalProperties': False,
            },
            'minItems': 0,
        },
    },
    'spawn_configured_pie_actor': {'properties_json': {'$ref': '#/$defs/Properties'}},
    'invoke_pie_actor_function': {'arguments_json': {'type': 'array', 'items': {}, 'minItems': 0}},
    'set_asset_transform_property': {'transform_json': {'$ref': '#/$defs/TransformEuler'}},
    'set_blueprint_class_defaults': {'values_json': {'$ref': '#/$defs/Properties'}},
    'set_struct_array_object': {'properties_json': {'$ref': '#/$defs/Properties'}},
    'invoke_pie_object_function': {'arguments_json': {'type': 'array', 'items': {}, 'minItems': 0}},
    'schedule_pie_actor_function': {
        'arguments_json': {'type': 'array', 'items': {}, 'minItems': 0},
    },
    'create_static_mesh_points_graph': {
        'points_json': {
            'anyOf': [
                {'type': 'array', 'items': {'$ref': '#/$defs/TransformEuler'}, 'minItems': 1, 'maxItems': 12000},
                {
                    'type': 'object',
                    'properties': {'file': {'type': 'string'}, 'group': {'type': 'string'}},
                    'required': ['file', 'group'],
                    'additionalProperties': False,
                },
            ],
        },
    },
    'spawn_static_mesh_batch': {
        'items_json': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'name': {'type': 'string'},
                    'mesh': {'type': 'string'},
                    'material': {'type': 'string'},
                    'location': {'$ref': '#/$defs/Vector3'},
                    'rotation': {'$ref': '#/$defs/Vector3'},
                    'scale': {'$ref': '#/$defs/Vector3'},
                    'folder': {'type': 'string'},
                    'collision': {'type': 'boolean'},
                },
                'required': ['name', 'mesh', 'location', 'rotation', 'scale'],
                'additionalProperties': False,
            },
            'minItems': 1,
            'maxItems': 400,
        },
    },
    'import_font_faces': {
        'requests_json': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {'source': {'type': 'string'}, 'destination': {'type': 'string'}},
                'required': ['source', 'destination'],
                'additionalProperties': False,
            },
            'minItems': 1,
        },
    },
    'rebind_asset_import_sources': {
        'requests_json': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {'source': {'type': 'string'}, 'asset': {'type': 'string'}},
                'required': ['source', 'asset'],
                'additionalProperties': False,
            },
            'minItems': 1,
            'maxItems': 100,
        },
    },
}



def _serialize_value(value):
    if value is None:
        return None

    if isinstance(value, (bool, int, float, str)):
        return value

    if isinstance(value, unreal.Object):
        return value.get_path_name()

    if isinstance(value, unreal.Guid):
        return value.to_string()

    if isinstance(value, (list, tuple, unreal.Array, unreal.Set, unreal.FixedArray)):
        return [_serialize_value(item) for item in value]

    if isinstance(value, (dict, unreal.Map)):
        return {
            str(key): _serialize_value(item)
            for key, item in value.items()
        }

    if hasattr(value, "to_tuple"):
        return _serialize_value(value.to_tuple())

    return str(value)


def _read_asset_property_path(value, path):
    """/** @param value\t当前属性对象 @param path\t点分隔的属性路径 @return\t保留数组顺序的只读属性结果 */"""
    if not path:
        return _serialize_value(value)

    if isinstance(value, (list, tuple, unreal.Array, unreal.Set, unreal.FixedArray)):
        return [_read_asset_property_path(item, path) for item in value]

    name, _, remainder = path.partition(".")
    child = value.get_editor_property(name)
    return _read_asset_property_path(child, remainder)


def _function_argument(value):
    """/** @param value	JSON 位置参数 @return	保留普通参数并解析显式 Guid 标记 */"""
    if isinstance(value, dict) and set(value) == {"$guid"}:
        guid, success = unreal.GuidLibrary.parse_string_to_guid(value["$guid"])
        if not success:
            raise RuntimeError("Guid 格式无效")
        return guid
    if isinstance(value, dict) and set(value) == {"$vector"}:
        components = value["$vector"]
        if not isinstance(components, list) or len(components) != 3 or any(not math.isfinite(item) for item in components):
            raise RuntimeError("Vector 标记要求三个有限数值")
        return unreal.Vector(*components)
    if isinstance(value, dict) and set(value) == {"$rotator"}:
        components = value["$rotator"]
        if not isinstance(components, list) or len(components) != 3 or any(not math.isfinite(item) for item in components):
            raise RuntimeError("Rotator 标记要求 Pitch Yaw Roll 三个有限数值")
        return unreal.Rotator(pitch=components[0], yaw=components[1], roll=components[2])
    if isinstance(value, dict) and set(value) == {"$object"}:
        target = unreal.find_object(None, value["$object"]) or unreal.load_asset(value["$object"])
        if target is None:
            raise RuntimeError("Object 标记引用不存在")
        return target
    if isinstance(value, dict) and set(value) == {"$enum"}:
        names = value["$enum"]
        if (not isinstance(names, list) or len(names) != 2
                or any(not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name) for name in names)):
            raise RuntimeError("Enum 标记要求明确的引擎枚举类型与成员名")
        enum_type = getattr(unreal, names[0], None)
        member = getattr(enum_type, names[1], None)
        if member is None or not isinstance(member, unreal.EnumBase):
            raise RuntimeError("Enum 标记不能解析为引擎枚举成员")
        return member
    return value


def _load_blueprint_default_object(asset_path):
    blueprint = unreal.EditorAssetLibrary.load_asset(asset_path)
    if not isinstance(blueprint, (unreal.Blueprint, unreal.AnimBlueprint)):
        raise RuntimeError("目标不是蓝图资产: {}".format(asset_path))

    generated_class = blueprint.generated_class()
    if generated_class is None:
        raise RuntimeError("蓝图尚未生成有效类: {}".format(asset_path))

    default_object = unreal.get_default_object(generated_class)
    if default_object is None:
        raise RuntimeError("无法读取蓝图类默认对象: {}".format(asset_path))

    return blueprint, generated_class, default_object


def _apply_editor_property(target, property_name, requested_value):
    current_value = target.get_editor_property(property_name)

    if isinstance(requested_value, dict) and 'enumType' in requested_value and isinstance(current_value, unreal.EnumBase):
        enum_type = type(current_value)
        if enum_type.__name__ != requested_value['enumType']:
            raise RuntimeError('目标字段枚举类型不匹配: ' + property_name)
        target.set_editor_property(property_name, getattr(enum_type, requested_value['value']))
        return

    if isinstance(requested_value, list) or (isinstance(requested_value, dict) and any(
        name in requested_value for name in ('structType', 'enumType', 'classPath', 'mapValues', 'mapEntries'))):
        target.set_editor_property(property_name, _materialize_property_value(requested_value))
        return

    if isinstance(requested_value, dict) and "refPath" in requested_value:
        reference_path = requested_value["refPath"]
        loaded_object = unreal.load_asset(reference_path) if reference_path else None
        if reference_path and loaded_object is None:
            raise RuntimeError("引用资产不存在: {}".format(reference_path))
        target.set_editor_property(property_name, loaded_object)
        return

    if isinstance(requested_value, dict):
        if current_value is None or not hasattr(current_value, "set_editor_property"):
            raise RuntimeError("属性不支持结构化更新: {}".format(property_name))

        for child_name, child_value in requested_value.items():
            _apply_editor_property(current_value, str(child_name), child_value)

        if not isinstance(current_value, unreal.Object):
            target.set_editor_property(property_name, current_value)
        return

    if isinstance(current_value, unreal.Object) and isinstance(requested_value, str):
        loaded_object = unreal.load_asset(requested_value) if requested_value else None
        if requested_value and loaded_object is None:
            raise RuntimeError("引用资产不存在: {}".format(requested_value))
        target.set_editor_property(property_name, loaded_object)
        return

    target.set_editor_property(property_name, requested_value)


def _materialize_property_value(value):
    """/** @param value\t结构 数组 枚举或引用描述 @return\t可直接写入编辑器属性的值 */"""
    if isinstance(value, list):
        return [_materialize_property_value(item) for item in value]

    if not isinstance(value, dict):
        return value

    if 'refPath' in value:
        path = value['refPath']
        result = unreal.load_asset(path) if path else None
        if path and result is None:
            raise RuntimeError('引用资产不存在: ' + path)
        return result

    if 'classPath' in value:
        path = value['classPath']
        result = unreal.load_class(None, path) if path else None
        if path and result is None:
            raise RuntimeError('引用类不存在: ' + path)
        return result

    if 'enumType' in value:
        return getattr(getattr(unreal, value['enumType']), value['value'])

    if 'mapValues' in value:
        return {key: _materialize_property_value(item) for key, item in value['mapValues'].items()}

    if 'mapEntries' in value:
        entries = value['mapEntries']
        if not isinstance(entries, list) or any(not isinstance(item, dict) or set(item) != {'key', 'value'} for item in entries):
            raise RuntimeError('映射条目必须逐项包含 key 与 value')
        result = {_materialize_property_value(item['key']): _materialize_property_value(item['value']) for item in entries}
        if len(result) != len(entries):
            raise RuntimeError('映射条目存在重复键')
        return result

    if 'structType' in value:
        result = getattr(unreal, value['structType'])()
        if 'structText' in value:
            if not isinstance(value['structText'], str):
                raise RuntimeError('结构体文本必须是字符串')
            result.import_text(value['structText'])
        for name, child in value.get('properties', {}).items():
            _apply_editor_property(result, name, child)
        return result

    return {key: _materialize_property_value(item) for key, item in value.items()}


def _float_curve_key_details(animation, curve_name):
    """/** @param animation 动画序列 @param curve_name 浮点曲线名称 @return 原始关键帧的插值与切线 */"""
    model = animation.data_model_interface
    field = "CurveData"
    if model.get_class().get_name() == "AnimationSequencerDataModel":
        field = "LegacyCurveData"
    curves = model.get_editor_property(field).get_editor_property("FloatCurves")
    import re
    matches = [curve for curve in curves
               if re.search(r'(?:^|[,(])CurveName="?([^",)]+)', curve.export_text()).group(1).casefold()
               == curve_name.casefold()]
    if len(matches) != 1:
        raise RuntimeError("动画浮点曲线必须唯一: " + curve_name)
    exported = matches[0].export_text()
    fields = ("time", "value", "interp_mode", "tangent_mode", "arrive_tangent", "leave_tangent")
    result = []
    key_array = re.search(r'\bKeys=\(((?:\([^()]*\),?)+)\)', exported)
    if not key_array:
        raise RuntimeError("动画曲线缺少原始关键帧: " + exported)
    for text in re.findall(r'\(([^()]*)\)', key_array.group(1)):
        values = dict(Time="0", Value="0", InterpMode="RCIM_Linear", TangentMode="RCTM_Auto",
                      ArriveTangent="0", LeaveTangent="0")
        values.update(item.split("=", 1) for item in text.split(",") if item)
        result.append({name: (values["".join(part.title() for part in name.split("_"))]
                       if name.endswith("mode") else float(values["".join(part.title() for part in name.split("_"))]))
                       for name in fields})
    if not result:
        raise RuntimeError("动画曲线原始关键帧导出为空")
    return result


def _set_flat_cubic_curve(animation, curve_name, keys):
    """/** @param animation 动画序列 @param curve_name 浮点曲线名称 @param keys 时间值数组 @return 写入真实三次曲线并校验水平切线 */"""
    identifier = unreal.AnimationCurveIdentifier()
    identifier.set_curve_identifier(curve_name, unreal.RawCurveTrackTypes.RCT_FLOAT)
    rich_keys = []
    for value in keys:
        key = unreal.RichCurveKey()
        key.set_editor_property("time", value["time"])
        key.set_editor_property("value", value["value"])
        key.set_editor_property("interp_mode", unreal.RichCurveInterpMode.RCIM_CUBIC)
        key.set_editor_property("tangent_mode", unreal.RichCurveTangentMode.RCTM_USER)
        rich_keys.append(key)
    if not animation.controller.set_curve_keys(identifier, rich_keys, False):
        raise RuntimeError("三次动画曲线写入失败")
    details = _float_curve_key_details(animation, curve_name)
    if len(details) != len(keys) or any(
            "rcim_cubic" not in str(key["interp_mode"]).casefold()
            or "rctm_user" not in str(key["tangent_mode"]).casefold()
            or abs(key["arrive_tangent"]) > 1e-6 or abs(key["leave_tangent"]) > 1e-6
            for key in details):
        raise RuntimeError("三次曲线插值或水平切线回读不一致")


@unreal.uclass()
class BBBGenericEditorToolset(unreal.ToolsetDefinition):
    @mcp_tool
    @staticmethod
    def create_metasound_preset(asset_path: str, reference_path: str, object_array_inputs_json: str,
                               float_inputs_json: str) -> str:
        """
        /**
         * @param asset_path	新预设路径
         * @param reference_path	来源 MetaSound Source
         * @param object_array_inputs_json	对象数组输入
         * @param float_inputs_json	浮点输入
         * @return 原生创建与保存回读
         */
        """
        import importlib
        import BBBAudioAssetAuthoring
        return json.dumps(importlib.reload(BBBAudioAssetAuthoring).create_preset(
            asset_path, reference_path, json.loads(object_array_inputs_json), json.loads(float_inputs_json)), ensure_ascii=False)

    """提供不绑定具体领域的官方 UE 编辑器工具"""

    @mcp_tool
    @staticmethod
    def process_animation_fingers(asset_paths: list[str], profile_json: str, action: str = 'inspect') -> str:
        """/** @param asset_paths 明确人物动画数组 @param profile_json 骨架关节校准与例外配置 @param action calibrate inspect repair @return 异常区间与原生保存回读 */"""
        import importlib
        import BBBFingerAnimationTools
        if action not in ('calibrate', 'inspect', 'repair'):
            raise ValueError('FINGER_ACTION_INVALID')
        return importlib.reload(BBBFingerAnimationTools).run(asset_paths, profile_json, action)

    @mcp_tool
    @staticmethod
    def inspect_animation_curve_data(asset_paths: list[str], bone_names: list[str]) -> str:
        """/** @param asset_paths 动画路径 @param bone_names 来源比对骨骼 @return 帧率 原始曲线与局部骨轨道摘要 */"""
        import importlib
        import BBBAnimationCurveTools
        return importlib.reload(BBBAnimationCurveTools).inspect(asset_paths, bone_names)

    @mcp_tool
    @staticmethod
    def rename_animation_curve(asset_paths: list[str], old_name: str, new_name: str, dry_run: bool = True) -> str:
        """/** @param asset_paths 自有动画与动画蓝图 @param old_name 原名 @param new_name 新名 @param dry_run 只检查 @return 引用数量与保存证据 */"""
        import importlib
        import BBBAnimationCurveTools
        return importlib.reload(BBBAnimationCurveTools).rename(asset_paths, old_name, new_name, dry_run)

    @mcp_tool
    @staticmethod
    def copy_animation_float_curves(source_path: str, target_paths: list[str], dry_run: bool = True, source_content_directory: str = '') -> str:
        """/** @param source_path 曲线基准 @param target_paths 同源同长目标 @param dry_run 只检查 @return 完整曲线复制回读与保存证据 */"""
        import importlib
        import BBBAnimationCurveTools
        return importlib.reload(BBBAnimationCurveTools).copy(source_path, target_paths, dry_run, source_content_directory)

    @mcp_tool
    @staticmethod
    def configure_animation_montage_selector(blueprint_path: str, function_name: str, montage_path: str) -> str:
        """
        /**
         * 配置动画层只读选择函数的固定蒙太奇返回值并编译保存
         * @param blueprint_path\t目标动画层
         * @param function_name\t父类无参纯函数名称
         * @param montage_path\t同骨架的动作蒙太奇
         * @return 配置后的资产与函数名称
         */
        """
        from BBBAssetWritePolicy import require_asset_write

        blueprint = unreal.load_asset(blueprint_path)
        montage = unreal.load_asset(montage_path)
        if not isinstance(blueprint, unreal.AnimBlueprint) or not isinstance(montage, unreal.AnimMontage):
            raise RuntimeError("需要动画蓝图与动作蒙太奇")
        require_asset_write([blueprint])
        if not unreal.BBBAnimationGraphEditorLibrary.configure_animation_montage_selector(blueprint, function_name, montage):
            raise RuntimeError("选择函数配置失败 不保存")
        unreal.BlueprintEditorLibrary.compile_blueprint(blueprint)
        if blueprint.get_editor_property("status") != unreal.BlueprintStatus.BS_UP_TO_DATE:
            raise RuntimeError("选择函数编译包含错误或警告 不保存")
        if not unreal.EditorAssetLibrary.save_loaded_asset(blueprint, False):
            raise RuntimeError("选择函数保存失败")
        return json.dumps({"saved": blueprint.get_path_name(), "function": function_name,
                           "montage": montage.get_path_name()}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def inspect_pie_character_runtime(player_index: int = 0, actor_path: str = "") -> str:
        """
        /**
         * 只读当前 PIE 玩家的动画与真实物品状态
         * @param player_index 本地玩家索引
         * @return 角色动画和实际物品只读快照
         */
        """
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
        pawn = unreal.GameplayStatics.get_player_pawn(world, player_index) if world else None
        if actor_path:
            pawn = unreal.find_object(None, actor_path)
            if not isinstance(pawn, unreal.BBBCharacter) or pawn.get_world() not in unreal.EditorLevelLibrary.get_pie_worlds(False):
                raise RuntimeError('目标必须是当前 PIE 世界中已存在的角色')
        if pawn is None or player_index < 0:
            raise RuntimeError('当前 PIE 玩家不存在')
        return unreal.BBBBlueprintEditorLibrary.probe_character_animation_runtime(pawn)

    @mcp_tool
    @staticmethod
    def configure_data_asset(asset_path: str, properties_json: str) -> str:
        """
        /**
         * 配置并保存明确的数据资产 支持结构数组和类型引用
         * @param asset_path\t目标数据资产
         * @param properties_json\t属性描述 structType enumType classPath refPath mapValues 提供明确类型
         * @return 保存路径与已配置属性名
         */
        """
        from BBBAssetWritePolicy import require_write_access
        asset = unreal.load_asset(asset_path)
        if not isinstance(asset, unreal.DataAsset):
            raise RuntimeError('目标不是数据资产')
        require_write_access(asset)
        properties = json.loads(properties_json)
        with unreal.ScopedEditorTransaction('配置数据资产'):
            asset.modify()
            for name, value in properties.items():
                _apply_editor_property(asset, name, value)
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError('数据资产保存失败')
        return json.dumps({'asset': asset_path, 'properties': list(properties), 'saved': True}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def configure_asset_properties(asset_path: str, properties_json: str) -> str:
        """/** @param asset_path 自有资产路径 @param properties_json 编辑器属性和值 @return 保存与属性回读 */"""
        import importlib
        import BBBAssetPropertyEditing
        return importlib.reload(BBBAssetPropertyEditing).configure(asset_path, properties_json,
            _apply_editor_property, _materialize_property_value, _serialize_value)

    @mcp_tool
    @staticmethod
    def refresh_montage_links(asset_path: str) -> str:
        """/** @param asset_path 自有蒙太奇路径 @return 按当前片段刷新区段和通知链接的保存结果 不改变时刻 */"""
        from BBBAssetWritePolicy import require_write_access
        asset = unreal.load_asset(asset_path)
        if not asset_path.startswith('/Game/_Project/') or not isinstance(asset, unreal.AnimMontage):
            raise RuntimeError('目标必须为自有蒙太奇')
        require_write_access(asset)
        if not unreal.BBBAssetRepairEditorLibrary.refresh_montage_links(asset):
            raise RuntimeError('蒙太奇链接刷新失败')
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError('蒙太奇保存失败')
        return json.dumps({'asset': asset.get_path_name(), 'saved': True}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def repair_blueprint_function_references(asset_path: str, replacements_json: str) -> str:
        """
        /**
         * 修复明确蓝图的函数名称引用 并编译保存
         * @param asset_path\t目标蓝图
         * @param replacements_json\t旧名称到新名称的映射
         * @return 修复数量与保存结果
         */
        """
        from BBBAssetWritePolicy import require_write_access
        asset = unreal.load_asset(asset_path)
        if not isinstance(asset, unreal.Blueprint):
            raise RuntimeError('目标不是蓝图')
        require_write_access(asset)
        changed = unreal.BBBBlueprintEditorLibrary.replace_blueprint_function_references(asset, replacements_json)
        if changed < 0:
            raise RuntimeError('函数引用替换失败')
        unreal.BlueprintEditorLibrary.compile_blueprint(asset)
        if asset.get_editor_property('status') == unreal.BlueprintStatus.BS_ERROR:
            raise RuntimeError('蓝图编译失败 禁止保存')
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError('蓝图保存失败')
        return json.dumps({'asset': asset_path, 'changed': changed, 'saved': True})

    @mcp_tool
    @staticmethod
    def configure_boolean_pose_overlay(blueprint_path: str, animation_path: str, layer_name: str,
                                       getter_name: str, root_bone: str, blend_duration: float = 0.12,
                                       sequence_property: str = "") -> str:
        """
        /**
         * 在基础层按安全布尔事实平滑混合上半身单次动画
         * @param blueprint_path\t实际编译动画图的基础层
         * @param animation_path\t同骨架序列
         * @param layer_name\t一个输入姿势的层函数
         * @param getter_name\t线程安全事实函数
         * @param root_bone\t混合起始骨骼
         * @param blend_duration\t渐入渐出秒数
         * @param sequence_property\t已有序列配置变量 可由派生层覆盖 空值使用指定固定序列
         * @return 编译和保存结果
         */
        """
        from BBBAssetWritePolicy import require_write_access
        blueprint = unreal.load_asset(blueprint_path)
        animation = unreal.load_asset(animation_path)
        if not isinstance(blueprint, unreal.AnimBlueprint) or not isinstance(animation, unreal.AnimSequence):
            raise RuntimeError('动画层或序列类型无效')
        require_write_access(blueprint)
        if not unreal.BBBBlueprintEditorLibrary.configure_boolean_pose_overlay(
                blueprint, layer_name, animation, getter_name, root_bone, blend_duration, sequence_property):
            raise RuntimeError('布尔姿势混合构图失败')
        unreal.BlueprintEditorLibrary.compile_blueprint(blueprint)
        if blueprint.get_editor_property('status') == unreal.BlueprintStatus.BS_ERROR:
            raise RuntimeError('动画层编译失败 禁止保存')
        if not unreal.EditorAssetLibrary.save_loaded_asset(blueprint, False):
            raise RuntimeError('动画层保存失败')
        return json.dumps({'asset': blueprint_path, 'layer': layer_name, 'saved': True})

    @mcp_tool
    @staticmethod
    def capture_niagara_asset(system_path: str, age_seconds: float, camera_offset: list[float], file_name: str) -> str:
        """
        /**
         * 拍摄明确年龄和观察方向的瞬态 Niagara 特效
         * @param system_path\t\t特效资产路径
         * @param age_seconds\t\t模拟年龄秒
         * @param camera_offset\t相机偏移厘米
         * @param file_name\t\t任务目录与 PNG 名称
         * @return 图像路径 不保存资产或关卡
         */
        """
        import importlib
        import BBBDisplayAssetCaptureTools
        if getattr(BBBDisplayAssetCaptureTools, "_capture_handle", None) is not None:
            raise RuntimeError("特效拍摄仍在运行 请先读取状态")
        return BBBDisplayAssetCaptureTools.capture_niagara_asset(system_path, age_seconds, camera_offset, file_name)

    @mcp_tool
    @staticmethod
    def get_niagara_capture_status() -> str:
        """/** @return 最近一次特效拍摄的真实状态 不创建或重置预览 */"""
        import BBBDisplayAssetCaptureTools
        return BBBDisplayAssetCaptureTools.get_niagara_capture_status()

    @mcp_tool
    @staticmethod
    def record_pie_player_view(file_prefix: str, duration_seconds: float = 5.0, fps: int = 24, width: int = 960, height: int = 540) -> str:
        """
        /**
         * @param file_prefix\t不存在的任务目录
         * @param duration_seconds\t连续世界录制秒数
         * @param fps\t目标采样帧率
         * @param width\t输出宽度
         * @param height\t输出高度
         * @return 录制状态
         */
        """
        from BBBDisplayAssetCaptureTools import record_pie_player_view
        return record_pie_player_view(file_prefix, duration_seconds, fps, width, height)

    @mcp_tool
    @staticmethod
    def get_pie_view_recording_status() -> str:
        """/** @return 最近的连续玩家视角录制状态 */"""
        from BBBDisplayAssetCaptureTools import get_pie_view_recording_status
        return get_pie_view_recording_status()

    @mcp_tool
    @staticmethod
    def create_primitive_texture_blend_material(source_path: str, material_path: str, texture_parameter: str,
                                               alternate_parameter: str, primitive_index: int = 0) -> str:
        """
        /**
         * 基于原材质创建图元纹理混合 保留原后处理链 不修改来源
         * @param source_path		源主材质包
         * @param material_path	不存在的项目主材质包
         * @param texture_parameter	原颜色纹理参数
         * @param alternate_parameter	新轻度纹理参数
         * @param primitive_index	图元数据索引 零为轻度 一为原纹理
         * @return 已保存主材质和新增纹理采样数
         */
        """
        from BBBAssetWritePolicy import require_asset_write
        if not material_path.startswith("/Game/_Project/") or not texture_parameter or not alternate_parameter or texture_parameter == alternate_parameter or not 0 <= primitive_index < 32:
            raise RuntimeError("图元纹理混合目标 参数或索引无效")
        if unreal.EditorAssetLibrary.does_asset_exist(material_path):
            raise RuntimeError("拒绝覆盖既有材质")
        require_asset_write([], destinations=[material_path])
        source = unreal.load_asset(source_path)
        if not isinstance(source, unreal.Material):
            raise RuntimeError("源必须是主材质")
        editing = unreal.MaterialEditingLibrary
        expressions = list(editing.get_material_expressions(source))
        textures = [value for value in expressions if isinstance(value, unreal.MaterialExpressionTextureSampleParameter2D)
                    and str(value.get_editor_property("parameter_name")) == texture_parameter]
        if len(textures) != 1:
            raise RuntimeError("原颜色纹理参数必须唯一")
        for value in expressions:
            if isinstance(value, (unreal.MaterialExpressionScalarParameter, unreal.MaterialExpressionVectorParameter)) and value.get_editor_property("use_custom_primitive_data"):
                start = int(value.get_editor_property("primitive_data_index"))
                width = 4 if isinstance(value, unreal.MaterialExpressionVectorParameter) else 1
                if start <= primitive_index < start + width:
                    raise RuntimeError("图元索引已有占用")
        source_texture = textures[0]
        consumers = []
        for value in expressions:
            for name, input_node in zip(editing.get_material_expression_input_names(value), editing.get_inputs_for_material_expression(source, value)):
                if input_node == source_texture:
                    consumers.append((value.get_name(), str(name)))
        if not consumers:
            raise RuntimeError("颜色纹理没有表达式消费者")
        material = unreal.EditorAssetLibrary.duplicate_asset(source_path, material_path)
        if not isinstance(material, unreal.Material):
            raise RuntimeError("主材质创建失败")
        nodes = {value.get_name(): value for value in editing.get_material_expressions(material)}
        original = nodes[source_texture.get_name()]
        alternate = editing.create_material_expression(material, unreal.MaterialExpressionTextureSampleParameter2D, -1600, 300)
        alternate.set_editor_property("parameter_name", alternate_parameter)
        alternate.set_editor_property("texture", original.get_editor_property("texture"))
        alternate.set_editor_property("sampler_type", original.get_editor_property("sampler_type"))
        alternate.set_editor_property("sampler_source", original.get_editor_property("sampler_source"))
        alpha = editing.create_material_expression(material, unreal.MaterialExpressionScalarParameter, -1600, 600)
        alpha.set_editor_property("parameter_name", "PrimitiveTextureBlend")
        alpha.set_editor_property("default_value", 1.0)
        alpha.set_editor_property("use_custom_primitive_data", True)
        alpha.set_editor_property("primitive_data_index", primitive_index)
        blend = editing.create_material_expression(material, unreal.MaterialExpressionLinearInterpolate, -1300, 300)
        for output, pin in [(alternate, "A"), (original, "B"), (alpha, "Alpha")]:
            if not editing.connect_material_expressions(output, "", blend, pin):
                raise RuntimeError("图元纹理混合连接失败 不保存")
        for name, pin in consumers:
            if not editing.connect_material_expressions(blend, "", nodes[name], pin):
                raise RuntimeError("颜色后处理链重连失败 不保存")
        editing.layout_material_expressions(material)
        editing.recompile_material(material)
        if not unreal.EditorAssetLibrary.save_loaded_asset(material, False):
            raise RuntimeError("图元纹理混合材质保存失败")
        return json.dumps({"material": material_path, "source": source_path, "primitiveIndex": primitive_index,
                           "alternateParameter": alternate_parameter, "additionalTextureSamples": 1, "saved": True})

    @mcp_tool
    @staticmethod
    def migrate_actor_blueprint(source_path: str, destination_path: str, parent_class_path: str,
                                defaults_json: str, level_paths: list[str], dry_run: bool = True) -> str:
        """
        /**
         * 在明确关卡范围迁移演员蓝图父类和身份 清理旧跳转
         * @param source_path\t原蓝图包路径
         * @param destination_path\t不存在的新蓝图包路径
         * @param parent_class_path\t已编译目标演员类
         * @param defaults_json\t明确默认值 对象引用使用 refPath
         * @param level_paths\t全部引用关卡 不支持分区关卡
         * @param dry_run\t默认只预检
         * @return 保存关卡与旧路径清理结果
         */
        """
        from BBBBlueprintMigration import migrate_blueprint
        return migrate_blueprint(source_path, destination_path, parent_class_path, defaults_json, level_paths, dry_run)

    @mcp_tool
    @staticmethod
    def configure_pie_session(net_mode: str = "standalone", players: int = 1) -> str:
        """
        /**
         * 配置下一次主编辑器进程内 PIE 的临时网络模式
         * @param net_mode\tstandalone 单机或 listen 监听主机
         * @param players\t包含房主的玩家数量 一至八
         * @return 实际网络模式与进程内选项 仅修改当前编辑器内存
         */
        """
        if unreal.EditorLevelLibrary.get_pie_worlds(False):
            raise RuntimeError("请先结束当前 PIE")
        modes = {"standalone": "PIE_Standalone", "listen": "PIE_ListenServer"}
        if net_mode not in modes or not isinstance(players, int) or isinstance(players, bool) or not 1 <= players <= 8:
            raise RuntimeError("PIE 模式或玩家数量无效")
        if net_mode == "standalone" and players != 1:
            raise RuntimeError("单机模式使用一名玩家")
        settings = unreal.get_default_object(unreal.load_class(None, "/Script/UnrealEd.LevelEditorPlaySettings"))
        properties = {"PlayNetMode": modes[net_mode], "PlayNumberOfClients": players,
                      "RunUnderOneProcess": True, "bLaunchSeparateServer": False}
        previous = unreal.ToolsetLibrary.get_object_properties(settings, list(properties))
        try:
            if not unreal.ToolsetLibrary.set_object_properties(settings, json.dumps(properties)):
                raise RuntimeError("PIE 临时设置失败")
            actual = json.loads(unreal.ToolsetLibrary.get_object_properties(settings, list(properties)))
            if actual != properties:
                raise RuntimeError("PIE 临时设置回读不一致")
        except Exception:
            unreal.ToolsetLibrary.set_object_properties(settings, previous)
            raise
        return json.dumps({"settings": actual, "persisted": False})

    @mcp_tool
    @staticmethod
    def request_pie_late_join() -> str:
        """
        /**
         * 请求现有监听主机 PIE 增加一个迟加入客机
         * @return 请求结果 不启动其它编辑器 不修改持久配置
         */
        """
        return unreal.BBBPIEInputEditorLibrary.request_pie_late_join()

    @mcp_tool
    @staticmethod
    def configure_sound_cue(asset_path: str, wave_paths: list[str], fade_distances: list[float], attenuation_path: str) -> str:
        """
        /**
         * 原生创建或更新单波形及距离淡化 Sound Cue 并保存回读
         * @param asset_path\t目标 Sound Cue 资产包
         * @param wave_paths\t按输入顺序提供的波形资产路径
         * @param fade_distances\t逐层淡入起止及淡出起止距离 单层提供空数组 单位厘米
         * @param attenuation_path\t衰减资产路径
         * @return 已保存 Cue 的图表引用和距离参数
         */
        """
        from BBBSoundCueAuthoring import configure_sound_cue

        return json.dumps(configure_sound_cue(asset_path, wave_paths, fade_distances, attenuation_path), ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def inspect_sound_assets(asset_paths: list[str]) -> str:
        """
        /**
         * 只读检查 SoundWave 与 SoundCue 的属性和节点引用
         * @param asset_paths\t声音资产路径 每批最多 256 项
         * @return JSON 属性 节点 依赖及不可读取项
         */
        """
        return inspect_sounds(asset_paths)

    @mcp_tool
    @staticmethod
    def export_sound_waves(asset_paths: list[str], output_directory: str) -> str:
        """
        /**
         * 使用原生 WAV 导出器生成审计副本 不修改声音资产
         * @param asset_paths\tSoundWave 资产路径 每批最多 256 项
         * @param output_directory\tSaved/temp 内的导出目录 禁止覆盖
         * @return JSON 导出文件清单
         */
        """
        return export_waves(asset_paths, output_directory)

    @mcp_tool
    @staticmethod
    def export_textures_png(asset_paths: list[str], export_name: str) -> str:
        """
        /**
         * 将明确纹理列表交付为原始尺寸 PNG 不修改源资产
         * @param asset_paths\tTexture2D 包路径 每批最多 256 项
         * @param export_name\tSaved/Exports 下的新目录名称 禁止覆盖
         * @return\tJSON 导出目录 数量和清单路径
         */
        """
        from BBBTextureExport import export_textures

        return export_textures(asset_paths, export_name)

    @mcp_tool
    @staticmethod
    def start_pie_audio_recording(file_prefix: str) -> str:
        """
        /**
         * 录制当前 PIE 的混音输出 不使用麦克风
         * @param file_prefix\tSaved/temp 下的任务目录名和文件名 使用单个斜杠分隔
         * @return JSON 输出路径 开始请求不证明已有有效采样
         */
        """
        global _pie_audio_capture
        from BBBSoundAssetAudit import _directory

        if _pie_audio_capture is not None:
            raise RuntimeError("已有 PIE 录音未结束")
        if not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_-]+", file_prefix):
            raise RuntimeError("录音前缀必须为任务目录名和文件名")
        if "-nosound" in unreal.SystemLibrary.get_command_line().lower():
            raise RuntimeError("宿主禁用了声音 不能请求混音录制")
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
        if world is None:
            raise RuntimeError("录音需要当前 PIE 世界")
        folder, name = file_prefix.split("/")
        saved = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir())
        directory = _directory(os.path.join(saved, "temp", folder))
        filename = directory / (name + ".wav")
        if filename.exists():
            raise RuntimeError("禁止覆盖录音文件")
        directory.mkdir(parents=True, exist_ok=True)
        unreal.AudioMixerLibrary.start_recording_output(world, 30.0)
        _pie_audio_capture = {"world": world, "directory": str(directory), "name": name, "file": str(filename)}
        from BBBMcpCapabilities import register_activity
        register_activity("audio:recording", lambda: _pie_audio_capture is not None, wait=False)
        return json.dumps({"file": str(filename), "recording_requested": True})

    @mcp_tool
    @staticmethod
    def finish_pie_audio_recording() -> str:
        """
        /**
         * 结束当前 PIE 混音录制并请求原生 WAV 导出
         * @return JSON 输出路径 调用者须等待异步落盘并检查有效音频
         */
        """
        global _pie_audio_capture
        if _pie_audio_capture is None:
            raise RuntimeError("没有活动的 PIE 录音")
        record = _pie_audio_capture
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
        if world != record["world"]:
            _pie_audio_capture = None
            raise RuntimeError("PIE 世界已经变化 录音失效")
        unreal.AudioMixerLibrary.stop_recording_output(world, unreal.AudioRecordingExportType.WAV_FILE, record["name"], record["directory"])
        _pie_audio_capture = None
        import time
        import wave
        from BBBMcpCapabilities import register_activity
        requested_at = time.monotonic()
        def export_status():
            filename = Path(record["file"])
            try:
                with filename.open("rb") as handle:
                    header = handle.read(12)
                if len(header) == 12 and header[:4] == b"RIFF" and header[8:] == b"WAVE" and filename.stat().st_size >= int.from_bytes(header[4:8], "little") + 8:
                    with wave.open(str(filename), "rb") as audio:
                        if audio.getnframes() > 0:
                            return {"status": "completed"}
            except (OSError, EOFError, wave.Error):
                pass
            return {"status": "running" if time.monotonic() - requested_at < 60 else "unknown"}
        register_activity("audio:export:" + record["file"], export_status, blocking=False)
        return json.dumps({"file": record["file"], "export_requested": True})

    @mcp_tool
    @staticmethod
    def inspect_control_rig_graphs(asset_path: str) -> str:
        """只读导出 Control Rig 模型与本地函数的节点引脚和连线"""
        asset = unreal.EditorAssetLibrary.load_asset(asset_path)
        if not isinstance(asset, unreal.ControlRigBlueprint):
            raise RuntimeError("资产不是 Control Rig 蓝图")

        models = list(asset.get_all_models())
        library = asset.get_local_function_library()
        if library is not None:
            models.append(library)

        visited = set()
        graphs = []
        while models:
            model = models.pop(0)
            path = model.get_path_name()
            if path in visited:
                continue

            visited.add(path)
            graph = {
                "name": model.get_name(),
                "path": path,
                "class": model.get_class().get_name(),
                "nodes": [],
                "links": [],
            }
            for node in model.get_nodes():
                node_data = {
                    "name": node.get_name(),
                    "path": node.get_node_path(),
                    "class": node.get_class().get_name(),
                    "title": node.get_node_title(),
                    "pins": [],
                }
                pins = list(node.get_pins())
                while pins:
                    pin = pins.pop(0)
                    pins.extend(pin.get_sub_pins())
                    node_data["pins"].append({
                        "name": pin.get_name(),
                        "path": pin.get_pin_path(),
                        "direction": str(pin.get_direction()),
                        "cpp_type": pin.get_cpp_type(),
                        "default_value": pin.get_default_value(),
                        "linked_sources": [
                            source.get_pin_path()
                            for source in pin.get_linked_source_pins(False)
                        ],
                        "linked_targets": [
                            target.get_pin_path()
                            for target in pin.get_linked_target_pins(False)
                        ],
                    })

                graph["nodes"].append(node_data)

            for link in model.get_links():
                source_pin = link.get_source_pin()
                target_pin = link.get_target_pin()
                if source_pin is None or target_pin is None:
                    raise RuntimeError("Control Rig 连线存在缺失引脚 {}".format(path))

                graph["links"].append({
                    "source": source_pin.get_pin_path(),
                    "target": target_pin.get_pin_path(),
                })

            graphs.append(graph)
            for node in model.get_nodes():
                if isinstance(node, unreal.RigVMCollapseNode):
                    models.append(node.get_contained_graph())

        if not graphs:
            raise RuntimeError("Control Rig 模型为空")

        return json.dumps({"asset": asset.get_path_name(), "graphs": graphs}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def probe_pie_character_ground_contacts() -> str:
        """
        /**
         * 只读采样本地角色脚部地面命中和运行中的贴地绑定变量
         * @return 脚骨世界位置 地面接触点 高度差与绑定补偿
         */
        """
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
        if world is None:
            raise RuntimeError("PIE 尚未运行")

        pawn = unreal.GameplayStatics.get_player_pawn(world, 0)
        if not isinstance(pawn, unreal.Character):
            raise RuntimeError("本地玩家不是角色")

        mesh = pawn.get_editor_property("mesh")
        bones = {}
        contacts = {}
        for bone_name in ("pelvis", "ik_foot_l", "ik_foot_r", "foot_l", "foot_r", "ball_l", "ball_r"):
            if mesh.get_bone_index(bone_name) < 0:
                raise RuntimeError("角色缺少验收骨骼 {}".format(bone_name))

            location = mesh.get_socket_location(bone_name)
            bones[bone_name] = [location.x, location.y, location.z]
            if bone_name not in ("ball_l", "ball_r"):
                continue

            start = location + unreal.Vector(0.0, 0.0, 50.0)
            end = location - unreal.Vector(0.0, 0.0, 100.0)
            hit = unreal.SystemLibrary.line_trace_single(
                world, start, end, unreal.TraceTypeQuery.TRACE_TYPE_QUERY1,
                True, [pawn], unreal.DrawDebugTrace.NONE, True)
            contact = {"hit": hit is not None}
            if hit is not None:
                fields = hit.to_tuple()
                if len(fields) != 18:
                    raise RuntimeError("UE 地面命中结构字段数量异常 {}".format(len(fields)))

                point = fields[5]
                normal = fields[7]
                contact["point"] = [point.x, point.y, point.z]
                contact["normal"] = [normal.x, normal.y, normal.z]
                contact["ballHeightAboveGround"] = location.z - point.z

            contacts[bone_name] = contact

        rigs = []
        for rig in unreal.ObjectIterator(unreal.ControlRig):
            if pawn.get_path_name() not in rig.get_path_name():
                continue

            if "CR_BBB_MannequinFootPlant_C" not in rig.get_class().get_name():
                continue

            variables = {}
            for name in (
                "DidLeftFootTraceHit", "DidRightFootTraceHit",
                "TargetLeftFootOffsetZ", "TargetRightFootOffsetZ",
                "CurrentLeftFootOffsetZ", "CurrentRightFootOffsetZ",
                "CurrentPelvisOffsetZ", "CurrentLeftFootHitNormal", "CurrentRightFootHitNormal"):
                variables[name] = rig.get_variable_as_string(name)

            rigs.append({"path": rig.get_path_name(), "variables": variables})

        if len(rigs) != 1:
            raise RuntimeError("运行中的脚部绑定数量异常 {}".format(len(rigs)))

        result = {
            "worldTime": unreal.GameplayStatics.get_time_seconds(world),
            "pawn": pawn.get_path_name(),
            "traceChannel": "Visibility",
            "bones": bones,
            "contacts": contacts,
            "rigs": rigs,
        }
        return json.dumps(result, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def inspect_animation_float_curves(asset_paths: list[str], curve_names: list[str]) -> str:
        """只读返回动画浮点曲线的原始时间与值 缺少曲线时明确标记"""
        results = []
        for asset_path in asset_paths:
            asset = unreal.EditorAssetLibrary.load_asset(asset_path)
            if not isinstance(asset, unreal.AnimSequence):
                raise RuntimeError("资产不是动画序列 {}".format(asset_path))

            available = {
                str(name).casefold(): str(name)
                for name in unreal.AnimationLibrary.get_animation_curve_names(asset, unreal.RawCurveTrackTypes.RCT_FLOAT)
            }
            curves = {}
            for curve_name in curve_names:
                stored_curve_name = available.get(curve_name.casefold())
                if stored_curve_name is None:
                    curves[curve_name] = {"exists": False}
                    continue

                times, values = unreal.AnimationLibrary.get_float_keys(asset, stored_curve_name)
                curves[curve_name] = {"exists": True, "times": list(times), "values": list(values),
                                      "keys": _float_curve_key_details(asset, stored_curve_name)}

            results.append({"asset": asset.get_path_name(), "curves": curves})

        return json.dumps(results, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def replace_animation_float_curve(asset_path: str, curve_name: str, keys_json: str, dry_run: bool = True,
        interpolation: str = "linear") -> str:
        """
        /**
         * 校验并原位替换动画浮点曲线
         * @param asset_path		动画序列路径
         * @param curve_name		曲线名称
         * @param keys_json		关键帧数组
         * @param dry_run		仅预检开关
         * @param interpolation	linear 保持默认插值 cubic_flat 使用三次贝塞尔等价曲线和水平切线
         * @return			审计结果与备份路径
         */
        """
        from BBBAssetWritePolicy import require_write_access

        def fail(message: str) -> None:
            unreal.log_error("[BBB][LeftHandIKCurve] " + message)
            raise RuntimeError(message)

        if not asset_path.startswith("/Game/"):
            fail("动画路径必须位于 Game 内容目录")

        if not curve_name.strip():
            fail("曲线名称不能为空")

        if interpolation not in {"linear", "cubic_flat"}:
            fail("插值必须为 linear 或 cubic_flat")

        try:
            keys = json.loads(keys_json)
        except Exception as error:
            fail("关键帧 JSON 无效: {}".format(error))

        if not isinstance(keys, list) or len(keys) < 2:
            fail("关键帧必须是至少包含两项的数组")

        animation = unreal.EditorAssetLibrary.load_asset(asset_path)
        if not isinstance(animation, unreal.AnimSequence):
            fail("目标必须是 AnimSequence: {}".format(asset_path))

        game_world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
        if game_world is not None:
            fail("PIE 期间禁止修改动画曲线")

        animation_length = float(animation.get_play_length())
        if not math.isfinite(animation_length) or animation_length <= 0.0:
            fail("动画时长无效: {}".format(asset_path))

        validated_keys = []
        for item in keys:
            if not isinstance(item, dict) or "time" not in item or "value" not in item:
                fail("每个关键帧必须包含 time 与 value")

            try:
                time_seconds = float(item["time"])
                value = float(item["value"])
            except (TypeError, ValueError):
                fail("关键帧时间与数值必须是数字")

            if not math.isfinite(time_seconds) or not math.isfinite(value):
                fail("关键帧包含非有限数值")
            if time_seconds < 0.0 or time_seconds > animation_length + 0.00001:
                fail("关键帧时间超出动画范围: {}".format(time_seconds))

            validated_keys.append({"time": time_seconds, "value": value})

        validated_keys.sort(key=lambda item: item["time"])
        for index in range(1, len(validated_keys)):
            if abs(validated_keys[index]["time"] - validated_keys[index - 1]["time"]) <= 0.000001:
                fail("关键帧时间不能重复")

        library = unreal.AnimationLibrary
        float_curve_type = unreal.RawCurveTrackTypes.RCT_FLOAT
        available_curves = {
            str(name).casefold(): str(name)
            for name in library.get_animation_curve_names(animation, float_curve_type)
        }
        stored_curve_name = available_curves.get(curve_name.casefold())
        original_keys = []
        if stored_curve_name is not None:
            original_times, original_values = library.get_float_keys(animation, stored_curve_name)
            original_keys = [
                {"time": float(time_seconds), "value": float(value)}
                for time_seconds, value in zip(original_times, original_values)
            ]

        is_dirty = any(package.get_path_name() == asset_path.split(".", 1)[0]
            for package in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages())
        if is_dirty:
            fail("目标动画已有未保存修改: {}".format(asset_path))

        package_path = animation.get_path_name().split(".", 1)[0]
        relative_package_path = package_path[len("/Game/"):].replace("/", os.sep)
        source_asset_path = os.path.join(unreal.Paths.project_content_dir(), relative_package_path + ".uasset")
        if not os.path.isfile(source_asset_path):
            fail("目标动画文件不存在: {}".format(source_asset_path))
        can_edit = os.access(source_asset_path, os.W_OK)
        if dry_run:
            return json.dumps(
                {
                    "asset": asset_path,
                    "curveName": curve_name,
                    "storedCurveName": stored_curve_name,
                    "animationLength": animation_length,
                    "originalKeys": original_keys,
                    "requestedKeys": validated_keys,
                    "canEdit": can_edit,
                    "dryRun": True,
                },
                ensure_ascii=False,
            )

        require_write_access(animation)
        if not can_edit:
            fail("目标动画文件不可写: {}".format(source_asset_path))

        curve_name_to_write = stored_curve_name or curve_name
        with unreal.ScopedEditorTransaction("替换动画浮点曲线"):
            animation.modify()
            if stored_curve_name is not None:
                library.remove_curve(animation, stored_curve_name, False)
            library.add_curve(animation, curve_name_to_write, float_curve_type, False)
            for key in validated_keys:
                library.add_float_curve_key(animation, curve_name_to_write, key["time"], key["value"])

            if interpolation == "cubic_flat":
                _set_flat_cubic_curve(animation, curve_name_to_write, validated_keys)

        written_times, written_values = library.get_float_keys(animation, curve_name_to_write)
        written_keys = [
            {"time": float(time_seconds), "value": float(value)}
            for time_seconds, value in zip(written_times, written_values)
        ]
        if len(written_keys) != len(validated_keys):
            fail("曲线关键帧写入数量不匹配: {}".format(asset_path))

        for written, expected in zip(written_keys, validated_keys):
            if abs(written["time"] - expected["time"]) > 0.0001 or abs(written["value"] - expected["value"]) > 0.0001:
                fail("曲线关键帧写入校验失败: {}".format(asset_path))

        if not unreal.EditorAssetLibrary.save_loaded_asset(animation, False):
            fail("动画曲线保存失败: {}".format(asset_path))

        saved_times, saved_values = library.get_float_keys(animation, curve_name_to_write)
        saved_keys = [
            {"time": float(time_seconds), "value": float(value)}
            for time_seconds, value in zip(saved_times, saved_values)
        ]
        if len(saved_keys) != len(validated_keys):
            fail("保存后曲线关键帧数量不匹配: {}".format(asset_path))

        for saved, expected in zip(saved_keys, validated_keys):
            if abs(saved["time"] - expected["time"]) > 0.0001 or abs(saved["value"] - expected["value"]) > 0.0001:
                fail("保存后曲线关键帧校验失败: {}".format(asset_path))

        unreal.log("[BBB][LeftHandIKCurve] 已更新 {} 的 {} 曲线".format(asset_path, curve_name_to_write))
        return json.dumps(
            {
                "asset": asset_path,
                "curveName": curve_name_to_write,
                "keys": saved_keys,
                "interpolation": interpolation,
                "keyDetails": _float_curve_key_details(animation, curve_name_to_write),
                "saved": True,
                "dryRun": False,
            },
            ensure_ascii=False,
        )

    @mcp_tool
    @staticmethod
    def set_instanced_struct_array(asset_path: str, struct_property: str, array_property: str, instances_json: str) -> str:
        """为资产结构体内的实例化对象数组创建真实子对象并保存"""
        from BBBAssetWritePolicy import require_write_access

        asset = unreal.load_asset(asset_path)
        if asset is None:
            raise RuntimeError("资产不存在")
        require_write_access(asset)
        descriptions = json.loads(instances_json)
        if not isinstance(descriptions, list):
            raise RuntimeError("实例配置必须为数组")

        structure = asset.get_editor_property(struct_property)
        objects = []
        for description in descriptions:
            object_class = unreal.load_class(None, description["class"])
            if object_class is None:
                raise RuntimeError("子对象类不存在")
            instance = unreal.new_object(object_class, outer=asset)
            if not unreal.ToolsetLibrary.set_object_properties(instance, json.dumps(description.get("properties", {}))):
                raise RuntimeError("子对象属性配置失败")
            objects.append(instance)

        asset.modify()
        structure.set_editor_property(array_property, objects)
        asset.set_editor_property(struct_property, structure)
        applied = asset.get_editor_property(struct_property).get_editor_property(array_property)
        if len(applied) != len(objects) or any(item is None for item in applied):
            raise RuntimeError("实例数组写回失败")
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset):
            raise RuntimeError("资产保存失败")
        return json.dumps({"asset": asset.get_path_name(), "instances": [item.get_path_name() for item in applied]})

    @mcp_tool
    @staticmethod
    def create_asset_with_factory(asset_path: str, asset_class_path: str, factory_class_path: str, factory_properties_json: str = "{}") -> str:
        """通过指定原生工厂创建新资产 拒绝覆盖已有资产"""
        if not asset_path.startswith("/Game/") or unreal.EditorAssetLibrary.does_asset_exist(asset_path):
            raise RuntimeError("必须提供尚不存在的 Game 资产路径")
        asset_class = unreal.load_class(None, asset_class_path)
        factory_class = unreal.load_class(None, factory_class_path)
        if asset_class is None or factory_class is None:
            raise RuntimeError("资产或工厂类不存在")
        factory = unreal.new_object(factory_class)
        if not unreal.ToolsetLibrary.set_object_properties(factory, factory_properties_json):
            raise RuntimeError("工厂属性无效")
        folder, name = asset_path.rsplit("/", 1)
        asset = unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, folder, asset_class, factory)
        if asset is None:
            raise RuntimeError("工厂创建失败")
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset):
            raise RuntimeError("资产保存失败")
        return asset.get_path_name()

    @mcp_tool
    @staticmethod
    def import_files_from_directory(source_directory: str, destination_path: str, extensions_json: str, recursive: bool = True) -> str:
        """将目录中的指定文件批量导入 Game 内容目录 保留目录结构并拒绝覆盖"""
        source_root = os.path.realpath(source_directory)
        if not os.path.isdir(source_root):
            raise RuntimeError("源目录不存在: {}".format(source_directory))

        destination_parts = destination_path.split("/")
        if not destination_path.startswith("/Game/") or any(part in {"", ".", ".."} for part in destination_parts[2:]):
            raise RuntimeError("目标必须是有效的 /Game/ 内容目录")

        extensions = json.loads(extensions_json)
        if not isinstance(extensions, list) or not extensions:
            raise RuntimeError("extensions_json 必须是非空扩展名数组")

        normalized_extensions = set()
        for extension in extensions:
            if not isinstance(extension, str) or not extension.strip():
                raise RuntimeError("扩展名必须是非空字符串")
            normalized_extension = extension.strip().lower()
            if not normalized_extension.startswith("."):
                normalized_extension = "." + normalized_extension
            if not re.fullmatch(r"\.[a-z0-9]+", normalized_extension):
                raise RuntimeError("扩展名格式无效: {}".format(extension))
            normalized_extensions.add(normalized_extension)

        editor_assets = unreal.EditorAssetLibrary
        if editor_assets.does_asset_exist(destination_path):
            raise RuntimeError("目标路径已是资产 拒绝覆盖: {}".format(destination_path))
        if editor_assets.does_directory_exist(destination_path):
            existing_assets = editor_assets.list_assets(destination_path, recursive=True, include_folder=False)
            if existing_assets:
                raise RuntimeError("目标目录已有资产 拒绝覆盖: {}".format(destination_path))

        source_files = []
        target_packages = set()
        target_directories = {destination_path}
        for current_directory, child_directories, file_names in os.walk(source_root, followlinks=False):
            child_directories.sort()
            if not recursive:
                child_directories[:] = []

            for file_name in sorted(file_names):
                source_file = os.path.join(current_directory, file_name)
                if os.path.splitext(file_name)[1].lower() not in normalized_extensions:
                    continue
                if os.path.islink(source_file) or not os.path.isfile(source_file):
                    raise RuntimeError("源文件不是普通文件: {}".format(source_file))

                relative_directory = os.path.relpath(current_directory, source_root)
                target_directory = destination_path
                if relative_directory != ".":
                    safe_directories = []
                    for source_segment in relative_directory.split(os.sep):
                        safe_segment = re.sub(r"[^A-Za-z0-9_-]+", "_", source_segment).strip("_")
                        if not safe_segment:
                            raise RuntimeError("源目录名无法转换为有效资产目录: {}".format(source_segment))
                        safe_directories.append(safe_segment)
                    target_directory = destination_path + "/" + "/".join(safe_directories)

                source_asset_name = os.path.splitext(file_name)[0]
                asset_name = re.sub(r"[^A-Za-z0-9_-]+", "_", source_asset_name).strip("_")
                if not asset_name:
                    raise RuntimeError("源文件名无法转换为有效资产名: {}".format(file_name))
                target_package = target_directory + "/" + asset_name
                if target_package.casefold() in target_packages:
                    raise RuntimeError("源目录中存在重名资产: {}".format(target_package))
                if editor_assets.does_asset_exist(target_package):
                    raise RuntimeError("目标资产已存在 拒绝覆盖: {}".format(target_package))

                target_packages.add(target_package.casefold())
                target_directories.add(target_directory)
                source_files.append((source_file, target_directory, asset_name))

        if not source_files:
            raise RuntimeError("源目录中没有匹配扩展名的文件")
        if len(source_files) > 5000:
            raise RuntimeError("单次导入文件数超过安全上限 5000")

        for directory in sorted(target_directories, key=lambda item: (item.count("/"), item)):
            created = editor_assets.make_directory(directory)
            if not created and not editor_assets.does_directory_exist(directory):
                raise RuntimeError("无法创建目标目录: {}".format(directory))

        import_tasks = []
        for source_file, target_directory, asset_name in source_files:
            task = unreal.AssetImportTask()
            task.set_editor_property("filename", source_file)
            task.set_editor_property("destination_path", target_directory)
            task.set_editor_property("destination_name", asset_name)
            task.set_editor_property("automated", True)
            task.set_editor_property("replace_existing", False)
            task.set_editor_property("save", False)
            import_tasks.append(task)

        unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks(import_tasks)

        imported_assets = []
        failed_sources = []
        for source_file, task in zip(source_files, import_tasks):
            objects = list(task.get_objects())
            if not objects:
                failed_sources.append(source_file[0])
                continue

            for asset in objects:
                asset_path = asset.get_path_name()
                if not asset_path.startswith(destination_path + "/"):
                    failed_sources.append(source_file[0] + " -> " + asset_path)
                    continue
                imported_assets.append(asset)

        if failed_sources:
            unreal.log_error("[BBBGenericImport] 导入结果校验失败: " + json.dumps(failed_sources, ensure_ascii=False))
            raise RuntimeError("部分源文件未生成有效目标资产 未保存导入结果: {}".format(len(failed_sources)))

        saved_paths = []
        for asset in imported_assets:
            if not editor_assets.save_loaded_asset(asset, only_if_is_dirty=False):
                unreal.log_error("[BBBGenericImport] 资产保存失败: " + asset.get_path_name())
                raise RuntimeError("资产保存失败: {}".format(asset.get_path_name()))
            saved_paths.append(asset.get_path_name())

        unreal.log("[BBBGenericImport] Saved {} assets from {} files to {}".format(
            len(saved_paths), len(source_files), destination_path))
        return json.dumps({
            "sourceDirectory": source_root,
            "destinationPath": destination_path,
            "sourceFileCount": len(source_files),
            "importedAssetCount": len(saved_paths),
            "assets": saved_paths,
        }, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def reimport_texture(asset_path: str, source_file: str) -> str:
        """
        /**
         * @param asset_path	已有 Texture2D 的明确包路径
         * @param source_file	用于替换像素的 PNG 文件绝对路径
         * @return 原位更新并保存的资产路径与尺寸
         */
        """
        from BBBAssetWritePolicy import require_write_access

        if not os.path.isabs(source_file) or not os.path.isfile(source_file) or not source_file.lower().endswith(".png"):
            raise RuntimeError("源文件必须是存在的 PNG 绝对路径")
        texture = unreal.load_asset(asset_path)
        if not isinstance(texture, unreal.Texture2D):
            raise RuntimeError("目标必须是已有 Texture2D")
        package = texture.get_outermost().get_path_name()
        dirty = unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()
        if any(item.get_path_name() == package for item in dirty):
            raise RuntimeError("目标有未保存修改 拒绝覆盖: " + package)
        require_write_access(texture)

        task = unreal.AssetImportTask()
        task.filename = os.path.realpath(source_file)
        task.destination_path = package.rsplit("/", 1)[0]
        task.destination_name = texture.get_name()
        task.automated = True
        task.replace_existing = True
        task.replace_existing_settings = False
        task.save = False
        unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
        imported = list(task.get_objects())
        if len(imported) != 1 or imported[0].get_path_name() != texture.get_path_name():
            unreal.log_error("[BBBTextureReimport] 导入未返回唯一目标: " + package)
            raise RuntimeError("纹理原位导入失败 请检查目标状态")
        if not unreal.EditorAssetLibrary.save_loaded_asset(imported[0], only_if_is_dirty=False):
            unreal.log_error("[BBBTextureReimport] 保存失败: " + package)
            raise RuntimeError("纹理保存失败")
        return json.dumps({"asset": texture.get_path_name(), "width": texture.blueprint_get_size_x(),
            "height": texture.blueprint_get_size_y()}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def reimport_sound_waves(source_directory: str, destination_path: str, source_suffix: str = "_Shot", recursive: bool = True) -> str:
        """将目录中的 WAV 原位重导入已有 SoundWave 并仅保存目标资产"""
        from BBBAssetWritePolicy import require_write_access

        source_root = os.path.realpath(source_directory)
        if not os.path.isdir(source_root):
            raise RuntimeError("源目录不存在: {}".format(source_directory))

        if not destination_path.startswith("/Game/") or "." in destination_path:
            raise RuntimeError("目标必须是有效的 /Game/ 内容目录")

        if not source_suffix or not re.fullmatch(r"_[A-Za-z0-9_]+", source_suffix):
            raise RuntimeError("源文件后缀必须以一个下划线开头且仅包含字母数字和下划线")

        editor_assets = unreal.EditorAssetLibrary
        dirty_packages = {
            package.get_path_name()
            for package in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()
        }

        imports = []
        target_paths = set()
        for current_directory, child_directories, file_names in os.walk(source_root, followlinks=False):
            child_directories.sort()
            if not recursive:
                child_directories[:] = []

            for file_name in sorted(file_names):
                if not file_name.lower().endswith(source_suffix.lower() + ".wav"):
                    continue

                source_file = os.path.join(current_directory, file_name)
                if os.path.islink(source_file) or not os.path.isfile(source_file):
                    raise RuntimeError("源文件不是普通 WAV: {}".format(source_file))

                relative_directory = os.path.relpath(current_directory, source_root)
                target_directory = destination_path
                if relative_directory != ".":
                    safe_directories = []
                    for source_segment in relative_directory.split(os.sep):
                        safe_segment = re.sub(r"[^A-Za-z0-9_-]+", "_", source_segment).strip("_")
                        if not safe_segment:
                            raise RuntimeError("源目录名无法转换为有效资产目录: {}".format(source_segment))
                        safe_directories.append(safe_segment)
                    target_directory += "/" + "/".join(safe_directories)

                asset_name = file_name[:-(len(source_suffix) + 4)]
                if not re.fullmatch(r"[A-Za-z0-9_-]+", asset_name):
                    raise RuntimeError("源文件名无法转换为已有资产名: {}".format(file_name))

                asset_path = target_directory + "/" + asset_name
                if asset_path.casefold() in target_paths:
                    raise RuntimeError("源目录中存在重名目标资产: {}".format(asset_path))
                target_paths.add(asset_path.casefold())

                asset = unreal.load_asset(asset_path)
                if not isinstance(asset, unreal.SoundWave):
                    raise RuntimeError("目标不是已有 SoundWave: {}".format(asset_path))
                if asset_path in dirty_packages:
                    raise RuntimeError("目标 SoundWave 有未保存修改: {}".format(asset_path))
                require_write_access(asset)
                imports.append((source_file, asset_path, asset))

        if not imports:
            raise RuntimeError("源目录中没有匹配后缀的 WAV")
        if len(imports) > 256:
            raise RuntimeError("单次重导入数量超过安全上限 256")

        saved_assets = []
        for source_file, asset_path, original_asset in imports:
            task = unreal.AssetImportTask()
            task.set_editor_property("filename", source_file)
            task.set_editor_property("destination_path", asset_path.rsplit("/", 1)[0])
            task.set_editor_property("destination_name", asset_path.rsplit("/", 1)[1])
            task.set_editor_property("automated", True)
            task.set_editor_property("replace_existing", True)
            task.set_editor_property("replace_existing_settings", False)
            task.set_editor_property("save", False)

            unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])

            imported = list(task.get_objects())
            if len(imported) != 1 or imported[0].get_path_name() != original_asset.get_path_name():
                unreal.log_error("[BBBSoundReimport] 原位重导入失败: " + asset_path)
                raise RuntimeError("重导入未返回唯一目标 SoundWave: {}".format(asset_path))

            sound_wave = imported[0]
            if not isinstance(sound_wave, unreal.SoundWave):
                unreal.log_error("[BBBSoundReimport] 重导入后的资产类型无效: " + asset_path)
                raise RuntimeError("重导入后的资产类型无效: {}".format(asset_path))

            duration = sound_wave.get_editor_property("duration")
            if duration <= 0:
                unreal.log_error("[BBBSoundReimport] 重导入后的 SoundWave 无效: " + asset_path)
                raise RuntimeError("重导入后的 SoundWave 无效: {}".format(asset_path))

            if not editor_assets.save_loaded_asset(sound_wave, only_if_is_dirty=False):
                unreal.log_error("[BBBSoundReimport] 资产保存失败: " + asset_path)
                raise RuntimeError("SoundWave 保存失败: {}".format(asset_path))

            saved_assets.append({"asset": asset_path, "duration": duration, "source": source_file})

        unreal.log("[BBBSoundReimport] Saved {} existing SoundWave assets".format(len(saved_assets)))
        return json.dumps({"savedCount": len(saved_assets), "assets": saved_assets}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def import_animation_library_batch(requests_json: str) -> str:
        """
        /**
         * @param requests_json	源文件 明确新动画路径 骨架 网格和旋转
         * @return	逐项保存结果
         */
        """
        from BBBAnimationLibraryImport import import_animation_library_batch
        return import_animation_library_batch(requests_json)

    @mcp_tool
    @staticmethod
    def clone_retargeter_for_source_mesh(template_path: str, source_mesh_path: str, source_rig_path: str, retargeter_path: str) -> str:
        """
        /**
         * @param template_path	审核模板
         * @param source_mesh_path	新源网格
         * @param source_rig_path	新 Rig
         * @param retargeter_path	新重定向器
         * @return	克隆与链映射
         */
        """
        from BBBAnimationLibraryImport import clone_retargeter_for_source_mesh
        return clone_retargeter_for_source_mesh(template_path, source_mesh_path, source_rig_path, retargeter_path)

    @mcp_tool
    @staticmethod
    def audit_animation_library_batch(pairs_json: str, mesh_path: str) -> str:
        """
        /**
         * @param pairs_json	源目标动画对
         * @param mesh_path	目标网格
         * @return	全帧 IK 和元数据检查
         */
        """
        from BBBAnimationLibraryImport import audit_animation_library_batch
        return audit_animation_library_batch(pairs_json, mesh_path)

    @mcp_tool
    @staticmethod
    def import_skeletal_animation_set(source_files_json: str, destination_path: str, mesh_name: str) -> str:
        """
        /**
         * 导入共享同一源骨架的 FBX 动画集合 拒绝覆盖
         * @param source_files_json\t明确的 FBX 路径数组
         * @param destination_path\t新目标目录
         * @param mesh_name\t源网格名称
         * @return\t已保存网格 骨架及动画
         */
        """
        from BBBAnimationSetImport import import_skeletal_animation_set
        return import_skeletal_animation_set(source_files_json, destination_path, mesh_name)

    @mcp_tool
    @staticmethod
    def create_animation_set_retargeter(source_mesh_path: str, target_rig_path: str, source_rig_path: str, retargeter_path: str) -> str:
        """
        /**
         * 建立标准骨架识别 自动对齐和辅助 IK 骨映射的新重定向器
         * @param source_mesh_path\t源网格
         * @param target_rig_path\t已有目标 Rig 不修改
         * @param source_rig_path\t新的源 Rig
         * @param retargeter_path\t新的重定向器
         * @return\t实际链映射与辅助骨映射
         */
        """
        from BBBAnimationSetImport import create_animation_set_retargeter
        return create_animation_set_retargeter(source_mesh_path, target_rig_path, source_rig_path, retargeter_path)

    @mcp_tool
    @staticmethod
    def import_animation_fbx(source_file: str, asset_path: str, skeleton_path: str, import_pitch: float = 0.0, import_yaw: float = 0.0, import_roll: float = 0.0) -> str:
        """从单动作 FBX 精确覆盖已签出的动画 保持骨骼和资产路径不变"""
        from BBBAssetWritePolicy import require_write_access

        if not os.path.isfile(source_file) or not source_file.lower().endswith(".fbx"):
            raise RuntimeError("必须提供存在的 FBX 文件")

        if not asset_path.startswith("/Game/") or "." in asset_path:
            raise RuntimeError("必须提供精确的 Game 动画包路径")

        asset = unreal.load_asset(asset_path)
        skeleton = unreal.load_asset(skeleton_path)
        if not isinstance(asset, unreal.AnimSequence) or not isinstance(skeleton, unreal.Skeleton):
            raise RuntimeError("目标必须是已有动画和骨骼")

        if asset.get_editor_property("skeleton") != skeleton:
            raise RuntimeError("目标动画骨骼与指定骨骼不一致")

        require_write_access(asset)
        if asset_path in {package.get_path_name() for package in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()}:
            raise RuntimeError("目标动画存在未保存修改")

        options = unreal.FbxImportUI()
        options.set_editor_property("automated_import_should_detect_type", False)
        options.set_editor_property("mesh_type_to_import", unreal.FBXImportType.FBXIT_ANIMATION)
        options.set_editor_property("original_import_type", unreal.FBXImportType.FBXIT_ANIMATION)
        options.set_editor_property("import_mesh", False)
        options.set_editor_property("import_animations", True)
        options.set_editor_property("import_materials", False)
        options.set_editor_property("import_textures", False)
        options.set_editor_property("skeleton", skeleton)
        options.anim_sequence_import_data.set_editor_property("use_default_sample_rate", True)
        import_angles = (import_pitch, import_yaw, import_roll)
        if not all(math.isfinite(value) for value in import_angles):
            raise RuntimeError("导入角度必须为有限数值")
        options.anim_sequence_import_data.import_rotation = unreal.Rotator(pitch=import_pitch, yaw=import_yaw, roll=import_roll)

        task = unreal.AssetImportTask()
        task.set_editor_property("filename", source_file)
        task.set_editor_property("destination_path", asset_path.rsplit("/", 1)[0])
        task.set_editor_property("destination_name", asset_path.rsplit("/", 1)[1])
        task.set_editor_property("automated", True)
        task.set_editor_property("replace_existing", True)
        task.set_editor_property("replace_existing_settings", True)
        task.set_editor_property("save", False)
        task.set_editor_property("factory", unreal.FbxFactory())
        task.set_editor_property("options", options)
        unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])

        imported = list(task.get_objects())
        if len(imported) != 1 or imported[0].get_path_name() != asset.get_path_name():
            raise RuntimeError("导入未返回唯一目标动画 禁止保存")

        animation = imported[0]
        if animation.get_editor_property("skeleton") != skeleton or animation.get_play_length() <= 0:
            raise RuntimeError("导入动画的骨骼或时长无效 禁止保存")

        if not unreal.EditorAssetLibrary.save_loaded_asset(animation, only_if_is_dirty=False):
            raise RuntimeError("动画保存失败")

        unreal.log("[BBBAnimationImport] Saved " + asset_path)
        return json.dumps({"asset": animation.get_path_name(), "length": animation.get_play_length(),
            "skeleton": skeleton.get_path_name(), "source": source_file}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def frame_texture_thumbnails(asset_paths: list[str], occupancy: float = 0.86, dry_run: bool = True) -> str:
        """
        /**
         * 统一真实透明缩略图的主体占幅 不生成或替换装备内容
         * @param asset_paths\t明确的纹理资产列表
         * @param occupancy\t主体最长边的目标占幅
         * @param dry_run\t只导出检查 不修改资产
         * @return 原始边界与逐项保存结果
         */
        """
        import tempfile
        import subprocess
        from BBBAssetWritePolicy import require_write_access

        if unreal.EditorLevelLibrary.get_pie_worlds(False):
            raise RuntimeError("PIE 期间禁止改写缩略图")
        if not asset_paths or len(asset_paths) > 100 or len(set(asset_paths)) != len(asset_paths):
            raise RuntimeError("纹理列表必须为一到一百个不重复的明确资产")
        if not math.isfinite(occupancy) or not 0.65 <= occupancy <= 0.94:
            raise RuntimeError("主体占幅超出允许范围")
        assets = []
        for path in asset_paths:
            if not path.startswith("/Game/"):
                raise RuntimeError("纹理资产必须位于 Game 目录")
            asset = unreal.EditorAssetLibrary.load_asset(path)
            if not isinstance(asset, unreal.Texture2D):
                raise RuntimeError("目标不是纹理 " + path)
            if not dry_run:
                require_write_access(asset)
            assets.append(asset)

        root = os.path.realpath(os.path.join(unreal.Paths.project_saved_dir(), "temp", "ThumbnailFraming"))
        os.makedirs(root, exist_ok=True)
        results = []
        with tempfile.TemporaryDirectory(prefix="batch-", dir=root) as directory:
            prepared = []
            for index, asset in enumerate(assets):
                source = os.path.join(directory, str(index) + ".png")
                task = unreal.AssetExportTask()
                task.object = asset
                task.filename = source
                task.automated = True
                task.prompt = False
                task.exporter = unreal.TextureExporterPNG()
                if not unreal.Exporter.run_asset_export_task(task):
                    raise RuntimeError("纹理源像素导出失败 " + asset.get_path_name())
                interpreter = os.path.realpath(os.path.join(unreal.Paths.engine_dir(),
                    "Binaries", "ThirdParty", "Python3", "Win64", "python.exe"))
                framing_script = os.path.join(os.path.dirname(__file__), "BBBThumbnailFraming.py")
                completed = subprocess.run([interpreter, "-B", framing_script, source, str(occupancy)],
                    capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
                if completed.returncode:
                    raise RuntimeError("缩略图取景失败 " + completed.stderr[-1200:])
                bounds = json.loads(completed.stdout)["bounds"]
                prepared.append((asset, source, bounds))

            for asset, source, bounds in prepared:
                saved = False
                if not dry_run:
                    task = unreal.AssetImportTask()
                    task.filename = source
                    task.destination_path = asset.get_path_name().rsplit("/", 1)[0]
                    task.destination_name = asset.get_name()
                    task.automated = True
                    task.replace_existing = True
                    task.save = False
                    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
                    if asset.get_path_name() not in task.imported_object_paths:
                        raise RuntimeError("缩略图重导入未返回目标资产")
                    saved = unreal.EditorAssetLibrary.save_loaded_asset(asset, False)
                    if not saved:
                        raise RuntimeError("缩略图保存失败 " + asset.get_path_name())
                results.append({"asset": asset.get_path_name(), "sourceBounds": bounds,
                    "occupancy": occupancy, "saved": saved})
        if not os.listdir(root):
            os.rmdir(root)
        return json.dumps({"dryRun": dry_run, "results": results}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def capture_editor_screenshot(widget_ref: str, file_name: str) -> str:
        """通过官方 Slate 截图保存指定编辑器窗口或控件 不切换焦点 不发送输入"""
        if not widget_ref:
            raise RuntimeError("必须先通过官方 Slate Snapshot 获取明确的窗口或控件引用")

        if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\.png", file_name, re.IGNORECASE):
            raise RuntimeError("文件名必须为不包含目录的 PNG 名称")

        output_directory = os.path.realpath(os.path.join(unreal.Paths.project_saved_dir(), "temp", "McpScreenshots"))
        output_path = os.path.realpath(os.path.join(output_directory, file_name))
        if os.path.commonpath([output_directory, output_path]) != output_directory:
            raise RuntimeError("截图输出超出指定目录")

        if os.path.exists(output_path):
            raise RuntimeError("截图文件已存在 请使用新的文件名")

        toolset_class = unreal.load_class(None, "/Script/SlateInspectorToolset.SlateInspectorToolset")
        if toolset_class is None:
            raise RuntimeError("请在宿主启动时启用官方 SlateInspectorToolset 插件")

        toolset = unreal.get_default_object(toolset_class)
        captured = toolset.call_method("Screenshot", (widget_ref,))
        encoded = captured.get_editor_property("data")
        if not encoded:
            raise RuntimeError("截图失败 请检查窗口引用及真实渲染宿主 NullRHI 不支持截图")

        pixels = base64.b64decode(encoded, validate=True)
        if len(pixels) < 24 or pixels[:8] != b"\x89PNG\r\n\x1a\n":
            raise RuntimeError("官方截图未返回有效 PNG")

        width, height = struct.unpack(">II", pixels[16:24])
        if width <= 0 or height <= 0:
            raise RuntimeError("截图尺寸无效")

        os.makedirs(output_directory, exist_ok=True)
        with open(output_path, "xb") as output_file:
            output_file.write(pixels)

        return json.dumps({"path": output_path, "width": width, "height": height, "widgetRef": widget_ref}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def resize_pie_window(width: int, height: int) -> str:
        """仅调整唯一浮动 PIE 窗口尺寸 不修改编辑器主窗口和桌面分辨率"""
        if type(width) is not int or type(height) is not int:
            raise RuntimeError("窗口宽高必须是整数")

        if width < 320 or height < 320 or width > 4096 or height > 4096 or width * height > 8388608:
            raise RuntimeError("窗口尺寸超出允许范围")

        result = json.loads(unreal.BBBPIEWindowEditorLibrary.resize_pie_window(width, height))
        if not result.get("success"):
            raise RuntimeError(json.dumps(result, ensure_ascii=False))

        return json.dumps(result, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def render_asset_thumbnails(requests_json: str) -> str:
        """按显式源网格与目标纹理列表生成真实部件缩略图 每项保存并返回结果"""
        import subprocess

        if unreal.EditorLevelLibrary.get_pie_worlds(False):
            raise RuntimeError("请先停止 PIE 再生成并导入缩略图")

        requests = json.loads(requests_json)
        if not isinstance(requests, list) or not requests or len(requests) > 100:
            raise RuntimeError("请求必须是非空列表 且不超过一百项")

        results = []
        for request in requests:
            source = request["source"]
            destination = request["destination"]
            silhouette = request.get("silhouette_destination")
            destinations = [destination, silhouette] if silhouette else [destination]
            names = [path.rsplit("/", 1)[-1] + ".png" for path in destinations]
            if (not source.startswith("/Game/") or any(not path.startswith("/Game/") or "." in path
                    for path in destinations) or len({name.casefold() for name in names}) != len(names)):
                raise RuntimeError("源资产与目标包必须位于 Game 目录")

            diagnostic_only = bool(request.get("diagnostic_only", False))
            existing = {path for path in destinations if unreal.EditorAssetLibrary.does_asset_exist(path)}
            if not diagnostic_only and unreal.SourceControl.is_enabled() and any(
                    not unreal.EditorAssetLibrary.checkout_asset(path) for path in existing):
                results.append({"destination": destination, "error": "独占签出失败"})
                continue

            scalar_parameters = request.get("scalar_parameters", {})
            if not isinstance(scalar_parameters, dict):
                raise RuntimeError("预览材质标量参数必须是 JSON 对象")
            material_overrides = request.get("material_overrides", {})
            if not isinstance(material_overrides, dict):
                raise RuntimeError("预览材质替换必须是 JSON 对象")
            scene_options = request.get("scene_options", {})
            if not isinstance(scene_options, dict):
                raise RuntimeError("离屏场景参数必须是 JSON 对象")
            scene_options = scene_options.copy()
            source_png = request.get("source_png")
            occupancy = request.get("silhouette_occupancy", 0.86 if source_png else None)
            if occupancy is not None and not silhouette:
                raise RuntimeError("白色图标取景必须指定白图目标")
            if silhouette and occupancy is None:
                scene_options["white_output"] = names[1]

            output = request.get("output_directory", "AssetThumbnails")
            if source_png:
                source_png = Path(source_png).resolve(strict=True)
                content = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_content_dir())).resolve()
                if not source_png.is_relative_to(content) or source_png.suffix.lower() != ".png":
                    raise RuntimeError("源 PNG 必须位于项目 Content")
                temp = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir())).resolve() / "temp"
                directory = (temp / output).resolve()
                if not directory.is_relative_to(temp):
                    raise RuntimeError("输出目录必须位于 Saved/temp")
                directory.mkdir(parents=True, exist_ok=True)
                image_path = str(directory / names[0])
            else:
                image_path = unreal.BBBAssetThumbnailEditorLibrary.render_mesh_thumbnail(
                    source, names[0], float(request.get("yaw", 0.0 if scene_options.get("studio_level") else 75.0)),
                    str(request.get("excluded_material_slots", "")), output, bool(request.get("orthographic", False)),
                    bool(request.get("pack_sides", False)), json.dumps(scalar_parameters, ensure_ascii=False),
                    json.dumps(material_overrides, ensure_ascii=False), json.dumps(scene_options, ensure_ascii=False, allow_nan=False))
            if not image_path:
                results.append({"destination": destination, "error": "网格渲染失败"})
                continue

            if occupancy is not None:
                interpreter = os.path.realpath(os.path.join(unreal.Paths.engine_dir(),
                    "Binaries", "ThirdParty", "Python3", "Win64", "python.exe"))
                helper = os.path.join(os.path.dirname(__file__), "BBBThumbnailFraming.py")
                white_path = str(Path(image_path).with_name(names[1]))
                completed = subprocess.run([interpreter, "-B", helper, str(source_png or image_path), image_path,
                    white_path, str(occupancy)], capture_output=True, text=True, timeout=30,
                    creationflags=subprocess.CREATE_NO_WINDOW)
                if completed.returncode:
                    results.append({"destination": destination, "error": completed.stderr[-1200:]})
                    continue

            for path, name in zip(destinations, names):
                image = str(Path(image_path).with_name(name))
                result = {"destination": path, "source": source, "image": image, "saved": False}
                results.append(result)
                if diagnostic_only:
                    continue
                task = unreal.AssetImportTask()
                task.filename = image
                task.destination_path, task.destination_name = path.rsplit("/", 1)
                task.automated = True
                task.replace_existing = path in existing
                task.save = False
                unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
                if not any(str(imported).split(".", 1)[0] == path for imported in task.imported_object_paths):
                    result["error"] = "纹理导入未返回目标对象"
                    continue
                texture = unreal.EditorAssetLibrary.load_asset(path)
                if not isinstance(texture, unreal.Texture2D):
                    result["error"] = "纹理导入失败"
                    continue
                texture.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_EDITOR_ICON)
                texture.set_editor_property("lod_group", unreal.TextureGroup.TEXTUREGROUP_UI)
                texture.set_editor_property("never_stream", True)
                texture.set_editor_property("mip_gen_settings", unreal.TextureMipGenSettings.TMGS_NO_MIPMAPS)
                if silhouette:
                    texture.set_editor_property("max_texture_size", 256 if path == silhouette else 512)
                result["saved"] = unreal.EditorAssetLibrary.save_loaded_asset(texture, False)

        return json.dumps(results, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def capture_blueprint_thumbnail(asset_path: str) -> str:
        """渲染并保存角色蓝图缩略图 只保存目标资产包"""

        def fail(message: str) -> None:
            unreal.log_error("[BBB][BlueprintThumbnail] " + message)
            raise RuntimeError(message)

        if not isinstance(asset_path, str) or not asset_path.startswith("/Game/"):
            fail("目标蓝图必须位于 Game 内容目录")

        if unreal.EditorLevelLibrary.get_pie_worlds(False):
            fail("PIE 期间禁止生成角色蓝图缩略图")

        blueprint = unreal.EditorAssetLibrary.load_asset(asset_path)
        if not isinstance(blueprint, unreal.Blueprint):
            fail("目标资产不是蓝图: " + asset_path)

        object_path = blueprint.get_path_name()
        package_path = object_path.split(".", 1)[0]
        dirty_package_paths = sorted(
            package.get_path_name()
            for package in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()
        )
        if package_path in dirty_package_paths:
            fail("目标蓝图包已有未保存改动: " + package_path)

        if not unreal.SourceControl.is_enabled() or not unreal.SourceControl.is_available():
            fail("生成缩略图前必须连接 Perforce")

        if unreal.SourceControl.current_provider() != "Perforce":
            fail("目标蓝图必须由 Perforce 管理")

        state = unreal.SourceControl.query_file_state(object_path)
        writable = state.is_valid and state.is_checked_out and state.can_edit
        if state.is_valid and state.is_added and state.can_edit and not state.is_checked_out_other:
            writable = True

        if not state.is_valid or state.is_unknown or state.is_checked_out_other or state.is_conflicted or state.is_deleted or not writable:
            fail("目标蓝图必须已独占签出或已打开添加且可编辑: " + object_path)

        if not unreal.BBBAssetThumbnailEditorLibrary.capture_blueprint_thumbnail(blueprint, 512, 512):
            fail("原生蓝图缩略图渲染失败: " + object_path)

        if not unreal.EditorAssetLibrary.save_loaded_asset(blueprint, False):
            fail("保存角色蓝图缩略图失败: " + object_path)

        if any(package.get_path_name() == package_path
               for package in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()):
            fail("保存后目标蓝图仍处于脏状态: " + object_path)

        unrelated_dirty_packages = [path for path in dirty_package_paths if path != package_path]
        result = {
            "asset": object_path,
            "saved": True,
            "thumbnailSize": [512, 512],
            "sourceControlAdded": bool(state.is_added),
            "untouchedDirtyPackages": unrelated_dirty_packages,
        }
        unreal.log("[BBB][BlueprintThumbnail] " + json.dumps(result, ensure_ascii=False))
        return json.dumps(result, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def inspect_animation_notifies(asset_path: str) -> str:
        """只读返回动画序列或蒙太奇的通知类 时间与所属轨道"""
        asset = unreal.EditorAssetLibrary.load_asset(asset_path)
        if not isinstance(asset, unreal.AnimSequenceBase):
            raise RuntimeError("资产不是动画序列或蒙太奇: {}".format(asset_path))

        library = unreal.AnimationLibrary
        tracks = list(library.get_animation_notify_track_names(asset))
        cached_tracks = [(str(track), list(library.get_animation_notify_events_for_track(asset, track)))
                         for track in tracks]
        native_timing = json.loads(unreal.BBBHandPoseLayerEditorLibrary.inspect_animation_notify_timing(asset))
        if native_timing.get('error') or not native_timing.get('readOnly'):
            raise RuntimeError('NATIVE_NOTIFY_TIMING_FAILED: ' + str(native_timing))
        events = list(library.get_animation_notify_events(asset))
        timing_rows = native_timing.get('events', [])
        if len(events) != len(timing_rows):
            raise RuntimeError('NATIVE_NOTIFY_TIMING_COUNT_MISMATCH')
        results = []
        for event_index, event in enumerate(events):
            notify = event.get_editor_property("notify")
            state = event.get_editor_property("notify_state_class")
            instance = notify if notify is not None else state
            timing = timing_rows[event_index]
            if timing.get('sourceIndex') != event_index or timing.get('notifyInstance') != (instance.get_path_name() if instance else ''):
                raise RuntimeError('NATIVE_NOTIFY_TIMING_IDENTITY_MISMATCH')
            matching_tracks = []
            for track, cached_events in cached_tracks:
                for cached in cached_events:
                    cached_instance = cached.get_editor_property("notify") or cached.get_editor_property("notify_state_class")
                    if instance is not None and cached_instance == instance:
                        matching_tracks.append(track)
                        break
            track_name = matching_tracks[0] if len(matching_tracks) == 1 else None
            results.append({
                "track": track_name,
                "name": str(event.get_editor_property("notify_name")),
                "classPath": instance.get_class().get_path_name() if instance else None,
                "time": timing['nativeTriggerTime'],
                "duration": timing['nativeDuration'],
                "nativeTriggerTime": timing['nativeTriggerTime'],
                "nativeEndTriggerTime": timing['nativeEndTriggerTime'],
                "nativeDuration": timing['nativeDuration'],
                "triggerTimeOffset": timing['triggerTimeOffset'],
                "endTriggerTimeOffset": timing['endTriggerTimeOffset'],
                "isState": state is not None,
            })

        return json.dumps({"asset": asset_path, "length": asset.get_play_length(),
            "tracks": [str(track) for track in tracks], "events": results}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def inspect_animation_notify_properties(asset_path: str, class_path: str, property_names: list[str], match_index: int = -1) -> str:
        """只读返回动画中唯一通知实例的指定可编辑属性"""
        asset = unreal.EditorAssetLibrary.load_asset(asset_path)
        if not isinstance(asset, unreal.AnimSequenceBase) or not property_names:
            raise RuntimeError("动画资产或属性名称无效")

        matches = []
        for event in unreal.AnimationLibrary.get_animation_notify_events(asset):
            instance = event.get_editor_property("notify") or event.get_editor_property("notify_state_class")
            if instance is not None and instance.get_class().get_path_name() == class_path:
                matches.append((event, instance))
        if match_index == -1 and len(matches) != 1:
            raise RuntimeError("目标通知实例必须恰好出现一次")

        if match_index == -1:
            match_index = 0

        if match_index < 0 or match_index >= len(matches):
            raise RuntimeError("通知实例索引超出同类匹配范围")

        event, instance = matches[match_index]

        properties = {}
        for name in property_names:
            value = instance.get_editor_property(name)
            properties[name] = value.export_text() if isinstance(value, unreal.Transform) else _serialize_value(value)
        return json.dumps({"asset": asset_path, "class": class_path,
            "matchIndex": match_index, "matchCount": len(matches), "instance": instance.get_path_name(),
            "time": unreal.AnimationLibrary.get_anim_notify_event_trigger_time(event),
            "duration": unreal.AnimationLibrary.get_anim_notify_event_duration(event),
            "properties": properties}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def remove_empty_animation_notify_track(asset_path: str, track_name: str) -> str:
        """仅删除动画序列或蒙太奇中已清空的通知轨道"""
        from BBBAssetWritePolicy import require_write_access

        if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
            raise RuntimeError("PIE 期间禁止删除通知轨道")

        asset = unreal.EditorAssetLibrary.load_asset(asset_path)
        if not isinstance(asset, unreal.AnimSequenceBase) or not track_name.strip():
            raise RuntimeError("动画资产或通知轨道无效")

        require_write_access(asset)
        library = unreal.AnimationLibrary
        if not library.is_valid_anim_notify_track_name(asset, track_name):
            raise RuntimeError("通知轨道不存在: {}".format(track_name))

        if library.get_animation_notify_events_for_track(asset, track_name):
            raise RuntimeError("通知轨道非空 禁止删除: {}".format(track_name))

        with unreal.ScopedEditorTransaction("删除空动画通知轨道"):
            asset.modify()
            library.remove_animation_notify_track(asset, track_name)

        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError("保存通知轨道删除结果失败")

        return BBBGenericEditorToolset.inspect_animation_notifies(asset_path)

    @mcp_tool
    @staticmethod
    def inspect_animation_montage_segments(asset_path: str) -> str:
        """
        /**
         * 只读返回蒙太奇插槽中引用的动画片段
         * @param asset_path	蒙太奇路径
         * @return 插槽与片段资产列表
         */
        """
        montage = unreal.EditorAssetLibrary.load_asset(asset_path)
        if not isinstance(montage, unreal.AnimMontage):
            raise RuntimeError("资产不是动画蒙太奇")

        tracks = []
        for slot in montage.get_editor_property("slot_anim_tracks"):
            segments = []
            for segment in slot.get_editor_property("anim_track").get_editor_property("anim_segments"):
                reference = segment.get_editor_property("anim_reference")
                segments.append({
                    "animation": reference.get_path_name() if reference else None,
                    "start": segment.get_editor_property("start_pos"),
                    "animationStart": segment.get_editor_property("anim_start_time"),
                    "animationEnd": segment.get_editor_property("anim_end_time"),
                    "playRate": segment.get_editor_property("anim_play_rate"),
                })
            tracks.append({"slot": str(slot.get_editor_property("slot_name")), "segments": segments})

        return json.dumps({"asset": asset_path, "length": montage.get_play_length(),
            "tracks": tracks}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def retime_single_action_montage(asset_path: str, duration_seconds: float, frame_rate: int) -> str:
        """
        /**
         * 对齐单段动作蒙太奇的播放时长 不修改源动画 不重设通知时刻
         * @param asset_path\t动作蒙太奇路径
         * @param duration_seconds\t目标时长 秒 必须落在给定帧率的整数帧
         * @param frame_rate\t蒙太奇数据模型帧率
         * @return 保存后的插槽片段与播放时长
         */
        """
        from BBBAssetWritePolicy import require_write_access

        montage = unreal.EditorAssetLibrary.load_asset(asset_path)
        if not isinstance(montage, unreal.AnimMontage) or frame_rate <= 0:
            raise RuntimeError("蒙太奇或帧率无效")
        if not math.isfinite(duration_seconds) or duration_seconds <= 0.0:
            raise RuntimeError("动作时长无效")

        frames = round(duration_seconds * frame_rate)
        if frames <= 0 or abs(frames / frame_rate - duration_seconds) > 0.00001:
            raise RuntimeError("动作时长必须为整数帧")

        tracks = list(montage.get_editor_property("slot_anim_tracks"))
        if not tracks:
            raise RuntimeError("动作蒙太奇没有插槽")

        for track in tracks:
            segments = track.get_editor_property("anim_track").get_editor_property("anim_segments")
            if len(segments) != 1:
                raise RuntimeError("仅支持每个插槽一段动作的蒙太奇")
            segment = segments[0]
            if (segment.get_editor_property("anim_reference") is None
                    or abs(segment.get_editor_property("start_pos")) > 0.00001
                    or segment.get_editor_property("looping_count") != 1
                    or segment.get_editor_property("anim_play_rate") <= 0.0):
                raise RuntimeError("动作片段必须从零开始且只正向播放一次")
            length = segment.get_editor_property("anim_end_time") - segment.get_editor_property("anim_start_time")
            if length <= 0.0:
                raise RuntimeError("动作片段范围无效")

        require_write_access(montage)
        montage.modify()
        for track in tracks:
            animation_track = track.get_editor_property("anim_track")
            segments = list(animation_track.get_editor_property("anim_segments"))
            segment = segments[0]
            length = segment.get_editor_property("anim_end_time") - segment.get_editor_property("anim_start_time")
            segment.set_editor_property("anim_play_rate", length / duration_seconds)
            animation_track.set_editor_property("anim_segments", segments)
            track.set_editor_property("anim_track", animation_track)
        montage.set_editor_property("slot_anim_tracks", tracks)
        montage.controller.set_frame_rate(unreal.FrameRate(numerator=frame_rate, denominator=1))
        montage.controller.set_number_of_frames(unreal.FrameNumber(value=frames))
        if abs(montage.get_play_length() - duration_seconds) > 0.00001:
            raise RuntimeError("蒙太奇长度更新失败 禁止保存")

        if not unreal.EditorAssetLibrary.save_loaded_asset(montage, False):
            raise RuntimeError("动作时间轴保存失败")

        return BBBGenericEditorToolset.inspect_animation_montage_segments(asset_path)

    @mcp_tool
    @staticmethod
    def add_animation_notify_events(asset_path: str, track_name: str, events_json: str) -> str:
        """
        /**
         * 向动画序列或蒙太奇轨道添加单次通知并保留全部已有事件
         * @param asset_path	动画资产路径
         * @param track_name	通知轨道名称
         * @param events_json	通知类路径与触发时间数组
         * @return 保存后的完整通知列表
         */
        """
        from BBBAssetWritePolicy import require_write_access

        asset = unreal.EditorAssetLibrary.load_asset(asset_path)
        if not isinstance(asset, unreal.AnimSequenceBase) or not track_name.strip():
            raise RuntimeError("动画资产或通知轨道无效")
        require_write_access(asset)

        events = json.loads(events_json)
        if not isinstance(events, list) or not events:
            raise RuntimeError("新增通知配置必须是非空数组")

        library = unreal.AnimationLibrary
        existing = list(library.get_animation_notify_events(asset))
        validated = []
        for event in events:
            notify_class = unreal.load_class(None, event["class_path"])
            time_seconds = float(event["time"])
            if notify_class is None or not unreal.MathLibrary.class_is_child_of(notify_class, unreal.AnimNotify.static_class()):
                raise RuntimeError("通知类不存在或不是单次通知")
            if not math.isfinite(time_seconds) or time_seconds < 0.0 or time_seconds >= asset.get_play_length():
                raise RuntimeError("通知时间超出动画范围")
            for previous in existing:
                previous_notify = previous.get_editor_property("notify")
                previous_time = library.get_anim_notify_event_trigger_time(previous)
                if previous_notify is not None and previous_notify.get_class() == notify_class and abs(previous_time - time_seconds) < 0.001:
                    raise RuntimeError("通知类和触发时间已经存在")
            validated.append((notify_class, time_seconds))

        with unreal.ScopedEditorTransaction("添加动画通知事件"):
            asset.modify()
            if not library.is_valid_anim_notify_track_name(asset, track_name):
                library.add_animation_notify_track(asset, track_name)
            for notify_class, time_seconds in validated:
                created = library.add_animation_notify_event(asset, track_name, time_seconds, notify_class)
                if created is None:
                    raise RuntimeError("创建动画通知失败")

        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError("保存动画通知失败")
        return BBBGenericEditorToolset.inspect_animation_notifies(asset_path)

    @mcp_tool
    @staticmethod
    def replace_animation_notify_track(asset_path: str, track_name: str, events_json: str) -> str:
        """校验后仅替换指定通知轨道 保留其它轨道并保存动画资产"""
        from BBBAssetWritePolicy import require_write_access

        asset = unreal.EditorAssetLibrary.load_asset(asset_path)
        if not isinstance(asset, unreal.AnimSequenceBase) or not track_name.strip():
            raise RuntimeError("动画资产或通知轨道无效")
        require_write_access(asset)

        events = json.loads(events_json)
        if not isinstance(events, list):
            raise RuntimeError("通知配置必须是数组")

        length = asset.get_play_length()
        validated = []
        for event in events:
            class_path = event["class_path"]
            notify_class = unreal.load_class(None, class_path)
            if notify_class is None:
                raise RuntimeError("通知类不存在: {}".format(class_path))
            is_state = unreal.MathLibrary.class_is_child_of(notify_class, unreal.AnimNotifyState.static_class())
            is_notify = unreal.MathLibrary.class_is_child_of(notify_class, unreal.AnimNotify.static_class())
            start = float(event["time"])
            duration = float(event.get("duration", 0.0))
            if not (is_state or is_notify) or not math.isfinite(start) or not math.isfinite(duration):
                raise RuntimeError("通知类型或时间无效")
            if start < 0.0 or start >= length or duration < 0.0 or start + duration > length + 0.00001:
                raise RuntimeError("通知超出动画时间范围")
            if is_state and duration <= 0.0:
                raise RuntimeError("通知状态必须指定正的持续时间")
            if is_notify and duration != 0.0:
                raise RuntimeError("单次通知不能指定持续时间")
            properties = event.get("properties", {})
            if not isinstance(properties, dict):
                raise RuntimeError("通知实例属性必须是对象")
            validated.append((notify_class, start, duration, is_state, properties))

        library = unreal.AnimationLibrary
        with unreal.ScopedEditorTransaction("配置动画通知轨道"):
            asset.modify()
            if library.is_valid_anim_notify_track_name(asset, track_name):
                library.remove_animation_notify_events_by_track(asset, track_name)
            if not library.is_valid_anim_notify_track_name(asset, track_name):
                library.add_animation_notify_track(asset, track_name)
            instance_tracks = []
            for original_track in library.get_animation_notify_track_names(asset):
                for original in library.get_animation_notify_events_for_track(asset, original_track):
                    original_instance = original.get_editor_property('notify') or original.get_editor_property('notify_state_class')
                    if original_instance is not None:
                        instance_tracks.append((original_instance, original_track))
            for notify_class, start, duration, is_state, properties in validated:
                previous_instances = {event.get_editor_property('notify') or event.get_editor_property('notify_state_class')
                                      for event in library.get_animation_notify_events(asset)}
                if is_state:
                    library.add_animation_notify_state_event(asset, track_name, start, duration, notify_class)
                if not is_state:
                    library.add_animation_notify_event(asset, track_name, start, notify_class)
                added = [event.get_editor_property('notify') or event.get_editor_property('notify_state_class')
                         for event in library.get_animation_notify_events(asset)
                         if (event.get_editor_property('notify') or event.get_editor_property('notify_state_class')) not in previous_instances]
                if len(added) != 1 or added[0] is None:
                    raise RuntimeError('新增通知对象不唯一 禁止保存')
                created = added[0]
                instance_tracks.append((created, track_name))
                instance = created
                for property_name, requested_value in properties.items():
                    current_value = instance.get_editor_property(property_name)
                    if isinstance(current_value, unreal.Transform):
                        location = requested_value.get("location")
                        rotation = requested_value.get("rotation")
                        quaternion = requested_value.get("rotation_quaternion")
                        scale = requested_value.get("scale", [1.0, 1.0, 1.0])
                        if not isinstance(location, list) or len(location) != 3:
                            raise RuntimeError("通知实例变换必须提供位置旋转缩放数组")
                        if not isinstance(scale, list) or len(scale) != 3:
                            raise RuntimeError("通知实例变换缩放必须是三个数值")
                        if quaternion is not None:
                            if not isinstance(quaternion, list) or len(quaternion) != 4:
                                raise RuntimeError("通知实例四元数必须是四个数值")
                            rotation_value = unreal.Quat(*[float(value) for value in quaternion]).rotator()
                            rotation = [rotation_value.pitch, rotation_value.yaw, rotation_value.roll]
                        if not isinstance(rotation, list) or len(rotation) != 3:
                            raise RuntimeError("通知实例旋转必须是三个数值")
                        numbers = [float(value) for item in (location, rotation, scale) for value in item]
                        if not all(math.isfinite(value) for value in numbers):
                            raise RuntimeError("通知实例变换包含无效数值")
                        requested_value = unreal.Transform(
                            location=unreal.Vector(*numbers[0:3]),
                            rotation=unreal.Rotator(pitch=numbers[3], yaw=numbers[4], roll=numbers[5]),
                            scale=unreal.Vector(*numbers[6:9]),
                        )
                    _apply_editor_property(instance, property_name, requested_value)

            for instance, assigned_track in instance_tracks:
                if not unreal.BBBBlueprintEditorLibrary.set_animation_notify_instance_track(asset, instance, assigned_track):
                    raise RuntimeError('按对象身份设置通知轨道失败 禁止保存')

        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError("通知资产保存失败")
        return BBBGenericEditorToolset.inspect_animation_notifies(asset_path)

    @mcp_tool
    @staticmethod
    def move_animation_notify_event(asset_path: str, notify_class_path: str, time_seconds: float) -> str:
        """
        /**
         * 移动唯一的单次动画通知并保留其他通知
         * @param asset_path	动画资产路径
         * @param notify_class_path	通知类路径
         * @param time_seconds	新的触发时间
         * @return 保存后的完整通知列表
         */
        """
        from BBBAssetWritePolicy import require_write_access

        if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
            raise RuntimeError("PIE 期间禁止移动动画通知")

        asset = unreal.EditorAssetLibrary.load_asset(asset_path)
        notify_class = unreal.load_class(None, notify_class_path)
        if not isinstance(asset, unreal.AnimSequenceBase) or notify_class is None:
            raise RuntimeError("动画资产或通知类无效")
        if not unreal.MathLibrary.class_is_child_of(notify_class, unreal.AnimNotify.static_class()):
            raise RuntimeError("目标类不是单次动画通知")
        if not math.isfinite(time_seconds) or time_seconds < 0.0 or time_seconds >= asset.get_play_length():
            raise RuntimeError("通知时间超出动画范围")
        require_write_access(asset)

        library = unreal.AnimationLibrary
        matches = []
        for event in library.get_animation_notify_events(asset):
            notify = event.get_editor_property("notify")
            if notify is not None and notify.get_class() == notify_class:
                matches.append(event)

        if len(matches) != 1:
            raise RuntimeError("目标通知必须在资产中恰好出现一次")

        event = matches[0]
        notify_name = str(event.get_editor_property("notify_name"))
        same_name = [item for item in library.get_animation_notify_events(asset)
                     if str(item.get_editor_property("notify_name")) == notify_name]
        if len(same_name) != 1:
            raise RuntimeError("通知名称不唯一 无法安全移动")

        track_names = []
        for track in library.get_animation_notify_track_names(asset):
            track_events = library.get_animation_notify_events_for_track(asset, track)
            if any(item.get_editor_property("notify") == event.get_editor_property("notify")
                   for item in track_events):
                track_names.append(str(track))
        if len(track_names) != 1:
            raise RuntimeError("无法确定目标通知所属的唯一轨道")

        track_name = track_names[0]
        with unreal.ScopedEditorTransaction("移动动画通知"):
            asset.modify()
            removed = library.remove_animation_notify_events_by_name(asset, notify_name)
            if removed != 1:
                raise RuntimeError("移除原通知失败 请检查当前脏包")
            created = library.add_animation_notify_event(asset, track_name, time_seconds, notify_class)
            if created is None:
                raise RuntimeError("在目标帧创建通知失败 请检查当前脏包")

        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError("保存动画通知失败")
        return BBBGenericEditorToolset.inspect_animation_notifies(asset_path)

    @mcp_tool
    @staticmethod
    def inspect_pie_player_control(player_index: int = 0) -> str:
        """只读检查 PIE 玩家控制器与组件的注册和更新状态"""
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
        if world is None:
            raise RuntimeError("PIE 尚未运行")

        controller = unreal.GameplayStatics.get_player_controller(world, player_index)
        if controller is None:
            raise RuntimeError("玩家控制器不存在")

        input_properties = {}
        input_errors = {}
        for name in ("DefaultMappingContext", "show_mouse_cursor"):
            try:
                input_properties[name] = _serialize_value(controller.get_editor_property(name))
            except Exception as error:
                input_errors[name] = str(error)

        manager = unreal.GameplayStatics.get_player_camera_manager(world, player_index)
        camera = {}
        if manager is not None:
            camera["location"] = _serialize_value(manager.get_camera_location())
            camera["rotation"] = _serialize_value(manager.get_camera_rotation())
            camera["fov"] = manager.get_fov_angle()
        target = controller.get_view_target()
        if target is not None:
            camera["arms"] = [{
                "path": arm.get_path_name(),
                "length": arm.get_editor_property("target_arm_length"),
                "collisionEnabled": arm.get_editor_property("do_collision_test"),
                "collisionFixApplied": arm.is_collision_fix_applied(),
                "unfixedPosition": _serialize_value(arm.get_unfixed_camera_position()),
            } for arm in target.get_components_by_class(unreal.SpringArmComponent)]

        pawn = controller.get_controlled_pawn()
        actors = [controller]
        if pawn is not None:
            actors.append(pawn)

        results = []
        for actor in actors:
            components = []
            for component in actor.get_components_by_class(unreal.ActorComponent):
                components.append({
                    "path": component.get_path_name(),
                    "class": component.get_class().get_path_name(),
                    "active": component.is_active(),
                    "tickEnabled": component.is_component_tick_enabled(),
                })
            results.append({
                "path": actor.get_path_name(),
                "tickEnabled": actor.is_actor_tick_enabled(),
                "components": components,
            })

        return json.dumps({
            "world": world.get_path_name(),
            "localController": controller.is_local_controller(),
            "localPawn": pawn.is_locally_controlled() if pawn else False,
            "viewTarget": _serialize_value(controller.get_view_target()),
            "controlRotation": str(controller.get_control_rotation()),
            "inputProperties": input_properties,
            "camera": camera,
            "inputPropertyErrors": input_errors,
            "actors": results,
        }, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def inspect_pie_characters() -> str:
        """
        /**
         * 只读检查各 PIE 世界的角色生命 使用许可 运动与骨骼物理
         * @return 按世界排列的角色当前结果 不生成玩法输入
         */
        """
        worlds = []
        for world in unreal.EditorLevelLibrary.get_pie_worlds(False):
            actors = []
            for actor in unreal.GameplayStatics.get_all_actors_of_class(world, unreal.BBBCharacter):
                mesh = actor.mesh
                animation = mesh.get_anim_instance()
                montage = animation.get_current_active_montage() if animation else None
                actors.append({"path": actor.get_path_name(), "local": actor.is_locally_controlled(),
                               "role": str(actor.get_local_role()), "phase": str(actor.get_life_phase()),
                               "health": actor.get_health(), "equipmentUsable": actor.is_item_usable(),
                               "location": _serialize_value(actor.get_actor_location()),
                               "velocity": _serialize_value(actor.get_velocity()),
                               "capsuleRadius": actor.capsule_component.get_unscaled_capsule_radius(),
                               "capsuleHalfHeight": actor.capsule_component.get_unscaled_capsule_half_height(),
                               "mode": str(actor.character_movement.get_editor_property("movement_mode")),
                               "physics": mesh.is_simulating_physics(),
                               "physicsTorso": mesh.is_simulating_physics("spine_02"),
                               "sourcePhase": str(animation.get_editor_property("SourceLifePhase")) if animation else None,
                               "animationClass": animation.get_class().get_path_name() if animation else None,
                               "meshOffset": _serialize_value(mesh.get_editor_property("relative_location")),
                               "bones": {name: _serialize_value(mesh.get_socket_transform(name, unreal.RelativeTransformSpace.RTS_COMPONENT).translation)
                                         for name in ["pelvis", "spine_01", "hand_l", "hand_r", "head"]},
                               "montage": montage.get_path_name() if montage else None})
            worlds.append({"world": world.get_path_name(), "time": unreal.GameplayStatics.get_time_seconds(world), "characters": actors})
        return json.dumps({"worlds": worlds}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def apply_pie_damage(target_path: str, source_path: str, damage: float) -> str:
        """
        /**
         * 通过引擎伤害适配器提交来自本机玩家的真实伤害 不写角色状态
         * @param target_path	同一 PIE 世界的目标演员
         * @param source_path	同一世界本机控制的玩家 Pawn
         * @param damage		有限正伤害
         * @return 引擎适配器返回值 最终扣血须跨帧另行检查
         */
        """
        target = unreal.find_object(None, target_path)
        source = unreal.find_object(None, source_path)
        if not isinstance(target, unreal.Actor) or not isinstance(source, unreal.Pawn) or not source.is_locally_controlled():
            raise RuntimeError("伤害目标或本机来源无效")

        world = target.get_world()
        if world not in unreal.EditorLevelLibrary.get_pie_worlds(False) or source.get_world() != world or not math.isfinite(damage) or damage <= 0.0:
            raise RuntimeError("伤害必须来自同一 PIE 世界且数值有限为正")

        result = unreal.GameplayStatics.apply_damage(target, damage, source.get_controller(), source, unreal.DamageType)
        return json.dumps({"target": target_path, "source": source_path, "submittedDamage": result})

    @mcp_tool
    @staticmethod
    def prepare_temporary_test_level(asset_path: str, action: str = "begin") -> str:
        """
        /**
         * 创建仅运行期的空白测试关卡或恢复原关卡
         * @param asset_path	明确的原项目关卡包路径 用于范围核验
         * @param action	begin 创建 restore 恢复 两项均要求已退出 PIE 且没有未保存资产
         * @return 当前与原始关卡路径 所有测试对象只在 PIE 内创建
         */
        """
        global _temporary_test_level
        if action not in {"begin", "restore"} or unreal.EditorLevelLibrary.get_pie_worlds(False):
            raise RuntimeError("必须退出 PIE 并选择 begin 或 restore")
        dirty = list(unreal.EditorLoadingAndSavingUtils.get_dirty_map_packages()) + list(unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages())
        if dirty:
            raise RuntimeError("切换临时关卡前需要保存当前资产")
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        current = world.get_path_name().split(".", 1)[0]
        if not asset_path.startswith("/Game/"):
            raise RuntimeError("原关卡必须为项目内已保存的地图")
        if action == "restore":
            if _temporary_test_level is None:
                raise RuntimeError("当前宿主没有本工具建立的临时关卡")
            state = _temporary_test_level
            if asset_path != state["original"]:
                raise RuntimeError("恢复范围与原关卡不一致")
            if current not in {state["temporary"], state["original"]}:
                raise RuntimeError("关卡已被外部切换 禁止覆盖新的编辑世界")
            if current != state["original"] and not unreal.EditorLevelLibrary.load_level(state["original"]):
                raise RuntimeError("恢复原关卡失败")
            _temporary_test_level = None
            return json.dumps({"restored": True, "level": state["original"]}, ensure_ascii=False)
        if _temporary_test_level is not None or current != asset_path:
            raise RuntimeError("需要已保存的项目关卡且不能嵌套临时关卡")
        temporary = unreal.EditorLoadingAndSavingUtils.new_blank_map(False)
        if temporary is None or not unreal.BBBBlueprintEditorLibrary.mark_temporary_editor_world(temporary):
            unreal.EditorLevelLibrary.load_level(current)
            raise RuntimeError("未能建立仅运行期的空白关卡")
        _temporary_test_level = {"original": current, "temporary": temporary.get_path_name().split(".", 1)[0]}
        return json.dumps(dict(_temporary_test_level, saved=False), ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def run_automation_tests(test_filter: str) -> str:
        """
        /**
         * 在编辑器中启动明确前缀的已注册自动化测试
         * @param test_filter	字母 数字 下划线和点组成的测试前缀
         * @return 启动请求 日志中的最终测试结果须另行核验
         */
        """
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]*", test_filter) or unreal.EditorLevelLibrary.get_pie_worlds(False):
            raise RuntimeError("必须停止 PIE 并提供明确测试前缀")

        from BBBMcpCapabilities import start_automation_activity
        return json.dumps(start_automation_activity(test_filter))

    @mcp_tool
    @staticmethod
    def spawn_configured_pie_actor(class_path: str, world_path: str, properties_json: str, location: list[float]) -> str:
        """
        /**
         * 在明确 PIE 世界中先配置临时演员再执行构造与 BeginPlay 不修改资产默认对象
         * @param class_path\t\t完整原生类或项目蓝图生成类路径
         * @param world_path\t\t当前 PIE 世界对象路径 不猜测主机或客机
         * @param properties_json\t演员公开配置属性 引用及引用数组使用 refPath
         * @param location\t\t世界坐标厘米 三个有限分量
         * @return 已完成生成的演员和世界路径 失败销毁本次演员
         */
        """
        properties = json.loads(properties_json)
        if not isinstance(properties, dict) or len(location) != 3 or any(not math.isfinite(value) for value in location):
            raise RuntimeError("临时演员配置或位置无效")
        worlds = list(unreal.EditorLevelLibrary.get_pie_worlds(False))
        world = next((value for value in worlds if value.get_path_name() == world_path), None)
        actor_class = unreal.load_class(None, class_path)
        if world is None or actor_class is None:
            raise RuntimeError("必须指定当前 PIE 世界和有效演员类")

        defaults = unreal.get_default_object(actor_class)
        if not isinstance(defaults, unreal.Actor):
            raise RuntimeError("生成类必须继承演员")
        for name in properties:
            defaults.get_editor_property(name)

        resolved = {}
        for name, value in properties.items():
            if isinstance(value, list):
                entries = []
                for entry in value:
                    if isinstance(entry, dict) and set(entry) == {"refPath"}:
                        loaded = unreal.load_asset(entry["refPath"])
                        if loaded is None:
                            raise RuntimeError("临时演员引用资产不存在 " + entry["refPath"])
                        entries.append(loaded)
                        continue
                    entries.append(entry)
                value = entries
            resolved[name] = value

        transform = unreal.Transform(location=unreal.Vector(*location))
        actor = unreal.BBBBlueprintEditorLibrary.begin_transient_pie_actor(world, actor_class, transform)
        if actor is None:
            raise RuntimeError("临时演员延迟生成失败")
        try:
            for name, value in resolved.items():
                _apply_editor_property(actor, name, value)
            completed = unreal.BBBBlueprintEditorLibrary.finish_transient_pie_actor(actor, transform)
            if completed is None:
                raise RuntimeError("临时演员完成生成失败")
            return json.dumps({"actor": actor.get_path_name(), "world": world_path}, ensure_ascii=False)
        except Exception:
            actor.destroy_actor()
            raise

    @mcp_tool
    @staticmethod
    def spawn_pie_niagara_instances(system_path: str, positions_json: str, world_path: str) -> str:
        """
        /**
         * 在明确 PIE 世界同时生成自动回收的特效实例用于实际场景与性能验收
         * @param system_path\t特效资产路径
         * @param positions\t一至十六个有限世界位置
         * @param world_path\t当前 PIE 世界路径
         * @return 组件路径和开始世界时间 不保存资产
         */
        """
        positions = json.loads(positions_json)
        if not isinstance(positions, list) or not 1 <= len(positions) <= 16 or any(not isinstance(value, list) or len(value) != 3 or any(not isinstance(item, (int, float)) or not math.isfinite(item) for item in value) for value in positions):
            raise RuntimeError("必须提供一至十六个有效世界位置")
        world = next((value for value in unreal.EditorLevelLibrary.get_pie_worlds(False) if value.get_path_name() == world_path), None)
        system = unreal.load_asset(system_path)
        if world is None or not isinstance(system, unreal.NiagaraSystem):
            raise RuntimeError("必须提供活动 PIE 世界和特效资产")
        if not unreal.BBBNiagaraEditorLibrary.prepare_system_for_preview(system_path):
            raise RuntimeError("特效系统及 GPU 着色器尚未就绪")
        components = []
        for position in positions:
            component = unreal.NiagaraFunctionLibrary.spawn_system_at_location(
                world, system, unreal.Vector(*position), unreal.Rotator(), unreal.Vector(1, 1, 1),
                auto_destroy=True, auto_activate=True, pooling_method=unreal.NCPoolMethod.AUTO_RELEASE, pre_cull_check=False)
            if component is None:
                raise RuntimeError("特效实例生成失败")
            components.append(component.get_path_name())
        return json.dumps({"world": world_path, "worldTime": unreal.GameplayStatics.get_time_seconds(world), "components": components})

    @mcp_tool
    @staticmethod
    def invoke_pie_actor_function(actor_path: str, function_name: str, arguments_json: str = "[]") -> str:
        """调用当前 PIE 世界中指定 Actor 的反射函数 不接受编辑器世界对象"""
        actor = unreal.find_object(None, actor_path)
        arguments = json.loads(arguments_json)
        if not isinstance(actor, unreal.Actor) or actor.get_world() not in unreal.EditorLevelLibrary.get_pie_worlds(False):
            raise RuntimeError("目标必须是当前 PIE 世界中已存在的 Actor")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", function_name) or not isinstance(arguments, list):
            raise RuntimeError("函数名或位置参数数组无效")
        result = actor.call_method(function_name, tuple(_function_argument(value) for value in arguments))
        return json.dumps({"actor": actor_path, "function": function_name, "result": _serialize_value(result)}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def schedule_pie_actor_function(action: str, actor_path: str = "", function_name: str = "",
        arguments_json: str = "[]", delay_seconds: float = 0.0, anchor_run_id: str = "",
        repeat_count: int = 1, interval_seconds: float = 0.0) -> str:
        """
        /**
         * 按 PIE 游戏时间调用公开 Actor 函数 避免网络往返改变测试动作时刻
         * @param action		start 提交一次调用 status 回读实际结果
         * @param actor_path		当前 PIE Actor 路径
         * @param function_name	公开反射函数名称
         * @param arguments_json	位置参数数组 支持显式 Guid 标记
         * @param delay_seconds	游戏秒 延迟越大调用越晚 范围零至六十
         * @param repeat_count	调用次数 一至六百 每个游戏更新最多调用一次
         * @param interval_seconds	重复间隔游戏秒 零表示连续游戏更新 总时长最多六十秒
         * @return 实际调用时刻 返回值与失败原因 不保存资产
         */
        """
        global _pie_scheduled_actor_call
        if action == "status":
            return json.dumps(_pie_scheduled_actor_call or {"state": "idle"}, ensure_ascii=False)
        if action != "start":
            raise RuntimeError("定时调用动作无效")
        if _pie_scheduled_actor_call and _pie_scheduled_actor_call["state"] == "running":
            raise RuntimeError("已有 PIE 定时调用尚未完成")
        if not math.isfinite(delay_seconds) or not 0 <= delay_seconds <= 60:
            raise RuntimeError("定时调用延迟必须为零至六十游戏秒")
        if (not isinstance(repeat_count, int) or isinstance(repeat_count, bool) or not 1 <= repeat_count <= 600
            or not math.isfinite(interval_seconds) or interval_seconds < 0
            or delay_seconds + (repeat_count - 1) * interval_seconds > 60):
            raise RuntimeError("重复调用需要有界次数与有限间隔 总时长最多六十游戏秒")
        if anchor_run_id and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", anchor_run_id) is None:
            raise RuntimeError("输入序列锚点必须使用明确的运行标识")
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
        actor = unreal.find_object(None, actor_path)
        arguments = json.loads(arguments_json)
        if world is None or not isinstance(actor, unreal.Actor) or actor.get_world() != world:
            raise RuntimeError("目标必须是当前 PIE 世界中已存在的 Actor")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", function_name) or not isinstance(arguments, list):
            raise RuntimeError("函数名或位置参数数组无效")
        values = tuple(_function_argument(value) for value in arguments)
        start = unreal.GameplayStatics.get_time_seconds(world)
        state = {"state": "running", "actor": actor_path, "function": function_name,
            "requestedTime": None if anchor_run_id else start + delay_seconds,
            "anchorRunId": anchor_run_id, "executedTime": None, "result": None, "errors": [],
            "executedCount": 0, "calls": []}
        _pie_scheduled_actor_call = state

        def tick(delta_seconds):
            try:
                current = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
                if current != world or actor.is_actor_being_destroyed():
                    raise RuntimeError("定时调用期间 PIE 或目标 Actor 已结束")
                now = unreal.GameplayStatics.get_time_seconds(world)
                if state["requestedTime"] is None:
                    sequence = json.loads(unreal.BBBPIEInputEditorLibrary.get_pie_input_sequence_status())
                    if sequence.get("runId") == anchor_run_id and sequence.get("totalInjectedFrames", 0) > 0:
                        state["requestedTime"] = now + delay_seconds
                    if state["requestedTime"] is None:
                        if now - start > 5:
                            raise RuntimeError("定时调用等待输入序列开始超时")
                        return
                if now < state["requestedTime"]:
                    return
                state["executedTime"] = now
                state["result"] = _serialize_value(actor.call_method(function_name, values))
                state["executedCount"] += 1
                state["calls"].append({"time": now, "result": state["result"]})
                if state["executedCount"] < repeat_count:
                    state["requestedTime"] = now + interval_seconds
                    return
                state["state"] = "finished"
                unreal.log("[BBBPIEScheduledCall] " + actor_path + " " + function_name + " Time=" + str(now))
            except Exception as error:
                state["state"] = "failed"
                state["errors"].append(str(error))
                unreal.log_error("[BBBPIEScheduledCall] " + str(error))
            unreal.unregister_slate_post_tick_callback(handle)

        handle = unreal.register_slate_post_tick_callback(tick)
        from BBBMcpCapabilities import register_activity
        register_activity("pie:actor-call", lambda: state, blocking=False, wait=False)
        return json.dumps(state, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def set_pie_player_view(position: list[float], rotation: list[float], fov: float = 70.0) -> str:
        """
        /**
         * 设置当前 PIE 临时玩家视点 不改光照 画质或资产
         * @param position\t世界位置厘米 三个有限分量
         * @param rotation\t俯仰 偏航 滚转角度 三个有限分量
         * @param fov\t水平视野角度 十至一百五十
         * @return 临时相机与当前世界路径 PIE 结束自动销毁
         */
        """
        global _pie_view_camera
        position = list(position)
        rotation = list(rotation)
        if len(position) != 3 or len(rotation) != 3 or not all(math.isfinite(value) for value in position + rotation):
            raise RuntimeError("PIE 视点需要三个有限位置与旋转分量")
        if not math.isfinite(fov) or not 10.0 <= fov <= 150.0:
            raise RuntimeError("PIE 视野角度超出范围")
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
        controller = unreal.GameplayStatics.get_player_controller(world, 0) if world else None
        if controller is None:
            raise RuntimeError("PIE 视点需要已生成的本地玩家")
        try:
            camera_valid = (_pie_view_camera is not None and unreal.SystemLibrary.is_valid(_pie_view_camera)
                and _pie_view_camera.get_world() == world)
        except (TypeError, ReferenceError):
            camera_valid = False
        if not camera_valid:
            _pie_view_camera = unreal.BBBBlueprintEditorLibrary.spawn_transient_pie_actor(world, unreal.CameraActor, unreal.Transform())
        if _pie_view_camera is None:
            raise RuntimeError("PIE 临时相机生成失败")
        _pie_view_camera.set_actor_location_and_rotation(unreal.Vector(*position),
            unreal.Rotator(pitch=rotation[0], yaw=rotation[1], roll=rotation[2]), False, True)
        _pie_view_camera.get_component_by_class(unreal.CameraComponent).set_field_of_view(fov)
        controller.set_view_target_with_blend(_pie_view_camera, 0.0)
        return json.dumps({"camera": _pie_view_camera.get_path_name(), "world": world.get_path_name(),
            "position": position, "rotation": rotation, "fov": fov})

    @mcp_tool
    @staticmethod
    def capture_pie_player_view(file_name: str, width: int = 1280, height: int = 720, player_index: int = 0) -> str:
        """使用玩家实际视点与视野渲染截图 不包含界面 不修改资产"""
        if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\.png", file_name, re.IGNORECASE):
            raise RuntimeError("文件名必须为不包含目录的 PNG 名称")
        if width < 64 or height < 64 or width > 2048 or height > 2048:
            raise RuntimeError("截图尺寸必须在六十四至二千零四十八之间")
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
        if world is None:
            raise RuntimeError("PIE 尚未运行")
        manager = unreal.GameplayStatics.get_player_camera_manager(world, player_index)
        if manager is None:
            raise RuntimeError("玩家相机不存在")
        directory = os.path.abspath(os.path.join(unreal.Paths.project_saved_dir(), "temp", "PlayerView"))
        path = os.path.join(directory, file_name)
        if os.path.exists(path):
            raise RuntimeError("截图文件已存在 请使用新的文件名")
        location = manager.get_camera_location()
        rotation = manager.get_camera_rotation()
        fov = manager.get_fov_angle()
        actor = unreal.BBBBlueprintEditorLibrary.spawn_transient_pie_actor(
            world, unreal.SceneCapture2D, unreal.Transform(location=location, rotation=rotation))
        if actor is None:
            raise RuntimeError("无法创建临时相机截图组件")
        try:
            target = unreal.RenderingLibrary.create_render_target2d(
                world, width, height, unreal.TextureRenderTargetFormat.RTF_RGBA8)
            component = actor.capture_component2d
            component.set_editor_property("texture_target", target)
            component.set_editor_property("capture_source", unreal.SceneCaptureSource.SCS_FINAL_COLOR_LDR)
            component.set_editor_property("fov_angle", fov)
            component.capture_scene()
            os.makedirs(directory, exist_ok=True)
            unreal.RenderingLibrary.export_render_target(world, target, directory, file_name)
            if not os.path.isfile(path):
                raise RuntimeError("截图未生成 请使用启用渲染的编辑器")
            return json.dumps({"imagePath": path, "location": _serialize_value(location),
                "rotation": _serialize_value(rotation), "fov": fov}, ensure_ascii=False)
        finally:
            actor.destroy_actor()

    @mcp_tool
    @staticmethod
    def export_pie_render_target(target_path: str, file_name: str) -> str:
        """导出当前 PIE 本地玩家持有的临时渲染目标"""
        if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\.png", file_name, re.IGNORECASE):
            raise RuntimeError("文件名必须为不包含目录的 PNG 名称")

        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
        if world is None:
            raise RuntimeError("PIE 尚未运行")

        target = unreal.find_object(None, target_path)
        if not isinstance(target, unreal.TextureRenderTarget2D):
            raise RuntimeError("目标不是已加载的渲染目标")
        if target.get_editor_property("render_target_format") != unreal.TextureRenderTargetFormat.RTF_RGBA8:
            raise RuntimeError("仅支持 RTF_RGBA8 目标以确保导出文件确实为 PNG")

        owner = target.get_outer()
        while owner is not None and not isinstance(owner, unreal.LocalPlayer):
            owner = owner.get_outer()
        if owner is None:
            raise RuntimeError("目标不属于本地玩家")

        directory = os.path.abspath(os.path.join(unreal.Paths.project_saved_dir(), "Diagnostics", "PreviewTarget"))
        path = os.path.join(directory, file_name)
        if os.path.exists(path):
            raise RuntimeError("截图文件已存在 请使用新的文件名")

        os.makedirs(directory, exist_ok=True)
        unreal.RenderingLibrary.export_render_target(world, target, directory, file_name)
        if not os.path.isfile(path):
            raise RuntimeError("截图未生成 请使用启用渲染的编辑器")

        return json.dumps({
            "imagePath": path,
            "target": target_path,
            "width": target.get_editor_property("size_x"),
            "height": target.get_editor_property("size_y"),
        }, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def duplicate_loaded_actors_to_current_level(actor_paths: list[str]) -> str:
        """将已加载关卡的指定对象独立复制到当前关卡"""
        if not actor_paths:
            raise RuntimeError("对象路径不能为空")

        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        if world is None:
            raise RuntimeError("当前编辑器世界不可用")

        actors = []
        for actor_path in actor_paths:
            actor = unreal.find_object(None, actor_path)
            if not isinstance(actor, unreal.Actor) or not unreal.SystemLibrary.is_valid(actor):
                raise RuntimeError("源对象未加载或无效: {}".format(actor_path))

            if actor.get_world() == world:
                raise RuntimeError("源对象已经位于当前关卡: {}".format(actor_path))

            actors.append(actor)

        subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
        duplicated = subsystem.duplicate_actors(actors, world, unreal.Vector(0.0, 0.0, 0.0))
        if len(duplicated) != len(actors):
            raise RuntimeError("对象复制数量不符 预期 {} 实际 {}".format(len(actors), len(duplicated)))

        return json.dumps(
            {"duplicated": [actor.get_path_name() for actor in duplicated]},
            ensure_ascii=False,
        )

    @mcp_tool
    @staticmethod
    def refresh_material_instances(asset_paths: list[str]) -> str:
        """刷新材质实例缓存并强制保存指定资产"""
        if not asset_paths:
            raise RuntimeError("资产路径不能为空")

        results = []
        for asset_path in asset_paths:
            asset = unreal.EditorAssetLibrary.load_asset(asset_path)
            if not isinstance(asset, unreal.MaterialInstanceConstant):
                raise RuntimeError("资产不是材质实例: {}".format(asset_path))

            unreal.MaterialEditingLibrary.update_material_instance(asset)
            saved = unreal.EditorAssetLibrary.save_asset(asset_path, only_if_is_dirty=False)
            if not saved:
                raise RuntimeError("材质实例保存失败: {}".format(asset_path))

            results.append(asset.get_path_name())

        return json.dumps({"refreshed": results}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def inspect_dirty_packages() -> str:
        """只读列出未保存的内容包和关卡包，供编辑器生命周期操作前检查"""
        packages = list(unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages())
        packages.extend(unreal.EditorLoadingAndSavingUtils.get_dirty_map_packages())
        return json.dumps(sorted({package.get_path_name() for package in packages}), ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def reload_assets_from_disk(asset_paths: list[str], discard_dirty_packages: list[str], dry_run: bool = True) -> str:
        """
        /**
         * 从磁盘重载显式资产 仅允许丢弃逐项声明的未保存内容包
         * @param asset_paths			资产包路径 不接受目录或地图
         * @param discard_dirty_packages	明确允许丢弃的脏包路径 默认应传空数组
         * @param dry_run				只预检而不执行重载
         * @return 预检目标 重载结果与剩余脏包 不执行保存或版本控制操作
         */
        """
        if unreal.EditorLevelLibrary.get_pie_worlds(False):
            raise RuntimeError("运行测试期间拒绝重载资产")

        if not asset_paths or len(asset_paths) > 64 or len(set(asset_paths)) != len(asset_paths):
            raise RuntimeError("资产列表必须包含一至六十四个不重复包路径")

        permitted = set(discard_dirty_packages)
        if not permitted.issubset(set(asset_paths)):
            raise RuntimeError("丢弃列表必须是目标资产包路径的子集")

        packages = []
        for path in asset_paths:
            if not path.startswith("/Game/") or "." in path or ".." in path or ":" in path:
                raise RuntimeError("只接受精确 Game 内容包路径: " + path)

            filename = os.path.join(unreal.Paths.project_content_dir(), path[len("/Game/"):] + ".uasset")
            if not os.path.isfile(filename):
                raise RuntimeError("磁盘上不存在已保存的内容资产: " + path)

            asset = unreal.EditorAssetLibrary.load_asset(path)
            if asset is None:
                empty_package = unreal.find_object(None, path, type=unreal.Package, follow_redirectors=False)
                if empty_package is None or path not in permitted:
                    raise RuntimeError("目标未加载或没有显式允许重载空包: " + path)
                if any(obj != empty_package and obj.get_outermost() == empty_package for obj in unreal.ObjectIterator()):
                    raise RuntimeError("加载失败的包仍含对象 拒绝按空包重载: " + path)
                packages.append(empty_package)
                continue
            if asset is None or isinstance(asset, unreal.World):
                raise RuntimeError("目标不存在或属于地图: " + path)

            package = asset.get_outer()
            if not isinstance(package, unreal.Package) or package.get_path_name() != path:
                raise RuntimeError("目标不是资产直属包: " + path)

            packages.append(package)

        dirty_before = {package.get_path_name() for package in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()}
        blocked = (set(asset_paths) & dirty_before) - permitted
        if blocked:
            raise RuntimeError("存在未授权丢弃的脏包: " + ", ".join(sorted(blocked)))

        report = {"dry_run": dry_run, "targets": list(asset_paths), "discarding": sorted(set(asset_paths) & dirty_before)}
        if dry_run:
            return json.dumps(report, ensure_ascii=False)

        unreal.log_warning("[BBBAssetReload] 显式重载内容包: " + ", ".join(asset_paths))
        any_reloaded, error_message = unreal.EditorLoadingAndSavingUtils.reload_packages(
            packages,
            unreal.ReloadPackagesInteractionMode.ASSUME_POSITIVE,
        )
        dirty_after = {package.get_path_name() for package in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()}
        remaining = sorted(set(asset_paths) & dirty_after)
        report.update({"reloaded": bool(any_reloaded), "error": str(error_message), "remaining_dirty_targets": remaining})
        if not any_reloaded or str(error_message) or remaining:
            unreal.log_error("[BBBAssetReload] 重载未完整通过: " + json.dumps(report, ensure_ascii=False))
            raise RuntimeError(json.dumps(report, ensure_ascii=False))

        unreal.log("[BBBAssetReload] 全部目标已重载且无脏标记")
        return json.dumps(report, ensure_ascii=False)


    @mcp_tool
    @staticmethod
    def inspect_asset_properties(
        asset_paths: list[str],
        property_names: list[str],
    ) -> str:
        """只读读取任意 UE 资产的类型、路径和指定编辑器属性"""
        if not asset_paths:
            raise RuntimeError("资产路径不能为空")

        requested_properties = [str(name) for name in property_names]
        results = []
        for asset_path in asset_paths:
            if not asset_path:
                raise RuntimeError("资产路径不能包含空值")

            from BBBAssetWritePolicy import world_external_package
            asset = world_external_package(asset_path) or unreal.load_object(None, asset_path)
            if asset is None:
                raise RuntimeError("对象不存在: {}".format(asset_path))

            properties = {}
            property_errors = {}
            for property_name in requested_properties:
                if not property_name:
                    property_errors["<empty>"] = "属性名不能为空"
                    continue

                try:
                    properties[property_name] = _read_asset_property_path(asset, property_name)
                except Exception as error:
                    property_errors[property_name] = str(error)

            results.append(
                {
                    "assetPath": asset.get_path_name(),
                    "classPath": asset.get_class().get_path_name(),
                    "properties": properties,
                    "propertyErrors": property_errors,
                }
            )

        return json.dumps(
            {
                "assets": results,
                "propertyNames": requested_properties,
                "readOnly": True,
            },
            ensure_ascii=False,
        )

    @mcp_tool
    @staticmethod
    def set_asset_object_property(asset_path: str, property_name: str, object_path: str) -> str:
        """
        /**
         * 为已签出的资产设置单个对象引用属性
         * @param asset_path	目标资产路径
         * @param property_name	目标属性名称
         * @param object_path	引用对象路径
         * @return 保存后的属性值
         */
        """
        from BBBAssetWritePolicy import require_write_access

        if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
            raise RuntimeError("PIE 期间禁止修改资产引用")

        asset = unreal.EditorAssetLibrary.load_asset(asset_path)
        target = unreal.EditorAssetLibrary.load_asset(object_path)
        if asset is None or target is None or not property_name:
            raise RuntimeError("目标资产 引用对象或属性名称无效")
        require_write_access(asset)

        current = asset.get_editor_property(property_name)
        if current is not None and not isinstance(current, unreal.Object):
            raise RuntimeError("目标属性不是对象引用")

        with unreal.ScopedEditorTransaction("设置资产对象引用"):
            asset.modify()
            asset.set_editor_property(property_name, target)

        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError("保存资产对象引用失败")
        value = asset.get_editor_property(property_name)
        return json.dumps({"asset": asset_path, "property": property_name,
            "value": value.get_path_name() if value else None}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def set_asset_transform_property(asset_path: str, property_name: str, transform_json: str) -> str:
        """
        /**
         * 为已签出的资产设置单个变换属性
         * @param asset_path	目标资产路径
         * @param property_name	变换属性名称
         * @param transform_json	位置旋转和缩放数组
         * @return 保存后的变换文本
         */
        """
        from BBBAssetWritePolicy import require_write_access

        if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
            raise RuntimeError("PIE 期间禁止修改资产变换")

        asset = unreal.EditorAssetLibrary.load_asset(asset_path)
        if asset is None or not property_name:
            raise RuntimeError("目标资产或属性名称无效")
        require_write_access(asset)

        current = asset.get_editor_property(property_name)
        if not isinstance(current, unreal.Transform):
            raise RuntimeError("目标属性不是变换")

        values = json.loads(transform_json)
        location = values.get("location")
        rotation = values.get("rotation")
        scale = values.get("scale", [1.0, 1.0, 1.0])
        if any(not isinstance(item, list) or len(item) != 3 for item in (location, rotation, scale)):
            raise RuntimeError("变换必须提供三个长度为三的数组")

        components = [float(value) for item in (location, rotation, scale) for value in item]
        if not all(math.isfinite(value) for value in components):
            raise RuntimeError("变换包含无效数值")
        if any(value <= 0.0 for value in components[6:9]):
            raise RuntimeError("变换缩放必须为正数")

        transform = unreal.Transform(
            location=unreal.Vector(*components[0:3]),
            rotation=unreal.Rotator(
                pitch=components[3],
                yaw=components[4],
                roll=components[5],
            ),
            scale=unreal.Vector(*components[6:9]),
        )
        with unreal.ScopedEditorTransaction("设置资产变换属性"):
            asset.modify()
            asset.set_editor_property(property_name, transform)

        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
            raise RuntimeError("保存资产变换失败")
        saved = asset.get_editor_property(property_name)
        if not isinstance(saved, unreal.Transform):
            raise RuntimeError("保存后变换属性无效")
        return json.dumps({"asset": asset_path, "property": property_name,
            "value": saved.export_text()}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def reimport_static_mesh(asset_path: str, source_file: str) -> str:
        """
        /**
         * 用原生 FBX 工厂原位更新已有自有静态网格 不生成材质或纹理
         * @param asset_path\t明确的已有项目网格
         * @param source_file\t存在的 FBX 绝对路径
         * @return 保存后的实际包围盒和碰撞数量
         */
        """
        from BBBAssetWritePolicy import require_write_access
        if not re.fullmatch(r"/Game/_Project/[A-Za-z0-9_/]+", asset_path):
            raise RuntimeError("静态重导入只接受明确的自有资产")
        if not os.path.isabs(source_file) or not os.path.isfile(source_file) or not source_file.lower().endswith(".fbx"):
            raise RuntimeError("需要存在的 FBX 绝对路径")
        if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
            raise RuntimeError("PIE 期间禁止重导入共享网格")
        mesh = unreal.load_asset(asset_path)
        if not isinstance(mesh, unreal.StaticMesh):
            raise RuntimeError("目标必须是已有静态网格")
        package = mesh.get_outermost().get_path_name()
        if any(item.get_path_name() == package for item in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()):
            raise RuntimeError("目标存在未保存修改 拒绝覆盖")
        require_write_access(mesh)
        options = unreal.FbxImportUI()
        options.automated_import_should_detect_type = False
        options.import_mesh = True
        options.import_as_skeletal = False
        options.mesh_type_to_import = unreal.FBXImportType.FBXIT_STATIC_MESH
        options.original_import_type = unreal.FBXImportType.FBXIT_STATIC_MESH
        options.import_materials = False
        options.import_textures = False
        options.import_animations = False
        options.static_mesh_import_data.combine_meshes = True
        task = unreal.AssetImportTask()
        task.filename = os.path.realpath(source_file)
        task.destination_path = package.rsplit("/", 1)[0]
        task.destination_name = mesh.get_name()
        task.automated = True
        task.replace_existing = True
        task.replace_existing_settings = True
        task.save = False
        task.options = options
        task.factory = unreal.FbxFactory()
        cvar = "Interchange.FeatureFlags.Import.FBX"
        previous = unreal.SystemLibrary.get_console_variable_bool_value(cvar)
        try:
            unreal.SystemLibrary.execute_console_command(None, cvar + " 0")
            unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
        finally:
            unreal.SystemLibrary.execute_console_command(None, cvar + " " + str(int(previous)))
        imported = list(task.get_objects())
        if len(imported) != 1 or imported[0].get_path_name() != mesh.get_path_name():
            unreal.log_error("[BBBStaticReimport] 原位导入目标不唯一 " + package)
            raise RuntimeError("静态网格原位导入失败")
        result = imported[0]
        if not unreal.EditorAssetLibrary.save_loaded_asset(result, only_if_is_dirty=False):
            unreal.log_error("[BBBStaticReimport] 保存失败 " + package)
            raise RuntimeError("静态网格保存失败")
        bounds = result.get_bounds()
        setup = result.get_editor_property("body_setup")
        shapes = setup.get_editor_property("agg_geom") if setup is not None else None
        return json.dumps({"asset": result.get_path_name(), "saved": True,
            "origin": list(bounds.origin.to_tuple()), "extent": list(bounds.box_extent.to_tuple()),
            "convexCount": len(shapes.get_editor_property("convex_elems")) if shapes is not None else 0}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def inspect_static_mesh_bounds(asset_path: str) -> str:
        """
        /**
         * 只读返回静态网格的局部包围盒
         * @param asset_path	静态网格资产路径
         * @return 网格包围盒
         */
        """
        asset = unreal.EditorAssetLibrary.load_asset(asset_path)
        if not isinstance(asset, unreal.StaticMesh):
            raise RuntimeError("资产不是静态网格")

        bounds = asset.get_bounds()
        return json.dumps({
            "asset": asset_path,
            "origin": list(bounds.origin.to_tuple()),
            "extent": list(bounds.box_extent.to_tuple()),
        }, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def inspect_pie_hand_attachments(bone_names: list[str]) -> str:
        """
        /**
         * 只读检查本地角色手部骨骼和附着静态网格
         * @param bone_names	需要读取的手部骨骼名称
         * @return 骨骼与附着网格的世界变换
         */
        """
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
        if world is None:
            raise RuntimeError("PIE 尚未运行")

        pawn = unreal.GameplayStatics.get_player_pawn(world, 0)
        if pawn is None or not bone_names:
            raise RuntimeError("本地角色或骨骼名称无效")

        meshes = [component for component in pawn.get_components_by_class(unreal.SkeletalMeshComponent)
                  if component.get_name() == "CharacterMesh0"]
        hand_mesh = meshes[0] if len(meshes) == 1 else None
        if hand_mesh is None or any(hand_mesh.get_bone_index(name) < 0 for name in bone_names):
            raise RuntimeError("角色主网格缺少指定手部骨骼")
        bones = {name: hand_mesh.get_socket_transform(name).export_text() for name in bone_names}
        attachments = []
        for component in hand_mesh.get_children_components(True):
            if not isinstance(component, unreal.StaticMeshComponent):
                continue

            static_mesh = component.get_editor_property("static_mesh")
            attachments.append({
                "component": component.get_path_name(),
                "mesh": static_mesh.get_path_name() if static_mesh else None,
                "socket": str(component.get_attach_socket_name()),
                "relativeTransform": component.get_relative_transform().export_text(),
                "worldTransform": component.get_socket_transform(unreal.Name("None")).export_text(),
            })

        return json.dumps({"pawn": pawn.get_path_name(), "bones": bones,
            "attachments": attachments}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def inspect_pie_actor_skeletal_bones(class_path: str, bone_names: list[str]) -> str:
        """只读返回 PIE 中指定 Actor 的骨骼网格骨骼世界变换"""
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
        actor_class = unreal.load_class(None, class_path)
        if world is None or actor_class is None or not bone_names:
            raise RuntimeError("PIE 世界 Actor 类或骨骼名无效")

        actors = unreal.GameplayStatics.get_all_actors_of_class(world, actor_class)
        result = []
        for actor in actors:
            meshes = actor.get_components_by_class(unreal.SkeletalMeshComponent)
            for mesh in meshes:
                if any(mesh.get_bone_index(name) < 0 for name in bone_names):
                    continue
                result.append({
                    "actor": actor.get_path_name(),
                    "mesh": mesh.get_path_name(),
                    "bones": {name: mesh.get_socket_transform(name).export_text() for name in bone_names},
                })

        return json.dumps({"class": class_path, "instances": result}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def inspect_pie_bone_alignment(class_path: str, actor_bone_name: str, pawn_bone_name: str) -> str:
        """只读计算 PIE 中装备骨骼相对本地角色骨骼的变换"""
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
        actor_class = unreal.load_class(None, class_path)
        if world is None or actor_class is None:
            raise RuntimeError("PIE 世界或 Actor 类无效")

        pawn = unreal.GameplayStatics.get_player_pawn(world, 0)
        if pawn is None:
            raise RuntimeError("本地角色不存在")

        hand_mesh = next((mesh for mesh in pawn.get_components_by_class(unreal.SkeletalMeshComponent)
                          if mesh.get_bone_index(pawn_bone_name) >= 0), None)
        if hand_mesh is None:
            raise RuntimeError("角色骨骼不存在")

        for actor in unreal.GameplayStatics.get_all_actors_of_class(world, actor_class):
            if actor.get_owner() != pawn:
                continue
            for mesh in actor.get_components_by_class(unreal.SkeletalMeshComponent):
                if mesh.get_bone_index(actor_bone_name) < 0:
                    continue
                actor_world = mesh.get_socket_transform(actor_bone_name)
                pawn_world = hand_mesh.get_socket_transform(pawn_bone_name)
                relative = unreal.MathLibrary.make_relative_transform(actor_world, pawn_world)
                return json.dumps({
                    "actor": actor.get_path_name(),
                    "actorBone": actor_world.export_text(),
                    "pawnBone": pawn_world.export_text(),
                    "relative": relative.export_text(),
                }, ensure_ascii=False)

        raise RuntimeError("本地角色未持有指定 Actor 骨骼")

    @mcp_tool
    @staticmethod
    def inspect_blueprint_class_defaults(
        asset_paths: list[str],
        property_names: list[str],
    ) -> str:
        """只读读取蓝图生成类默认对象的指定属性"""
        if not asset_paths:
            raise RuntimeError("资产路径不能为空")

        requested_properties = [str(name) for name in property_names]
        results = []
        for asset_path in asset_paths:
            blueprint, generated_class, default_object = _load_blueprint_default_object(asset_path)
            properties = {}
            property_errors = {}
            for property_name in requested_properties:
                if not property_name:
                    property_errors["<empty>"] = "属性名不能为空"
                    continue

                try:
                    value = default_object.get_editor_property(property_name)
                    properties[property_name] = _serialize_value(value)
                except Exception as error:
                    property_errors[property_name] = str(error)

            results.append(
                {
                    "assetPath": blueprint.get_path_name(),
                    "generatedClass": generated_class.get_path_name(),
                    "defaultObject": default_object.get_path_name(),
                    "properties": properties,
                    "propertyErrors": property_errors,
                }
            )

        return json.dumps(
            {
                "assets": results,
                "propertyNames": requested_properties,
                "readOnly": True,
            },
            ensure_ascii=False,
        )

    @mcp_tool
    @staticmethod
    def set_blueprint_class_defaults(asset_path: str, values_json: str) -> str:
        """校验后更新蓝图生成类默认对象属性并编译保存"""
        from BBBAssetWritePolicy import require_write_access

        if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
            raise RuntimeError("PIE 运行期间禁止修改蓝图默认值")

        values = json.loads(values_json)
        if not isinstance(values, dict) or not values:
            raise RuntimeError("默认值配置必须是非空对象")

        blueprint, generated_class, default_object = _load_blueprint_default_object(asset_path)
        require_write_access(blueprint)

        for property_name in values:
            default_object.get_editor_property(str(property_name))

        with unreal.ScopedEditorTransaction("更新蓝图类默认值"):
            blueprint.modify()
            default_object.modify()

            for property_name, requested_value in values.items():
                _apply_editor_property(default_object, str(property_name), requested_value)

        unreal.BlueprintEditorLibrary.compile_blueprint(blueprint)
        if blueprint.get_editor_property("status") == unreal.BlueprintStatus.BS_ERROR:
            raise RuntimeError("蓝图编译失败 禁止保存: {}".format(asset_path))

        if not unreal.EditorAssetLibrary.save_loaded_asset(blueprint, False):
            raise RuntimeError("蓝图保存失败: {}".format(asset_path))

        return BBBGenericEditorToolset.inspect_blueprint_class_defaults(
            [asset_path],
            [str(name) for name in values],
        )

    @mcp_tool
    @staticmethod
    def remove_input_action_mappings(mapping_context_path: str, action_paths: list[str]) -> str:
        """从输入映射中移除指定动作的全部按键映射 保留其它映射原样"""
        from BBBAssetWritePolicy import require_write_access

        if not action_paths or len(set(action_paths)) != len(action_paths):
            raise RuntimeError("必须提供不重复的输入动作路径")

        context = unreal.EditorAssetLibrary.load_asset(mapping_context_path)
        if not isinstance(context, unreal.InputMappingContext):
            raise RuntimeError("目标不是输入映射资产")

        require_write_access(context)
        default_data = context.get_editor_property("default_key_mappings")
        default_mappings = list(default_data.get_editor_property("mappings"))
        removed = []

        for mapping in default_mappings:
            action = mapping.get_editor_property("action")
            action_path = action.get_path_name() if action else None
            if action_path and action_path.split(".")[0] in action_paths:
                removed.append(action_path)

        missing = set(action_paths) - {path.split(".")[0] for path in removed}
        if missing:
            raise RuntimeError("输入映射未找到动作: {}".format(", ".join(sorted(missing))))

        with unreal.ScopedEditorTransaction("移除输入动作映射"):
            context.modify()

            for action_path in action_paths:
                action = unreal.EditorAssetLibrary.load_asset(action_path)
                if not isinstance(action, unreal.InputAction):
                    raise RuntimeError("输入动作不存在: {}".format(action_path))

                context.unmap_all_keys_from_action(action)

        remaining_default = list(context.get_editor_property("default_key_mappings").get_editor_property("mappings"))
        for mapping in remaining_default:
            action = mapping.get_editor_property("action")
            if action and action.get_path_name().split(".")[0] in action_paths:
                raise RuntimeError("输入动作仍存在于默认映射 禁止继续删除资产")

        if not unreal.EditorAssetLibrary.save_loaded_asset(context):
            raise RuntimeError("输入映射保存失败")

        return json.dumps({"asset": context.get_path_name(), "removed": removed,
            "remainingCount": len(remaining_default)}, ensure_ascii=False)


    @mcp_tool
    @staticmethod
    def create_channel_sprite_system(channel_path: str, system_path: str) -> str:
        """通过原生 Niagara 图表 API 创建空间通道批量线段光效 拒绝覆盖"""
        from BBBAssetWritePolicy import require_write_access

        channel = unreal.EditorAssetLibrary.load_asset(channel_path)
        if channel is None or not system_path.startswith("/Game/"):
            raise RuntimeError("通道必须存在 系统路径必须位于 Game")

        require_write_access(channel)
        return unreal.BBBNiagaraEditorLibrary.create_channel_sprite_system(channel_path, system_path)

    @mcp_tool
    @staticmethod
    def set_struct_array_object(object_path: str, array_property: str, index: int,
                                object_property: str, class_path: str, properties_json: str = "{}") -> str:
        """为结构体数组的指定元素创建实例化子对象 不影响其它字段"""
        from BBBAssetWritePolicy import require_write_access

        target = unreal.load_object(None, object_path)
        if target is None:
            raise RuntimeError("对象不存在")

        require_write_access(target)
        values = list(target.get_editor_property(array_property))
        if index < 0 or index >= len(values):
            raise RuntimeError("数组下标越界")

        subobject = unreal.new_object(unreal.load_class(None, class_path), outer=target)
        if not unreal.ToolsetLibrary.set_object_properties(subobject, properties_json):
            raise RuntimeError("子对象属性配置失败")

        target.modify()
        values[index].set_editor_property(object_property, subobject)
        target.set_editor_property(array_property, values)
        return subobject.get_path_name()

    @mcp_tool
    @staticmethod
    def inspect_pie_actor_properties(class_path: str, property_paths: list[str]) -> str:
        """只读检查所有 PIE 世界指定 Actor 类型的属性 数组仅返回数量与前三项"""
        actor_class = unreal.load_class(None, class_path)
        results = []
        for world in unreal.EditorLevelLibrary.get_pie_worlds(False):
            actors = unreal.GameplayStatics.get_all_actors_of_class(world, actor_class)
            items = []
            for actor in actors[:3]:
                values = {}
                for path in property_paths:
                    try:
                        value = actor
                        for field in path.split("."):
                            value = value.get_editor_property(field)

                        if isinstance(value, (list, tuple, unreal.Array)):
                            values[path] = {"count": len(value), "sample": [_serialize_value(item) for item in list(value)[:3]]}
                        else:
                            values[path] = _serialize_value(value)
                    except Exception as error:
                        values[path] = {"error": str(error)}
                items.append({"path": actor.get_path_name(), "values": values})
            results.append({"world": world.get_path_name(), "count": len(actors), "actors": items})
        return json.dumps(results, ensure_ascii=False)


    @mcp_tool
    @staticmethod
    def inspect_pie_niagara_system(system_path: str) -> str:
        """只读检查指定系统的 PIE 光效组件与粒子数量"""
        return unreal.BBBNiagaraEditorLibrary.inspect_pie_system(system_path)

    @mcp_tool
    @staticmethod
    def set_niagara_spawn_update_mode(system_path: str, mode: int) -> str:
        """设置原生首帧更新模式 0 跳过首帧更新 1 执行更新 2 插值更新"""
        from BBBAssetWritePolicy import require_write_access

        system = unreal.EditorAssetLibrary.load_asset(system_path)
        if system is None:
            raise RuntimeError("系统资产不存在")

        require_write_access(system)
        return unreal.BBBNiagaraEditorLibrary.set_spawn_update_mode(system_path, mode)


    @mcp_tool
    @staticmethod
    def open_projectile_preview() -> str:
        """/** @return 打开项目子弹表现预览并返回窗口状态 */"""
        return unreal.BBBProjectilePreviewLibrary.open_preview()

    @mcp_tool
    @staticmethod
    def inspect_projectile_preview() -> str:
        """/** @return 读取项目子弹表现预览窗口及数据通道状态 */"""
        return unreal.BBBProjectilePreviewLibrary.inspect_preview()

    @mcp_tool
    @staticmethod
    def inspect_niagara_graphs(system_path: str) -> str:
        """只读导出系统内节点引脚与连接"""
        return unreal.BBBNiagaraEditorLibrary.inspect_graphs(system_path)

    @mcp_tool
    @staticmethod
    def inspect_niagara_parameters(system_path: str) -> str:
        """/** @param system_path 系统资产路径 @return 公开参数 快速迭代值与活动图表 */"""
        return unreal.BBBNiagaraEditorLibrary.inspect_parameters(system_path)

    @mcp_tool
    @staticmethod
    def configure_niagara_burst_layer(system_path: str, layer_json: str) -> str:
        """/** @param system_path 自有系统路径 @param layer_json 精灵爆发层参数 @return 编译与保存结果 */"""
        from BBBAssetWritePolicy import require_write_access
        system = unreal.load_asset(system_path)
        if not isinstance(system, unreal.NiagaraSystem):
            raise RuntimeError('目标不是 Niagara 系统')
        require_write_access(system)
        return unreal.BBBNiagaraEditorLibrary.configure_burst_sprite_layer(system_path, layer_json)

    @mcp_tool
    @staticmethod
    def configure_niagara_particle_stage(system_path: str, emitter_name: str, stage_json: str) -> str:
        """
        /**
         * @param system_path\t自有系统路径
         * @param emitter_name\t现有发射器名称
         * @param stage_json\t完整粒子阶段描述
         * @return 原位替换 编译和保存结果
         */
        """
        from BBBAssetWritePolicy import require_write_access
        system = unreal.load_asset(system_path)
        if not system_path.startswith('/Game/_Project/') or not isinstance(system, unreal.NiagaraSystem):
            raise RuntimeError('目标必须为自有 Niagara 系统')
        require_write_access(system)
        result = unreal.BBBNiagaraEditorLibrary.configure_particle_stage(system_path, emitter_name, stage_json)
        if result.startswith('失败'):
            raise RuntimeError(result)
        return result

    @mcp_tool
    @staticmethod
    def configure_niagara_parameters(system_path: str, changes_json: str) -> str:
        """/** @param system_path 自有系统路径 @param changes_json 存储 名称与结构文本数组 @return 保存后参数回读 */"""
        from BBBAssetWritePolicy import require_write_access
        system = unreal.load_asset(system_path)
        if not isinstance(system, unreal.NiagaraSystem):
            raise RuntimeError('目标不是 Niagara 系统')
        require_write_access(system)
        return unreal.BBBNiagaraEditorLibrary.configure_parameters(system_path, changes_json)

    @mcp_tool
    @staticmethod
    def set_niagara_pin_default(system_path: str, node_path: str, pin_name: str, value: str) -> str:
        """修改系统内未连接引脚默认值并保存"""
        from BBBAssetWritePolicy import require_write_access

        system = unreal.EditorAssetLibrary.load_asset(system_path)
        if system is None or not node_path.startswith(system.get_path_name() + ":"):
            raise RuntimeError("节点必须属于指定系统")

        require_write_access(system)
        return unreal.BBBNiagaraEditorLibrary.set_pin_default(node_path, pin_name, value)


    @mcp_tool
    @staticmethod
    def bind_niagara_channel_reader(system_path: str, channel_path: str) -> str:
        """将共享通道读取器绑定到发射器参数并保存"""
        from BBBAssetWritePolicy import require_write_access

        system = unreal.EditorAssetLibrary.load_asset(system_path)
        if system is None:
            raise RuntimeError("系统不存在")

        require_write_access(system)
        return unreal.BBBNiagaraEditorLibrary.bind_channel_reader(system_path, channel_path)

    @mcp_tool
    @staticmethod
    def set_niagara_channel_reader_frame_mode(system_path: str, read_current_frame: bool) -> str:
        """
        /**
         * 设置系统内通道读取帧并编译保存 拒绝覆盖未保存改动
         * @param system_path		系统资产路径
         * @param read_current_frame	是否读取当前帧
         * @return 编译与保存结果
         */
        """
        from BBBAssetWritePolicy import require_write_access

        if unreal.EditorLevelLibrary.get_pie_worlds(False):
            raise RuntimeError("PIE 期间禁止修改光效读取帧")

        system = unreal.EditorAssetLibrary.load_asset(system_path)
        if not isinstance(system, unreal.NiagaraSystem):
            raise RuntimeError("资产不是 Niagara 系统")

        dirty_packages = unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()
        system_package_path = system.get_path_name().split(".", 1)[0]
        if system_package_path in {package.get_path_name() for package in dirty_packages}:
            raise RuntimeError("系统存在未保存改动 请先保存")

        require_write_access(system)
        result = unreal.BBBNiagaraEditorLibrary.set_channel_reader_frame_mode(system_path, read_current_frame)
        if result.startswith("失败"):
            raise RuntimeError(result)

        return result

    @mcp_tool
    @staticmethod
    def configure_persistent_projectile_tracer(system_path: str, channel_path: str) -> str:
        """将已有共享子弹系统配置为每颗子弹持续更新同一光段"""
        from BBBAssetWritePolicy import require_write_access

        system = unreal.EditorAssetLibrary.load_asset(system_path)
        channel = unreal.EditorAssetLibrary.load_asset(channel_path)
        if system is None or channel is None:
            raise RuntimeError("子弹光效系统或通道不存在")

        require_write_access(system)
        require_write_access(channel)
        return unreal.BBBNiagaraEditorLibrary.configure_persistent_projectile_tracer(
            system_path, channel_path)



    @mcp_tool
    @staticmethod
    def configure_projectile_tracer_finish(system_path: str, channel_path: str, material_path: str) -> str:
        """
        /**
         * @param system_path	已有持续曳光系统
         * @param channel_path	已有全局槽位通道
         * @param material_path	曳光头尾材质
         * @return 末帧定格与五十毫秒淡出的编译保存结果
         */
        """
        from BBBAssetWritePolicy import require_asset_write

        require_asset_write([system_path, channel_path])
        return unreal.BBBNiagaraEditorLibrary.configure_projectile_tracer_finish(
            system_path, channel_path, material_path)

    @mcp_tool
    @staticmethod
    def configure_projectile_impact_system(channel_path: str, system_path: str, material_path: str) -> str:
        """
        /**
         * @param channel_path	命中通道路径
         * @param system_path	创建或重建的系统路径
         * @param material_path	反馈粒子材质
         * @return 硬表面 金属 血肉三类批量反馈的编译保存结果
         */
        """
        from BBBAssetWritePolicy import require_asset_write

        existing = [channel_path]
        destinations = [system_path]
        if unreal.EditorAssetLibrary.does_asset_exist(system_path):
            existing.append(system_path)
            destinations = []
        require_asset_write(existing, destinations)
        return unreal.BBBNiagaraEditorLibrary.configure_projectile_impact_system(
            channel_path, system_path, material_path)

    @mcp_tool
    @staticmethod
    def create_projectile_sprite_material(material_path: str, kind: str) -> str:
        """
        /**
         * @param material_path	新建材质路径
         * @param kind	tracer 为明亮头部与收尖尾部 impact 为软边反馈粒子
         * @return 新材质路径 拒绝覆盖现有资产
         */
        """
        from BBBAssetWritePolicy import require_asset_write

        if kind not in {"tracer", "impact"}:
            raise RuntimeError("材质类型只允许 tracer 或 impact")
        require_asset_write([], [material_path])
        if unreal.EditorAssetLibrary.does_asset_exist(material_path):
            raise RuntimeError("新材质路径已经存在")
        directory, name = material_path.rsplit("/", 1)
        material = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
            name, directory, unreal.Material, unreal.MaterialFactoryNew())
        if material is None:
            raise RuntimeError("材质创建失败")
        material.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
        if kind == "tracer":
            material.set_editor_property("blend_mode", unreal.BlendMode.BLEND_ADDITIVE)
        material.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
        material.set_editor_property("two_sided", True)
        material.set_editor_property("used_with_niagara_sprites", True)
        editing = unreal.MaterialEditingLibrary
        try:
            uv = editing.create_material_expression(material, unreal.MaterialExpressionTextureCoordinate, -700, -150)
            tint = editing.create_material_expression(material, unreal.MaterialExpressionParticleColor, -700, 150)
            custom = editing.create_material_expression(material, unreal.MaterialExpressionCustom, -400, 0)
        except Exception as error:
            raise RuntimeError("材质节点创建失败: " + str(error)) from error
        custom.set_editor_property("description", "曳光头尾" if kind == "tracer" else "软边表面反馈")
        custom.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT4)
        inputs = []
        for name in ("UV", "Tint"):
            value = unreal.CustomInput()
            value.set_editor_property("input_name", name)
            inputs.append(value)
        custom.set_editor_property("inputs", inputs)
        code = "float2 P = UV * 2.0 - 1.0; float Mask = pow(saturate(1.0 - dot(P,P)), 2.0); return float4(Tint.rgb, Tint.a * Mask);"
        if kind == "tracer":
            code = (
                "float Along = saturate(1.0 - UV.y);\n"
                "float X = abs(UV.x - 0.5) * 2.0;\n"
                "float Width = lerp(0.10, 0.65, Along);\n"
                "float Core = 1.0 - smoothstep(Width * 0.12, Width, X);\n"
                "float Halo = pow(saturate(1.0 - X), 4.0) * 0.12;\n"
                "float Head = pow(saturate(1.0 - abs(UV.y - 0.06) / 0.06), 2.0);\n"
                "float End = smoothstep(0.0, 0.035, UV.y) * smoothstep(0.0, 0.12, Along);\n"
                "float Mask = (Core * (0.15 + Along * Along) + Halo) * End;\n"
                "return float4(Tint.rgb * (1.0 + Head * 1.8), Tint.a * Mask);"
            )
        custom.set_editor_property("code", code)
        editing.connect_material_expressions(uv, "", custom, "UV")
        editing.connect_material_expressions(tint, "RGBA", custom, "Tint")
        rgb = editing.create_material_expression(material, unreal.MaterialExpressionComponentMask, -150, -80)
        rgb.set_editor_property("r", True)
        rgb.set_editor_property("g", True)
        rgb.set_editor_property("b", True)
        rgb.set_editor_property("a", False)
        alpha = editing.create_material_expression(material, unreal.MaterialExpressionComponentMask, -150, 80)
        alpha.set_editor_property("r", False)
        alpha.set_editor_property("g", False)
        alpha.set_editor_property("b", False)
        alpha.set_editor_property("a", True)
        connections = [
            editing.connect_material_expressions(custom, "", rgb, ""),
            editing.connect_material_expressions(custom, "", alpha, ""),
            editing.connect_material_property(rgb, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR),
            editing.connect_material_property(alpha, "", unreal.MaterialProperty.MP_OPACITY),
        ]
        if not all(connections):
            raise RuntimeError("粒子材质连接失败")
        editing.recompile_material(material)
        if not unreal.EditorAssetLibrary.save_loaded_asset(material, False):
            raise RuntimeError("粒子材质保存失败")
        return material.get_path_name()

    @mcp_tool
    @staticmethod
    def create_particle_surface_material(material_path: str, kind: str) -> str:
        """
        /**
         * @param material_path\t新建自有材质路径
         * @param kind\t尘土 dust 或不透明碎屑 debris
         * @return 材质编译和保存结果
         */
        """
        from BBBAssetWritePolicy import require_asset_write
        if not material_path.startswith('/Game/_Project/') or kind not in {'dust', 'debris'}:
            raise RuntimeError('需要自有材质路径与 dust 或 debris 类型')
        require_asset_write([], [material_path])
        if unreal.EditorAssetLibrary.does_asset_exist(material_path):
            raise RuntimeError('目标材质已经存在')
        directory, name = material_path.rsplit('/', 1)
        material = unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, directory, unreal.Material, unreal.MaterialFactoryNew())
        if material is None:
            raise RuntimeError('材质创建失败')
        edit = unreal.MaterialEditingLibrary
        material.set_editor_property('two_sided', True)
        material.set_editor_property('used_with_niagara_sprites', kind == 'dust')
        material.set_editor_property('used_with_niagara_mesh_particles', kind == 'debris')
        tint = edit.create_material_expression(material, unreal.MaterialExpressionParticleColor, -600, 0)
        edit.connect_material_property(tint, 'RGB', unreal.MaterialProperty.MP_BASE_COLOR)
        rough = edit.create_material_expression(material, unreal.MaterialExpressionConstant, -300, 250)
        rough.set_editor_property('r', 0.88)
        edit.connect_material_property(rough, '', unreal.MaterialProperty.MP_ROUGHNESS)
        if kind == 'dust':
            material.set_editor_property('blend_mode', unreal.BlendMode.BLEND_TRANSLUCENT)
            uv = edit.create_material_expression(material, unreal.MaterialExpressionTextureCoordinate, -600, -200)
            mask = edit.create_material_expression(material, unreal.MaterialExpressionCustom, -300, -100)
            mask.set_editor_property('output_type', unreal.CustomMaterialOutputType.CMOT_FLOAT1)
            field = unreal.CustomInput()
            field.set_editor_property('input_name', 'UV')
            mask.set_editor_property('inputs', [field])
            mask.set_editor_property('code', '''
float2 p=UV*2-1;
float2 q=p*3.8;
float n=0;
float a=0.55;
for(int k=0;k<4;k++)
{
    float2 i=floor(q);
    float2 f=frac(q);
    f=f*f*(3-2*f);
    float4 h=frac(sin(float4(dot(i,float2(127.1,311.7)),dot(i+float2(1,0),float2(127.1,311.7)),dot(i+float2(0,1),float2(127.1,311.7)),dot(i+1,float2(127.1,311.7))))*43758.5453);
    n+=lerp(lerp(h.x,h.y,f.x),lerp(h.z,h.w,f.x),f.y)*a;
    q=q*2.03+float2(1.7,9.2);
    a*=0.5;
}
float edge=1-length(p+float2(n-0.4,0.15-n*0.25)*0.25);
return saturate(edge*3)*smoothstep(0.18,0.7,n)*0.8;
''')
            edit.connect_material_expressions(uv, '', mask, 'UV')
            multiply = edit.create_material_expression(material, unreal.MaterialExpressionMultiply, -100, -100)
            edit.connect_material_expressions(mask, '', multiply, 'A')
            edit.connect_material_expressions(tint, 'A', multiply, 'B')
            fade = edit.create_material_expression(material, unreal.MaterialExpressionDepthFade, 100, -100)
            fade.set_editor_property('fade_distance_default', 25.0)
            if not edit.connect_material_expressions(multiply, '', fade, 'Opacity'):
                raise RuntimeError('尘土透明度连接失败')
            edit.connect_material_property(fade, '', unreal.MaterialProperty.MP_OPACITY)
        edit.recompile_material(material)
        if not unreal.EditorAssetLibrary.save_loaded_asset(material, False):
            raise RuntimeError('粒子表面材质保存失败')
        return material.get_path_name()



    @mcp_tool
    @staticmethod
    def create_static_mesh_grid_graph(graph_path: str, mesh_paths: list[str], grid_extent: float = 600.0, cell_size: float = 300.0) -> str:
        """
        /**
         * 创建用于静态网格入库验证的平面网格 PCG 图 拒绝覆盖
         * @param graph_path	新建图的 Game 包路径
         * @param mesh_paths	已经入库的静态网格路径
         * @param grid_extent	平面网格半宽 厘米
         * @param cell_size	网格间距 厘米
         * @return 图路径和预计点数
         */
        """
        if unreal.EditorLevelLibrary.get_pie_worlds(False):
            raise RuntimeError("PIE 期间禁止创建验证图")
        if not re.fullmatch(r"/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+", graph_path):
            raise RuntimeError("图路径必须是合法 Game 包路径")
        if unreal.EditorAssetLibrary.does_asset_exist(graph_path):
            raise RuntimeError("验证图已存在 拒绝覆盖")
        if not mesh_paths or len(mesh_paths) > 32 or len(set(mesh_paths)) != len(mesh_paths):
            raise RuntimeError("需要一到三十二个不同静态网格")
        if not math.isfinite(grid_extent) or not math.isfinite(cell_size):
            raise RuntimeError("网格参数必须为有限数值")
        if cell_size <= 0.0 or grid_extent < cell_size:
            raise RuntimeError("网格范围或间距无效")
        points_per_axis = math.floor(2.0 * grid_extent / cell_size)
        expected_points = points_per_axis * points_per_axis
        if expected_points > 256:
            raise RuntimeError("验证图超过二百五十六点安全上限")
        for path in mesh_paths:
            mesh = unreal.EditorAssetLibrary.load_asset(path)
            if not path.startswith("/Game/") or not isinstance(mesh, unreal.StaticMesh):
                raise RuntimeError("输入不是已入库 Game 静态网格: " + path)
        factory_class = unreal.load_class(None, "/Script/PCGEditor.PCGGraphFactory")
        if factory_class is None:
            raise RuntimeError("缺少 PCG 编辑器插件")
        folder, name = graph_path.rsplit("/", 1)
        graph = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
            name, folder, unreal.PCGGraph, unreal.new_object(factory_class))
        if graph is None:
            raise RuntimeError("PCG 图创建失败")
        grid_node, grid_settings = graph.add_node_of_type(unreal.PCGCreatePointsGridSettings)
        grid_settings.set_editor_property("grid_extents", unreal.Vector(grid_extent, grid_extent, 0.0))
        grid_settings.set_editor_property("cell_size", unreal.Vector(cell_size, cell_size, 100.0))
        grid_settings.set_editor_property("coordinate_space", unreal.PCGCoordinateSpace.ORIGINAL_COMPONENT)
        grid_settings.set_editor_property("cull_points_outside_volume", False)
        spawner_node, spawner_settings = graph.add_node_of_type(unreal.PCGStaticMeshSpawnerSettings)
        selector = spawner_settings.get_editor_property("mesh_selector_parameters")
        if not isinstance(selector, unreal.PCGMeshSelectorWeighted):
            raise RuntimeError("默认网格选择器不是加权选择器")
        entries = []
        for path in mesh_paths:
            entry = unreal.PCGMeshSelectorWeightedEntry()
            descriptor = entry.get_editor_property("descriptor")
            descriptor.set_editor_property("static_mesh", unreal.EditorAssetLibrary.load_asset(path))
            entry.set_editor_property("descriptor", descriptor)
            entry.set_editor_property("weight", 1)
            entries.append(entry)
        selector.set_editor_property("mesh_entries", entries)
        grid_node.set_node_position(0, 0)
        spawner_node.set_node_position(400, 0)
        if graph.add_edge(grid_node, "Out", spawner_node, "In") is None:
            raise RuntimeError("PCG 网格到生成节点连线失败")
        if not unreal.EditorAssetLibrary.save_loaded_asset(graph, False):
            unreal.log_error("[BBBPCGValidation]验证图保存失败 " + graph_path)
            raise RuntimeError("验证图保存失败")
        unreal.log("[BBBPCGValidation]已创建图 {} 预计 {} 点".format(graph_path, expected_points))
        return json.dumps({"graph": graph.get_path_name(), "mesh_paths": list(mesh_paths),
            "expected_points": expected_points}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def generate_and_inspect_pcg(actor_path: str, graph_path: str, expected_level: str, generate: bool = False) -> str:
        """
        /**
         * 在指定已签出关卡的 PCG Actor 上生成或只读核验实例
         * @param actor_path	目标 PCG Actor 的完整对象路径
         * @param graph_path	已保存 PCG 图路径
         * @param expected_level	必须匹配的活动关卡包路径
         * @param generate	为真时启动生成 为假时仅回读
         * @return 生成状态 实例数量与网格路径
         */
        """
        from BBBAssetWritePolicy import require_write_access

        if unreal.EditorLevelLibrary.get_pie_worlds(False):
            raise RuntimeError("PIE 期间禁止执行编辑器生成验证")
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        if world.get_path_name().split(".", 1)[0] != expected_level:
            raise RuntimeError("活动关卡与预期不符")
        actor = unreal.find_object(None, actor_path)
        graph = unreal.EditorAssetLibrary.load_asset(graph_path)
        if not isinstance(actor, unreal.Actor) or actor.get_world() != world:
            raise RuntimeError("Actor 不属于目标编辑器世界")
        if not isinstance(graph, unreal.PCGGraph):
            raise RuntimeError("目标不是 PCG 图")
        components = actor.get_components_by_class(unreal.PCGComponent)
        if len(components) != 1:
            raise RuntimeError("Actor 必须恰好包含一个 PCG 组件")
        component = components[0]
        if not generate and component.get_graph() != graph:
            raise RuntimeError("组件使用的 PCG 图与预期不符")

        if generate:
            require_write_access(actor)
            if component.get_editor_property("generated"):
                raise RuntimeError("组件已经生成 拒绝自动重放")
            component.modify()
            component.set_graph(graph)
            from BBBMcpCapabilities import register_activity
            record = {"status": "pending"}
            generated_event = component.get_editor_property("on_pcg_graph_generated_external")
            cancelled_event = component.get_editor_property("on_pcg_graph_cancelled_external")
            def finish_generation(completed_component):
                record["status"] = "completed"
                generated_event.remove_callable(finish_generation)
                cancelled_event.remove_callable(cancel_generation)
            def cancel_generation(cancelled_component):
                record["status"] = "cancelled"
                generated_event.remove_callable(finish_generation)
                cancelled_event.remove_callable(cancel_generation)
            generated_event.add_callable(finish_generation)
            cancelled_event.add_callable(cancel_generation)
            register_activity("pcg:" + component.get_path_name(), lambda: record)
            try:
                component.generate_local(True)
            except Exception:
                record["status"] = "unknown"
                raise
        instances = []
        for mesh_component in actor.get_components_by_class(unreal.InstancedStaticMeshComponent):
            mesh = mesh_component.get_editor_property("static_mesh")
            instances.append({"component": mesh_component.get_path_name(),
                "mesh": mesh.get_path_name() if mesh else None,
                "count": mesh_component.get_instance_count()})
        generated = bool(component.get_editor_property("generated"))
        count = sum(item["count"] for item in instances)
        if not generate and generated and count == 0:
            unreal.log_error("[BBBPCGValidation]生成标记有效但没有网格实例 " + actor_path)
            raise RuntimeError("PCG 生成未产生实例")
        return json.dumps({"actor": actor_path, "graph": graph_path, "generated": generated,
            "instance_count": count, "instances": instances}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def invoke_pie_object_function(object_path: str, function_name: str, arguments_json: str = "[]") -> str:
        """
        /**
         * 调用 PIE 演员或其组件的公开反射函数 不接受资产与编辑器世界
         * @param object_path		PIE 演员或组件路径
         * @param function_name	反射函数名称
         * @param arguments_json	位置参数数组 结构体参数按反射接口传入
         * @return 目标世界与实际返回值 不保存资产
         */
        """
        target = unreal.find_object(None, object_path)
        owner = target
        worlds = unreal.EditorLevelLibrary.get_pie_worlds(False)
        world = None
        while owner is not None:
            if isinstance(owner, unreal.World) and owner in worlds:
                world = owner
                break
            if hasattr(owner, "get_world") and owner.get_world() in worlds:
                world = owner.get_world()
                break
            owner = owner.get_outer()
        if target is None or world is None or object_path.rsplit(".", 1)[-1].startswith("Default__"):
            raise RuntimeError("目标必须是 PIE 世界的演员或其组件")

        arguments = json.loads(arguments_json)
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", function_name) or not isinstance(arguments, list):
            raise RuntimeError("函数名或位置参数数组无效")

        result = target.call_method(function_name, tuple(_function_argument(value) for value in arguments))
        report = {"object": object_path, "world": world.get_path_name(), "function": function_name, "result": _serialize_value(result)}
        unreal.log("[BBBPIEObjectCall] " + object_path + " " + function_name)
        return json.dumps(report, ensure_ascii=False)



    @mcp_tool
    @staticmethod
    def set_scene_actor_collision(expected_level: str, actor_paths: list[str], enabled: bool) -> str:
        """
        /**
         * 通过原生接口同步演员与静态网格组件碰撞状态
         * @param expected_level\t预期关卡路径
         * @param actor_paths\t显式演员路径列表
         * @param enabled\t是否启用 BlockAll 碰撞
         * @return 已处理演员与组件回读值 不自动保存
         */
        """
        from BBBAssetWritePolicy import require_write_access

        if unreal.EditorLevelLibrary.get_pie_worlds(False):
            raise RuntimeError("PIE 期间禁止编辑场景碰撞")

        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        if world.get_path_name().split(".", 1)[0] != expected_level:
            raise RuntimeError("活动关卡不匹配")

        if not actor_paths or len(actor_paths) > 400 or len(set(actor_paths)) != len(actor_paths):
            raise RuntimeError("目标数量或唯一性无效")

        actors = []
        for path in actor_paths:
            actor = unreal.find_object(None, path)
            if not isinstance(actor, unreal.StaticMeshActor) or actor.get_world() != world:
                raise RuntimeError("目标不是当前世界静态网格演员")

            require_write_access(actor)
            actors.append(actor)

        result = []
        for actor in actors:
            actor.modify()
            component = actor.static_mesh_component
            component.modify()
            component.set_collision_profile_name("BlockAll" if enabled else "NoCollision")
            actor.set_actor_enable_collision(enabled)
            result.append({"actor": actor.get_path_name(), "actor_enabled": actor.get_actor_enable_collision(),
                "component_enabled": str(component.get_collision_enabled()),
                "profile": str(component.get_collision_profile_name())})

        unreal.log("[BBBSceneCollision]更新数量 {} 状态 {}".format(len(result), enabled))
        return json.dumps(result)

    @mcp_tool
    @staticmethod
    def configure_static_mesh_surface_collision(mesh_path: str, apply_changes: bool = False) -> str:
        """
        /**
         * 核验并配置静态地表的逐三角形与分段碰撞
         * @param mesh_path\t目标静态网格包路径
         * @param apply_changes\t为真时启用所有分段碰撞并重建网格
         * @return 修改前后复杂度与分段碰撞状态 不自动保存
         */
        """
        from BBBAssetWritePolicy import require_write_access

        if unreal.EditorLevelLibrary.get_pie_worlds(False):
            raise RuntimeError("PIE 期间禁止重建地表碰撞")

        mesh = unreal.EditorAssetLibrary.load_asset(mesh_path)
        if not isinstance(mesh, unreal.StaticMesh):
            raise RuntimeError("目标不是静态网格")

        subsystem = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
        before = []
        for lod in range(mesh.get_num_lods()):
            for section in range(mesh.get_num_sections(lod)):
                before.append({"lod": lod, "section": section,
                    "enabled": subsystem.is_section_collision_enabled(mesh, lod, section)})

        complexity = str(subsystem.get_collision_complexity(mesh))
        if not apply_changes:
            return json.dumps({"mesh": mesh_path, "complexity": complexity, "sections": before})

        require_write_access(mesh)
        mesh.modify()
        body = mesh.get_editor_property("body_setup")
        if body is None:
            raise RuntimeError("网格缺少碰撞设置")

        body.modify()
        body.set_editor_property("collision_trace_flag", unreal.CollisionTraceFlag.CTF_USE_COMPLEX_AS_SIMPLE)
        body.set_editor_property("double_sided_geometry", True)
        for section in before:
            subsystem.enable_section_collision(mesh, True, section["lod"], section["section"])

        subsystem.set_nanite_settings(mesh, subsystem.get_nanite_settings(mesh))
        after = []
        for section in before:
            enabled = subsystem.is_section_collision_enabled(mesh, section["lod"], section["section"])
            if not enabled:
                unreal.log_error("[BBBSurfaceCollision]分段碰撞未生效 " + mesh_path)
                raise RuntimeError("分段碰撞回读失败")

            after.append({"lod": section["lod"], "section": section["section"], "enabled": enabled})

        unreal.log("[BBBSurfaceCollision]已启用地表碰撞 " + mesh_path)
        return json.dumps({"mesh": mesh_path, "previous_complexity": complexity,
            "complexity": str(subsystem.get_collision_complexity(mesh)), "before": before, "sections": after})

    @mcp_tool
    @staticmethod
    def create_static_mesh_points_graph(graph_path: str, mesh_path: str, points_json: str, collision: bool = False) -> str:
        """
        /**
         * 从显式世界变换创建可编辑的 PCG 点集与网格生成图 拒绝覆盖
         * @param graph_path	新建图路径
         * @param mesh_path	已入库静态网格路径
         * @param points_json	包含 location rotation scale 三元数组的点列表 单位厘米与角度
         * @param collision	是否启用实例查询和物理碰撞
         * @return 图路径与预计实例数量
         */
        """
        if unreal.EditorLevelLibrary.get_pie_worlds(False):
            raise RuntimeError("PIE 期间禁止创建点集图")
        if not re.fullmatch(r"/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+", graph_path):
            raise RuntimeError("PCG 图路径无效")
        if unreal.EditorAssetLibrary.does_asset_exist(graph_path):
            raise RuntimeError("PCG 图已经存在 拒绝覆盖")
        records = json.loads(points_json)
        if isinstance(records, dict):
            source_path = os.path.realpath(records["file"])
            project_path = os.path.realpath(unreal.Paths.project_dir())
            if os.path.commonpath([source_path, project_path]) != project_path or not source_path.endswith(".json"):
                raise RuntimeError("点集文件必须是项目目录内的 JSON")
            with open(source_path, "r", encoding="utf-8-sig") as source:
                manifest = json.load(source)
            records = manifest["pcg_groups"][records["group"]]
        if not isinstance(records, list) or not 1 <= len(records) <= 12000:
            raise RuntimeError("点集数量必须在一到一万二千之间")
        points = []
        for index, record in enumerate(records):
            for key in ("location", "rotation", "scale"):
                values = record[key]
                if not isinstance(values, list) or len(values) != 3:
                    raise RuntimeError("变换必须为三元数组: " + key)
                if not all(isinstance(value, (int, float)) and math.isfinite(value) for value in values):
                    raise RuntimeError("变换必须为有限数字")
            if min(record["scale"]) <= 0.0 or max(record["scale"]) > 100.0:
                raise RuntimeError("缩放必须在零到一百之间")
            point = unreal.PCGPoint()
            transform = unreal.Transform(
                location=unreal.Vector(*record["location"]),
                rotation=unreal.Rotator(pitch=record["rotation"][0], yaw=record["rotation"][1], roll=record["rotation"][2]),
                scale=unreal.Vector(*record["scale"]))
            point.set_editor_property("transform", transform)
            point.set_editor_property("seed", index + 1)
            points.append(point)
        mesh = unreal.EditorAssetLibrary.load_asset(mesh_path)
        if not isinstance(mesh, unreal.StaticMesh):
            raise RuntimeError("点集网格资产无效")
        factory_class = unreal.load_class(None, "/Script/PCGEditor.PCGGraphFactory")
        if factory_class is None:
            raise RuntimeError("PCG 编辑器工厂不可用")
        folder, name = graph_path.rsplit("/", 1)
        graph = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
            name, folder, unreal.PCGGraph, unreal.new_object(factory_class))
        if graph is None:
            raise RuntimeError("点集图创建失败")
        point_node, point_settings = graph.add_node_of_type(unreal.PCGCreatePointsSettings)
        point_settings.set_editor_property("points_to_create", points)
        point_settings.set_editor_property("coordinate_space", unreal.PCGCoordinateSpace.WORLD)
        point_settings.set_editor_property("cull_points_outside_volume", False)
        spawn_node, spawn_settings = graph.add_node_of_type(unreal.PCGStaticMeshSpawnerSettings)
        selector = spawn_settings.get_editor_property("mesh_selector_parameters")
        if not isinstance(selector, unreal.PCGMeshSelectorWeighted):
            raise RuntimeError("默认网格选择器不是加权选择器")
        entry = unreal.PCGMeshSelectorWeightedEntry()
        descriptor = entry.get_editor_property("descriptor")
        descriptor.set_editor_property("static_mesh", mesh)
        body = descriptor.get_editor_property("body_instance")
        body.set_editor_property("collision_enabled",
            unreal.CollisionEnabled.QUERY_AND_PHYSICS if collision else unreal.CollisionEnabled.NO_COLLISION)
        descriptor.set_editor_property("body_instance", body)
        entry.set_editor_property("descriptor", descriptor)
        entry.set_editor_property("weight", 1)
        selector.set_editor_property("mesh_entries", [entry])
        point_node.set_node_position(0, 0)
        spawn_node.set_node_position(400, 0)
        if graph.add_edge(point_node, "Out", spawn_node, "In") is None:
            raise RuntimeError("点集到网格生成器连线失败")
        if not unreal.EditorAssetLibrary.save_loaded_asset(graph, False):
            unreal.log_error("[BBBPCGPoints]图保存失败 " + graph_path)
            raise RuntimeError("PCG 图保存失败")
        unreal.log("[BBBPCGPoints]创建 {} 点数 {}".format(graph_path, len(points)))
        return json.dumps({"graph": graph.get_path_name(), "expected_points": len(points),
            "mesh": mesh_path, "collision": collision}, ensure_ascii=False)


    @mcp_tool
    @staticmethod
    def remove_scene_actors(expected_level: str, actor_paths: list[str], actor_class_path: str, dry_run: bool = True) -> str:
        """
        /**
         * 删除显式列出且精确匹配类型的关卡演员
         * @param expected_level	预期活动关卡
         * @param actor_paths	明确对象路径列表
         * @param actor_class_path	全部目标必须精确匹配的演员类路径
         * @param dry_run	只检查不删除
         * @return 已删除或预览目标
         */
        """
        from BBBAssetWritePolicy import require_write_access

        if unreal.EditorLevelLibrary.get_pie_worlds(False):
            raise RuntimeError("PIE 期间禁止删除场景对象")
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        if world.get_path_name().split(".", 1)[0] != expected_level:
            raise RuntimeError("活动关卡不匹配")
        if not 1 <= len(actor_paths) <= 5000 or len(set(actor_paths)) != len(actor_paths):
            raise RuntimeError("对象路径列表数量或唯一性无效")
        targets = []
        for path in actor_paths:
            actor = unreal.find_object(None, path)
            if not isinstance(actor, unreal.Actor) or actor.get_world() != world:
                raise RuntimeError("对象不属于当前编辑器世界: " + path)
            if actor.get_class().get_path_name() != actor_class_path:
                raise RuntimeError("对象类型不匹配: " + path)
            require_write_access(actor)
            targets.append(actor)
        result = [{"path": actor.get_path_name(), "label": actor.get_actor_label()} for actor in targets]
        if not dry_run:
            subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
            for actor in targets:
                if not subsystem.destroy_actor(actor):
                    unreal.log_error("[BBBSceneBatch]删除失败 " + actor.get_path_name())
                    raise RuntimeError("删除失败 需检查已处理对象")
        unreal.log("[BBBSceneBatch]删除预览={} 数量={}".format(dry_run, len(result)))
        return json.dumps({"dry_run": dry_run, "targets": result}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def spawn_static_mesh_batch(expected_level: str, items_json: str) -> str:
        """
        /**
         * 按完整变换批量创建独立静态网格演员 拒绝重复标签
         * @param expected_level	预期活动关卡
         * @param items_json	含 name mesh location rotation scale 及可选 material folder collision 的列表
         * @return 新演员完整对象路径
         */
        """
        from BBBAssetWritePolicy import require_write_access

        if unreal.EditorLevelLibrary.get_pie_worlds(False):
            raise RuntimeError("PIE 期间禁止批量创建")
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        if world.get_path_name().split(".", 1)[0] != expected_level:
            raise RuntimeError("活动关卡不匹配")
        require_write_access(world)
        items = json.loads(items_json)
        if not isinstance(items, list) or not 1 <= len(items) <= 400:
            raise RuntimeError("批次需要一到四百项")
        subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
        labels = {actor.get_actor_label() for actor in subsystem.get_all_level_actors()}
        meshes = {}
        materials = {}
        for item in items:
            name = item["name"]
            if not isinstance(name, str) or not name or name in labels:
                raise RuntimeError("演员标签为空或重复: " + str(name))
            labels.add(name)
            for key in ("location", "rotation", "scale"):
                values = item[key]
                if not isinstance(values, list) or len(values) != 3:
                    raise RuntimeError("变换必须为三元数组")
                if not all(isinstance(value, (int, float)) and math.isfinite(value) for value in values):
                    raise RuntimeError("变换存在非有限数字")
            if any(value == 0.0 or abs(value) > 10000.0 for value in item["scale"]):
                raise RuntimeError("缩放无效")
            mesh_path = item["mesh"]
            if mesh_path not in meshes:
                mesh = unreal.EditorAssetLibrary.load_asset(mesh_path)
                if not isinstance(mesh, unreal.StaticMesh):
                    raise RuntimeError("网格无效: " + mesh_path)
                meshes[mesh_path] = mesh
            material_path = item.get("material", "")
            if material_path and material_path not in materials:
                material = unreal.EditorAssetLibrary.load_asset(material_path)
                if not isinstance(material, unreal.MaterialInterface):
                    raise RuntimeError("材质无效: " + material_path)
                materials[material_path] = material
        created = []
        for item in items:
            actor = subsystem.spawn_actor_from_class(unreal.StaticMeshActor,
                unreal.Vector(*item["location"]), unreal.Rotator(pitch=item["rotation"][0], yaw=item["rotation"][1], roll=item["rotation"][2]))
            if actor is None:
                unreal.log_error("[BBBSceneBatch]创建失败 " + item["name"])
                raise RuntimeError("创建中途失败 必须核对现有标签")
            actor.set_actor_label(item["name"])
            actor.set_actor_scale3d(unreal.Vector(*item["scale"]))
            actor.set_folder_path(item.get("folder", ""))
            component = actor.static_mesh_component
            component.set_static_mesh(meshes[item["mesh"]])
            material_path = item.get("material", "")
            if material_path:
                for index in range(component.get_num_materials()):
                    component.set_material(index, materials[material_path])
            if not item.get("collision", True):
                component.set_collision_profile_name("NoCollision")
                actor.set_actor_enable_collision(False)
            created.append({"name": item["name"], "actor": actor.get_path_name()})
        unreal.log("[BBBSceneBatch]已创建 {} 个静态网格演员".format(len(created)))
        return json.dumps({"created": created}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def inspect_pie_static_mesh_instances(mesh_path: str) -> str:
        """
        /**
         * 检查指定静态网格的 PIE 物理表现对象
         * @param mesh_path	静态网格资产路径
         * @return 对象数量与物理状态
         */
        """
        mesh = unreal.load_asset(mesh_path)
        if not isinstance(mesh, unreal.StaticMesh):
            raise RuntimeError("物理对象检查需要有效静态网格")
        rows = []
        for world in unreal.EditorLevelLibrary.get_pie_worlds(False):
            for actor in unreal.GameplayStatics.get_all_actors_of_class(world, unreal.Actor):
                for component in actor.get_components_by_class(unreal.StaticMeshComponent):
                    if component.get_editor_property("static_mesh") != mesh:
                        continue
                    parent = component.get_attach_parent()
                    rows.append({"actor": actor.get_path_name(), "component": component.get_path_name(),
                                 "simulatingPhysics": component.is_simulating_physics(),
                                 "velocity": _serialize_value(component.get_physics_linear_velocity()),
                                 "position": _serialize_value(component.get_world_location()),
                                 "attachParent": parent.get_path_name() if parent else None,
                                 "attachSocket": str(component.get_attach_socket_name()),
                                 "remainingLifeSeconds": actor.get_life_span() if isinstance(actor, unreal.StaticMeshActor) else None})
        return json.dumps({"mesh": mesh_path, "count": len(rows), "instances": rows}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def capture_niagara_preview(system_path: str, age_seconds: float, file_name: str) -> str:
        """
        /**
         * 渲染指定 Niagara 系统的固定模拟时刻
         * @param system_path	系统资产路径
         * @param age_seconds	模拟时间
         * @param file_name	输出图像名称
         * @return 图像路径与系统模拟时间
         */
        """
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
        system = unreal.load_asset(system_path)
        if world is None or not isinstance(system, unreal.NiagaraSystem):
            raise RuntimeError("特效截图需要启用渲染的 PIE 世界与有效系统")
        if not math.isfinite(age_seconds) or age_seconds < 0.0 or age_seconds > 5.0:
            raise RuntimeError("特效模拟时间必须在零至五秒之间")
        if os.path.basename(file_name) != file_name or not file_name.endswith(".png"):
            raise RuntimeError("特效截图名称无效")
        directory = os.path.abspath(os.path.join(unreal.Paths.project_saved_dir(), "Diagnostics", "NiagaraCaptures"))
        path = os.path.join(directory, file_name)
        if os.path.exists(path):
            raise RuntimeError("特效截图文件已存在")
        actor = None
        camera = None
        try:
            origin = unreal.Vector(0.0, 0.0, 10000.0)
            actor = unreal.BBBBlueprintEditorLibrary.spawn_transient_pie_actor(
                world, unreal.NiagaraActor, unreal.Transform(location=origin))
            if actor is None:
                raise RuntimeError("特效预览对象创建失败")
            component = actor.get_component_by_class(unreal.NiagaraComponent)
            component.set_asset(system)
            component.activate(True)
            component.advance_simulation(max(1, int(age_seconds * 120.0)), 1.0 / 120.0)
            target = origin + unreal.Vector(15.0, 0.0, 0.0)
            location = target + unreal.Vector(65.0, 90.0, 35.0)
            rotation = unreal.MathLibrary.find_look_at_rotation(location, target)
            camera = unreal.BBBBlueprintEditorLibrary.spawn_transient_pie_actor(
                world, unreal.SceneCapture2D, unreal.Transform(location=location, rotation=rotation))
            if camera is None:
                raise RuntimeError("特效截图相机创建失败")
            capture = camera.capture_component2d
            render_target = unreal.RenderingLibrary.create_render_target2d(
                world, 1024, 1024, unreal.TextureRenderTargetFormat.RTF_RGBA8)
            capture.set_editor_property("texture_target", render_target)
            capture.set_editor_property("capture_source", unreal.SceneCaptureSource.SCS_FINAL_COLOR_LDR)
            capture.set_editor_property("primitive_render_mode", unreal.SceneCapturePrimitiveRenderMode.PRM_USE_SHOW_ONLY_LIST)
            capture.set_editor_property("show_only_actors", [actor])
            capture.set_editor_property("fov_angle", 60.0)
            capture.capture_scene()
            os.makedirs(directory, exist_ok=True)
            unreal.RenderingLibrary.export_render_target(world, render_target, directory, file_name)
            if not os.path.isfile(path) or os.path.getsize(path) < 1024:
                raise RuntimeError("特效截图未产生有效输出")
            return json.dumps({"imagePath": path, "system": system_path, "ageSeconds": age_seconds})
        finally:
            if camera is not None:
                camera.destroy_actor()
            if actor is not None:
                actor.destroy_actor()

    @mcp_tool
    @staticmethod
    def export_skeletal_mesh_source(mesh_path: str, export_name: str, task_name: str) -> str:
        """/** @param mesh_path 已保存的骨骼网格 @param export_name 新的导出目录 @param task_name 临时任务名 @return 原始几何 蒙皮与骨架载体的文件路径 不改写资产 */"""
        if not all(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,95}', value) for value in (export_name, task_name)):
            raise RuntimeError('需要明确的任务与导出目录名')
        mesh = unreal.load_asset(mesh_path)
        if not isinstance(mesh, unreal.SkeletalMesh):
            raise RuntimeError('需要骨骼网格')
        if unreal.EditorLevelLibrary.get_pie_worlds(False):
            raise RuntimeError('PIE期间等待源数据导出')
        dirty = {value.get_path_name() for value in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()}
        if mesh.get_outermost().get_path_name() in dirty:
            raise RuntimeError('源网格存在未保存修改')
        root = os.path.join(unreal.Paths.project_saved_dir(), 'temp', task_name)
        if not root:
            raise RuntimeError('宿主缺少输出目录')
        directory = os.path.abspath(os.path.join(root, export_name))
        if os.path.exists(directory):
            raise RuntimeError('导出目录已存在')
        raw = str(unreal.BBBAnimationGraphEditorLibrary.read_skeletal_mesh_source(mesh))
        if raw.startswith('失败'):
            raise RuntimeError(raw)
        data = json.loads(raw)
        if not data['vertices'] or not data['triangles']:
            raise RuntimeError('没有原始几何')
        os.makedirs(directory)
        source_file = os.path.join(directory, 'MeshSource.json')
        with open(source_file, 'x', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, allow_nan=False)
        reference = {key: data[key] for key in ('mesh', 'bones', 'schemaVersion')}
        reference['boneCount'] = len(data['bones'])
        reference['lod0VertexCount'] = len(data['vertices'])
        reference['skeleton'] = mesh.get_editor_property('skeleton').get_path_name()
        reference_file = os.path.join(directory, 'Skeleton.json')
        with open(reference_file, 'x', encoding='utf-8') as stream:
            json.dump(reference, stream, ensure_ascii=False, allow_nan=False)
        options = unreal.FbxExportOption()
        options.set_editor_properties({'ascii': False, 'force_front_x_axis': True, 'level_of_detail': False,
            'collision': False, 'bake_material_inputs': unreal.FbxMaterialBakeMode.DISABLED})
        task = unreal.AssetExportTask()
        task.set_editor_properties({'object': mesh, 'filename': os.path.join(directory, 'SkeletonCarrier.fbx'),
            'exporter': unreal.SkeletalMeshExporterFBX(), 'options': options, 'automated': True,
            'prompt': False, 'replace_identical': False, 'write_empty_files': False})
        if not unreal.Exporter.run_asset_export_task(task):
            raise RuntimeError('骨架载体导出失败')
        return json.dumps({'directory': directory, 'source': source_file, 'skeleton': reference_file,
            'vertices': len(data['vertices']), 'triangles': len(data['triangles']), 'boneCount': len(data['bones'])}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def export_skeletal_mesh_fbx(mesh_path: str, export_name: str, task_name: str = "", include_lods: bool = False) -> str:
        """
        /**
         * 导出骨骼蒙皮网格和参考姿势供离线动画制作 拒绝覆盖现有交付目录
         * @param mesh_path		骨骼网格资产路径
         * @param export_name		Saved Exports 下的新目录名称
         * @param task_name		本次临时制作任务名 指定后写入 Saved/temp/任务名/导出名
         * @param include_lods		是否导出全部真实档位供离线密度制作
         * @return FBX 与骨骼清单路径及导出统计
         */
        """
        def fail(message):
            unreal.log_error("[BBB][SkeletalExport] " + message)
            raise RuntimeError(message)

        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", export_name):
            fail("导出目录名称必须使用字母数字下划线或连字符")

        if "-nullrhi" in unreal.SystemLibrary.get_command_line().lower():
            fail("UE 骨骼 FBX 导出需要渲染宿主 请关闭 NullRHI 后再调用")

        if unreal.EditorLevelLibrary.get_pie_worlds(False):
            fail("PIE 期间禁止导出参考网格")

        mesh = unreal.load_asset(mesh_path)
        if not isinstance(mesh, unreal.SkeletalMesh):
            fail("目标不是骨骼网格 " + mesh_path)

        package_path = mesh.get_path_name().split(".", 1)[0]
        dirty_paths = {item.get_path_name() for item in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()}
        skeleton = mesh.get_editor_property("skeleton")
        if skeleton is None:
            fail("目标网格缺少骨骼")

        if package_path in dirty_paths or skeleton.get_path_name().split(".", 1)[0] in dirty_paths:
            fail("目标网格或骨骼存在未保存改动")

        if task_name and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", task_name):
            fail("任务目录名称必须使用字母数字下划线或连字符")
        directory = os.path.abspath(os.path.join(unreal.Paths.project_saved_dir(), "Exports", export_name))
        if task_name:
            directory = os.path.abspath(os.path.join(unreal.Paths.project_saved_dir(), "temp", task_name, export_name))
        if os.path.exists(directory):
            fail("交付目录已经存在 " + directory)

        subsystem = unreal.get_editor_subsystem(unreal.SkeletalMeshEditorSubsystem)
        reference = unreal.AnimPoseExtensions.get_reference_pose(skeleton)
        component = unreal.new_object(unreal.SkeletalMeshComponent)
        component.set_skeletal_mesh_asset(mesh)
        bones = []
        for bone_index in range(component.get_num_bones()):
            bone_name = component.get_bone_name(bone_index)
            poses = {}
            for label, space in (("local", unreal.AnimPoseSpaces.LOCAL), ("component", unreal.AnimPoseSpaces.WORLD)):
                pose = reference.get_ref_bone_pose(bone_name, space)
                poses[label] = {
                    "position": [pose.translation.x, pose.translation.y, pose.translation.z],
                    "rotation": [pose.rotation.x, pose.rotation.y, pose.rotation.z, pose.rotation.w],
                    "scale": [pose.scale3d.x, pose.scale3d.y, pose.scale3d.z],
                }
            bones.append({"name": str(bone_name), "parent": str(subsystem.get_bone_parent(mesh, bone_name)), **poses})

        options = unreal.FbxExportOption()
        options.set_editor_properties({
            "ascii": False,
            "fbx_export_compatibility": unreal.FbxExportCompatibility.FBX_2013,
            "force_front_x_axis": True,
            "level_of_detail": include_lods,
            "collision": False,
            "export_morph_targets": True,
            "bake_material_inputs": unreal.FbxMaterialBakeMode.DISABLED,
        })
        os.makedirs(directory)
        fbx_path = os.path.join(directory, "Reference.fbx")
        task = unreal.AssetExportTask()
        task.set_editor_properties({
            "object": mesh,
            "filename": fbx_path,
            "exporter": unreal.SkeletalMeshExporterFBX(),
            "options": options,
            "automated": True,
            "prompt": False,
            "replace_identical": False,
            "write_empty_files": False,
        })
        if not unreal.Exporter.run_asset_export_task(task):
            fail("官方 FBX 导出器失败 " + str(list(task.get_editor_property("errors"))))

        if not os.path.isfile(fbx_path) or os.path.getsize(fbx_path) < 1024:
            fail("导出器未产生有效 FBX")

        with open(fbx_path, "rb") as source:
            if source.read(23) != b"Kaydara FBX Binary  \x00\x1a\x00":
                fail("导出结果不是 Blender 可读取的二进制 FBX")

        report = {
            "schemaVersion": 1,
            "mesh": mesh.get_path_name(),
            "skeleton": skeleton.get_path_name(),
            "engineVersion": unreal.SystemLibrary.get_engine_version(),
            "coordinateSystem": "UE left-handed X forward Y right Z up",
            "positionUnit": "centimeter",
            "rotationFormat": "quaternion XYZW",
            "componentSpace": "mesh reference pose space",
            "boneCount": len(bones),
            "lod0VertexCount": subsystem.get_num_verts(mesh, 0),
            "bones": bones,
        }
        from VerifySkeletalMeshFbx import inspect_fbx

        verification = inspect_fbx(fbx_path, report)
        exported_names = verification.pop("exportedBoneNames")
        for bone in bones:
            bone["fbxName"] = exported_names[bone["name"].casefold()]
        report["fbxVerification"] = verification
        json_path = os.path.join(directory, "Skeleton.json")
        with open(json_path, "x", encoding="utf-8") as output:
            json.dump(report, output, ensure_ascii=False, indent=4, allow_nan=False)

        result = {"directory": directory, "fbx": fbx_path, "skeletonJson": json_path, "boneCount": len(bones), "vertexCount": report["lod0VertexCount"]}
        unreal.log("[BBB][SkeletalExport] " + json.dumps(result, ensure_ascii=False))
        return json.dumps(result, ensure_ascii=False)


    @mcp_tool
    @staticmethod
    def import_font_faces(requests_json: str) -> str:
        """/** @param requests_json\t明确字体源与新目标包 @return\t永久内联字体导入结果 */"""
        from BBBFontFaceImport import import_font_faces
        return import_font_faces(requests_json)

    @mcp_tool
    @staticmethod
    def rebind_asset_import_sources(requests_json: str) -> str:
        """
        /**
         * @param requests_json\t每项提供 asset 资产和 source 永久源文件路径
         * @return\t逐项保存的资产及源文件 不重新导入或修改内容
         */
        """
        from BBBAssetWritePolicy import require_write_access

        requests = json.loads(requests_json)
        if not isinstance(requests, list) or not 1 <= len(requests) <= 100:
            raise RuntimeError("源文件绑定请求必须为一至一百项")
        prepared = []
        for request in requests:
            source = os.path.realpath(request["source"])
            if not os.path.isfile(source):
                raise RuntimeError("永久源文件必须确实存在")
            asset = unreal.EditorAssetLibrary.load_asset(request["asset"])
            if asset is None:
                raise RuntimeError("需要绑定源文件的资产不存在")
            data = asset.get_editor_property("asset_import_data")
            if data is None:
                raise RuntimeError("目标没有导入数据")
            prepared.append((asset, data, source))
        results = []
        for asset, data, source in prepared:
            require_write_access(asset)
            asset.modify()
            data.scripted_add_filename(source, 0, "")
            if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
                raise RuntimeError("源文件绑定保存失败")
            results.append({"asset": asset.get_path_name(), "source": source})
        return json.dumps(results, ensure_ascii=False)


    @mcp_tool
    @staticmethod
    def dispatch_slate_key(key_name: str, pressed: bool) -> bool:
        """
        /**
         * 向当前聚焦控件分别发送按下与松开 用于持续按键操作
         * @param key_name\t引擎按键名称 如 Tab 或 Two
         * @param pressed\t是否按下 松开须显式调用
         * @return\t有效按键是否发送 不修改持久配置
         */
        """
        return unreal.BBBAssetThumbnailEditorLibrary.dispatch_slate_key(key_name, pressed)


    @mcp_tool
    @staticmethod
    def activate_slate_button(label: str) -> bool:
        """
        /**
         * 直接执行唯一可用文本按钮的点击委托 不移动系统光标或激活窗口
         * @param label\t按钮内的完整文本 多个匹配时拒绝执行
         * @return\t是否执行 不改变系统焦点
         */
        """
        return unreal.BBBAssetThumbnailEditorLibrary.activate_slate_button(label)


    @mcp_tool
    @staticmethod
    def inspect_material_statistics(asset_paths: list[str]) -> str:
        """
        /**
         * 读取当前渲染平台的代表着色器统计 不修改或保存资产 可能等待着色器编译
         * @param asset_paths	Game 目录下明确的材质或材质实例包路径 每次一至三十二项
         * @return 平台信息 统计可用性与每项材质成本 无渲染或不完整统计不作为成本
         */
        """
        if isinstance(asset_paths, unreal.Array):
            asset_paths = list(asset_paths)

        if not isinstance(asset_paths, list) or not 1 <= len(asset_paths) <= 32:
            raise RuntimeError("材质统计需要一至三十二个明确资产路径")

        if any(not isinstance(path, str) for path in asset_paths):
            raise RuntimeError("材质资产路径必须为字符串")

        if len(set(asset_paths)) != len(asset_paths):
            raise RuntimeError("材质统计拒绝重复资产路径")

        if any(
            re.fullmatch(r"/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+", path) is None
            for path in asset_paths
        ):
            raise RuntimeError("材质统计只接受明确的 Game 包路径")

        materials = []

        for path in asset_paths:
            material = unreal.load_asset(path)

            if not isinstance(material, unreal.MaterialInterface):
                raise RuntimeError("目标不是材质或材质实例: " + path)

            materials.append(material)

        null_rhi = "-nullrhi" in unreal.SystemLibrary.get_command_line().lower().split()
        platform = str(unreal.GameplayStatics.get_platform_name() or "unknown")
        names = [
            "num_vertex_shader_instructions",
            "num_pixel_shader_instructions",
            "num_samplers",
            "num_vertex_texture_samples",
            "num_pixel_texture_samples",
            "num_virtual_texture_samples",
            "num_uv_scalars",
            "num_interpolator_scalars",
        ]
        results = []

        for material in materials:
            item = {
                "assetPath": material.get_path_name(),
                "classPath": material.get_class().get_path_name(),
                "statisticsAvailable": False,
                "statistics": None,
                "unavailableReason": "NULL_RHI",
            }

            if null_rhi:
                results.append(item)
                continue

            statistics = unreal.MaterialEditingLibrary.get_statistics(material)
            values = {
                name: int(statistics.get_editor_property(name))
                for name in names
            }
            available = (
                values["num_vertex_shader_instructions"] > 0
                and values["num_pixel_shader_instructions"] > 0
                and all(value >= 0 for value in values.values())
            )

            if not available:
                item["unavailableReason"] = "REPRESENTATIVE_SHADER_STATISTICS_INCOMPLETE"
                unreal.log_warning(
                    "[BBBMaterialStatistics] 代表着色器统计不完整 不作为零成本: "
                    + material.get_path_name()
                )
                results.append(item)
                continue

            item["statisticsAvailable"] = True
            item["statistics"] = values
            item["unavailableReason"] = None
            results.append(item)

        return json.dumps(
            {
                "readOnly": True,
                "engineVersion": unreal.SystemLibrary.get_engine_version(),
                "platform": platform,
                "shaderPlatform": "unknown",
                "featureLevel": "unknown",
                "nullRHI": null_rhi,
                "mayWaitForShaderCompilation": not null_rhi,
                "assets": results,
            },
            ensure_ascii=False,
        )


    @mcp_tool
    @staticmethod
    def sample_skeletal_mesh_surface(mesh_path: str, animation_path: str, time_seconds: float,
                                     selected_bones: list[str], minimum_weight: float,
                                     material_indices: list[int], output_name: str,
                                     local_rotations_json: str = '{}') -> str:
        """只读采样明确姿势的真实蒙皮表面 输出至任务临时目录"""
        import BBBGripGeometryTools

        return BBBGripGeometryTools.sample_surface(
            mesh_path, animation_path, time_seconds, selected_bones, minimum_weight,
            material_indices, output_name, local_rotations_json)

    @mcp_tool
    @staticmethod
    def audit_hand_pose_layer(mesh_path: str, base_animation_path: str, grip_animation_path: str,
                             base_path: str, interface_path: str, layer_name: str, alphas: list[float]) -> str:
        """/** @param mesh_path 实际网格 @param base_animation_path 输入动作 @param grip_animation_path 握姿 @param base_path 正式层 @param interface_path 层接口 @param layer_name 层名称 @param alphas 混合权重 @return 临时预览世界真实求值与逐骨误差 */"""
        from BBBHandPoseLayerTools import audit_hand_pose_layer
        return json.dumps(audit_hand_pose_layer(mesh_path, base_animation_path, grip_animation_path,
                                               base_path, interface_path, layer_name, alphas), ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def sample_hand_handling_surface(mesh_path: str, main_path: str, base_path: str, interface_path: str,
                                      animation_path: str, grip_path: str, time_seconds: float,
                                      right_hand_offset: list[float], equipment_enabled: bool,
                                      left_grip_alpha: float, right_grip_alpha: float,
                                      selected_bones: list[str], minimum_selected_weight: float,
                                      material_indices: list[int]) -> str:
        """/** @param mesh_path 实际网格 @param main_path 主实例类型 @param base_path 正式基础层 @param interface_path 正式接口 @param animation_path 动作 @param grip_path 握姿 @param time_seconds 秒数 @param right_hand_offset 俯仰偏航滚转 @param equipment_enabled 装备快照 @param left_grip_alpha 左指权重 @param right_grip_alpha 右指权重 @param selected_bones 表面骨骼 @param minimum_selected_weight 选取阈值 @param material_indices 材质筛选 @return 实际正式层求值和原生蒙皮 无 PIE */"""
        from BBBHandPoseLayerTools import sample_hand_handling_surface
        return json.dumps(sample_hand_handling_surface(mesh_path, main_path, base_path, interface_path,
            animation_path, grip_path, time_seconds, right_hand_offset, equipment_enabled,
            left_grip_alpha, right_grip_alpha, selected_bones, minimum_selected_weight, material_indices), ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def configure_right_hand_grip_rotation(base_path: str, child_layer_paths: list[str], main_path: str,
                                           graph_name: str, before_node_guid: str) -> str:
        """/** @param base_path 基础层 @param child_layer_paths 明确继承层 @param main_path 主图 @param graph_name 骨骼控制图 @param before_node_guid 已有瞄准节点 @return 原生右腕增量配置与全部编译保存结果 */"""
        from BBBHandPoseLayerTools import configure_right_hand_grip_rotation
        return json.dumps(configure_right_hand_grip_rotation(base_path, child_layer_paths, main_path,
                                                            graph_name, before_node_guid), ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def configure_hand_pose_layer(main_path: str, base_path: str, interface_path: str,
                                  child_layer_paths: list[str], old_layer_name: str,
                                  layer_name: str, before_layer_name: str, grip_getter_name: str,
                                  left_disable_curve: str, right_disable_curve: str,
                                  left_finger_roots: list[str], right_finger_roots: list[str]) -> str:
        """定向配置共享双手握姿层并在全部目标编译回读后保存"""
        import BBBHandPoseLayerTools

        result = BBBHandPoseLayerTools.configure_hand_pose_layer(
            main_path, base_path, interface_path, child_layer_paths, old_layer_name,
            layer_name, before_layer_name, grip_getter_name, left_disable_curve,
            right_disable_curve, left_finger_roots, right_finger_roots)
        return json.dumps(result, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def inspect_mesh_lod_statistics(mesh_paths: list[str]) -> str:
        """
        /**
         * 只读检查明确网格的各渲染档几何与材质槽
         * @param mesh_paths	一至八个明确网格包路径
         * @return 各档三角面 顶点 区段与材质槽 JSON
         */
        """
        if isinstance(mesh_paths, unreal.Array):
            mesh_paths = list(mesh_paths)

        if not isinstance(mesh_paths, list) or not 1 <= len(mesh_paths) <= 8:
            raise RuntimeError('网格统计需要一至八个明确路径')
        if any(not isinstance(path, str) or re.fullmatch(r'/Game/(?:[\w-]+/)*[\w-]+', path) is None for path in mesh_paths):
            raise RuntimeError('网格统计只接受明确的 Game 包路径')
        if len(set(mesh_paths)) != len(mesh_paths):
            raise RuntimeError('网格统计拒绝重复路径')

        assets = []
        for path in mesh_paths:
            asset = unreal.load_asset(path)
            if not isinstance(asset, (unreal.SkeletalMesh, unreal.StaticMesh)):
                raise RuntimeError('目标不是静态或骨骼网格: ' + path)
            assets.append((path, asset))
        dirty = {package.get_path_name() for package in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()}
        for path, asset in assets:
            if asset.get_outermost().get_path_name() in dirty:
                raise RuntimeError('目标网格存在未保存修改: ' + path)

        subsystem = unreal.get_editor_subsystem(unreal.SkeletalMeshEditorSubsystem)
        rows = []
        for path, asset in assets:
            skeletal = isinstance(asset, unreal.SkeletalMesh)
            count = subsystem.get_lod_count(asset) if skeletal else asset.get_num_lods()
            if count < 1:
                raise RuntimeError('目标网格没有有效渲染档: ' + path)
            materials = asset.get_editor_property('materials' if skeletal else 'static_materials')
            slots = []
            for index, material in enumerate(materials):
                interface = material.get_editor_property('material_interface')
                slots.append({'index': index, 'name': str(material.get_editor_property('material_slot_name')),
                              'material': interface.get_path_name() if interface else None})
            native_lods, native_reason = {}, None
            if skeletal:
                library = getattr(unreal, 'BBBBlueprintEditorLibrary', None)
                inspector = getattr(library, 'inspect_skeletal_mesh_render_data', None)
                if not callable(inspector):
                    native_reason = 'RENDER_INSPECTOR_UNAVAILABLE'
                else:
                    try:
                        native = json.loads(str(inspector([asset])))['meshes'][0]
                        native_reason = native.get('unavailableReason')
                        native_lods = {row['lod']: row for row in native['lods']}
                    except (KeyError, IndexError, TypeError, ValueError) as error:
                        native_reason = 'RENDER_INSPECTION_FAILED: ' + str(error)
            lods = []
            for index in range(count):
                sections = subsystem.get_num_sections(asset, index) if skeletal else asset.get_num_sections(index)
                vertices = subsystem.get_num_verts(asset, index) if skeletal else asset.get_num_vertices(index)
                if sections < 0 or vertices < 0:
                    raise RuntimeError('渲染档区段或顶点数量无效: ' + path + ' LOD ' + str(index))
                if skeletal:
                    triangles, reason = None, native_reason
                    section_slots = [subsystem.get_lod_material_slot(asset, index, section) for section in range(sections)]
                    native_lod = native_lods.get(index)
                    if reason is None and native_lod is None:
                        reason = 'RENDER_LOD_UNAVAILABLE'
                    if reason is None and (native_lod['renderVertices'] != vertices or len(native_lod['sections']) != sections):
                        reason = 'RENDER_LOD_MISMATCH'
                    if reason is None:
                        triangles = native_lod['triangles']
                else:
                    triangles = asset.get_num_triangles(index)
                    reason = None
                    section_slots = None
                lods.append({'lod': index, 'triangles': triangles, 'triangleUnavailableReason': reason,
                             'renderVertices': vertices, 'sections': sections, 'sectionMaterialSlots': section_slots,
                             'uvChannels': native_lod.get('uvChannels') if skeletal and reason is None else None})
            rows.append({'asset': path, 'type': 'SkeletalMesh' if skeletal else 'StaticMesh',
                         'materialSlots': slots, 'lods': lods})
        return json.dumps({'readOnly': True, 'geometrySource': 'RenderData', 'meshes': rows}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def inspect_skeletal_mesh_skinning(mesh_paths: list[str]) -> str:
        """
        /**
         * 只读检查网格实际参考骨架与零级源顶点权重 不提交或保存修改
         * @param mesh_paths	Game 目录下明确的骨骼网格包路径 每次一至八项
         * @return 父空间参考姿势与按零级源顶点编号排列的完整原始权重 缺插件明确不可用
         */
        """
        if isinstance(mesh_paths, unreal.Array):
            mesh_paths = list(mesh_paths)

        if not isinstance(mesh_paths, list) or not 1 <= len(mesh_paths) <= 8:
            raise RuntimeError("蒙皮检查需要一至八个明确网格路径")

        if any(not isinstance(path, str) for path in mesh_paths):
            raise RuntimeError("骨骼网格路径必须为字符串")

        if len(set(mesh_paths)) != len(mesh_paths):
            raise RuntimeError("蒙皮检查拒绝重复网格路径")

        if any(
            re.fullmatch(r"/Game/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+", path) is None
            for path in mesh_paths
        ):
            raise RuntimeError("蒙皮检查只接受明确的 Game 包路径")

        meshes = []

        for path in mesh_paths:
            mesh = unreal.load_asset(path)

            if not isinstance(mesh, unreal.SkeletalMesh):
                raise RuntimeError("目标不是骨骼网格: " + path)

            skeleton = mesh.get_editor_property("skeleton")

            if skeleton is None:
                raise RuntimeError("目标骨骼网格缺少骨架: " + path)

            meshes.append((mesh, skeleton))

        dirty_paths = {
            package.get_path_name()
            for package in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()
        }

        for mesh, skeleton in meshes:
            if mesh.get_outermost().get_path_name() in dirty_paths:
                raise RuntimeError("目标网格存在未保存修改 拒绝蒙皮检查: " + mesh.get_path_name())

        modifier_classes = {
            "SkeletonModifier": getattr(unreal, "SkeletonModifier", None),
            "SkinWeightModifier": getattr(unreal, "SkinWeightModifier", None),
        }
        missing = [
            name for name, definition in modifier_classes.items()
            if not callable(definition)
        ]

        if missing:
            unreal.log_warning("[BBBSkinningInspection] 缺少官方蒙皮检查类: " + ", ".join(missing))
            return json.dumps(
                {
                    "readOnly": True,
                    "supported": False,
                    "unavailableReason": "SKELETAL_MESH_MODIFIERS_UNAVAILABLE",
                    "missingClasses": missing,
                    "meshes": None,
                },
                ensure_ascii=False,
            )

        results = []

        for mesh, skeleton in meshes:
            reference = modifier_classes["SkeletonModifier"]()

            if not reference.set_skeletal_mesh(mesh):
                raise RuntimeError("网格参考骨架读取失败: " + mesh.get_path_name())

            weights_modifier = modifier_classes["SkinWeightModifier"]()

            if not weights_modifier.set_skeletal_mesh(mesh):
                raise RuntimeError("网格零级源权重读取失败: " + mesh.get_path_name())

            bone_names = list(reference.get_all_bone_names())

            if not bone_names:
                raise RuntimeError("网格实际参考骨架为空: " + mesh.get_path_name())

            vertex_count = int(weights_modifier.get_num_vertices())

            if vertex_count <= 0:
                raise RuntimeError("网格零级源顶点数量无效: " + mesh.get_path_name())

            bones = []

            for name in bone_names:
                pose = reference.get_bone_transform(name, False)
                parent = str(reference.get_parent_name(name))

                if parent in {"", "None"}:
                    parent = None

                bones.append(
                    {
                        "name": str(name),
                        "parent": parent,
                        "local": {
                            "position": [pose.translation.x, pose.translation.y, pose.translation.z],
                            "rotation": [pose.rotation.x, pose.rotation.y, pose.rotation.z, pose.rotation.w],
                            "scale": [pose.scale3d.x, pose.scale3d.y, pose.scale3d.z],
                        },
                    }
                )

            weights = {}

            for vertex_id in range(vertex_count):
                weights[str(vertex_id)] = {
                    str(name): float(weight)
                    for name, weight in weights_modifier.get_vertex_weights(vertex_id).items()
                }

            results.append(
                {
                    "mesh": mesh.get_path_name(),
                    "skeleton": skeleton.get_path_name(),
                    "vertexCount": vertex_count,
                    "boneCount": len(bones),
                    "bones": bones,
                    "weights": weights,
                }
            )

        return json.dumps(
            {
                "readOnly": True,
                "supported": True,
                "lodIndex": 0,
                "vertexIdSpace": "LOD0 MeshDescription",
                "referencePoseSpace": "mesh local parent space",
                "positionUnit": "centimeter",
                "rotationFormat": "quaternion XYZW",
                "meshes": results,
            },
            ensure_ascii=False,
            allow_nan=False,
        )






    @mcp_tool
    @staticmethod
    def configure_action_montage(asset_path: str, sequence_paths: list[str], start_times: list[float], end_times: list[float], play_rates: list[float], loop_index: int = -1, blend_in: float = 0.12, blend_out: float = 0.16) -> str:
        """
        /**
         * 配置自有 UpperBody 动作片段和真正的循环区段 保留独立通知轨道
         * @param asset_path\t明确的自有蒙太奇
         * @param sequence_paths\t同骨架的片段序列
         * @param start_times\t每段源动画起点
         * @param end_times\t每段源动画终点
         * @param play_rates\t每段正向播放速度
         * @param loop_index\t循环片段索引 负一表示无循环
         * @param blend_in\t进入混合时间
         * @param blend_out\t结束混合时间
         * @return 保存后的片段 区段与总时长
         */
        """
        from BBBAssetWritePolicy import require_write_access
        montage = unreal.load_asset(asset_path)
        if not asset_path.startswith('/Game/_Project/') or not isinstance(montage, unreal.AnimMontage):
            raise RuntimeError('必须提供自有蒙太奇')
        count = len(sequence_paths)
        if not 1 <= count <= 16 or any(len(values) != count for values in [start_times, end_times, play_rates]) or not -1 <= loop_index < count:
            raise RuntimeError('动作片段数组或循环索引无效')
        values = start_times + end_times + play_rates + [blend_in, blend_out]
        if any(not math.isfinite(value) for value in values) or min(blend_in, blend_out) < 0:
            raise RuntimeError('时序含非法数值')
        sources = [unreal.load_asset(path) for path in sequence_paths]
        require_write_access(montage)
        result = json.loads(unreal.BBBAssetRepairEditorLibrary.configure_action_montage(montage, sources, start_times, end_times, play_rates, loop_index, blend_in, blend_out))
        if not result.get('success'):
            raise RuntimeError('原生蒙太奇配置失败 ' + str(result))
        if not unreal.EditorAssetLibrary.save_loaded_asset(montage, False):
            raise RuntimeError('蒙太奇保存失败')
        result.update({'asset': asset_path, 'sequences': list(sequence_paths), 'saved': True})
        return json.dumps(result)

    @mcp_tool
    @staticmethod
    def apply_skeletal_mesh_weights(mesh_path: str, weights_file: str, dry_run: bool = True) -> str:
        """
        /**
         * 按源顶点编号替换单级骨骼网格的局部权重 保存前逐点核对整张网格
         * @param mesh_path		明确的 Game 骨骼网格包路径
         * @param weights_file	项目 Saved/temp 任务目录中的权重清单绝对路径
         * @param dry_run		仅在独立修改器内预检 默认不提交
         * @return 核对的源顶点数 修改范围及保存状态
         */
        """
        from BBBAssetWritePolicy import require_write_access

        if not re.fullmatch(r"/Game/(?:[\w-]+/)*[\w-]+", mesh_path):
            raise RuntimeError("需要明确的 Game 骨骼网格包路径")

        root = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir())) / "temp"
        source = Path(weights_file)
        if not source.is_absolute() or not source.is_file():
            raise RuntimeError("需要已有权重清单的绝对路径")

        source = source.resolve(strict=True)
        if source.suffix.lower() != ".json" or root.resolve() not in source.parent.parents:
            raise RuntimeError("只允许读取项目 Saved/temp 任务目录中的 JSON 权重清单")

        data = json.loads(source.read_text(encoding="utf-8"))
        mesh = unreal.load_asset(mesh_path)
        if not isinstance(mesh, unreal.SkeletalMesh) or mesh.get_outermost().get_path_name() != mesh_path:
            raise RuntimeError("目标必须是直接引用的骨骼网格")

        if mesh.get_outermost() in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages():
            raise RuntimeError("目标网格有未保存修改")

        if unreal.get_editor_subsystem(unreal.SkeletalMeshEditorSubsystem).get_lod_count(mesh) != 1:
            raise RuntimeError("局部权重写回仅支持单级网格")

        skeleton = mesh.get_editor_property("skeleton")
        if not skeleton or data["mesh"] != mesh.get_path_name() or data["skeleton"] != skeleton.get_path_name():
            raise RuntimeError("网格或关联骨架与权重清单不符")

        def load_weights():
            """/** @return 核对实际骨骼顺序和源顶点数量后的独立修改器 */"""
            modifier = unreal.SkinWeightModifier()
            if not modifier.set_skeletal_mesh(mesh):
                raise RuntimeError("读取源权重失败")

            if [str(name) for name in modifier.get_all_bone_names()] != data["bones"]:
                raise RuntimeError("实际骨骼与清单顺序不符")

            if modifier.get_num_vertices() != data["vertexCount"]:
                raise RuntimeError("源顶点数量与清单不符")

            return modifier

        def read_vertex(modifier, index):
            """/** @return 指定源顶点的原生十六位整数权重 */"""
            return {
                str(name): round(weight * 65535)
                for name, weight in modifier.get_vertex_weights(index).items()
            }

        edits = data["vertices"]
        if not isinstance(edits, list) or not edits:
            raise RuntimeError("权重清单缺少待修改顶点")

        original = load_weights()
        count = original.get_num_vertices()
        expected = [read_vertex(original, index) for index in range(count)]
        if any(sum(row.values()) != 65535 for row in expected):
            raise RuntimeError("原网格存在未归一化权重 拒绝隐式修改")

        staged = load_weights()
        bones = set(data["bones"])
        selected = set()
        for edit in edits:
            index = edit["id"]
            if type(index) is not int or not 0 <= index < count or index in selected:
                raise RuntimeError("源顶点编号越界或重复 " + str(index))

            selected.add(index)
            after = edit["after"]
            if edit["before"] != expected[index] or after == expected[index]:
                raise RuntimeError("原权重已变化或无有效修改 " + str(index))

            if not isinstance(after, dict) or not 1 <= len(after) <= 12 or not bones.issuperset(after):
                raise RuntimeError("目标影响骨骼无效 " + str(index))

            if any(type(value) is not int or value <= 0 for value in after.values()) or sum(after.values()) != 65535:
                raise RuntimeError("目标权重必须为正整数且总和为 65535 " + str(index))

            weights = {unreal.Name(name): value / 65535.0 for name, value in after.items()}
            if not staged.set_vertex_weights(index, weights, True) or read_vertex(staged, index) != after:
                raise RuntimeError("预写权重回读失败 " + str(index))

            expected[index] = after

        result = {
            "mesh": mesh_path,
            "vertexCount": count,
            "selected": len(selected),
            "untouched": count - len(selected),
            "saved": False,
        }
        if dry_run:
            return json.dumps(result)

        require_write_access(mesh)
        if not staged.commit_weights_to_skeletal_mesh():
            raise RuntimeError("源权重提交失败")

        try:
            current = load_weights()
            if mesh.get_editor_property("skeleton") != skeleton:
                raise RuntimeError("关联骨架发生变化")

            for index, row in enumerate(expected):
                if read_vertex(current, index) != row:
                    raise RuntimeError("提交后权重不符 拒绝保存源顶点 " + str(index))

            if not unreal.EditorAssetLibrary.save_loaded_asset(mesh, False):
                raise RuntimeError("网格保存失败")
        except Exception:
            if not original.commit_weights_to_skeletal_mesh():
                unreal.log_error("原权重恢复失败 请重新加载网格 " + mesh_path)
            raise

        result["saved"] = True
        return json.dumps(result)

    @mcp_tool
    @staticmethod
    def reparent_skeletal_mesh_socket(mesh_path: str, socket_name: str, parent_bone_name: str, dry_run: bool = True) -> str:
        """
        /**
         * 保持参考姿势位置与角度将实际网格插槽重挂到另一骨骼 共享骨架保持原样
         * @param mesh_path 明确自有骨骼网格
         * @param socket_name 已存在插槽名
         * @param parent_bone_name 实际目标父骨
         * @param dry_run 仅检查及返回目标相对变换
         * @return 原生误差 归属与保存结果
         */
        """
        from BBBAssetWritePolicy import require_write_access
        mesh = unreal.load_asset(mesh_path)
        if not mesh_path.startswith('/Game/_Project/') or not isinstance(mesh, unreal.SkeletalMesh):
            raise RuntimeError('需要明确自有骨骼网格')
        if not dry_run:
            require_write_access(mesh)
        result = json.loads(unreal.BBBAssetRepairEditorLibrary.reparent_skeletal_mesh_socket(
            mesh, socket_name, parent_bone_name, dry_run))
        if not result.get('success'):
            raise RuntimeError('插槽重挂原生验证失败 ' + str(result))
        if not dry_run and result['changed'] and not unreal.EditorAssetLibrary.save_loaded_asset(mesh, False):
            raise RuntimeError('插槽重挂保存失败')
        result.update({'mesh': mesh_path, 'socket': socket_name, 'saved': not dry_run})
        return json.dumps(result)

    @mcp_tool
    @staticmethod
    def configure_animation_root_motion_matrix(asset_paths: list[str], enable_root_motion: bool = True,
                                               force_root_lock: bool = True, root_lock: str = "AnimFirstFrame",
                                               dry_run: bool = True, show_matrix: bool = False) -> str:
        """
        /**
         * 使用引擎属性矩阵统一动画序列根运动提取及锁根 保存并回读
         * @param asset_paths 明确自有动画序列列表
         * @param enable_root_motion 允许引擎读取根运动
         * @param force_root_lock 未提取根运动时仍锁定根骨
         * @param root_lock RefPose AnimFirstFrame 或 Zero
         * @param dry_run 只预检 不修改或保存
         * @param show_matrix 显示原生属性矩阵
         * @return 矩阵后端 属性回读与动画数据不变的证据
         */
        """
        from BBBAssetWritePolicy import require_asset_write

        if not asset_paths or len(asset_paths) > 512 or len(set(asset_paths)) != len(asset_paths):
            raise RuntimeError("需要一至五百一十二个不重复的动画序列")
        if root_lock not in {"RefPose", "AnimFirstFrame", "Zero"}:
            raise RuntimeError("根锁定位置无效")
        if any(not path.startswith("/Game/_Project/") for path in asset_paths):
            raise RuntimeError("只允许自有动画序列")
        assets = [unreal.load_asset(path) for path in asset_paths]
        if any(not isinstance(asset, unreal.AnimSequence) for asset in assets):
            raise RuntimeError("所有目标必须是动画序列")
        if not dry_run:
            require_asset_write(assets)
        result = json.loads(unreal.BBBAssetRepairEditorLibrary.configure_animation_root_motion_matrix(
            assets, enable_root_motion, force_root_lock, root_lock, dry_run, show_matrix))
        if not result.get("success"):
            raise RuntimeError("根运动矩阵操作失败 " + str(result))
        if not result.get("animationDataUnchanged") or len(result.get("assets", [])) != len(assets):
            raise RuntimeError("矩阵回读范围或动画数据核验不完整")
        if any(row["asset"] != asset.get_path_name() for asset, row in zip(assets, result["assets"])):
            raise RuntimeError("矩阵回读资产顺序与明确范围不一致")
        if not dry_run:
            for asset, row in zip(assets, result["assets"]):
                if row["changed"] and not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
                    raise RuntimeError("根运动设置保存失败 " + asset.get_path_name())
        result["saved"] = not dry_run
        return json.dumps(result, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def configure_preview_attachments(asset_path: str, remove_paths: list[str], dry_run: bool = True) -> str:
        """
        /**
         * 检查骨架或网格的预览附件 仅按明确路径移除 不修改正式模型
         * @param asset_path	目标骨架或骨骼网格
         * @param remove_paths	需要移除的附件包路径或对象路径 空数组仅检查
         * @param dry_run	仅预检 不修改或保存
         * @return 附件前后清单 匹配数量与保存回读结果
         */
        """
        from BBBAssetWritePolicy import require_asset_write

        if not asset_path.startswith('/Game/'):
            raise RuntimeError('需要明确的项目内容资产')
        if len(remove_paths) > 32 or any(not path.startswith('/Game/') or '*' in path for path in remove_paths):
            raise RuntimeError('附件路径必须明确 单次最多三十二项')
        asset = unreal.load_asset(asset_path)
        if not isinstance(asset, (unreal.Skeleton, unreal.SkeletalMesh)):
            raise RuntimeError('目标必须是骨架或骨骼网格')
        if not dry_run:
            require_asset_write([asset])
        result = json.loads(unreal.BBBAssetRepairEditorLibrary.configure_preview_attachments(
            asset, remove_paths, dry_run))
        if not result.get('success'):
            raise RuntimeError('预览附件操作失败 ' + str(result))
        result['saved'] = False
        if not dry_run and result['removed']:
            if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
                raise RuntimeError('预览附件保存失败 ' + asset_path)
            readback = json.loads(unreal.BBBAssetRepairEditorLibrary.configure_preview_attachments(
                asset, remove_paths, True))
            if not readback.get('success') or readback['matched'] or readback['after'] != result['after']:
                raise RuntimeError('预览附件保存后回读不一致 ' + asset_path)
            result['saved'] = True
        return json.dumps(result, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def configure_inner_outline_material(material_path: str) -> str:
        """/** @param material_path 自有描边材质包 @return 原位构建的双组内侧描边材质与保存回读 */"""
        from BBBInnerOutlineMaterialTools import configure_inner_outline_material
        return configure_inner_outline_material(material_path)

    @mcp_tool
    @staticmethod
    def configure_outer_outline_material(material_path: str, width: float = 4.0, opacity: float = 0.95) -> str:
        """/** @param material_path 自有外描边材质包 @param width 向外扩张像素宽度 @param opacity 描边不透明度 @return 保存并回读的 CustomStencil 外描边材质 */"""
        from BBBInnerOutlineMaterialTools import configure_outer_outline_material
        return configure_outer_outline_material(material_path, width, opacity)

    @mcp_tool
    @staticmethod
    def configure_pbr_neutral_tonemapper(material_path: str) -> str:
        """/** @param material_path 自有色调映射材质包 @return 保存并回读的 Khronos PBR Neutral 后处理材质 */"""
        from BBBNeutralTonemapMaterial import configure_pbr_neutral_tonemapper
        return configure_pbr_neutral_tonemapper(material_path)

    @mcp_tool
    @staticmethod
    def prune_unused_material_expressions(material_path: str) -> str:
        """清理自有材质不可达节点并编译保存

        /** @param material_path 自有材质包 @return 不可达节点清理与编译保存回读 */
        """
        from BBBAssetWritePolicy import require_write_access
        material = unreal.load_asset(material_path)
        if not isinstance(material, unreal.Material) or not material_path.startswith('/Game/_Project/'):
            raise RuntimeError('目标必须为自有材质')
        require_write_access(material)
        result = json.loads(unreal.BBBAssetRepairEditorLibrary.prune_unused_material_expressions(material))
        if not result.get('success'):
            raise RuntimeError('材质清理前置检查失败')
        unreal.MaterialEditingLibrary.recompile_material(material)
        if not unreal.EditorAssetLibrary.save_loaded_asset(material, False):
            raise RuntimeError('材质清理保存失败')
        if unreal.MaterialEditingLibrary.get_num_material_expressions(material) != result['remaining']:
            raise RuntimeError('材质节点数量回读不符')
        result['saved'] = True
        return json.dumps(result, ensure_ascii=False)

_registration = Registration([BBBGenericEditorToolset])
