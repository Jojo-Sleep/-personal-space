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
    TZ=Asia/Shanghai \
    PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/

WORKDIR /app

# 依赖层：只拷 pyproject.toml + uv.lock（不拷代码），改业务代码不会让这层失效。
# 用 uv 从锁文件导出确定性依赖再交给 pip 安装，**不再手写第二份包名清单**
# （以前 pyproject.toml 加依赖必须同步改这里，漏改就是运行期 ModuleNotFoundError）。
# `--no-emit-project`：本仓库只声明依赖、不作包发布，避免导出 `-e .`。
COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv \
    && uv export --frozen --no-dev --no-hashes --no-emit-project \
        --format requirements-txt > /tmp/requirements.txt \
    && pip install --no-cache-dir -r /tmp/requirements.txt \
    && pip uninstall -y uv \
    && rm -f /tmp/requirements.txt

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
