"""测试用的静态服务器：模拟前后端分离后的**生产部署形态**。

职责只有两件：
1. 把 `frontend/dist` 当普通静态站点发出去（找不到文件就回落 `index.html`，
   相当于 nginx 的 `try_files $uri /index.html`）；
2. 把 `/api/*` 与 `/thumb/*` 反向代理到后端 uvicorn。

为什么测试里要自己搭这一层：后端已经**彻底不托管前端**了，如果 CDP 测试还去
`http://backend/space` 拿页面，那它测的就是个不存在的形态；用这层反代，
浏览器里跑的就是真实部署时的东西（同源 Cookie、Origin 校验都成立）。

做法上刻意保持"笨"：`http.server` + `httpx`，不引入新依赖。
`Host` 头**原样透传**——后端的 `same_origin()` 是拿 `Origin` 和 `Host` 比的，
改写了 Host 会让所有写请求变 403。
"""

from __future__ import annotations

import mimetypes
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import httpx

PROXY_PREFIXES = ("/api/", "/thumb/")

# 逐跳头 + 需要重算的头：透传会破坏 HTTP/1.1 的帧（httpx 已自动解压，content-encoding 必须去掉）
DROP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "content-encoding",
    "content-length",
}


class _Handler(BaseHTTPRequestHandler):
    """一个极简的"静态站点 + API 反代"。"""

    protocol_version = "HTTP/1.1"
    dist: Path
    backend: str

    # -- 内部工具 ---------------------------------------------------------

    def _request_target(self) -> tuple[str, str]:
        """把请求行拆成 `(path, query)`。

        为什么不能直接 `self.path.startswith(...)`：shell 里带 `HTTP_PROXY` 时
        httpx / 浏览器会把请求行写成 **absolute-form**（`GET http://127.0.0.1:PORT/api/files`），
        `self.path` 因此以 `http://` 开头，前缀判断会全部漏掉，`/api/*` 就掉进了
        「回落 index.html」分支——前端拿到 HTML，测试里表现为 JSONDecodeError。
        `urlsplit` 对 origin-form（`/api/files?x=1`）和 absolute-form 都能正确取路径。
        """
        parts = urlsplit(self.path)
        return parts.path or "/", parts.query

    def _respond(self, status: int, headers: list[tuple[str, str]], body: bytes) -> None:
        self.send_response(status)
        for key, value in headers:
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _proxy(self) -> None:
        """把请求原样转发给后端（含 Host 头），再把响应原样写回。"""
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length) if length else None
        headers = {key: value for key, value in self.headers.items() if key.lower() not in DROP_HEADERS}

        # 上游 URL 同样要拼 path + query：代理形态下 `self.path` 是绝对 URL，
        # 直接拼到 backend 后面会变成 `http://backend/http://127.0.0.1:PORT/api/...`
        path, query = self._request_target()
        target = f"{self.backend}{path}" + (f"?{query}" if query else "")

        # `trust_env=False`：这一跳是"nginx → uvicorn"的测试替身，只会连本机后端。
        # 若继承环境里的 `HTTP_PROXY`（哪怕是个死地址），反代会在 handler 线程里
        # 抛连接错误，浏览器侧只能看到"连接被断开"，现象离真因很远。
        with httpx.Client(timeout=20, trust_env=False) as client:
            upstream = client.request(
                self.command,
                target,
                content=body,
                headers=headers,
                follow_redirects=False,
            )

        kept = [(k, v) for k, v in upstream.headers.multi_items() if k.lower() not in DROP_HEADERS]
        self._respond(upstream.status_code, kept, upstream.content)

    def _serve_static(self) -> None:
        """命中文件就发文件，否则回落 index.html（SPA 路由交给 Vue Router）。"""
        path, _ = self._request_target()
        if path.startswith(PROXY_PREFIXES):
            return self._proxy()

        if path not in ("", "/"):
            candidate = (self.dist / path.lstrip("/")).resolve()
            # 防目录穿越：解析后仍须在 dist 之内
            if candidate.is_file() and str(candidate).startswith(str(self.dist.resolve())):
                ctype = mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
                if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
                    ctype += "; charset=utf-8"
                return self._respond(200, [("Content-Type", ctype)], candidate.read_bytes())

        index = self.dist / "index.html"
        self._respond(
            200,
            [("Content-Type", "text/html; charset=utf-8"), ("Cache-Control", "no-cache")],
            index.read_bytes(),
        )

    # -- HTTP 方法 --------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        self._serve_static()

    def do_HEAD(self) -> None:  # noqa: N802
        self._serve_static()

    def do_POST(self) -> None:  # noqa: N802
        self._proxy()

    def do_PUT(self) -> None:  # noqa: N802
        self._proxy()

    def do_PATCH(self) -> None:  # noqa: N802
        self._proxy()

    def do_DELETE(self) -> None:  # noqa: N802
        self._proxy()

    def log_message(self, *args: object) -> None:  # noqa: D102 - 测试服务器不需要访问日志
        return


class StaticHost:
    """线程里跑一个静态站点（含 API 反代），用完 `stop()` 即可。"""

    def __init__(self, dist: Path, backend: str, port: int) -> None:
        self.dist = Path(dist)
        self.backend = backend.rstrip("/")
        handler = type("BoundHandler", (_Handler,), {"dist": self.dist, "backend": self.backend})
        self._server = ThreadingHTTPServer(("127.0.0.1", port), handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def start(self) -> "StaticHost":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    def __enter__(self) -> "StaticHost":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()
