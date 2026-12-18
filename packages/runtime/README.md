# @bigcode/runtime

BigCode 的会话运行时，提供上下文、会话、扩展、MCP、团队协作、任务和代理工具。

```ts
import { loadConfig } from "@bigcode/core";
import { Session } from "@bigcode/runtime";

const session = new Session(loadConfig("."));
```

此包依赖同版本的 `@bigcode/core`，内置 skills 和 agents 位于随包发布的 `resources/`。终端入口由 `bigcode` 包提供。发布内容包含 ESM、类型声明、source map 及其 TypeScript 源码。
