# Civ6 Agent Harness

## 项目介绍

Civ6 Agent Harness 是一个让 AI Agent 在本机自主游玩 Steam 版《文明 VI：风云变幻》的运行框架。Agent 通过 `civ6` CLI 查看城市、单位、外交关系和胜利进度，查询游戏规则，逐回合制定策略并执行动作。游戏引擎负责判定动作是否合法，框架负责单次提交、结果确认和检查点恢复。

## 快速开始

把下面的指令复制到 Codex、Claude Code 或 DeepSeek Harness。

```text
请按 AGENTS.md 在本机启动 civ6-agent-harness（https://github.com/Harryleft/civ6-agent-harness）。已有对局就读取当前局面，未开局就从仓库找到并加载我选的默认存档。
---
- 盘古大陆（极小，不朽），苏美尔／吉尔伽美什，第 1 回合 · [`benchmark_turn_1`](fixtures/saves/benchmark_turn_1.Civ6Save)
- 四叶草（极小，神级），苏美尔／吉尔伽美什，第 1 回合 · [`benchmark_gold_tun_1`](fixtures/saves/benchmark_gold_tun_1.Civ6Save)
---
选择一个开始游戏。
```
## 已跑过的 AI 对局

| 序号 | 文明／领袖 | 难度 | 地图信息 | 对局记录 | 使用的 AI 模型 | 终局结果 |
| ---: | --- | --- | --- | --- | --- | --- |
| 1 | 苏美尔／吉尔伽美什 | 神级 | 四叶草，极小 | [对局记录](games/2026-10-19-gold/runs/2026-10-20-windows-full-game-01/README.md) | GPT 6.1-sol | T243 外交胜利 |
| 2 | 中国／秦始皇 | 神级 | 真实开局，12 个文明 | [对局记录](games/2026-10-22-gold-v2/README.md) | GPT 6.1-sol | T224 科技胜利 |
| 3 | 苏美尔／吉尔伽美什 | 神级 | 四叶草，极小 | [对局记录](games/2026-10-25-clover-faith/README.md) | GPT 6.1-sol | T237 征服胜利 |
| 4 | 苏美尔／吉尔伽美什 | 不朽 | 盘古大陆，极小 | [对局记录](games/benchmark-sumeria-719665280/runs/2026-10-18-t233/README.md) | GPT 6.1-sol | T233 科技胜利 |
| 5 | 苏美尔／吉尔伽美什 | 不朽 | 盘古大陆，极小 | [双宇航中心科技胜局](games/benchmark-sumeria-719665280/runs/2026-11-30-refactor-live/reports/victory.md) | GPT 6.2-sol | T222 科技胜利 |
| 6 | 中国／秦始皇 | 神级 | 泰拉，小型，六山封城开局 | [六山开局外交胜局](games/2026-11-28-qin-mountains/runs/2026-12-01-live/reports/victory.md) | GPT 6.2-sol | T367 外交胜利 |
