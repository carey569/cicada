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
      to: {
        path: '^src/features/[^/]+/',
        pathNot: ['^src/features/$1/', '^src/features/[^/]+/index\\.ts$'],
      },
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
