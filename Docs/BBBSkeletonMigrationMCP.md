# 通用骨架升级与原位迁移工具集

工具集 `BBBSkeletonMigrationToolset`（域 `skeleton_migration`）已加入 `BBBMcpCapabilities.TOOL_DOMAINS`，随 MCP 宿主启动自动注册，实现位于 `Scripts/BBBSkeletonMigration.py`。

## 工具清单

1. `skeleton_migration.inspect_skeletal_meshes_batch(mesh_paths)`：批量只读核查骨骼网格的骨架、档位、形变目标、材质槽、插槽与物理资产。
2. `skeleton_migration.setup_compatible_skeletons(skeleton_path, compatible_skeleton_paths, preview_mesh_path="")`：为项目主骨架登记兼容骨架列表并可选绑定预览网格。
3. `skeleton_migration.set_skeleton_sockets(skeleton_path, sockets_json)`：按精确局部变换新增或更新目标骨架上的 `USkeletalMeshSocket`。
4. `skeleton_migration.retarget_sequences_to_skeleton(sequence_paths, retargeter_path, target_skeleton_path, target_mesh_path)`：批量将现有 `UAnimSequence` 原位重定向并切换至新骨架，保留全部通知、曲线、资产路径与 GUID。
5. `skeleton_migration.rebind_animation_assets_skeleton(asset_paths, target_skeleton_path, preview_mesh_path="")`：批量将 `UAnimMontage`、`UBlendSpace`/`UAimOffsetBlendSpace`、`UPoseAsset`、`UPoseSearchSchema`/`Database`、`UAnimBlueprint` 原位切换至新骨架并重绑混合遮罩与重新编译。
6. `skeleton_migration.replace_blueprint_skeletal_meshes(blueprint_path, mesh_replacements, physics_asset_path="")`：替换角色蓝图 CDO 与构造脚本中的骨骼网格引用并重新编译保存。
7. `skeleton_migration.rebind_physics_asset_preview_mesh(physics_asset_path, preview_mesh_path)`：核验全部刚体骨骼存在后更新物理资产预览网格。

## 离线 Blender 批处理脚本

`Scripts/BBBBlenderMigrateUE4ToUE5.py` 用于通过 Blender 5.2+ 后台批量将 UE4 Mannequin 骨架骨骼网格（整身或模块化头盔/背心/裤子/靴子/手套/手臂部件）姿态贴合并无损拆分权重至 UE5 Manny 标准骨架，输出 1:1 厘米级 FBX，配合 `skeletal_import.reimport_skeletal_mesh(..., target_skeleton_path=...)` 原位导回。
