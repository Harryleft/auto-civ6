# 存档与历史数据

## 可复用存档

`fixtures/saves/` 保存三份受信原始基准及其身份、种子和 SHA-256 清单。新实机测试使用当前任务指定的基准，过程存档另存。详见[存档说明](saves/README.md)。

```bash
uv run python scripts/install_saves.py --dry-run
uv run python scripts/install_saves.py
```

安装脚本默认只复制缺失存档；`--force` 才覆盖游戏目录中的同名文件。场景设置见 [存档说明](saves/README.md)。

## 历史日志

旧网页演示的 5 份日记和 4 份工具日志保存在本地 `fixtures/archive/`，运行游戏无需这些文件。
