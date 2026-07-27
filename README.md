# Agent Stop Notifier

这是一个 macOS 用户级小工具。Claude Code 完成一个 `Stop` Hook，或 Codex CLI 调用用户级 `notify` 时，它会通过 Telegram 提醒你回到电脑查看。

它只发送以下固定消息之一：

- `Claude Code 已停止，请到电脑查看。`
- `Codex 已停止，请到电脑查看。`
- 手动测试时：`测试程序已停止，请到电脑查看。`

它不会发送 prompt、任务名称、repository、branch、代码、执行结果、错误原因或 Codex event JSON。工具没有后台 daemon、Web 服务、数据库或第三方 Python dependency。

## 前提

- macOS
- Python 3.11 或更新版本
- Telegram Bot token 和目标 chat ID

使用 Telegram 的 `@BotFather` 创建 Bot 并取得 token。先向该 Bot 发送一条消息，再调用 Telegram Bot API 的 `getUpdates` 查看 chat ID。不要把 token 粘贴给 AI、写进 shell history、放进 repository，或作为普通 CLI 参数传入。

## 安装

在 repository 中运行：

```bash
python3 install.py
```

安装程序会：

- 复制独立可执行脚本到 `~/.local/bin/agent-stop-notifier`；
- 创建权限为 `700` 的 `~/.config/agent-stop-notifier/`；
- 保留已有真实配置，并将已有配置权限收紧为 `600`；
- 安全合并 Claude Code 用户级 `Stop` Hook；
- 在没有冲突时添加 Codex 用户级 `notify`；
- 修改已有 Claude/Codex 配置前创建带时间戳的 backup。

重复运行是幂等的。若现有 Claude JSON 无效或结构异常，安装会停止且不修改它。若 Codex 已有不同的 `notify`，安装会报告 `CONFLICT`，不会静默覆盖。

## Telegram 配置

推荐使用安装后的交互式配置工具：

```bash
"$HOME/.local/bin/agent-stop-notifier-configure"
```

Bot token 和 chat ID 都通过交互式 terminal 的隐藏输入读取，不会进入 CLI argument、shell history、terminal output 或日志。非交互式 stdin 会被拒绝。工具以原子写入方式创建 `~/.config/agent-stop-notifier/config.json`，目录权限为 `700`，文件权限为 `600`，并拒绝 symbolic link 目录或文件目标。

如果配置已经存在，工具默认不修改；只有你在交互提示中明确确认，才会更新并保留权限为 `600` 的 timestamp backup。

也可以手动复制 repository 中的示例：

```bash
mkdir -p "$HOME/.config/agent-stop-notifier"
cp config.example.json "$HOME/.config/agent-stop-notifier/config.json"
chmod 700 "$HOME/.config/agent-stop-notifier"
chmod 600 "$HOME/.config/agent-stop-notifier/config.json"
```

然后仅在本机编辑正式配置并替换两个 placeholder：

```json
{
  "bot_token": "...",
  "chat_id": "..."
}
```

不要把真实配置复制回 repository。

## 手动测试

普通测试（失败也返回 `0`，适合与 Hook 相同的容错行为）：

```bash
"$HOME/.local/bin/agent-stop-notifier" test
```

严格测试（发送失败时返回非零）：

```bash
"$HOME/.local/bin/agent-stop-notifier" test --strict
```

失败日志位于 `~/.config/agent-stop-notifier/notify.log`。日志只记录受控的错误类别，不记录 token、chat ID、任务内容或 event JSON。

## Claude Code Hook

用户级配置位于 `~/.claude/settings.json`。安装程序保留现有字段和 Hook，并加入绝对路径 command：

```text
~/.local/bin/agent-stop-notifier claude
```

需要启动一个新的独立 Claude Code session，完成一个最小 turn，才能验证端到端 Hook。不要只根据配置写入成功判断 Hook 已触发。

## Codex notify

用户级配置位于 `~/.codex/config.toml`。安装程序在没有冲突时加入：

```toml
notify = ["/Users/YOU/.local/bin/agent-stop-notifier", "codex"]
```

Codex 可能追加 event JSON；程序会忽略所有不需要的额外参数且不记录内容。新的 Codex CLI session 才能用于端到端验证。Codex Desktop App、CLI 和 IDE extension 不保证触发相同的 `notify` 行为。

## 可选 Automator 手动测试

Automator 不是正式依赖。你可以手动创建一个 Application，加入 “Run Shell Script”，内容为：

```bash
"$HOME/.local/bin/agent-stop-notifier" test
```

正式 Claude/Codex 路径不会经过 Automator。

## 卸载

先从 `~/.claude/settings.json` 的 `hooks.Stop` 中删除只调用本工具的 Hook，并从 `~/.codex/config.toml` 删除本工具的 top-level `notify`。确认 JSON/TOML 仍可解析后，删除程序：

```bash
rm "$HOME/.local/bin/agent-stop-notifier"
```

如果不再需要配置和日志，可在确认路径后手动删除 `~/.config/agent-stop-notifier/`。带时间戳的 Claude/Codex backup 不会自动删除。

## 安全边界与已知限制

Telegram 请求使用有限 timeout，发送失败不会让 Claude Code 或 Codex 原任务被标记为失败。严格模式只供手动测试，不用于正式 Hook。

本工具不能覆盖所有停止方式。断电、强制 kill、agent 崩溃到无法执行 Hook、网络中断时可能没有通知。`Stop`/`notify` 也可能按每个 agent turn 触发，而不是你理解的整个大型任务阶段。Telegram 消息只证明 notifier 到 Telegram 的路径；不能单独证明 Claude Hook 或 Codex notify 已端到端触发。
