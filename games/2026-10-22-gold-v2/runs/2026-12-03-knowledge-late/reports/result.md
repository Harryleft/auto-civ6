# 中国神级后期知识库实机验证

2026-12-03。在秦始皇历史科技胜局的第 200 回合开始，连续确认到第 210 回合。起点有 8 城、106 人口、41 个单位、2 座太空港，系外远征进度每回合 +1。历史来源 `goldv2_20261024_t200_spaceflight_review`，游戏种子 1501391872，SHA-256 `a675500bdc7a44b147c5c0177d906050d8b600c032b584879e1f10fdd97aa184`。历史轮次 `59959272c74c4dd38458358dd347042a`，本次独立轮次 `cda12c7c3a3946739d559bb44b3699bd`。

共 22 次知识查询，21 次命中，1 次零命中。首次加载 588.0 毫秒，中途补卡后首次重载 635.5 毫秒。其余 19 次命中的中位数 57.0 毫秒，范围 48.8–89.7 毫秒。所有查询累计 2.415 秒。

计时采用在线 CLI 单调时钟 cli_seconds，含命令校验、协议及回包处理。推进命令合计 181.53 秒，含回合待办阻止提交和原请求确认。测量未含模型推理。早期和后期采用不同问题，分别报告各自的样本。

| CLI 计时归属回合 | 知识命令 | 毫秒 | 查询结果 |
| ---: | --- | ---: | --- |
| 200 | `knowledge search 农场 --limit 5` | 588.0 | found |
| 200 | `knowledge read IMPROVEMENT_FARM related_records` | 52.3 | found |
| 200 | `knowledge read PROJECT_TERRESTRIAL_LASER prerequisites` | 49.9 | found |
| 201 | `knowledge read TECH_PREDICTIVE_SYSTEMS unlocks` | 72.6 | found |
| 201 | `knowledge read PROJECT_ENHANCE_DISTRICT_CAMPUS related_records` | 48.8 | found |
| 202 | `knowledge search 太阳能 --limit 5` | 89.7 | found |
| 202 | `knowledge read IMPROVEMENT_SOLAR_FARM prerequisites` | 50.6 | found |
| 202 | `knowledge search 着力点 --limit 5` | 50.9 | not_found |
| 203 | `knowledge read CIVIC_SOCIAL_MEDIA unlocks` | 63.0 | found |
| 203 | `knowledge search 着力点 --limit 5` | 635.5 | found |
| 203 | `knowledge read MECHANIC_ECONOMY_ERA_DEDICATION current_facts_needed` | 53.4 | found |
| 204 | `knowledge read IMPROVEMENT_OFFSHORE_WIND_FARM prerequisites` | 57.0 | found |
| 205 | `knowledge read IMPROVEMENT_OFFSHORE_OIL_RIG prerequisites` | 59.5 | found |
| 205 | `knowledge read ROUTE_RAILROAD facts` | 53.8 | found |
| 206 | `knowledge read PROJECT_CONVERT_REACTOR_TO_OIL related_records` | 64.7 | found |
| 206 | `knowledge read BUILDING_COAL_POWER_PLANT related_records` | 70.2 | found |
| 207 | `knowledge read GOVERNMENT_SYNTHETIC_TECHNOCRACY related_records` | 67.8 | found |
| 207 | `knowledge read CIVIC_SYNTHETIC_TECHNOCRACY prerequisites` | 53.2 | found |
| 208 | `knowledge read IMPROVEMENT_SEASTEAD facts` | 72.2 | found |
| 208 | `knowledge read TECH_CYBERNETICS prerequisites` | 51.0 | found |
| 209 | `knowledge read PROJECT_LAUNCH_EXOPLANET_EXPEDITION prerequisites` | 60.2 | found |
| 209 | `knowledge read PROJECT_ORBITAL_LASER related_records` | 50.8 | found |

部分命令在新回合开始、上一回合请求仍待确认时执行，表中归属沿用 CLI 计时记录。

农场搜索已首位命中普通农场，陆地激光站返回离岸任务科技及太空港前置。新增 42 张改良、34 张项目、13 张政体、5 张道路规则卡。全部 94 张卡的主记录与原快照逐行相等。T202 着力点换代时中文搜索零命中，经原生候选选择“漫天繁星”。新增时代得分与着力点说明卡后，同会话复查命中并指向实际候选。修订后知识库共 1,952 张。

测试中处理了太空研发、供电、科研项目、伟人及作品、间谍、防灾总督晋升、外交和城邦使者。选择具体资格时查本局原生候选。

起点另存为 `qin_kb_late_20261203_t200_start`，SHA-256 `f75278eebb58d98ecd78744a6019de158acfdf5747f540d75c4326f22fcc76bb`。结果另存为 `qin_kb_late_20261203_t210_end`，SHA-256 `64705c98e766ce46b5363502cd4529ec480ee08fc5747d51ba0411f5d27a74bc`。两份文件和原历史文件均回读核验。

本机证据（相对于本轮目录）　逐条计时 `evidence/cli/command-timing.jsonl` · 会话原文 `evidence/events.jsonl` · 运行摘要 `evidence/cli/summary.json`
