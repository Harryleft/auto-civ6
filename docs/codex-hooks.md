# 本地 Codex Hook

在仓库根目录运行 `uv sync --locked`，再在 Codex 的 `/hooks` 中审阅并启用[项目配置](../.codex/hooks.json)。首次启动记录工作区基线。退出时的检查结果保存在 `.scratch/codex-hooks/<session-hash>/report.json`。可在同一菜单停用。

## 质量门槛

[CI](../.github/workflows/ci.yml) 运行[边界检查](../scripts/runtime_lint.py)和离线测试。Hook 报告只覆盖本地改动检查。可通过[隔离测试](../tests/test_codex_hooks.py)复核启动、恢复与退出行为。
