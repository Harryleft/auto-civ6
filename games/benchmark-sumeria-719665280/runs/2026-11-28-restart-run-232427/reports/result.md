# benchmark_turn_1 实机验收

2026-11-28，macOS、Steam 版《文明 VI》。两项验收均通过。使用当前工作树，Git 基线为 `edecbb81`，含未提交修改。全程使用同一正式 CLI 会话，最后正常退出 CLI，游戏保留在新轮次第 1 回合。

| 验收项 | 实测证据 |
| --- | --- |
| `game recover benchmark_turn_1 --execute` 拒绝本轮原始基准 | 实际执行一次。Runtime 返回 `not_submitted`、`UNREGISTERED_CHECKPOINT`、`submitted=false`。前后游戏 PID 均为 95704，轮次均为 `ce76c9c43e7a48a58d4e26b344939135`，没有未决请求。 |
| `game restart-run benchmark_turn_1 --execute` 完整重启并建立新轮次 | 实际执行一次。旧进程退出，现场观测到游戏进程数为零，随后新 PID 97918 启动。CLI 返回 `confirmed`、`run_restarted=true`。落盘轮次 `5edd14a39ee64c9bb69ca2bdc6cef52f` 与回执一致，回执 2111 保存了 `abandoned_run`。 |
| 读档后独立回读 | `state snapshot` 为 `ready`。苏美尔／吉尔伽美什，种子 719665280，玩家 0，第 1 回合。最后的 `pending` 没有未决请求、传输未知或待签收结果。 |

开始时游戏未运行。为检验同一轮次自己的原始基准，先启动游戏，再由主菜单加载受信原件建立测试起点。启动后第一次概览查询收到连接拒绝，随后在同一会话确认主菜单；初始读档及重开后的独立状态查询均成功。验收过程未推进回合。仓库原件与 Single 目录副本在测试前后均匹配登记的 SHA-256 `688b12eddbf1ec6bdb44da4f558d39191e96a6893a538f57ccc531beb5339ffd`。

逐文件比较 SHA-256，原保存目录 826 个文件、758 个既有检查点登记、11 个基准目录文件、4,175 个既有对局资料文件及 8,315 个本机历史验收文件均完整。活动轮次标记单独保留了操作前后的内容。

[CLI 原始事件](../evidence/cli/debug.jsonl) · [重开回执](../evidence/restart-receipt.json) · [拒绝前](../evidence/before-recover.json) · [拒绝后](../evidence/after-recover.json) · [进程退出时](../evidence/during-restart.json) · [最终进程与轮次](../evidence/after.json) · [文件核对](../evidence/preservation.json)
