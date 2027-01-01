import ast
import builtins
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


class WeaponHandlingEquipTests(unittest.TestCase):
    """/** 装备采样只通过玩家物品输入入包并核对实际持有 */"""

    def setUp(self):
        """/** @return 隔离 UE 访问并加载唯一装备入口 */"""
        tree = ast.parse((Path(__file__).resolve().parents[1] / "Scripts/BBBWeaponHandlingTools.py").read_text(encoding="utf-8-sig"))
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "sample_runtime")
        self.world = object()
        self.definition_type = type("EquipmentDefinition", (), {})
        self.definition = self.definition_type()
        self.definition.get_editor_property = Mock(return_value="Weapon")
        self.controller = SimpleNamespace(get_active_item=Mock(return_value=None),
            get_item_slot_count=Mock(return_value=0), get_item_definition=Mock(),
            get_quick_access_slot_count=Mock(return_value=5), get_item_instance_id=Mock(return_value="stable_identity"),
            submit_item_add=Mock(return_value=True), submit_item_move=Mock(return_value=True), submit_item_select=Mock(return_value=True))
        self.defaults = Mock()
        self.defaults.get_editor_property.return_value = self.definition
        self.engine = SimpleNamespace(
            UnrealEditorSubsystem=object(), BBBEquipmentDefinition=self.definition_type,
            get_editor_subsystem=Mock(return_value=SimpleNamespace(get_game_world=lambda: self.world)),
            load_class=Mock(return_value="equipment_class"),
            get_default_object=Mock(return_value=self.defaults),
            GameplayStatics=SimpleNamespace(get_player_controller=Mock(return_value=self.controller)), log=Mock())
        scope = {"unreal": self.engine, "builtins": builtins}
        exec(compile(ast.Module(body=[function], type_ignores=[]), "weapon_equip", "exec"), scope)
        self.call = scope["sample_runtime"]

    def test_missing_item_submits_add_and_waits_for_slot(self):
        """/** @return 按正式定义提交物品添加 等待实际入包 */"""
        result = self.call("equip", 8, "/Game/Weapon.Weapon_C")
        self.assertEqual(result["state"], "add_submitted")
        self.defaults.get_editor_property.assert_called_once_with("Definition")
        self.controller.submit_item_add.assert_called_once_with("Weapon", 1)
        self.controller.submit_item_select.assert_not_called()
        self.controller.submit_item_move.assert_not_called()

    def test_missing_definition_is_rejected_before_add(self):
        """/** @return 装备缺少定义时不提交添加 */"""
        self.defaults.get_editor_property.return_value = None
        with self.assertRaises(RuntimeError):
            self.call("equip", 8, "/Game/Weapon.Weapon_C")
        self.controller.submit_item_add.assert_not_called()

    def test_rejected_add_does_not_report_success(self):
        """/** @return 添加被拒绝时明确失败 */"""
        self.controller.submit_item_add.return_value = False
        with self.assertRaisesRegex(RuntimeError, "物品添加输入未接受"):
            self.call("equip", 8, "/Game/Weapon.Weapon_C")
        self.controller.submit_item_select.assert_not_called()

    def test_existing_item_is_moved_by_public_api_then_selected(self):
        """/** @return 已入包装备使用稳定身份移动到快捷格 再提交选择 不直接修改背包 */"""
        self.controller.get_item_slot_count.return_value = 12
        self.controller.get_item_definition.side_effect = [None] * 11 + [self.definition]
        result = self.call("equip", 8, "/Game/Weapon.Weapon_C")
        self.assertEqual(result["state"], "move_submitted")
        self.controller.submit_item_move.assert_called_once_with(11, 0, "stable_identity")
        self.controller.submit_item_select.assert_not_called()
        self.controller.submit_item_add.assert_not_called()

    def test_select_waits_for_target_definition_in_quick_slot(self):
        """/** @return 快捷格已出现目标定义后才选择 不依赖同帧包处理顺序 */"""
        self.controller.get_item_slot_count.return_value = 1
        self.controller.get_item_definition.return_value = self.definition
        result = self.call("equip", 8, "/Game/Weapon.Weapon_C")
        self.assertEqual(result["state"], "select_submitted")
        self.controller.submit_item_move.assert_not_called()
        self.controller.submit_item_select.assert_called_once_with(0)

    def test_already_held_item_is_confirmed_without_new_input(self):
        """/** @return 实际主手已经是目标类型时只返回事实 不重复注入或切换 */"""
        active = Mock()
        active.get_class.return_value = "equipment_class"
        active.get_path_name.return_value = "held_weapon"
        self.controller.get_active_item.return_value = active
        result = self.call("equip", 8, "/Game/Weapon.Weapon_C")
        self.assertEqual(result["state"], "equipped")
        self.controller.submit_item_move.assert_not_called()
        self.controller.submit_item_select.assert_not_called()

    def test_rejected_move_does_not_select_wrong_item(self):
        """/** @return 移动输入拒绝时明确失败 不误选快捷格原有装备 */"""
        self.controller.get_item_slot_count.return_value = 2
        self.controller.get_item_definition.side_effect = [None, self.definition]
        self.controller.submit_item_move.return_value = False
        with self.assertRaisesRegex(RuntimeError, "移动输入未接受"):
            self.call("equip", 8, "/Game/Weapon.Weapon_C")
        self.controller.submit_item_select.assert_not_called()

    def test_rejected_select_does_not_report_equipped(self):
        """/** @return 选择输入拒绝时不将已提交移动冒充实际装备成功 */"""
        self.controller.get_item_slot_count.return_value = 1
        self.controller.get_item_definition.return_value = self.definition
        self.controller.submit_item_select.return_value = False
        with self.assertRaisesRegex(RuntimeError, "选择输入未接受"):
            self.call("equip", 8, "/Game/Weapon.Weapon_C")
