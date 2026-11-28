# 独立 v2 运行镜像：使用官方 Python 3.12 Bookworm 基础镜像。
# 构建时请使用 `docker compose build --pull`，以获取最新的 Python 3.12
# 补丁层和 Debian 安全更新。未复制上游项目的 CI / 镜像配置。
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    LANG=C.UTF-8 \
    TZ=Asia/Shanghai \
    SET_CONTAINER_TIMEZONE=true \
    CONTAINER_TIMEZONE=Asia/Shanghai \
    PYTHON_IN_DOCKER=1 \
    VERSION=v2

ARG TARGETARCH
ARG VERSION=v2
ENV VERSION=${VERSION}

WORKDIR /app

# Chromium 的系统库由 Playwright 安装器按当前架构处理；构建不使用
# 关闭证书校验的 pip/apt 配置。
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        ca-certificates \
        fonts-noto-cjk \
        tzdata \
        xvfb \
        xauth; \
    ln -snf /usr/share/zoneinfo/${TZ} /etc/localtime; \
    echo ${TZ} > /etc/timezone; \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements.txt
RUN set -eux; \
    python -m pip install --upgrade pip; \
    python -m pip install --no-cache-dir -r /tmp/requirements.txt; \
    python -m playwright install --with-deps chromium; \
    rm -f /tmp/requirements.txt; \
    rm -rf /root/.cache/pip

# 只复制应用脚本；私密 .env 和 data/ 由 .dockerignore 排除并由 Compose
# 映射到独立的 /data 卷。主程序使用绝对路径，Compose 可将工作目录设为
# /data，以兼容旧的上海燃气/威立雅相对 SQLite 写入路径。
COPY scripts/ /app/
RUN mkdir -p /data/errors

# CMD keeps the image compatible with `docker compose run ... <command>` while
# still starting the v2 service by default.
CMD ["python", "-u", "/app/main.py"]
