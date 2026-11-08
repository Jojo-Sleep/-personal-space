# syntax=docker/dockerfile:1

# ============================================================================
# stage 1 · 构建前端
#   产物落在 /src/app/static/dist（vite.config.js 里 outDir = ../app/static/dist）
#   最终镜像**不含** Node / node_modules，只有静态产物
# ============================================================================
FROM node:22-alpine AS web

WORKDIR /src

# 先只拷清单 → npm ci 的层可缓存，改源码不会重装依赖
COPY frontend/package.json frontend/package-lock.json ./frontend/
WORKDIR /src/frontend
RUN npm ci

COPY frontend/ ./
RUN npm run build


# ============================================================================
# stage 2 · 运行时（Python，非 root）
# ============================================================================
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai

WORKDIR /app

# 依赖层：只拷 pyproject.toml（不拷代码），改代码不会让这层失效
# 版本范围与 pyproject.toml 的 [project].dependencies 保持一一对应（共 10 个）。
# ⚠️ 不用 uv：pyproject.toml 里 [tool.uv] offline = true，镜像构建期没有 uv 的缓存。
COPY pyproject.toml ./
RUN pip install --no-cache-dir \
        "fastapi>=0.162,<0.163" \
        "uvicorn>=0.54" \
        "sqlalchemy[asyncio]>=2.1,<2.2" \
        "aiosqlite>=0.22" \
        "pydantic-settings>=2.16" \
        "python-multipart" \
        "argon2-cffi" \
        "itsdangerous" \
        "markdown-it-py" \
        "pillow"

# 代码 + 前端产物（产物来自 stage 1，绝不拷宿主机的 dist，避免产物与源码不一致）
COPY app ./app
COPY --from=web /src/app/static/dist ./app/static/dist

# 非 root 运行；SQLite / 缩略图 / 导出目录都在 /app/data（compose 用命名卷挂这里）
RUN useradd -m -u 10001 app \
    && mkdir -p /app/data \
    && chown -R app:app /app
USER app

EXPOSE 8000

# 用标准库探活，镜像里不需要 curl
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2).status==200 else 1)"

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
