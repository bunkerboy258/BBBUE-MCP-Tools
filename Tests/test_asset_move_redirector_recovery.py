import ast
import json
from pathlib import Path
from types import SimpleNamespace
import unittest


class RedirectorRecoveryTests(unittest.TestCase):
    """/** 核对迁移恢复入口的精确对象身份、范围与删除后验证。 */"""

    def setUp(self):
        source = Path(__file__).resolve().parents[1] / "Scripts/BBBAssetMoveRecovery.py"
        tree = ast.parse(source.read_text(encoding="utf-8-sig"))
        functions = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
        self.deleted = []
        self.references = []
        self.old, self.new = "/Game/Old/A", "/Game/New/B"
        self.target = self.new + ".B"
        self.record = SimpleNamespace(asset_name="A", asset_class_path="/Script/CoreUObject.ObjectRedirector",
                                      get_tag_value=lambda key: "ObjectRedirector'" + self.target + "'")
        destination = SimpleNamespace(asset_name="B", asset_class_path="/Script/Engine.AnimBlueprint")
        registry = SimpleNamespace(scan_paths_synchronous=lambda *a, **k: None,
                                   get_assets_by_package_name=lambda p: [destination if p == self.new else self.record])

        def cleanup(paths, dry_run):
            if not dry_run:
                self.deleted.extend(paths)
            return json.dumps({"success": True})

        maintenance = SimpleNamespace(
            _move_registry=lambda: registry, _move_class_path=str, _move_path=str,
            _move_referencers=lambda reg, path: self.references, _move_primary_assets=iter,
            _move_existing_filename=str, _move_dirty_packages=lambda: [], require_asset_write=lambda scope: None,
            _move_file_sha256=lambda path: "changed",
            _verify_asset_moves_json=lambda rows: json.dumps({"success": True, "results": [
                {"old_file_exists": self.old not in self.deleted, "old_referencers": self.references}]}),
            BBBAssetMaintenanceToolset=SimpleNamespace(delete_asset_redirectors=cleanup))

        class Blueprint:
            def generated_class(self):
                return SimpleNamespace(get_path_name=lambda: "/Game/New/B.B_C")

        unreal = SimpleNamespace(Blueprint=Blueprint, load_object=lambda *a, **k: Blueprint(),
                                 get_default_object=lambda c: SimpleNamespace(get_path_name=lambda: "/Game/New/B.Default__B_C"),
                                 log=lambda line: None, log_error=lambda line: None)
        self.runtime = {"maintenance": maintenance, "json": json, "McpExecutionError": RuntimeError,
                        "os": SimpleNamespace(path=SimpleNamespace(isfile=lambda path: True)),
                        "unreal": unreal, "importlib": SimpleNamespace(reload=lambda m: m)}
        exec(compile(ast.Module(body=functions, type_ignores=[]), str(source), "exec"), self.runtime)
        self.runtime["_save_consolidated_targets"] = lambda assets: None
        self.report = {"assets": [{"source": self.old, "destination": self.new, "source_object": self.old + ".A",
                                    "destination_object": self.target, "class_path": destination.asset_class_path,
                                    "source_sha256": "original"}],
                       "object_results": [{"source": self.old, "renamed": True}], "referencer_packages": []}

    def test_exact_unreferenced_redirector_is_removed_and_verified(self):
        for old, new in (("A", "B"), ("A_C", "B_C"), ("Default__A_C", "Default__B_C")):
            with self.subTest(name=old):
                self.deleted.clear()
                self.record.asset_name = old
                self.target = self.new + "." + new
                result = self.runtime["resume"](self.report)
                self.assertTrue(result["success"])
                self.assertEqual(self.deleted, [self.old])

    def test_other_target_or_remaining_reference_prevents_delete(self):
        for name, target, refs in (("A", "/Game/Other/A.A", []), ("A", self.target, ["/Game/Other"]),
                                   ("A_C", self.target, []), ("Other", self.target, [])):
            with self.subTest(name=name, target=target, refs=refs):
                self.record.asset_name, self.target, self.references = name, target, refs
                with self.assertRaises(RuntimeError):
                    self.runtime["resume"](self.report)
                self.assertEqual(self.deleted, [])

    def test_real_asset_is_never_treated_as_redirector(self):
        self.record.asset_class_path = "/Script/Engine.StaticMesh"
        with self.assertRaises(RuntimeError):
            self.runtime["resume"](self.report)
        self.assertEqual(self.deleted, [])


if __name__ == "__main__":
    unittest.main()
