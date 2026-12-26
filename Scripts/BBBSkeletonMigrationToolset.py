import unreal

from BBBMcpCapabilities import mcp_tool
from toolset_registry.registration import Registration


MCP_INPUTS = {
    "set_skeleton_sockets": {
        "sockets_json": {
            "type": "array",
            "minItems": 1,
            "maxItems": 64,
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "boneName": {"type": "string"},
                    "location": {"$ref": "#/$defs/Vector3"},
                    "rotation": {"$ref": "#/$defs/Vector3"},
                    "scale": {"$ref": "#/$defs/Vector3"},
                    "forceAlwaysAnimated": {"type": "boolean"},
                },
                "required": ["name", "boneName", "location", "rotation"],
                "additionalProperties": False,
            },
        },
    },
}


@unreal.uclass()
class BBBSkeletonMigrationToolset(unreal.ToolsetDefinition):
    """/** 通用骨架升级与跨骨架原位迁移工具集 */"""

    @mcp_tool
    @staticmethod
    def inspect_skeletal_meshes_batch(mesh_paths: list[str]) -> str:
        """
        /**
         * 批量只读检查骨骼网格的骨架、档位、形变目标、材质槽与物理资产
         * @param mesh_paths\t待检查的骨骼网格资产路径列表(1至64项)
         * @return 逐网格状态摘要 JSON
         */
        """
        import importlib
        import BBBSkeletonMigration
        return importlib.reload(BBBSkeletonMigration).inspect_skeletal_meshes_batch(mesh_paths)

    @mcp_tool
    @staticmethod
    def setup_compatible_skeletons(skeleton_path: str, compatible_skeleton_paths: list[str], preview_mesh_path: str = "") -> str:
        """
        /**
         * 为目标骨架登记兼容骨架列表并可选设置预览骨骼网格
         * @param skeleton_path\t项目主骨架路径
         * @param compatible_skeleton_paths\t兼容骨架路径列表
         * @param preview_mesh_path\t可选预览骨骼网格路径
         * @return 保存后的兼容骨架配置 JSON
         */
        """
        import importlib
        import BBBSkeletonMigration
        return importlib.reload(BBBSkeletonMigration).setup_compatible_skeletons(skeleton_path, compatible_skeleton_paths, preview_mesh_path)

    @mcp_tool
    @staticmethod
    def set_skeleton_sockets(skeleton_path: str, sockets_json: str) -> str:
        """
        /**
         * 按精确局部变换新增或更新目标骨架插槽并保存
         * @param skeleton_path\t目标骨架路径
         * @param sockets_json\t插槽定义数组 JSON(含 name boneName location rotation scale)
         * @return 已更新插槽清单 JSON
         */
        """
        import importlib
        import BBBSkeletonMigration
        return importlib.reload(BBBSkeletonMigration).set_skeleton_sockets(skeleton_path, sockets_json)

    @mcp_tool
    @staticmethod
    def retarget_sequences_to_skeleton(sequence_paths: list[str], retargeter_path: str, target_skeleton_path: str, target_mesh_path: str) -> str:
        """
        /**
         * 将已有动画序列批量原位重定向并切换到新骨架 保留全部通知、曲线与资产路径
         * @param sequence_paths\t待迁移的动画序列路径列表(1至64项)
         * @param retargeter_path\t源骨架到目标骨架的 IK Retargeter 路径
         * @param target_skeleton_path\t目标骨架路径
         * @param target_mesh_path\t目标骨架预览网格路径
         * @return 迁移报告 JSON
         */
        """
        import importlib
        import BBBSkeletonMigration
        return importlib.reload(BBBSkeletonMigration).retarget_sequences_to_skeleton(sequence_paths, retargeter_path, target_skeleton_path, target_mesh_path)

    @mcp_tool
    @staticmethod
    def rebind_animation_assets_skeleton(asset_paths: list[str], target_skeleton_path: str, preview_mesh_path: str = "") -> str:
        """
        /**
         * 批量将蒙太奇、混合空间、姿势资产、PoseSearchSchema/Database 与动画蓝图原位重绑到新骨架
         * @param asset_paths\t待重绑动画资产路径列表(1至64项)
         * @param target_skeleton_path\t目标骨架路径
         * @param preview_mesh_path\t可选预览骨骼网格路径
         * @return 重绑与编译结果 JSON
         */
        """
        import importlib
        import BBBSkeletonMigration
        return importlib.reload(BBBSkeletonMigration).rebind_animation_assets_skeleton(asset_paths, target_skeleton_path, preview_mesh_path)

    @mcp_tool
    @staticmethod
    def replace_blueprint_skeletal_meshes(blueprint_path: str, mesh_replacements: dict[str, str], physics_asset_path: str = "") -> str:
        """
        /**
         * 替换蓝图默认组件与构造脚本中的骨骼网格引用并重新编译保存
         * @param blueprint_path\t目标蓝图路径
         * @param mesh_replacements\t原网格包路径或组件变量名到新网格路径的映射
         * @param physics_asset_path\t可选覆盖物理资产路径
         * @return 替换清单与编译状态 JSON
         */
        """
        import importlib
        import BBBSkeletonMigration
        return importlib.reload(BBBSkeletonMigration).replace_blueprint_skeletal_meshes(blueprint_path, mesh_replacements, physics_asset_path)

    @mcp_tool
    @staticmethod
    def rebind_physics_asset_preview_mesh(physics_asset_path: str, preview_mesh_path: str) -> str:
        """
        /**
         * 校验全部刚体骨骼存在后更新物理资产预览骨骼网格并保存
         * @param physics_asset_path\t目标物理资产路径
         * @param preview_mesh_path\t目标骨架预览网格路径
         * @return 校验与保存结果 JSON
         */
        """
        import importlib
        import BBBSkeletonMigration
        return importlib.reload(BBBSkeletonMigration).rebind_physics_asset_preview_mesh(physics_asset_path, preview_mesh_path)


_registration = Registration([BBBSkeletonMigrationToolset])
