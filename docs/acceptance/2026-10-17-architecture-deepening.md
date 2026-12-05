# 四项架构深化离线验收

规格：[四项架构深化](https://github.com/Harryleft/civ6-agent-harness/blob/cf90091222488eaec0eaf8246446d62005717c01/docs/specs/2026-10-17-architecture-deepening.md)；[工作项](https://github.com/Harryleft/civ6-agent-harness/blob/cf90091222488eaec0eaf8246446d62005717c01/docs/specs/2026-10-17-architecture-deepening-tickets.md)。固定基点 `ce1e843`，集成分支 `codex/architecture-deepening`。本次只做离线验证，没有连接游戏、加载或覆盖存档、推进回合及 push；main 保持原基点。

| 工作项 | 最终职责 | 实现／合入 |
| --- | --- | --- |
| A1 动作提交与确认 | ActionLifecycle 唯一持有 pending，共用提交、回应解释、明确拒绝、未知保留和确认；各动作保留独立 native witness | 4c5004d／d5beea2 |
| A2 存档替换 | GameState 拥有菜单与冷恢复、完整加载确认和连续门禁；MCP 仅委派；原生转换及进程使用明确结果事实 | 2aa4272／1ca84ad |
| A3 议会事实解释 | 查询、打开、票单共用阶段和提案资格；CHOICES 为可投，EMPTY 为没有可投选择，UNKNOWN 为资格未核实 | 1d6238e／25884a4 |
| A4 回合推进 | TurnProgress 独占请求、起始回合和原始差分快照；通过明确协作读取事实和生成报告 | 9603149／0dd6331 |
| A5 门禁收口 | MCP 读取 replacement_pending、save_pending、turn_pending 公共事实；工具许可分类仍在调度端 | e454d2c／51c8f1f |

## 行为验证

- 动作：并发相同意图只提交一次；迟到或丢失回应仍返回原动作确认，不清除后续动作。Lua 5.1 实际执行移动 listener 注册、来源过滤、触发及清理，替换对应源码形状断言。
- 存档：真实 GameState 的直接加载与 MCP 加载共用完整确认；身份／回合／新快照／文件／run 绑定、瞬断、取消、预算和门禁连续性继续覆盖。删除无人调用且未完整验证的旧索引加载路径，索引统一使用确认过的命名加载流程。
- 议会：Lua 5.1 实际执行查询、阶段、打开和票单；覆盖全部禁投、双向禁投、单向限制仍可投、未知数据、阶段变化、身份变化、旧决议与丢回应不重放。查询不产生打开、投票、提交或继续。
- 推进：真实 GameState/FakeConn 复现并修复普通概览覆盖差分基线；陈旧或未来快照不用于错误报告，报告读取失败不重发。外交／议会／灾害暂停后继续确认原请求，保持 180 秒预算和未决门禁。
- 调度：只有公共事实的 adapter 也能阻止依赖写入，同时允许查询与显式恢复；没有新增工具名下沉或通用执行框架。

## 离线门槛

本轮正式验证：`uv sync --locked` 通过；`uv run --locked pytest -q` 为 **933 passed in 14.61s**；`compileall` 与完整改动的 `git diff --check` 通过。代码验证 tip 为 `c564f38`；之后仅关闭 tracker 和更新文档。

结构检查：MCP 调度不再读取三个私有 pending 标记；回合推进不再访问 GameState 私有字段。GameState 的兼容私有属性代理同一状态，不建立副本。这些检查用于核对职责归属，行为保证以测试结果为准。

## 独立审查

### Standards

首轮与增量复核均为 **No material issues found**。首轮独立补跑 505 项相关测试，增量边界测试 5 项通过。

### Spec

首轮发现两项 P2：原生加载调用异常误标为未提交，身份刷新丢弃未决推进。两项均在 `fa04fa0` 修复并合入 `c564f38`，增量独立复核为 **No material issues found**，另跑 644 项相关测试通过。

加载调用已进入时，异常只能得到 unknown，不能释放门禁或重发。普通身份刷新只清观察缓存，TurnProgress 保留原请求并锁存来源失效；新对局的较高回合、就绪或终局不能确认旧请求，显式受保护替换才可退役。

初审范围 `ce1e843 → 51c8f1f`，修复复核范围 `51c8f1f → c564f38`。最终剩余：Standards 0 项；Spec 0 项。原始发现和增量复核各自保留，未将两轴合并排名。

## 文件保护与交付

已核对 345 个既有存档／验收／检查点相关文件，全部哈希不变。原始基准、现有存档与第 100 回合实机验收结果均保留；本次没有新的实机验收结论。

证据目录：`~/.civ6-mcp/acceptance/20261017-architecture-deepening/`，包含各 ticket 红绿记录、不可变审查 patch／scope、全量测试日志和文件指纹清单。实施工作树在全部合入、审查修复及验证结束后已清理；保留集成分支，暂不合并 main，不 push。
