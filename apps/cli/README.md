# BigCode

BigCode 是一个 TypeScript 编写的终端编程助手，使用 Pi Agent Core 驱动模型和工具循环。

## 安装与启动

此包依赖同版本的 `@bigcode/core` 和 `@bigcode/runtime`。发布三个包后，可以安装 CLI：

```sh
npm install -g bigcode
bigcode --help
bigcode doctor --no-probe
bigcode
```

在 monorepo 源码中开发时，从仓库根目录运行：

```sh
pnpm install --frozen-lockfile
pnpm build
pnpm start -- --help
```

模型配置、权限、会话、MCP 和扩展说明见[完整项目文档](https://github.com/1Ashe/BigCode#readme)。
