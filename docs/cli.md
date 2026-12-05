# Civ6 CLI

首次使用请看[安装与连接](installation.md)。在仓库根目录运行以下命令可查看当前版本的命令和参数。

```sh
uv run --locked civ6 --help
uv run --locked civ6 debug --help --json
```

要离线熟悉会话，运行 `uv run --locked civ6 debug --offline`，然后逐行输入以下命令。

```text
help
help city
city list --help
quit
```

实机操作在同一个 `civ6 debug` 会话中完成。写入后若没有收到结果，保留原会话，输入 `pending` 核对原请求。有 `next_command` 时按其提示继续。重开会话不会确认上一次写入。
