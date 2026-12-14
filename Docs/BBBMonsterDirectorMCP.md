# BBB Monster Director MCP 工具

领域名：`monster_director`（对应 `Scripts/BBBMonsterDirectorToolset.py` 与引擎原生 `UBBBMonsterDirectorEditorLibrary`）。

用于操作推进式关卡导演系统（固有僵尸 `Population` / 周期动态波次 `DynamicHorde` / 预制事件波次 `EventWave` / 禁刷区 `BlockSpawn`）。

## 公开工具

- `monster_director.inspect_directors(expected_level="")`
  - 只读列出当前编辑关卡中的导演实例、区域用途统计、事件波次列表及校验状态。
- `monster_director.validate_director(expected_level="", director_name="")`
  - 校验导演定义资产、实体模板与区域绑定完整性。
- `monster_director.preview_spawn(expected_level="", director_name="", mode="DynamicHorde", target_id="")`
  - 以当前编辑视口相机作为参考玩家，在场景绘制合格出生点（绿球）与排除点（红点）并返回原因统计 JSON。
  - `mode` 支持 `Population`、`DynamicHorde`、`EventWave`。
- `monster_director.read_pie_status(director_name="")`
  - `alive_by_type` 和 `alive_by_event` 按实体归属统计仍存活的怪物，可核对特感真实生成。预览接口的 `Placed` 模式返回预摆点附近通过导航、地面和胶囊筛选的坐标，供更新布局前核对。
  - 读取 PIE 主机世界中导演的只读实时状态（运行开关、存活/累计/预留数、固有区激活进度、动态波次冷却、运行中事件列表）。
- `monster_director.control_pie(action, director_name="", event_id="")`
  - 控制 PIE 主机导演，`action` 支持：`Start`、`Stop`、`PauseDynamicHorde`、`ResumeDynamicHorde`、`TriggerEventWave`、`StopEventWave`。

- `monster_director.configure_layout` 按模块标签创建或更新普通预摆、出生区与事件绑定。区域在引用它的触发器之前提供。可复制已有导航体积并重建导航，返回瓦片数。保存范围限于目标导演、模块和导航外部包。
- 出生区域可以设置 `population_count`。未绑定到事件的区域按该数量一次性铺怪，并使用导演人数倍率。值为零时由周期波次使用该区域。
