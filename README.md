# Cicada

agent 驱动的个人第二大脑：随手记录、随时问答、到点提醒，并在使用中不断调整自己。部署在你自己的服务器上，手机上以 PWA 使用。

当前完成的是 **Phase 0（MVP）**：

- **记**：文字、语音、链接、图片、文件随手记录，先保存再在后台加工（语音转写、网页正文、图片识别、PDF / Word 文字），自动生成标题、摘要、标签，并识别其中的提醒。离线时先存在手机上，联网后自动补传。
- **问**：问答 agent 按需检索你的记录，流式回答，用 `[#记录]` 标出处；可以在对话里设提醒、记一笔，可以随时停止生成。
- **提醒**：一句话设提醒，支持重复规则和推迟；到点由 worker 事件驱动地推送到手机（不轮询），停机恢复后补发。
- **库 / 我**：记录的筛选、混合检索（向量 + 中文分词）、详情；推送设置、模型用量、全部数据导出。

后续阶段（记忆与画像、反馈调优、定期反思、习惯、决策、技能）见设计文档的路线图。

## 文档

| 文档 | 内容 |
|---|---|
| [AGENTS.md](AGENTS.md) | 项目规则（人和 AI 编码助手共用）：命令、架构要点、编码规范、文档规范 |
| [总体设计方案](docs/design/2026-12-07-cicada-design.md) | 目标、架构、六项能力、路线图、成本 |
| [详细设计索引与共用约定](docs/design/2026-12-07-detailed-design-index.md) | 各模块详细设计的入口，以及表名、命名、接口、事件格式等约定 |
| [部署手册](docs/guides/2026-12-07-deployment-guide.md) | 在服务器上部署、备份恢复、升级回滚、日常运维 |
| [后端模块接入说明](docs/guides/2026-12-07-backend-module-integration.md) | 新增一个后端领域模块的写法 |

## 目录

```
backend/    Python 3.12 + FastAPI + SQLAlchemy（async）+ PostgreSQL/pgvector；API 进程和 worker 进程
frontend/   React + TypeScript + Vite 的 PWA
deploy/     Docker Compose、Caddyfile、备份与运维脚本、systemd 定时器
docs/       设计、规范、手册
```

## 本地开发

需要：Docker、[uv](https://docs.astral.sh/uv/)、Node.js 22 和 pnpm、ffmpeg（语音转码）。

```sh
# 1. 数据库（PostgreSQL 16 + pgvector）
CICADA_DEV_DB_PORT=55432 docker compose -f deploy/docker-compose.dev.yml up -d

# 2. 后端
cd backend
uv sync
cp .env.example .env            # 按需修改；不填模型密钥时用 config/models.fake.yaml
uv run cicada migrate
uv run cicada set-password
uv run cicada worker &          # worker：录入加工、提醒推送
uv run cicada serve --reload    # API：http://localhost:8000

# 3. 前端（另开一个终端）
cd frontend
pnpm install
pnpm dev                        # http://localhost:5173，/api 代理到后端
```

没有模型服务密钥时，把 `CICADA_MODELS_CONFIG` 设为 `config/models.fake.yaml`：所有模型角色都换成本地的模拟实现，整条流程都能跑通（回答是模拟的）。

## 测试

```sh
# 后端：需要一个可以删库重建的测试库
cd backend
uv run ruff format . && uv run ruff check . && uv run mypy src && uv run lint-imports
CICADA_TEST_DATABASE_URL=postgresql+asyncpg://cicada:cicada@localhost:55432/cicada_test uv run pytest

# 前端
cd frontend
pnpm format:check && pnpm lint && pnpm typecheck && pnpm test && pnpm build

# 端到端：启动真实后端（模拟模型）和前端，用本机 Chrome 走完整流程
cd frontend
pnpm e2e
```

## 部署

部署到自己的服务器（Docker Compose + Caddy 自动 HTTPS），按 [部署手册](docs/guides/2026-12-07-deployment-guide.md) 操作。默认模型是 DeepSeek（`deepseek-flash`），向量用讯飞 Venus 上的通义 text-embedding-v4，语音转写用火山方舟上的 doubao-seed-2.0-mini；配置在 `backend/config/models.yaml`。

## 验证情况与需要你完成的部分

已在本机验证：后端 1136 个测试、前端 100 个单元测试和 15 个浏览器端到端用例；用 Docker Compose 跑通整套服务（经 Caddy 的 HTTPS）；链接抓取用真实网页测过；DeepSeek、讯飞 Venus、火山方舟用真实密钥跑通了 `backend/scripts/live_check.py` 的五项检查，并用真实模型完成了一条语音记录的转写、加工和提醒识别。

需要在你的环境里完成：

- **真实密钥联调**：填好三家的密钥后执行 `docker compose exec api cicada check-models`，再录一段语音确认转写正常。
- **iPhone 真机**：推送、Service Worker、麦克风录音、键盘弹起时的布局。
- **部署到你的服务器**：按部署手册操作。

## 许可

[MIT](LICENSE)
