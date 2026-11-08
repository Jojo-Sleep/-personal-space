"""公开页面：设计令牌总览 `/tokens`、站点根、favicon、`/s/{code}` 公开分享页。

公开分享页**不走 `require_user`**（架构 §7.4）：只有 `share.resolve()` 的校验链，
任何写操作一律 404/403，且失败文案统一不泄露差异。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.deps import ctx, current_user, get_db, render
from app.models.file import OWNER_SPACE, FileNode
from app.models.share import MODE_DOWNLOAD, MODE_PREVIEW, MODE_UPLOAD, ShareLink
from app.models.user import User
from app.security import sign_token, unsign_token
from app.services import auth
from app.services import file as filesvc
from app.services import share as sharesvc
from app.services import storage as storagesvc

router = APIRouter()

# T1 设计令牌总览页用到的色板（与 tokens.css 原始色板一致，仅供页面展示）
TOKEN_COLORS: tuple[dict[str, str], ...] = (
    {"name": "纸白", "en": "Paper", "value": "#FFFFFF", "usage": "卡片与内容底色（surface）"},
    {"name": "底纹", "en": "Canvas", "value": "#F7F8FA", "usage": "页面背景、次级容器（bg / surface-2）"},
    {"name": "发丝", "en": "Hairline", "value": "#E8EAEE", "usage": "分割线、描边、表格行线（border）"},
    {"name": "铅灰", "en": "Lead", "value": "#9AA1AC", "usage": "占位符、禁用态、纯装饰（不可用于正文）"},
    {"name": "石墨", "en": "Graphite", "value": "#5C6370", "usage": "可读元数据：大小、时间、计数（text-muted）"},
    {"name": "墨黑", "en": "Ink", "value": "#14161A", "usage": "正文、主按钮、当前态（text / btn-primary）"},
    {"name": "苔绿", "en": "Moss", "value": "#3D8A5A", "usage": "成功、共享中、SLA 合规（≥16px 或半粗）"},
    {"name": "苔绿加深", "en": "Moss Strong", "value": "#2E6B46", "usage": "苔绿用于正文尺寸文字时的替代色"},
    {"name": "赭石", "en": "Ochre", "value": "#B4703C", "usage": "告警、风险、配额紧张（≥16px 或半粗）"},
    {"name": "赭石加深", "en": "Ochre Strong", "value": "#8F5527", "usage": "赭石用于正文尺寸文字时的替代色"},
)

TYPE_SCALE: tuple[dict[str, str], ...] = (
    {"token": "--text-h1", "size": "28px", "weight": "600", "tracking": "-0.02em", "sample": "知远空间"},
    {"token": "--text-h2", "size": "22px", "weight": "600", "tracking": "-0.02em", "sample": "最近文件"},
    {"token": "--text-h3", "size": "18px", "weight": "600", "tracking": "-0.01em", "sample": "待办与动态"},
    {"token": "--text-body", "size": "15px", "weight": "400", "tracking": "0", "sample": "把文件、笔记和共享放在同一个安静的地方"},
    {"token": "--text-sm", "size": "13px", "weight": "400", "tracking": "0", "sample": "共享空间按团队授权，不混入私人文件"},
    {"token": "--text-xs", "size": "11px", "weight": "400", "tracking": "0.01em", "sample": "2026-10-18 · 12.4 GB · #工作"},
)

RADII: tuple[dict[str, str], ...] = (
    {"name": "卡片", "token": "--radius-card", "value": "12px"},
    {"name": "按钮", "token": "--radius-control", "value": "10px"},
    {"name": "输入", "token": "--radius-control", "value": "10px"},
    {"name": "标签", "token": "--radius-pill", "value": "100px"},
)

SPACES: tuple[dict[str, str], ...] = (
    {"token": "--space-1", "value": "4px"},
    {"token": "--space-2", "value": "8px"},
    {"token": "--space-3", "value": "12px"},
    {"token": "--space-4", "value": "16px"},
    {"token": "--space-6", "value": "24px"},
    {"token": "--space-8", "value": "32px"},
    {"token": "--space-12", "value": "48px"},
)

BREAKPOINTS: tuple[dict[str, str], ...] = (
    {
        "name": "移动",
        "query": "@media (max-width: 639.98px)",
        "layout": "单列；侧栏隐藏；底部 Tab 56px；抽屉改为全屏 sheet",
    },
    {
        "name": "平板",
        "query": "@media (min-width: 640px) and (max-width: 1023.98px)",
        "layout": "双列；前台侧栏收敛为 64px 图标条；抽屉 320px",
    },
    {
        "name": "桌面",
        "query": "@media (min-width: 1024px)",
        "layout": "前台 240 + 自适应 + 360 抽屉；后台 220 + 主区 + 420 面板",
    },
)


@router.get("/tokens", name="tokens")
async def tokens_page(request: Request):
    """T1 设计令牌总览：色板 / 字体 / 圆角 / 间距 / 断点 / 组件样例。"""
    context = ctx(
        request,
        token_colors=TOKEN_COLORS,
        type_scale=TYPE_SCALE,
        radii=RADII,
        spaces=SPACES,
        breakpoints=BREAKPOINTS,
        page_title="设计令牌",
    )
    return render(request, "tokens.html", context)


@router.get("/", include_in_schema=False)
async def root(
    user: User | None = Depends(current_user), db: AsyncSession = Depends(get_db)
):
    """站点根：已登录按角色分流 `/space` / `/admin`，未登录去登录页。"""
    if user is None:
        return RedirectResponse(url="/login", status_code=302)
    target = "/admin" if await auth.is_admin(db, user) else "/space"
    return RedirectResponse(url=target, status_code=302)


@router.get("/favicon.ico", include_in_schema=False)
async def favicon():
    """把浏览器默认请求转到静态 SVG 图标。"""
    return RedirectResponse(url="/static/img/favicon.svg", status_code=302)


# ---------------------------------------------------------------------------
# /s/{code} 公开分享页（免登录，四态：gate / browse / deliver / done）
# ---------------------------------------------------------------------------


def _granted(request: Request, link: ShareLink) -> bool:
    """提取码授权：query `granted` 或同名 Cookie（30 分钟）。"""
    token = request.query_params.get("granted") or request.cookies.get(
        f"zs_share_{link.code}"
    )
    return sharesvc.grant_valid(token, link, unsign_token)


def _client_key(request: Request) -> str:
    """提取码限流用的客户端标识。"""
    client = getattr(request, "client", None)
    return getattr(client, "host", "") or "unknown"


def _render_share(
    request: Request,
    *,
    state: str,
    link: ShareLink | None = None,
    status_code: int = 200,
    **extra,
):
    """渲染分享页（统一注入品牌、短链、状态）。"""
    context = ctx(
        request,
        page_title=(link.title if link else "分享链接"),
        state=state,
        link=link,
        share_url=sharesvc.short_url(link.code) if link else "",
        **extra,
    )
    return render(request, "share/view.html", context, status_code=status_code)


@router.get("/s/{code}", name="share_page")
async def share_page(
    request: Request,
    code: str,
    db: AsyncSession = Depends(get_db),
):
    """四态同模板：gate / browse / deliver / done。"""
    link = await sharesvc.resolve(db, code)
    if link is None:
        return _render_share(request, state="invalid", status_code=404)

    granted = _granted(request, link)

    # 1) 需要提取码且尚未通过 → gate
    if link.need_code and not granted:
        attempts_left = sharesvc.MAX_CODE_ATTEMPTS - int(
            (await _attempts(request, link)) or 0
        )
        return _render_share(
            request,
            state="gate",
            link=link,
            error="提取码不正确" if request.query_params.get("e") else "",
            attempts_left=max(0, attempts_left),
            blocked=attempts_left <= 0,
            status_code=200,
        )

    # 2) 投递箱 → deliver / done
    if link.mode == MODE_UPLOAD:
        state = "done" if request.query_params.get("done") else "deliver"
        return _render_share(request, state=state, link=link)

    # 3) 预览 / 下载 → browse
    items = await sharesvc.browse_items(db, link)
    await sharesvc.touch(db, link)
    return _render_share(
        request,
        state="browse",
        link=link,
        items=items,
        can_download=link.mode == MODE_DOWNLOAD,
    )


async def _attempts(request: Request, link: ShareLink) -> int:
    """当前客户端对该链接的提取码失败次数。"""
    from app.services import stats

    return int(stats.cache_get(sharesvc.attempts_key(link, _client_key(request)), 0) or 0)


@router.post("/s/{code}", name="share_submit")
async def share_submit(
    request: Request,
    code: str,
    db: AsyncSession = Depends(get_db),
):
    """提交提取码（投递箱的 multipart 上传走 `/s/{code}/upload`）。"""
    link = await sharesvc.resolve(db, code)
    if link is None:
        return _render_share(request, state="invalid", status_code=404)

    form = await request.form()
    submitted = str(form.get("access_code", "")).strip()
    ok, remaining, status_hint = await sharesvc.verify_code(
        db, link, submitted, client_key=_client_key(request)
    )

    if status_hint == 429:
        return _render_share(
            request,
            state="gate",
            link=link,
            error="尝试次数过多，请 15 分钟后再试",
            attempts_left=0,
            blocked=True,
            status_code=429,
        )

    if not ok:
        return _render_share(
            request,
            state="gate",
            link=link,
            error="提取码不正确",
            attempts_left=remaining,
            blocked=False,
            status_code=200,
        )

    token = sharesvc.grant_token(link, sign_token)
    response = RedirectResponse(url=f"/s/{link.code}?granted={token}", status_code=303)
    response.set_cookie(
        key=f"zs_share_{link.code}",
        value=token,
        max_age=sharesvc.GRANT_MAX_AGE,
        httponly=True,
        samesite="lax",
    )
    return response


@router.post("/s/{code}/upload", name="share_upload")
async def share_upload(
    request: Request,
    code: str,
    db: AsyncSession = Depends(get_db),
):
    """投递箱上传（只接受 upload 模式的链接）。"""
    link = await sharesvc.resolve(db, code)
    if link is None:
        return _render_share(request, state="invalid", status_code=404)
    if link.mode != MODE_UPLOAD:
        return _render_share(request, state="invalid", status_code=404)
    if link.need_code and not _granted(request, link):
        return _render_share(request, state="gate", link=link, status_code=403)

    form = await request.form()
    upload = form.get("file")
    if upload is None or not getattr(upload, "filename", ""):
        return _render_share(
            request,
            state="deliver",
            link=link,
            error="请选择要上传的文件",
            status_code=422,
        )
    try:
        data = await storagesvc.read_upload(upload, settings.UPLOAD_MAX_MB * 1024 * 1024)
    except Exception as exc:  # noqa: BLE001 - 统一转成页面提示
        return _render_share(
            request,
            state="deliver",
            link=link,
            error=str(getattr(exc, "message", "") or "上传失败"),
            status_code=413,
        )

    await sharesvc.deliver_upload(
        db, link, filename=upload.filename or "未命名", data=data
    )
    return RedirectResponse(url=f"/s/{link.code}?done=1", status_code=303)


@router.get("/s/{code}/download/{node_id}", name="share_download")
async def share_download(
    request: Request,
    code: str,
    node_id: int,
    db: AsyncSession = Depends(get_db),
):
    """仅「可下载」模式下提供下载；其余模式一律 404。"""
    link = await sharesvc.resolve(db, code)
    if link is None:
        return _render_share(request, state="invalid", status_code=404)
    if not sharesvc.download_allowed(link):
        return _render_share(request, state="invalid", status_code=404)
    if link.need_code and not _granted(request, link):
        return _render_share(request, state="gate", link=link, status_code=403)

    node = await db.get(FileNode, node_id)
    if node is None or node.is_dir or node.deleted_at is not None:
        return _render_share(request, state="invalid", status_code=404)
    if link.space_id and (node.owner_type != OWNER_SPACE or node.owner_id != link.space_id):
        return _render_share(request, state="invalid", status_code=404)

    try:
        await sharesvc.touch(db, link, download=True)
    except Exception:  # noqa: BLE001 - 次数用尽
        return _render_share(request, state="invalid", status_code=410)

    stream = await filesvc.open_download(db, node)
    from urllib.parse import quote

    disposition = f"attachment; filename*=UTF-8''{quote(stream.filename)}"
    return StreamingResponse(
        stream.chunks(),
        media_type=stream.mime,
        headers={"Content-Disposition": disposition, "Accept-Ranges": "bytes"},
    )


__all__ = [
    "router",
    "TOKEN_COLORS",
    "TYPE_SCALE",
    "RADII",
    "SPACES",
    "BREAKPOINTS",
    "MODE_PREVIEW",
    "MODE_UPLOAD",
]
