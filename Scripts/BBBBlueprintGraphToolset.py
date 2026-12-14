import json
import os
import re

import unreal
import toolset_registry
from BBBMcpCapabilities import mcp_tool
from BBBAssetWritePolicy import require_write_access
from toolset_registry.registration import Registration




MCP_INPUTS = {
    'copy_reference_graph_nodes': {
        'existing_nodes_json': {'type': 'object', 'additionalProperties': {'type': 'string'}},
        'path_replacements_json': {'type': 'array', 'items': {'type': 'object', 'properties': {
            'oldPath': {'type': 'array', 'items': {'type': 'string'}},
            'newPath': {'type': 'array', 'items': {'type': 'string'}}},
            'required': ['oldPath', 'newPath'], 'additionalProperties': False}},
    },
    'route_blueprint_graph_connection': {
        'points_json': {
            'type': 'array',
            'minItems': 0,
            'maxItems': 32,
            'items': {
                'type': 'object',
                'properties': {'x': {'type': 'integer', 'minimum': -100000, 'maximum': 100000}, 'y': {'type': 'integer', 'minimum': -100000, 'maximum': 100000}},
                'required': ['x', 'y'],
                'additionalProperties': False,
            },
        },
    },
    'set_blueprint_node_positions': {
        'positions_json': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'nodeGuid': {'type': 'string'},
                    'x': {'type': 'integer', 'minimum': -100000, 'maximum': 100000},
                    'y': {'type': 'integer', 'minimum': -100000, 'maximum': 100000},
                },
                'required': ['nodeGuid', 'x', 'y'],
                'additionalProperties': False,
            },
            'minItems': 1,
            'maxItems': 512,
        },
    },
    'edit_blueprint_graph_comments': {
        'request_json': {
            'type': 'object',
            'properties': {
                'expectedSnapshot': {'type': 'string'},
                'removeComments': {
                    'type': 'array',
                    'items': {
                        'type': 'object',
                        'properties': {'nodeGuid': {'type': 'string'}, 'expectedText': {'type': 'string'}},
                        'required': ['nodeGuid', 'expectedText'],
                        'additionalProperties': False,
                    },
                    'minItems': 0,
                    'maxItems': 512,
                },
                'nodeComments': {
                    'type': 'array',
                    'items': {
                        'type': 'object',
                        'properties': {'nodeGuid': {'type': 'string'}, 'expectedText': {'type': 'string'}, 'text': {'type': 'string'}},
                        'required': ['nodeGuid', 'expectedText', 'text'],
                        'additionalProperties': False,
                    },
                    'minItems': 0,
                    'maxItems': 512,
                },
            },
            'required': ['expectedSnapshot', 'removeComments', 'nodeComments'],
            'additionalProperties': False,
        },
    },
}


def _annotation_documentation(method):
    """
    /**
     * 将源代码文档标记转换为官方工具元数据正文
     * @param method	新增接口函数
     * @return 保留原实现且元数据已规范的函数
     */
    """
    lines = []
    for line in method.__doc__.splitlines():
        text = line.strip()
        if text in ("/**", "*/"):
            continue

        if text.startswith("*"):
            text = text[1:].lstrip()

        lines.append(text)

    method.__doc__ = "\n".join(lines).strip()
    return method


def _text(value, field, required=True):
    """/** @param value	新增文字 @param field	字段名 @param required	是否必填 @return 已校验的中文文字 */"""
    if not isinstance(value, str) or len(value) > 2048:
        raise RuntimeError(field + " 必须为不超过 2048 字的文字")
    if required and not value.strip():
        raise RuntimeError(field + " 不允许为空")
    if any(character in value for character in (",", "，", "；", "：", "（", "）", "。", "！", "？")):
        raise RuntimeError(field + " 请用空格断句及半角符号")
    if any(ord(character) < 32 and character not in "\n\t" for character in value):
        raise RuntimeError(field + " 包含非法控制字符")
    if value.strip() and not re.search(r"[\u4e00-\u9fff]", value):
        raise RuntimeError(field + " 必须包含简体中文说明")
    return value


def _capture_layout_graph(graph):
    """
    /**
     * 一次读取原生引脚与尺寸 不用本地化显示文字推断执行类型
     * @param graph	目标蓝图图表
     * @return 节点对象 尺寸快照 连线 注释框和尺寸估算清单
     */
    """
    inspect = getattr(unreal.BBBBlueprintEditorLibrary, "measure_blueprint_graph_visual_geometry", None)
    if not callable(inspect):
        raise RuntimeError("缺少 MeasureBlueprintGraphVisualGeometry 请编译原生编辑器模块后重新启动宿主")

    geometry = json.loads(inspect(graph))
    if geometry.get("error"):
        raise RuntimeError("蓝图几何检查失败 " + str(geometry["error"]))

    if geometry.get("graph") != graph.get_path_name():
        raise RuntimeError("原生几何检查返回了不同图表")

    objects = {}
    nodes = {}
    comments = []
    estimated = []
    pins_by_path = {}
    visual_pins = {}
    graph_editor = unreal.BlueprintGraphEditor.get_graph_editor(graph)
    graph_nodes = list(graph_editor.list_all_nodes()) + list(graph_editor.list_comment_nodes())
    all_objects = {node.get_path_name(): node for node in graph_nodes}
    node_comments = {}
    if any(node.get_class().get_name() == "K2Node_Knot" for node in graph_nodes):
        logical = json.loads(unreal.BBBBlueprintEditorLibrary.inspect_blueprint_graph_logical_snapshot(graph))
        if logical.get("error"):
            raise RuntimeError("布线注释读取失败 " + logical["error"])
        node_comments = {node["guid"]: node["nodeComment"] for node in logical["nodes"]}
    items = geometry["nodes"]
    if set(all_objects) != {item["path"] for item in items}:
        raise RuntimeError("原生几何快照与脚本节点列表不一致")

    for item in sorted(items, key=lambda value: value["path"]):
        path = item["path"]
        node = all_objects[path]
        snapshot = {
            "id": path,
            "guid": item["guid"],
            "x": int(item["x"]),
            "y": int(item["y"]),
            "width": int(item["width"]),
            "height": int(item["height"]),
            "exec": bool(item["executionPins"]),
            "pose": any(pin["kind"] == "pose" for pin in item["pins"]),
            "primaryOffset": min((pin["y"] for pin in item["pins"] if pin["kind"] in ("pose", "exec")), default=0),
            "reroute": node.get_class().get_name() == "K2Node_Knot" and not node_comments.get(item["guid"]) and unreal.EditorAssetLibrary.get_metadata_tag(node, "BBBLayoutRoute") == "1",
            "nodeComment": node_comments.get(item["guid"], ""),
        }
        if item["comment"]:
            snapshot["members"] = sorted(item["members"])
            comments.append(snapshot)
            continue

        objects[path] = node
        nodes[path] = snapshot
        pins_by_path[path] = list(node.list_all_pins())
        visual_pins[path] = {(pin["direction"], pin["name"]): pin for pin in item["pins"]}
        if item["estimated"]:
            raise RuntimeError("拒绝使用估算节点尺寸 " + path)

    edges = []
    for source_path in sorted(nodes):
        for source_order, pin in enumerate(pins_by_path[source_path]):
            if pin.get_pin_direction() != unreal.EdGraphPinDirection.EGPD_OUTPUT:
                continue

            connected_pins = pin.list_connected_pins()
            if not connected_pins:
                continue

            source_visual = visual_pins[source_path].get(("output", str(pin.get_pin_name())))
            if source_visual is None:
                raise RuntimeError("连接输出引脚缺少显示锚点")

            for connected in connected_pins:
                target_path = connected.get_owning_node().get_path_name()
                if target_path not in nodes:
                    raise RuntimeError("连线指向未纳入排版的节点 " + target_path)

                target_order = next(
                    index for index, candidate in enumerate(pins_by_path[target_path])
                    if candidate.is_same_native_pin(connected)
                )
                target_visual = visual_pins[target_path].get(("input", str(connected.get_pin_name())))
                if target_visual is None:
                    raise RuntimeError("连接输入引脚缺少显示锚点")

                edges.append({
                    "source": source_path,
                    "target": target_path,
                    "kind": source_visual["kind"],
                    "sourceOrder": source_order,
                    "targetOrder": target_order,
                    "sourcePin": str(pin.get_pin_name()),
                    "targetPin": str(connected.get_pin_name()),
                    "sourceOffset": [source_visual["x"], source_visual["y"]],
                    "targetOffset": [target_visual["x"], target_visual["y"]],
                    "spline": geometry["spline"],
                })

    edges.sort(key=lambda edge: (
        edge["source"],
        edge["sourceOrder"],
        edge["target"],
        edge["targetOrder"],
    ))
    return objects, nodes, edges, comments, estimated


