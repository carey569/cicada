# cicada-web

Cicada 的 PWA 前端（React + TypeScript + Vite，包管理器 pnpm）。项目规则见仓库根目录的 [AGENTS.md](../AGENTS.md)，设计见 `docs/design/2026-12-07-frontend-pwa-detailed-design.md`。

```sh
pnpm install
pnpm dev            # http://localhost:5173，/api 代理到 http://localhost:8000
pnpm format         # Prettier
pnpm lint           # Oxlint + dependency-cruiser（架构守护）
pnpm typecheck      # tsc -b
pnpm test           # Vitest + Testing Library
pnpm build          # 构建到 dist/（含 Service Worker sw.js）
```

接口类型 `src/shared/api/schema.ts` 目前是手写的。后端就绪后，把开发环境后端的 `/api/v1/openapi.json`（需要登录 Cookie）下载为本目录的 `openapi.json`，再运行 `pnpm gen:api` 生成替换。
