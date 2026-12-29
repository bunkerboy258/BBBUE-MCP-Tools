# 通用动画姿势截图

## PIE 正式玩家连续取景

`animation.start_pie_character_motion_capture` 的 `focus_bone` 默认 pelvis，接受实际骨名或插槽名。取景偏移跟随玩家朝向，适合逐帧观察持物接触。设置 `player_view` 为 true 时从玩家相机逐帧读取位置、旋转与视野角并写入 playerCamera，忽略取景偏移和骨名，关闭补光，不包含界面。两种方式均只触发一次单帧捕获，使用未占用的任务目录。

同批次依次启动采集、注入游戏帧输入、回读 `animation.get_pie_character_motion_capture_status`。核对 motion.json 中的帧号、输入完成状态和图片数量。录制增加 GPU 读回与磁盘开销，性能采样单独执行。

使用已注册的 `BBBAnimationMigrationToolset.capture_animation_pose` 渲染指定帧

- 支持人物与武器骨骼网格 不要求前臂辅助骨
- 动画与网格必须使用同一骨架
- 必须在启用渲染的 PIE 宿主中调用
- `focus_bone` 指定观察中心 `camera_offset` 指定相机偏移
- 临时预览对象与截图相机在调用结束后销毁
- 输出图像位于项目 `Saved/Diagnostics/ArmTwist/Captures` 使用者完成检查后删除

## Niagara 固定时刻截图

`BBBGenericEditorToolset.capture_niagara_preview` 接收 `system_path` `age_seconds` 与 `file_name`

在渲染 PIE 中生成临时特效对象 按 120 Hz 步进至指定时间 隔离渲染后销毁临时对象

输出位于 `Saved/Diagnostics/NiagaraCaptures` 不修改源特效 不向关卡保留对象 检查后删除输出

`BBBGenericEditorToolset.inspect_pie_static_mesh_instances` 根据 `mesh_path` 检查 PIE 中生成的物理占位物 返回数量 速度 是否正在物理模拟与剩余寿命
