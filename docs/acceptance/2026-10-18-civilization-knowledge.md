# 文明特性知识与自主决策离线验收

既有只读知识工具新增 `civilizations` 主题，按文明、领袖与能力查询；概览与外交补充可关联知识的内部 ID。策略指南围绕稳定规则、动态事实和可修正判断组织，由模型比较目标、事实、收益、成本、时间与风险后行动，再根据回读调整判断。

| 范围 | 结果 |
| --- | --- |
| 知识覆盖 | 十主题共 1,857 卡，其中文明主题 853 卡；原九主题规则文件字节不变 |
| 来源与分层 | 缓存规则和未应用安装定义分开，支持摘要、规则、证据；保留归属、继承、专属内容、替代与前置、效果条件及原始来源 |
| 适用边界 | 安装资料不证明购买或启用；SQL／缺失输入、冲突和未解关系保持可观察未知，不执行模组加载或条件求值 |
| 本方与对手身份 | 原生 `civilization_type`／`leader_type` 可选字段；仅已相遇对手读取，旧响应和缺失 API 保持未知，隐藏议程不泄漏 |
| 决策流程 | 开局理解能力，按公开身份查询对手；稳定定义按需复核，动态事实及时查询，路线／意图／窗口随证据修正；删减固定场景响应 |
| MCP | 工具总数仍为 80；内存协议验证新主题、三层、无游戏和未决查询，既有门禁不变 |

开局与判断见[获胜决策](https://github.com/Harryleft/civ6-agent-harness/blob/cf90091222488eaec0eaf8246446d62005717c01/docs/agent-strategy.md)，查询契约见[知识入口](../../civ6_knowledge/README.md#mcp-查询)，主题导览见[文明与领袖](../../civ6_knowledge/topics/civilizations.md)。策略与工具只提供决策依据，未内置文明胜利配方、自动规划、缓存、后台观测或反思门禁。

## 验证与审查

初轮全量离线 1,511 项通过（86.72 秒）。独立 Spec 审查发现特色单位的标签→单位能力→效果条件链缺漏；单独修复缓存与安装两条路径，补入原始效果、需求条件及 Inactive 授予来源，排除共享标签串入其他单位或别家能力。正式巴比伦规则／证据层均可取得萨布基比特的 +17 及轻／重骑兵条件，安装来源仍标记未应用。

最终固定实施提交 `58a10f0`：全量 **1,517 passed（86.02 秒）**，compileall、diff 和正式知识 validate 通过；源码、测试、知识与依赖指纹在测试前后一致。身份部分 389 项相关、修复部分 47 项相关及 11 次正式目录内存 MCP 样本证据分别保留。

### Standards

初审及修复复核均为 0 项发现。

### Spec

初审 1 项 P2 已修复；独立公开 CLI 复核真实资料的规则和证据后，0 项未解决问题。两轴原始报告和复核分别保留。

## main 合并与客户端重载验证

2026-10-18，改动合并到 `main`，提交 `6a106d5`；合并文件树与已通过 1,517 项离线测试的版本一致。用户完整重启客户端后，本聊天发现新版 `search_knowledge` 和 `get_knowledge`，搜索参数已包含 `civilizations`，并完成 16 次直接调用。

| 样本 | 带 `topic="civilizations"` 的搜索 | 三层读取 |
| --- | --- | --- |
| 巴比伦 | `query="巴比伦"`，返回 3 条，包含 `CIVILIZATION_BABYLON_STK` | 该文明的 `summary`、`rule`、`evidence` 均成功 |
| 汉谟拉比 | `query="汉谟拉比"`，返回 `LEADER_HAMMURABI` | 该领袖的三层均成功 |
| 吉尔伽美什 | `query="LEADER_GILGAMESH"`，返回 2 条，包含该领袖 | 该领袖的三层均成功，规则关联恩奇都奇遇能力 |
| 恩奇都奇遇 | `query="TRAIT_LEADER_ADVENTURES_ENKIDU"`，返回该能力 | 该能力的三层均成功 |

4 次搜索均使用 `limit=5`；12 次读取分别核对摘要字段、规则与来源引用、原始证据。全部回复为 `found`，对应同一 `1.0.12.54 (951533)` 快照，来源 SHA-256 为 `02bba8b29260d6ec4afbd34f738a92ae5503ddeeeea527813fc4599227916d29`。巴比伦和汉谟拉比仍标记为未应用的安装定义；吉尔伽美什及其能力来自缓存规则。静态适用边界保留，对手仅作为公开身份样本，未读取实际对局或隐藏议程。

重启前，本聊天省略主题参数的 16 次调用已通过，但参数列表仍为旧版；独立 stdio 客户端两次启动／停止、8 次调用也通过，未代替当前会话重载。此次带主题过滤的直接调用确认旧参数缓存问题已解除，两阶段结果分别保留。

重载验证前后，54 个原生存档、1 个项目基准及 1,309 个既有验收文件 SHA-256 一致；未连接游戏、执行游戏工具或 push。原始证据位于 `~/.civ6-mcp/acceptance/20261018-civilization-knowledge-client-reloaded/`：`current-tool-metadata.json` 保存工具声明，`current-calls.json` 索引 16 次调用，逐次 JSON 保存回复，`result.json` 记录校验与成果保护。重启前记录保留在同级 `20261018-civilization-knowledge-current-client/`。

## 来源与成果保护

本机版本为 `1.0.12.54 (951533)`，资料区分以下来源。

| 来源 | 文明 | 领袖 | Trait |
| --- | ---: | ---: | ---: |
| 缓存规则快照 | 59 | 73 | 249 |
| 未应用的安装定义补充 | 100 | 126 | 246 |

776 个来源文件带指纹；2 个 schema SQL 未执行，35 个引用输入在本机缺失，8 张安装卡有未解关联，均显式保留缺口。安装目录含城邦及场景定义，不证明本局参与、拥有或启用。

旧知识源码与资料的 30 个文件副本保留在 `knowledge-before/`。1,092 个既有验收文件、54 个原生存档、1 个项目基准的 SHA-256 一致；109 个旧缓存表相同，九个旧规则文件字节一致。

实施阶段只读本机缓存和安装文件，以隔离 SQLite 副本处理 WAL；没有连接真实游戏、FireTuner 或执行游戏工具，没有保存／加载／推进回合。该阶段在 `codex/civilization-knowledge` 完成，main 当时保持 `2b19881`；后续合并与客户端重载结果见上节。实机决策和原生身份 API 适用性仍未实测。

规格与工作项：[规格](https://github.com/Harryleft/civ6-agent-harness/blob/cf90091222488eaec0eaf8246446d62005717c01/docs/specs/2026-10-18-civilization-knowledge.md)、[工作项](https://github.com/Harryleft/civ6-agent-harness/blob/cf90091222488eaec0eaf8246446d62005717c01/docs/specs/2026-10-18-civilization-knowledge-tickets.md)。证据目录：`~/.civ6-mcp/acceptance/20261018-civilization-knowledge/`；旧实现与审查证据保留，修复另存，不覆盖初轮结果。

关键证据：`final-offline-verification.json`、`source-and-protection-final.json`、`data/source-report.json`、`data/mcp-formal-samples.json`、`review-fix/babylon-proof.json`、`review-{standards,spec}[-after-fix].md` 与 `merger-C*.json`。
