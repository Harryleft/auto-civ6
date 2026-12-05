# 获胜策略离线验收

已完成 Agent 决策指南、胜利事实修正与确认后预警。用户最新要求「先不进入下一轮测试」，因此本轮仅做离线实施及审查，未连接游戏、未加载 `benchmark_turn_1`，未开展获胜实测。S4 保持 deferred-by-user。

## 交付

| 范围 | 改动 |
| --- | --- |
| 扩张 | [获胜决策](https://github.com/Harryleft/civ6-agent-harness/blob/cf90091222488eaec0eaf8246446d62005717c01/docs/agent-strategy.md)要求开局即比较选址、护卫、人口、生产／购买和收益期限；阶段城数按本局条件调整 |
| 胜利路线 | 主路线、备选、下一瓶颈、扩张动作、领先者风险与下一行动保留为紧凑当前计划；科研、市政、生产和议会围绕完成窗口取舍 |
| 入口 | AGENTS、游戏操作与文档导航链接同一策略指南；规则继续按需查独立知识目录 |
| 原生事实 | 太空项目与 PrereqTech 依据本机定义；原生项目完成计数、实际队列和即时 CanProduce 分开；正成本与胜利积分不再推断可建／完成 |
| 预警 | 确认增长后一次纯读，宇航中心在零太空进度时也可触发关注；保留小数需求与可用的原生速度、文化及外交门槛；风险不是终局判定 |
| 未知边界 | HasMet 未核实不展示身份；空间区域只接受布尔完成状态；宗教 ID 验证有限整数、合法 sentinel 和活动定义；部分已知风险保留，未知不视为安全 |
| 失败隔离 | 预警超时、挂起、Lua 异常、截断或错时点只降级报告，不撤销已确认回合、不重发推进；未决、暂停及原生终局不启动新预警 |

模型继续负责选择动作；未增加 Runtime 自动规划、后台任务、强制日记或新的游戏控制通道，固定阻塞测试驱动保持不变。策略效果留待原生对局验证。

## 验证与审查

- 全量离线 `1,448 passed in 32.67s`；相关 `136 passed in 0.37s`；编译与 `git diff --check` 通过。
- 初审 Standards 1 项 P2、Spec 2 项 P2，宇航中心问题重叠。单一 S5 实施任务修复相遇状态、区域完成状态及宗教 ID；原始报告保留，复核 Standards／Spec 均 0 项遗留与新增发现。
- Spec 独立复跑 132 项相关测试，Standards 独立复跑 35 项真实 Lua 未知情报回归，均通过。文档最初 72 个链接／锚点与 11 个工具名检查通过；收尾 7 份文档共 79 个链接／锚点通过。
- 各实施任务使用独立 worktree，独立 merger 核对已测完整树与源码／测试／依赖指纹后合入。最终代码集成 `a9c23cd` 与已测提交 `97d5cc3` 完整树一致：`08366c96ff4df3ccbf741f1800c6a2aaf1218a09`。收尾仅改验收、导航及 tracker；实施工作树已清理，分支保留。

S2 `42f21ff` → `9867da9`；S1 `8308a5e` → `bb40f7e`；S5 `97d5cc3` → `a9c23cd`。沿用 `codex/architecture-deepening`，不合入 main、不 push。

## 数据保护与后续

开工前记录 882 个既有验收文件、54 个原生存档，并复制全部 54 档。离线结束核对原件与副本 SHA-256 全部一致；原始 `benchmark_turn_1` 仍为 `688b12eddbf1ec6bdb44da4f558d39191e96a6893a538f57ccc531beb5339ffd`。上一局第 244 回合终局存档和截图保留，本轮没有新游戏结果存档。

用户后续要求继续时，再从原始地图建立新轮次，以原生胜利验证扩张、路线与预警响应；普通恢复优先菜单，故障恢复和检查点边界按既有指南执行。本轮不自动开始该步骤。

证据目录 `~/.civ6-mcp/acceptance/20261018-win-strategy/`：`preflight.json`、`entrypoints-research.md`、`sumeria-opening-reference.md`、`strategy-docs/`、`strategy-facts-fix/`、`review-fix/`、初审及复核 `review-*.md`、`preservation-offline.json`。规格与依赖见[规格](https://github.com/Harryleft/civ6-agent-harness/blob/cf90091222488eaec0eaf8246446d62005717c01/docs/specs/2026-10-18-win-strategy.md)和[工作项](https://github.com/Harryleft/civ6-agent-harness/blob/cf90091222488eaec0eaf8246446d62005717c01/docs/specs/2026-10-18-win-strategy-tickets.md)。
