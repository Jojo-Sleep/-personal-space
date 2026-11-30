# syntax=docker/dockerfile:1

# ============================================================================
# 单一镜像 · 后端 API
#
# 本镜像**只有后端**：
#   - 不装 Node、不跑 npm、不构建前端
#   - 不含 nginx、不含任何 HTML / CSS / JS / 静态目录
#   - 唯一的入口是 uvicorn，只提供 /api/*、/healthz、/thumb/{id}、审计 CSV
#
# 页面由 `frontend/` 独立构建（npm run build）后交给任意静态服务器托管，
# 与本镜像无关。
# ============================================================================
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai

WORKDIR /app

# 依赖层：只拷 pyproject.toml（不拷代码），改业务代码不会让这层失效。
# 版本范围与 pyproject.toml 的 [project].dependencies 一一对应（共 13 个）。
# ⚠️ 刻意不用 uv：镜像里不需要包管理器的锁与缓存，pip 一次装完更小更稳。
# ⚠️ 这里是**显式列举**包名，所以 pyproject.toml 加依赖时必须同步加到这里，
#    否则容器里 import 会 ModuleNotFoundError（uv.lock 不参与本镜像构建）。
COPY pyproject.toml ./
RUN pip install --no-cache-dir \
        "fastapi>=0.162,<0.163" \
        "uvicorn[standard]>=0.54" \
        "sqlalchemy[asyncio]>=2.1,<2.2" \
        "aiosqlite>=0.22" \
        "pydantic-settings>=2.16" \
        "python-multipart" \
        "argon2-cffi" \
        "itsdangerous" \
        "markdown-it-py" \
        "pillow" \
        "python-docx>=1.2.0" \
        "openpyxl>=3.1.5" \
        "python-pptx>=1.0.2"

# 只拷后端代码；`frontend/` 一个字节都不进来（见 .dockerignore）
COPY app ./app

# 非 root 运行；SQLite / 占位文件 / 缩略图 / 导出都在 /app/data（compose 用命名卷挂这里）
RUN useradd -m -u 10001 app \
    && mkdir -p /app/data \
    && chown -R app:app /app
USER app

EXPOSE 8000

# 用标准库探活，镜像里不需要 curl
HEALTHCHECK --interval=30s --timeout=3s --start-period=25s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2).status==200 else 1)"

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
