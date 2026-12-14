# 当前编辑器摄影序列与媒体 UI 材质

`cinematic` 域在唯一资产编辑宿主中创建保存摄影序列并调用原生 Movie Render Queue. 不创建独立编辑器进程. 使用前登记干员并确认目标地图已保存且未运行 PIE.

| 工具 | 主要参数与行为 |
| --- | --- |
| `cinematic.create_shot` | `asset_path` `location` `rotation` 明确序列与世界机位. 朝向为 Pitch Yaw Roll. `dolly_cm` 沿视线恒速推进. `fov` 为水平视场角. 默认 60 帧 30 FPS. 默认拒绝覆盖. |
| `cinematic.render_shot` | `asset_path` `expected_level` `file_prefix` 明确已保存序列和当前地图. 默认 3840×2160 与 8 个时间采样. 输出到当前项目 `Saved/temp/<file_prefix>/frame_0000.png`. 目录必须不存在. `recorded_actor_sequence` 指向 Take Recorder 子序列时在渲染中恢复录制角色外观. `appearance_variants` 默认按 `sample_frames` 区间均分切换外观, 也可用等长的 `appearance_variant_frames` 指定每套外观的生效显示帧. `motion_demo_debug=true` 在渲染世界内启用 MM 轨迹与屏幕中心射线并在结束时恢复. `fill_light=true` 添加临时正面补光和背部照明, 不修改地图. `outline_material` 可挂接 CustomStencil 外描边后处理, 仅标记回放角色及附着装备, `inspect_render.outline` 回读材质 stencil 与演员. |
| `cinematic.inspect_render` | 回读最近渲染状态 错误信息与实际 PNG 数量. |
| `cinematic.record_player_take` | `action` start/status/stop 调原生 Take Recorder 录制 PIE 玩家. 30 FPS 保存到 `/Game/_Project/Test/VideoTakes`. 生成角色身体与穿戴组件轨道及独立武器子序列. |
| `cinematic.snapshot_pie_appearance` | 采样 PIE 玩家组件的网格/挂接/相对变换/显隐/材质(动态实例记录基础资产与 scalar/vector 参数). 结果作为 `appearance_variants` 元素. |
| `cinematic.inspect_take_actor` | `sequence_path` `binding_name` 回读录制生成模板的网格 显隐 leader 挂接及根运动首末坐标. |
| `cinematic.configure_take_camera` | 为已含单一生成式摄影机的录制序列写入九通道变换关键帧. `location` `target` 世界坐标 `fov` 水平视场角. `follow_sequence` 可选跟拍子序列; `replace_existing=true` 清除同一摄影机旧关键帧后重配. `track_subject=true` 时逐帧按角色位移更新机位与朝向, 保持人物处于构图中心. |
| `cinematic.configure_motion_demo_debug` | `action=start/status/stop` 在当前 PIE 或 MRQ 世界逐帧绘制 MM 历史/预测轨迹与屏幕中心射线及命中点, 同时启用 `bbb.AimDebug`; 普通 PIE 的 `recorded_actor_sequence` 留空并读取实时 ABP `trajectory`, MRQ 由 `render_shot` 传入录制角色子序列, 以真实根运动九通道构造 10 个历史点与 8 个未来点的原生 `FTransformTrajectory`, 同时跟随无控制器的回放角色. stop 恢复原开关. 无本地相机管理器时使用当前 CineCameraActor, MRQ 按整数序列帧去重绘制, 不开启会产生地面线框的 `showflag.Collision`. |
| `editor.configure_outer_outline_material` | `material_path` `width` `opacity` 创建并保存自有 CustomStencil 外描边后处理材质. 仅向角色外轮廓扩张深色描边, 不改变人物与背景内部像素; 配套渲染 stencil 为 251. |
| `cinematic.create_media_ui_material` | `asset_path` `texture_path` 创建 UI 材质. `ink_mask` 将纹理亮度除以 `ink_reference` 后与 Alpha 合成墨迹覆盖度. 可指定 UV 起点与尺寸. 否则建立 `VideoTexture` 普通二维参数. 默认拒绝覆盖. |

