# BBBUE MCP Tools

UE 5.9 · 本机 MCP v7 · [调用](#调用) · [启动](#启动与更新) · [协议](Docs/UnrealMcpCanonical.md)

2027-01-01 [蒙太奇制作](Docs/BBBAnimationGraphMCP.md) 支持分别指定淡出触发时刻和混合时长。[PIE 骨骼采样](Docs/BBBAnimationMigrationMCP.md) 增加上肢局部旋转、动作权重、握点与显隐记录，装备采样通过玩家物品输入补充缺少的装备。`sequence` 可更新同骨架预览网格。15 项定向测试通过，UE 5.9 已核对 12 条人物蒙太奇、两条手姿预览和 54 个包的依赖，并完成 PIE 中断采样。

2027-01-01 [八向跳跃制作](Docs/BBBAnimationGraphMCP.md) 和 [PIE 骨骼采样](Docs/BBBAnimationMigrationMCP.md) 支持按事件对齐斜向骨轨、起跳入口和长落差衔接。UE 5.9 已回读 68 条跳跃片段，两套持枪运动集各 68 组。最终 7 组 PIE 采样 5698 帧，32 次斜跳方向均正确，离地期间无关节旋转超限。仍有脚速、地面滑步和接触报警。

2027-01-01 [跳跃动画制作](Docs/BBBAnimationGraphMCP.md) 支持空中姿势局部构图 支撑与骨盆曲线 起跳入口计算和动态坠落烘焙。已在 UE 5.9 回读 42 条动作曲线 3 套运动集与主图编译状态。未执行 PIE。

2026-12-31 原生主服务和守护共用一个项目入口。目录按登记代次编译，批次支持前序结果引用和工作流，大结果分段读取。隔离核验覆盖双客户端启动、重连、保存恢复、PIE 释放、100 MB 结果读取和 82 条工具检索。244 项检查通过。UE 5.9 实机核对 4 个入口和 561 个工具契约，双客户端登记及只读批次通过。

2026-12-31 [地面动作](Docs/BBBAnimationGraphMCP.md) `BBBGroundedAnimation` 新增 `jump_pack`（批量从 `Root_Motion` 跳跃源片裁切并烘焙根锁定双轨连续跳跃与高落差循环，自动剥离追脚 `root.Z` 尖峰并按抛物线骨盆一致性同步平移 `pelvis`/`ik_foot_root`/`ik_hand_root`，同步写入 `Jumps` 的 `PeakTime`/`TouchTime`/`LoadTime`）。UE 5.9 实机 PIE 已完成 8 组跳跃共 845 帧逐帧骨骼动力学与视觉截图严格验收（反物理骨盆帧 0、平地误切 `FallLoop` 0、脚底穿胶囊 0）。

2026-12-30 [地面动作](Docs/BBBAnimationGraphMCP.md) `BBBGroundedAnimation` 新增 `strip_curves` 批量清理废弃曲线，`turn_pack` 改用倒序扫描计算真实双脚落稳 `settle_time`；移除废弃 `move_split_recoil_to_layers` 与 `HeadPoseCorrection` 文档，主图在 `FootPlacement` 前接入 `Motion.FootUnlock` 统一解脚锁并自动清理旧头部驱动层与 `neck_01` 后坐力排除项。

2026-12-30 [地面动作](Docs/BBBAnimationGraphMCP.md) `BBBGroundedAnimation` 新增 `turn_pack`（按真实 `Root_Motion` 烘焙 Lyra 标准 `RemainingTurnYaw`、`TurnYawWeight`、`DisableLock_L/R`、`FootSpeed_L/R`、`Ball*` 曲线并更新运动集各姿态离散 `Turns` 表）；同步支持 `TurnInPlace` 双缓冲 `SequenceEvaluator` 主图构图。

2026-12-30 [地面动作](Docs/BBBAnimationGraphMCP.md) `BBBGroundedAnimation` 新增 `input_gait`（创建 `IA_Walk`、清理 `IMC_Default` 蹲伏左 Ctrl 冲突并绑定控制器 `WalkAction`）与 `sprint_pack`（批量重定向冲刺循环/弧线/转身起步/急停、按真实 `Root_Motion` 烘焙全套运行曲线并写入 `Sprint` 与 `SpeedScale`）。

2026-12-30 [角色动作](Docs/BBBAnimationGraphMCP.md) 扩展 UE 5.9 地面与空中状态机生成、瞄准偏移采样、运动集写入和蒙太奇制作。MMC 的七个动画蓝图已编译和保存。重启后回读主图与基础层、运动集 961 项配置及 441 个相关包的依赖，未发现差异或缺失。未做 PIE 和联机验收。

2026-12-30 [动画重定向](Docs/BBBRetargetAssetAuditMCP.md) 新增 UE 原生同名删包重建与元数据恢复，调度纳入工作目录及引用者。UE 5.9 已验证 11 个包替换，其中 9 个在切线精度检查中断后完成曲线和标记恢复。另以标准重定向建立 886 个独立候选序列，逐条回读并抽样核对手脚与 IK。未执行玩法验收。

2026-12-30 [地面动作](Docs/BBBAnimationGraphMCP.md) `BBBGroundedAnimation` 新增 `turn`（从真实 Root_Motion 提取 `RemainingTurnYaw` 曲线）、`stop_settle`（按目标 Idle 姿势自动切片急停）与 `biomechanics`（桥接 `UBBBBiomechanicsRecorder` 运行时 7 项人体动力学体检）扩展，并兼容 `EditDefaultsOnly` 结构体属性写入。UE 5.9 实机 PIE 已完成 1203 帧六大动作剧本验收。

2026-12-29 [地面动作](Docs/BBBAnimationGraphMCP.md) 支持按骨盆烘焙双脚坐标及重排主图和装备层。回读 250 段移动与姿势曲线。UE 5.9 两轮 PIE 各执行 39 步 870 帧。地面保留五个状态。

2026-12-29 [地面动作](Docs/BBBAnimationGraphMCP.md)更新双档步态配置说明。已回读两套运动集的 72 条循环速度，角色蓝图重新编译并保存。

2026-12-29 [地面动作](Docs/BBBAnimationGraphMCP.md)可从完整原片重切骨轨并生成脚掌速度和连续步态相位。[持枪探针](Docs/BBBAnimationMigrationMCP.md)直接读取主实例的瞄准偏移和举枪状态。UE 5.9 回读 292 条动作曲线，重切 22 条跑停，单机 PIE 采样 90 帧覆盖 5 次开火，持枪工具检查 15 项通过。

2026-12-29 [地面动作制作](Docs/BBBAnimationGraphMCP.md) 支持定向起停和急转的距离曲线 骨轨裁剪 落脚相位 瞄准网格和状态机装配。UE 5.9 已保存回读 327 段序列 两个瞄准网格 两套运动集并编译七个动画蓝图。单机 PIE 检查了空手移动和持枪换弹。

[持枪实机采样](Docs/BBBAnimationMigrationMCP.md)读取正式公共层与主实例的举枪、开火意图和左手曲线。UE 5.9 已核对 FAL 移动换弹与后续连射的 207 个采样和弹量变化。

新增只读动画通道检查 `skeleton_migration.inspect_sequence_channels`。UE 5.9 核验 776 对序列键数和 52 对带浮点曲线的时间和值摘要。参数和覆盖范围见[骨架迁移](Docs/BBBSkeletonMigrationMCP.md)。

UE 5.9 新增[姿势共享组件、槽组复制与手工动作重建](Docs/BBBSkeletonMigrationMCP.md)，已验证 11 个模块、351 轨动作和 776 条源包直转结果。[异名蓝图迁移恢复](Docs/BBBAssetMaintenanceMCP.md)按对象角色校验跳转目标。[PIE 连续采集](Docs/BBBAnimationPoseCaptureMCP.md)支持按骨骼近景或实际玩家视野取景，已验证左右手与游戏相机逐帧输出。

骨架迁移支持从参考网格恢复骨树、逐级校验源顶点绑定、从原始序列重烘高帧率动作，以及重绑纯骨骼 Control Rig。UE 5.9 已核验 68 骨、198 个网格、8 条高帧率动作和另外 280 条普通及加法序列。控制绑定重导后 8 个动画蓝图编译通过。详见 [骨架迁移](Docs/BBBSkeletonMigrationMCP.md)。

同一套源网格分包发布时，骨架迁移工具核对实体骨顺序、父骨和参考姿势，在批次内读取原片网格。UE 5.9 已核验 161 根一致实体骨及末尾 3 个虚拟骨的差异，8 条滑铲序列原位重烘，重定向器保持只读。

共享宿主查询活动时，PIE 期间仅读取游戏世界，结束后恢复查询编辑器世界。已在 UE 5.9 连续启动和停止 PIE，核对运行时探针与世界状态，活动轮询未再触发编辑器世界访问错误。32 项 MCP 契约测试通过。

资产依赖检查增加管理引用缺失清单。Python 语法检查通过，注册表覆盖范围以调用方实际回读为准。

单包迁移支持无引用的异名纹理和独立构建数据。异名纹理与孤立构建包已通过 UE 5.9 回读。已移地图的独立构建数据仅允许同产品内相对位置归位，未执行自动化测试。

分区迁移新增失败输出清理，核验原关卡、目标缺失、精确摘要和组外引用。原生模块已通过 UE 5.9 编译。

包路径校验接受原包名中的加号，供第三方贴图注册表检查使用。

合并后回读和保存确切目标，已完成 UE 5.9 的 499 包恢复，未保存包为零。

混合迁移恢复核对保存摘要及批次范围，已回读 14 包角色和 46 包第三方资源。包检查单列管理引用。

资产迁移按实际包扩展名保存与回读。UE 5.9 已完成含 3 张地图的 25 包混合批次恢复，旧包、重定向器与未保存项均已清空。

2026-12-11 完成 UE 5.9 正式版（`CL=61469031`）全量官方 Toolsets 适配：移除已下线的 `WidgetAnimationToolset` 合约残留，接入 `AnimBlueprintDslToolset`（`anim_blueprint_dsl.*` 动画蓝图 DSL 读写与 `verified_save`）、`LiveCodingToolset`、`PhysicsAssetToolset`、`NavMeshToolset`、`RewindDebuggerToolset`、`InputToolset`、`CheatsToolset`、`GameplayTagsToolset`、`ConfigSettingsToolset`、`GeometryTools`、`UndoHistoryToolset`、`CsvProfilerToolset`、`PluginToolset`（只读）、`BehaviorTreeToolset`、`EnvironmentQueryToolset`、`TextureGraphTools`、`BlueprintDiffTools`、`SequencerAnimMixerTools`、`IKRig`/`IKRetargeter` 与 `SkeletalMeshEditorSubsystem` 等 UE 5.9 正式版官方工具集，并保持 `FileSystemToolset`/`ShellToolset`/`PythonScriptingTools` 禁用。实机目录扩展至 2,504 项工具且零范围契约错误，新增 `Tests/test_ue59_official_toolsets.py` 回归检查并在真实 UE 5.9 正式版共享宿主完成发现与调用验证。

批次恢复按环境读取，批次查询按 ID 和归属直查，守护循环仅加载探活入口。同一数据库副本恢复读取约 1995 ms 降至 34 ms。

2026-12-05 关卡演员可按完整类路径和对象路径预览与删除。已在 BBBTest 保存并回读 12 个非触发刷怪模块的移除结果。

2026-12-03 导演区域可配置一次性铺怪数量。静态网格工具可预览或压低局部选框内的顶点。

隧道地形编辑同时支持恢复净空上方的山体和清理车道净空内的地形遮挡。批量表面射线回传演员及组件，可辨认编辑器拾取辅助和实际地形。

关卡编辑增加原始植被实例批量恢复和隧道洞口上方遮罩恢复。已在 Level_1 回读 10 个分区的 168,870 个实例，并在重开关卡后确认两处洞口上方的遮罩修复。

外部 Actor 包按引擎分配的包名保存。父目录、关卡和其它脏包均不在此次写入范围内。已在 Level_1 的通信塔与灯组上逐包验证保存、释放占用并从磁盘回读。共享编辑器支持在同一批次保存新增的场景物件和大纲文件夹。

关卡导演工具 `monster_director.configure_layout` 可按 Actor 标签更新玩法模块，绑定触发区域、烘焙导演并保存指定外部包。导航重建返回实际瓦片数。参数见 [关卡导演工具](Docs/BBBMonsterDirectorMCP.md)。

2026-12-02 六个公共入口支持按名称精确发现。弹窗补参返回实际缺失字段，批次多项校验保留需要查询的工具契约。19 项隔离响应检查通过。

`control_rig.bake_control_rig_animation` 支持用 `dry_run` 逐骨对照正式序列与瞬态原生烘焙 并通过 `keep_visible_wrist` 检查未经右腕逆补偿的可见姿势。已在 UE 5.9 对照 Mossberg 590 三段装填序列。

2026-11-23 角色内描边使用明确的自定义模板纹理编号 分开计算邻点坐标 修复 UE 5.9 误识别纹理编号后回退默认材质的问题

2026-11-22 新增 `monster_director` 领域工具（`inspect_directors` / `collect_regions` / `validate_director` / `preview_spawn` / `read_pie_status` / `control_pie`），桥接 `UBBBMonsterDirectorEditorLibrary`，支持 L4D 推进式关卡导演的检查、区域收集、三通道出生预览与 PIE 调试。详见 [关卡导演工具](Docs/BBBMonsterDirectorMCP.md)。

`animation.configure_split_body_recoil` 通过同一共用加法序列和权重 分别在骨骼控制前应用躯干及双臂后震 在头部稳定后应用头颈后震。UE 5.9 主动画蓝图编译与保存通过 已回读两个骨骼筛选 双臂旋转和双手零额外偏移。

`animation.configure_continuous_body_recoil` 将共享身体后震叠加移动到左手求解前并绑定持续强度。只保存指定的两个角色蓝图和共享加法序列。

`animation.rewrite_animation_node_binding_paths` 接受空旧路径 供未连接的动画节点输入建立属性访问。已在 UE 5.9 核对 AimIK 最小目标距离引脚与读取路径并编译保存。

2026-11-22 物品摄影支持对有透明度的模型渲染图和图集单元生成统一占幅的白色图标. UE 5.9 已保存并核验 139 件穿戴物的双图.

2026-11-22 新增 `editor.configure_sound_cue`。通过 UE 5.9 原生声音图创建或更新单波形和距离淡化 Cue，保存前回读连接顺序、淡化距离和衰减设置。详见 [通用编辑器工具](Docs/BBBGenericEditorMCP.md)。

2026-11-22 特感动画工具支持按阶段重建动作分支及使用同骨架参考姿势衔接片段。UE 5.9 已编译、保存并回读四种特感的正式动画蓝图及骨骼轨迹。详见 [动画图工具](Docs/BBBAnimationGraphMCP.md)。

2026-11-22 物品摄影可读取独立关卡的灯光和机位并同步输出彩色预览和白色缩略图. UE 5.9 已保存 22 把武器和 5 个消耗品的双图并核对透明度与取景. 详见 [通用编辑器工具](Docs/BBBGenericEditorMCP.md).

武器预览与烘焙使用迁移后的 `/Game/_Project/Characters/Items/Equipment/`。迁移故障收尾分批读取已保存的包并核验蓝图状态。收尾期间保留写入槽 宿主状态轮询可继续。

已核验的资产副本使用引擎合并并保存引用者。骨骼网格先保存替换后的引用 确认旧包无引用后再单独删除。

2026-11-21 四指几何修复逐帧限制指根、中节和末节仅向掌心屈曲，清除侧摆和轴向扭转。UE 5.9 已烘焙并回读 SG550 换弹对照副本的 24 条指骨旋转与 265 个采样。详见 [手指动画修复](Docs/BBBFingerAnimationMCP.md)。

换弹审核应用从已保存的 Sequencer 读取新旧弹匣偏移，并在保持通知实例和时序的前提下写回角色蒙太奇。打开审核时保持人工编辑的弹匣偏移。换弹烘焙和后坐力检查分别返回结果。

装备和换弹底稿支持本型号独立右腕预览，替换 Rig 前后核对关键帧与烘焙补偿。已有开火握姿关卡序列支持直接烘焙和交接装备审核。详见 [Control Rig 动画编辑](Docs/BBBControlRigAuthoringMCP.md)。

武器审核交接使用本型号的运行配置核对预览枪、右腕和手持弹匣，打开装备与换弹序列前校验公共握姿。UE 5.9 已验证 UMP45 换弹序列交接和 AKM 专属投掷动作复制、保存与配置回读。AKM 手调后的重新烘焙等待审核。

武器动作审核分开核对目标武器接触和公共握姿交接，正式应用前按现有 `DisableLeftHandIK` 曲线验证交接帧。UE 5.9 已对 UMP45 装备和换弹运行瞬态候选检查，四个端点相对 FAL 基准的位置误差均小于 0.001 cm。详见 [Control Rig 动画编辑](Docs/BBBControlRigAuthoringMCP.md)。

`control_rig.review_weapon_action` 对装备和换弹底稿读取目标武器握点 校正明确的枪体接触区间 并把审核应用与下一份打开合为一步。UMP45 装备已在 UE 5.9 核对 51 帧 校正后最大误差 0.143 cm 与 0.04°。详见 [Control Rig 动画编辑](Docs/BBBControlRigAuthoringMCP.md)。

`control_rig.bake_control_rig_animation` 更新已有动作时先做瞬态烘焙，再按正式帧时刻写入骨骼轨道。UE 5.9 已对 AKM 装备和换弹回读 51 与 67 帧，原曲线、蒙太奇片段和通知一致。

`control_rig.prepare_weapon_action_review` 从同类武器的已审底稿建立独立动作序列。核对样板关键帧、挂接变换、显隐轨道和播放区间，更换目标枪体及明确映射的配件。UE 5.9 已从 SG550 建立 AKM 装备底稿，回读 47820 个角色关键帧，并在四处采样核对枪体显隐及手部位置。操作见 [Control Rig 动画编辑](Docs/BBBControlRigAuthoringMCP.md)。

2026-11-05 新增 `cinematic` 通用入口. 在当前可见编辑器创建带原生摄影机切换的推进序列并通过宿主内 Movie Render Queue 输出 PNG 同时提供顶点染色标题与普通二维媒体 UI 材质. 八个序列与两项材质创建保存回读通过 第一镜实际输出 60 帧 4K PNG. 使用与证据范围见 [摄影序列](Docs/BBBCinematicMCP.md).

2026-11-06 `cinematic.render_shot` 新增等长 `appearance_variant_frames` 生效帧表, 支持各装备槽按独立周期组合非默认外观; 外观快照上限提升至 256. UE5.8 宿主与服务契约回读通过. 正式镜头输出 150 帧并编码 149 帧 4.966 秒 MP4, 75 款外观与 38 个切换段索引及联系表目视核验通过, 完整解码无错误. 详见摄影序列文档.

2026-11-05 骨轨复制入口新增 `match_source_timing` 显式选项 支持无曲线 通知及标记的同骨架动画原位同步源帧数与帧率 不删除资产或断开引用。保存前核对全部骨轨与元数据 实际资产回读结果见工具返回。不以此替代 PIE 视觉验收。接口说明见 [动画迁移](Docs/BBBAnimationMigrationMCP.md)。

2026-11-04 材质不可达节点清理统一使用 `editor.prune_unused_material_expressions`. 原 `material.delete_unused_expressions` 不再公开. 仅遍历明确自有材质的输出依赖 解除不可达表达式及其图节点的根引用 从表达式集合移除并迁入瞬态包 避免 UE5.8 原生删除接口的根引用断言. 保留可达节点及全部输入连接 编译后保存并回读节点数量. UA 皮肤与衬衫分别清理 6 和 5 个不可达节点 已完成编译 保存及回读 未运行 PIE 或画面验收.

2026-11-04 新增 `monster_gore.import_special_infected_gore`。按身体 内部组织 分批断点和配置四阶段交付已批准的 Blender 烘焙资源 保持原骨架与绑定。支持每变体共享图集父实例及八区制作遮罩 不修改玩法或动画配置。十一项毁伤入口边界检查通过 四种特感正式导入保存回读均为 ready 未执行 PIE 或战斗画面验收。见 Docs/BBBMonsterGoreMCP.md。

2026-11-12 特感毁伤导入按当前高模批准摘要核验来源。每个变体读取自己的八区遮罩 三档内部组织保留内壁与器官分区 继续使用一份内部组件。见 Docs/BBBMonsterGoreMCP.md。

2026-11-04 新增 `runtime.apply_scene_quality`。在 PIE 通过实际 GameUserSettings 应用画质并回读设置类及渲染参数 不保存用户配置或资产。已同步入口 契约与工具基线。UE5.8 实机三档回读通过 项目设置类正确应用 TAA TAA TSR 和 1 1.5 2 毫秒动画预算 全部 33 个感染者表现网格接入预算。1080P 为输出尺寸 低中高内部渲染比例分别为 75 85 100。未以编辑器采样宣称打包帧率。

2026-11-04 几何表面采样路径校验支持中文资产目录和包名，保持明确 Game 包路径及任务临时输出限制；用于读取实际服装在正式持枪姿势下的蒙皮表面。语法检查通过，资产采样结果随调用回读。

UE 5.9 编辑器工具与任务调度。固定入口默认 `http://127.0.0.1:8000/mcp`。

2026-11-21：已有武器动作的左手重烘焙直接读取制作序列，以现有成品的骨轨与时长导出，按原曲线应用握持基准。UE 5.9 已原位烘焙 SCAR-H 换弹的 265 个采样，完整曲线摘要和蒙太奇片段回读一致。详见 [动作左手握持基准](Docs/BBBActionLeftHandAlignmentMCP.md)。

2026-11-21：武器动作及握姿烘焙回收本次原生导出遗留的 Sequencer 实例。UE 5.9 连续两次导出 MAC10 装备动作，换弹序列的预览角色和枪械数量保持一致，关闭序列后无残留。详见 [动作左手握持基准](Docs/BBBActionLeftHandAlignmentMCP.md)。

## 调用

| 入口 | 用途 |
| --- | --- |
| `find` | `query` 搜索，`tool` 查工具或工作流参数 |
| `run` | `tool` 单项、`operations` 批次、`workflow` 工作流 |
| `inspect` | 查看占用、进度或按需读取结果 |
| `control` | 干员、批次、弹窗和宿主管理 |

已知 ID 直接调用。进度按 `next` 继续，结果读取 `results` 或 `result`，修改核对 `proof`。SDK 的 `submit_batch` 和 `wait_batch` 自动读取完整结果。

```python
from MCP.mcp_call import McpSession

with McpSession(task="核对资产") as session:
    result = session.submit_batch([
        {"tool": "editor.inspect_dirty_packages", "arguments": {}}
    ])
    if result["status"] in {"queued", "running"}:
        result = session.wait_batch(result["batch"])
    print(result)
```

聊天通过独立 `conversation_id` 恢复归属。Codex 在提供 `task` 时采用 `CODEX_THREAD_ID`。登记任务为单行二十字以内，默认二级；零级最高，同级按提交顺序调度。会话结束使用 `control(action="finish")`。

## 执行

编辑批次自动校验、编译、保存、回读并释放资产。同一资产保持操作顺序，独立资产继续执行。故障范围由网关后台恢复；结果记录与资产占用独立维护。

PIE 测试在项目唯一的共享编辑器内执行。用 `app.StartPIE` 进入，结束持续采样后用 `app.StopPIE` 退出。通过 `inspect` 确认活动与脏包已清零。

正常关闭共享编辑器使用 `control(action="shutdown_host")`。零级支持 `pause_operator`、`resume_operator`、`cancel_blocker` 和 `terminate_host`；暂停默认六十秒，上限三百秒。

2026-11-22：移动动画逐帧探针通过本地玩家控制器锁定项目角色动画实例。用报告中的 runtime_sample 和 actor 身份确认开始采集；本地玩家、远端玩家和非项目动画实例混合时的选择逻辑已检查。

2026-11-22：持枪采样读取武器发射序号、距最近发射时间与角色公开的姿势偏移角，移除了已退役的后坐力时间访问。

## 启动与更新

环境为 Windows、UE 5.9、项目编辑器模块、Python 与 `requests`。首次构建需要 MSVC x64 和 Windows SDK。项目 Python 搜索路径指向本仓库 `Scripts`，由 `init_unreal.py` 接入独立常驻服务。

```powershell
.\Scripts\MCP\Start-BBBMcpService.ps1 -ProjectPath '<uproject绝对路径>' -InstallAtLogon

$hostInfo = & .\Scripts\MCP\Start-BBBMcpEditor.ps1 `
    -ProjectPath '<uproject绝对路径>' `
    -EnginePath '<UE 5.9 根目录>' `
    -Visible -EnableRendering -PerformanceProfile Balanced
$env:BBB_MCP_URL = $hostInfo.Endpoint
```

首次升级到 v7 后，缓存旧工具名的客户端需重新连接并读取工具列表。默认档位为 60 FPS、Normal。手动打开项目共用 `BBBMcpEditorStartup.start_editor_mcp()` 接入链。

源码版本变化返回 `TOOLSET_UPDATE_REQUIRED`。任务交接后更新服务和唯一编辑器，回读 `source.current=true`。C++ 更新需在服务退出后构建 `BBBMcpSupervisor` 和 `BBBMcpService`。

## 参考

`blueprint.rename_animation_blueprint_function` 用于原地重命名动画蓝图的本地函数图。工具调用 UE 的图表改名接口，编译后核对动画节点的属性绑定路径，再保存目标蓝图。已用 `BBBABP_UA` 回读确认函数节点和连线保留，`NotifyRecencyTimeOut` 绑定已更新，`BlendTime` 绑定保持原样。

- [公开契约](Docs/UnrealMcpCanonical.md)
- [调度与恢复](Docs/BBBMcpTaskProtection.md)
- [项目依赖](Docs/ProjectDependencies.md)
- [第三方动作](Docs/BBBExternalMcp.md)

## 本轮更新

2026-11-28 武器调试工具使用 `Characters/Debug/Item/BP_ItemDebug` 新路径 UE 蓝图编译与旧路径清理通过

2026-11-27 共用握持制作模板改用 `Characters/Rigs/CR_BBB_UA_LeftHand` UE 资产回读与 Rig 编译通过

2026-11-21：工具发现按实际用途排序，离线契约标注缓存状态，普通蓝图优先使用 DSL。批次等待由状态变更唤醒，已就绪的独立测试沿所属宿主继续。强制重存统一使用 `assets.resave_assets`。本机目录的 99 条离线搜索首项命中 99 条。

2026-11-19：MCP 入口的 GET 返回 405 与 Allow: POST, DELETE，表示没有服务端事件流。客户端继续用 POST 调用，不再把 404 当成会话结束。隔离 HTTP 检查覆盖默认入口和项目入口。

2026-11-18：新增 UE 5.9 Kimodo / AnimGenOffline MCP 准备工具，按目标骨骼网格创建批量生成工作序列及武器专属 AnimSequence 导出路径；新增异步准备状态查询与序列切换入口。UE 原生路径数组与反射属性映射已核验，六个区段全部准备就绪。当前编辑器设置为 GPU 模型、CPU 文本编码器、NF4；本机尚未配置可访问 `meta-llama/Meta-Llama-3-8B-Instruct` 的 Hugging Face 令牌，实际推理、导出与 AnimSequence 回读待本地设置令牌后完成。编辑器私有回环端口在临时端口绑定失败时会改试高位端口。详见 [BBBKimodoMCP](Docs/BBBKimodoMCP.md)。

2026-11-16：接入 UE 5.9 官方目录与蓝图 Graph DSL。启动器核验引擎版本和宿主身份，旧蓝图转译入口由原生工具接替。保存指定资产使用 `asset.save_asset`。蓝图 DSL 已验证创建、读取、修改、编译与清理。曲线、序列绑定和 Niagara 写入按引用内的资产路径排队。

UE 5.9 编辑器 V8 构建通过。249 项 MCP 离线测试通过。真实宿主上的 82 条搜索 79 条首位命中，82 条前三命中。临时枚举写入、保存与跨客户端回读均已验证。

2026-11-14：MCP 服务独占回环端口；仅在独占绑定验证端口可用后启动服务，收回启动失败的子进程，并限制并发请求及读写等待。

2026-11-04：新增独立弹窗通道与原生模态循环桥，control_task 支持 inspect_dialog/respond_dialog；提示选项按快照、归属及等级提交，原批次继续保存回读。九项弹窗契约检查及原生编辑器模块编译通过；真实共享宿主已回读模态窗口，公开服务与宿主源码版本一致。

2026-11-03：全目录与缓存统一校验范围声明；参考回放补齐会话范围。声明错误在发布前独立记录，参数范围错误返回补参字段；当前地图单独核验已保存包，打开地图合并当前与目标范围并支持 Entry 和临时空地图。源码及原生目录静态覆盖、专项契约检查通过。

2026-11-03：复用目录版本，支持精确 ID、源码指纹巡检、客户端身份加载和版本失配重启指引。静态语法、范围覆盖与引用检查完成。

## 并行更新

2026-11-03 GPU 烘焙新增关卡组件预算和只读进度入口 支持体积光照 400cm 质量倍率 1 及显式取消 精简整图实际烘焙执行中 见 Docs/BBBStaticLightingMCP.md

2026-11-03 新增原生静态光照检查与 CPU 构建入口 明确当前关卡和目标演员 跟踪引擎启动 成功与采用结果 不把请求发出当作构建完成 UE5.8 原生完整编译与 Python 语法检查通过 实际场景构建验证执行中 见 Docs/BBBStaticLightingMCP.md

2026-10-29 武器 MM 元数据批量核对：既有动画曲线检查入口补充只读动画设置与原生通知时间及 Pose Search 成本值，支持裁帧动作的元数据迁移前后比较，无需重启宿主。五项元数据防护与二十七项曲线处理检查通过，UE 宿主已回读标准转身标记。见 Docs/BBBGenericEditorMCP.md。

2026-10-29 现有双臂入口的_LeftHandMotion制作源分支完成三条MM1700样板原位保存：待机299、步行119、跑步74采样。官方瞬态烘焙仅写左臂旋转及左手辅助IK平移，保留根轨、手指、右臂和元数据；审核序列挂接同步当前FAL配置。已打开前台等待用户播放审核，未执行PIE或自动化验收。见Docs/BBBHandRetargetBatchMCP.md。

2026-10-26 批量重定向支持隔离挂载外部动画、覆盖前只读核对，以及原位替换非根骨轨。逐条保存后核对旧根轨、曲线和动画设置；外部骨架在原生烘焙期间保持挂载。项目空手 GASP 704 条动画的处理与核对见 Docs/BBBRetargetAssetAuditMCP.md。

2026-10-26 重定向动画姿态只读检查增加双侧髋、膝和脚尖的组件空间变换，用于核对腿线与脚部朝向；不修改动画资产。调用说明见 Docs/BBBRetargetAssetAuditMCP.md。

2026-10-19 `grip.author_weapon` 增加 `manual_prepare/manual_apply`，支持人工逐把调整正式 LS 中的武器挂接、逐节手指 FK 和左手 IK，再读取、烘焙并应用正式配置。右上臂及前臂冻结检查，手工模式阻止自动求解覆盖。当前阶段准备 Rifle01，运行及人工编辑后应用验收待完成。见 Docs/BBBGripAuthoringMCP.md。

2026-10-19 既有通用资产点路径读取补齐原生 FixedArray 识别，可逐项检查 BlendSpace 定长参数轴和插值字段，保持原索引及真实值；没有新增契约或资产写入。四项离线来源与结构回归通过，原生宿主统一重载后再核验，详见 Docs/BBBGenericEditorMCP.md。

2026-10-16 按用户要求将 BBB_Evac 最外层版本控制改为本地 Git 不使用 Perforce 不默认配置外层远端或推送 三个独立源码仓库保留原有规则且不重复纳入外层 Git 已核对根 Law 与本仓库 AGENTS 一致

2026-10-16 PIE 临时视点在上一轮世界销毁后重新创建相机 清除失效 Python 对象引用造成的 IsValid 参数转换错误

- 2026-10-27：新增只读 `editor.inspect_mesh_lod_statistics` 用于统计明确网格各档三角面 / 渲染顶点 / 区段与材质槽. 骨骼网格直接读取原生渲染数据并核对顶点与区段数量. 八项替身与契约测试覆盖输入 / 脏包 / 渲染数据成功与失败 / 静态网格及只读权限. 项目编辑器编译通过. 真实 UE 宿主回读待验证.
- 2026-10-13：新增只读 `editor.inspect_skeletal_mesh_skinning`，通过官方临时 modifier 读取网格实际父空间参考姿势和完整 LOD0 源顶点权重。拒绝 dirty 目标，缺插件明确不可用，不编辑、归一化、提交或保存；使用边界见 `Docs/BBBGenericEditorMCP.md`。

- 2026-10-15 新增 `editor.configure_niagara_particle_stage` 通过原生图表构建完整替换明确粒子阶段 支持类型化 HLSL 输入输出与网格或精灵渲染 编译失败禁止保存 用于定向流体源及旋转碎屑制作
- 2026-10-15 新增 `editor.create_particle_surface_material` 制作受光尘土与不透明网格碎屑材质 路径必须为不存在的自有资产
- 2026-10-15 新增 `editor.record_pie_player_view` 与状态读取 从连续实际世界帧输出完整场景序列及时间戳 用于战斗特效动态核验
- 2026-10-16 粒子阶段允许写入实际的 DataInstance.Alive 并回读发射器模拟空间 排查自定义流体源的存活与坐标问题

本机 MCP 服务开放只读 `GET /events?after=<序号>&limit=<数量>`，多项目服务可用 `/projects/<项目键>/events` 限定项目。事件以内存环形缓冲保存，覆盖工具开始、完成、排队、阻塞、报错及批次步骤，不落盘；只记录任务短名、工具标识、状态、时间和安全错误码，不记录调用参数、结果、资产路径或凭据。接口仅接受无跨域来源的本机回环请求。面板探针每 0.5 秒拉取增量，页面每秒读取本机事件缓存，不产生额外 MCP 工具调用。

### 2026-10-19 握姿制作状态保存

grip.author_weapon 增加 save_draft 用于保存实际 Rig LS 和握姿动画后进行彩色几何视觉修正。几何失败会明确保留 不写武器运行配置 不替代正式 save 或人工 accept。验证结果见本次实际制作记录。

迁移恢复跳过已经一同改名的旧引用者包；对应对象由正式目标列表负责保存，避免旧包清理后再次加载已不存在的原路径。新增重叠引用者场景核验，9 项迁移恢复测试通过；保留源文件摘要、目标类型与外部引用者的原有验证。
# 2026-10-24 后坐力屏幕探针

2026-10-24 快速反向输入诊断: 移动逐帧探针不再修改网格求值策略或控制台日志开关 暂停时跳过重复游戏时间 记录方向计时及 Locomotion 同步标记。blueprint.guard_normalized_vector_output 为已有 Normal 输入设置可选 input_tolerance 并在退化时选择明确候选 默认 0.05 保留原有消费者 默认预检 拒绝 PIE 过期快照及重复保护 五项专项边界测试通过。

2026-10-25 分阶段姿势观察: `blueprint.configure_transient_pose_watches` 在非 PIE 状态为明确动画节点 GUID 建立最多 16 个临时 UE Pose Watch 不插入运行节点 不写入蓝图 PoseWatches 数组。只读移动探针记录六阶段等自选节点的组件空间腿部位置 按完整父链从局部变换计算 缺失父链返回 `INCOMPLETE_BONE_HIERARCHY` 并独立读取最终网格组件空间坐标供同帧核验。调用 `enabled=false` 移除自身观察并恢复原调试对象。编辑器模块编译及五项探针边界测试通过 分阶段运行采样仍待人工 PIE 核验。

同日运行核验补充: 最终观察与实际网格组件空间位置最大误差约 1.86e-13 cm。观察支持父动画蓝图的派生实例 并由移动探针分别读取关联实例。当前增加脊柱 锁骨和上臂的组件空间位置与四元数 供上下身同帧比较。非活跃状态的观察可能保留最后姿势 必须结合活跃状态和播放器解释 不把历史观察当作当帧活跃输出。

2026-10-26 逐帧姿态检测正在实施: 动作匹配采集改由原生骨骼完成回调驱动 记录最终骨骼 地面接触 曲线和实际混合播放器。新增离线姿态判定与同用例来源对照。34 项动作匹配相关 Python 测试及一项目录注册回归通过。修复现有骨骼旋转工具缺少结构化输入声明导致的宿主目录注册失败。原生编辑器编译通过 首轮 PIE 检出周期性缺采样 正在定位 还未完成 GASP 基线或基础运动验收。调用边界见 Docs/BBBMotionMatchingRuntimeMCP.md。

2026-10-26 空手 Idle 重定向姿态: `retarget.set_retarget_pose_bone_rotations` 对明确自有 IK Retargeter 的源或目标骨骼设置单位四元数姿态偏移，校验骨名、保存并回读。工具已在可视 UE5.8 编辑器调用；单条 GASP Idle 烘焙为独立审核动画，301 帧首尾闭合、根轨静止、手脚 IK 位置误差低于 0.00011 cm。未修改运行时动画库或数据库，主观观感待用户审核。调用边界见 `Docs/BBBRetargetAssetAuditMCP.md`。

2026-10-26 正式动作库原位重定向：`retarget.retarget_sequences(..., overwrite=True, preserve_target_metadata=True)` 临时烘焙后将包含 Root 的全部骨轨写入既有动画，并逐条核对、保存；原有曲线、通知、同步标记、根运动及根锁设置保留。Root 轨迹随新重定向结果更新并报告相对旧轨的差值。详见 `Docs/BBBRetargetAssetAuditMCP.md`。

2026-10-28 僵尸受击调参: `hit.configure_pie_hit_tuning` 为调参靶创建仅存在于当前 PIE 的表现配置并调整单部位冲量 原有临时演员采样在命中未消费时明确失败。代码语法已检查，真实 PIE 调用待验证；使用边界见 `Docs/BBBZombieHitTuningMCP.md`。

2026-11-01 批量表面射线：新增纯读 `level.trace_surfaces`，明确当前编辑器关卡并拒绝 PIE，每次最多二千零四十八条 Visibility 复杂碰撞射线，按输入顺序返回真实命中位置、表面法线和距离，未命中为 null。不绘图、不保存或修改地图。源码 AST 解析通过；前台宿主命中与空域两条探针返回准确地面位置、法线、距离和 null，随后单批六百四十条布局射线全部命中地面，零遗漏。未运行自动化套件。调用方式见 `Docs/BBBLevelLayoutMCP.md`。

2026-11-04 普通关卡构建: 新增保留源材质的原生 HLOD 单簇构建 光照有效性检查 纹理流送组件构建和反射捕获入口 模块编译通过 DeadCity 已完成 CPU Production 整图光照与反射捕获 保存重载后光照及非空体积光照有效 未构建对象和纹理流送组件均为 0 全部 17 簇有效 官方 Slate 短时 PIE 角色截图已核对 尚未进行 2K120 性能验收 详见 Docs/BBBLevelBuildMCP.md

2026-11-04 `editor.configure_inner_outline_material` 原位构建自有后处理材质 双模板组分别提供白色与橙色可见内侧轮廓 独立宽度和强度参数 支持新增或更新后处理材质 不创建兼容入口 工具语法核对通过 实际材质已保存且六个标量及橙色参数回读一致 完整材质再次编译后无新增编译错误 未运行游玩或画面验收。

GPU 分析改为 prepare、等待至少 60 帧、连续 capture、最后 restore；避免将绘制标记切换触发的预阴影缓存重建误判为稳定开销。流程和实测边界见 [BBBGpuProfileMCP](Docs/BBBGpuProfileMCP.md)，专项回归检查通过。

动作左手基准使用现有 Control Rig 求解，仅修改左臂并保留原手指及右臂。FAL 装备、换弹及 Mossberg 三段装填已原位烘焙保存，公共握持端点位置误差小于 0.005 厘米，逐发装填手指接缝误差小于 0.00004 度，插入段人工关键帧文件哈希保持；未运行 PIE，观感待人工审核。制作契约见 [BBBActionLeftHandAlignmentMCP](Docs/BBBActionLeftHandAlignmentMCP.md)。


2026-11-04 僵尸行为步态: `animation_graph.configure_fact_movement_styles` 分别接收 `patrol_style_paths` 和 `chase_style_paths` 两组各三套速度混合 巡逻与追击不再由同一组输入构图。三份待机与固定移动风格共用索引 起步和停步使用分开的速度门槛 原地转身限定在接近静止时。原生编辑器构建通过 两份正式动画蓝图均无警告编译保存 采样骨盆及手臂腿部的移动循环首尾误差低于 0.03 cm 和 0.08 度 现有十项动画图工具检查通过。未启动 PIE 未进行视觉验收。接口说明见 [BBBAnimationGraphMCP](Docs/BBBAnimationGraphMCP.md)。


2026-11-04 僵尸动画工具按原始秒数采样普通与爬行攻击及死亡。移除动作时间重映射参数。移动周期按原片段长度配置并支持三风格速度向量。Mass 行为探针可选择安全的原生状态机读取与八骨轨迹采样。入口边界回归覆盖源时间参数与拒绝旧重映射参数。

工具入口回归 16 项通过。两轮正式场景各约 10 秒采到 33 只僵尸的真实行为与骨骼事实。两种普通攻击的采样时间斜率均为 1.000 并在原始接触时刻判伤。循环倍率未超出 0.8 到 1.2。设定 60 fps 上限时探针下实际约 32 到 35 fps 此数据不作为稳定帧率或性能基准。

换弹制作预览可独立同步正式枪体片段速度和显隐通知；隐藏区间覆盖首尾插值帧，避免临时弹药与原模型同时显示。已刷新12把上线枪械的14段预览并回读隐藏区间，全部Control Rig与变换关键帧保持。未运行PIE；契约见 Docs/BBBActionLeftHandAlignmentMCP.md。

2026-11-06 Take Recorder 新增玩家录制入口，MRQ 按明确列表排除演员。已验证网关等待原生录制结束后交接，样片保存至项目自有目录。新录制禁用自动锁定，供 Sequencer 添加相机，仍需核验回放和渲染。

`Scripts/MCP/Stop-BBBMcpService.ps1 -Port 8000 -WhatIf` 可预览要结束的服务。交接编辑器和批次后，去掉 `-WhatIf` 执行。脚本根据本仓库的服务脚本路径、端口和进程创建时间核验目标。
## 内存报告

`runtime.capture_memory_report` 请求当前宿主执行原生 `MemReport -full`。采集会进行垃圾回收，可能令编辑器短暂停顿。返回 `requested` 时等待 `Saved/Profiling/MemReports/` 中出现带有 `report_name` 的报告，并确认文件写入结束后再分析。该工具不保存项目资产。已在 UE 5.9 的 BBBTest 编辑器中核验批次完成和报告落盘。

2026-11-18 资产迁移恢复按原批次证据处理混合状态：正式目标需已保存；旧副本需匹配原始 SHA256；旧重定向器需准确指向正式对象。使用引擎合并副本并更新引用，旧包无引用后通过引擎删除，最终回读磁盘和资产注册表。发现组外引用、未知文件或未保存项目包时保留原路径。入口仍为控管原批次的 recover；原生执行结果以批次回读为准。 BBB_Evac 原批次已回读 349 个正式目标，原生清除 349 个旧包；未运行 PIE。

迁移恢复按 UE 对象标识核对目标路径。目标仅大小写不同时仍须通过源文件摘要、目标类型及旧引用清理核验。已在 BBB_Evac 的 15 个动画蓝图及配套资产恢复批次验证。磁盘目录大小写需单独核验。



2026-11-28 严禁多开编辑器三层硬拦截：修订 Law 移除“拉起独立进程”表述；`Start-BBBMcpEditor.ps1` 移除 `-Multiprocess`；`BBBMcpEditorStartup.py` 加入项目级 Win32 单实例互斥锁并在自动化多开时拒绝登记且立即退出；`HostRegistry.refresh()` 巡检发现已有主共享宿主后多余的自动化/无头 `UnrealEditor.exe` 副本时自动终止并告警。已完成语法编译校验与常驻服务重启。

2026-11-29 角色后坐力分层迁移由 `animation.move_split_recoil_to_layers` 完成。正式主图和基础层已无警告编译并保存，回读验证两套骨骼遮罩、零秒采样、头部 AimIK 参数及姿势处理顺序。未运行 PIE。见 [动画图 MCP](Docs/BBBAnimationGraphMCP.md)。

2026-12-03 `editor.configure_pbr_neutral_tonemapper` 在指定自有包内构建替换色调映射的后处理材质。适用于 sRGB 工作色域和 SDR 输出，使用引擎已预曝光的 HDR 场景和 Bloom。BBB_Evac 前台宿主独立回读后处理域和替换位置。算法见 [Khronos PBR Neutral](https://github.com/KhronosGroup/ToneMapping/tree/main/PBR_Neutral)。

2026-12-04 `level.rebuild_existing_hlod` 在当前自有普通关卡中重建失效的既有 HLOD 代理。请求指定关卡包。保留原分簇与切换距离，原生验证后保存地图及涉及的代理包。返回簇数、重建数和源网格、代理网格三角面总数。先用 `level.inspect_level_build` 核对源图，在打包地图中用 `r.HLOD.ListUnbuilt` 复核。


2026-12-05 清理脚本改为带 BOM 的 UTF-8，修复 Windows PowerShell 5.1 按本地编码误读中文导致的解析失败。已使用 Windows PowerShell 5.1 执行 -WhatIf 核验。

单个同名骨架或骨骼网格可使用 move_assets_batch 的 defer_referencers=true，先预检，再执行。仅保存目标和临时重定向。必须按 pending_referencers 分批重存，核对旧引用清零后清理重定向。依赖检查以 integrity_ok 表示完整性，缺失项随正常只读结果返回。已通过脚本语法检查，原生执行需项目编辑器支持。

UE 5.9 管理依赖查询关闭默认游戏包和编辑器包过滤，避免把普通包引用计作管理引用。分区迁移在清理源图前比较磁盘 Actor GUID、世界归属、数据层和 HLOD 层。Lyra 和 RifleAnimsetPro 预览工具仅允许新 OtherAnimation 对应来源目录。骨骼网格和骨架分批迁移已在 UE 5.9 保存并回读两个目标，引用修复需另行核验。

迁移恢复可核对原批次保存的源摘要、实际音频对象和正式目标，使用引擎清理无引用的 SoundWave_0 残留。UE 5.9 混合批次已回读 80 个目标，含 7 个音频残留的旧包和引用均已清零。

分区关卡维护请先读 Docs/BBBAssetMaintenanceMCP.md。可用 assets.check_editor_map 打开并检查指定地图，用 assets.inspect_map_meshes 对照外部包与当前组件。删除地图、核对缺失软引用与处理空数据层重复均须先预检。媒体 UI 材质创建须显式传 uv_offset 和 uv_scale，完整画面使用 [0, 0] 和 [1, 1]。

资源包导入支持 copy_staged 复制已解压的原始包树。通过引擎 Advanced Copy 包头重写组内引用，核对目标类型与旧根引用，不覆盖已有目标。完成后使用 finalize_only 核对 ZIP CRC、组外引用及同类型目标，再分批原生清理暂存包。UE 5.9 的 Shadow Unit 资源已回读 1867 个目标，项目依赖缺失为零，暂存根已清理，脏包为零。资源原有的七个失效纹理路径已映射到包内对应纹理。

`editor.apply_skeletal_mesh_weights` 使用原生修改器预检单级网格的局部权重，保存前核对全部源顶点。UE 5.9 实际保存后回读了 27,573 个源顶点，878 个与清单一致，其余 26,695 个保持原值，网格参考姿势、材质、三角形及关联骨架未变。示例资产原有的网格与骨架父链不兼容仍会触发资产检查错误，权重回读不代表骨架兼容性验收通过。使用方式见 [通用编辑器工具](Docs/BBBGenericEditorMCP.md)。
