# 2026-10-25 领域命令验收

| 当前能力 | CLI 入口 | 本轮验收 |
| --- | --- | --- |
| 科技／市政进度、选取、搜索、10 类过滤 | `technology status/set/search`、`civic status/set/search` | 实机读进度，离线查匹配依据、多条件、分页和指纹；选择逻辑隔离回归 |
| 当前政体、可用政体、政策及变更 | `government show/list/change`、`policy show/set` | 实机酋邦／政策回读；变更、资格、丢回应确认隔离回归 |
| 万神殿、信条、宗教状态 | `religion pantheon/choose-pantheon/beliefs/show` | 实机查询；选择与信仰扣费的单次提交隔离回归。万神殿是满足条件后选择信条，不是建造建筑 |
| 伟人候选、点数领取、金币／信仰赞助、过去招募 | `great-person list/recruit/buy/history/reject` | 实机候选与历史查询；付费确认隔离回归和两币种预演 |
| 气候概览、碳排放、事件 | `climate show/history` | 实机概览及已知空历史；非空事件、分页、隐藏地点与缺失接口隔离验证 |
| 本方历史年表 | `history show` | 实机返回两条历史时刻，含回合、时代得分与描述 |
| 总督任命、调派、升级 | `governor list/appoint/assign/promote` | 实机列表；既有动作确认及目标归属隔离回归 |
| 科技／文化／信仰／金币每回合产出、外交支持、使者 | `empire show` | 实机 JSON 数值回读 |
| 帝国资源、城市、小道消息 | `empire resources/cities/gossip` | 实机查询；本局可见小道消息为空 |
| 已相遇文明身份、文明及领袖能力 | `civilization list/show/abilities` | 本局尚未遇到其他主要文明；实机查本方身份和关联规则，已相遇／未相遇门禁隔离验证 |
| 全球资源界面 | `resources global` | 实机查询为空；隔离验证外国可交易量来源，禁止读取外国原始库存 |
| 时代得分、城邦、使者、世界排名 | `era show`、`city-state list/envoy`、`ranking show` | 实机只读入口；派遣使者隔离回归及预演 |
| 资源、奢侈品、战略资源、历史古迹、村庄定位 | `map search resource/luxury/strategic/antiquity/village` | 实机得到 4 处奢侈资源、3 处战略资源；古迹／村庄为空；迷雾、资源识别和动态地点隔离验证 |

691 项定向测试通过；四次顺序的前台 CLI 只读会话共 47 次工具调用，无错误、无 pending，退出均正常。另一个离线会话执行 2 次搜索、8 次操作预演，全程未连接游戏。当前局面保持苏美尔 T16、种子 −1896272000，原始基准指纹未变；本轮未在实机消费资源或更换政策／政体。非空伟人招募史、气候事件、小道消息及遇到其他主要文明后的结果仍待对应实机局面验收。

原生来源包括 `ClimateScreen.lua`、`GreatPeoplePopup.lua`、`HistoricMoments.lua`、`ReportScreen.lua`、`GlobalResourcePopup.lua` 和政体面板。
