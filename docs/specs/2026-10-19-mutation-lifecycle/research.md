# 状态变更改造的原生依据

2026-10-19 按游戏安装包核对。下表是当时版本的观测。完整基线见[变更审计](../2026-10-19-mutation-audit.md)。

| 对象 | 原生或静态证据 |
| --- | --- |
| 政体参数 | 本机原版 GovernmentScreen 向 RequestChangeGovernment 传 Hash，当前 builder 传 Index |
| 总督晋升 | 原版 HasPromotion 查询用 promotion.Hash，提交操作的参数用 Index |
| 政策两阶段 | 原版政策付费解锁与 RequestPolicyChanges 是两个动作；当前实现同块连续写入 |
| 多回合过程 | 原版政体流程展示无政府期；间谍旅行／任务也需后续回合 |
| 单位升级 | 原版 UnitPanel 的宽松可见性与真实资格查询不同；升级目标由原生结果返回，UnitUpgraded 按原 full ID 回读 |
| 建造道路 | Expansion2_Routes.xml 普通道路消耗一次建造次数；铁路不耗次数，但耗铁、煤各一 |
| 拒绝伟人 | 原版 LOC_GREAT_PEOPLE_PASS_DETAILS 明确消耗伟人点数，并把消耗作为其他玩家招募折扣；现有代码误写信仰 |
| 宗教创建 | ReligionScreen 通过已赚取信条数、已装备信条集合和宗教归属决定阶段；三个原生命令分开提交 |
| 商路 | TradeSupport 与 TradeOverview 的路线数据包含 TraderUnitID 和始末城市 owner／ID |
| 占城决定 | 原版 RazeCity 保存选中城市；当前 builder 每次重新取队首 |

原版来源均为本机安装包 Assets：Base/Assets/UI/Panels/UnitPanel.lua、Popups/GreatPeoplePopup.lua、ReligionScreen.lua、TradeSupport.lua、TradeOverview.lua、Popups/RazeCity.lua；DLC/Expansion2/Data/Expansion2_Routes.xml；Base/Assets/Text/en_US/InGameText.xml 的 LOC_GREAT_PEOPLE_PASS_DETAILS。
