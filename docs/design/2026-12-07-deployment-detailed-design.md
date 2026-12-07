# 部署与运维详细设计

- 作者：Claude Code（根据需求讨论起草）
- 创建日期：2026-12-07
- 最后更新：2026-12-07
- 状态：评审中

对应总方案 [§0 前置条件、§2、§4.7、§4.8、§4.9、§5.2、§5.4、§12](2026-12-07-cicada-design.md)，遵守 [详细设计索引与共用约定](2026-12-07-detailed-design-index.md)。

**包含**：镜像构建、`deploy/` 下的 Compose / Caddy / 环境变量、首次部署、备份恢复、升级回滚、日志、资源规格、主机加固、监控告警、本地开发环境、自部署模型的预留。

**不包含**：

| 内容 | 在哪里 |
|---|---|
| `Settings` 字段的定义、健康检查接口的实现、CLI 命令的实现 | [平台层](2026-12-07-platform-detailed-design.md) |
| 安全响应头清单、Cookie、CSRF、SSRF 的规则 | [鉴权与安全](2026-12-07-identity-security-detailed-design.md)（本文只把它的第 6 节落到 Caddy 配置里） |
| `models.yaml` 的 schema | [模型层](2026-12-07-model-layer-detailed-design.md) |
| Service Worker、PWA manifest 的内容 | [前端 PWA](2026-12-07-frontend-pwa-detailed-design.md) |

本文给出的配置文件是完整内容，实现阶段原样落到仓库里，再按实测微调。镜像标签里写 `latest` 或大版本号的地方，上线前固定到具体版本，版本号以各镜像的官方说明为准。

---

## 1. 部署拓扑

```mermaid
flowchart LR
    Phone["手机 / 浏览器"] -->|"443（HTTPS / HTTP3）"| Caddy

    subgraph Host["云服务器 · Compose 项目 cicada"]
        subgraph edge["网络 edge（172.30.0.0/24）"]
            Caddy["caddy<br/>静态文件 + 反代 /api"]
        end
        subgraph backend["网络 backend"]
            API["api<br/>cicada serve"]
            Worker["worker<br/>cicada worker"]
            Migrate["migrate（一次性）<br/>cicada migrate"]
            DB[("db<br/>PostgreSQL 16 + pgvector")]
        end
        Caddy -->|"api:8000"| API
        API --> DB
        Worker --> DB
        Migrate --> DB
    end

    API -->|HTTPS| Models["DeepSeek / 硅基流动 / 火山引擎"]
    Worker -->|HTTPS| Models
    Worker -->|"Web Push"| Push["浏览器推送服务<br/>Apple / FCM / Mozilla"]
```

| 容器 | 镜像 | 网络 | 对外端口 | 数据 |
|---|---|---|---|---|
| `caddy` | `cicada-web`（Caddy + 前端产物） | edge | 80、443/tcp、443/udp | 证书 `${CICADA_DATA_ROOT}/caddy` |
| `api` | `cicada-backend` | edge、backend | 无 | 文件 `${CICADA_DATA_ROOT}/files` |
| `worker` | `cicada-backend` | backend | 无 | 文件 `${CICADA_DATA_ROOT}/files` |
| `migrate` | `cicada-backend` | backend | 无 | — |
| `db` | `pgvector/pgvector:pg16` | backend | 无 | `${CICADA_DATA_ROOT}/postgres` |

- 只有 Caddy 对外。数据库不映射端口，只能从 backend 网络访问。
- 两个网络都不设 `internal: true`：api 和 worker 要出网调用模型服务和推送服务。
- 宿主机目录统一放在 `${CICADA_DATA_ROOT}`（默认 `/srv/cicada`），用目录挂载而不是命名卷，方便备份和排查。仓库代码放在 `/opt/cicada`。

```
/opt/cicada/                 # git clone 的仓库
/srv/cicada/
  postgres/                  # 数据库数据目录（属主由 postgres 镜像设置）
  files/                     # 上传的原文件，属主 10001:10001
  caddy/data/  caddy/config/ # 证书和 Caddy 状态
  backups/                   # 每日备份
  models/                    # 后期自部署模型的权重（Phase 0 不用）
```

---

## 2. 文件清单

| 文件 | 内容 |
|---|---|
| `backend/Dockerfile`、`backend/.dockerignore` | 后端镜像，api / worker / migrate 共用 |
| `frontend/Dockerfile`、`frontend/.dockerignore` | 构建前端，产物放进 Caddy 镜像 |
| `deploy/docker-compose.yml` | 生产编排 |
| `deploy/docker-compose.dev.yml` | 本地开发只起数据库 |
| `deploy/docker-compose.models.yml` | 后期自部署模型时叠加使用（Phase 0 不启用） |
| `deploy/Caddyfile` | 站点配置 |
| `deploy/.env.example` | 环境变量模板；真实的 `deploy/.env` 不入库 |
| `deploy/scripts/backup.sh`、`restore.sh`、`upgrade.sh`、`rollback.sh`、`watchdog.sh` | 运维脚本（以运维账号 `deploy` 执行；`restore.sh` 的覆盖恢复需要 sudo） |
| `deploy/systemd/*.service`、`*.timer` | 宿主机定时备份、容器看门狗 |

所有 `docker compose` 命令都在 `deploy/` 目录下执行，Compose 会自动读取同目录的 `.env` 做变量替换。

---

## 3. 镜像

### 3.1 后端镜像

```dockerfile
# syntax=docker/dockerfile:1
# backend/Dockerfile —— api、worker、migrate 共用；靠启动命令区分
ARG PYTHON_VERSION=3.12

FROM python:${PYTHON_VERSION}-slim-bookworm AS builder
# uv 镜像上线前固定到具体版本号（以 uv 官方 Docker 说明为准）
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0
WORKDIR /app
# 先只装依赖：源码改动时这一层走缓存
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project --no-dev
COPY . /app
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev

FROM python:${PYTHON_VERSION}-slim-bookworm AS runtime
# ffmpeg：录音转码；tini：作为 PID 1 转发信号，保证优雅退出
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg tini \
 && rm -rf /var/lib/apt/lists/*
RUN groupadd --system --gid 10001 cicada \
 && useradd --system --uid 10001 --gid cicada --home-dir /app --shell /usr/sbin/nologin cicada \
 && mkdir -p /data/files \
 && chown -R cicada:cicada /data
COPY --from=builder --chown=cicada:cicada /app /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    CICADA_DATA_DIR=/data
WORKDIR /app
USER cicada
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["cicada", "serve"]
```

