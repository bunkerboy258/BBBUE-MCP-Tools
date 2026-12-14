import tempfile
import json
from pathlib import Path
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Scripts"))
import BBBMcpCapabilities as capabilities
from MCP.mcp_test_hosts import scene_performance_arguments


class ScenePerformanceTests(unittest.TestCase):
    """/** 检查性能测试不借用资产编辑权限或编辑器省资源设置 */"""

    def test_runtime_schema_baseline_includes_scene_tools(self):
        """/** @return 场景工具纳入公开契约基线 防止工具清单漏项 */"""
        baseline = json.loads((Path(__file__).parent / "tool_schema_baseline.json").read_text(encoding="utf-8"))
        self.assertEqual(set(baseline["BBBMcpRuntimeToolset"]),
                         set(capabilities.source_index("BBBMcpRuntimeToolset")["public_tools"]))

    def test_runtime_controls_and_observation_keep_test_boundaries(self):
        """/** @return 指标只读 机位仅 PIE 资源档位属于运行控制 */"""
        expected = {"inspect_scene_frame_metrics": ("read", "any"),
                    "configure_scene_test_view": ("write", "pie"),
                    "configure_mcp_resources": ("pie", "any")}
        for name, boundary in expected.items():
            contract = capabilities.tool_contract("BBBMcpRuntimeToolset", name, {"type": "object"})
            self.assertEqual((contract["access"], contract["world"]), boundary)
            self.assertEqual(capabilities.write_scope(contract, {}), ([], True))
        requirements = capabilities.native_requirements("BBBMcpRuntimeToolset", "inspect_scene_frame_metrics")
        self.assertEqual(requirements["BBBAnimationGraphEditorLibrary"], {"read_performance_frame_metrics"})

    def test_game_overrides_are_process_arguments_and_preserve_ini(self):
        """/** @return 按游戏配置与引擎画质构造覆盖参数 不改源配置 */"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "Config").mkdir()
            (root / "Engine" / "Config").mkdir(parents=True)
            project_ini = root / "Config" / "DefaultEngine.ini"
            source = "[/Script/Engine.RendererSettings]\nr.RayTracing=True\n[SystemSettings]\nr.Streaming.PoolSize=3000\nr.ViewDistanceScale=1.5\n"
            project_ini.write_text(source, encoding="utf-8")
            (root / "Engine" / "Config" / "BaseScalability.ini").write_text(
                "[ShadowQuality@3]\nr.Shadow.Virtual.MaxPhysicalPages=4096\n", encoding="utf-8")
            argument = scene_performance_arguments(root / "Test.uproject", root)[0]
            self.assertIn("r.RayTracing=1", argument)
            self.assertIn("r.Streaming.PoolSize=3000", argument)
            self.assertIn("r.ViewDistanceScale=1.5", argument)
            self.assertIn("r.Shadow.Virtual.MaxPhysicalPages=4096", argument)
            self.assertTrue(all(value.startswith("[SystemSettingsEditor]:") for value in argument.removeprefix("-ini:Engine:").split(",")))
            self.assertEqual(project_ini.read_text(encoding="utf-8"), source)


if __name__ == "__main__":
    unittest.main()
