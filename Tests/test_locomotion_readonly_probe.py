import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


SOURCE = Path(__file__).resolve().parents[1] / 'Scripts/ProbeScripts/probe_locomotion_sync_runtime.py'


class ReadonlyLocomotionProbeTests(unittest.TestCase):
    """/** 验证逐帧探针不改变被测对象且暂停时不重复采样 */"""

    def test_no_runtime_mutation_apis(self):
        tree = ast.parse(SOURCE.read_text(encoding='utf-8-sig'))
        forbidden = {'set_editor_property', 'execute_console_command', 'set_actor_location', 'set_actor_rotation'}
        calls = {node.func.attr for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
        self.assertFalse(calls & forbidden)

    def test_paused_world_skips_duplicate_samples(self):
        tree = ast.parse(SOURCE.read_text(encoding='utf-8-sig'))
        node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'tick')
        namespace = {'unreal': SimpleNamespace(SystemLibrary=SimpleNamespace(get_game_time_in_seconds=lambda world: 1.0))}
        exec(compile(ast.Module(body=[node], type_ignores=[]), '<probe-tick>', 'exec'), namespace)
        world = SimpleNamespace(get_path_name=lambda: 'pie')
        probe = SimpleNamespace(frame_index=0, previous_world_times={}, get_pie_worlds=lambda: [world],
            find_local_anim_instances=lambda world: [(1, 2, 3)], sample_anim_instance=Mock())
        namespace['tick'](probe, 0.016)
        namespace['tick'](probe, 0.016)
        probe.sample_anim_instance.assert_called_once()


if __name__ == '__main__':
    unittest.main()
