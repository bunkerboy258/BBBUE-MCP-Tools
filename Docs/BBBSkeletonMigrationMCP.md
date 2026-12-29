# 通用骨架升级与原位迁移工具集

## 模块角色与手工动作

以下接口依赖同版本的 BBBAssetRepairEditorLibrary。先核实所有输入包和宿主身份。每次操作完成后按返回结果复读已保存的资产。

- `skeleton_migration.add_pose_followers(blueprint_path, component_names)` 在项目角色蓝图中建立 1 至 40 个具名骨骼网格组件。名称必须唯一且未占用。组件挂接到角色主网格，初始隐藏、无碰撞、不独立更新，运行时由外观系统设置网格和领姿组件。
- `skeleton_migration.copy_slot_groups(source_skeleton_path, target_skeleton_path, slots)` 仅复制明确列出的蒙太奇槽及其组，返回槽与组的对应关系。缺失源槽时拒绝操作。此操作不写骨树、插槽、参考姿势或蒙皮。
- `skeleton_migration.rebuild_authored_poses(sequence_paths, target_mesh_path, bone_map, pins)` 每批 1 至 32 条不同的手工动作。名称表从目标骨映射到源骨，同名自动匹配，映射为 None 保留目标参考局部姿势。按组件空间参考旋转差重建，保留目标骨长。pins 指定辅助骨跟随的目标骨，驱动骨须在骨树顺序中先出现。处理后核对模型键数、平台采样键数和通知数量。该入口不适用于有原始动画及已审核重定向器的动作包。

- `skeleton_migration.inspect_sequence_channels(sequence_paths)` 只读查询 1 至 64 个动画序列。每项包含骨架、模型键数、播放倍率、通知名与时长、同步标记、各浮点曲线键数和时间值对的 SHA-256。按对应路径比较源与目标。摘要不包含曲线切线和骨骼轨迹。

UE 5.9 验证了 11 个模块、5 个蒙太奇槽、351 轨手工动作，以及 518 个正式目标与 258 个候选目标从原始动画直接重烘。776 对模型键数一致，其中 52 对含浮点曲线，逐曲线时间和值摘要一致。源动作无通知和同步标记。

工具集 `BBBSkeletonMigrationToolset`（域 `skeleton_migration`）已加入 `BBBMcpCapabilities.TOOL_DOMAINS`，随 MCP 宿主启动自动注册，实现位于 `Scripts/BBBSkeletonMigration.py`。

## 工具清单

1. `skeleton_migration.inspect_skeletal_meshes_batch(mesh_paths)`：批量只读核查骨骼网格的骨架、档位、形变目标、材质槽、插槽与物理资产。
2. `skeleton_migration.setup_compatible_skeletons(skeleton_path, compatible_skeleton_paths, preview_mesh_path="")`：为项目主骨架登记兼容骨架列表并可选绑定预览网格。
3. `skeleton_migration.set_skeleton_sockets(skeleton_path, sockets_json)`：按精确局部变换新增或更新目标骨架上的 `USkeletalMeshSocket`。
4. `skeleton_migration.retarget_sequences_to_skeleton(sequence_paths, retargeter_path, target_skeleton_path, target_mesh_path, source_paths=[])` 原位重定向项目序列，保留目标通知和曲线。默认按数据模型同步平台采样率，跳过已迁移项。可传入顺序对应、同名、等时长且共用一个源骨架的原始序列，强制重烘既有目标。原始序列只读。依赖编辑器库 SynchronizeAnimationSamples。每批使用独立目录并批量清理临时序列。
5. `skeleton_migration.rebind_animation_assets_skeleton(asset_paths, target_skeleton_path, preview_mesh_path="")` 支持蒙太奇、混合空间、瞄准偏移、姿势资产、Pose Search 数据、纯骨骼 Control Rig 和动画蓝图。每批最多 64 项。先处理基础依赖，最后编译主蓝图。
6. `skeleton_migration.replace_blueprint_skeletal_meshes(blueprint_path, mesh_replacements, physics_asset_path="")`：替换角色蓝图 CDO 与构造脚本中的骨骼网格引用并重新编译保存。
7. `skeleton_migration.rebind_physics_asset_preview_mesh(physics_asset_path, preview_mesh_path)`：核验全部刚体骨骼存在后更新物理资产预览网格。

