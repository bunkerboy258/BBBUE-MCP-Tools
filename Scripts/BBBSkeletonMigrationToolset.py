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
    def restore_reference_hierarchy(skeleton_path: str, reference_mesh: str, dry_run: bool = True) -> str:
        """
        /**
         * 按指定关联网格的实际参考姿势和骨骼顺序重建骨架
         * @param skeleton_path		目标骨架包
         * @param reference_mesh	已关联的参考网格
         * @param dry_run			仅核对骨名和引用
         * @return 原始与目标骨骼数量及回读状态
         */
        """
        import json
        from BBBAssetWritePolicy import require_write_access

        skeleton = unreal.load_asset(skeleton_path)
        mesh = unreal.load_asset(reference_mesh)
        if not isinstance(skeleton, unreal.Skeleton) or not isinstance(mesh, unreal.SkeletalMesh) or mesh.skeleton != skeleton:
            raise RuntimeError("需要明确的已关联骨架与参考网格")
        if skeleton.get_outermost().get_path_name() != skeleton_path or not skeleton_path.startswith("/Game/"):
            raise RuntimeError("拒绝间接引用")

        modifier = unreal.SkeletonModifier()
        if not modifier.set_skeletal_mesh(mesh):
            raise RuntimeError("无法加载实际参考骨架")
        names = list(modifier.get_all_bone_names())
        old = list(skeleton.get_reference_pose().get_bone_names())
        if not names or not set(names).issubset(old):
            raise RuntimeError("参考骨名并非关联骨架子集")

        if not dry_run:
            require_write_access(skeleton)
            if not unreal.BBBAssetRepairEditorLibrary.restore_reference_hierarchy(mesh, skeleton):
                raise RuntimeError("骨架重建失败 请核对插槽与未保存内容")
            if set(skeleton.get_reference_pose().get_bone_names()) != set(names):
                raise RuntimeError("重建骨架回读骨名不一致")
            if not unreal.EditorAssetLibrary.save_loaded_asset(skeleton, False):
                raise RuntimeError("关联骨架保存失败")
        return json.dumps({"before": len(old), "target": len(names), "saved": not dry_run})

    @mcp_tool
    @staticmethod
    def transfer_mesh_binding(mesh_paths: list[str], reference_mesh: str, task_name: str, operation: str) -> str:
        """
        /**
         * 使用全级源顶点数据转换骨骼网格的参考姿势与权重
         * @param mesh_paths		自有网格包路径列表
         * @param reference_mesh	目标骨架的参考网格
         * @param task_name		项目临时目录下的任务名
         * @param operation		导出 export 预检 check 写入 apply 或回读 verify
         * @return 各网格处理结果
         */
        """
        import json
        import re
        from BBBAssetWritePolicy import require_asset_write

        if operation not in {"export", "check", "apply", "verify"} or not re.fullmatch(r"[A-Za-z0-9_]+", task_name):
            raise RuntimeError("操作或任务名称无效")
        if not 1 <= len(mesh_paths) <= 32 or len(set(mesh_paths)) != len(mesh_paths):
            raise RuntimeError("每批需一至三十二个不重复的网格")
        reference = unreal.load_asset(reference_mesh)
        if not isinstance(reference, unreal.SkeletalMesh) or not reference.skeleton:
            raise RuntimeError("目标参考网格无效")

        meshes = []
        for path in mesh_paths:
            mesh = unreal.load_asset(path)
            if not path.startswith("/Game/_Project/") or not isinstance(mesh, unreal.SkeletalMesh) or mesh.get_outermost().get_path_name() != path:
                raise RuntimeError("需要明确的自有网格 " + path)
            if mesh.get_all_morph_target_names():
                raise RuntimeError("不能忽略形态目标 " + path)
            meshes.append(mesh)

        if operation == "apply":
            require_asset_write(meshes)

        result = {}
        for mesh in meshes:
            path = mesh.get_path_name()
            status = unreal.BBBAssetRepairEditorLibrary.transfer_mesh_binding(mesh, reference, task_name, operation)
            if status != "ok":
                raise RuntimeError(path + " " + status)
            if operation == "apply":
                if not unreal.EditorAssetLibrary.save_loaded_asset(mesh, False):
                    raise RuntimeError("网格保存失败 " + path)
                status = unreal.BBBAssetRepairEditorLibrary.transfer_mesh_binding(mesh, reference, task_name, "verify")
                if status != "ok":
                    raise RuntimeError(path + " " + status)
            result[path] = status
        return json.dumps(result, ensure_ascii=False)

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
    def retarget_sequences_to_skeleton(sequence_paths: list[str], retargeter_path: str, target_skeleton_path: str, target_mesh_path: str, source_paths: list[str] = []) -> str:
        """
        /**
         * 将已有动画序列批量原位重定向并切换到新骨架 保留全部通知、曲线与资产路径
         * @param sequence_paths\t待迁移的动画序列路径列表(1至64项)
         * @param retargeter_path\t源骨架到目标骨架的 IK Retargeter 路径
         * @param target_skeleton_path\t目标骨架路径
         * @param target_mesh_path\t目标骨架预览网格路径
         * @param source_paths\t可选同名等时长原始动画，按目标顺序一一对应
         * @return 迁移报告 JSON
         */
        """
        import importlib
        import BBBSkeletonMigration
        return importlib.reload(BBBSkeletonMigration).retarget_sequences_to_skeleton(sequence_paths, retargeter_path, target_skeleton_path, target_mesh_path, source_paths)

    @mcp_tool
    @staticmethod
    def inspect_sequence_channels(sequence_paths: list[str]) -> str:
        """
        /**
         * 读取动画曲线键摘要 同步标记及通知时间用于批量比对
         * @param sequence_paths 一至六十四个动画包路径
         * @return 保持输入顺序的采样信息
         */
        """
        import BBBSkeletonMigration as service
        return service.inspect_sequence_channels(sequence_paths)

    @mcp_tool
    @staticmethod
    def add_pose_followers(blueprint_path: str, component_names: list[str]) -> str:
        """
        /**
         * 创建共享角色主体姿势的空网格部件 由外观系统在运行时指定资源
         * @param blueprint_path 角色蓝图
         * @param component_names 不重复的新部件名称
         * @return 实际新增数量
         */
        """
        import BBBSkeletonMigration as service
        return service.add_pose_followers(blueprint_path, component_names)

    @mcp_tool
    @staticmethod
    def copy_slot_groups(source_skeleton_path: str, target_skeleton_path: str, slots: list[str]) -> str:
        """
        /**
         * 仅登记指定的蒙太奇槽与分组 不复制骨骼或姿势
         * @param source_skeleton_path 来源骨架
         * @param target_skeleton_path 目标骨架
         * @param slots 槽位名称列表
         * @return 目标分组
         */
        """
        import BBBSkeletonMigration as service
        return service.copy_slot_groups(source_skeleton_path, target_skeleton_path, slots)

    @mcp_tool
    @staticmethod
    def rebuild_authored_poses(sequence_paths: list[str], target_mesh_path: str, bone_map: dict[str, str], pins: dict[str, str]) -> str:
        """
        /**
         * 按组件参考旋转差重建手工动作 目标骨长保持原值
         * @param sequence_paths 手工动作列表
         * @param target_mesh_path 目标骨骼网格
         * @param bone_map 目标骨到源骨的名称表 None 保留目标参考姿态
         * @param pins 辅助骨到目标驱动骨的名称表
         * @return 逐片轨道与通知核对结果
         */
        """
        import BBBSkeletonMigration as service
        return service.rebuild_authored_poses(sequence_paths, target_mesh_path, bone_map, pins)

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
