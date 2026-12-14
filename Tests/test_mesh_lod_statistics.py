import ast
import json
import re
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Scripts'))
import BBBMcpCapabilities as capabilities


class MeshLodStatisticsTests(unittest.TestCase):
    """/** 通用网格分档统计的只读契约 */"""

    def setUp(self):
        """/** @return 无编辑器的网格与几何读取替身 */"""
        source = Path(__file__).resolve().parents[1] / 'Scripts/BBBGenericEditorToolset.py'
        tree = ast.parse(source.read_text(encoding='utf-8-sig'))
        function = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
                        and node.name == 'inspect_mesh_lod_statistics')
        function.decorator_list = []
        self.engine = Mock()
        self.engine.SkeletalMesh = type('SkeletalMesh', (), {})
        self.engine.StaticMesh = type('StaticMesh', (), {})
        self.engine.EditorLoadingAndSavingUtils.get_dirty_content_packages.return_value = []
        self.mesh = self.engine.SkeletalMesh()
        self.mesh.get_outermost = Mock(return_value=types.SimpleNamespace(get_path_name=lambda: '/Game/Zombie'))
        self.mesh.get_editor_property = Mock(return_value=[])
        self.engine.load_asset.return_value = self.mesh
        self.subsystem = self.engine.get_editor_subsystem.return_value
        self.subsystem.get_lod_count.return_value = 2
        self.subsystem.get_num_verts.side_effect = [200, 80]
        self.subsystem.get_num_sections.return_value = 1
        self.subsystem.get_lod_material_slot.return_value = 0
        self.native = self.engine.BBBBlueprintEditorLibrary.inspect_skeletal_mesh_render_data
        self.native.return_value = json.dumps({'meshes': [{'lods': [
            {'lod': 0, 'triangles': 300, 'renderVertices': 200, 'sections': [{'materialSlot': 0}]},
            {'lod': 1, 'triangles': 110, 'renderVertices': 80, 'sections': [{'materialSlot': 0}]}]}]})
        scope = {'unreal': self.engine, 're': re, 'json': json}
        exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), 'exec'), scope)
        self.inspect = scope['inspect_mesh_lod_statistics']

    def test_invalid_or_repeated_paths_are_rejected_before_loading(self):
        """/** @return 无效路径和重复路径不进入资源读取 */"""
        for paths in ([], ['/Game/X', '/Game/X'], ['/Engine/X'], ['/Game/X.X'], [7]):
            with self.assertRaises(RuntimeError):
                self.inspect(paths)
        self.engine.load_asset.assert_not_called()

    def test_skeletal_render_lods_report_triangle_and_vertex_counts(self):
        """/** @return 骨骼网格读取真实渲染档并保持资源只读 */"""
        result = json.loads(self.inspect(['/Game/Zombie']))
        lods = result['meshes'][0]['lods']
        self.assertEqual([(row['triangles'], row['renderVertices']) for row in lods], [(300, 200), (110, 80)])
        self.assertEqual(lods[0]['sectionMaterialSlots'], [0])
        self.assertTrue(result['readOnly'])
        self.assertEqual(result['geometrySource'], 'RenderData')
        self.native.assert_called_once_with([self.mesh])
        self.engine.EditorAssetLibrary.save_loaded_asset.assert_not_called()

    def test_unavailable_render_data_does_not_report_source_triangles(self):
        """/** @return 拷贝失败明确返回缺失 不把其它档位冒充渲染结果 */"""
        self.native.return_value = json.dumps({'meshes': [{'unavailableReason': 'RENDER_DATA_UNAVAILABLE', 'lods': []}]})
        result = json.loads(self.inspect(['/Game/Zombie']))
        self.assertTrue(all(row['triangles'] is None for row in result['meshes'][0]['lods']))
        self.assertTrue(all(row['triangleUnavailableReason'] == 'RENDER_DATA_UNAVAILABLE' for row in result['meshes'][0]['lods']))

    def test_dirty_mesh_is_rejected(self):
        """/** @return 未保存网格被拒绝且不会访问原生渲染数据 */"""
        self.engine.EditorLoadingAndSavingUtils.get_dirty_content_packages.return_value = [
            types.SimpleNamespace(get_path_name=lambda: '/Game/Zombie')]
        with self.assertRaises(RuntimeError):
            self.inspect(['/Game/Zombie'])
        self.native.assert_not_called()

    def test_missing_native_inspector_reports_unsupported(self):
        """/** @return 缺少原生接口时保留顶点与区段并报告三角面不可读 */"""
        del self.engine.BBBBlueprintEditorLibrary
        result = json.loads(self.inspect(['/Game/Zombie']))
        self.assertTrue(all(row['triangles'] is None for row in result['meshes'][0]['lods']))
        self.assertTrue(all(row['triangleUnavailableReason'] == 'RENDER_INSPECTOR_UNAVAILABLE'
                            for row in result['meshes'][0]['lods']))

    def test_inconsistent_native_lod_is_not_reported_as_valid(self):
        """/** @return 顶点数量不一致时不把原生数据冒充有效渲染档 */"""
        self.native.return_value = json.dumps({'meshes': [{'lods': [
            {'lod': 0, 'triangles': 300, 'renderVertices': 199, 'sections': [{'materialSlot': 0}]},
            {'lod': 1, 'triangles': 110, 'renderVertices': 80, 'sections': [{'materialSlot': 0}]}]}]})
        rows = json.loads(self.inspect(['/Game/Zombie']))['meshes'][0]['lods']
        self.assertEqual((rows[0]['triangles'], rows[0]['triangleUnavailableReason']), (None, 'RENDER_LOD_MISMATCH'))
        self.assertEqual(rows[1]['triangles'], 110)

    def test_static_mesh_uses_native_render_counts(self):
        """/** @return 静态网格直接读取各档渲染数据 */"""
        mesh = self.engine.StaticMesh()
        mesh.get_outermost = self.mesh.get_outermost
        mesh.get_editor_property = Mock(return_value=[])
        mesh.get_num_lods = Mock(return_value=1)
        mesh.get_num_sections = Mock(return_value=2)
        mesh.get_num_vertices = Mock(return_value=40)
        mesh.get_num_triangles = Mock(return_value=50)
        self.engine.load_asset.return_value = mesh
        row = json.loads(self.inspect(['/Game/Zombie']))['meshes'][0]['lods'][0]
        self.assertEqual((row['triangles'], row['renderVertices'], row['sections']), (50, 40, 2))
        self.native.assert_not_called()

    def test_contract_exposes_only_read_access(self):
        """/** @return 工具契约在编辑器与测试环境保持只读 */"""
        baseline = json.loads((ROOT / 'Tests/tool_schema_baseline.json').read_text(encoding='utf-8'))
        schema = baseline['BBBGenericEditorToolset']['inspect_mesh_lod_statistics']['inputSchema']
        contract = capabilities.tool_contract('BBBGenericEditorToolset', 'inspect_mesh_lod_statistics', schema)
        self.assertEqual(contract['id'], 'editor.inspect_mesh_lod_statistics')
        self.assertEqual((contract['access'], contract['world']), ('read', 'any'))
        self.assertEqual(capabilities.write_scope(contract, {'mesh_paths': ['/Game/Zombie']}), ([], True))


if __name__ == '__main__':
    unittest.main()
