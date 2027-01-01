# 六行为事实动画构图

当前唯一行为契约为 Idle=0 Alert=1 Patrol=2 Chase=3 Attack=4 Dead=5。普通命中使用部位减速和物理受击。没有独立硬直行为 旧枚举布局和三动作组接口不保留。

## 干净重建

`rebuild_fact_driven_state_machine` 接收独占持有的动画蓝图 同骨架速度 BlendSpace 两个动作序列以及三个只读事实属性。动作依次为攻击 死亡 `action_values` 必须为 [4 5]。事实属性依次为 BehaviorFact MovementSpeedFact ActionProgressFact。可明确指定事实动画父类。

原生构图删除旧函数 事件图 成员变量和动画节点。生成 Idle Alert Patrol Locomotion Attack Dead 六状态。死亡没有出口。巡逻和追击按实际水平速度求值 BlendSpace。停住时进入待机。过渡使用标准惯性化。构图只修改内存 Python 入口必须无警告编译后仅保存目标。不保存旧图或兼容分支。

重建后依次配置循环变体 动作变体和持续爬行。原生依赖为项目 Source/ABBB_EvacEditor 下的 BBBAnimationGraphEditorLibrary。宿主必须加载最新编译模块。

## 循环与动作变体

出生变化使用 `BBBMonsterVariationDefinition` 与实体 `Variation` Fragment。`configure_fact_movement_styles(asset_path, patrol_style_paths, chase_style_paths, blend_duration=0.18)` 分别指定三套同骨架巡逻速度混合和三套追击速度混合 各组路径不得重复。分别干净重建 Patrol 和 Locomotion 图。固定 `LocomotionStyleFact` 只激活一个分支 `AnimationSpeedFact` 为实际水平速度除以出生速度倍率 `LoopPhaseFact` 为 Mass 持续维护的归一化相位。巡逻循环时长由表现配置 `PatrolCycleSeconds` 定义 追击沿用走跑冲刺的时长配置 速度采样点间按步幅插值。三待机变体与移动风格使用同一索引 起步门槛为静止上限加五厘米每秒 停步门槛仍为静止上限。原地转身仅在三厘米每秒以下进入 六厘米每秒以上退出。表现 Actor 重建不重新抽取风格或起点。拒绝 PIE 脏包 无效类型 非独占写入及编译警告。

待机与警觉现在也显式采样连续实体相位；动作和循环变体的选择读取 `VariationSeedFact`，不再使用 Actor 的临时编号。既有僵尸图必须重新配置循环与动作变体，不保留旧属性别名。循环入口结果返回 `continuousEntityPhase=true`，不返回旧起点桶数。按需组合素材风格，不新增玩法状态、逐实例动画计时 Tick 或动态材质实例。

`configure_fact_locomotion_variants` 参数为 asset_path idle_paths alert_paths stationary_speed blend_duration。它重建独立 Idle 与 Alert 姿势图。循环序列按稳定表现身份选择并错开播放起点。警觉只有一条序列时不复制相同样本。Patrol 与 Locomotion 保持实际速度混合 不写 Mass 事实。

`configure_fact_action_variants` 只接受攻击 死亡两个非空组。variant_paths 按组展开 counts 提供两个数量。progress_pivots sample_pivots progress_ends 必须与序列一一对应。逻辑进度 0 pivot end 映射到动画采样 0 sample pivot 1 然后保持末帧。满足 0 < pivot < end <= 1 及 0 < sample pivot < 1。

当前攻击逻辑 pivot 为 0.4。各序列采样 pivot 取真实命中姿势。死亡可提前倒地并保持末帧。线程安全动画函数只读事实 根据动作编号或进入时间变化翻转姿势槽。同状态新攻击也使用惯性重启 不在原生动画实例保存第二套播放器。

持续爬行构图与只读场景诊断见 [BBBFactCrawlMCP.md](BBBFactCrawlMCP.md)。爬行是姿态事实 复用相同六种行为。

## 资产与检查入口

`prepare_in_place_cycles(asset_paths, compression_reference_path)` 接收最多十六条明确的项目循环动画。先检查全部资产的独占写入状态和脏包 再将根轨道归零并对骨盆尾段做平滑接缝修正。压缩配置取自同骨架正式样本。拒绝错误骨架 缺失轨道 PIE 和保存失败。各资产逐项保存并回读根位移 批量不是事务 不自动回滚或重试。

