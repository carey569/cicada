# 前端脚手架接入清单

- 作者：project-init 初始化生成
- 创建日期：2026-12-07
- 最后更新：2026-12-07
- 状态：已定稿
- 执行情况：未执行（全部完成后改为"已完成 YYYY-MM-DD"，并更新"最后更新"）

cicada 的前端放在 `frontend/` 目录下（包名 `cicada-web`）。仓库先建立了规范（AGENTS.md、docs/、Prettier、编码规范），前端骨架留给脚手架生成。tsconfig、lint 配置、package.json 都以脚手架生成的为准，本清单把编码规范接到这些文件上。人和 AI 助手都可以照着执行；每一步完成后打勾。

**除第 1 步和第 9 步的文档检查、提交外，所有命令都在 `frontend/` 目录下执行**（先 `cd frontend`）。下面以 Vite + React + TypeScript 为例。Vue 项目把模板换成 `vue-ts`；用其它脚手架（Next.js 等）时，同样先生成到临时目录再合并，第 5～9 步按实际生成的文件调整。

## 1. 先提交当前文件

- [ ] 在仓库根目录执行：`git add -A && git commit -m "chore: 初始化项目规范"`

脚手架生成的文件可能和 `frontend/` 里已有的文件重名（如 `.prettierrc.json`），先提交，出问题时可以用 git 找回。

## 2. 把脚手架生成到临时目录

- [ ] 在 `frontend/` 下执行：

  ```sh
  cd frontend
  pnpm create vite@latest scaffold-tmp --template react-ts --no-interactive --no-immediate
  ```

不要直接在 `frontend/` 里运行脚手架（它已经有 Prettier 和 dependency-cruiser 的配置，不是空目录）。create-vite 发现目录非空时会询问如何处理：选 "Remove existing files and continue" 或加 `--overwrite` 会**删除目录里已有的全部文件**；选 "Ignore files and continue" 也会覆盖同名文件；非交互模式下则直接取消。生成到临时目录再合并，可以避开这三种情况。

## 3. 合并到 `frontend/`

- [ ] 复制不冲突的文件（`-n` 表示已存在的文件不覆盖）：

  ```sh
  cp -Rn scaffold-tmp/. .
  ```

- [ ] `.gitignore`：上一步会把脚手架的 `.gitignore` 复制成 `frontend/.gitignore`，保留即可。仓库根目录的 `.gitignore` 已经包含前端条目，两份不冲突。
- [ ] `README.md`：复制进来的 `frontend/README.md` 是 Vite 的通用说明，改写成几行前端说明（怎么启动、指向根目录 AGENTS.md），或直接删除。
- [ ] `package.json`：把 `"name"` 从 `scaffold-tmp` 改为 `cicada-web`。
- [ ] 删除临时目录：`rm -r scaffold-tmp`
- [ ] 安装依赖：`pnpm install`

## 4. 收紧 TypeScript 配置

- [ ] 在 `tsconfig.app.json` 和 `tsconfig.node.json` 的 `compilerOptions` 中加入（保留脚手架已有的选项）：

  ```json
  "strict": true,
  "noUncheckedIndexedAccess": true,
  "noImplicitOverride": true,
  "noImplicitReturns": true
  ```

`strict` 在新版 TypeScript 中可能已默认开启，显式写出来可以避免随版本变化。`noUncheckedIndexedAccess` 让 `arr[i]`、`map[key]` 的类型带上 `undefined`，能挡住大量运行时的"读取 undefined 的属性"错误。

## 5. 补充 lint 规则

Vite 的 React 模板默认用 Oxlint（配置文件 `.oxlintrc.json`）。

- [ ] 安装类型感知检查需要的依赖：`pnpm add -D oxlint-tsgolint`
- [ ] 把 `.oxlintrc.json` 改为：

  ```json
  {
    "$schema": "./node_modules/oxlint/configuration_schema.json",
    "plugins": ["react", "typescript", "oxc"],
    "categories": {
      "correctness": "error",
      "suspicious": "warn"
    },
    "options": {
      "typeAware": true
    },
    "rules": {
      "react/rules-of-hooks": "error",
      "react/exhaustive-deps": "warn",
      "react/only-export-components": ["warn", { "allowConstantExport": true }],
      "react/react-in-jsx-scope": "off",
      "eqeqeq": "error",
      "no-console": "warn",
      "typescript/no-explicit-any": "error",
      "typescript/no-non-null-assertion": "error",
      "typescript/consistent-type-imports": "error",
      "typescript/no-floating-promises": "error"
    }
  }
  ```

