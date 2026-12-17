# BigCode

> A compact, extensible Coding Agent runtime built in Python.

BigCode 是一个参考 Claude Code 设计的 Coding Agent。

它不只是一个「LLM + Tools」的 CLI，而是尝试把 Coding Agent 中真正重要的部分——**Context、Tool Runtime、State、Extensions 和 Multi-Agent**——拆成清晰、可组合的运行时组件。

至于为什么叫 BigCode：nano、mimo、small 都被用了，于是就叫 Big。

## Design

* **Agent Runtime** — `AgentSession` 是整个系统的执行核心，通过统一的事件流连接 Model、Context、Tools 和 State；REPL、TUI、JSONL 只是 Runtime 的不同消费者，因此核心 Agent Loop 不依赖具体界面。

* **Managed Context** — Context 被当作有限的运行时资源管理，根据模型的 context window 对 history 和 tool result 进行预算，并在长任务中自动 compact，而不是简单粗暴地截断历史消息。

* **Controlled Tool Execution** — 模型只决定“想执行什么”，Tool Call 统一经过 Registry、Permission、Hooks 和 Sandbox 后再真正执行，把能力、安全策略和模型推理解耦。

* **Persistent State** — Transcript、Memory、Plan 和 Tasks 不只是聊天文本，而是 Runtime 中独立管理的状态，因此 Session 可以持久化和恢复，复杂任务也可以跨多轮持续执行。

* **Composable Extensions** — Skills、MCP、Plugins 和 Hooks 使用统一的扩展机制接入 Runtime：知识和工作流可以按需加载，外部工具可以动态接入，而不需要不断修改 Agent 核心。

* **Multi-Agent Runtime** — Subagent 拥有独立的 context、transcript 和执行生命周期，同时可以通过共享 Task 与 Team mailbox 协作，使多 Agent 成为真正的运行时能力，而不是简单并发请求几个模型。

* **Workspace Isolation** — Subagent 可以运行在独立 Git worktree 中，把隔离从 context 延伸到真实代码工作区，避免并行 Agent 同时修改一个 checkout 导致状态互相污染。

* **Layered Configuration** — 配置按照 Global → Repository → Working Directory 分层组合，模型、权限、MCP、Skills、Agents 和项目级 `BIGCODE.md` 都可以随环境覆盖，让用户配置与仓库约束保持分离。

## Project Layout

The repository root is the `bigcode` package itself: each directory is one layer, and a layer only imports the layers below it.

```text
cli.py -> bootstrap.py          entry point and composition root
modes/  -> coding/ + ui/        REPL, one-shot run, JSONL output and slash commands
coding/ -> engine/ -> models/   agent policy, the generic turn loop, the model contract
connections/ -> coding/         adapters for the interfaces that coding declares
ui/                             terminal widgets, with no knowledge of the agent
compat/                         module paths from before this layout
```

| Directory | Holds |
| --- | --- |
| `models/` | `LLMClient`, the model stream events and `ResolvedModel`; `providers/` contains the Anthropic and OpenAI adapters. |
| `engine/` | The single-turn loop and the public `AgentEvent` stream. It knows nothing about sessions, files or terminals. |
| `coding/` | Session, context and compaction, tools, permissions, hooks, agents, teams and tasks. Every file, process, network or storage access goes through an interface declared in `coding/ports.py`. |
| `connections/` | Implementations of those interfaces: local files, Git worktrees, MCP, shell commands with the sandbox, HTTP, configuration and built-in resources. |
| `modes/` | How the agent is driven: the interactive REPL, `run`, JSONL events, slash commands and `doctor`. |
| `ui/` | Prompt, console and stream rendering. It imports none of the other layers. |
| `compat/` | Forwarding modules for the import paths that existed before this layout. |

`bigcode.coding.session.AgentSession` takes every external dependency explicitly. `bigcode.bootstrap.AgentSession` is the same session wired to the local implementations, and is what the CLI uses.

`tests/test_layers.py` checks these rules, including that `coding/` and `engine/` never touch files, processes or the network directly.

## Quick Start

需要 Python 3.12+。

```bash
git clone https://github.com/1Ashe/BigCode.git
cd BigCode

conda create -n bigcode python=3.12 -y
conda activate bigcode

pip install -e .
```

配置 API Key：

```bash
export DEEPSEEK_API_KEY="sk-..."
```

创建：

```text
~/.bigcode/models.json
```

例如：

```json
{
  "default_model": "deepseek:deepseek-v4-pro",
  "providers": {
    "deepseek": {
      "base_url": "https://api.deepseek.com/anthropic",
      "api_key_env": "DEEPSEEK_API_KEY",
      "models": {
        "deepseek-v4-pro": {
          "id": "deepseek-v4-pro",
          "context_window": 1000000
        }
      }
    }
  }
}
```

然后直接启动：

```bash
bigcode
```

或者：

```bash
bigcode repl
```

进入交互模式后可以使用：

```text
/help
```

查看当前命令。

## Model Providers

BigCode 将模型配置与 Agent Runtime 分离，模型通过 Provider 注册。

```json
{
  "default_model": "provider:model",
  "providers": {
    "provider": {
      "base_url": "https://example.com",
      "api_key_env": "MODEL_API_KEY",
      "models": {
        "model": {
          "id": "model",
          "context_window": 128000
        }
      }
    }
  }
}
```

其中：

* `default_model`：默认模型，格式为 `provider:model`
* `base_url`：Provider API 地址
* `api_key_env`：保存 API Key 的环境变量名称
* `context_window`：模型上下文窗口，用于 Context Budget 与 Compact

Anthropic-compatible Provider 可以直接使用对应 endpoint。

OpenAI-compatible Provider 设置：

```json
{
  "protocol": "openai"
}
```

即可使用 OpenAI 协议适配器。

也可以临时指定模型：

```bash
bigcode --model deepseek:deepseek-v4-pro
```

或者：

```bash
bigcode run "Analyze this repository." --model deepseek:deepseek-v4-pro
```

## Development

安装之后，在仓库根目录运行测试：

```bash
pip install -e .
python -m unittest discover -s tests -v
```

测试不需要 API Key，也不访问网络。因为仓库根目录本身就是 `bigcode` 包，所以测试要在可编辑安装之后、从仓库根目录运行。

不安装也可以直接从源码启动：

```bash
python cli.py --help
```

## TLS 与杀毒软件

在 Windows 上，BigCode 启动时会把 `certifi` 的根证书与本机 Windows 证书存储合并，写入 `BIGCODE_HOME/ca-bundle.pem`，并通过 `SSL_CERT_FILE` 让 HTTP 客户端使用它。这样 Kaspersky、Zscaler 等杀毒软件或公司代理的 TLS 拦截证书（系统已信任，但不在 certifi 里）也能正常工作，避免 `SELF_SIGNED_CERT_IN_CHAIN`。

* `BIGCODE_SYSTEM_CAS=0`：只使用 certifi，不合并系统证书。
* `SSL_CERT_FILE`：如果已设置，BigCode 尊重你指定的 bundle，不再自动生成。
