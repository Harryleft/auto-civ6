# 前台 debug 会话

[返回 CLI 索引](../cli.md)

运行 `uv run --locked civ6 debug` 后，整个前台会话只启动一个 MCP 子进程、初始化一次、使用同一个 ClientSession。启动发现工具并读取未决状态，不自动查询、启动或加载游戏。退出不调用 `kill_game`。

会话控制命令如下；它们不是独立 shell 子命令：

| 会话命令 | 行为 |
| --- | --- |
| `help [TOPIC [COMMAND]]`、`TOPIC COMMAND --help` | 按组或具体命令读取本地帮助，返回 JSON 事件；不执行目标工具。 |
| `tools [NAME]` | 列工具名，或读取一个工具的真实输入 schema。 |
| `pending` | 读取本进程的未决状态、本地 `transport_unknown` 与崩溃恢复记录。 |
| `pending --probe JOURNAL_ID` | 对指定旧购买、移动、战斗或推进执行原生只读核对。只有原请求的证据完整时才生成确认回执。 |
| `pending --ack RECEIPT_ID` | 核对回执编号、原请求顺序和已绑定的丢失写请求，保存证据后签收。回执损坏或不匹配时保留原记录。 |
| `timing export` | 将先前命令的计时汇总写入本次证据目录。 |
| `state overview`、`state units`、`state cities`、`state turn`、`state snapshot` | 概览、单位、城市、回合与结构化快照。 |
| `verify state` | 在当前会话执行自动实机只读验收。 |
| `call [--dry-run] TOOL [JSON_OBJECT]` | 同会话协议兼容入口；普通对局使用命名命令，省略 JSON 等同 {}。 |
| `quit [--abandon] [--dry-run]` | 正常退出、预览退出或显式放弃上下文。 |


`state` 是对应公开 MCP 查询的别名，`state snapshot` 返回结构化当前玩家快照。`call TOOL JSON_OBJECT` 只调用工具列表中实际存在的入口；省略参数等同 `{}`。JSON 不能有重复键、NaN 或 Infinity。CLI 按实际发现的 `inputSchema` 及共享的静态动作参数组合，在发送前校验参数；MCP 仍执行服务端校验。动作确认与门禁仍由现有 Runtime 所有者处理；CLI 不调用内部 setter 或清理未决状态。使用实体 ID 和坐标前须先查询真实状态。

变更命名命令还支持 `--execute`，与 `--dry-run` 互斥。例如，模型已根据当前事实决定移动后，可以输入 `unit move 42 22 9 --execute`：同一条命令先输出静态预演，通过后调用一次目标工具，省去两次 CLI 往返。该选项明确授权这一个动作；不选择策略、不串联其他动作、不重试。预演仍仅检查 schema 与静态参数，实际调用照常受离线、传输未知、身份、Runtime 未决请求及原生规则限制。预演事件不是完成事件，须读取随后 `tool_result`、`tool_outcome_unknown` 或 `command_blocked`；未知结果按原请求确认流程处理。

`debug --compact` 只删除与单个文本内容完全相同的 `structuredContent.result`，保留其他结构化事实和错误；原始回包照常保存。前台 `scripts/civ6_cli_relay.py serve --compact` 可透传该选项。转接器将请求 UUID 统一为小写带连字符的形式。同一请求号、调用者和命令重取原回执。转接器等到 CLI 结束整条命令才返回，签收失败也记在这条命令下。

长选项须完整拼写。放弃本轮只通过 `game restart-run BASELINE --execute` 提交。诊断入口 `call --dry-run restart_run` 可校验参数。`call ack_runtime_result` 与 `pending --ack` 共用留证和签收检查。

`pending` 调用 `get_runtime_status`，返回服务 UUID、PID、连接标记和各领域的未决事实。`pending_requests` 列出原请求的状态、已知提交事实和下一条命令。最近一份已完成的动作回执在 `last_action_confirmation`，可用 `request_id` 与原未决请求核对。状态查询本身只读。若 CLI 已找到先前丢失的确切终态，`pending` 还会保存证据并签收该回执。`connected=false` 不表示世界不存在，`has_pending=false` 只描述当前服务。

已关联日志的 `pending_requests` 会显示 `journal_id` 和持久化的 `state`。跨进程遗留的原请求列在 `crash_recovery.requests`，其中 `unknown` 表示仍缺少终态证据。`crash_recovery.status` 描述整次恢复或交付进度。

Python Runtime 非正常退出后，从新会话运行 `pending`，查看 `crash_recovery`。若为 `settled`，核对其中的终态结果、原请求和回执 ID，再执行 `pending --ack RECEIPT_ID`。若为 `pending` 且提示 `pending --probe JOURNAL_ID`，按原 ID 只读核对原生事件与可见结果。读回不足时保留未知。其他情况先读状态和存档列表，确需替换时按当前授权显式运行 `game recover SAVE_NAME`。日志位于 `~/.civ6-mcp/runtime/pending.sqlite3`。

服务 UUID／PID 标识本次 MCP 生命周期，不是世界身份或测试轮次。每次显式工具调用前也读取同一内存快照核对服务身份，不自动确认任何请求。

`--offline` 只允许发送 `get_runtime_status`、`search_knowledge`、`search_research`、`get_knowledge`，本地 `help/tools/quit` 和其他工具的 dry-run 也可使用。其他工具的实际调用在发送前拒绝，不能通过 `state` 或显式 `call` 绕过。离线检查可向会话输入知识查询和 pending，不必运行游戏。

会话异常与退出：

