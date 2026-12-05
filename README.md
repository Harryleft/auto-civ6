# Civ6 Agent Harness

## 项目介绍

让 AI 自己玩《文明 6》，而且能赢神级难度。

第一座城建在哪儿？先研究什么科技？邻居突然宣战了怎么办？这些都由 AI 自己拿主意。

这个项目给 AI 提供了一个命令行工具 `civ6`。AI 用它在你的电脑上玩 Steam 版《文明 VI：风云变幻》，每回合看地图、查规则、下指令，再根据结果调整下一步。中途退出了，也能读档接着玩。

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
