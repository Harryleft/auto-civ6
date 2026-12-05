# CLI 知识与工作区收尾

本轮从 `d24d073d9a1ce62c3ebfbef59c21fde3b6105906` 开始，范围是短帮助改造后的现役资料、验证入口和清场预览。没有操作真实游戏、重新开展盲测、发布或推送；既有实测结论仍限于各自受测版本。

以下预览与六面核对保留 `56b39e1` 提交时的状态；用户确认后的删除及首次归档阻碍见[确认清理结果](#确认清理结果)，最新终态见[占用解除与归档完成](#占用解除与归档完成)。

## 结果与影响

- [README](../../README.md) 和[会话说明](https://github.com/Harryleft/civ6-agent-harness/blob/cf90091222488eaec0eaf8246446d62005717c01/docs/cli/debug.md) 对齐具体命令帮助，避免已知命令时仍读取完整目录；[顶层说明](https://github.com/Harryleft/civ6-agent-harness/blob/cf90091222488eaec0eaf8246446d62005717c01/docs/cli/overview.md) 明确自身范围及 offline 边界。
- 将政体总开关、当前窗口、逐目标资格、拒绝原因和保留当前的 ACK 集中到[政体说明](https://github.com/Harryleft/civ6-agent-harness/blob/cf90091222488eaec0eaf8246446d62005717c01/docs/cli/government.md#政体)，原[新增领域页](https://github.com/Harryleft/civ6-agent-harness/blob/cf90091222488eaec0eaf8246446d62005717c01/docs/cli/domains.md) 改为指向该处。保留旧标题锚点，没有删除原有条件；金币充足不能替代换政窗口，原生资格不能替代 Runtime 门禁。
- [存档说明](https://github.com/Harryleft/civ6-agent-harness/blob/cf90091222488eaec0eaf8246446d62005717c01/docs/cli/turns-saves.md) 明确先保存复验结果、再恢复原现场的顺序。恢复后的实体读取、pending 和未知传输检查仍保留。
- [开发指南](https://github.com/Harryleft/civ6-agent-harness/blob/cf90091222488eaec0eaf8246446d62005717c01/docs/development.md#实机验收)、[架构](https://github.com/Harryleft/civ6-agent-harness/blob/cf90091222488eaec0eaf8246446d62005717c01/docs/architecture.md) 和项目验证配方撤下旧固定策略驱动的现役运行示例，统一使用模型在持续 CLI 会话中决策。旧脚本只改历史标识，执行行为没有改变，仍需最终处置。
- `tests/test_short_help.py` 原本没有登记到 `civ6 test debug`；现已加入 `src/civ_mcp/devtools/testing.py`，后续领域验证会覆盖这批字段与边界检查。

## 六面核对

| 事实面 | 状态 | 本轮依据与限制 |
| --- | --- | --- |
| 代码 | changed-and-verified | 仅增加 debug 测试选择；旧驱动只修改模块文档，去掉模块文档后 AST 与原版本一致。未改变策略、游戏规则或 Runtime 执行。 |
| 运行态 | verified-current | 本机 CLI 1.1.11 的 doctor 和真实 stdio offline 会话通过；149 个命名命令、33 组、96 个基础工具。原生游戏及远程发布为 out-of-scope。 |
| 项目文档 | changed-and-verified | 修复以上现役入口与条件归属，核对本轮涉及的本地链接及锚点。历史验收、盲测输入快照和原始结果保持原样。 |
| Agent 规则 | verified-current | `AGENTS.md` 是规则源，`CLAUDE.md`、`GEMINI.md` 均为有效软链；全局 Codex 规则及直接祖先已只读核对，无需复制或另写规则。 |
| 记忆 | out-of-scope | 仅只读检索与知识、报价有关的历史条目；Codex 自动生成记忆不在本轮写入范围。当前包数量以 doctor 的 1,857 条为准，历史记录不能替代当前核验。 |
| 工作区 | pending | 已完成只读清理预览；没有删除、归档或清理分支。存档、盲测原始证据和 worktree 复核现场仍保留。 |

Markdown 清单做了路径级枚举；内容审查聚焦现役入口、本轮改动及直接引用，不声称全文审查所有历史资料。嵌套独立仓库、热座补丁安装和其他项目不在本轮修改范围。

## 验证凭据

原始输出保留在 `.scratch/neat-closeout-20261031/`。该目录是本地复核现场，不随 Git 提交；摘要及凭据 SHA-256 另存验证明细（本地归档）。

| 检查 | 结果与证明范围 |
| --- | --- |
| `civ6 doctor` | PASS；知识包 valid，共 1,857 条；真实 stdio 初始化、发现工具并关闭。未调用游戏工具。 |
| `debug --offline --compact` | PASS；两种 `city list` 帮助内容一致，政体、地图与存档帮助均可按需读取；业务工具调用 0、未连接游戏、无未决，正常退出。初始化与内存检查仍存在协议通信。 |
| `civ6 test debug` | 446 passed；包含新增登记的 12 个短帮助用例，使用隔离引擎替身。 |
| `pytest -q tests/test_dev_cli.py` | 25 passed；验证 CLI 选择与错误边界。 |
| 文档、规则、存档 | 本轮相关本地链接与锚点、规则软链、旧驱动 AST、原四叶草 T1 与已确认 T100 文件摘要均单独核对；不代表重新加载或实机复验。 |

这次修正文档导航和验证登记，没有新的五智能体样本，也没有新的读取量或决策质量增益估计；沿用[短帮助复验](2026-10-31-cli-help-refinement/README.md)的版本、遗漏和小样本边界。

## 清理预览与遗留

| 候选 | 依据 | 尚待完成 |
| --- | --- | --- |
| `scripts/integration_turns.py` 与 `tests/test_integration_driver.py` | 前者包含直接 MCP 和固定科研、生产、单位处理循环，与现行模型决策规则冲突；后者是其专属离线导入测试，须成对处置。现役指南已撤下运行示例。 | 汇报后获准再移除；处置时核对需保留的 Runtime 断言及测试收集。**当前文件仍可真实加载和推进游戏，没有运行时禁用。** |
| `~/.codex/worktrees/call-audit-fixes/civ6` | `codex/call-audit-fixes` 位于 `ab02f53a`，已并入 main、独有提交 0、受跟踪文件干净。现存 3,693 个普通文件共 47,419,396 字节与主仓库镜像逐个 SHA-256 一致，未发现新漏存的普通文件。 | 汇报后获准再走应用归档工具；此前有“仍被其他任务使用”的拒绝，本轮没有重试，当前占用状态未知。512 个历史软链有原清单记录，本轮未重新逐个证明。保留分支可单独处理。 |

原始基准、42 份既有过程／QA 存档清单、盲测输入副本、失败尝试、分析 v1/v2 以及镜像凭据不列为删除候选。`.scratch/play_gold_v2.py` 经静态检查是旧 stdin/MCP 转接器，不能仅凭名字当成固定策略脚本删除；它仅保留历史来源，不是新操作入口。其他已合并分支尚未核对使用者，本轮不删除。

本轮没有 fetch 或查询远程，缓存 `origin/main` 不证明实际远程状态；本地提交不等于 push、合并或发布。知识入口已对齐，清场尚未完成。复核现场仍保留，等待用户确认后清场。

## 确认清理结果

用户在阅读上述报告后明确确认：“按报告清理旧驱动及其专属测试，并归档已合并的 worktree；保留存档和原始证据”。本次据此执行清理，不再要求重复授权。删除前基线为 `56b39e15e2af5a66d278e6c067e694842a91741b`。

- 已删除 `scripts/integration_turns.py` 和 `tests/test_integration_driver.py`，以及主检出中这两个模块的 3 个编译缓存。未另建可执行替代入口；既有盲测快照按原始证据保留，旧版源文件亦可从 Git 历史恢复。开发指南、架构及验证配方同步为已移除状态；历史验收、盲测输入和原始证据未改写。
- 专属测试验证的是已删除驱动的直接 MCP 包装、固定候选选择和异常停止，不是 Runtime 本身。无需移植固定策略断言；既有回合与生命周期测试继续验证未知结果不重发、原请求确认、加载见证及检查点约束。
- `civ6 test turns` **152 passed**，`civ6 test checkpoints` **123 passed**；全仓库 **6,674 项测试收集通过**，没有悬空导入。收集通过不代表运行全部 6,674 项；本次未操作游戏。
- 删除前后逐项核对主仓库存档及原始证据，受保护的 **47,462 个普通文件**及清单中的软链未变；原生目录 **42 份存档**摘要全部一致。worktree 镜像 **3,693 个普通文件、47,419,396 字节与 512 个软链**均重新核验，无新漏存条目。
- 已调用应用 `archive_worktree`，但返回 **`Another active task still uses this worktree.`**。归档没有完成；原 worktree、分支及保留镜像仍在。只读任务摘要未定位占用者，没有停止其他任务、强制删除目录或绕过应用保护。旧 worktree 是较早版本，不能作为当前操作入口。

当前状态：代码、现役文档与验证配方为 `changed-and-verified`；获准删除项已清理，worktree 归档仍为 `pending`，阻碍是应用报告的活动任务占用。规则同源关系未改变，记忆保持只读，实机与远程发布仍为 `out-of-scope`。不将本地清理提交表述为归档或 push 完成。

本轮验证与归档拒绝摘要见清理验证明细（本地归档）；原始输出保留在 `.scratch/neat-cleanup-20261031/`，前一阶段复核现场继续保留。归档授权已具备，后续重试的前提是占用解除。

## 占用解除与归档完成

用户随后授权查明占用任务，确认工作完成后解除占用并归档。本次从 `1ac4de8cad5acaf0a550dd415badc3b6ca47e1ee` 开始，只处理该 worktree 的关联任务与归档；未操作游戏或 push。

只读核对本机任务数据库的 `thread_attachments`，发现除当前聊天之外，还有以下 5 个历史子任务保留该 worktree 附件。它们不在普通历史列表中，登记的 cwd 也是主仓库，因而只查列表或 cwd 未能定位。数据库只用于读取，归档全部通过应用工具执行。

| 子代理标识 | 任务 ID | 归档前的完成依据 |
| --- | --- | --- |
| `/root/clarify_trade_close` | `01a18fcb-485f-79f2-aff7-1a6bed5daf98` | 最新轮 completed、已有宗教攻击 guard 只读诊断结论；notLoaded。 |
| `/root/government_facts` | `01a1907b-c3ce-7ea0-a0a7-dc4dc44c595e` | 最新轮 completed、升级目标修复已冻结并报告 167 项测试；notLoaded。 |
| `/root/report_closeout` | `01a19109-b1b1-71c1-8a5c-734c08a17878` | 最新轮 completed、报告与 42 份检查点清单已交付；notLoaded。 |
| `/root/help_entry_explore` | `01a1914d-843a-7681-8fe0-99151d53bd26` | 最新轮 completed、短帮助审查已交付；notLoaded。 |
| `/root/short_help_impl` | `01a1914e-afae-7260-9a3c-f37f91fe95b1` | 最新轮 completed、短帮助实现和离线验证已交付；notLoaded。 |

完成依据来自应用 `read_thread` 回读；表内测试数属于历史子任务的交付，不是本轮重跑。相关代码已整合；开始本轮时主仓库和旧 worktree 均无待提交改动，旧 worktree 独有提交为 0。只读诊断中尚未证实的原生语义继续保持原结论，不因归档被写成已解决。

已依次用 `set_thread_archived` 归档这 5 个已完成子任务，再调用 `archive_worktree`。首次返回 queued，随后回读确认：主聊天附件已变为 `archived_worktree`，归档 ID 为 `01a191a1-61e1-7792-a5d8-499b3afc229e`；原目录已移除，`git worktree list` 只剩主仓库。当前聊天未归档，`codex/call-audit-fixes` 分支保留，无强制移除或数据库写入。

归档后的保全检查通过：42 份原生存档摘要未变；主仓库受保护范围的 47,477 个普通文件及 512 个软链未变，其中包含前两阶段原始证据。旧 worktree 的镜像仍完整保留 3,693 个普通文件、47,419,396 字节及 512 个软链；5 个子任务历史仍可回读，最终答复 ID 与正文均保持一致。

本次请求的占用解除与归档已完成，工作区清理状态由 `pending` 更新为 `changed-and-verified`；其他分支、其他项目和此前保留的资料不在清理范围。沿用前次 275 项定向测试及测试收集结果，本轮只验证归档状态、文件保全和新增文档链接，不重复运行游戏测试。证据与摘要见归档验证明细（本地归档），原始凭据保留在 `.scratch/worktree-release-20261031/`。