def _route_graph_connection(graph, source_guid, source_name, target_guid, target_name, points):
    """/** @return 原位替换一条纯布线链 保持其它扇出连接及原始端点 */"""
    if unreal.EditorLevelLibrary.get_pie_worlds(False):
        raise RuntimeError("PIE 期间禁止修改蓝图布线")
    objects, nodes, _, _, _ = _capture_layout_graph(graph)
    by_guid = {node["guid"]: objects[key] for key, node in nodes.items()}
    source_node = by_guid.get(source_guid)
    target_node = by_guid.get(target_guid)
    if source_node is None or target_node is None:
        raise RuntimeError("布线端点已不存在")
    source = next((pin for pin in source_node.list_all_pins() if str(pin.get_pin_name()) == source_name and pin.get_pin_direction() == unreal.EdGraphPinDirection.EGPD_OUTPUT), None)
    target = next((pin for pin in target_node.list_all_pins() if str(pin.get_pin_name()) == target_name and pin.get_pin_direction() == unreal.EdGraphPinDirection.EGPD_INPUT), None)
    if source is None or target is None:
        raise RuntimeError("布线端点引脚不存在")
    old_nodes = None
    for link in source.list_connected_pins():
        current = link
        chain = []
        visited = set()
        while not current.is_same_native_pin(target):
            node = current.get_owning_node()
            path = node.get_path_name()
            if path in visited or node.get_class().get_name() != "K2Node_Knot" or nodes[path]["nodeComment"]:
                break
            visited.add(path)
            pins = list(node.list_all_pins())
            inputs = [pin for pin in pins if pin.get_pin_direction() == unreal.EdGraphPinDirection.EGPD_INPUT]
            outputs = [pin for pin in pins if pin.get_pin_direction() == unreal.EdGraphPinDirection.EGPD_OUTPUT]
            if len(inputs) != 1 or len(outputs) != 1 or len(inputs[0].list_connected_pins()) != 1 or len(outputs[0].list_connected_pins()) != 1:
                break
            chain.append(node)
            current = outputs[0].list_connected_pins()[0]
        if current.is_same_native_pin(target):
            old_nodes = chain
            break
    if old_nodes is None:
        raise RuntimeError("未找到直接连接或可替换的单入单出布线链")
    old_points = [{"x": nodes[node.get_path_name()]["x"], "y": nodes[node.get_path_name()]["y"]} for node in old_nodes]
    editor = unreal.BlueprintGraphEditor.get_graph_editor(graph)

    def create(route):
        """/** @return 以原生类型检查建立新路由 并标记工具归属 */"""
        if not route:
            return
        before = {node.get_path_name() for node in editor.list_all_nodes()}
        success = unreal.BBBBlueprintEditorLibrary.route_blueprint_graph_connection(graph, source_guid, source_name, target_guid, target_name, [unreal.IntPoint(point["x"], point["y"]) for point in route])
        new_nodes = [node for node in editor.list_all_nodes() if node.get_path_name() not in before]
        try:
            if not success:
                raise RuntimeError("原生布线失败")
            if len(new_nodes) != len(route) or any(node.get_class().get_name() != "K2Node_Knot" for node in new_nodes):
                raise RuntimeError("布线生成了额外逻辑节点 拒绝改变原始结构")
            for node in new_nodes:
                unreal.EditorAssetLibrary.set_metadata_tag(node, "BBBLayoutRoute", "1")
                if unreal.EditorAssetLibrary.get_metadata_tag(node, "BBBLayoutRoute") != "1":
                    raise RuntimeError("布线归属写入回读不符")
        except Exception:
            for node in new_nodes:
                unreal.EditorAssetLibrary.remove_metadata_tag(node, "BBBLayoutRoute")
            editor.remove_nodes(new_nodes)
            if not any(pin.is_same_native_pin(target) for pin in source.list_connected_pins()) and not source.try_create_connection(target):
                raise RuntimeError("布线归属失败后 原始端点恢复失败")
            raise


    with unreal.ScopedEditorTransaction("BBB Route Blueprint Connection"):
        graph.get_outer().modify()
        graph.modify()
        source_node.modify()
        target_node.modify()
        if old_nodes:
            for node in old_nodes:
                unreal.EditorAssetLibrary.remove_metadata_tag(node, "BBBLayoutRoute")
            editor.remove_nodes(old_nodes)
        if old_nodes and not source.try_create_connection(target):
            raise RuntimeError("无法恢复路由原始端点")
        try:
            create(points)
        except Exception:
            create(old_points)
            raise
    return len(old_nodes)



