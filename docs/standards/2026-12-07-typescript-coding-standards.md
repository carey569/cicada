# TypeScript 前端编码规范

- 作者：project-init 初始化生成
- 创建日期：2026-12-07
- 最后更新：2026-12-07
- 状态：已定稿

本规范适用于 cicada-web 的全部前端 TypeScript 代码。格式由 Prettier 统一，代码质量由 lint 工具检查（Vite React 模板默认是 Oxlint，开启类型感知规则），类型由 `tsc` 严格模式检查。具体配置在脚手架生成后按 [前端脚手架接入清单](../guides/2026-12-07-frontend-scaffold-checklist.md) 接入。本文重点说明工具查不出来、需要人和 AI 自觉遵守的部分，并给出理由。

规范依据：[React 官方文档](https://react.dev/learn)、[Google TypeScript Style Guide](https://google.github.io/styleguide/tsguide.html)。冲突时以本文为准。示例以 React 为准；使用 Vue 时，组件与 Hooks 相关条目按 Vue 的对应做法执行（`<script setup lang="ts">`、组合式函数 `useXxx`）。

## 1. 工具链

| 工具 | 用途 | 命令 |
|---|---|---|
| Prettier | 格式化 | `pnpm format` |
| Oxlint（或脚手架生成的 ESLint） | 代码质量、Hooks 规则、类型感知检查 | `pnpm lint` |
| tsc | 类型检查（strict） | `pnpm typecheck` |
| Vitest + Testing Library | 单元测试、组件测试 | `pnpm test` |

- 包管理器统一用 pnpm，锁文件必须提交。
- 提交前格式化、lint、类型检查、测试都要通过，CI 中执行同样的命令再加 `pnpm build`。
- 需要豁免 lint 规则时，就近写注释说明原因（如 `// oxlint-disable-next-line <规则名> -- 原因`），不整文件关闭。
- 不修改 tsconfig 的严格选项来"让代码编译通过"。

## 2. 项目结构

目录结构、分层、依赖方向、对象转换和接口设计见 [代码架构规范](./2026-12-07-frontend-architecture.md)。本文只约束文件内代码的写法。

## 3. 命名

| 对象 | 风格 | 示例 |
|---|---|---|
| 组件、组件文件 | PascalCase | `UserTable.tsx` |
| 自定义 Hook | `use` 开头的 camelCase | `useUserList.ts` |
| 其它文件 | kebab-case | `format-date.ts` |
| 变量、函数 | camelCase | `selectedIds`、`fetchUsers()` |
| 类型、接口 | PascalCase，不加 `I` 前缀 | `User`、`UserTableProps` |
| 常量 | UPPER_SNAKE_CASE | `PAGE_SIZE` |

- 组件 props 的类型命名为 `组件名 + Props`。
- 事件处理函数用 `handle` 开头（`handleSubmit`），作为 props 传入的回调用 `on` 开头（`onSubmit`）。
- 布尔值用 `is`、`has`、`can`、`should` 开头。

## 4. 类型

- **不用 `any`**。类型未知（接口响应、`JSON.parse` 结果）时用 `unknown`，再通过类型守卫或校验库（如 zod）收窄。
- **不用断言绕过检查**：`as`、非空断言 `!` 会让编译器放弃检查。确实需要时写注释说明为什么安全。
- 接口响应在请求层做一次校验或转换，组件里拿到的就是可信的类型。
- 用联合类型字面量代替 `enum`：`type Status = 'active' | 'disabled'`。
- 可选属性用 `?:`，"没有值"统一用 `undefined`，与后端约定为 `null` 的字段除外。

## 5. 组件

- 一个文件一个组件，文件名与组件名一致。组件超过约 200 行时考虑拆分。
- 使用函数组件，优先具名导出；路由懒加载等框架要求默认导出的地方除外。
- 组件只负责展示和交互：数据请求、复杂状态逻辑放进自定义 Hook，组件里调用 Hook。
- 能从 props 或 state 算出来的值直接在渲染时计算，不另存一份 state，否则两份数据迟早不同步。
- 列表渲染的 `key` 用稳定的业务 id，不用数组下标：下标作 key 会在增删、排序时让组件状态错位。
- 不在渲染过程中产生副作用（发请求、改全局变量）。

## 6. Hooks 与状态

- Hooks 只在组件或自定义 Hook 的顶层调用，不放进条件、循环和普通函数里。
- 依赖数组写全。lint 提示缺依赖时，修改代码结构（把函数移进 effect、用 `useCallback`），不用注释关掉规则。
- `useEffect` 只用于和外部系统同步（订阅、定时器、手动操作 DOM）；派生数据和事件响应不要放进 effect。
- effect 中的订阅、定时器、请求要在清理函数中取消。
- 状态放在用到它的最近的组件中；确实需要跨多个层级共享时，再提升或放进全局 store。服务端数据优先用专门的请求缓存库（如 TanStack Query）管理，不手动塞进全局 store。

## 7. 数据请求与异步

- 所有请求走统一的请求层 `shared/api/client.ts`：基础地址、鉴权头、超时、错误转换只写一处（详见代码架构规范）。
- 每个请求都要处理三种状态：加载中、成功、失败。失败时给用户可读的提示，不让页面白屏。
- Promise 要么 `await`，要么显式处理；在事件处理函数中有意不等待时写 `void doSomething()`。
- 组件卸载或参数变化时取消未完成的请求（`AbortController`），避免旧响应覆盖新数据。
- 互不依赖的请求用 `Promise.all` 并行。

## 8. 错误处理

- 只 `throw` `Error` 及其子类；`catch` 到的是 `unknown`，判断类型后再使用；不写空 `catch`。
- 用错误边界（Error Boundary）兜住渲染错误，至少在路由级别各放一个，避免一个组件出错导致整个页面白屏。
- 面向用户的错误信息和面向开发的错误信息分开：用户看提示文案，详细信息进日志或错误上报。

## 9. 空值与比较

- 用 `?.` 和 `??`。不用 `||` 设默认值：`count || 10` 在 `count` 为 `0` 时也会变成 `10`。
- 始终使用 `===` / `!==`。

## 10. 样式

- 全项目统一一种样式方案（CSS Modules、Tailwind CSS 或 CSS-in-JS 选一种），不混用。
- 颜色、间距、字号等设计变量集中定义，不在组件里散落魔法数值。

## 11. 测试

- 使用 Vitest + Testing Library，测试文件命名 `Xxx.test.tsx`，与被测组件放在一起。
- 从用户视角测试：按角色、标签文字查找元素（`getByRole('button', { name: '提交' })`），断言用户能看到的结果，不断言组件内部状态。
- 测试名描述行为：`it('提交空表单时显示必填提示')`。
- 接口请求在测试中 mock 掉（如用 MSW），测试不访问真实后端。

## 12. 日志与注释

- 提交的代码中不保留 `console.log`（lint 会提示），错误统一走错误上报。
- 导出的 Hook、工具函数写 JSDoc，说明用途、参数和返回值。
- 注释解释"为什么"，不复述代码在"做什么"。

## 13. 安全与依赖

- 不把未经处理的内容传给 `dangerouslySetInnerHTML`；确需渲染富文本时先用 DOMPurify 等库清洗。
- `VITE_` 开头的环境变量会打包进前端代码，任何人都能看到，不能放密钥、内部地址等敏感信息。
- 鉴权 token 的存放方式按后端约定执行，优先使用 httpOnly cookie，不随意放进 `localStorage`。
- 新增依赖前确认：是否活跃维护、打包体积、许可证、能否用现有依赖替代。定期运行 `pnpm audit`。
