# 本轮检查点正向恢复实机验收

2026-11-28，macOS Steam 版《文明 VI》。验收通过。沿用上一项实机验收留下的第 1 回合，使用同一个前台 CLI 会话执行另存和完整恢复。两条变更命令均预演并各执行一次。

| 核对项 | 实测结果 |
| --- | --- |
| 新检查点 | `sumeria_t1_recover_20261128_234420`，操作前同名文件及登记均不存在。游戏报告原生保存完成，文件 416,609 字节，SHA-256 为 `183caa16b0eb778361fce937fdb55ad7b71e145c4fd99ef2de76f29b9363472c`。登记指纹与文件一致，出现在本轮可恢复清单。 |
| 完整重启与读档 | `game recover sumeria_t1_recover_20261128_234420 --execute`。旧游戏进程 97918 退出，实测游戏进程数降为零，随后新进程 16073 启动。回执 2113 为 `confirmed`，目标为该检查点，`checkpoint_verified=true`。 |
| 轮次与存档 | 保存前、恢复前、原进程退出时、恢复后，持久轮次标记一致，ID 始终为 `5edd14a39ee64c9bb69ca2bdc6cef52f`。恢复后检查点文件指纹和登记也均相同。 |
| 游戏状态 | 独立快照为 `ready`，苏美尔／吉尔伽美什，种子 719665280，玩家 0，第 1 回合。恢复前后单位和城市快照一致。无未决请求或待签收回执。CLI 正常退出，游戏保留在恢复后的现场。 |
| 既有文件 | 测试前已有的 826 个保存目录文件、759 个检查点目录文件（含轮次标记）、11 个基准目录文件、5035 个对局资料文件和 8315 个历史验收文件，逐文件 SHA-256 比对通过。 |

[CLI 原始记录](../evidence/positive-recover-234420/cli/debug.jsonl) · [恢复回执](../evidence/positive-recover-234420/recovery-receipt.json) · [恢复前](../evidence/positive-recover-234420/before-recover.json) · [进程退出时](../evidence/positive-recover-234420/during-recover.json) · [恢复后](../evidence/positive-recover-234420/after-recover.json) · [文件比对](../evidence/positive-recover-234420/preservation.json)