- 构建阶段和运行阶段用同一个 Python 基础镜像，`.venv` 里的解释器路径一致，可以直接拷贝。
- 镜像里带 `alembic/` 和 `config/models.yaml`（默认配置）。生产环境用 Compose 把仓库里的 `backend/config/models.yaml` 只读挂进去，改模型配置只需重启，不用重新构建。模型配置仍然只有这一份，符合共用约定第 4.4 节。
- 运行用户固定 UID 10001，宿主机的 `files/` 目录要给这个 UID 写权限（见第 7 节第 5 步）。

```
# backend/.dockerignore
.venv/
**/__pycache__/
.pytest_cache/
.mypy_cache/
.ruff_cache/
tests/
.env
.env.*
```

### 3.2 前端 + Caddy 镜像

```dockerfile
# syntax=docker/dockerfile:1
# frontend/Dockerfile —— 构建前端，产物放进 Caddy 镜像
FROM node:22-bookworm-slim AS build
ENV PNPM_HOME=/pnpm \
    PATH=/pnpm:$PATH
# pnpm 版本由 package.json 的 packageManager 字段决定（接入脚手架时写上）
RUN corepack enable
WORKDIR /app
COPY package.json pnpm-lock.yaml ./
RUN --mount=type=cache,id=pnpm,target=/pnpm/store \
    pnpm install --frozen-lockfile
COPY . .
RUN pnpm build

# Caddy 镜像上线前固定到具体版本（以 Caddy 官方镜像说明为准）
FROM caddy:2-alpine
COPY --from=build /app/dist /srv
```

```
# frontend/.dockerignore
node_modules/
dist/
coverage/
.env
.env.*
```

`Caddyfile` 不打进镜像，由 Compose 挂载，改配置后 `docker compose restart caddy` 即可生效。

### 3.3 镜像标签

- 两个自建镜像都用 `${CICADA_VERSION}` 作标签，升级时取 git 短提交号（如 `cicada-backend:3f2a91c`），旧镜像留在本机，回滚时直接切回旧标签。
- 在服务器上直接构建（Phase 0 只有一台机器，不需要镜像仓库）。大陆服务器拉取 Docker Hub、PyPI、npm 慢或失败时的处理见第 7.1 节。

---

## 4. docker-compose.yml

```yaml
# deploy/docker-compose.yml
name: cicada

x-logging: &logging
  driver: json-file
  options:
    max-size: "10m"
    max-file: "5"

x-backend: &backend
  image: cicada-backend:${CICADA_VERSION:-latest}
  build:
    context: ../backend
  environment: &backend-env
    CICADA_DATABASE_URL: postgresql+asyncpg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@db:5432/${POSTGRES_DB}
    CICADA_DATA_DIR: /data
    CICADA_PUBLIC_ORIGIN: https://${CICADA_DOMAIN}
    CICADA_LOG_LEVEL: ${CICADA_LOG_LEVEL:-INFO}
    CICADA_JWT_SECRET: ${CICADA_JWT_SECRET:-}
    CICADA_VAPID_SUBJECT: ${CICADA_VAPID_SUBJECT}
    DEEPSEEK_API_KEY: ${DEEPSEEK_API_KEY}
    SILICONFLOW_API_KEY: ${SILICONFLOW_API_KEY}
    VOLC_ASR_API_KEY: ${VOLC_ASR_API_KEY:-}
    VOLC_ASR_APP_ID: ${VOLC_ASR_APP_ID:-}
    VOLC_ASR_ACCESS_TOKEN: ${VOLC_ASR_ACCESS_TOKEN:-}
  volumes:
    - ${CICADA_DATA_ROOT}/files:/data/files
    - ../backend/config/models.yaml:/app/config/models.yaml:ro
  networks: [backend]
  logging: *logging

services:
  db:
    image: pgvector/pgvector:pg16
    restart: unless-stopped
    environment:
      POSTGRES_DB: ${POSTGRES_DB}
      POSTGRES_USER: ${POSTGRES_USER}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
    command:
      - postgres
      - -c
      - shared_buffers=512MB
      - -c
      - effective_cache_size=1536MB
      - -c
      - maintenance_work_mem=256MB
      - -c
      - work_mem=16MB
      - -c
      - max_connections=50
    # pgvector 并行建 HNSW 索引用共享内存，Docker 默认 64MB 不够
    shm_size: 512mb
    volumes:
      - ${CICADA_DATA_ROOT}/postgres:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U $${POSTGRES_USER} -d $${POSTGRES_DB}"]
      interval: 10s
      timeout: 5s
      retries: 10
    networks: [backend]
    logging: *logging
    mem_limit: 1536m

  migrate:
    <<: *backend
    command: ["cicada", "migrate"]
    restart: "no"
    depends_on:
      db:
        condition: service_healthy

  api:
    <<: *backend
    command: ["cicada", "serve", "--host", "0.0.0.0", "--port", "8000"]
    environment:
      <<: *backend-env
      # uvicorn 只信任 Caddy 发来的 X-Forwarded-For（鉴权与安全文档 5.5 节）
      FORWARDED_ALLOW_IPS: 172.30.0.10
    restart: unless-stopped
    depends_on:
      migrate:
        condition: service_completed_successfully
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/ready', timeout=3)"]
      interval: 30s
      timeout: 5s
      retries: 3
      start_period: 20s
    stop_grace_period: 15s
    networks: [edge, backend]
    mem_limit: 1g

  worker:
    <<: *backend
    command: ["cicada", "worker"]
    restart: unless-stopped
    depends_on:
      migrate:
        condition: service_completed_successfully
    healthcheck:
      test: ["CMD", "cicada", "healthcheck", "--worker"]
      interval: 60s
      timeout: 10s
      retries: 3
      start_period: 30s
    # 给正在执行的任务留时间收尾（平台层文档的优雅退出）
    stop_grace_period: 60s
    mem_limit: 1536m

  caddy:
    image: cicada-web:${CICADA_VERSION:-latest}
    build:
      context: ../frontend
    restart: unless-stopped
    environment:
      CICADA_DOMAIN: ${CICADA_DOMAIN}
      ACME_EMAIL: ${ACME_EMAIL}
    ports:
      - "80:80"
      - "443:443"
      - "443:443/udp"
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - ${CICADA_DATA_ROOT}/caddy/data:/data
      - ${CICADA_DATA_ROOT}/caddy/config:/config
    depends_on:
      api:
        condition: service_healthy
    networks:
      edge:
        ipv4_address: 172.30.0.10
    logging: *logging
    mem_limit: 256m

networks:
  edge:
    ipam:
      config:
        - subnet: 172.30.0.0/24
  backend: {}
```

要点：

