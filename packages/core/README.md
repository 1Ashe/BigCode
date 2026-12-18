# @bigcode/core

BigCode 的共享基础包，提供配置、文件系统、模型连接、权限、进程和搜索能力。

```ts
import { loadConfig } from "@bigcode/core";

const config = loadConfig(".");
```

此包不包含终端界面，也不依赖 `@bigcode/runtime` 或 `bigcode`。发布内容包含 ESM、类型声明、source map 及其 TypeScript 源码。
