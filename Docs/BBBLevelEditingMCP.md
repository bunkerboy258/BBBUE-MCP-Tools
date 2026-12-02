# BBB 关卡编辑 MCP

## World Partition 编辑器加载

`level.load_world_partition_actors(expected_level, center=[], extent=[])` 在明确的当前非 PIE World Partition 关卡中，按包围盒加载 Actor 描述器到编辑器世界。`center` 与 `extent` 同时省略时使用 `WorldPartitionBlueprintLibrary.get_editor_world_bounds()` 整图边界；成对提供时单位为厘米半尺寸包围盒。工具调用原生 `get_intersecting_actor_descs` 与 `load_actors`，刷新视口，不保存关卡、不签出、不修改磁盘资产。返回 `scope`、`box_min`/`box_max`、`desc_count` 与 `loaded`。非分区关卡或关卡不匹配时拒绝。新增契约需正常关闭宿主、重启常驻服务后再启动前台宿主。

## 单个演员的持久放置

`level.place_actor_from_class(asset_path, class_path, label, location, rotation)` 只在明确指定且当前已打开的关卡中创建一个原生类或蓝图生成类的演员。`asset_path` 为关卡包路径 同时作为网关写入与保存范围。位置单位为厘米 旋转依次为俯仰 偏航 滚转角度。

工具拒绝 PIE 错误关卡 非有限变换 非 Actor 类和重复标签。成功后核对对象属于持久关卡 并保存该关卡 返回实际对象路径和位置。若返回已创建但保存失败 必须先查找标签核对 不得盲目重放。工具不修改类默认对象 不创建 Mass 实体 不处理项目玩法。

2026-10-16 用于僵尸独立受击调参靶的持久放置。补齐原生场景创建接口缺少关卡范围时的正式替代入口。不绕过资产协调。

`BBBLevelEditingToolset.configure_mass_display_spawners` 在已独占签出的 `/Game/_Project/Maps/BBBTest` 中，将现有 `MassSpawner` 复制为十个独立生成器，并保存关卡。调用前必须核对编辑器项目、当前关卡、Perforce 签出状态，且停止 PIE。

参数：`expected_level` 固定为 `/Game/_Project/Maps/BBBTest`；`source_spawner_path` 是当前关卡已有生成器的完整对象路径；`config_paths` 按展示顺序提供十个不同的 `MassEntityConfigAsset`；`center` 为队列中心的世界坐标；`spacing` 为沿 Y 轴的间距（厘米）；`radius` 为每个生成器的随机半径（厘米）。

工具把每个生成器的数量设为一、启用 BeginPlay 自动生成、绑定一种配置，标签命名为 `BBB_Showcase_Zombie_<变体名>`。重复标签或重复配置会拒绝写入。成功返回十个生成器的对象路径、配置和位置；失败不会自动执行 Perforce Revert。保存后应重新加载关卡并逐项回读配置，再启动 PIE 核对表现。

这项配置只保证每次启动 PIE 时生成十种变体各一只；非 PIE 编辑器视口不会显示运行时 Mass 实体。

## 恢复植被和洞口地形

`level.restore_foliage_instances` 接受预期关卡、已加载分区的 Actor 标签、植被类型、项目 `Saved/temp` 下的 JSON 文件及其 SHA-256。每行依次包含世界坐标 XYZ、四元数 XYZW 和缩放 XYZ。工具依据网格范围校验坐标，核对已有实例的变换，并返回实际数量。由批次保存写入外部 Actor 包。

`level.edit_tunnel_visibility` 接受当前地形图块与道路样条的完整世界对象路径、地形编辑层、样条起止厘米、道路半宽和净空。默认预览报告可恢复的顶点数。`restore_overhead` 为真时恢复净空上方的地形表面，为假时仅移除道路至净空内的地形遮挡。`below_road_cm` 允许修剪穿过路面的三角形下缘。应用时更新对应碰撞。场景里需要可用的地形洞口材质。

`level.trace_surfaces` 的命中记录包含实际演员路径、标签和命中组件名。设置 play_world 为真可在当前 PIE 查询，排除编辑器专用形状。