- **启动顺序**：db 健康 → migrate 跑完（`cicada migrate` 即 `alembic upgrade head`，幂等）→ api、worker 启动 → api 健康后 caddy 启动。每次 `docker compose up -d` 都会重新跑一次 migrate，没有新迁移时立即退出。
- **迁移只在 migrate 容器里执行**，api 和 worker 启动时不跑迁移，避免两个进程同时迁移。数据库里的唤醒触发器（总方案 §4.9）也随迁移创建。
- **环境变量最小化**：容器只拿到自己需要的变量，`.env` 里的备份配置不传进容器。变量名以平台层文档的 `Settings` 为准（见待定问题 2）。
- **Caddy 固定 IP**：`172.30.0.10`，api 的 `FORWARDED_ALLOW_IPS` 只信任它（uvicorn 默认读取这个环境变量，以 uvicorn 文档为准）。这个网段如果和宿主机已有网段冲突，两处一起改。
- **健康检查**：api 调 `GET /api/v1/health/ready`（平台层定义，不需要登录，检查数据库可用）；worker 没有 HTTP 端口，用 `cicada healthcheck --worker` 检查（建议实现：查 `pg_stat_activity` 里是否有 worker 的 LISTEN 连接，LISTEN 连接的 `application_name` 是 `cicada-worker-listen`（平台层文档），不需要 worker 定时写心跳，见待定问题 3）。
- **重启策略**：`unless-stopped` 只在进程退出时重启；**容器变成 unhealthy 时 Docker 不会自动重启**，由第 12.2 节的看门狗处理。
- **日志轮转**：每个容器最多 5 个 10 MB 的日志文件。

---

## 5. Caddyfile

安全头的取值来自[鉴权与安全](2026-12-07-identity-security-detailed-design.md)第 6.1 节，那边改了这里同步改。

```caddyfile
# deploy/Caddyfile
{
	email {$ACME_EMAIL}
}

{$CICADA_DOMAIN} {
	# 访问日志输出到 stdout，由 Docker 统一轮转。
	# Caddy 默认会把 Cookie、Authorization 等敏感请求头打码。
	log {
		output stdout
		format json
	}

	# ---- 安全响应头（鉴权与安全文档 6.1 节）----
	header {
		Strict-Transport-Security "max-age=31536000; includeSubDomains"
		X-Content-Type-Options "nosniff"
		Referrer-Policy "same-origin"
		X-Frame-Options "DENY"
		Permissions-Policy "microphone=(self), camera=(self), geolocation=(), payment=(), usb=()"
		Content-Security-Policy "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; worker-src 'self'; manifest-src 'self'; font-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
		-Server
	}

	# ---- 后端接口 ----
	handle /api/* {
		# 上传上限 50 MB，给 multipart 开销留余量
		request_body {
			max_size 60MB
		}
		reverse_proxy api:8000 {
			# 对话的 SSE 流立即转发、不缓冲
			flush_interval -1
		}
	}

	# ---- 前端静态文件 ----
	handle {
		root * /srv
		# 压缩只用于静态文件，不作用于 /api（避免影响 SSE 的逐条转发）
		encode zstd gzip

		# Vite 产物带内容哈希，可以长期缓存
		@hashed path /assets/*
		header @hashed Cache-Control "public, max-age=31536000, immutable"

		# 入口、Service Worker、manifest 每次都要向服务器确认，保证能及时升级
		@revalidate path / /index.html /sw.js /manifest.webmanifest /registerSW.js
		header @revalidate Cache-Control "no-cache"

		# 单页应用：找不到的路径都回退到 index.html
		try_files {path} /index.html
		file_server
	}
}
```

- **证书**：Caddy 自动申请和续期 Let's Encrypt 证书，要求 80 和 443 端口从公网可达、域名已解析到本机。证书存在 `caddy/data`，不需要备份（丢了会重新申请）。
- **SSE**：Caddy 对 `text/event-stream` 响应本身就会立即转发，这里再显式写 `flush_interval -1`；反代默认不设读超时，长时间的流式回答不会被截断。后端会同时带上 `X-Accel-Buffering: no`（鉴权与安全文档 6.2 节）。
- **`/api` 的缓存头**由后端自己设置 `Cache-Control: no-store`，Caddy 不覆盖。
- **文件下载**（`/api/v1/records/{record_id}/file`）的 CSP 由后端设置为 `default-src 'none'; sandbox`。Caddy 的 `header` 指令默认会覆盖同名响应头，所以要实测确认下载接口最终拿到的是后端那条更严格的 CSP；如果被覆盖，把站点级的 CSP 改成用 `?Content-Security-Policy`（只在响应里没有该头时才设置）。这一点列入上线检查。
- **路径名以前端产物为准**：`sw.js`、`manifest.webmanifest`、`registerSW.js` 是 vite-plugin-pwa 的默认文件名，前端文档如果改了名字，这里同步改。

---

## 6. 环境变量

```bash
# deploy/.env.example —— 复制为 .env 后填写；chmod 600，不要提交到 git
# 注释单独成行，不写在值后面（Compose 和 bash 的解析规则略有不同）

# ---- 站点 ----
CICADA_DOMAIN=brain.example.com
# Let's Encrypt 的联系邮箱（证书异常时会收到通知）
ACME_EMAIL=you@example.com
# 宿主机数据根目录
CICADA_DATA_ROOT=/srv/cicada
# 镜像标签；upgrade.sh 会自动改成 git 短提交号
CICADA_VERSION=latest

# ---- 数据库 ----
POSTGRES_DB=cicada
POSTGRES_USER=cicada
# 用 openssl rand -hex 24 生成；只用十六进制字符，拼进连接串不需要转义
POSTGRES_PASSWORD=

# ---- 应用 ----
CICADA_LOG_LEVEL=INFO
# 可留空：首次启动自动生成并存进 settings（鉴权与安全文档 3.4 节）
CICADA_JWT_SECRET=
# Web Push 的联系方式，首次生成 VAPID 密钥时写入
CICADA_VAPID_SUBJECT=mailto:you@example.com

# ---- 模型服务（与 backend/config/models.yaml 里的 ${...} 一一对应）----
DEEPSEEK_API_KEY=
SILICONFLOW_API_KEY=
# 火山引擎新版控制台只填这一个
VOLC_ASR_API_KEY=
# 旧版控制台改填下面两个
VOLC_ASR_APP_ID=
VOLC_ASR_ACCESS_TOKEN=

# ---- 备份（只给宿主机脚本用，不传进容器）----
BACKUP_RETENTION_DAYS=14
# age 公钥（age1 开头）；留空则备份不加密，也不会备份 .env
BACKUP_AGE_RECIPIENT=
# rclone 远端，例如 oss:my-bucket/cicada；留空则不做异地备份
BACKUP_RCLONE_REMOTE=
BACKUP_REMOTE_RETENTION_DAYS=30
# 磁盘使用率超过这个百分比时告警
DISK_ALERT_PERCENT=80
```