序列使用原生 CineCameraActor 的 Spawnable 模板与 Camera Cut Binding ID. 电影渲染采用当前宿主内的 PIE Executor. 队列已有任务或编辑器已在 PIE 时拒绝执行. 队列与回调仅清理本工具创建的内容. 渲染结束前活动保持占用. 按批次返回的 `next` 继续查询即可.

## Take Recorder 回放渲染

录制的工作流: PIE 就位并完成穿戴选枪 → `snapshot_pie_appearance` 留档 → `record_player_take` start → `animation.run_pie_input_sequence` 驱动动作 → stop → `external.level_sequence.add_camera`(spawnable) → `configure_take_camera` → `render_shot` 回放渲染.

Take 子序列模板本身含完整网格/leader/挂接轨道, 但 Sequencer 生成角色时不运行游戏逻辑, 生成实例缺网格或显隐错误. `render_shot` 传 `recorded_actor_sequence` 后在 slate pre-tick 回调中把生成实例恢复到模板状态(网格 显隐 leader 头盔背包挂接与相对变换). 组件集合缺项时按演员内的明确组件名回查; 挂接仅在首次模板恢复时处理, 变体更新不重复重挂, Character 自有的 `CharacterMesh0` 挂接保持不变. 渲染临时世界仅隐藏有控制器的默认游戏 Pawn; 回放角色按录制绑定名前缀识别, 不依赖控制器或 Sequencer 标签, 并显式取消 Actor 级隐藏. `excluded_actor_names` 另行明确销毁指定演员.

时间采样大于 1 时 MRQ 会非单调 seek, spawnable 在 warmup 结束回 seek 时重新生成. 恢复逻辑按实例逐个处理(不可凭集合非空提前返回), 新实例同时重置外观区间索引强制重放当前变体. 恢复实例数记入 `inspect_render` 结果的 `recorded_actor.instances`.

已知瑕疵: 时间采样 2 时输出首帧可能混入重生边界前的隐藏状态形成半透明重影. 编码时跳过首帧即可, 第二帧起画面完整.

`appearance_variants` 元素为 `snapshot_pie_appearance` 的快照, 最多 256 套. `update_look` 默认按当前播放帧在 `sample_frames` 区间均分定位变体; 传入等长 `appearance_variant_frames` 时改为在各指定显示帧生效, 首项必须等于样片首帧且严格递增. 两种模式均重建动态材质实例并写入记录的参数, 可组合各槽位的切换时刻实现五秒疾跑全外观展示. 渲染结束校验应用数与变体数一致, 缺漏记入错误.

`excluded_actor_names` 只销毁渲染临时游戏世界中明确列出的对象. 录制角色的 Tick 在恢复时停用, 由 Sequencer 轨道驱动. 不保存或修改原地图对象. 渲染保留纹理流送与现有 LOD 防止小显存设备强制加载全部材质. 大地图需核对首尾帧是否完成植被与纹理加载.

媒体材质采用普通 Texture2D 采样. 运行时绑定 UMediaTexture 时应在 UpdateResource 前启用 NewStyleOutput. 标题材质输出常量白色与墨迹覆盖度 所有字色由 Slate 外乘染色一次. 保留源图 RGB 中的磨损 逐项检查图节点连接结果 防止接口静默拒绝连接时保存黑色标题.

2026-11-06 在 UE5.8 当前可见编辑器完成 12 把武器 Take 录制与 FAL 正式回放渲染(1920×1080 时间采样2 共231帧): 修复 spawnable 重生后恢复失效导致的腿部残缺与首帧重影, 全身穿戴(头盔/背心/外套/背包/联合国旗)与独立枪体子序列均正确. 随后完成正面持 FAL 向前疾跑换装镜头: 按实际根运动重配正面跟拍机位, 75 款非默认外观按各槽独立周期在 150 帧内切换, 国旗固定; 38 段联系表目视检查通过, 编码 149 帧 1920×1080/30fps 4.966 秒 MP4 并完整解码无错误. 此前完成八个序列和两项 UI 材质的创建保存与脏包回读及 4K MRQ 首镜. 此证据不替代包体菜单或跨网络联机验收.
