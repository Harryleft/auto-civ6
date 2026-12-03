# 秦始皇第 210 至 220 回合知识卡实测

第 220 回合重放本轮全部 30 条不同查询，30 条全部命中。首次 614.9 毫秒。随后 29 次的中位数为 61.9 毫秒，P95 为 72.4 毫秒，范围为 58.4 至 132.5 毫秒。

## 数据和查询改动

知识卡从 1,952 张增加到 2,921 张。原有 ID 全部保留。新增 796 张游戏数据库实体卡、173 张安装包条件条目。采集时核对了旧游戏数据库表、旧翻译和旧安装包记录。安装包目录来自本机现有 Steam 构建，具体对局中的启用情况需另查。新增游戏实体中有 91 个在快照中缺少可用中文名，查询时用原生 ID，主要是内部单位能力。

- 总督、晋升、着力点、伟人、巨作、单位操作、外交状态、政策槽和时代等对象可以用游戏名称或原生 ID 搜索。短名称完全匹配优先。地块改良卡补入建造单位、地形和资源要求。
- 第 217 回合临时议会的“城邦紧急状况”最初查无结果。补入 14 个议题、15 个紧急状况及竞赛和 2 个提案限制后，相同命令在原会话返回三条同名记录。按议题原生 ID 读取关联字段，可确认本次对应 EMERGENCY_CAPTURE_CITY_STATE。
- 两条额外失败查询均在最后的重放中通过。“科研同盟”现在返回与游戏用名“研究同盟”和英文 Research Alliance 相同的卡。读取 relations 直接返回议题关联的紧急规则和提案类别。

## 十回合实机与测速

历史秦始皇存档，种子 1501391872，运行标识 `cda12c7c3a3946739d559bb44b3699bd`。延续上一轮第 210 回合检查点。10 次回合推进均有原生确认回执。第 220 回合另存后，重新打开 CLI，重放所有不同查询。重放前后均读到第 220 回合。

第一次实测发现，查询器代码更新后未匹配已审核版本的指纹，每次查询都要重启查询子进程。更新指纹后，相同 6 条命令的正文逐字节一致。6 次查询的中位耗时从 841.0 毫秒降到 57.9 毫秒。计时来自 CLI 单调时钟，包含本地校验和通信。部分测量与离线回归同时运行，模型推理和游戏等待时间另计。

| 第 220 回合查询 | 毫秒 |
| --- | ---: |
| `knowledge search 梁 --limit 1` | 614.9 |
| `knowledge read GOVERNOR_PROMOTION_REINFORCED_INFRASTRUCTURE related_records` | 72.4 |
| `knowledge search 克拉拉·舒曼 --limit 1` | 132.5 |
| `knowledge search 漫天繁星 --limit 1` | 64.1 |
| `knowledge read COMMEMORATION_AERONAUTICAL localized_fields` | 60.4 |
| `knowledge read GOVERNOR_THE_BUILDER related_records` | 60.2 |
| `knowledge read ALLIANCE_CULTURAL facts` | 58.4 |
| `knowledge search COUNTERSPY --limit 3` | 62.0 |
| `knowledge read GREAT_PERSON_INDIVIDUAL_CLARA_SCHUMANN related_records` | 60.7 |
| `knowledge search 查尔斯·柯里亚 --limit 1` | 71.4 |
| `knowledge read GREAT_PERSON_INDIVIDUAL_CHARLES_CORREA localized_fields` | 63.6 |
| `knowledge read GREAT_PERSON_INDIVIDUAL_CHARLES_CORREA related_records` | 60.0 |
| `knowledge read GREATWORK_SCHUMANN_1 related_records` | 61.3 |
| `knowledge read DIPLO_STATE_ALLIED facts` | 61.9 |
| `knowledge read SLOT_WILDCARD facts` | 60.7 |
| `knowledge read ERA_INFORMATION facts` | 60.0 |
| `knowledge read GREAT_PERSON_CLASS_ENGINEER facts` | 62.9 |
| `knowledge search 商人 --limit 1` | 64.8 |
| `knowledge read UNITOPERATION_SPY_COUNTERSPY facts` | 64.6 |
| `knowledge read HAPPINESS_HAPPY facts` | 60.7 |
| `knowledge read IMPROVEMENT_FARM related_records` | 61.0 |
| `knowledge search 城邦紧急状况 --limit 3` | 62.6 |
| `knowledge read WC_EMERGENCY_CITY_STATE facts` | 61.4 |
| `knowledge read EMERGENCY_CAPTURE_CITY_STATE related_records` | 63.9 |
| `knowledge search 科研同盟 --limit 3` | 64.4 |
| `knowledge search "Research Alliance" --limit 3` | 64.3 |
| `knowledge search 研究同盟 --limit 3` | 64.5 |
| `knowledge read WC_EMERGENCY_CITY_STATE relations` | 59.6 |
| `knowledge read WC_EMERGENCY_CITY_STATE` | 60.6 |
| `knowledge show WC_EMERGENCY_CITY_STATE --level brief` | 61.0 |

## 离线回归与证据

此前实机出现的 40 个不同原生 ID 在最终知识包中全部命中。逐行回归检查已收录的本地化实体，验证每张卡的原始数据行。知识包重建与正式 CLI、内部 MCP 一致性检查通过。独立临时用户目录的全量测试通过 3258 项，跳过 4 项。

起点 `qin_kb_late_20261203_t210_end` 的 SHA-256 为 `64705c98e766ce46b5363502cd4529ec480ee08fc5747d51ba0411f5d27a74bc`。终点 `qin_kb_coverage_20261203_t220_end` 的 SHA-256 为 `b0b3b402408cf93fab827d513891b99c856cf970b3f2ab046b69e32e01c64faf`。均已与本机存档文件回读比对。

本机证据（相对于本轮目录）　回合事件 `evidence/verified-events.jsonl` · 最终重放原始回执 `evidence/t220-replay.jsonl` · 最终重放逐条计时 `evidence/t220-replay/command-timing.jsonl` · 40 个历史 ID 回执 `evidence/final-historical-replay.jsonl` · 正式知识包验证 `evidence/verify-knowledge.json` · 全量测试 `evidence/offline-tests.log`
