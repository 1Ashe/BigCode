# BigCode

BigCode 是一个 TypeScript 编写的编程助手，同时提供终端和 React Web 对话界面。它使用 [Pi Agent Core](https://github.com/earendil-works/pi/tree/v1.10.0/packages/agent) 驱动模型和工具循环，使用 [Pi AI](https://github.com/earendil-works/pi/tree/v1.10.0/packages/ai) 处理模型协议。两个包均固定为 1.10.0。

## 快速开始

需要 Node.js 22.19 以上版本、pnpm 10 和 Git。建议使用 Node.js 24。在 Windows 上，Bash 工具优先使用 Git for Windows 自带的 Bash。

```sh
pnpm install --frozen-lockfile
pnpm build
node apps/cli/dist/cli.js --help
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

Web 的 API 格式下拉还提供 Responses 兼容协议，使用 `"protocol": "openai-responses"`，请求路径为 `/responses`。Anthropic Messages 对应 `/v1/messages`，OpenAI Chat Completions 对应 `/chat/completions`。Google 的两种格式暂不纳入当前供应商设置。

```sh
node apps/cli/dist/cli.js doctor --no-probe
node apps/cli/dist/cli.js
node apps/cli/dist/cli.js run "分析仓库结构" --non-interactive
node apps/cli/dist/cli.js run "列出测试" --cwd . --event-stream jsonl
node apps/cli/dist/cli.js resume
node apps/cli/dist/cli.js resume <session_id>
```

Windows 上，如果终端尚未继承新设置的密钥变量，BigCode 会在仅使用默认 `~/.bigcode/models.json` 时，读取对应的 Windows 用户级变量。当前进程中显式设置的值优先，空值会阻止回退。项目提供了非空 `models.json` 或使用自定义配置目录时，请在启动终端中设置变量。

Windows 和 Linux/WSL 启动时会将系统信任的根证书加入 BigCode、CLI 与 Web 共用进程的 Node.js 默认证书列表，兼容本机安全软件或企业代理的 HTTPS 检查。仍会校验证书链和主机名。若要保留 Node.js 原有的信任设置，启动前设置环境变量 `NODE_USE_SYSTEM_CA=0`。

Node.js 24.14 及以上还会采用已有的 `HTTP_PROXY` / `HTTPS_PROXY` / `NO_PROXY` 环境配置（含小写形式），让 WSL 与命令行网络工具使用一致的代理路径。不会修改系统代理；设置 `NODE_USE_ENV_PROXY=0` 可保留直接连接行为。使用旧版本 Node 时，代理支持取决于对应版本的启动参数，建议使用 Node.js 24 最新补丁版。

开发时可使用 `pnpm dev`，构建后也可通过 `pnpm start` 启动。不带参数时启动 REPL。可输入 `/help`、`/status`、`/plan`、`/permission`、`/session`、`/compact`、`/skill`、`/memory`、`/mcp`、`/worktree` 和 `/exit`。按 Tab 补全命令或技能，用上下方向键浏览项目历史。Esc 或 Ctrl+C 可取消正在进行的请求。Grep 搜索的匹配阶段限时 30 秒，搜索普通文本可以使用 `regex: false`。

- `/plan open` 在交互终端里通过 `VISUAL` 或 `EDITOR` 打开计划文件。`/permission default` 可手动返回默认权限模式。
- `/status` 显示当前模型、工作目录、权限、团队和用量。`/session` 显示会话 ID 和日志路径。
- `run --event-stream jsonl` 在标准输出中逐行写入事件。按 `event_type` 区分状态、文本流、工具执行、错误和回合结束。用 `tool_use_id` 关联同一工具的开始、进度和结果。

## Web 对话界面

开发模式启动 React 页面和同源 Agent API：

```sh
pnpm dev:web
```

打开 `http://127.0.0.1:5173`。生产模式先执行 `pnpm build`，再运行 `pnpm start:web`，打开 `http://127.0.0.1:4173`。Web 服务默认只监听本机回环地址，可通过 `BIGCODE_WEB_PORT` 修改生产端口。

Web 与 CLI 使用同一个 `BIGCODE_HOME`、模型配置和 v3 会话存储，不创建独立的网页数据库。网页中创建的会话可在 CLI 中通过 `resume <session_id>` 继续，CLI 创建的历史会话也会显示在网页左侧。页面支持新建和恢复对话、流式 Markdown 回复、停止生成以及简化的工具状态展示。

左侧可以创建项目并绑定默认工作目录，项目清单保存在 `BIGCODE_HOME/workspaces.json`。每个项目的会话都在对应目录中运行；CLI 使用 `node apps/cli/dist/cli.js --cwd <项目目录> resume <session_id>` 即可恢复相同会话。

左下角的“模型与设置”支持维护多个供应商、API Key、`/models` 自动发现和默认模型。GPT 系列会预填文本+图像、五档推理、1M 上下文和 128K 输出，其他模型使用保守默认值。自动配置仅根据协议和模型名称推断，不代表供应商真实能力，保存前应核对高级参数。原始密钥写入 `models.json` 时不会通过 API 回显，文件默认使用当前用户私有权限；环境变量方式仍然受支持，请勿把密钥提交到仓库。

模型设置使用带背景虚化的弹窗编辑，修改后点击“保存更改”生效；未保存离开时会提醒。会话列表以第一条用户消息作为标题，连接失败只在对应回复处显示一次。

在 Windows 与 WSL 共用一份源码时，workspace 会同时安装 Windows/Linux x64 原生依赖。若旧 `node_modules` 缺少 rolldown 原生绑定，在对应环境重新运行 `pnpm install` 后再构建，不要直接复用只安装了单一平台绑定的依赖目录。

## 设置和权限

**仅在可信项目中运行。** 项目级配置可以指定模型服务器、命令钩子、MCP 子进程和权限。先检查 `.bigcode/` 中的配置和插件。普通 `doctor` 会探测模型和 MCP，可能产生费用。`doctor --no-probe` 只检查本地配置和运行环境。

- `BIGCODE_HOME` 默认为 `~/.bigcode`。按用户目录、Git 仓库的 `.bigcode`、当前目录的 `.bigcode` 合并 `models.json`、`mcp.json` 和 `settings.json`。最后应用各层 `settings.local.json`。使用 `BIGCODE.md` 提供项目说明。
- 在 `BIGCODE.md` 中单独写一行 `@include docs/conventions.md` 引入相对当前文件的说明，最多嵌套五层。项目文件的引用限制在相应工作树内，用户级说明限制在 `BIGCODE_HOME` 内。读取权限规则同样生效。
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

- 项目数据保存在 `BIGCODE_HOME/projects/<项目标识>/`。会话以 JSONL 追加记录，压缩后追加检查点，`compact.auto_max_failures` 默认将自动压缩连续失败次数限制为 3 次。终端输入历史存放在 `repl_history`，请避免在对话中输入密钥。工具长输出保存到 `tool-results`。这些文件可能包含项目内容，请按敏感数据保管。
- `resume` 仅恢复当前 TypeScript v3 会话。恢复时使用当前权限配置，保留计划模式，编辑现有文件仍需重新读取。任务列表可由 `BIGCODE_TASK_LIST_ID` 指定。避免同时写入同一任务列表。
- 将技能放在 `skills/<name>/SKILL.md`，将 Agent 定义放在 `agents/*.md`。内置资源位于 `packages/runtime/resources/`。技能可以声明 `mode: fork`、`context: full|recent|none` 和 `allowedTools`。技能目录的 `tool.json` 支持单个或多个工具定义，实现在 `references/<工具名>.mjs` 中导出 `execute(args, signal)`。扩展工具使用 JS 或可由 Node 加载的 TS。
- 插件清单位于 `plugin/<name>/.bigcode-plugin/plugin.json` 或 `.codex-plugin/plugin.json`。支持 skills、agents、hooks 和 mcpServers。工作区的命令钩子会在本机执行。
- 子 Agent 有独立 Pi 会话、工具过滤和可选 Git 工作树。默认关闭 `fork_enabled`。开启后，未指定类型的普通子 Agent 可继承已完成的对话轮次，正在执行的工具调用会被排除。
- 团队通过文件邮箱和共享任务列表协作。退出主进程时停止后台成员。默认的 `teammate_mode` 为 `in-process`，Windows 原生终端请使用此模式。在 Linux 或 WSL 的 tmux 会话里可以设为 `tmux`。在装有 `it2` 的 macOS iTerm2 环境里可以设为 `iterm2`，该模式尚未在 macOS 上实测。

### MCP 和网页搜索

在 `mcp.json` 的 `mcpServers` 中配置服务，支持 stdio、Streamable HTTP 和 SSE。每个服务可用 `timeout` 指定超时秒数，默认为 10 秒。`/mcp discover` 会连接启用的服务器并列出工具、资源、提示词和连接错误。模型可通过 `Tool_Search` 按需加载 MCP 或工作树工具。

`WebFetch` 可以直接读取公网网页。`WebSearch` 需要在 `settings.json` 中指定已配置的 MCP 搜索工具。例如，服务 `docs` 提供工具 `search`，搜索词参数名为 `query`，可使用以下设置。

```json
{
  "web_search": {
    "mcp_tool": "mcp__docs__search",
    "query_parameter": "query"
  }
}
```

请用 `/mcp discover` 返回的完整工具名替换示例值。调用会检查 `WebSearch` 和对应 MCP 工具的权限。

## Monorepo 结构

项目使用 pnpm workspace，依赖方向保持单向：应用 → `packages/runtime` → `packages/core`。应用也可以直接使用 core，禁止下层包反向引用上层包。

| 目录               | 包名               | 职责                                                         |
| ------------------ | ------------------ | ------------------------------------------------------------ |
| `apps/cli`         | `bigcode`          | 命令行入口、REPL、诊断、编辑器和终端交互                     |
| `apps/web`         | `@bigcode/web`     | React 对话界面、本地 Agent API 和生产静态服务器，私有包      |
| `packages/runtime` | `@bigcode/runtime` | 会话、上下文、扩展、团队协作和工具实现；内置资源也随此包发布 |
| `packages/core`    | `@bigcode/core`    | 配置、文件、模型连接、权限、进程和搜索等基础能力             |

根目录只负责统一构建、检查和测试，不再是可发布应用。各 TypeScript 包使用项目引用，根目录 `pnpm build` 会按依赖顺序生成 ESM、类型声明和 Web 静态产物。开发时可用 `pnpm --filter bigcode build` 只构建 CLI 及其依赖。

发布时需按 `@bigcode/core`、`@bigcode/runtime`、`bigcode` 的顺序发布同版本包；安装已发布产物使用 `npm install -g bigcode`。workspace 内的 `workspace:*` 依赖会在打包时转换为对应版本，不能只发布 CLI 而遗漏两个依赖包。

## 开发与验证

```sh
pnpm check
pnpm test
pnpm build
node apps/cli/dist/cli.js --help
```

测试使用临时目录、本地 SSE 模型端点、真实 Git 工作树及本地 MCP 进程，无需真实 API 密钥。Linux 沙箱测试在 bubblewrap 可用时运行。tmux 集成测试使用单独的临时服务器，在支持 tmux 的环境中验证跨轮通信。
