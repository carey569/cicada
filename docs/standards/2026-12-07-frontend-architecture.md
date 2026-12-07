# 代码架构规范（前端应用）

- 作者：project-init 初始化生成
- 创建日期：2026-12-07
- 最后更新：2026-12-07
- 状态：已定稿

cicada-web 的前端代码**按业务功能分模块**，模块内分为"展示 → 状态与逻辑 → 接口适配"三层。思路与后端的整洁架构一致：组件只负责展示，不知道数据从哪里来；接口调用和数据转换集中在每个功能的 `api.ts` 中，它就是前端与后端之间的适配器。后端接口变化时只需改 `api.ts`；组件可以脱离后端单独开发和测试。

本文规定目录结构、各层职责、依赖方向、对象转换、接口调用约定和横切关注点。文件内代码怎么写见 [TypeScript 前端编码规范](./2026-12-07-typescript-coding-standards.md)。文中路径相对 `frontend/`。本项目用 React；第 2–3 节的代码示例用通用的 `users` 功能说明结构，本项目的实际功能和额外约定见 [2.1 节](#21-cicada-的功能划分)。

## 1. 分层与依赖方向

```
   app（路由、全局 Provider、布局、路由守卫）
     │
     ▼
   features/<功能>
     pages / components（展示）
            │
            ▼
     hooks（状态、数据获取、交互逻辑）
            │
            ▼
     api.ts（接口调用 + DTO → 前端模型转换）
     │
     ▼
   shared（通用 UI、请求层、工具函数、配置）
```

| 层 | 目录 | 放什么 | 不能放什么 |
|---|---|---|---|
| app | `src/app` | 路由表、全局 Provider、布局、路由守卫 | 业务功能的具体实现 |
| 展示 | `features/<功能>/pages`、`components` | 页面和组件：渲染、收集用户输入、调用 Hook | 直接请求接口、复杂的数据转换 |
| 状态与逻辑 | `features/<功能>/hooks` | 数据获取与缓存、提交、派生状态、交互逻辑 | JSX、样式 |
| 接口适配 | `features/<功能>/api.ts` | 调用请求层、定义接口 DTO 类型、DTO 与前端模型互相转换 | 组件状态、UI 逻辑 |
| shared | `src/shared` | 与业务无关的通用 UI、请求层、错误码提示、格式化工具、配置 | 任何具体业务功能 |

**依赖规则**：

- 方向固定为 app → features → shared，shared 不能 import features 和 app。
- 功能模块内：组件 → Hook → `api.ts`。组件不直接 import `api.ts` 或请求层。
- 功能之间只能通过对方的 `index.ts` 引用公开内容，不能直接引用对方的内部文件。被多个功能使用的东西应提到 shared。

## 2. 目录结构

```
src/
  main.tsx                    # 入口：挂载根组件
  app/
    router.tsx                # 路由表（懒加载页面）
    providers.tsx             # QueryClient、主题等全局 Provider
    layouts/
    guards.tsx                # 登录与权限守卫
  features/
    users/                    # 一个业务功能
      index.ts                # 对外公开：路由页面、需要共享的 Hook 和类型
      pages/UserListPage.tsx
      components/UserTable.tsx
      hooks/useUserList.ts
      api.ts                  # 接口适配
      model.ts                # 前端模型类型
  shared/
    ui/                       # 通用组件：Loading、Empty、ErrorState、确认框
    api/
      client.ts               # 统一请求层
      errors.ts               # 错误码 → 用户提示
    lib/                      # 日期、金额格式化等工具函数
    config.ts                 # 环境变量读取与校验
```

新增一个功能的顺序：在 `api.ts` 中定义 DTO 类型和请求函数 → `model.ts` 中定义前端模型和转换 → `hooks/` 中封装数据获取与提交 → 编写组件和页面 → 在 `index.ts` 中公开页面，在 `app/router.tsx` 中注册路由。

### 2.1 Cicada 的功能划分

上面的 `users` 只是说明结构用的示例。本项目的实际结构（对应设计方案 [§4.1](../design/2026-12-07-cicada-design.md)）：

```
src/
  main.tsx
  sw.ts                       # Service Worker 独立入口（vite-plugin-pwa 的 injectManifest 模式）：缓存应用外壳、接收推送
  app/
  features/
    auth/                     # 登录
    capture/                  # 记：输入框、录音、拍照 / 选文件、离线暂存队列（IndexedDB）、最近记录时间线
    chat/                     # 问：对话、流式输出、引用卡片、工具调用状态
    reminders/                # 提醒：列表、完成、推迟、编辑
    library/                  # 库：记录列表、筛选、搜索、详情
    settings/                 # 我：推送开关与测试推送、模型用量、数据导出、退出登录
  shared/
    api/
      client.ts               # 统一请求层
      stream.ts               # 对话的 SSE 流（POST + ReadableStream），解析事件
      errors.ts
      schema.ts               # 由后端 OpenAPI 用 openapi-typescript 生成，不手改
    ui/  lib/  config.ts
```

本项目额外的约定：

- **两个请求入口**：`shared/api/client.ts` 处理普通请求，`shared/api/stream.ts` 处理对话的 SSE 流；只有这两个文件直接调用 `fetch`。`stream.ts` 把服务端事件（`text`、`thinking`、`tool_start`、`tool_end`、`citation`、`done`、`error`）解析成带类型的事件对象，`error` 事件同样转成 `ApiError`。
- **鉴权用 Cookie**：后端把登录态放在 HttpOnly Cookie 里，请求层设置 `credentials: 'include'`，不在前端存 token；写操作带上约定的自定义请求头（防 CSRF）。
- **DTO 类型来自生成**：`shared/api/schema.ts` 由后端的 OpenAPI 生成，各功能的 `api.ts` 从这里取 DTO 类型，不手写。后端接口改动后重新生成。
- **Service Worker**：`src/sw.ts` 只能 import `shared`，不能 import `features` 和 `app`。推送的点击跳转用路由路径字符串，不 import 页面组件。
- **离线暂存**：「记」页在离线时把输入存进 IndexedDB，联网后自动上传。这是 capture 功能自己的逻辑，放在 `features/capture` 内，不放 `shared`。

## 3. 对象模型与转换

| 对象 | 所在位置 | 命名示例 | 说明 |
|---|---|---|---|
| 接口 DTO | `api.ts` | `UserDto`、`DisableUserRequest` | 与后端 JSON 一一对应；后端提供 OpenAPI 时用 openapi-typescript 生成，不手写 |
| 前端模型 | `model.ts` | `User` | 组件使用的类型：时间转成 `Date`、状态转成联合类型、补充派生字段 |
| 表单值 | 组件或 Hook 内 | `UserFormValues` | 表单状态；提交时在 Hook 中转换为请求 DTO |

- DTO → 模型的转换在 `api.ts` 的请求函数中完成，组件拿到的永远是模型，不直接接触 DTO。后端字段改名时只改转换函数。
- 展示用的格式化（金额加千分位、日期转"3 天前"）在渲染时调用 `shared/lib` 中的函数完成，不另存一份格式化后的数据。

```ts
// features/users/api.ts
import { request } from '../../shared/api/client';
import type { User } from './model';

interface UserDto {
  id: string;
  nickname: string;
  status: 'ACTIVE' | 'DISABLED';
  createdAt: string; // RFC 3339
}

function toUser(dto: UserDto): User {
  return {
    id: dto.id,
    nickname: dto.nickname,
    disabled: dto.status === 'DISABLED',
    createdAt: new Date(dto.createdAt),
  };
}

export async function fetchUser(id: string, signal?: AbortSignal): Promise<User> {
  const dto = await request<UserDto>(`/api/v1/users/${id}`, { signal });
  return toUser(dto);
}
```

## 4. 接口调用约定

与后端约定的响应格式：`{ code, message, data, requestId }`，成功时 `code` 为 `"OK"`。

- **统一请求层** `shared/api/client.ts` 是普通请求唯一直接调用 `fetch` 的地方（对话的 SSE 流由 `shared/api/stream.ts` 处理，见 2.1 节），负责：
  - 拼接 `config.apiBaseUrl`，附加鉴权头；
  - 设置超时（`AbortSignal.timeout`），支持调用方传入 `signal` 取消请求；
  - 解开响应体：`code === 'OK'` 时返回 `data`，否则抛出 `ApiError(code, message, requestId, status)`；
  - 收到 401 时统一跳转登录，其它地方不再处理。
- **错误提示** `shared/api/errors.ts` 维护"错误码 → 用户提示"的映射。未登记的错误码显示"系统繁忙，请稍后重试（请求编号：xxx）"，带上 `requestId` 方便排查。
- **数据获取**使用 TanStack Query 等请求缓存库，在 Hook 中调用 `api.ts` 的函数；查询键统一写成 `['users', 'list', params]` 这种"功能、类型、参数"的数组形式。
- **分页**参数与后端一致：`page`（从 1 开始）、`pageSize`；响应为 `{ items, total, page, pageSize }`。
- **提交防重**：提交按钮在请求进行中禁用；需要幂等的提交（下单、支付）在请求头带 `Idempotency-Key`。

## 5. 横切关注点

- **配置**：只有 `shared/config.ts` 读取 `import.meta.env`，用 zod 校验后导出类型明确的配置对象；其它地方从这里 import。`VITE_` 开头的变量会打包进前端代码，不能放密钥。
- **路由与权限**：路由表集中在 `app/router.tsx`，页面懒加载；登录和权限检查在路由守卫和统一的 `usePermission` Hook 中完成，不在各个组件里自己判断。
- **错误处理**：每个路由用 Error Boundary 包裹，渲染错误不会导致整页白屏；接口错误由 Hook 暴露给组件，统一用 `shared/ui` 中的错误状态组件展示；未预期的错误上报到错误监控平台。
- **加载、空、错误状态**：统一使用 `shared/ui` 中的组件，保证全站体验一致。
- **日志**：提交的代码中不保留 `console.log`，排查信息通过错误上报携带。

## 6. 架构守护

用 dependency-cruiser 检查依赖方向（它不依赖 lint 工具，Oxlint 或 ESLint 项目都能用）。dependency-cruiser 自带的 TypeScript 解析只支持 TypeScript 7 以下的版本，而 Vite 模板使用 TypeScript 7，所以改用 swc 解析：安装 `pnpm add -D dependency-cruiser @swc/core`，并在配置的 `options` 中设置 `parser: 'swc'`。运行结果中如果出现 `0 modules cruised`，说明 TS 文件没有被解析，检查结果无效。运行 `pnpm exec depcruise src --config .dependency-cruiser.cjs`，并加进 package.json 的 `lint` 脚本。初始化时已生成配置文件 `.dependency-cruiser.cjs`，内容如下：

```js
/** @type {import('dependency-cruiser').IConfiguration} */
module.exports = {
  forbidden: [
    {
      name: 'shared-is-generic',
      comment: 'shared 不依赖 features 和 app',
      severity: 'error',
      from: { path: '^src/shared/' },
      to: { path: '^src/(features|app)/' },
    },
    {
      name: 'features-not-app',
      severity: 'error',
      from: { path: '^src/features/' },
      to: { path: '^src/app/' },
    },
    {
      name: 'feature-public-api-only',
      comment: '功能之间只能通过对方的 index.ts 引用',
      severity: 'error',
      from: { path: '^src/features/([^/]+)/' },
      to: { path: '^src/features/[^/]+/', pathNot: ['^src/features/$1/', '^src/features/[^/]+/index\\.ts$'] },
    },
    {
      name: 'components-use-hooks',
      comment: '组件和页面通过 Hook 获取数据，不直接调用 api.ts 或请求层',
      severity: 'error',
      from: { path: '^src/features/[^/]+/(components|pages)/' },
      to: {
        path: [
          '^src/features/[^/]+/api\\.ts$',
          '^src/shared/api/client\\.ts$',
          '^src/shared/api/stream\\.ts$',
        ],
      },
    },
    {
      name: 'service-worker-uses-shared-only',
      comment: 'Service Worker 是独立入口，只能依赖 shared',
      severity: 'error',
      from: { path: '^src/sw\\.ts$' },
      to: { path: '^src/(features|app)/' },
    },
  ],
  options: {
    parser: 'swc',
    doNotFollow: { path: 'node_modules' },
    tsPreCompilationDeps: true,
    tsConfig: { fileName: 'tsconfig.app.json' },
  },
};
```

## 7. 自查清单

- [ ] 新代码放在正确的功能模块和层；shared 中没有业务代码。
- [ ] 组件只通过 Hook 获取数据；接口调用和 DTO 转换都在 `api.ts` 中。
- [ ] 功能之间只通过 `index.ts` 引用。
- [ ] 新的错误码已在 `shared/api/errors.ts` 中登记用户提示。
- [ ] 请求处理了加载中、空数据、失败三种状态。
- [ ] `depcruise`、lint、类型检查和测试都通过。