## 序列采样与绑定校验

每批传入 1 到 64 条互不重复的目标序列，默认使用重定向器的源预览网格。先做普通序列，再做引用它们的加法序列。省略 `source_paths` 时只处理尚未切换骨架的序列，按源数据模型修正平台采样。已丢失的高频骨轨必须提供原始序列，不能仅调整采样率。目标采用烘焙结果的帧率和帧数，校验骨架、时长及通知数量后保存。加法基准指向自身时改用序列内对应帧，去除递归引用。

显式原片与源预览网格使用不同骨架包时，工具读取首条原片的 `PreviewSkeletalMesh`，确认它属于原片骨架。逐项核对两个网格的实体骨序、直接父骨、局部参考平移、旋转和缩放，只允许末尾的 `VB ` 虚拟骨不同。校验通过后在本批使用原片网格，重定向器和原片保持只读。缺少网格、实体骨不匹配或同批混用骨架都会在烘焙前拒绝。

UE 5.9 已用两套同源 Manny 网格核验。161 根实体骨一致，原片网格末尾另有 3 个虚拟骨。8 条滑铲动作从原包直接重烘到 68 骨，左脚入铲第 22、23 帧踝高均约 42 厘米，重定向器文件哈希保持不变。

纯骨骼控制绑定限定在 `/Game/_Project/`。必须指定属于目标骨架的预览网格。目标骨名须为原绑定骨名的子集。导入前检查主图骨骼键的默认值，导入后重新编译并回读预览网格、全部骨名与直接父骨。含控制器或其他类型元素的绑定不接受此操作。随后重新编译使用该绑定的动画蓝图，检查层级告警。

UE 5.9 实机核验覆盖 198 个网格的 346 个源级、8 条原包重烘序列和另 181 条普通、99 条加法序列。高频序列回读为 113 键 1 条、125 键 1 条、129 键 6 条。3 条后坐序列的模型与平台采样均为 7 键。另已核对 79 个蒙太奇、7 个瞄准偏移及 1 个一维混合空间。纯骨骼控制绑定重导后图节点和连线保持一致，8 个动画蓝图均编译通过。

## 离线 Blender 批处理脚本

`Scripts/BBBBlenderMigrateUE4ToUE5.py` 用于通过 Blender 5.2+ 后台批量将 UE4 Mannequin 骨架骨骼网格（整身或模块化头盔/背心/裤子/靴子/手套/手臂部件）姿态贴合并无损拆分权重至 UE5 Manny 标准骨架，输出 1:1 厘米级 FBX，配合 `skeletal_import.reimport_skeletal_mesh(..., target_skeleton_path=...)` 原位导回。

## 由原网格恢复参考骨架

先用 `skeleton_migration.restore_reference_hierarchy(skeleton_path, reference_mesh, dry_run=true)` 检查网格已关联的骨架。确认正式引用和插槽父骨后用 `dry_run=false` 按网格真实骨树重建，按同名骨保留平移模式。它会修改共享骨架，调用前必须核对其他引用。按需另行迁移混合遮罩、分组和插槽。

`skeleton_migration.transfer_mesh_binding(mesh_paths, reference_mesh, task_name, operation)` 只接受一至三十二个自有网格，使用项目编辑器库的 TransferMeshBinding。先以 export 导出各源 LOD。文件位于 Saved/temp/任务名 下，按 Game 下的相对目录存放，名称为 网格名.级别.src。每个源顶点依次存放三个 float32 厘米坐标和十二对 uint16 骨骼索引及权重，采用小端序。索引依据网格自己的参考骨骼顺序。

在同一目录制作 .bind 文件，逐点依次写入旧坐标、新坐标、法线与切线旋转四元数 XYZW（均为 float32）和十二对目标索引及权重。权重总和 65535，空位补零。目标索引按参考网格顺序。check 核对原位置、范围和权重，apply 重建所有源级的骨架、参考姿势与权重后保存并回读。verify 可独立逐点复核。工具拒绝形态目标及额外权重配置，自动生成的简化级由网格重建处理。