移动循环时长由共享 `BBBMonsterVariationDefinition` 配置保存。三个向量依次对应三个固定风格 每个向量的 X Y Z 为走 跑 冲刺的真实循环秒数。待机三时长和警觉时长也从正式片段读取。变体选择和相位不在 Actor 中重新生成。

`inspect_mass_variation_network()` 只读查询全部同进程 PIE 世界。按稳定 instanceId 比较 variationSeed infection locomotionStyle speedScale phaseOffset 和速度配置。迟加入必须实际看到新增世界及相同属性后才算通过。loopPhase 是本地连续表现相位 不作为需要逐帧同步的网络事实。

`create_speed_blend_space` 创建不存在的一维速度混合资产。样本同骨架 速度严格递增且首项为零。调用前检查循环根轨道与接缝。已有资产不覆盖。

`create_merged_skeletal_asset` 从同骨架模块的导入 MeshDescription 合并材质 UV 和蒙皮 构建三层 LOD。不能用临时运行时合并结果替代可重建资产。

`create_mass_presentation_variant` 为明确合并网格创建不存在的载体 定义与实体模板并互相绑定。`reparent_presentation_blueprint` 配置明确原生表现父类。`configure_actor_animation_blueprint` 将无警告编译的同骨架动画类绑定到指定载体组件。

通用显式双通道构图与只读查询连接能力用于明确的新表现需求 不用于僵尸旧状态机兼容。僵尸正式父类只使用 BBBMonsterFactAnimInstance。

`capture_monster_animation_transition` 使用六行为编号 必须明确传入 initial_speed target_speed。静止速度为零。采样走真实动画蓝图 不替换成单节点播放。

动画样本 群体验收 根轨道审查分别写入 Saved/temp/AnimationSamples Saved/temp/PopulationBenchmarks Saved/temp/AnimationAudits。收尾仅清除本次前缀。任何构图成功都不等于视觉或性能通过。

所有资产修改拒绝 PIE 和其它会话未保存编辑 受控资产保留签出与冲突检查 未受控资产不因工作区映射而拒绝写入 并报告未受版本保护 保存后必须重载和实际验证 不自动 Submit Get Latest 或 Revert

## 血效定义绑定

`BBBAssetMaintenanceToolset.configure_monster_blood_residue` 参数为 settings_path channel_path splatter_material_paths droplet_material_paths pool_material_paths。配置独占持有后重建三类环境残留参数并保存回读。现有 Definition 绑定与共享 Niagara 保留 不修改表现蓝图 不提供旧参数或旧工具名称兼容。材质构建与 PIE 只读验收见 BBBHitReactionMCP.md。

拒绝脏包 PIE 每组重复或空材质列表及错误资产类型。工具只编辑已有配置 不创建配置或改写定义绑定。返回 success settings parameters groups 和 particleSystemRebuilt=false。粒子效果必须另外进行真实命中验证。
# 角色普通运动与离散动作

玩家普通移动由 Grounded 状态机驱动。主图与链接层用下文的 author_grounded_animation 装配。倒地等待、接受救援、帮扶与起身使用后置 FullBody 蒙太奇。僵尸事实动画工具保持独立。

`configure_special_infected_actions(asset_path, sequence_paths)` 在特感事实图上原位重建动作分支。最多十个同骨架序列，依次是蓄力、冲撞、恢复、喷吐、潜行、狂攻起势、受阻收势、左移、右移和后退。未使用的位置传空字符串。冲撞按实际推进距离与表现步幅读取 `SpecialLoopPhaseFact`。潜行和三个方向步态读取 `LoopPhaseFact`，其余动作读取 `SpecialProgressFact`。混合时长由表现配置提供。死亡、爬行、踉跄与攀爬优先于此分支。工具编译并保存蓝图，等待 PIE 结束后再操作。

`build_special_infected_assets(destination_root, prefab_root, recipe)` 为四类特感的明确自有目录建立逻辑 表现 实体模板 载体 动画蓝图和速度混合.制作描述必须指定 source_logic source_presentation source_actor mesh sequences sample_speeds logic_properties presentation_properties 以及可选 special_properties.九个同骨架序列依次为待机 行走 跑步 攻击 死亡 蓄力 冲撞 恢复 喷吐.预制资源目录必须是 Shared/Injury 下同名变体.已有输出只允许复用相同制作描述指纹 并拒绝覆盖其它来源.通过标准 IK Rig 与 IK Retargeter 生成同骨架的正式序列 并装配爬行 踉跄和攀爬.制作描述 stage=animations 可在无渲染宿主仅准备二十二个动作序列.材质适配和完整表现校验后保存完成标记 失败前已经保存的自有输出可按相同指纹继续.预制网格必须提前离线制作 不进行运行时切割.