@unreal.uclass()
class BBBBlueprintGraphToolset(unreal.ToolsetDefinition):
    @mcp_tool
    @staticmethod
    def add_enum_function_param(graph_path: str, param_name: str, enum_path: str, input_param: bool) -> str:
        """
        /**
         * @param graph_path	函数图
         * @param param_name	英文参数名
         * @param enum_path	原生或用户枚举路径
         * @param input_param	是否输入
         * @return 参数归属与类型
         */
        """
        from BBBAssetWritePolicy import require_write_access
        graph = unreal.load_object(None, graph_path)
        enum = unreal.load_object(None, enum_path)
        if not isinstance(graph, unreal.EdGraph) or not isinstance(enum, unreal.Enum):
            raise RuntimeError('要求函数图和有效枚举')
        require_write_access(graph.get_outer())
        pin_type = unreal.EdGraphPinType()
        pin_type.import_text('(PinCategory="byte",PinSubCategoryObject="' + enum.get_path_name() + '")')
        graph_editor = unreal.BlueprintGraphEditor.get_graph_editor(graph)
        if input_param:
            graph_editor.add_graph_input_parameter(param_name, pin_type)
        if not input_param:
            graph_editor.add_graph_output_parameter(param_name, pin_type)
        unreal.BlueprintEditorLibrary.compile_blueprint(graph.get_outer())
        return json.dumps({'graph': graph_path, 'parameter': param_name, 'type': pin_type.export_text()})

    @mcp_tool
    @staticmethod
    def add_enum_object_map_variable(blueprint_path: str, name: str, enum_path: str, object_class_path: str) -> str:
        """
        /**
         * @param blueprint_path	目标蓝图
         * @param name	英文字段名
         * @param enum_path	映射键枚举
         * @param object_class_path	映射值对象类
         * @return 字段类型与蓝图
         */
        """
        from BBBAssetWritePolicy import require_write_access
        blueprint = unreal.load_asset(blueprint_path)
        enum = unreal.load_object(None, enum_path)
        object_class = unreal.load_class(None, object_class_path)
        if not isinstance(blueprint, unreal.Blueprint) or not isinstance(enum, unreal.Enum) or object_class is None:
            raise RuntimeError('蓝图 枚举或对象类无效')
        require_write_access(blueprint)
        key = unreal.EdGraphPinType()
        key.import_text('(PinCategory="byte",PinSubCategoryObject="' + enum.get_path_name() + '")')
        value = unreal.BlueprintEditorLibrary.get_object_reference_type(object_class)
        map_type = unreal.BlueprintEditorLibrary.get_map_type(key, value)
        if not unreal.BlueprintEditorLibrary.add_member_variable(blueprint, name, map_type):
            raise RuntimeError('枚举对象映射字段创建失败')
        unreal.BlueprintEditorLibrary.compile_blueprint(blueprint)
        return json.dumps({'blueprint': blueprint_path, 'name': name, 'type': map_type.export_text()})

    @mcp_tool
    @staticmethod
    def configure_transient_pose_watches(blueprint_path: str, node_guids: list[str], enabled: bool = True) -> str:
        """
        /**
         * 为明确动画节点配置临时分阶段姿势观察 不保存调试对象
         * @param blueprint_path	项目动画蓝图
         * @param node_guids	最多十六个动画节点标识
         * @param enabled	建立或清除本工具的观察
         * @return 原生观察配置结果
         */
        """
        if not blueprint_path.startswith('/Game/_Project/'):
            raise RuntimeError('需要项目动画蓝图')
        if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
            raise RuntimeError('请先结束 PIE 再配置姿势观察')
        blueprint = unreal.load_asset(blueprint_path)
        if not isinstance(blueprint, unreal.AnimBlueprint):
            raise RuntimeError('动画蓝图不存在')
        result = json.loads(unreal.BBBBlueprintEditorLibrary.configure_transient_pose_watches(blueprint, node_guids, enabled))
        if result.get('error'):
            raise RuntimeError('临时姿势观察配置失败 ' + result['error'])
        return json.dumps(result, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def guard_normalized_vector_output(graph_path: str, normalized_guid: str, fallback_guid: str,
                                       expected_snapshot: str, input_tolerance: float = 0.05, dry_run: bool = True) -> str:
        """
        /**
         * 在归一化前识别短向量并选择明确候选 保留原有计算和消费者
         * @param graph_path	项目函数图
         * @param normalized_guid	待保护的 Normal 节点
         * @param fallback_guid	提供有效候选的另一个 Normal 节点
         * @param expected_snapshot	当前图表快照
         * @param input_tolerance	归一化输入各分量的退化范围
         * @param dry_run	只核对不修改
         * @return 新节点与严格编译保存结果
         */
        """
        if not graph_path.startswith('/Game/_Project/'):
            raise RuntimeError('需要明确的项目函数图')
        if not 0.0 < input_tolerance < 1.0:
            raise RuntimeError('输入退化容差必须大于零且小于一')
        if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
            raise RuntimeError('PIE 期间禁止修改方向图')
        before = json.loads(BBBBlueprintGraphToolset._graph_snapshot(graph_path))
        if not expected_snapshot or before['snapshot'] != expected_snapshot:
            raise RuntimeError('图表快照已变化')
        rows = {row['guid']: row for row in before['nodes']}
        targets = [rows.get(normalized_guid), rows.get(fallback_guid)]
        if normalized_guid == fallback_guid or any(row is None or row.get('function', {}).get('name') != 'Normal' for row in targets):
            raise RuntimeError('需要两个不同的归一化节点')
        graph = unreal.load_object(None, graph_path)
        blueprint = unreal.load_asset(graph_path.split('.', 1)[0])
        editor = unreal.BlueprintGraphEditor.get_graph_editor(graph)
        objects = {node.get_path_name(): node for node in editor.list_all_nodes()}
        normalized, fallback = [objects[row['path']] for row in targets]
        output = normalized.find_output_pin('ReturnValue')
        consumers = list(output.list_connected_pins())
        sources = list(normalized.find_input_pin('A').list_connected_pins())
        if len(consumers) != 1:
            raise RuntimeError('归一化输出必须有唯一消费者')
        if len(sources) != 1:
            raise RuntimeError('归一化输入必须有唯一来源')
        consumer_path = consumers[0].get_owning_node().get_path_name()
        consumer_row = next((row for row in rows.values() if row['path'] == consumer_path), None)
        if consumer_row and consumer_row.get('function', {}).get('name') == 'SelectVector':
            raise RuntimeError('输出已连接方向选择 不重复添加保护')
        if dry_run:
            return json.dumps({'dryRun': True, 'normalized': normalized_guid, 'fallback': fallback_guid})
        require_write_access(blueprint)

        def connect(source, target):
            """/** @param source 来源引脚 @param target 目标引脚 @return 连接失败时中止 */"""
            if not source.try_create_connection(target):
                raise RuntimeError('方向退化保护连接失败')

        with unreal.ScopedEditorTransaction('保护归一化向量退化结果'):
            blueprint.modify()
            graph.modify()
            test = editor.add_call_function_node('/Script/Engine.KismetMathLibrary.Vector_IsNearlyZero')
            select = editor.add_call_function_node('/Script/Engine.KismetMathLibrary.SelectVector')
            position = normalized.get_node_pos()
            test.set_node_pos(unreal.IntPoint(position.x, position.y + 200))
            select.set_node_pos(unreal.IntPoint(position.x + 340, position.y))
            output.break_single_pin_link(consumers[0])
            connect(sources[0], test.find_input_pin('A'))
            connect(output, select.find_input_pin('B'))
            connect(fallback.find_output_pin('ReturnValue'), select.find_input_pin('A'))
            connect(test.find_output_pin('ReturnValue'), select.find_input_pin('bPickA'))
            connect(select.find_output_pin('ReturnValue'), consumers[0])
            if not test.find_input_pin('Tolerance').set_pin_value(str(input_tolerance)):
                raise RuntimeError('方向退化容差写入失败')
        unreal.BlueprintEditorLibrary.compile_blueprint(blueprint)
        if blueprint.get_editor_property('status') != unreal.BlueprintStatus.BS_UP_TO_DATE:
            raise RuntimeError('方向退化保护编译失败 不保存')
        if not unreal.EditorAssetLibrary.save_loaded_asset(blueprint, False):
            raise RuntimeError('方向退化保护保存失败')
        return json.dumps({'saved': True, 'created': [test.get_path_name(), select.get_path_name()]})

    @mcp_tool
    @staticmethod
    def set_blueprint_comment_text(graph_path: str, node_guid: str, expected_text: str, text: str) -> str:
        """/** @param graph_path 项目图表 @param node_guid 节点标识 @param expected_text 原文 @param text 新正文 @return 保存与回读结果 */"""
        if not graph_path.startswith('/Game/_Project/'):
            raise RuntimeError('需要项目图表')
        if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
            raise RuntimeError('PIE 期间禁止编辑图表说明')
        _text(text, '图表说明', False)
        graph = unreal.load_object(None, graph_path)
        snapshot = json.loads(BBBBlueprintGraphToolset._graph_snapshot(graph_path))
        row = next((item for item in snapshot['nodes'] if item['guid'] == node_guid), None)
        if row is None or row['nodeComment'] != expected_text:
            raise RuntimeError('节点不存在或说明原文已变化')
        node = unreal.load_object(None, row['path'])
        blueprint = unreal.load_asset(graph_path.split('.', 1)[0])
        require_write_access(blueprint)
        with unreal.ScopedEditorTransaction('更新蓝图说明正文'):
            blueprint.modify()
            node.modify()
            unreal.BlueprintEditorLibrary.set_comment_text(node, text)
        after = json.loads(BBBBlueprintGraphToolset._graph_snapshot(graph_path))
        if next(item for item in after['nodes'] if item['guid'] == node_guid)['nodeComment'] != text:
            raise RuntimeError('说明回读不符')
        if not unreal.EditorAssetLibrary.save_loaded_asset(blueprint, False):
            raise RuntimeError('蓝图说明保存失败')
        return json.dumps({'graph': graph_path, 'nodeGuid': node_guid, 'text': text, 'saved': True}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def copy_reference_graph_nodes(source_file: str, target_asset: str, function_name: str,
        node_guids: list[str], existing_nodes_json: str, path_replacements_json: str,
        replace_body: bool = False, dry_run: bool = True) -> str:
        """
        /**
         * 从明确参考动画蓝图复制函数体或节点集合 并映射项目属性读取
         * @param source_file\t只读参考动画蓝图文件
         * @param target_asset\t项目目标动画蓝图
         * @param function_name\t双方已有函数名
         * @param node_guids\t局部复制节点标识
         * @param existing_nodes_json\t边界节点标识映射
         * @param path_replacements_json\t完整属性路径映射
         * @param replace_body\t替换函数体而非局部补齐
         * @param dry_run\t只读取计划
         * @return 参考路径与节点复制及无警告编译保存结果
         */
        """
        source_file = os.path.abspath(source_file).replace('\\', '/')
        if '/Content/' not in source_file or not os.path.isfile(source_file) or not source_file.endswith('.uasset'):
            raise RuntimeError('参考动画蓝图文件无效')
        if not target_asset.startswith('/Game/_Project/') or not function_name:
            raise RuntimeError('需要项目目标和明确函数名')
        root, relative = source_file.rsplit('/Content/', 1)
        reference = json.loads(unreal.BBBAnimationGraphEditorLibrary.inspect_reference_animation_blueprint(root + '/Content/', relative[:-7]))
        source_graph = next((item for item in reference.get('graphs', []) if item['name'] == function_name), None)
        if source_graph is None:
            raise RuntimeError('参考函数图不存在')
        source = unreal.load_object(None, source_graph['path'])
        blueprint = unreal.load_asset(target_asset)
        graph = next((item for item in unreal.BlueprintEditorLibrary.list_graphs(blueprint) if item.get_name() == function_name), None)
        if graph is None:
            raise RuntimeError('目标函数图不存在')
        library = unreal.BBBBlueprintEditorLibrary
        paths = []
        for node in unreal.BlueprintGraphEditor.get_graph_editor(source).list_all_nodes():
            if node.get_class().get_name() == 'K2Node_PropertyAccess':
                paths.append({'node': node.get_path_name(), 'path': list(library.get_property_access_path(node))})
        result = {'target': target_asset, 'function': function_name, 'propertyPaths': paths, 'dryRun': dry_run}
        if dry_run:
            return json.dumps(result, ensure_ascii=False)
        if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
            raise RuntimeError('PIE 期间禁止复制图表')
        require_write_access(blueprint)
        if not hasattr(library, 'copy_blueprint_graph_nodes'):
            raise RuntimeError('请编译参考节点复制能力')
        copied = json.loads(library.copy_blueprint_graph_nodes(source, graph, node_guids, json.loads(existing_nodes_json), replace_body))
        if copied.get('error'):
            raise RuntimeError('参考图复制失败 ' + copied['error'])
        replacements = json.loads(path_replacements_json)
        for row in copied['created']:
            node = unreal.load_object(None, row['path'])
            if node.get_class().get_name() == 'K2Node_PropertyAccess':
                old = list(library.get_property_access_path(node))
                replacement = next((item['newPath'] for item in replacements if item['oldPath'] == old), None)
                if replacement is not None and not library.set_property_access_path(node, replacement):
                    raise RuntimeError('项目属性路径映射失败')
        unreal.BlueprintEditorLibrary.compile_blueprint(blueprint)
        if blueprint.get_editor_property('status') != unreal.BlueprintStatus.BS_UP_TO_DATE:
            raise RuntimeError('参考函数图未通过无警告编译 不保存')
        if not unreal.EditorAssetLibrary.save_loaded_asset(blueprint, False):
            raise RuntimeError('参考函数图保存失败')
        result.update(copied)
        result['saved'] = True
        return json.dumps(result, ensure_ascii=False)

    """通过显式语言映射复用官方蓝图图表工具 不改变编辑器语言"""

    @mcp_tool
    @staticmethod
    def route_blueprint_graph_connection(graph_path: str, source_node: str, source_pin: str,
                                         target_node: str, target_pin: str, points_json: str) -> str:
        """为现有连接插入纯布线节点 保留原始输入输出语义 不保存"""
        graph = unreal.load_object(None, graph_path)
        if not isinstance(graph, unreal.EdGraph) or not graph_path.startswith("/Game/"):
            raise RuntimeError("需要明确的项目图表")
        points = json.loads(points_json)
        if not isinstance(points, list) or not 0 <= len(points) <= 32:
            raise RuntimeError("布线坐标数量必须在零至三十二之间 空数组恢复直接连接")
        positions = []
        for point in points:
            if set(point) != {"x", "y"} or any(type(point[axis]) is not int or abs(point[axis]) > 100000 for axis in ("x", "y")):
                raise RuntimeError("布线坐标必须为范围内的整数")
            positions.append(unreal.IntPoint(point["x"], point["y"]))
        require_write_access(graph.get_outer())
        removed = _route_graph_connection(graph, source_node, source_pin, target_node, target_pin, points)
        return json.dumps({"graph": graph_path, "routed": True, "added": len(positions), "removed": removed}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    @_annotation_documentation
    def configure_control_rig_curve_alpha(blueprint_path: str, node_path: str, previous_function: str,
                                          alpha_function: str, enable_variable: str, curve_name: str,
                                          expected_snapshot: str, dry_run: bool = True) -> str:
        """
        /**
         * 将唯一布尔曲线开关原位替换为线程安全连续权重 保留主图姿态链与其它函数
         * @param blueprint_path\t独占持有且没有未保存改动的主动画蓝图
         * @param node_path\t现有 Control Rig 节点对象路径
         * @param previous_function\t只供该节点使用的旧布尔函数
         * @param alpha_function\t替换后的浮点函数名称 不保留旧入口
         * @param enable_variable\t既有布尔总开关变量
         * @param curve_name\t一表示禁用的既有动画曲线
         * @param expected_snapshot\t旧函数逻辑快照的 snapshot
         * @param dry_run\t仅核对结构与占用 不修改资产
         * @return 前置核对或严格编译保存结果
         */
        """
        if type(dry_run) is not bool or previous_function == alpha_function:
            raise RuntimeError("需要明确的预览标记与不同的新旧函数名称")

        blueprint = unreal.load_asset(blueprint_path)
        node = unreal.load_object(None, node_path)
        if not isinstance(blueprint, unreal.AnimBlueprint) or not isinstance(node, unreal.AnimGraphNode_ControlRig):
            raise RuntimeError("主动画蓝图或 Control Rig 节点不存在")

        graph = unreal.BlueprintEditorLibrary.find_graph(blueprint, previous_function)
        main_graph = node.get_outer()
        if graph is None or main_graph.get_outer() != blueprint:
            raise RuntimeError("旧函数不存在或节点不属于目标蓝图")

        require_write_access(blueprint)
        dirty = {str(value.get_path_name()) for value in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()}
        if blueprint.get_outermost().get_path_name() in dirty:
            raise RuntimeError("目标已有未保存改动 不混入本次更新")

        if unreal.BlueprintEditorLibrary.find_graph(blueprint, alpha_function) is not None:
            raise RuntimeError("新权重函数已存在 不重复迁移")

        before = json.loads(BBBBlueprintGraphToolset._graph_snapshot(graph.get_path_name()))
        main_before = json.loads(BBBBlueprintGraphToolset._graph_snapshot(main_graph.get_path_name()))
        if not expected_snapshot or before["snapshot"] != expected_snapshot:
            raise RuntimeError("函数快照已变化 请重新读取")

        entries = [item for item in before["nodes"] if item["nodeClass"].endswith(".K2Node_FunctionEntry")]
        results = [item for item in before["nodes"] if item["nodeClass"].endswith(".K2Node_FunctionResult")]
        curves = [item for item in before["nodes"] if item.get("function", {}).get("name") == "GetCurveValue"]
        switches = [item for item in before["nodes"] if item.get("variable", {}).get("name") == enable_variable]
        operators = [item for item in before["nodes"] if item.get("function", {}).get("name") in {"BooleanAND", "LessEqual_DoubleDouble"}]
        comments = [item for item in before["nodes"] if item["isComment"]]
        callers = [item for item in main_before["nodes"] if item.get("function", {}).get("name") == previous_function]
        if [len(values) for values in (entries, results, curves, switches, operators, comments, callers)] != [1, 1, 1, 1, 2, 2, 1]:
            raise RuntimeError("旧开关结构与预期不符 不推测其它实现")

        if len(before["nodes"]) != 8 or not any(pin["name"] == "CurveName" and pin["defaultValue"] == curve_name for pin in curves[0]["pins"]):
            raise RuntimeError("旧函数存在额外逻辑或使用其它曲线")

        rig = next(item for item in main_before["nodes"] if item["path"] == node_path)
        bool_pin = next(pin for pin in rig["pins"] if pin["name"] == "bAlphaBoolEnabled")
        output = next(pin for pin in callers[0]["pins"] if pin["name"] == "ReturnValue")
        if rig["animNodeProperties"]["alphaInputType"] != "Bool" or len(output["links"]) != 1 or len(bool_pin["links"]) != 1:
            raise RuntimeError("旧开关必须只连接该节点的布尔输入")

        if bool_pin["links"][0]["nodeGuid"] != callers[0]["guid"] or output["links"][0]["nodeGuid"] != rig["guid"]:
            raise RuntimeError("布尔开关消费者不匹配")

        report = {"blueprint": blueprint_path, "node": node_path, "previousFunction": previous_function,
                  "alphaFunction": alpha_function, "curve": curve_name, "dryRun": dry_run, "saved": False}
        if dry_run:
            return json.dumps(report, ensure_ascii=False)

        editor = unreal.BlueprintGraphEditor.get_graph_editor(graph)
        main_editor = unreal.BlueprintGraphEditor.get_graph_editor(main_graph)
        instances = {value.get_path_name(): value for value in editor.list_all_nodes()}
        entry = instances[entries[0]["path"]]
        result = instances[results[0]["path"]]
        curve = instances[curves[0]["path"]]
        switch = instances[switches[0]["path"]]
        caller = unreal.load_object(None, callers[0]["path"])
        comment_nodes = {value.get_path_name(): value for value in editor.list_comment_nodes()}

        def connect(source, target):
            """/** @param source 输出引脚 @param target 输入引脚 @return 连接失败时明确中止 */"""
            if not source.try_create_connection(target):
                raise RuntimeError("连续权重图表连接失败")

        with toolset_registry.tool_raising_exceptions(), unreal.ScopedEditorTransaction("连续曲线驱动 Control Rig 权重"):
            blueprint.modify()
            graph.modify()
            main_graph.modify()
            main_editor.remove_nodes([caller])
            editor.remove_nodes([instances[item["path"]] for item in operators])
            unreal.log("[BBBControlRigAlpha] 替换返回参数")
            if not editor.remove_graph_output_parameter("ReturnValue"):
                raise RuntimeError("旧布尔返回参数移除失败")
            unreal.BlueprintToolset.add_function_param(graph, "ReturnValue", "float", False)
            unreal.BlueprintEditorLibrary.rename_graph(graph, alpha_function)
            editor.set_is_pure_function(True)
            editor.set_is_thread_safe_function(True)
            unreal.log("[BBBControlRigAlpha] 创建连续权重逻辑")

            subtract = editor.add_call_function_node("/Script/Engine.KismetMathLibrary.Subtract_DoubleDouble")
            clamp = editor.add_call_function_node("/Script/Engine.KismetMathLibrary.FClamp")
            select = editor.add_call_function_node("/Script/Engine.KismetMathLibrary.SelectFloat")
            for value, position in ((curve, (3073, -466)), (subtract, (3373, -466)), (clamp, (3673, -466)),
                                    (switch, (3673, -590)), (select, (3973, -466)), (result, (4035, -590))):
                value.set_node_pos(unreal.IntPoint(*position))
            connect(curve.find_output_pin("ReturnValue"), subtract.find_input_pin("B"))
            connect(subtract.find_output_pin("ReturnValue"), clamp.find_input_pin("Value"))
            connect(clamp.find_output_pin("ReturnValue"), select.find_input_pin("A"))
            connect(switch.find_output_pin(enable_variable), select.find_input_pin("bPickA"))
            connect(select.find_output_pin("ReturnValue"), result.find_input_pin("ReturnValue"))
            connect(entry.find_then_pin(), result.find_execute_pin())
            if not subtract.find_input_pin("A").set_pin_value("1") or not clamp.find_input_pin("Min").set_pin_value("0") or not clamp.find_input_pin("Max").set_pin_value("1") or not select.find_input_pin("B").set_pin_value("0"):
                raise RuntimeError("连续权重常量写入失败")

            summary = next(item for item in comments if item["height"] < 200)
            body = next(item for item in comments if item != summary)
            unreal.BlueprintEditorLibrary.set_comment_text(comment_nodes[summary["path"]],
                "脚部 Control Rig 连续权重 | " + alpha_function + "\n总开关关闭时返回 0\n总开关开启时返回 Clamp(1 - " + curve_name + " 0 1)\n跟随动画曲线和状态混合恢复 不等待曲线归零再启用")
            unreal.BlueprintEditorLibrary.set_comment_text(comment_nodes[body["path"]],
                "动画禁用曲线连续反转为贴地权重\n只计算本帧表现权重 不生成玩法事实 不延迟 CMC 交接")
            unreal.log("[BBBControlRigAlpha] 配置浮点输入并严格编译")
            if not unreal.ToolsetLibrary.set_object_properties(node, json.dumps({"node": {
                    "alphaInputType": "Float", "alphaScaleBias": {"scale": 1.0, "bias": 0.0},
                    "alphaScaleBiasClamp": {"scale": 1.0, "bias": 0.0, "bInterpResult": False}}})):
                raise RuntimeError("Control Rig 浮点权重模式配置失败")

            unreal.BlueprintToolset.compile_blueprint(blueprint, True)
            unreal.log("[BBBControlRigAlpha] 连接新权重函数")
            new_caller = main_editor.add_call_function_node(blueprint.generated_class().get_path_name() + "." + alpha_function)
            new_caller.set_node_pos(unreal.IntPoint(callers[0]["x"], callers[0]["y"]))
            connect(new_caller.find_output_pin("ReturnValue"), node.find_input_pin("Alpha"))
            unreal.BlueprintToolset.compile_blueprint(blueprint, True)

        after = json.loads(BBBBlueprintGraphToolset._graph_snapshot(main_graph.get_path_name()))
        preserved_before = {item["guid"]: item for item in main_before["nodes"] if item["guid"] not in {rig["guid"], callers[0]["guid"]}}
        preserved_after = {item["guid"]: item for item in after["nodes"] if item["guid"] in preserved_before}
        if preserved_before != preserved_after or len(after["nodes"]) != len(main_before["nodes"]):
            raise RuntimeError("主图其它节点或布局发生变化 不保存")

        rig_after = next(item for item in after["nodes"] if item["guid"] == rig["guid"])
        protected_pins = {"Source", "Pose", "isCrouching", "isMoving2D"}
        if [pin for pin in rig["pins"] if pin["name"] in protected_pins] != [pin for pin in rig_after["pins"] if pin["name"] in protected_pins]:
            raise RuntimeError("Control Rig 姿态或表现事实连线发生变化 不保存")

        for key in ("controlRigAssetReference", "defaultControlRigAssetReference", "bTransferInputPose", "bTransferInputCurves", "inputBonesToTransfer", "outputBonesToTransfer"):
            if rig["animNodeProperties"][key] != rig_after["animNodeProperties"][key]:
                raise RuntimeError("Control Rig 资产或姿势传递设置发生变化 不保存")

        if rig_after["animNodeProperties"]["alphaInputType"] != "Float":
            raise RuntimeError("Control Rig 权重模式回读失败 不保存")

        if not unreal.EditorAssetLibrary.save_loaded_asset(blueprint, False):
            raise RuntimeError("连续权重蓝图保存失败")

        report.update({"saved": True, "threadSafe": True, "mainPoseChainUnchanged": True,
                       "status": str(blueprint.get_editor_property("status"))})
        return json.dumps(report, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def rename_animation_blueprint_function(blueprint_path: str, old_name: str, new_name: str) -> str:
        """
        /**
         * 原地重命名动画蓝图函数并核对动画节点属性绑定
         * @param blueprint_path	目标动画蓝图
         * @param old_name	现有函数图名称
         * @param new_name	目标函数名称
         * @return 保存结果和更新的绑定数量
         */
        """
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", new_name) or old_name.casefold() == new_name.casefold():
            raise RuntimeError("请指定不同的有效函数名")

        if unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).is_in_play_in_editor():
            raise RuntimeError("PIE 期间禁止重命名动画蓝图函数")

        blueprint = unreal.EditorAssetLibrary.load_asset(blueprint_path)
        if not isinstance(blueprint, unreal.AnimBlueprint):
            raise RuntimeError("目标不是动画蓝图")

        editor = unreal.BlueprintEditorLibrary
        graph = editor.find_graph(blueprint, old_name)
        if graph is None or graph.get_outer() != blueprint or editor.find_graph(blueprint, new_name) is not None:
            raise RuntimeError("原函数图不存在或新名称已被使用")

        if not any(node.get_class().get_name() == "K2Node_FunctionEntry" for node in unreal.BlueprintToolset.find_nodes(graph)):
            raise RuntimeError("目标图没有蓝图函数入口")

        def binding_paths():
            report = json.loads(unreal.BBBBlueprintEditorLibrary.export_animation_blueprint_graphs(blueprint))
            if report.get("status") != "ok" or report.get("incomplete"):
                raise RuntimeError("动画蓝图图表导出不完整")
            return {
                (node["guid"], binding["property"]): binding["propertyPath"]
                for exported_graph in report["graphs"]
                for node in exported_graph["nodes"]
                for binding in node.get("propertyBindings", [])
                if binding.get("bound")
            }

        require_write_access(blueprint)
        before = binding_paths()
        expected = {
            key: [new_name, *path[1:]] if path and path[0] == old_name else path
            for key, path in before.items()
        }
        with unreal.ScopedEditorTransaction("重命名动画蓝图函数"):
            blueprint.modify()
            editor.rename_graph(graph, new_name)
            try:
                if graph.get_name() != new_name or editor.find_graph(blueprint, old_name) is not None:
                    raise RuntimeError("引擎没有将函数改为指定名称")
                editor.compile_blueprint(blueprint)
                if blueprint.get_editor_property("status") != unreal.BlueprintStatus.BS_UP_TO_DATE:
                    raise RuntimeError("重命名后动画蓝图编译未通过")
                if binding_paths() != expected:
                    raise RuntimeError("重命名后的动画节点属性绑定与预期不符")
                if not unreal.EditorAssetLibrary.save_loaded_asset(blueprint, False):
                    raise RuntimeError("重命名后的动画蓝图保存失败")
            except Exception:
                if graph.get_name() != old_name:
                    editor.rename_graph(graph, old_name)
                    editor.compile_blueprint(blueprint)
                unreal.log_error("动画蓝图函数重命名失败 {}".format(blueprint_path))
                raise

        return json.dumps({
            "blueprint": blueprint.get_path_name(),
            "oldName": old_name,
            "newName": new_name,
            "updatedBindings": sum(before[key] != path for key, path in expected.items()),
            "saved": True,
        }, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def configure_blueprint_function_thread_safety(blueprint_path: str, function_name: str, thread_safe: bool, dry_run: bool = True) -> str:
        """检查或设置蓝图函数线程安全声明 编译失败时不保存"""
        if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
            raise RuntimeError("PIE 期间禁止修改函数声明")

        blueprint = unreal.EditorAssetLibrary.load_asset(blueprint_path)
        if blueprint is None:
            raise RuntimeError("蓝图资产不存在")

        graph = unreal.BlueprintEditorLibrary.find_graph(blueprint, function_name)
        if graph is None:
            raise RuntimeError("蓝图函数图不存在")

        entries = [node for node in unreal.BlueprintToolset.find_nodes(graph) if node.get_class().get_name() == "K2Node_FunctionEntry"]
        if len(entries) != 1:
            raise RuntimeError("函数入口数量必须为一")

        entry = entries[0]
        previous = unreal.BBBBlueprintEditorLibrary.configure_blueprint_function_thread_safety(entry, thread_safe, True)
        if previous < 0:
            raise RuntimeError("函数声明读取失败")
        result = {"blueprint": blueprint.get_path_name(), "function": function_name, "previous": previous, "requested": thread_safe, "dryRun": dry_run}
        if dry_run:
            return json.dumps(result, ensure_ascii=False)

        with unreal.ScopedEditorTransaction("配置蓝图函数线程安全声明"):
            blueprint.modify()
            entry.modify()
            if unreal.BBBBlueprintEditorLibrary.configure_blueprint_function_thread_safety(entry, thread_safe, False) < 0:
                raise RuntimeError("函数声明写入失败")
            unreal.BlueprintEditorLibrary.compile_blueprint(blueprint)

        if blueprint.get_editor_property("status") == unreal.BlueprintStatus.BS_ERROR:
            unreal.log_error("蓝图函数线程安全配置后编译失败 不保存 {}".format(blueprint_path))
            raise RuntimeError("函数线程安全编译检查失败")

        if not unreal.EditorAssetLibrary.save_loaded_asset(blueprint, False):
            raise RuntimeError("函数声明保存失败")

        result["saved"] = True
        return json.dumps(result, ensure_ascii=False)


    @mcp_tool
    @staticmethod
    def inspect_owned_objects(asset_path: str, class_path: str) -> str:
        """只读列出指定资产内部的指定类型对象 不遍历其它资产"""
        asset = unreal.EditorAssetLibrary.load_asset(asset_path) if asset_path else None
        target_class = unreal.load_class(None, class_path)
        if (asset_path and asset is None) or target_class is None:
            raise RuntimeError("资产或对象类型不存在")

        prefix = asset.get_path_name() + ":" if asset else ""
        results = []
        for instance in unreal.ObjectIterator(target_class):
            if not instance.get_path_name().startswith(prefix):
                continue

            item = {"path": instance.get_path_name(), "class": instance.get_class().get_path_name()}
            if isinstance(instance, unreal.Widget):
                parent = instance.get_parent()
                item["parent"] = parent.get_path_name() if parent else None
                item["visibility"] = str(instance.get_visibility())
            if isinstance(instance, unreal.TextBlock):
                item["text"] = str(instance.get_text())
            results.append(item)
        return json.dumps(results, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    @_annotation_documentation
    def format_blueprint_graph(graph_path: str, node_guids: list[str] = []) -> str:
        """
        /**
         * 调用原版 Graph Formatter 整理节点 不包含自研排列或自动布线
         * @param graph_path	目标项目图表完整路径
         * @param node_guids	节点 GUID 数组 空数组整理全图 单节点按插件规则扩展连通范围
         * @return 插件执行结果及逻辑和注释核验 尚未保存
         */
        """
        from BBBGraphFormatter import verify_formatter_result

        before = json.loads(BBBBlueprintGraphToolset._graph_snapshot(graph_path))
        node_guids = list(node_guids)
        if any(not isinstance(key, str) for key in node_guids):
            raise RuntimeError("node_guids 必须为字符串数组")
        if len(node_guids) != len(set(node_guids)):
            raise RuntimeError("节点标识不能重复")
        existing = {node["guid"] for node in before["nodes"]}
        if set(node_guids) - existing:
            raise RuntimeError("指定节点不存在 请重新读取图表")
        graph = unreal.load_object(None, graph_path)
        if unreal.EditorLevelLibrary.get_pie_worlds(False):
            raise RuntimeError("PIE 期间禁止整理蓝图")
        require_write_access(graph)
        result = json.loads(unreal.BBBBlueprintEditorLibrary.execute_graph_formatter(graph, node_guids))
        if result.get("error") or result.get("executed") is not True:
            raise RuntimeError("Graph Formatter 调用失败 " + str(result.get("error", result)))
        after = json.loads(BBBBlueprintGraphToolset._graph_snapshot(graph_path))
        report = verify_formatter_result(before, after)
        report.update({"backend": "GraphFormatter", "graph": graph_path, "requestedNodes": node_guids, "saved": False})
        unreal.log("[BBBGraphFormatter] graph={} moved={} logic_verified=true".format(graph_path, report["moved"]))
        return json.dumps(report, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    @_annotation_documentation
    def set_blueprint_node_positions(graph_path: str, expected_snapshot: str, positions_json: str) -> str:
        """
        /**
         * 按当前快照精确移动指定节点 支持状态机 不改变逻辑或保存资产
         * @param graph_path	项目图表完整路径
         * @param expected_snapshot	当前只读逻辑快照身份
         * @param positions_json	含 nodeGuid x y 的明确节点数组
         * @return 回读通过的节点坐标 尚未编译保存
         */
        """
        before = json.loads(BBBBlueprintGraphToolset._graph_snapshot(graph_path))
        if before["snapshot"] != expected_snapshot:
            raise RuntimeError("图表快照已变化 请重新读取")
        requests = json.loads(positions_json)
        if not isinstance(requests, list) or not 1 <= len(requests) <= 512:
            raise RuntimeError("需要一至五百一十二个明确节点")
        existing = {node["guid"]: node for node in before["nodes"]}
        seen = set()
        for item in requests:
            if not isinstance(item, dict) or set(item) != {"nodeGuid", "x", "y"}:
                raise RuntimeError("节点移动字段不符")
            key = item["nodeGuid"]
            if not isinstance(key, str) or key not in existing or key in seen:
                raise RuntimeError("节点不存在或重复")
            if any(type(item[name]) is not int or abs(item[name]) > 100000 for name in ["x", "y"]):
                raise RuntimeError("节点坐标必须是范围内的整数")
            seen.add(key)
        graph = unreal.load_object(None, graph_path)
        nodes = [unreal.load_object(None, existing[item["nodeGuid"]]["path"]) for item in requests]
        positions = [unreal.IntPoint(item["x"], item["y"]) for item in requests]
        require_write_access(graph)
        if not unreal.BBBBlueprintEditorLibrary.set_blueprint_graph_node_positions(graph, nodes, positions):
            raise RuntimeError("原生节点移动失败 不保存")
        after = json.loads(BBBBlueprintGraphToolset._graph_snapshot(graph_path))
        if before["logicSignature"] != after["logicSignature"]:
            raise RuntimeError("移动后逻辑发生变化 不保存")
        current = {node["guid"]: node for node in after["nodes"]}
        if any((current[item["nodeGuid"]]["x"], current[item["nodeGuid"]]["y"]) != (item["x"], item["y"]) for item in requests):
            raise RuntimeError("移动坐标回读不符 不保存")
        return json.dumps({"graph": graph_path, "moved": requests, "saved": False}, ensure_ascii=False)

    @staticmethod
    @_annotation_documentation
    def _graph_snapshot(graph_path: str) -> str:
        """
        /**
         * 只读返回逻辑引用 引脚 连接和注释 不测量 Slate 几何
         * @param graph_path	项目蓝图图表完整路径
         * @return 不含显示几何的逻辑快照
         */
        """
        if not isinstance(graph_path, str) or not graph_path.startswith("/Game/"):
            raise RuntimeError("只允许读取项目蓝图图表")

        graph = unreal.load_object(None, graph_path)
        if not isinstance(graph, unreal.EdGraph):
            raise RuntimeError("目标不是蓝图图表")

        result = json.loads(unreal.BBBBlueprintEditorLibrary.inspect_blueprint_graph_logical_snapshot(graph))
        if result.get("error"):
            raise RuntimeError("蓝图逻辑读取失败 " + result["error"])

        return json.dumps(result, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    @_annotation_documentation
    def edit_blueprint_graph_comments(graph_path: str, request_json: str, dry_run: bool = True) -> str:
        """
        /**
         * 精确删除说明框或替换节点正文 不移动节点 不编译或保存
         * @param graph_path	项目图表完整路径 支持嵌套状态与过渡图
         * @param request_json	含 expectedSnapshot removeComments nodeComments 的请求
         * @param dry_run	只读检查开关
         * @return 精确目标及事务回读结果
         */
        """

        if type(dry_run) is not bool:
            raise RuntimeError("dry_run 必须为布尔值")
        before = json.loads(BBBBlueprintGraphToolset._graph_snapshot(graph_path))
        request = json.loads(request_json)
        if not isinstance(request, dict) or set(request) != {"expectedSnapshot", "removeComments", "nodeComments"}:
            raise RuntimeError("请求必须只包含 expectedSnapshot removeComments nodeComments")
        if request["expectedSnapshot"] != before["snapshot"]:
            raise RuntimeError("图表快照已变化 请重新读取")

        nodes = {node["guid"]: node for node in before["nodes"]}
        seen = set()
        for field in ("removeComments", "nodeComments"):
            items = request[field]
            if not isinstance(items, list) or len(items) > 512:
                raise RuntimeError("每类注释编辑必须为不超过 512 项的数组")
            for item in items:
                fields = {"nodeGuid", "expectedText"}
                if field == "nodeComments":
                    fields.add("text")
                if not isinstance(item, dict) or set(item) != fields:
                    raise RuntimeError("注释编辑字段不符")
                key = item["nodeGuid"]
                if not isinstance(key, str) or key not in nodes or key in seen:
                    raise RuntimeError("注释目标不存在或重复")
                seen.add(key)
                node = nodes[key]
                if node["nodeComment"] != item["expectedText"] or node["isComment"] != (field == "removeComments"):
                    raise RuntimeError("注释原文或类型不符")
                if field == "nodeComments":
                    _text(item["text"], "节点正文", False)

        report = {"graph": graph_path, "dryRun": dry_run, "removeCount": len(request["removeComments"]), "replaceCount": len(request["nodeComments"]), "saved": False}
        if dry_run or not seen:
            return json.dumps(report, ensure_ascii=False)

        graph = unreal.load_object(None, graph_path)
        require_write_access(graph)
        result = json.loads(unreal.BBBBlueprintEditorLibrary.edit_blueprint_graph_comments(graph, json.dumps(request, ensure_ascii=False)))
        if result.get("error"):
            raise RuntimeError(result["error"])
        report.update(result)
        return json.dumps(report, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    @_annotation_documentation
    def add_blueprint_comment_node(graph_path: str, expected_snapshot: str, text: str, x: int, y: int, width: int, height: int, dry_run: bool = True) -> str:
        """
        /**
         * 在明确空白位置添加独立说明框 保留所有原有节点 连线及注释
         * @param graph_path\t项目蓝图图表完整路径 支持状态机子图
         * @param expected_snapshot\t当前逻辑快照中的 snapshot
         * @param text\t完整简体中文正文 支持换行
         * @param x\t说明框左上角横坐标
         * @param y\t说明框左上角纵坐标
         * @param width\t说明框宽度
         * @param height\t说明框高度
         * @param dry_run\t是否只读预览
         * @return 新增说明框身份及逻辑保持结果 不编译或保存
         */
        """

        _text(text, "说明框正文")
        if type(dry_run) is not bool or any(type(value) is not int for value in (x, y, width, height)):
            raise RuntimeError("预览标记必须为布尔值 坐标和尺寸必须为整数")
        if not 200 <= width <= 4096 or not 100 <= height <= 4096 or max(abs(x), abs(y)) > 1000000:
            raise RuntimeError("说明框尺寸或坐标超出支持范围")

        before = json.loads(BBBBlueprintGraphToolset._graph_snapshot(graph_path))
        if not expected_snapshot or before["snapshot"] != expected_snapshot:
            raise RuntimeError("图表快照已变化 请重新读取后添加说明框")

        report = {"graph": graph_path, "text": text, "bounds": [x, y, width, height], "dryRun": dry_run, "added": False, "logicUnchanged": True, "saved": False}
        for node in before["nodes"]:
            if node["isComment"] and node["nodeComment"] == text:
                if (node["x"], node["y"], node["width"], node["height"]) != (x, y, width, height):
                    raise RuntimeError("同正文说明框已存在于其它位置 不重复添加")
                report["nodeGuid"] = node["guid"]
                report["skipped"] = True
                return json.dumps(report, ensure_ascii=False)

            node_width = node.get("width", 200)
            node_height = node.get("height", 100)
            if x < node["x"] + node_width and x + width > node["x"] and y < node["y"] + node_height and y + height > node["y"]:
                raise RuntimeError("说明框必须放在空白位置 禁止覆盖原有节点或说明框 " + node["path"])

        if dry_run:
            return json.dumps(report, ensure_ascii=False)

        graph = unreal.load_object(None, graph_path)
        blueprint = graph.get_outer()
        while blueprint is not None and not isinstance(blueprint, unreal.Blueprint):
            blueprint = blueprint.get_outer()
        if blueprint is None:
            raise RuntimeError("图表必须属于项目蓝图")
        require_write_access(blueprint)
        editor = unreal.BlueprintGraphEditor.get_graph_editor(graph)
        comment = None
        try:
            with unreal.ScopedEditorTransaction("BBB Add Blueprint Comment"):
                blueprint.modify()
                graph.modify()
                comment = unreal.BBBBlueprintEditorLibrary.add_blueprint_comment_node(graph, expected_snapshot, text, x, y, width, height)
                if comment is None:
                    raise RuntimeError("引擎没有创建说明框")
                after = json.loads(BBBBlueprintGraphToolset._graph_snapshot(graph_path))
                original_nodes = {node["guid"]: node for node in before["nodes"]}
                remaining_nodes = {node["guid"]: node for node in after["nodes"] if node["guid"] in original_nodes}
                added = [node for node in after["nodes"] if node["guid"] not in original_nodes]
                if remaining_nodes != original_nodes or after["logicSignature"] != before["logicSignature"] or len(added) != 1:
                    raise RuntimeError("新增后原有图表发生变化 不允许保存")
                target = added[0]
                if not target["isComment"] or target["nodeComment"] != text or target["members"] or (target["x"], target["y"], target["width"], target["height"]) != (x, y, width, height):
                    raise RuntimeError("说明框回读与请求不一致 不允许保存")
                report["nodeGuid"] = target["guid"]
                report["snapshot"] = after["snapshot"]
        except Exception as error:
            if comment is not None:
                editor.remove_comment_node(comment)
            unreal.log_error("[BBBBlueprintComment] 添加失败 未保存 {} {}".format(graph_path, error))
            raise

        report["added"] = True
        unreal.log("[BBBBlueprintComment] 已添加独立说明框 graph={} guid={} 原有节点与连线保持原样".format(graph_path, report["nodeGuid"]))
        return json.dumps(report, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    @_annotation_documentation
    def remove_blueprint_comment_node(graph_path: str, node_guid: str, expected_text: str, dry_run: bool = True) -> str:
        """
        /**
         * 精确删除指定说明框并核验其它节点与连线 不自动编译或保存
         * @param graph_path	项目蓝图图表完整路径
         * @param node_guid	只读快照中的说明框 GUID
         * @param expected_text	必须与现有说明框完全一致的正文
         * @param dry_run	是否只读预览
         * @return 删除目标及逻辑保持结果
         */
        """
        if type(dry_run) is not bool:
            raise RuntimeError("dry_run 必须为布尔值")

        if not isinstance(node_guid, str) or not node_guid:
            raise RuntimeError("必须提供说明框 GUID")

        if not isinstance(expected_text, str) or not expected_text:
            raise RuntimeError("必须提供说明框现有正文")

        before = json.loads(BBBBlueprintGraphToolset._graph_snapshot(graph_path))
        targets = [node for node in before["nodes"] if node["guid"] == node_guid]
        if len(targets) != 1:
            raise RuntimeError("说明框不存在或 GUID 不唯一 请重新读取图表")

        target = targets[0]
        if target["nodeClass"] != "/Script/UnrealEd.EdGraphNode_Comment":
            raise RuntimeError("只允许删除说明框 禁止删除逻辑节点")

        if target["nodeComment"] != expected_text:
            raise RuntimeError("说明框正文已变化 请重新确认删除目标")

        graph = unreal.load_object(None, graph_path)
        blueprint = graph.get_typed_outer(unreal.Blueprint)
        if not isinstance(blueprint, unreal.Blueprint):
            raise RuntimeError("图表必须属于蓝图")

        report = {
            "graph": graph_path,
            "nodeGuid": node_guid,
            "text": expected_text,
            "dryRun": dry_run,
            "removed": False,
            "logicUnchanged": True,
            "saved": False,
        }
        if dry_run:
            return json.dumps(report, ensure_ascii=False)

        require_write_access(blueprint)
        editor = unreal.BlueprintGraphEditor.get_graph_editor(graph)
        comments = [node for node in editor.list_comment_nodes() if node.get_path_name() == target["path"]]
        if len(comments) != 1:
            raise RuntimeError("说明框对象与快照不一致 不执行删除")

        try:
            with unreal.ScopedEditorTransaction("BBB Remove Blueprint Comment"):
                blueprint.modify()
                graph.modify()
                comments[0].modify()
                editor.remove_comment_node(comments[0])

                after = json.loads(BBBBlueprintGraphToolset._graph_snapshot(graph_path))
                expected_nodes = {node["guid"]: node for node in before["nodes"] if node["guid"] != node_guid}
                actual_nodes = {node["guid"]: node for node in after["nodes"]}
                if actual_nodes != expected_nodes or after["logicSignature"] != before["logicSignature"]:
                    raise RuntimeError("删除后图表回读不符 不允许保存 请撤销本次说明框删除")
        except Exception as error:
            unreal.log_error("[BBBBlueprintComment] 删除失败 尚未保存 {} {}".format(graph_path, error))
            raise

        report["removed"] = True
        report["snapshot"] = after["snapshot"]
        unreal.log("[BBBBlueprintComment] 已删除说明框 graph={} guid={} 其它节点与连线保持原样".format(graph_path, node_guid))
        return json.dumps(report, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    @_annotation_documentation
    def inspect_blueprint_graph(graph_path: str, view: str = "overview", node_guids: list[str] = [], offset: int = 0, limit: int = 40, expected_snapshot: str = "") -> str:
        """
        /**
         * 只读返回逻辑引用 原有注释及显示几何 不探测创建节点
         * @param graph_path	项目蓝图图表完整路径
         * @return 语义快照与无法解析的信息
         */
        """
        if not isinstance(graph_path, str) or not graph_path.startswith("/Game/"):
            raise RuntimeError("只允许读取项目蓝图图表")

        graph = unreal.load_object(None, graph_path)
        if not isinstance(graph, unreal.EdGraph):
            raise RuntimeError("目标不是蓝图图表")

        from MCP.mcp_result import graph_view
        result = json.loads(BBBBlueprintGraphToolset._graph_snapshot(graph_path))
        if view == "geometry":
            result = json.loads(unreal.BBBBlueprintEditorLibrary.inspect_blueprint_graph_snapshot(graph))
        if result.get("error"):
            raise RuntimeError("蓝图语义读取失败 " + result["error"])

        return json.dumps(graph_view(result, view, node_guids, offset, limit, expected_snapshot), ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def create_blueprint_graph_node(graph_path: str, node_type_id: str, position_x: int, position_y: int) -> str:
        """
        /**
         * 在项目图表创建明确节点 支持状态转换等嵌套图 不依赖直属蓝图缓存
         * @param graph_path	目标图表的完整对象路径
         * @param node_type_id	编辑器可用节点的完整类型名称
         * @param position_x	节点横坐标
         * @param position_y	节点纵坐标
         * @return 新节点路径 类型及实际引脚索引
         */
        """
        graph = unreal.load_object(None, graph_path)
        if not graph_path.startswith("/Game/") or not isinstance(graph, unreal.EdGraph):
            raise RuntimeError("需要明确的项目蓝图图表")
        require_write_access(graph)
        editor = unreal.BlueprintGraphEditor.get_graph_editor(graph)
        available = list(editor.list_available_nodes([]))
        matches = [str(value) for value in available if str(value).casefold() == node_type_id.casefold()]
        if len(matches) != 1:
            leaf = node_type_id.rsplit("|", 1)[-1].casefold()
            candidates = [str(value) for value in available if leaf in str(value).replace(" ", "").casefold()]
            raise RuntimeError("节点类型必须唯一且可用: " + json.dumps(candidates[:20], ensure_ascii=False))
        node = editor.create_node_from_name(matches[0], unreal.Vector2D(position_x, position_y), [])
        if node is None:
            raise RuntimeError("节点创建失败")
        info = unreal.BlueprintToolset.get_node_infos([node])[0]
        return json.dumps({"node": node.get_path_name(), "type": matches[0],
            "inputs": [{"name": pin.name, "index": pin.pin_id.index_id} for pin in info.input_pins],
            "outputs": [{"name": pin.name, "index": pin.pin_id.index_id} for pin in info.output_pins]}, ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def extract_update_function(graph_path: str, node_guids: list[str], function_name: str, dry_run: bool = True) -> str:
        """提取单入口顺序更新片段为线程安全函数 拒绝跨边界数据线 编译保存后交接"""
        import importlib
        import BBBBlueprintFunctionRefactor
        return json.dumps(importlib.reload(BBBBlueprintFunctionRefactor).extract_update_function(
            graph_path, node_guids, function_name, dry_run), ensure_ascii=False)

    @mcp_tool
    @staticmethod
    def convert_notify_blueprint_to_state(blueprint_path: str, state_class: str, child_paths: list[str]) -> str:
        """
        /**
         * @param blueprint_path	明确普通通知蓝图
         * @param state_class	原生状态通知父类
         * @param child_paths	明确子通知蓝图
         * @return 编译保存结果与父类
         */
        """
        from BBBAssetWritePolicy import require_asset_write
        blueprint = unreal.load_asset(blueprint_path)
        parent = unreal.load_class(None, state_class)
        children = [unreal.load_asset(path) for path in child_paths]
        if not isinstance(blueprint, unreal.Blueprint) or parent is None or any(not isinstance(item, unreal.Blueprint) for item in children):
            raise RuntimeError('需要明确通知蓝图 原生状态类与子类')
        require_asset_write([blueprint] + children)
        if not unreal.BBBBlueprintEditorLibrary.convert_notify_blueprint_to_state(blueprint, parent):
            raise RuntimeError('通知类型转换失败 不保存')
        for child in children:
            unreal.BlueprintEditorLibrary.compile_blueprint(child)
            if child.get_editor_property('status') != unreal.BlueprintStatus.BS_UP_TO_DATE:
                raise RuntimeError('子通知编译失败 不保存: ' + child.get_path_name())
        for item in [blueprint] + children:
            if not unreal.EditorAssetLibrary.save_loaded_asset(item, False):
                raise RuntimeError('通知保存失败')
        return json.dumps({'saved': True, 'blueprint': blueprint_path, 'children': child_paths, 'parent': state_class}, ensure_ascii=False)


_registration = Registration([BBBBlueprintGraphToolset])
