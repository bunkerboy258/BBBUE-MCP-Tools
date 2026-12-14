# 场景性能读取

`runtime.inspect_scene_frame_metrics` 不修改或保存资产。返回原生引擎帧号、Game/Render/GPU 毫秒、帧间隔、帧率上限、渲染设置和当前 PIE 玩家机位。通过项目的 `BBBAnimationGraphEditorLibrary.read_performance_frame_metrics` 读取指标，缺少依赖时明确失败。

指标属于整个引擎帧，包含测试宿主开销。仅在独立真实渲染宿主、有效玩家视口、固定输出分辨率和画质、充分预热且完成着色器编译后比较。截图采用额外 SceneCapture 的成本必须与稳态采样分开。NullRHI 或零 GPU 耗时返回 `gpu_valid=false`，不能认定场景零成本。不同帧号的样本才计入统计。

`runtime.configure_mcp_resources` 属于宿主运行控制，可在公开网关登记的独立测试宿主调用，不保存配置。测量时可选择 `HighThroughput` 与 `max_fps=0` 解除默认 Economy 的 30 FPS 上限。测试结束后按首次批次身份关闭所属宿主，不改变其它会话宿主。

机位和纹理池等设置随返回值记录；本接口不证明玩家视口分辨率、显存占用、资产视觉质量或完整路线覆盖，调用方须分别核验这些条件。

测试队列容量只统计尚未结束的批次，恢复的历史结果保留原归属与内容，不占用新测试的队列容量。每次测试仍须交付输出并关闭所属宿主。

首次测试可明确传 `test_options.scene_performance=true` 与 `rendering=true`。该模式只通过进程启动参数覆盖项目的编辑器省资源设置：光追按项目 RendererSettings，纹理池、视距和分辨率比例优先采用项目 SystemSettings，Lumen 许可与体积渲染恢复 UE 默认，临时流送内存恢复 50 MB，虚拟阴影页采用当前引擎 Epic 档配置。不修改项目 ini。需要其它平台或画质时另行核对，不能把此模式当成打包版本的等价证明。

设置固定机位后调用现有 `editor.resize_pie_window` 调整唯一浮动 PIE 窗口，再回读 `viewport_size` 确认真实渲染尺寸。不以 GameUserSettings 的期望分辨率或窗口外框尺寸冒充玩家视口分辨率。

`runtime.configure_scene_test_view(position, rotation, width=1920, height=1080, quality=3, fov=90)` 仅允许受限测试宿主的 PIE 世界。设置临时相机、运行时分辨率与统一画质，拒绝无玩家或非法参数；相机随 PIE 世界销毁。随后读取帧指标和截图核对机位，单独确认实际视口尺寸。该接口不保存资产或用户设置。