- Runtime 正常返回 `OUTCOME_UNKNOWN` 时，保持同一服务和原请求。先 `pending` 及只读核对，再按[恢复指南](../agent-recovery.md)通过原入口确认；CLI 不自动重发。
- 纯查询 RPC 超时或丢回应时，返回 `query_unavailable`。本次未提交游戏动作。保持原会话，运行 `pending` 复核同一 Runtime 的身份和未决状态，再决定是否继续。
- 写入回包丢失后，在原会话运行 `pending`。若原动作仍在等待确认，按提示用 `unit list` 或 `city list` 只读核对，再运行 `pending`。CLI 核对服务身份、写入请求的 `client_request_id` 和持久回执。由实体查询确认的动作还要匹配原生动作的 `request_id`。确认后，CLI 将原请求和终态回执保存到 `transport-recovered.json`，签收并清除本地 `transport_unknown`。签收时断线可在原会话再次运行 `pending`。缺少可匹配的回执时继续保留原请求。
- 若丢失的是实体查询的回包，`pending` 会核对此次查询原本可能确认的动作 ID。原动作仍未决时按提示重查实体，再运行 `pending`。找回的动作回执显示在 `recovered_confirmation`。
- 游戏侧查询超过 45 秒预算时返回 `ERR:TOOL_TIMEOUT`。本次未提交新动作。如果 `unit list` 或 `city list` 已经确认原动作，错误回包仍携带 `action_confirmation`。运行 `pending` 核对当前上下文，必要时用 `turn status` 检查回合或弹窗。
- `quit` 会新读 pending；有未决请求、传输未知或无法确认服务身份时拒绝退出，留在原会话。`quit --abandon` 是明确放弃当前进程内上下文的退出入口，仍返回 `BLOCKED`（`context_lost=true`、`exit_reason=abandoned`），不退役游戏中的原请求；传输未知导致无法确认时，这是 CLI 内的显式收尾路径。保留证据后按已授权的检查点恢复流程处理，不能开一个空会话冒充已确认。
- 交互终端 Ctrl+D 有未决时返回提示；stdin 管道已耗尽时无法继续交互，保存未决快照、返回 `BLOCKED` 后关闭自有 MCP，`data.exit_reason=eof_unresolved`。新会话可以读取已落盘的意图或回执，原进程的领域确认上下文随退出结束。
- Ctrl+C 的设计行为是不取消正在执行的 RPC，也不终止 MCP；等待请求返回后继续输入。每个 RPC 默认等待上限 300 秒，可用 `debug --timeout SECONDS` 调整。POSIX 子进程使用 SDK 的独立进程组。Windows 终端中断导致的空读会继续读取原输入流；Windows 11／Python 3.12.2／UU 真终端已验证连续两次空闲 Ctrl+C 后保持同一 PID／session ID，继续查询并显式退出，见 [Windows 11 修复复验](../acceptance/2026-10-27-windows11-cli-fixes.md)。实际 Windows 游戏 RPC 中断行为仍未验证。
- 服务 UUID／PID 变化会锁存失效并阻止后续变更。stdio 关闭时结束前台等待、保留失败证据；没有进程替换、自动恢复或重放。

`debug.jsonl` 记录命令、调用开始、原始返回、未知结果和退出原因。每条事件有递增序号，`tool_result.request` 对应 `tool_started.sequence`。完整 MCP 返回另存 `debug-response-*.json`。`runtime-status.json` 是最后一次成功读取的内存快照。`transport-unknown.json` 保留原参数，`transport-recovered.json` 保留找回的对应回执。`debug-process.json`、`debug-initialize.json`、`debug-tools.json` 保存启动与协议事实。`data.tool_calls` 仅计显式调用和状态别名。日志查询的 session 文件名不能用于核对服务 UUID。

可能改变状态或确认旧动作的请求，要先成功写入 `tool_started` 才会发送。服务端回包已到达后若证据文件写入失败，CLI 仍返回原结果，附带 `evidence_error` 或 `event_log_error`。会话摘要记录 `evidence_write_failures` 和最近一次失败。

最后的 `event=session_closed` 摘要只判断会话是否正常结束。每条 `tool_result` 的 `disposition` 给出 `status`、`submitted`、`message` 和 `next_command`。`submitted=false` 表示没有提交，`null` 表示现有证据不足。`is_error` 保留工具错误标记，`protocol_is_error` 保留原协议标记，`result` 保留原回包。收到 `blocked`、`pending` 或 `not_submitted` 时，按对应提示处理当前阻塞，再决定是否发新动作。明确放弃或异常关闭会记录 `data.context_lost=true`。

已迁移工具在 `structuredContent.outcome` 同时给出 `version`、`kind`、`status`、`code` 和 `data`；展示文本保留。状态由原所有者提供，CLI 优先读取明确错误码，旧格式由同一个兼容 Adapter 处理。`unknown` 表示结果或事实未确认，不一定是工具错误；`pending` 表示请求仍在等待。`compact` 不移除这些机器事实。回合统计只消费明确的已确认推进事实；旧日志仍支持原格式。

| 退出码 | 状态 | 含义 |
| --- | --- | --- |
| `0` | `PASS` | 本次操作成功；收集、列目录和执行测试的范围见 `data` |
| `1` | `FAIL` | 观察到验证不通过、测试失败、超时或执行异常 |
| `2` | `BLOCKED` | 参数、依赖、路径、权限或测试选择不满足条件；没有测试命中也属此类 |
| `130` | `BLOCKED` | 用户中断；检查已有证据后再决定是否重跑 |

