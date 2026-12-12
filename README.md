# BigCode

BigCode 是一个 TypeScript 编写的终端编程助手。它使用 [Pi Agent Core](https://github.com/earendil-works/pi/tree/v1.10.0/packages/agent) 驱动模型和工具循环，使用 [Pi AI](https://github.com/earendil-works/pi/tree/v1.10.0/packages/ai) 处理模型协议。两个包均固定为 1.10.0。

## 快速开始

需要 Node.js 22.19 以上版本、pnpm 10 和 Git。建议使用 Node.js 24。在 Windows 上，Bash 工具优先使用 Git for Windows 自带的 Bash。

```sh
pnpm install --frozen-lockfile
pnpm build
node dist/cli.js --help
```

在 `~/.bigcode/models.json` 中配置模型。以下示例使用 Anthropic 兼容的 DeepSeek 端点。将密钥放在环境变量 `DEEPSEEK_API_KEY` 中。

```json
{
  "default_model": "deepseek:deepseek-v4-pro",
  "providers": {
    "deepseek": {
      "base_url": "https://api.deepseek.com/anthropic",
      "api_key_env": "DEEPSEEK_API_KEY",
      "protocol": "anthropic",
      "models": {
        "deepseek-v4-pro": {
          "id": "deepseek-v4-pro",
          "context_window": 1000000,
          "max_output_tokens": 8192
        }
      }
    }
  }
}
```

OpenAI Chat Completions 兼容服务使用 `"protocol": "openai"`，把 `base_url` 设为服务的 API 根路径，例如 `https://api.openai.com/v1`。模型选择顺序为 `--model`、`BIGCODE_MODEL`、settings 中的默认值、模型注册表中的默认值。

```sh
node dist/cli.js doctor --no-probe
node dist/cli.js
node dist/cli.js run "分析仓库结构" --non-interactive
node dist/cli.js run "列出测试" --cwd . --event-stream jsonl
node dist/cli.js resume
node dist/cli.js resume <session_id>
```

Windows 上，如果终端尚未继承新设置的密钥变量，BigCode 会在仅使用默认 `~/.bigcode/models.json` 时，读取对应的 Windows 用户级变量。当前进程中显式设置的值优先，空值会阻止回退。项目提供了非空 `models.json` 或使用自定义配置目录时，请在启动终端中设置变量。

开发时可使用 `pnpm dev`。运行 `npm install -g .` 可将构建好的入口注册为 `bigcode`。不带参数时启动 REPL。可输入 `/help`、`/status`、`/plan`、`/permission`、`/session`、`/compact`、`/skill`、`/memory`、`/mcp`、`/worktree` 和 `/exit`。Ctrl+C 可取消正在进行的模型请求或命令。

## 设置和权限

**仅在可信项目中运行。** 项目级配置可以指定模型服务器、命令钩子、MCP 子进程和权限。先检查 `.bigcode/` 中的配置和插件。普通 `doctor` 会探测模型和 MCP，可能产生费用。`doctor --no-probe` 只检查本地配置和运行环境。

- `BIGCODE_HOME` 默认为 `~/.bigcode`。按用户目录、Git 仓库的 `.bigcode`、当前目录的 `.bigcode` 合并 `models.json`、`mcp.json` 和 `settings.json`。最后应用各层 `settings.local.json`。使用 `BIGCODE.md` 提供项目说明。
- 默认允许工作区内普通文件读取。编辑前需要完整读取文件，文件发生外部修改后需要重新读取。写入、Bash、网络和外部工具通常需要确认。非交互模式和 JSONL 模式拒绝需要人工确认的请求。
- 支持 `default`、`acceptEdits`、`dontAsk`、`plan`、`auto`、`bypassPermissions`。后两者会跳过大部分审批。显式拒绝规则和敏感文件限制仍然生效。计划模式只允许修改指定计划文件。
- Linux 上 Bash 默认尝试使用 bubblewrap，隔离网络并限制可写路径。默认在沙箱不可用时允许经授权的普通命令。要强制隔离，将 `sandbox.fail_if_unavailable` 设为 true 并将 `sandbox.allow_unsandboxed_commands` 设为 false。Windows 不提供原生 bubblewrap。Bash 隔离不覆盖 MCP、插件或宿主进程，文件工具的规则也不会限制任意 Shell 脚本。

示例 `settings.json` 允许工作区内的编辑并关闭自动记忆提取，避免每次正常对话结束后的额外模型调用。

```json
{
  "permissions": {
    "mode": "acceptEdits",
    "deny": ["Read(**/secrets/**)"],
    "ask": ["Bash"]
  },
  "memory": { "auto_extract": false }
}
```

## 会话和扩展

- 项目数据保存在 `BIGCODE_HOME/projects/<项目标识>/`。会话以 JSONL 追加记录，压缩后追加检查点。工具长输出保存到 `tool-results`。这些文件可能包含项目内容，请按敏感数据保管。
- `resume` 可以读取 Python 版会话。首次导入会建立新 ID，保留原始快照和日志。恢复时使用当前权限配置，保留计划模式，编辑现有文件仍需重新读取。任务列表可由 `BIGCODE_TASK_LIST_ID` 指定。避免用两个版本同时写入同一任务列表。
- 将技能放在 `skills/<name>/SKILL.md`，将 Agent 定义放在 `agents/*.md`。内置资源位于 `resources/`。技能可以声明 `mode: fork`、`context: full|recent|none` 和 `allowedTools`。技能目录的 `tool.json` 支持单个或多个工具定义，实现在 `references/<工具名>.mjs` 中导出 `execute(args, signal)`。原 Python 扩展脚本需迁移到 JS 或可由 Node 加载的 TS。
- `mcp.json` 使用 `mcpServers` 映射。支持 stdio、Streamable HTTP 和 SSE。通过 `Tool_Search` 按需加载 MCP 或工作树工具。WebSearch 需要额外的 MCP 搜索服务，WebFetch 可以直接读取公网网页。
- 插件清单位于 `plugin/<name>/.bigcode-plugin/plugin.json` 或 `.codex-plugin/plugin.json`。支持 skills、agents、hooks 和 mcpServers。工作区的命令钩子会在本机执行。
- 子 Agent 有独立 Pi 会话、工具过滤和可选 Git 工作树。团队使用进程内成员、文件邮箱与共享任务列表。退出主进程会停止后台成员。当前终端界面基于 Node readline，不包含独立 tmux 或 iTerm2 窗格。

## 开发与验证

```sh
pnpm check
pnpm test
pnpm build
npm pack --dry-run
```

测试使用临时目录、本地 SSE 模型端点、真实 Git 工作树及本地 MCP 进程，无需真实 API 密钥。Linux 沙箱测试在 bubblewrap 可用时运行。
