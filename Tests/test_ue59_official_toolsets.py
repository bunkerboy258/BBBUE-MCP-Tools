import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Scripts"))

from BBBMcpCapabilities import tool_contract
from MCP.mcp_contracts import validate_scope_contract


class UE59OfficialToolsetContractTests(unittest.TestCase):
    """/** 验证 UE 5.9 正式版新增官方 Toolsets 的契约与范围规则 */"""

    def _compile_and_validate(self, toolset, name, properties, access_mode="write"):
        schema = {
            "type": "object",
            "properties": properties,
            "required": [],
            "additionalProperties": False,
        }
        contract = tool_contract(toolset, name, schema, name, {"accessMode": access_mode})
        self.assertIsNotNone(contract, f"{toolset}.{name} should not be dropped")
        validate_scope_contract(contract)
        return contract

    def test_anim_blueprint_dsl_read_and_write_contracts(self):
        read_c = self._compile_and_validate(
            "AnimBlueprintToolset.AnimBlueprintDslToolset",
            "Read",
            {"assetPath": {"type": "string"}, "scope": {"type": "string"}},
            access_mode="read",
        )
        self.assertEqual(read_c["id"], "anim_blueprint_dsl.read")
        self.assertEqual(read_c["access"], "read")

        edit_c = self._compile_and_validate(
            "AnimBlueprintToolset.AnimBlueprintDslToolset",
            "Edit",
            {"assetPath": {"type": "string"}, "edits": {"type": "string"}},
            access_mode="write",
        )
        self.assertEqual(edit_c["id"], "anim_blueprint_dsl.edit")
        self.assertEqual(edit_c["access"], "write")
        self.assertEqual(edit_c["scope"], {"fields": ["assetPath"]})
        self.assertEqual(edit_c["completion"], "verified_save")

    def test_session_and_pie_official_toolsets(self):
        lc_ready = self._compile_and_validate(
            "LiveCodingToolset.LiveCodingToolset", "IsLiveCodingReady", {}, access_mode="read"
        )
        self.assertEqual(lc_ready["access"], "read")

        lc_compile = self._compile_and_validate(
            "LiveCodingToolset.LiveCodingToolset", "CompileLiveCoding", {}, access_mode="execute"
        )
        self.assertEqual(lc_compile["scope"], {"kind": "session"})

        inp = self._compile_and_validate(
            "InputToolset.InputToolset", "ApplyInput", {"request": {"type": "object"}}, access_mode="write"
        )
        self.assertEqual(inp["world"], "pie")
        self.assertEqual(inp["scope"], {"kind": "session"})

        cheat = self._compile_and_validate(
            "CheatsToolset.CheatsToolset", "CallCheat", {"cheatName": {"type": "string"}}, access_mode="write"
        )
        self.assertEqual(cheat["world"], "pie")
        self.assertEqual(cheat["scope"], {"kind": "session"})

    def test_execute_mode_readonly_official_toolsets(self):
        undo = self._compile_and_validate(
            "EditorToolset.UndoHistoryToolset", "GetRecentTransactions", {"count": {"type": "integer"}}, access_mode="execute"
        )
        self.assertEqual(undo["access"], "read")

        csv = self._compile_and_validate(
            "PerfToolset.CsvProfilerToolset", "TopStats", {"path": {"type": "string"}}, access_mode="execute"
        )
        self.assertEqual(csv["access"], "read")

    def test_asset_and_actor_scoped_official_toolsets(self):
        phys = self._compile_and_validate(
            "PhysicsToolsets.PhysicsAssetToolset",
            "SetBodyMassScale",
            {"physicsAsset": {"type": "string"}, "boneName": {"type": "string"}, "massScale": {"type": "number"}},
            access_mode="write",
        )
        self.assertEqual(phys["scope"], {"fields": ["physicsAsset"]})

        bt_create = self._compile_and_validate(
            "AIModuleToolset.BehaviorTreeToolset",
            "CreateBehaviorTree",
            {"folderPath": {"type": "object", "properties": {"path": {"type": "string"}}}, "assetName": {"type": "string"}},
            access_mode="write",
        )
        self.assertEqual(bt_create["scope"], {"fields": ["folderPath.path"]})

        geom = self._compile_and_validate(
            "geometry_toolset.geometry_ops.GeometryTools",
            "append_box",
            {"component": {"type": "string"}},
            access_mode="write",
        )
        self.assertEqual(geom["scope"], {"kind": "world", "fields": ["component"]})

        plugin_read = self._compile_and_validate(
            "PluginToolset.PluginToolset", "ListEnabledPlugins", {}, access_mode="read"
        )
        self.assertEqual(plugin_read["access"], "read")

    def test_dangerous_toolsets_remain_blocked(self):
        for toolset, name in [
            ("FileSystemToolset.FileSystemToolset", "ReadFile"),
            ("ShellToolset.ShellToolset", "RunCommand"),
            ("editor_toolset.toolsets.python_scripting.PythonScriptingTools", "execute_python"),
        ]:
            contract = tool_contract(toolset, name, {"type": "object", "properties": {}}, name, {"accessMode": "write"})
            self.assertIsNone(contract, f"{toolset}.{name} must remain blocked")


if __name__ == "__main__":
    unittest.main()