同一入口支持离线打磨。`stage=survey` 使用 `sources` 指定一至三十二份序列，回读骨盆、头、手、脚的组件空间轨迹和首尾误差。`stage=polish_animations` 在 `animations` 中为每个动作指定 `source`，可选 `frames` 裁剪区间和 `loop` 循环收尾。`root_lock_frame` 默认使用重定向源的第 0 帧，连续片段应共用同一根骨基准。可按需加入 `entry_pose`、`exit_pose` 或 `body_pose`。每项用 `asset` 和 `frame` 选择同骨架的参考姿态，可用 `bones` 限定骨轨，用 `strength` 调整权重，并用 `blend_frames` 控制首尾混合长度。工具拒绝覆盖非本工具制作的资产。`stage=polish_physics` 使用现有物理与受击配置内核写入 `physics`、`profiles` 与 `hit_properties`。

`stage=polish_retargeters` 先按双肩横向校准目标根骨朝向 再清空旧姿势偏移. 原生同形身体保持源参考姿势 共享动作按校准后的目标重新对齐. 两套重定向器复制源根轨并固定辅助骨到实际手脚. 随后通过 `polish_animations` 原位重建明确动作 动作复用指纹包含当前姿势与操作栈. 原生动作额外保留参考姿势及父级一致的非链附属骨 例如触须 下颌和扭转骨 参考姿势不一致时拒绝直接复制. 循环收尾后重新生成辅助手脚轨道 并记录明确制作参数 不改变源第三方资源或运行时逻辑.

不同原片的动作可用 `root_reference` 指定同骨架参考序列的首帧根骨。已通过组件空间采样确认原片为原地动作时，可用 `preserve_component_pelvis` 保留锁根前的骨盆位置，避免裁掉根骨运动后把原来被抵消的位移留在骨盆上。

`stage=polish_motion_timing` 从当前三份速度混合空间读取既有六个速度点 按新动作的支撑脚位移重算步频和突进步幅. 仅保存唯一表现配置 不重建动画图 不改变速度与技能时机. 在 `polish_animations` 完成后调用.

`stage=polish_graph` 输入 `idle` 三份待机 `alert` 一份警觉 `styles` 三组待机走跑冲刺角色名 `attacks` `attack_pivots` `deaths` 四项 `special` 和 `special_animation`.完整重建当前事实图 不叠加旧状态图.速度混合包含静止 蹒跚 行走 追近快走 跑步 冲刺六个速度点.支撑脚后移速度中位数用于离线标定三种风格循环时长 高速冲撞保留至少零点四秒循环以保持姿态可读.攻击采样将手部实际接触帧映射到已有伤害时刻 死亡按原始时长结束并保持终姿.潜行与狂暴使用不同移动风格.喷吐在释放帧分段 并将同帧头部位置变换为逻辑配置的局部发射偏移.返回循环时长 步幅 保存与唯一表现配置校验 不进行自动游戏验收.

`create_slime_assets(destination_root)` 在明确的正式 Shared/Slime 目录原位装配喷口 飞行拖尾 撞击泼溅 地面水洼与少量气泡.现有 DA_Slime 的表现分区统一保存资源 配色 形变比例 拖尾寿命 铺开及消退时间和距离预算.原玩法数值与实体模板保持原值.制作阶段统一世界空间 使用 DataInstance.Alive 回收粒子 并明确写入 vec4 动态材质通道.地面保留来源实例的全部纹理参数 母材质接入贴花生命周期透明度.液体遮罩采用共享自有纹理副本 最大1024并关闭流送 减少运行时首次流送波动 不改原包纹理.同一指纹的只读结果可回报素材实际连接的动态通道.制作使用独立的现有水体与血液素材副本 不改第三方原包.仅在没有 PIE 时执行.相同制作指纹完成后只读回报就绪状态.

