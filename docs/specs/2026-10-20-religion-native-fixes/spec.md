# 宗教防御实机接口修复记录

2026-10-20 在轮次 `e8b4d6a62dca49bbb256e8264beb18f2` 的已确认检查点复验。原始记录保存在该轮的 `religion-native-validation-2026-10-20`。

## 原生观测

- Q01 native evidence: at T139, Locale.Lookup returns 乌鲁克, bytes228,185,140,233,178,129,229,133,139. Old wire string:gsub('%c',' ') replaces byte129 and yields 乌� 克.
- M01 native evidence: public move to35,22 refused STACKING_CONFLICT for builder3211267; after moving apostle3145737 to35,24, native CanStartOperation(MOVE_TO,35,22)=true and GetMoveToPathEx plots1475→1415→1355 all turns1. Builder is still35,22.

T140 public religious_attack #38 entered and returned once, actual CombatVisEnd matched the exact attacker/defender, target5570570 had exact UnitRemovedFromMap plus absence from both native lookups, actor3145737 HP100→86 and position35,22→36,23, war remainedfalse. Read-only receipt diagnostic records started=nil, combat=true, invalid=nil. This completed theological kill has no matched generic movement-start witness; its exact native omission or argument-shape cause is unproven; requiring it leaves a legitimate combat permanently pending.

T142#95 Inquisitor3276804 entered Eridu35,22; #96 proves moves2/charges3, strict CanStartOperation REMOVE_HERESY(nil,false,NO_TARGETS)=true, exact owned City131073 at35,22 and foreign religion8 stock406.8515625. GetOperationTargets returns a table with ADDITIONAL_DESCRIPTION only (key-1554772595, predicts10 followers), no PLOTS/MODIFIERS. #97 correctly zero-submits but cannot execute this legitimate action. #98 saves gold_val_20261020_t142_purge_ready (939896bytes), no pending owner.

## 修复后回读

- 2910c63；Q01真实UTF-8 locale RED→GREEN，248相关检查。T139#23原生查询正确显示乌鲁克；最终#159仍正确。双轴无剩余实质问题。
- 3bfbc4c／4b87cc7；259相关检查。规范审查可见性问题已修复，双轴复核通过；T139#30–32实际进入有建造者的埃利都，三单位同格且保存确认。
- a2be8bf；226相关检查，两轴通过。旧#38保留unknown，#43显式恢复战前检查点；T140#47／49和平战斗实际100→86／54→0并双查缺席，#50保存通过。未匹配Started的具体引擎原因未证明。
- 96aaff7／d506698；256相关检查。规格审查的未知枚举问题已修复，双轴复核通过。T142#104次数3→2、T143#133次数2→1、T144#154次数1→0及精确原生删除／双查缺席；后续动作与保存#157–158通过。

Q01/M01/C01/P01全部resolved；集成生产代码ec9824a，两轴最终无实质问题。T139查询/移动、T140和平神学战、T142普通清除、T144最后charge及后续动作/保存原生通过，原终局7项指纹不变。详细结果随原轮次独立归档。
