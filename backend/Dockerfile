# backend/Dockerfile —— api、worker、migrate 共用一个镜像，靠启动命令区分
# 不写 "# syntax=docker/dockerfile:1"：那一行会让 BuildKit 去 Docker Hub 拉解析器镜像，大陆服务器拉不动；
# Docker 23 及以上内置的解析器已支持 RUN --mount。
#
# 构建参数（由 deploy/docker-compose.yml 从 deploy/.env 传入；默认都是官方源）：
#   DOCKERHUB_PREFIX  Docker Hub 镜像前缀，末尾带斜杠，例如 docker.m.daocloud.io/
#   PYPI_INDEX_URL    PyPI 源，例如 https://mirrors.aliyun.com/pypi/simple/
#   APT_MIRROR        Debian 软件源主机名，例如 mirrors.aliyun.com
#   UV_VERSION        uv 的版本，与 pyproject.toml 里 uv_build 的版本范围一致
ARG DOCKERHUB_PREFIX=""
ARG PYTHON_VERSION=3.12

# ---- 构建阶段：用 uv 按 uv.lock 装依赖 ----
FROM ${DOCKERHUB_PREFIX}library/python:${PYTHON_VERSION}-slim-bookworm AS builder
ARG PYPI_INDEX_URL=""
ARG UV_VERSION=0.12.5
# uv 从 PyPI 源安装，不从 ghcr.io 拉 uv 镜像：大陆服务器只需配置 PyPI 源一处
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --root-user-action=ignore \
      --index-url "${PYPI_INDEX_URL:-https://pypi.org/simple}" "uv==${UV_VERSION}"
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0
WORKDIR /app
# 先只装依赖：源码改动时这一层走缓存。
# 不直接用 uv sync --locked：uv.lock 里记的是 pypi.org 的地址，换成镜像源后 uv 会判定锁文件过期而失败。
# 改为按 uv.lock 导出带哈希的依赖清单（--locked 仍会校验锁文件与 pyproject.toml 一致），
# 再从 PYPI_INDEX_URL 安装并逐个校验哈希：版本和文件内容都与 uv.lock 完全一致。
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv export --locked --offline --no-dev --no-emit-project --format requirements.txt \
      --output-file /tmp/requirements.txt > /dev/null \
 && uv venv /app/.venv \
 && UV_DEFAULT_INDEX="${PYPI_INDEX_URL:-https://pypi.org/simple}" \
    uv pip install --python /app/.venv/bin/python --require-hashes -r /tmp/requirements.txt
COPY . /app
# 再装项目本身（可编辑安装，和本地 uv sync 的效果一致；构建后端 uv_build 也从 PYPI_INDEX_URL 下载）
RUN --mount=type=cache,target=/root/.cache/uv \
    UV_DEFAULT_INDEX="${PYPI_INDEX_URL:-https://pypi.org/simple}" \
    uv pip install --python /app/.venv/bin/python --no-deps -e /app

# ---- 运行阶段 ----
FROM ${DOCKERHUB_PREFIX}library/python:${PYTHON_VERSION}-slim-bookworm AS runtime
ARG APT_MIRROR=""
# ffmpeg：录音转码；tini：作为 PID 1 转发信号，保证优雅退出
RUN if [ -n "${APT_MIRROR}" ]; then \
      for f in /etc/apt/sources.list.d/debian.sources /etc/apt/sources.list; do \
        if [ -f "$f" ]; then sed -i "s|deb.debian.org|${APT_MIRROR}|g" "$f"; fi; \
      done; \
    fi \
 && apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg tini \
 && rm -rf /var/lib/apt/lists/*
RUN groupadd --system --gid 10001 cicada \
 && useradd --system --uid 10001 --gid cicada --home-dir /app --shell /usr/sbin/nologin cicada \
 && mkdir -p /data/files /data/tmp \
 && chown -R cicada:cicada /data
# 构建阶段和运行阶段用同一个 Python 基础镜像，.venv 里的解释器路径一致，可以直接拷贝
COPY --from=builder --chown=cicada:cicada /app /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    CICADA_DATA_DIR=/data
WORKDIR /app
USER cicada
EXPOSE 8000
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["cicada", "serve", "--host", "0.0.0.0", "--port", "8000"]