`preview.capture_slime_presentation(definition_path, file_prefix)` 在明确的渲染 PIE 中仅驱动正式表现载体 不生成 Mass 实体或玩法伤害.拍摄喷口 飞行 落地 成形及消退五个时刻 并回读粒子快照.前缀使用 Saved/temp 下的任务目录与名称. `preview.get_slime_capture_status()` 返回当前进度 实际时刻及图像路径.完成或失败均销毁自有灯光 地面与载体并清理回调.最终场景观感以实机为准.

`animation_graph.import_special_infected_prefabs(destination_root, prefab_root, source_mesh_path, part_ids=[])` 从同名 ArtSource 制作源导入专属骨架、物理、三档身体和内部组织。空断点列表导入身体；非空每批最多三个断点，包含三档封口及蒙皮/静态掉落与剩余段。每项保存来源指纹并回读骨架和 LOD，重复调用仅复用完全相同来源，拒绝覆盖来源不符的资产。无需 PIE，可在 NullRHI 宿主调用。

## 物理姿态到全身蒙太奇的交接

`animation_graph.configure_snapshot_montage_source(blueprint_path, slot_name, condition_getter, snapshot_property, blend_duration=0.25)` 在已有唯一全身槽之前接入只读 FPoseSnapshot。条件必须来自原生线程安全查询。条件为真时使用物理退出快照，结束后混回原源姿态；普通 MM、根骨、脚部和装备链保持原有结构。不创建起身状态机，不改变运动库。重复构图、错误快照类型或非线程安全查询会被拒绝。仅用于明确自有动画蓝图，构图后无警告编译并保存。

`motion_matching.create_schema` 的 `trajectory_offsets=[]` 创建仅姿态通道的搜索格式，适合一次性动作选择。采样骨属性可用现有反射配置工具设置；修改后必须刷新格式并核对数据库实际维度及索引，不能仅凭保存成功判定索引已更新。


`preview.probe_mass_behavior(action, file_prefix, duration_seconds=30, sample_interval=0.2, include_animation=false)` 在真实 PIE 按游戏时钟只读采集正式实体。`include_animation=true` 额外使用已有原生类型与初始化检查读取实际状态机和活跃播放器 并记录八个骨盆及肢体骨骼的最终组件空间变换。不使用固定状态机索引 不推进动画或修改预算。采样间隔可低至 1/120 秒 实际频率受游戏帧间隔与探针耗时限制。输出为 Saved/temp 下的专属 JSONL 结束或世界替换时撤销回调。


普通攻击与死亡使用 `ActionElapsedFact` 直接采样原始秒数。`animation_graph.configure_fact_action_variants` 只接收 `asset_path` `variant_paths` `counts` 与 `blend_duration`。已移除时间锚点与 Hermite 重映射。`animation_finish.configure_fact_animation_finish` 同样移除 `crawl_attack_sample_pivots` 并让爬行攻击和死亡保持原速。玩法配置按相同的出生种子与动作编号选择接触秒数和恢复秒数。

移动周期保存原动画长度。`PlaybackRate` 默认为 1 并限制在 0.8 到 1.2。普通移动按三种风格分别配置 PatrolSpeed WalkSpeed WalkerChaseWalkSpeed RunSpeed SprintSpeed 与 SlowWalkSampleSpeed 向量。可通过现有 `animation_finish.configure_speed_blend` 原位重建速度采样并刷新缓存。

## 地面动作制作