| 变量 | 用在哪 | 必填 |
|---|---|---|
| `CICADA_DOMAIN`、`ACME_EMAIL` | caddy；`CICADA_PUBLIC_ORIGIN` 由它拼出 | 是 |
| `CICADA_DATA_ROOT`、`CICADA_VERSION` | Compose 挂载路径、镜像标签 | 有默认值 |
| `POSTGRES_*` | db；拼成 api / worker / migrate 的 `CICADA_DATABASE_URL` | 是 |
| `CICADA_LOG_LEVEL`、`CICADA_JWT_SECRET`、`CICADA_VAPID_SUBJECT` | api、worker | 只有 `CICADA_VAPID_SUBJECT` 必填 |
| `DEEPSEEK_API_KEY`、`SILICONFLOW_API_KEY` | api、worker（经 models.yaml） | 是 |
| `VOLC_ASR_*` | worker（经 models.yaml） | 新版或旧版控制台二选一 |
| `BACKUP_*`、`DISK_ALERT_PERCENT` | 宿主机脚本 | 否 |

生产环境不设置 `CICADA_COOKIE_SECURE`、`CICADA_EXPOSE_API_DOCS`，使用鉴权与安全文档规定的安全默认值。

---

## 7. 首次部署

### 7.1 前置条件

| 项 | 要求 |
|---|---|
| 服务器 | 2 核 4 GB、40 GB SSD 起（第 11 节）；Ubuntu 24.04 LTS 或 Debian 12；装好 Docker Engine 和 Compose 插件（按 Docker 官方文档安装） |
| 域名 | A 记录指向服务器公网 IP。**服务器在中国大陆时，域名必须完成 ICP 备案**，否则云厂商会拦截 80/443 上的网站访问 |
| 端口 | 安全组 / 防火墙放行 80/tcp、443/tcp、443/udp；SSH 端口只对自己的 IP 开放 |
| 模型服务 | DeepSeek API Key；硅基流动 API Key；火山引擎豆包语音开通「大模型录音文件识别（极速版）」（资源 ID `volc.bigasr.auc_turbo`）并拿到 API Key |
| 备份密钥（可选） | 在自己电脑上 `age-keygen -o cicada-backup.key`，私钥离线保管（密码管理器），公钥填进 `.env` |

**大陆服务器的网络问题**（本项目用的是已有的大陆服务器和已备案域名，部署前先处理）：

- 拉 Docker Hub 镜像失败：配置 Docker 的镜像加速（云厂商一般提供），或在别处构建后推到云厂商的私有镜像仓库再拉取。
- 构建时装 Python / npm 依赖慢：uv 和 pnpm 都支持换国内镜像源，通过构建参数或环境变量传入（具体变量名以 uv、pnpm 官方文档为准），不要写死进 Dockerfile。
- **安卓 Chrome 的 Web Push 依赖 FCM**：服务器要能连上 FCM（香港 / 海外服务器可以），手机也要能连上 FCM。手机在大陆网络下基本连不上，推送会收不到，这一半换服务器区域解决不了；iPhone 的推送走 Apple 的服务，在大陆可用。主要用安卓手机时需要备用提醒渠道（总方案 §13）。

### 7.2 步骤

```bash
# 1. 拉代码
sudo mkdir -p /opt/cicada && sudo chown "$USER" /opt/cicada
git clone git@github.com:<你的账号>/cicada.git /opt/cicada
cd /opt/cicada/deploy

# 2. 环境变量
cp .env.example .env && chmod 600 .env
openssl rand -hex 24          # 填进 POSTGRES_PASSWORD
vi .env                       # 填域名、邮箱、各模型服务的 Key

# 3. 数据目录（files/ 要给容器内 UID 10001 写权限；deploy 是第 13 节的运维账号）
sudo mkdir -p /srv/cicada/{postgres,files,caddy/data,caddy/config,backups}
sudo chown 10001:10001 /srv/cicada/files
sudo chown deploy:deploy /srv/cicada/backups   # 备份脚本以运维账号 deploy 运行

# 4. 构建并启动
docker compose build
docker compose up -d
docker compose ps             # migrate 应为 Exited (0)，其余 running / healthy
docker compose logs -f api worker

# 5. 设置登录密码（交互式，鉴权与安全文档定义流程）
docker compose exec api cicada set-password
```

6. 电脑浏览器打开 `https://<域名>`，用刚设的密码登录，确认「记」「问」页面可用。
7. 手机安装成 PWA 并开启推送：
   - **iPhone**（iOS 16.4 及以上）：用 Safari 打开网址 → 分享 → 添加到主屏幕 → **从主屏幕图标打开** → 登录 → 我 → 开启推送 → 允许通知 → 点「测试推送」。必须从主屏幕打开，在 Safari 标签页里没有推送权限。
   - **安卓**：Chrome 打开网址 → 菜单 → 安装应用 → 从桌面图标打开 → 登录 → 我 → 开启推送 → 测试推送。
8. 装备份和看门狗（第 9.4、12.2 节），手动跑一次备份并做一次恢复演练（第 9.5 节）。
9. 在外部探活服务上加一个对 `https://<域名>/api/v1/health/ready` 的监控（第 12.3 节）。

第一次部署完成后，在提醒里给自己建一条 2 分钟后的提醒，确认手机能收到推送；再录一段语音、上传一张图片，确认 worker 加工正常（`docker compose logs worker`）。

---

## 8. 本地开发环境

### 8.1 数据库

```yaml
# deploy/docker-compose.dev.yml —— 本地只起数据库
name: cicada-dev
services:
  db:
    image: pgvector/pgvector:pg16
    environment:
      POSTGRES_DB: cicada
      POSTGRES_USER: cicada
      POSTGRES_PASSWORD: cicada
    ports:
      - "127.0.0.1:5432:5432"
    shm_size: 256mb
    volumes:
      - pgdata-dev:/var/lib/postgresql/data
volumes:
  pgdata-dev: {}
```

```bash
docker compose -f deploy/docker-compose.dev.yml up -d
```

### 8.2 后端