`categories` 按分类整体开启规则，`rules` 再逐条调整。`react/react-in-jsx-scope` 属于 `suspicious` 分类，但 React 17 起的新 JSX 转换不需要 `import React`，所以关掉，否则每个 JSX 标签都会报警告。

- [ ] 修改脚手架生成的 `src/main.tsx`：模板里的 `document.getElementById('root')!` 用了非空断言，会被 `no-non-null-assertion` 拦下。改成显式判断：

  ```tsx
  const rootElement = document.getElementById('root');
  if (!rootElement) {
    throw new Error('找不到 #root 元素');
  }

  createRoot(rootElement).render(
  ```

- [ ] 运行 `pnpm lint`，按报错修正配置或代码。规则名在当前 oxlint 版本中不存在时，会报 `Rule '...' not found in plugin '...'` 并停止检查，按提示删除或改名即可。
- [ ] 接入架构守护：`pnpm add -D dependency-cruiser @swc/core`，配置文件 `.dependency-cruiser.cjs` 已在初始化时生成（规则说明见[代码架构规范](../standards/2026-12-07-frontend-architecture.md)第 6 节），把 package.json 的 `lint` 脚本改为 `oxlint && depcruise src --config .dependency-cruiser.cjs`。运行后确认输出中扫描的模块数不为 0。

其它情况：

- **脚手架生成的是 ESLint**（create-vite 加了 `--eslint`，或 Next.js 等）：在生成的 `eslint.config.js` 中，把 `tseslint.configs.recommended` 换成 `tseslint.configs.strictTypeChecked` 和 `tseslint.configs.stylisticTypeChecked`，加上 `languageOptions.parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname }`；保留 `reactHooks.configs.flat.recommended`；安装 `eslint-config-prettier`，把 `eslint-config-prettier/flat` 放在配置数组最后。typescript-eslint 8.x 只支持 TypeScript 6.1 以下，TypeScript 保持 `~6.0`。
- **脚手架没有带 lint**（Vue、Svelte 等模板）：`pnpm add -D oxlint oxlint-tsgolint`，按上面的配置新建 `.oxlintrc.json`（去掉 `react` 插件和 `react/` 开头的规则），并在 package.json 中加 `"lint": "oxlint"`。

## 6. 接入 Prettier

`.prettierrc.json` 和 `.prettierignore` 已经存在。

- [ ] `pnpm add -D prettier`
- [ ] 运行一次 `pnpm exec prettier --write .`，把脚手架生成的代码统一成项目格式。

## 7. 接入测试

- [ ] `pnpm add -D vitest jsdom @testing-library/react @testing-library/jest-dom @testing-library/user-event`
- [ ] 在 `vite.config.ts` 第一行加 `/// <reference types="vitest/config" />`，并在配置对象中加入：

  ```ts
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test-setup.ts'],
  },
  ```

- [ ] 新建 `src/test-setup.ts`，内容为 `import '@testing-library/jest-dom/vitest';`
- [ ] 新建冒烟测试 `src/App.test.tsx`：渲染 `<App />` 并断言页面上出现某个已知文字，确认测试环境可用。

## 8. 补齐 package.json 脚本

- [ ] 在 `scripts` 中加入（保留脚手架已有的 `dev`、`build`、`lint`、`preview`）：

  ```json
  "format": "prettier --write .",
  "format:check": "prettier --check .",
  "typecheck": "tsc -b",
  "test": "vitest run"
  ```

## 9. 验证并收尾

- [ ] 先运行 `pnpm format` 统一格式（前面几步改过的配置文件也要格式化），再依次运行，全部通过：`pnpm format:check`、`pnpm lint`、`pnpm typecheck`、`pnpm test`、`pnpm build`
- [ ] 如果实际命令和 AGENTS.md「常用命令」不一致，更新 AGENTS.md。
- [ ] 把本文档头部的"执行情况"改为"已完成 YYYY-MM-DD"，更新"最后更新"。
- [ ] 回到仓库根目录，`sh scripts/check-doc-names.sh` 通过后提交：`git add -A && git commit -m "chore: 接入前端脚手架"`