`animation_graph.author_grounded_animation(asset_paths, recipe)` 只在编辑状态工作。目标为明确自有包名数组。每批 1 至 32 个。recipe.rows 与目标逐项对应。每次只执行一种 recipe.action。重定向使用已有 retarget.retarget_sequences。
- clip 处理已重定向片段。mode 取 idle jump pose cycle start stop pivot。in_place 启用原地播放。可传原始帧数 frames 及闭区间 range。pose 的 base 指向同骨架非加法样本。cycle 必填 speed 与 direction。speed 是正数参考速度 单位厘米每秒 写入 GroundSpeed。direction 是骨架空间中的前进方向 [x y] 二维数组 例如 MMC 正前方为 [0 1] 正右方为 [-1 0]。markers 建立 Support 轨。切片会逐条重写骨轨。需要重新截取时传 source_clip 指向已重定向的完整原片。两者必须同骨架、骨轨、加法模式和帧率，目标无通知和同步标记，frames、range 均指向完整原片。起停与急转必须传 motion 原始根位移序列与 compression 可索引曲线压缩资产。急转的原点为折返点。生成 Distance 与左右脚相位。已裁剪的起停与急转片段仍需指定原始根轨的 range 闭区间 使区间帧数与现有骨轨一致。不要重新裁剪现有循环片段。
- cycle start stop pivot 在球关节轨迹中扣除源根平移 再按路程重建左右脚掌速度 FootSpeed_L 和 FootSpeed_R 单位厘米每秒。StridePhase 用步幅及相对速度表示连续步态周期。循环用步幅基频确定相位原点。verified.plants 按左右脚分别返回低于 55 厘米每秒的样本数 实际接地还受高度与锁定半径约束。
- clip 使用 mode=feet 时只从现有骨轨烘焙左右脚掌相对骨盆的位置曲线 BallLX BallLY BallLZ BallRX BallRY BallRZ。其它模式传 foot_pose=true 可在切片后直接烘焙。verified 返回采样数和首中尾右腕坐标。写入后检查六条曲线。徒手运动集通过 walk_starts_right jog_starts_right crouch_starts_right 挂载第二组八向起步。持枪起步使用已有四向全身片段。停步使用双脚版本并按距离和脚位选取切入时间。
- `sequence` 针对已有序列定点写入。新目标从 `source` 指定的项目内序列复制。已存在的目标保留未指定的轨道，重新传 `source` 不会整体替换。默认 `in_place=true`，锁根到零并按 `loop` 设置循环。浮点 `curves` 为名称到数值数组的映射，每条至少两个有限值，按全片等间隔线性采样。可传 `compression`。传 `markers` 会重建 Support 轨，元素为 [名称, 周期比例]，比例范围为左闭右开 [0,1)。
- `sequence` 的 `hold_frame` 从独立来源按零起点帧号提取固定姿势。`yaw_correction` 按源关键帧逐项传入角度，校正 `root_children` 指定的根级子树，默认 pelvis、ik_foot_root、ik_hand_root。两者分别使用。加法动作以同骨架的独立 `base` 第零帧为基准，默认网格空间旋转，`local_space=true` 改为局部空间。
- `aim` 的 `samples` 按俯仰从下到上三行，每行从左到右三个或五个同骨架网格空间加法样本。也可提供同数量的 `points`，每项为 [偏航角, 俯仰角]，每轴均在 −90° 至 90° 内，至少三个点。重建整张网格，按样本数量回读。
- `profile` 为运动集写入明确的 `properties`，支持通用属性接口的 `refPath`、`structType` 配合 `structText` 及数组。缺包时指定同类数据资产 `template`。只更新列出的顶层字段，数组整体替换。MMC 的站蹲与举枪组合用四个身体姿势，六套步态的每个方向保存实测速度。Jumps 内用站定、步态、方向和抬起脚位关联两种持枪姿势，TouchTime 和 LoadTime 均为落地片内的秒数。`set` 的 `fields` 仅用于已有资产的简单动画引用、方向子字段和标量。
- `sequence` 可指定 `preview_mesh` 为与动画同骨架的预览网格包路径。仅更新预览时传 `in_place=false` 并省略骨轨、压缩、曲线和标记参数。保存后用 `assets.inspect_content_dependency_integrity` 核对预览引用。
- `montage` 需要与 `sequence` 共骨架且已有单一 `slot` 的蒙太奇，新目标从 `template` 复制。`anchors` 为 [原片秒, 动作秒]，从 [0,0] 到原片末尾，两轴严格递增。省略时原速播放。`in` 和 `out` 控制淡入淡出秒数。`out_trigger` 指距动作末尾多少秒开始退出，默认 0，在 0 到 `out` 之间且不能超过动作时长。原通知会被重排，只有 `retain` 指定的轨道保留模板通知对象。各轨按原事件顺序提供同数量的 [时间] 或 [起, 终]。`states` 按 [轨道名, 原生通知状态类路径, 起, 终] 追加，类来自 `/Script/ABBB_Evac.`，全部时间按新时间线的秒数填写。重写后回读轨道、数量及区间。
- `graph` 调用项目编辑器的 `ConfigureGroundedGraph`。主图 `layer=false` 要求现有 LocomotionStateMachine 内含 Grounded 与 Airborne。地面有 Idle、Start、Cycle、Stop、Stance、TurnInPlace，空中有 JumpStart、FallLoop、Land。工具重建内部姿势、入口别名和惯性化规则，绑定线程安全更新的 Motion、脚底曲线、观察偏移以及单次缓存的武器槽。空中换枪姿沿用主动作的双腿与足部曲线。务必先核对目标布局。`layer=true` 绑定共享装备层的手腕、左手和瞄准控制。`compile_only=true` 只编译保存。编译须得到 BS_UpToDate。
- `input_gait` 创建或更新 `IA_Walk`（Bool）、从 `IMC_Default` 移除 `IA_Crouch` 的 `LeftControl` 映射并写入 `IA_Walk -> LeftControl`，然后更新 `BBBPlayerController` 的 `PlayerInputSystem.Config.WalkAction` 并编译保存回读。
- `sprint_pack` 针对已有 `UBBBLocomotionAnimSet`，批量重定向缺失的冲刺序列（循环、左右弧线、转身冲刺起步、双脚急停），从 `Root_Motion` 原片测算实速/弧线角速度并烘焙 `Ball*`、`FootSpeed_L/R`、`FootPhaseX/Y`、`Distance`、`BrakeWindow`、`TurnYaw`、`CarryGrip` 与 `Support` 同步标记，最后写入 `Sprint` 与 `SpeedScale` 并保存回读。
- `turn_pack` 针对已有 `UBBBLocomotionAnimSet`，按真实 `Root_Motion` 批量烘焙 Lyra 标准原地转身曲线（单调 `RemainingTurnYaw`、`TurnYawWeight`、`TurnGate`、`DisableLock_L/R`、`FootSpeed_L/R`、`Ball*`，顺手移除废弃 `DisableHeadLook` 曲线），倒序扫描完整落脚后的真实 `SettleTime` 并更新各姿态 `Turns` 离散表（不改姿态其余字段）。主图 `TurnInPlace` 使用双缓冲 `SequenceEvaluator` + 惯性化 `BlendListByBool`，并在 `FootPlacement` 前接入 `ModifyCurve(DisableLock_L/R = Motion.FootUnlock)`，自动清理旧 `HeadPoseCorrection` 层与 `Get_HeadLookAlpha`。
- `jump_curves` 对已有跳跃序列使用空对象行。按原始骨轨计算双脚相对骨盆位置和脚掌速度 以及 JumpPelvisHeight 和 JumpPelvisSpeed。不会改动骨轨。
- `fall_loop` 写入已有的同骨架坠落目标。每行传入 fall 动态循环路径 upper 持枪动作路径 upper_frame 上身取样帧及布尔 shouldered。目标必须与来源不同。根骨固定 下肢和骨盆跟随循环 首尾闭合。写入后回读骨骼轨迹和脚位曲线。
- `jump_clip` 对显式目标使用 source 与 shouldered，从完整 Root_Motion 原片保留支撑段，生成脚位、脚速、骨盆和持枪曲线。对脚踝或斜向大腿骨轨的局部转速尖峰做邻帧平滑，保留事件时间。返回 rel_lift、rel_peak、rel_touch、rel_load 以及对应的 entry_end、peak_time、touch_time、load_time。
- 斜跳用同一个 `jump_clip`。source 指向同脚位侧跳成品，longitudinal 指向同脚位纵向成品，lateral_events 和 longitudinal_events 分别取前一步回读结果。按离地、最高点、接触和承重对齐骨轨，保留侧向的节奏。按髋到踝的横纵分量修正大腿朝向，补偿脚踝旋转，按双脚支撑点调整骨盆高度。所有目标在 asset_paths 中逐个声明。
- `jump_set` 用 entries 整组写入。每项包括 target、air、direction、stationary、shouldered、running、sprinting、left_foot_up 以及 jump_clip 回读的 events。direction 采用 Forward、ForwardLeft、ForwardRight、Left、Right、BackwardLeft、BackwardRight、Backward。用空行核查已有组，分段跳跃按支撑脚计算窗口。
- `graph` 的 `air_only=true` 重建主蓝图空中状态和地空过渡，保留地面子图及持枪层。起跳匹配差异选择常规或延长过渡，连跳读取 Motion.JumpBlendTime。下落和接地各自使用独立采样。
- `strip_curves` 按 `/Game/_Project/` 目录或显式资产列表批量移除指定废弃浮点曲线（如 `DisableHeadLook`），保存并逐条回读验证。

每批检查 `saved` 与 `verified`，再按包回读属性、曲线、通知或蓝图连线。已有目标在多包操作失败时可能已部分保存，先回读首个失败包再继续。