```bash
brew install ffmpeg                       # 录音转码需要
cd backend
uv sync
# 本地配置写在 backend/.env（已被 .gitignore 忽略），读取方式以平台层文档为准：
#   CICADA_DATABASE_URL=postgresql+asyncpg://cicada:cicada@127.0.0.1:5432/cicada
#   CICADA_DATA_DIR=./.data
#   CICADA_PUBLIC_ORIGIN=http://localhost:5173
#   CICADA_COOKIE_SECURE=false
#   CICADA_EXPOSE_API_DOCS=true
#   DEEPSEEK_API_KEY=... 等
uv run cicada migrate
uv run cicada set-password
uv run cicada serve --reload              # 终端 1：API，热重载
uv run cicada worker                      # 终端 2：worker
```

### 8.3 前端

```ts
// frontend/vite.config.ts 中的开发代理（其余配置见前端文档）
server: {
  proxy: {
    '/api': { target: 'http://127.0.0.1:8000' },
  },
},
```

```bash
cd frontend && pnpm dev                   # 打开 http://localhost:5173
```

- 前端和 `/api` 经 Vite 代理同源，Cookie 和 CSRF 头的行为与生产一致；`CICADA_PUBLIC_ORIGIN` 要设成 Vite 的地址，否则 `Origin` 校验不通过。
- SSE 经 Vite 代理可以正常逐条转发；如果发现整段返回，检查是否加了压缩中间件。

### 8.4 本地测试推送

- `http://localhost` 被浏览器视为安全上下文，**电脑上的 Chrome / Edge 可以直接测 Service Worker 和 Web Push**（vite-plugin-pwa 需要开启开发模式下的 Service Worker，见前端文档）。
- **手机上测不了 localhost**。iPhone 测推送必须是 HTTPS 域名并添加到主屏幕。做法二选一：部署一个测试环境到服务器（另一个 Compose 项目名和子域名）；或用内网穿透工具临时给本机一个 HTTPS 地址（例如 cloudflared 的临时隧道，用法以其官方文档为准）。

---

## 9. 备份与恢复

### 9.1 由谁触发：宿主机定时器（建议）

| 方案 | 结论 |
|---|---|
| **宿主机 systemd timer 运行 `backup.sh`（采用）** | 应用坏了也能备份；`pg_dump` 直接用 db 容器里的，版本天然匹配；加密公钥和 rclone 凭据留在宿主机，不进容器 |
| worker 执行 `platform.backup` 任务 | worker 镜像要另装 PostgreSQL 16 客户端，还要拿到加密和异地存储的凭据；应用故障时备份也停了 |

所以共用约定里的 `platform.backup` 任务类型在 Phase 0 不使用。建议备份脚本成功后调用 `cicada backup-status record` 把结果写进 `settings`，让「我」页面能显示最近一次备份时间（见待定问题 4）。

### 9.2 备份内容

| 内容 | 方式 | 说明 |
|---|---|---|
| 数据库 | `pg_dump -Fc`（自定义格式） | 先导出数据库 |
| 上传的文件 | `tar` 打包 `files/` | 在数据库之后打包：导出后新上传的文件只是多出的孤儿文件，不会出现「记录在、文件丢了」 |
| `backend/config/models.yaml` | 复制 | 已在 git 里，顺带备份本机改动 |
| `deploy/.env` | 只在开启加密时复制 | 含各种密钥；不加密时不备份 |
| Caddy 证书 | 不备份 | 丢了会自动重新申请 |

### 9.3 backup.sh

```bash
#!/usr/bin/env bash
# deploy/scripts/backup.sh —— 每日备份。由 systemd timer 调用，也可以手动执行。
set -euo pipefail
cd "$(dirname "$0")/.."                           # 进入 deploy/
set -a; source ./.env; set +a

STAMP=$(date -u +%Y%m%dT%H%M%SZ)
DEST="${CICADA_DATA_ROOT}/backups"
WORK=$(mktemp -d "${DEST}/.tmp-${STAMP}-XXXX")
trap 'rm -rf "$WORK"' EXIT

# 1. 数据库
docker compose exec -T db pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > "$WORK/db.dump"
# 校验导出文件能被 pg_restore 读出目录
docker compose exec -T db pg_restore --list < "$WORK/db.dump" > /dev/null

# 2. 文件（在数据库之后）
tar -C "$CICADA_DATA_ROOT" -cf "$WORK/files.tar" files

# 3. 配置
cp ../backend/config/models.yaml "$WORK/models.yaml"

# 4. 打包；有公钥就加密，并带上 .env
if [[ -n "${BACKUP_AGE_RECIPIENT:-}" ]]; then
  cp ./.env "$WORK/env"
  OUT="$DEST/cicada-${STAMP}.tar.gz.age"
  tar -C "$WORK" -cz . | age -r "$BACKUP_AGE_RECIPIENT" > "$OUT"
else
  OUT="$DEST/cicada-${STAMP}.tar.gz"
  tar -C "$WORK" -czf "$OUT" .
fi
chmod 600 "$OUT"

# 5. 本地只保留最近 N 天
find "$DEST" -maxdepth 1 -name 'cicada-*.tar.gz*' -mtime +"${BACKUP_RETENTION_DAYS:-14}" -delete

# 6. 异地（可选）
if [[ -n "${BACKUP_RCLONE_REMOTE:-}" ]]; then
  rclone copy "$OUT" "$BACKUP_RCLONE_REMOTE"
  rclone delete "$BACKUP_RCLONE_REMOTE" --min-age "${BACKUP_REMOTE_RETENTION_DAYS:-30}d" --include 'cicada-*'
fi

# 7. 记录结果、顺带检查磁盘（命令见待定问题 3、4）
SIZE=$(stat -c %s "$OUT")
docker compose exec -T api cicada backup-status record --file "$(basename "$OUT")" --bytes "$SIZE" || true
USED=$(df --output=pcent "$CICADA_DATA_ROOT" | tail -1 | tr -dc '0-9')
if (( USED >= ${DISK_ALERT_PERCENT:-80} )); then
  docker compose exec -T api cicada notify --title "磁盘使用 ${USED}%" --body "数据目录 ${CICADA_DATA_ROOT} 空间不足" || true
fi
echo "备份完成：$OUT（${SIZE} 字节）"
```

- 依赖：宿主机装 `age`（加密时）、`rclone`（异地时）。rclone 的远端用 `rclone config` 配置，凭据存在 rclone 自己的配置文件里，权限 600。
- 没有加密私钥就无法恢复加密备份。私钥只放在服务器以外的地方。

### 9.4 定时与失败告警

```ini
# /etc/systemd/system/cicada-backup.service
[Unit]
Description=Cicada daily backup
After=docker.service network-online.target
Wants=network-online.target
OnFailure=cicada-alert@%n.service

[Service]
Type=oneshot
# 运维账号需要在 docker 组里
User=deploy
WorkingDirectory=/opt/cicada/deploy
ExecStart=/opt/cicada/deploy/scripts/backup.sh
```

