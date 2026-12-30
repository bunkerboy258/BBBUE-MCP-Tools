# 重定向资产审计与独立资产准备

Bootstrap 统一注册。通过 `find_tools` 搜索 `retarget`，使用 `describe_tool` 获取选中工具的参数。

- `inspect_retargeter(asset_path)` 使用官方控制器读取操作栈的启用状态和设置，返回源目标网格、IK Rig 和 Perforce 连接状态。
- `inspect_animation_poses(asset_paths, mesh_path="", sample_count=13)` 使用原始动画数据采样根、骨盆、双侧髋膝踝脚尖及手脚 IK，返回组件空间位置、四元数与 FK/IK 关系，可直接比较大腿与小腿方向。`sample_count=0` 检查全部帧。空网格使用动画骨架。指定网格必须与动画骨架一致。结果仅通过 MCP 返回，不写诊断文件。

两者不修改或保存资产。局部 IK 轨道是否恒定不能单独用作失败判据；应与源动画的组件空间关系对照。正式重定向与资产写入应由对应资产工具执行并遵守独占签出规则。

`configure_root_motion_retargeter(asset_path, source_mesh_path)` 配置已独占签出或打开添加的独立重定向器与源动画预览网格。源根骨通过专用 setter 设置为 root，并核验七组辅助 IK 骨映射后保存。完成后须用 `inspect_retargeter` 独立回读操作栈。

该配置保留已有姿势与 FK 设置，移除 Run IK Rig，明确复制源 root 的运动及高度。末端标准 Pin Bones 操作把辅助 IK 骨设置为重定向后手脚的组件空间变换。它不复制原始源 IK 局部轨道；仅用于辅助 IK 骨跟随手脚的动画需求，不能用它处理 IK 与手脚需要保持独立轨迹的动画。

`open_new_assets_for_add(asset_paths)` 仅为明确列出的、尚未纳入版本控制的自有资产打开 Perforce 添加。已打开添加的包直接跳过，受控或存在冲突的包拒绝处理。不提交或操作引用资产。

`retarget_sequences(source_paths, retargeter_path, target_folder, overwrite=False, reference_content_directory="", reference_skeleton_path="", dry_run=False)` 使用官方批量重定向，每批最多 32 条，目标限定在自有目录。外部 Content 来源需同时提供目录和骨架包路径，先加载骨架并核对来源骨架与重定向器源网格骨序；烘焙期间保持独立参考挂载，调用结束后关闭。`dry_run=True` 只核对，不写入。覆盖必须显式开启并满足资产写入策略；逐条预检旧目标与来源时长、浮点曲线，以及旧目标通知、同步标记和非浮点曲线。覆盖时先烘焙到临时目录，验证骨轨和时长；若原生烘焙改变曲线，先在临时动画上恢复旧目标的完整曲线语义。随后仅把非根骨轨原位写入旧动画；旧目标根骨轨保持原样，同时保留旧资产对象、数据库引用、根运动、根锁、加法、播放速率、插值、压缩及通知设置。逐条回读根骨轨和元数据后保存，最后删除临时烘焙资产。拒绝不能无损保持契约的条目；调用方仍需检查手脚 IK 姿势与引用数据库。

`preserve_target_metadata=True` 是同一工具的正式库原位重定向模式，要求 `overwrite=True` 且来源已经在项目内，不接受外部参考目录或骨架参数。它逐条临时烘焙并将全部骨轨（包括 Root）写入既有目标资产，保留目标资产对象、路径、曲线、通知、同步标记、根运动开关、根锁及其他动画设置；保存前后回读核对骨轨与元数据，再删除临时资产。Root 位移与旧目标不同时会报告差值，因此根运动设置保持原样不等于保留旧 Root 轨迹。每次调用最多 32 条；批次失败时报告已保存数量，调用方应从下一条继续。

`set_retarget_pose_bone_rotations(asset_path, skeleton_side, rotations_json)` 修改自有 IK Retargeter 当前源或目标姿势中明确列出的骨骼。`skeleton_side` 为 `source` 或 `target`，`rotations_json` 是骨名到 `[x,y,z,w]` 单位四元数的 JSON 对象，提供绝对旋转偏移。工具校验预览网格骨名、保存资产并回读姿势。修改后用 `inspect_retargeter` 和 `inspect_animation_poses` 分别检查姿势和烘焙结果；不要把逐帧动画补偿当作重定向姿势。

`external.retarget.batch_retarget` 的写入范围是 `target_path`。从外部工程加载源动画时，烘焙结果可能保留源动画通知内的外部 PoseSearch 资产引用。烘焙后检查目标通知及包引用；仅在明确的审核样例不参与运行时检索时，才可移除该样例的源项目通知。不要清理正式动作的通知语义。

## 原生同名删包重建

`retarget.retarget_sequences` 的 `overwrite=true` 与非空 `rebuild_work_folder` 一起启用原生包替换。只接受本项目来源、已有自有同名目标、同一目标目录，每批最多 32 条。不与原位更新混用。先用 `dry_run=true` 核对骨架、时长、引用和可恢复元数据。传入 `referencer_paths` 必须精确匹配目标组以外的引用者，目标、工作目录和引用者均纳入调度范围。

引擎先生成新序列，再将引用切到新对象，删除旧对象并恢复正式包名。所有骨轨包括根骨均来自新烘焙。还原根运动、根锁、加法基准、循环、压缩配置、浮点曲线与同步标记。同长时逐曲线比较完整语义。仅有原始曲线及双脚相对骨盆坐标的裁短片段可以恢复到原长，使用全长原始曲线并按全长重算脚掌位置。带通知事件、来源同步标记或目标变换曲线的资产不接收。

成功时删除工作目录下本批曲线副本。中途异常先查正式包、引用、脏包和工作目录下的 RetargetWork 子目录，用暂存序列恢复未写完的元数据后再清理，禁止直接重放整批。

在原生替换已完成且正式路径和骨架已核验时，把本批实际的 `RetargetWork_<32 位十六进制标识>` 子目录作为 `rebuild_work_folder` 并使用完全相同的源清单，先预检再恢复。此时只恢复元数据，不再删除正式包。曲线回读严格核对名称、时间、键值、插值及其他属性，切线允许 UE 帧率转换产生的舍入误差（绝对或相对误差不超过 1e-5），返回 `maxTangentDelta`。恢复通过才清除暂存序列。
