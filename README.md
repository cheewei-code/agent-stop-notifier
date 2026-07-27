# Agent Stop Notifier

[English](#english) · [简体中文](#简体中文)

## English

Agent Stop Notifier is a small, user-level macOS utility. It sends a Telegram reminder after the Claude Code main agent stops responding or after Codex CLI invokes its user-level `notify` command.

It sends only one of these fixed messages:

- `Claude Code has stopped. Please check your computer.`
- `Codex has stopped. Please check your computer.`
- Manual test: `The test program has stopped. Please check your computer.`

It never sends prompts, task names, repository or branch names, code, results, error details, or Codex event JSON. It has no background daemon, web service, database, or third-party Python dependency.

### Requirements

- macOS
- Python 3.11 or newer
- A Telegram Bot token and destination chat ID

Create a Bot with Telegram's `@BotFather`. Never paste the token into an AI conversation, put it in shell history or a repository, or pass it as a normal command-line argument.

### Install

Run from this repository:

```bash
python3 install.py
```

The installer:

- copies standalone executables to `~/.local/bin/`;
- creates `~/.config/agent-stop-notifier/` with mode `700`;
- preserves an existing credential file and restricts it to mode `600`;
- safely merges a Claude Code `Stop` hook plus activity-cancellation hooks;
- adds a user-level Codex `notify` setting only when there is no conflict;
- adds a Codex `UserPromptSubmit` hook that cancels an alert when the same thread continues;
- can explicitly preserve and wrap an existing Codex notifier;
- creates timestamped backups before changing existing Claude or Codex configuration.

Repeated installation is idempotent. Invalid or unsupported Claude JSON is left unchanged. A different existing Codex `notify` is reported as `CONFLICT` and is never silently replaced.

### Find your Telegram chat ID safely

1. Open the Bot you created through `@BotFather`.
2. Select **Start**, then send any message to the Bot from the Telegram account that should receive notifications.
3. Run the command below in an interactive terminal. The token is collected using hidden input, so it does not enter command arguments or shell history. The script prints only chat IDs and chat types; it does not print message contents.

```bash
python3 <<'PY'
import getpass
import json
import urllib.request

token = getpass.getpass("Telegram Bot token: ").strip()
url = f"https://api.telegram.org/bot{token}/getUpdates?limit=100"
with urllib.request.urlopen(url, timeout=10) as response:
    updates = json.load(response)

chats = {}
for update in updates.get("result", []):
    for key in ("message", "edited_message", "channel_post", "edited_channel_post"):
        event = update.get(key)
        if isinstance(event, dict) and isinstance(event.get("chat"), dict):
            chat = event["chat"]
            if "id" in chat:
                chats[str(chat["id"])] = str(chat.get("type", "unknown"))

if not chats:
    print("No chat ID found. Select Start and send a message to the Bot first.")
else:
    for chat_id, chat_type in chats.items():
        print(f"chat_id={chat_id} type={chat_type}")
PY
```

A direct conversation normally has `type=private`; use its numeric `chat_id`. Do not use the Bot's own ID or username. Group and channel IDs are commonly negative numbers. Treat the chat ID as private configuration and do not paste it into AI conversations or commit it to Git.

If several candidates appear, use the type and the destination you just messaged to identify the correct one. Do not guess.

### Store credentials safely

Use the installed interactive configuration helper:

```bash
"$HOME/.local/bin/agent-stop-notifier-configure"
```

The Bot token and chat ID are collected through hidden terminal input. They do not enter CLI arguments, shell history, terminal output, or logs. Non-interactive stdin is rejected.

The helper atomically writes `~/.config/agent-stop-notifier/config.json`, sets the directory to mode `700` and the file to mode `600`, and rejects symbolic-link targets. It does not replace an existing configuration unless you explicitly confirm; an update keeps a timestamped backup with mode `600`.

You may instead copy the example manually:

```bash
mkdir -p "$HOME/.config/agent-stop-notifier"
cp config.example.json "$HOME/.config/agent-stop-notifier/config.json"
chmod 700 "$HOME/.config/agent-stop-notifier"
chmod 600 "$HOME/.config/agent-stop-notifier/config.json"
```

Edit only the private file and replace both placeholders:

```json
{
  "bot_token": "...",
  "chat_id": "..."
}
```

Never copy the real configuration back into the repository.

### Manual test

Normal mode matches hook behavior and returns `0` even if notification delivery fails:

```bash
"$HOME/.local/bin/agent-stop-notifier" test
```

Strict test mode returns a nonzero exit code on delivery failure:

```bash
"$HOME/.local/bin/agent-stop-notifier" test --strict
```

Failure logs are stored at `~/.config/agent-stop-notifier/notify.log`. Logs contain only controlled error categories, never tokens, chat IDs, task content, or event JSON.

### Claude Code completion hooks

The installer preserves existing settings and hooks in `~/.claude/settings.json`, removes this tool's invalid legacy `Notification: agent_completed` registration, then adds two absolute-path commands:

- `Stop` runs `~/.local/bin/agent-stop-notifier claude-stop` when the main agent finishes responding.
- `UserPromptSubmit`, `PreToolUse`, `SubagentStart`, and `PostToolBatch` run `~/.local/bin/agent-stop-notifier claude-cancel` when work continues.

The completion alert uses a 30-second quiet window per Claude session. A new prompt, tool call, subagent start, or completed tool batch in the same session cancels the pending alert, covering both manual prompts and automatic continuation. Hook input is used only to derive a one-way session filename hash; prompts, tool data, and assistant messages are never stored, logged, or sent to Telegram.

Use a new, independent Claude Code session and complete a task for end-to-end verification. A valid configuration file alone does not prove that the hook fired.

### Codex notify

When no existing top-level `notify` conflicts, the installer adds this to `~/.codex/config.toml`:

```toml
notify = ["/Users/YOU/.local/bin/agent-stop-notifier", "codex"]
```

Codex appends event JSON for its currently supported `agent-turn-complete` event. That event marks one turn, not a later whole-process shutdown. To avoid an early Telegram alert while Codex immediately continues, the notifier uses a 10-second quiet window per Codex thread. The installer also adds a `UserPromptSubmit` hook to `~/.codex/hooks.json`; a new turn in the same thread cancels the pending alert, while a newer completion event replaces it and restarts the window.

Only a random token is stored in a mode-`600` pending-state file. The thread ID is used only to derive a one-way filename hash; prompts, results, repository data, and event JSON are never written to disk, logged, or sent to Telegram. Use a new Codex CLI session for end-to-end verification. Codex Desktop, CLI, and IDE extensions are not guaranteed to invoke `notify` in the same way.

If Codex already has a different `notify`, the normal installer reports `CONFLICT` and leaves it unchanged. To explicitly preserve that notifier and also enable Telegram, run:

```bash
python3 install.py --merge-codex-notify
```

This stores the previous argv array in the private, mode-`600` file `~/.config/agent-stop-notifier/codex-previous-notify.json` and points Codex to `~/.local/bin/agent-stop-notifier-codex-dispatcher`. On each event, the dispatcher:

1. passes the original Codex event arguments unchanged to the previous notifier;
2. passes the event privately to the Telegram notifier only to apply the same per-thread quiet window;
3. suppresses notifier failures so they do not mark the Codex turn as failed.

The merge supports a safely identifiable single-line top-level `notify`. Ambiguous or unsupported TOML formatting is left unchanged.

#### Activate and verify Codex notifications

Codex reads `~/.codex/config.toml` when a process starts. After installing or changing `notify`:

1. close any Codex CLI process that was already running;
2. open a new terminal;
3. start a new Codex CLI process:

```bash
codex
```

4. run `/hooks`, review the new user-level `UserPromptSubmit` hook, and trust its exact command;
5. submit a minimal prompt such as:

```text
Reply only with "Done".
```

About 10 seconds after the latest completion event from that thread, Telegram should receive:

```text
Codex has stopped. Please check your computer.
```

Opening only a new chat inside an already-running process may not reload the configuration. Restart the process or application instead.

If no message arrives, first test the Telegram path directly:

```bash
"$HOME/.local/bin/agent-stop-notifier" codex --strict
```

- If this direct test fails, inspect the safe error categories in `~/.config/agent-stop-notifier/notify.log`.
- If the direct test succeeds but automatic notification does not, the Codex process did not load or emit the external `notify` event. Restart it and test Codex CLI before diagnosing another surface.

**Verified scope:** Telegram delivery and Codex CLI `agent-turn-complete` have been tested end to end successfully in a newly opened terminal. Codex Desktop and IDE extensions remain separate surfaces and are not claimed as verified; they may reload or trigger external `notify` differently.

### Optional Automator test

Automator is not a runtime dependency. For a manual test Application, add a “Run Shell Script” action containing:

```bash
"$HOME/.local/bin/agent-stop-notifier" test
```

Production Claude and Codex integrations call the notifier directly and do not use Automator.

### Uninstall

Remove this tool's `claude-stop` entry from `hooks.Stop` and its `claude-cancel` entries from `hooks.UserPromptSubmit`, `hooks.PreToolUse`, `hooks.SubagentStart`, and `hooks.PostToolBatch` in `~/.claude/settings.json`. Remove this tool's `codex-cancel` entry from `hooks.UserPromptSubmit` in `~/.codex/hooks.json`. For a direct Codex installation, remove this tool's top-level `notify`. For a dispatcher installation, restore the previous notify from the timestamped Codex backup or the private `codex-previous-notify.json` before removing the dispatcher; do not simply delete it and lose the previous behavior. Confirm that the resulting JSON and TOML still parse, then remove the executables:

```bash
rm "$HOME/.local/bin/agent-stop-notifier"
rm "$HOME/.local/bin/agent-stop-notifier-configure"
rm "$HOME/.local/bin/agent-stop-notifier-codex-dispatcher"
```

If no longer needed, manually remove `~/.config/agent-stop-notifier/` after confirming the path. Timestamped Claude and Codex backups are not removed automatically.

### Security boundaries and known limitations

Telegram requests have a finite timeout. Delivery failures do not mark the original Claude Code or Codex task as failed. Strict mode is for manual tests only and is not used by production hooks.

This utility cannot cover every stopping condition. A notification may be absent after power loss, force-kill, an agent crash that prevents hook execution, a user interrupt (which does not fire Claude's `Stop` hook), or a network outage. Claude `Stop` and Codex `agent-turn-complete` are turn-level events; neither is guaranteed to match every user's definition of one large task phase. A received Telegram message proves only the notifier-to-Telegram path; it does not by itself prove that a Claude hook or Codex notify fired end to end.

---

## 简体中文

Agent Stop Notifier 是一个 macOS 用户级小工具。Claude Code 主代理停止响应后，或 Codex CLI 调用用户级 `notify` 时，它会通过 Telegram 提醒你回到电脑查看。

它只发送以下固定消息之一：

- `Claude Code has stopped. Please check your computer.`
- `Codex has stopped. Please check your computer.`
- 手动测试：`The test program has stopped. Please check your computer.`

它不会发送 prompt、任务名称、repository、branch、代码、执行结果、错误原因或 Codex event JSON。工具没有后台 daemon、Web 服务、数据库或第三方 Python dependency。

### 前提

- macOS
- Python 3.11 或更新版本
- Telegram Bot token 和目标 chat ID

使用 Telegram 的 `@BotFather` 创建 Bot 并取得 token。不要把 token 粘贴给 AI、写进 shell history、放进 repository，或作为普通 CLI 参数传入。

### 安装

在 repository 中运行：

```bash
python3 install.py
```

安装程序会：

- 把独立可执行程序复制到 `~/.local/bin/`；
- 创建权限为 `700` 的 `~/.config/agent-stop-notifier/`；
- 保留已有 credential 文件，并将其权限收紧为 `600`；
- 安全合并 Claude Code `Stop` Hook 与活动取消 Hook；
- 仅在没有冲突时添加 Codex 用户级 `notify`；
- 添加 Codex `UserPromptSubmit` Hook，在同一 thread 继续时取消待发送提醒；
- 可在明确要求时保留并包装已有 Codex notifier；
- 修改已有 Claude/Codex 配置前创建 timestamp backup。

重复安装是幂等的。无效或不支持的 Claude JSON 会保持不变。若 Codex 已有不同的 `notify`，安装程序会报告 `CONFLICT`，不会静默覆盖。

### 安全查找 Telegram chat ID

1. 在 Telegram 中打开通过 `@BotFather` 创建的 Bot。
2. 点击 **Start**，再从接收通知的 Telegram 账户向 Bot 发送任意一条消息。
3. 在交互式 terminal 中运行以下命令。Bot token 使用隐藏输入，不会进入 command argument 或 shell history；脚本只输出 chat ID 和 chat 类型，不输出消息内容。

```bash
python3 <<'PY'
import getpass
import json
import urllib.request

token = getpass.getpass("Telegram Bot token: ").strip()
url = f"https://api.telegram.org/bot{token}/getUpdates?limit=100"
with urllib.request.urlopen(url, timeout=10) as response:
    updates = json.load(response)

chats = {}
for update in updates.get("result", []):
    for key in ("message", "edited_message", "channel_post", "edited_channel_post"):
        event = update.get(key)
        if isinstance(event, dict) and isinstance(event.get("chat"), dict):
            chat = event["chat"]
            if "id" in chat:
                chats[str(chat["id"])] = str(chat.get("type", "unknown"))

if not chats:
    print("没有找到 chat ID；请先点击 Start 并向 Bot 发送消息。")
else:
    for chat_id, chat_type in chats.items():
        print(f"chat_id={chat_id} type={chat_type}")
PY
```

个人对话通常显示为 `type=private`，应使用该行的数字 `chat_id`。不要使用 Bot 自己的 ID 或 username。群组和频道 ID 通常是负数。chat ID 也应视为私有配置，不要粘贴给 AI 或提交到 Git。

如果出现多个候选，请根据 `type` 和刚刚发送消息的目标选择，不要猜测。

### 安全保存 credential

使用安装后的交互式配置工具：

```bash
"$HOME/.local/bin/agent-stop-notifier-configure"
```

Bot token 和 chat ID 都通过 terminal 隐藏输入，不会进入 CLI argument、shell history、terminal output 或日志。非交互式 stdin 会被拒绝。

工具以原子写入方式创建 `~/.config/agent-stop-notifier/config.json`，目录权限为 `700`，文件权限为 `600`，并拒绝 symbolic-link 目标。已有配置默认不修改；只有你明确确认才会更新，并保留权限为 `600` 的 timestamp backup。

也可以手动复制示例：

```bash
mkdir -p "$HOME/.config/agent-stop-notifier"
cp config.example.json "$HOME/.config/agent-stop-notifier/config.json"
chmod 700 "$HOME/.config/agent-stop-notifier"
chmod 600 "$HOME/.config/agent-stop-notifier/config.json"
```

然后只在本机编辑正式配置并替换两个 placeholder：

```json
{
  "bot_token": "...",
  "chat_id": "..."
}
```

不要把真实配置复制回 repository。

### 手动测试

普通模式与 Hook 的容错行为相同，即使通知失败也返回 `0`：

```bash
"$HOME/.local/bin/agent-stop-notifier" test
```

严格测试模式在发送失败时返回非零：

```bash
"$HOME/.local/bin/agent-stop-notifier" test --strict
```

失败日志位于 `~/.config/agent-stop-notifier/notify.log`。日志只记录受控错误类别，不记录 token、chat ID、任务内容或 event JSON。

### Claude Code 完成 Hook

安装程序会保留 `~/.claude/settings.json` 中的已有设置和 Hook，移除本工具无效的旧版 `Notification: agent_completed` 注册，然后添加两个绝对路径 command：

- `Stop` 在主代理完成响应时运行 `~/.local/bin/agent-stop-notifier claude-stop`。
- `UserPromptSubmit`、`PreToolUse`、`SubagentStart` 和 `PostToolBatch` 在工作继续时运行 `~/.local/bin/agent-stop-notifier claude-cancel`。

完成提醒为每个 Claude session 使用 30 秒安静窗口；同一 session 出现新 prompt、tool call、subagent 启动或 tool batch 完成时都会取消待发送提醒，覆盖手动 prompt 和自动续跑。Hook input 只用于生成单向 session filename hash；prompt、tool data 和 assistant message 都不会被保存、记录或发送到 Telegram。

使用新的独立 Claude Code session 完成一个任务，才能端到端验证。配置文件有效本身不能证明 Hook 已触发。

### Codex notify

如果没有已有的 top-level `notify` 冲突，安装程序会在 `~/.codex/config.toml` 中加入：

```toml
notify = ["/Users/YOU/.local/bin/agent-stop-notifier", "codex"]
```

Codex 会为目前支持的 `agent-turn-complete` event 追加 event JSON。该 event 表示一轮完成，不是更晚的整个 process 退出。为避免 Codex 立即继续时过早发送 Telegram，notifier 会为每个 Codex thread 使用 10 秒安静窗口。installer 还会在 `~/.codex/hooks.json` 添加 `UserPromptSubmit` Hook；同一 thread 开始新一轮时会取消待发送提醒，出现更新的完成 event 时则会替换提醒并重新计时。

程序只在权限为 `600` 的 pending-state 文件中保存随机 token。thread ID 仅用于生成单向 filename hash；prompt、结果、repository 数据和 event JSON 都不会写入磁盘、日志或发送到 Telegram。使用新的 Codex CLI session 进行端到端验证。Codex Desktop、CLI 和 IDE extension 不保证以相同方式触发 `notify`。

如果 Codex 已有不同的 `notify`，普通 installer 会报告 `CONFLICT` 并保持不变。若要明确保留原 notifier，同时启用 Telegram，运行：

```bash
python3 install.py --merge-codex-notify
```

该操作把原 argv array 保存在 repository 外、权限为 `600` 的 `~/.config/agent-stop-notifier/codex-previous-notify.json`，并让 Codex 调用 `~/.local/bin/agent-stop-notifier-codex-dispatcher`。每次收到 event 时，dispatcher 会：

1. 把原始 Codex event arguments 原样交给之前的 notifier；
2. 只为应用相同的 per-thread 安静窗口，把 event 私下传给 Telegram notifier；
3. 吞掉 notifier failure，避免把 Codex turn 标记为失败。

合并只支持能够安全识别的单行 top-level `notify`。若 TOML 格式存在歧义或不受支持，installer 会保持原文件不变。

#### 启用并验证 Codex 通知

Codex process 启动时读取 `~/.codex/config.toml`。安装或修改 `notify` 后：

1. 关闭所有已经运行的 Codex CLI process；
2. 打开一个新的 Terminal；
3. 启动新的 Codex CLI：

```bash
codex
```

4. 运行 `/hooks`，检查新增的用户级 `UserPromptSubmit` Hook，并信任其准确 command；
5. 提交一个最小 prompt，例如：

```text
只回复“完成”。
```

同一 thread 的最后一个完成 event 约 10 秒后，Telegram 应收到：

```text
Codex has stopped. Please check your computer.
```

只在已经运行的 process 内建立新 chat 可能不会重新加载配置；应重启整个 process 或 application。

若没有收到消息，先直接测试 Telegram 路径：

```bash
"$HOME/.local/bin/agent-stop-notifier" codex --strict
```

- 若直接测试失败，检查 `~/.config/agent-stop-notifier/notify.log` 中不含 secret 的错误类别。
- 若直接测试成功但自动通知没有触发，说明 Codex process 没有加载或发出 external `notify` event。先重启并测试 Codex CLI，再诊断其他 surface。

**已验证范围：** Telegram delivery 与 Codex CLI `agent-turn-complete` 已在新 Terminal 中完成端到端验证。Codex Desktop 和 IDE extension 是不同 surface，目前不声明已验证；它们可能以不同方式重新加载或触发 external `notify`。

### 可选 Automator 测试

Automator 不是 runtime dependency。若要创建手动测试 Application，可加入 “Run Shell Script”：

```bash
"$HOME/.local/bin/agent-stop-notifier" test
```

正式 Claude/Codex 集成会直接调用 notifier，不经过 Automator。

### 卸载

删除 `~/.claude/settings.json` 的 `hooks.Stop` 中属于本工具的 `claude-stop` 项，以及 `hooks.UserPromptSubmit`、`hooks.PreToolUse`、`hooks.SubagentStart` 和 `hooks.PostToolBatch` 中的 `claude-cancel` 项；并删除 `~/.codex/hooks.json` 的 `hooks.UserPromptSubmit` 中属于本工具的 `codex-cancel` 项。若 Codex 是直接安装，可删除本工具的 top-level `notify`；若使用 dispatcher，必须先从 timestamped Codex backup 或私有 `codex-previous-notify.json` 恢复原 notify，不能直接删除而丢失原行为。确认修改后的 JSON/TOML 仍能解析，然后删除 executable：

```bash
rm "$HOME/.local/bin/agent-stop-notifier"
rm "$HOME/.local/bin/agent-stop-notifier-configure"
rm "$HOME/.local/bin/agent-stop-notifier-codex-dispatcher"
```

如果不再需要配置和日志，请确认路径后手动删除 `~/.config/agent-stop-notifier/`。Timestamped Claude/Codex backups 不会自动删除。

### 安全边界与已知限制

Telegram 请求使用有限 timeout。发送失败不会把 Claude Code 或 Codex 原任务标记为失败。严格模式只供手动测试，不用于正式 Hook。

本工具不能覆盖所有停止方式。断电、强制 kill、agent 崩溃到无法执行 Hook、用户中断（不会触发 Claude `Stop` Hook）或网络中断时可能没有通知。Claude `Stop` 与 Codex `agent-turn-complete` 都是 turn-level event，不保证与每位用户理解的整个大型任务阶段完全一致。收到 Telegram 消息只能证明 notifier 到 Telegram 的路径有效，不能单独证明 Claude Hook 或 Codex notify 已端到端触发。