```ini
# /etc/systemd/system/cicada-backup.timer
[Unit]
Description=Run Cicada backup daily

[Timer]
OnCalendar=*-*-* 03:30:00 Asia/Shanghai
RandomizedDelaySec=10m
# 关机错过的那次，开机后补跑
Persistent=true

[Install]
WantedBy=timers.target
```

```ini
# /etc/systemd/system/cicada-alert@.service —— 任何 cicada 单元失败时发推送给自己
[Unit]
Description=Cicada alert for %i

[Service]
Type=oneshot
User=deploy
WorkingDirectory=/opt/cicada/deploy
ExecStart=/usr/bin/docker compose exec -T api cicada notify --title "运维告警" --body "%i 执行失败，请查看 journalctl -u %i"
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now cicada-backup.timer
systemctl list-timers cicada-backup.timer       # 确认下次执行时间
sudo systemctl start cicada-backup.service      # 立刻跑一次
```

告警走 Web Push 发给自己，前提是 api 还活着；api 本身挂掉由外部探活告警兜底（第 12.3 节）。

### 9.5 恢复

```bash
#!/usr/bin/env bash
# deploy/scripts/restore.sh <备份文件> [--drill]
#   不带 --drill：覆盖恢复到当前环境（会停服务）
#   带 --drill：恢复到一个临时数据库容器里核对数据，不影响线上
#   解密需要设置 AGE_IDENTITY=/path/to/cicada-backup.key
#   覆盖恢复要改文件属主，用 sudo -E 执行
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; source ./.env; set +a
SRC="$1"; MODE="${2:-}"
WORK=$(mktemp -d); trap 'rm -rf "$WORK"' EXIT

if [[ "$SRC" == *.age ]]; then
  age -d -i "${AGE_IDENTITY:?需要设置 AGE_IDENTITY}" "$SRC" | tar -xz -C "$WORK"
else
  tar -xzf "$SRC" -C "$WORK"
fi

if [[ "$MODE" == "--drill" ]]; then
  NAME="cicada-drill-$$"
  docker run -d --rm --name "$NAME" -e POSTGRES_PASSWORD=drill pgvector/pgvector:pg16 > /dev/null
  trap 'docker rm -f "$NAME" > /dev/null; rm -rf "$WORK"' EXIT
  until docker exec "$NAME" pg_isready -U postgres > /dev/null 2>&1; do sleep 1; done
  docker exec -i "$NAME" createdb -U postgres cicada
  docker exec -i "$NAME" pg_restore -U postgres -d cicada --no-owner < "$WORK/db.dump"
  docker exec -i "$NAME" psql -U postgres -d cicada -c \
    "select (select count(*) from records) as records,
            (select count(*) from chunks) as chunks,
            (select count(*) from reminders) as reminders,
            (select max(created_at) from records) as latest_record;"
  echo "文件数：$(tar -tf "$WORK/files.tar" | grep -vc '/$')"
  exit 0
fi

read -r -p "将覆盖当前数据库和文件，输入 yes 继续：" ok; [[ "$ok" == "yes" ]]
docker compose stop caddy api worker
docker compose exec -T db dropdb -U "$POSTGRES_USER" --if-exists --force "$POSTGRES_DB"
docker compose exec -T db createdb -U "$POSTGRES_USER" -O "$POSTGRES_USER" "$POSTGRES_DB"
docker compose exec -T db pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner < "$WORK/db.dump"
# 文件：先解到旁边，再整体替换，失败时旧目录还在
mkdir -p "$CICADA_DATA_ROOT/files.restore"
tar -xf "$WORK/files.tar" -C "$CICADA_DATA_ROOT/files.restore"
mv "$CICADA_DATA_ROOT/files" "$CICADA_DATA_ROOT/files.old.$(date +%s)"
mv "$CICADA_DATA_ROOT/files.restore/files" "$CICADA_DATA_ROOT/files"
rmdir "$CICADA_DATA_ROOT/files.restore"
chown -R 10001:10001 "$CICADA_DATA_ROOT/files"
docker compose up -d
echo "恢复完成。确认无误后删除 $CICADA_DATA_ROOT/files.old.*"
```

- 换服务器恢复：在新机器上按第 7.2 节做到第 3 步（用备份里的 `env` 作为 `.env`），`docker compose up -d db`，再执行 `restore.sh`。JWT 密钥和 VAPID 密钥都在数据库的 `settings` 里，恢复后已登录的设备和推送订阅继续有效（JWT 密钥由环境变量指定时除外）。
- **演练**：每月一次，`./scripts/restore.sh <最近的备份> --drill`，看记录数、最新记录时间是否合理。演练不碰线上数据。建议把演练也做成每月的 systemd timer，失败走同一个告警。

---

## 10. 升级与回滚

### 10.1 升级

```bash
#!/usr/bin/env bash
# deploy/scripts/upgrade.sh —— 备份 → 拉代码 → 构建 → 迁移 → 重启
set -euo pipefail
cd "$(dirname "$0")/.."
./scripts/backup.sh
PREV=$(grep '^CICADA_VERSION=' .env | cut -d= -f2)
git -C .. pull --ff-only
NEXT=$(git -C .. rev-parse --short HEAD)
sed -i "s/^CICADA_VERSION=.*/CICADA_VERSION=${NEXT}/" .env
echo "$(date -Iseconds) ${PREV} -> ${NEXT}" >> .release-history
docker compose build
docker compose up -d                  # migrate 先跑，api / worker 随后用新镜像重建
docker compose ps
echo "已升级到 ${NEXT}；回滚：./scripts/rollback.sh ${PREV}"
```

`.release-history` 只在服务器本地，记录每次升级前后的版本，方便回滚时找到上一个标签（加入 `.gitignore`）。

### 10.2 回滚

```bash
# deploy/scripts/rollback.sh <旧版本标签>
set -euo pipefail
cd "$(dirname "$0")/.."
sed -i "s/^CICADA_VERSION=.*/CICADA_VERSION=$1/" .env
docker compose up -d --no-build
```

回滚只换代码，不回退数据库。为此**迁移必须向前兼容上一个版本**：

- 加列、加表、加索引可以直接做；删列、改名、改类型分两次发布：第一次让新代码不再使用旧列，第二次再删。
- 如果某次发布确实包含不兼容的迁移，在提交说明里写明「不可直接回滚」，回滚时改用 `restore.sh` 恢复升级前那份备份（`upgrade.sh` 第一步已自动备份）。
- 不依赖 Alembic 的 downgrade。

旧镜像保留最近 5 个版本，更早的手动清理：`docker image ls cicada-backend`，再 `docker image rm cicada-backend:<标签>`。

