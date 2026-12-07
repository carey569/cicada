# frontend/Dockerfile —— 构建前端，产物放进 Caddy 镜像（cicada-web）
# 不写 "# syntax=docker/dockerfile:1"：那一行会让 BuildKit 去 Docker Hub 拉解析器镜像，大陆服务器拉不动；
# Docker 23 及以上内置的解析器已支持 RUN --mount。
#
# 构建参数（由 deploy/docker-compose.yml 从 deploy/.env 传入；默认都是官方源）：
#   DOCKERHUB_PREFIX  Docker Hub 镜像前缀，末尾带斜杠，例如 docker.m.daocloud.io/
#   NPM_REGISTRY      npm 源（corepack 下载 pnpm、pnpm 装依赖都用它），例如 https://registry.npmmirror.com
#   APP_VERSION       写进 VITE_APP_VERSION，「我」页面显示；Compose 传 CICADA_VERSION
# Caddyfile 不打进镜像，由 Compose 挂载。
ARG DOCKERHUB_PREFIX=""
ARG NODE_VERSION=22
# Caddy 上线前固定到具体版本（以 Caddy 官方镜像说明为准）
ARG CADDY_VERSION=2

FROM ${DOCKERHUB_PREFIX}library/node:${NODE_VERSION}-bookworm-slim AS build
ARG NPM_REGISTRY=""
ARG APP_VERSION=""
ENV PNPM_HOME=/pnpm \
    PATH=/pnpm:$PATH \
    COREPACK_ENABLE_DOWNLOAD_PROMPT=0
# pnpm 版本由 package.json 的 packageManager 字段决定
RUN corepack enable
WORKDIR /app
COPY package.json pnpm-lock.yaml ./
RUN --mount=type=cache,id=pnpm,target=/pnpm/store \
    if [ -n "${NPM_REGISTRY}" ]; then \
      export COREPACK_NPM_REGISTRY="${NPM_REGISTRY}" npm_config_registry="${NPM_REGISTRY}"; \
    fi \
 && pnpm install --frozen-lockfile
COPY . .
RUN VITE_APP_VERSION="${APP_VERSION}" pnpm build

FROM ${DOCKERHUB_PREFIX}library/caddy:${CADDY_VERSION}-alpine
COPY --from=build /app/dist /srv
