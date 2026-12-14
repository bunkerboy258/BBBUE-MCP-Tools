import ast
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


SOURCE = Path(__file__).resolve().parents[1] / 'Scripts/BBBBlueprintGraphToolset.py'


class VectorOutputGuardTests(unittest.TestCase):
    """/** 验证方向保护拒绝过期快照和 PIE 不在预检阶段写图 */"""

    def setUp(self):
        tree = ast.parse(SOURCE.read_text(encoding='utf-8-sig'))
        node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'guard_normalized_vector_output')
        node.decorator_list = []
        self.world = None
        self.require = Mock()
        self.editor = Mock()
        pin = SimpleNamespace(get_owning_node=lambda: SimpleNamespace(get_path_name=lambda: 'consumer'))
        self.editor.list_all_nodes.return_value = [SimpleNamespace(get_path_name=lambda path=path: path, find_output_pin=lambda name: SimpleNamespace(list_connected_pins=lambda: [pin]), find_input_pin=lambda name: SimpleNamespace(list_connected_pins=lambda: [pin])) for path in ['normalized', 'fallback']]
        rows = [{'guid': path, 'path': path, 'function': {'name': 'Normal'}} for path in ['normalized', 'fallback']]
        namespace = {'json': json, 'require_write_access': self.require,
            'BBBBlueprintGraphToolset': SimpleNamespace(_graph_snapshot=lambda path: json.dumps({'snapshot': 'current', 'nodes': rows})),
            'unreal': SimpleNamespace(UnrealEditorSubsystem=object, get_editor_subsystem=lambda cls: SimpleNamespace(get_game_world=lambda: self.world),
                load_object=Mock(), load_asset=Mock(), BlueprintGraphEditor=SimpleNamespace(get_graph_editor=lambda graph: self.editor))}
        exec(compile(ast.Module(body=[node], type_ignores=[]), '<vector-guard>', 'exec'), namespace)
        self.call = namespace['guard_normalized_vector_output']
        self.args = dict(graph_path='/Game/_Project/Target.Target:Function', normalized_guid='normalized', fallback_guid='fallback', expected_snapshot='current')

    def test_dry_run_does_not_write(self):
        self.assertTrue(json.loads(self.call(**self.args))['dryRun'])
        self.require.assert_not_called()
        self.editor.add_call_function_node.assert_not_called()

    def test_stale_snapshot_rejects(self):
        self.args['expected_snapshot'] = 'stale'
        with self.assertRaisesRegex(RuntimeError, '快照'):
            self.call(**self.args)
        self.require.assert_not_called()

    def test_pie_rejects(self):
        self.world = object()
        with self.assertRaisesRegex(RuntimeError, 'PIE'):
            self.call(**self.args)
        self.require.assert_not_called()


if __name__ == '__main__':
    unittest.main()