---

## 11. 资源规格

| 规格 | 适用 | 说明 |
|---|---|---|
| 2 核 4 GB、40 GB SSD | Phase 0–2 单人使用（推荐） | 按第 4 节的内存上限分配 |
| 2 核 2 GB | 最低 | `shared_buffers` 降到 256MB、`effective_cache_size` 降到 768MB，worker 并发调低 |

内存预算（4 GB 机器）：db 约 1–1.5 GB，worker 0.5–1.5 GB（PDF 渲染、ffmpeg、jieba 词典），api 0.3–1 GB，caddy 约 50 MB，系统和 Docker 约 0.5 GB。

磁盘增长估算（每天 30 条记录、5 张图、10 分钟语音）：

| 部分 | 一年 |
|---|---|
| 数据库（记录、分块、1024 维向量及 HNSW 索引、会话、事件） | 1–2 GB |
| 文件（压缩后的图片、Ogg Opus 录音、PDF） | 3–6 GB |
| 本地备份（14 份） | 约为上面两项之和的 10 倍，是磁盘大头 |

本地备份占用最多。磁盘紧张时先把 `BACKUP_RETENTION_DAYS` 调小并开启异地备份，而不是扩容。

---

## 12. 监控与告警

### 12.1 日志

```bash
docker compose logs -f api worker                     # 实时
docker compose logs --since 1h worker                 # 最近一小时
# 后端日志是 JSON，按请求 id 过滤（字段名以平台层文档为准）
docker compose logs --no-log-prefix api | jq -c 'select(.request_id=="<id>")'
journalctl -u cicada-backup.service                   # 备份记录
```

日志轮转由第 4 节的 `json-file` 配置负责，每个容器最多约 50 MB。宿主机的 journald 保持系统默认上限。

### 12.2 容器看门狗（事件驱动）

Docker 不会自动重启 unhealthy 的容器。用一个常驻的小服务订阅 Docker 的健康状态事件，变成 unhealthy 时重启容器并告警。它阻塞在 `docker events` 上，不定时轮询：

```bash
#!/usr/bin/env bash
# deploy/scripts/watchdog.sh —— 由 cicada-watchdog.service 常驻运行
set -euo pipefail
cd "$(dirname "$0")/.."
docker events \
  --filter 'type=container' \
  --filter 'event=health_status: unhealthy' \
  --filter 'label=com.docker.compose.project=cicada' \
  --format '{{.Actor.Attributes.name}}' |
while read -r name; do
  echo "$(date -Iseconds) ${name} unhealthy，重启"
  docker restart "$name"
  docker compose exec -T api cicada notify --title "容器已重启" --body "${name} 健康检查失败，已自动重启" || true
done
```

```ini
# /etc/systemd/system/cicada-watchdog.service
[Unit]
Description=Cicada container watchdog
After=docker.service
Requires=docker.service

[Service]
User=deploy
ExecStart=/opt/cicada/deploy/scripts/watchdog.sh
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

`docker events` 的过滤写法以 Docker 官方文档为准，上线前用 `docker kill --signal=STOP <容器>` 之类的办法实测一次能否触发。

### 12.3 外部探活

服务器内部的告警依赖 api 活着。再加一个服务器外部的探活：用云厂商的拨测或任意在线监控服务，每 5 分钟请求 `https://<域名>/api/v1/health/ready`，失败时发短信或邮件。同时检查证书到期时间（大多数探活服务都带这一项），Caddy 自动续期失败时能提前发现。

### 12.4 告警汇总

| 情况 | 谁发现 | 怎么通知 |
|---|---|---|
| 容器 unhealthy | 看门狗 | 自动重启 + Web Push |
| 进程崩溃退出 | Docker 重启策略 | 自动重启（频繁重启会让健康检查失败，再由看门狗告警） |
| 备份失败 | systemd `OnFailure` | Web Push |
| 磁盘使用超过阈值 | 每日备份脚本顺带检查 | Web Push |
| 整站不可用、证书将到期 | 外部探活 | 短信 / 邮件 |
| 模型服务的密钥失效、模型下线 | 平台层启动检查、模型层调用错误 | 日志 +「我」页面（模型层文档） |

---

## 13. 主机加固

- **SSH**：只允许密钥登录（`PasswordAuthentication no`）、禁止 root 登录（`PermitRootLogin no`）；安全组只对自己的 IP 开放 SSH 端口。可选装 fail2ban。
- **运维账号**：单独建一个 `deploy` 账号加入 `docker` 组，日常操作用它。加入 docker 组等同于 root 权限，这个账号的私钥要和 root 一样保管。
- **防火墙**：云安全组为主，默认拒绝入站，只放行 SSH（限 IP）、80/tcp、443/tcp、443/udp。**注意 Docker 映射的端口会绕过 ufw 规则**；本方案只有 Caddy 映射 80/443，本来就要对外，数据库不映射端口，所以不受影响。以后新增服务不要随手加 `ports:`。
- **系统更新**：开启 unattended-upgrades（Ubuntu / Debian）自动安装安全更新。
- **密钥文件**：`deploy/.env` 权限 600、属主 `deploy`；rclone 配置权限 600；备份私钥不放在服务器上。
- **镜像更新**：基础镜像的安全更新随每次升级重新构建获得；长时间不升级时，每月至少重新构建一次（`docker compose build --pull && docker compose up -d`）。

---

## 14. 后期自部署模型

对应总方案 §5.4。自部署的服务用单独的 Compose 文件叠加，应用侧只改 `models.yaml`：

```yaml
# deploy/docker-compose.models.yml —— 叠加使用：
#   docker compose -f docker-compose.yml -f docker-compose.models.yml up -d
services:
  # 嵌入，方案 A：只有 CPU，用 Qwen3-Embedding-0.6B（1024 维）
  # 镜像版本和启动参数以 text-embeddings-inference 官方文档为准，并确认该版本支持 Qwen3-Embedding
  embed:
    image: ghcr.io/huggingface/text-embeddings-inference:<cpu 版本标签>
    command: ["--model-id", "Qwen/Qwen3-Embedding-0.6B"]
    volumes:
      - ${CICADA_DATA_ROOT}/models/embed:/data
    networks: [backend]
    restart: unless-stopped
    logging:
      driver: json-file
      options: { max-size: "10m", max-file: "3" }

  # 嵌入，方案 B：有 GPU，用与线上相同的 Qwen3-Embedding-8B，向量不用重算
  # embed:
  #   image: vllm/vllm-openai:<版本>      # 嵌入模式的启动参数以 vLLM 官方文档为准
  #   command: ["--model", "Qwen/Qwen3-Embedding-8B"]
  #   volumes: ["${CICADA_DATA_ROOT}/models/embed:/root/.cache/huggingface"]
  #   networks: [backend]
  #   deploy:
  #     resources:
  #       reservations:
  #         devices: [{ driver: nvidia, count: 1, capabilities: [gpu] }]

  # 语音：SenseVoice / FunASR 的服务镜像和启动方式以其官方仓库为准；
  # 需要模型层新增 openai-transcriptions 适配器（总方案 §5.4）
```

