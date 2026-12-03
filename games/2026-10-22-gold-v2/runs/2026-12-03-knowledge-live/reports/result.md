# 秦始皇神级对局 · 十回合知识查询实测

2026-12-03，代码版本 `238b4353`。从有两百回合以上胜局记录的三个不同原始基准随机抽得 `benchmark_gold_v2`（历史 T224 科技胜利）。新轮次加载 T1，游戏回读中国、种子 1501391872。原件 SHA-256 为 `cb84122718eac4e4e21514de1e6cb9fa2f850d9036c2180656cf92b354f85dff`。

连续十个回合均取得原生确认，T1 → T11。单个在线 CLI 会话完成 19 次知识命令，18 次正常返回，1 次未知 ID。首次查询 547.0 毫秒，后续 17 次正常返回的中位数 66.5 毫秒，范围 47.5–88.2 毫秒。所有知识命令合计 1.701 秒。

采用 CLI 单调时钟 `cli_seconds`，包含每条命令的校验、协议往返与结果处理。首次指本进程首次知识查询。13 次 `turn end` 命令合计 58.24 秒，含 10 次实际推进、两次弹窗后的原请求确认及一次移动队列阻止提交。弹窗处理、其他游戏操作、模型思考和读档时间单列于日志或未测。未在旧版本重放同一局。

| 回合 | 查询命令 | CLI 耗时（毫秒） | 返回情况 |
| ---: | --- | ---: | --- |
| 1 | `knowledge read LEADER_QIN traits` | 547.0 | 正常 |
| 1 | `knowledge read CIVILIZATION_CHINA traits` | 49.6 | 正常 |
| 2 | `knowledge search 小麦 --limit 3` | 83.7 | 正常 |
| 2 | `knowledge read TECH_POTTERY unlocks` | 48.7 | 正常 |
| 3 | `knowledge read RESOURCE_WHEAT` | 71.9 | 正常 |
| 3 | `knowledge read DISTRICT_HOLY_SITE prerequisites` | 66.5 | 正常 |
| 4 | `knowledge show TECH_ASTROLOGY --level summary` | 62.7 | 正常 |
| 4 | `knowledge read TECH_ASTROLOGY boosts` | 66.3 | 正常 |
| 5 | `knowledge search 粮仓 --limit 3` | 66.6 | 正常 |
| 5 | `knowledge read BUILDING_GRANARY prerequisites` | 47.5 | 正常 |
| 6 | `knowledge read MECHANIC_ECONOMY_HOUSING conditions` | 78.1 | 正常 |
| 6 | `knowledge read IMPROVEMENT_FARM prerequisites` | 49.3 | 未知 ID |
| 7 | `knowledge search 农场 --limit 5` | 88.2 | 仅返回梯田农场特性 |
| 8 | `knowledge read TECH_IRRIGATION boosts` | 70.4 | 正常 |
| 8 | `knowledge read TECH_MINING unlocks` | 50.2 | 正常 |
| 9 | `knowledge search 铜 --topic resources --limit 3` | 76.3 | 正常 |
| 9 | `knowledge read RESOURCE_COPPER facts` | 49.5 | 正常 |
| 10 | `knowledge read CIVIC_CODE_OF_LAWS unlocks` | 78.7 | 正常 |
| 10 | `knowledge read CIVIC_CRAFTSMANSHIP boosts` | 50.0 | 正常 |

T1 建立西安，T7 至 T8 建成两处小麦农场。T11 西安人口 3，侦察兵与法典完成。普通农场条目直接读取返回未知 ID，中文搜索只返回梯田农场特性。建造者的实机候选和改良回执分别确认了资格和结果。

T11 已另存为 `qin_knowledge_live_20261203_t11_84d70980`，文件 1,872,966 字节，SHA-256 为 `690e09cc762be993206c0545a903b05d52b88b73b32ca206aa80c72b07e0045c`。最终 pending 为空，正常结束 CLI，游戏留在 T11。

本机证据（相对于本轮目录）　逐条计时 `evidence/cli/command-timing.jsonl` · 原始会话 `evidence/events.jsonl` · 退出状态 `evidence/cli/summary.json`