切换步骤（以嵌入为例）：

1. 准备权重：国内服务器从 Hugging Face 下载慢时，用 ModelScope 或镜像站（以各自文档为准），放进 `${CICADA_DATA_ROOT}/models/`。
2. `docker compose -f docker-compose.yml -f docker-compose.models.yml up -d embed`，在 backend 网络里用 `curl` 调一次 `/v1/embeddings` 确认可用（服务端口以所用镜像为准，TEI 默认 80）。
3. 在 `backend/config/models.yaml` 里新增 provider（如 `local-embed: { api: openai-completions, base_url: http://embed:80/v1 }`），把 `embedding` 角色指过去。
4. `docker compose up -d api worker` 让配置生效（以后所有 compose 命令都带上两个 `-f`，或写进 `COMPOSE_FILE` 环境变量）。
5. 换了模型（方案 A）时执行 `docker compose exec api cicada reindex`，worker 分批重算向量；同一个模型（方案 B）不用重算。
6. 确认后从 `.env` 和 `models.yaml` 里去掉 `SILICONFLOW_API_KEY`。

**对话模型**需要多卡 GPU，通常不会和应用在同一台机器上：在 GPU 服务器上用 vLLM / SGLang 起 OpenAI 兼容服务，开启 API Key 校验，只通过内网或 WireGuard 之类的私有隧道访问，`models.yaml` 里的 `base_url` 指向它。上线前确认推理框架支持 V4 的提示编码、思考和工具调用解析（总方案 §5.4）。

---

## 15. 运维速查

| 要做的事 | 命令（在 `/opt/cicada/deploy` 下） |
|---|---|
| 看状态 | `docker compose ps` |
| 看日志 | `docker compose logs -f api worker` |
| 重启某个服务 | `docker compose restart worker` |
| 改了 `models.yaml` | `docker compose up -d --force-recreate api worker` |
| 改了 `Caddyfile` | `docker compose restart caddy` |
| 改了 `.env` | `docker compose up -d`（变化的容器会重建） |
| 进数据库 | `docker compose exec db psql -U cicada -d cicada` |
| 重设密码 | `docker compose exec api cicada set-password` |
| 手动备份 | `./scripts/backup.sh` |
| 恢复演练 | `AGE_IDENTITY=~/cicada-backup.key ./scripts/restore.sh <文件> --drill` |
| 升级 / 回滚 | `./scripts/upgrade.sh` / `./scripts/rollback.sh <标签>` |
| 换嵌入模型后重算 | `docker compose exec api cicada reindex` |

---

## 16. 上线检查清单

- [ ] `docker compose ps`：migrate `Exited (0)`，api、worker、db healthy，caddy running。
- [ ] `curl -I https://<域名>`：证书有效，响应里有第 5 节的全部安全头，没有 `Server` 头。
- [ ] 下载一个原文件，确认响应的 CSP 是后端设置的 `default-src 'none'; sandbox`（第 5 节说明）。
- [ ] 在「问」页面提问，回答逐字出现（SSE 没有被缓冲）。
- [ ] 上传一个 55 MB 的文件被拒绝（后端返回 `FILE_TOO_LARGE`；超过 60 MB 时由 Caddy 直接拒绝）。
- [ ] 手机 PWA 收到测试推送和一条真实提醒。
- [ ] 备份 timer 已启用，手动备份成功，恢复演练的数字合理。
- [ ] 看门狗服务在运行；外部探活已配置。
- [ ] 从公网扫描端口，只开放 80、443（以及限 IP 的 SSH）。

---

## 17. 待定问题

> 2026-12-07 交叉核对后：本节中涉及跨文档约定的条目，已在[详细设计索引与共用约定第 10 节](2026-12-07-detailed-design-index.md#10-汇总后已统一的决定)统一；用户已确认的决定见该文第 11 节。两处都没有提到的条目，按本节写的默认做法执行。

1. **健康检查接口**：本文按鉴权与安全文档的写法用 `GET /api/v1/health`（不需要登录，只返回 ok），最终以平台层文档为准。
2. **环境变量名**：本文使用 `CICADA_DATABASE_URL`、`CICADA_DATA_DIR`、`CICADA_PUBLIC_ORIGIN`、`CICADA_LOG_LEVEL`、`CICADA_JWT_SECRET`、`CICADA_VAPID_SUBJECT`，需要和平台层 `Settings`、提醒与推送文档（VAPID subject 的来源）对齐。
3. **新增的 CLI 命令**：`cicada healthcheck worker`（检查 worker 的 LISTEN 连接，供 Docker 健康检查）、`cicada notify --title --body`（给自己发一条推送，供运维告警）。需要平台层文档的 CLI 清单收录；`notify` 的推送载荷需要提醒与推送文档定一个 `data.kind`（如 `ops`）。
4. **备份由宿主机执行**：建议把共用约定里的 `platform.backup` 任务类型标为「不使用」，改为新增 `settings` 键 `platform.backup.last_success_at`（`{at, file, bytes}`）和命令 `cicada backup-status record`，供「我」页面显示最近一次备份。这会改动共用约定第 2、4.1 节，需要确认。
5. **文件下载的 CSP 叠加**：Caddy 站点级 CSP 是否会覆盖后端给下载接口设的更严格 CSP，要实测；可能需要改成 `?Content-Security-Policy` 写法。
6. **服务器区域**（已定：用已有的大陆服务器和已备案域名；以下为当初的比较）：大陆服务器需要 ICP 备案，服务器在大陆时也连不上 FCM。香港 / 海外服务器调用 DeepSeek、火山引擎、硅基流动都正常。更正：安卓手机本身在大陆网络下也连不上 FCM，这一点换服务器区域解决不了，用安卓手机时需要备用提醒渠道。
7. **镜像从哪里构建**：Phase 0 默认在服务器上直接构建。如果服务器拉不动 Docker Hub、PyPI、npm，改为在本地或 CI 构建后推到云厂商私有镜像仓库，Compose 改为只拉取镜像。
8. **告警渠道**：目前只有 Web Push（服务器内部）和外部探活（短信 / 邮件）。是否需要飞书 / 企业微信机器人作为第二渠道，等实际使用后再定。
