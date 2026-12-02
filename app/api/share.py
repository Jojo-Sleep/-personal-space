"""公开分享接口：`/api/share/{code}` 四态 + 提取码校验 + 投递箱上传 + 下载。

设计依据：docs/04-VUE-MIGRATION.md §2.3（公开分享页）与 §6.3。
安全语义**不变**：仍是 `resolve() → need_code → grant → mode` 同一条校验链，
只是把"渲染模板"换成"返回状态对象"。

`state` 取值：
- `invalid` —— HTTP **200** + `state:"invalid"`（链接失效是页面的一种正常状态，
  返回 404 会让前端把"链接过期"和"接口挂了"混为一谈）；
- `gate`    —— 需要提取码且尚未通过；
- `browse`  —— 预览 / 下载模式的文件列表；
- `deliver` —— 投递箱模式的上传表单。
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.deps import get_db
from app.models.file import OWNER_SPACE, FileNode
from app.models.share import MODE_UPLOAD, ShareLink
from app.security import sign_token, unsign_token
from app.services import file as filesvc
from app.services import office as officesvc
from app.services import share as sharesvc
from app.services import stats
from app.services import storage as storagesvc

from app.api import json_err, json_ok  # noqa: E402

router = APIRouter()


async def _payload(request: Request) -> dict[str, Any]:
    """容错读取 JSON 体。"""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 - 空体/非 JSON 一律当空处理
        return {}
    return body if isinstance(body, dict) else {}


def _client_key(request: Request) -> str:
    """提取码限流用的客户端标识（与 SSR 版一致：客户端 IP）。"""
    client = getattr(request, "client", None)
    return getattr(client, "host", "") or "unknown"


def _granted(request: Request, link: ShareLink) -> bool:
    """提取码授权：`granted` query 或同名 Cookie（30 分钟）。"""
    token = request.query_params.get("granted") or request.cookies.get(
        f"zs_share_{link.code}"
    )
    return sharesvc.grant_valid(token, link, unsign_token)


async def _attempts(request: Request, link: ShareLink) -> int:
    """当前客户端对该链接的提取码失败次数。"""
    return int(stats.cache_get(sharesvc.attempts_key(link, _client_key(request)), 0) or 0)


def _link_head(link: ShareLink) -> dict[str, Any]:
    """四态共用的链接基本信息（不含提取码本身）。"""
    return {
        "title": link.title,
        "code": link.code,
        "mode": link.mode,
        "mode_text": sharesvc.mode_text(link),
        "need_code": bool(link.need_code),
        "status": link.status,
        "status_text": sharesvc.status_text(link),
        "expiry_text": sharesvc.expiry_text(link),
    }


def _invalid_payload() -> dict[str, Any]:
    """失效态：三种原因（不存在 / 停用 / 过期）文案统一，不泄露差异。"""
    return {
        "state": "invalid",
        "link": None,
        "share_url": "",
        "items": [],
        "can_download": False,
        "can_edit": False,
        "attempts_left": 0,
        "blocked": False,
        "upload_max_mb": int(settings.UPLOAD_MAX_MB),
    }


@router.get("/share/{code}")
async def share_state(
    code: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """分享页四态：invalid / gate / browse / deliver。"""
    link = await sharesvc.resolve(db, code)
    if link is None:
        return json_ok(_invalid_payload())

    share_url = sharesvc.short_url(link.code)

    # 1) 需要提取码且尚未通过 → gate
    if link.need_code and not _granted(request, link):
        left = max(0, sharesvc.MAX_CODE_ATTEMPTS - await _attempts(request, link))
        return json_ok(
            {
                "state": "gate",
                "link": _link_head(link),
                "share_url": share_url,
                "items": [],
                "can_download": False,
                "can_edit": False,
                "attempts_left": left,
                "blocked": left <= 0,
                "upload_max_mb": int(settings.UPLOAD_MAX_MB),
            }
        )

    # 2) 投递箱 → deliver（上传成功后由前端切 done，不再请求）
    if link.mode == MODE_UPLOAD:
        return json_ok(
            {
                "state": "deliver",
                "link": _link_head(link),
                "share_url": share_url,
                "items": [],
                "can_download": False,
                "can_edit": False,
                "attempts_left": sharesvc.MAX_CODE_ATTEMPTS,
                "blocked": False,
                "upload_max_mb": int(settings.UPLOAD_MAX_MB),
            }
        )

    # 3) 预览 / 下载 → browse
    items = await sharesvc.browse_items(db, link)
    await sharesvc.touch(db, link)
    head = _link_head(link)
    head["access_count"] = int(link.access_count or 0)
    return json_ok(
        {
            "state": "browse",
            "link": head,
            "share_url": share_url,
            "items": [
                {
                    "id": item.node.id,
                    "name": item.node.name,
                    "icon": item.icon,
                    "size_text": item.size_text,
                    "is_dir": bool(item.node.is_dir),
                }
                for item in items
            ],
            "can_download": sharesvc.download_allowed(link),
            "can_edit": sharesvc.can_edit(link),
            "attempts_left": sharesvc.MAX_CODE_ATTEMPTS,
            "blocked": False,
            "upload_max_mb": int(settings.UPLOAD_MAX_MB),
        }
    )


@router.post("/share/{code}/verify")
async def share_verify(
    code: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """提交提取码。正确 → `Set-Cookie zs_share_{code}`（30 分钟）。"""
    link = await sharesvc.resolve(db, code)
    if link is None:
        return json_ok({"ok": False, "remaining": 0, "blocked": True, "state": "invalid"})

    body = await _payload(request)
    submitted = str(body.get("access_code", "")).strip()
    ok, remaining, hint = await sharesvc.verify_code(
        db, link, submitted, client_key=_client_key(request)
    )

    if hint == 429:
        return json_err(
            "RATE_LIMITED",
            "尝试次数过多，请 15 分钟后再试",
            429,
            {"ok": False, "remaining": 0, "blocked": True},
        )

    if not ok:
        return json_ok({"ok": False, "remaining": int(remaining), "blocked": False})

    response = json_ok({"ok": True, "remaining": int(remaining), "blocked": False})
    response.set_cookie(
        key=f"zs_share_{link.code}",
        value=sharesvc.grant_token(link, sign_token),
        max_age=sharesvc.GRANT_MAX_AGE,
        httponly=True,
        samesite="lax",
    )
    return response


@router.post("/share/{code}/upload")
async def share_upload(
    code: str,
    request: Request,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
):
    """投递箱上传：只接受 upload 模式，落到空间根目录。"""
    link = await sharesvc.resolve(db, code)
    if link is None or link.mode != MODE_UPLOAD:
        return json_err("NOT_FOUND", "链接不存在或已失效", 404)
    if link.need_code and not _granted(request, link):
        return json_err("FORBIDDEN", "请先输入提取码", 403)

    filename = file.filename or "未命名"
    data = await storagesvc.read_upload(file, settings.UPLOAD_MAX_MB * 1024 * 1024)
    await sharesvc.deliver_upload(db, link, filename=filename, data=data)
    return json_ok({"ok": True, "filename": filename})


@router.get("/share/{code}/files/{node_id}/content")
async def share_file_content(
    code: str,
    node_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """访客读取可在线编辑的内容（仅 `edit` 模式）。

    与登录态的 `GET /api/files/{node_id}/content` 返回同构，额外带 `version`
    （内容哈希）用于保存时的乐观锁。非 edit 模式一律 404，不泄露节点是否存在。
    """
    link = await sharesvc.resolve(db, code)
    if link is None or not sharesvc.can_edit(link):
        return json_err("NOT_FOUND", "链接不存在或已失效", 404)
    if link.need_code and not _granted(request, link):
        return json_err("FORBIDDEN", "请先输入提取码", 403)

    node = await sharesvc.content_node(db, link, node_id)
    if node is None:
        return json_err("NOT_FOUND", "文件不存在", 404)

    content = await filesvc.read_content(db, node)
    editable = (
        content["kind"] != officesvc.KIND_UNSUPPORTED
        and not content["placeholder"]
    )
    await sharesvc.touch(db, link)
    return json_ok(
        {
            "id": node.id,
            "name": node.name,
            "kind": content["kind"],
            "text": content["text"],
            "html": content["html"],
            "editable": editable,
            "hint": content["hint"],
            "mime_label": filesvc.type_label(node),
            "size_text": content["size_text"],
            "truncated": content["truncated"],
            "version": sharesvc.content_version(content),
        }
    )


@router.put("/share/{code}/files/{node_id}/content")
async def share_save_content(
    code: str,
    node_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """访客保存内容（整份覆盖，仅 `edit` 模式）。

    并发策略是**版本校验 + 冲突提示**：`body.version` 必须等于当前内容哈希，
    否则返回 409 并带上最新 `version`，由前端提示「有人刚改过」。
    不做实时协同，也不做字段级合并。
    """
    link = await sharesvc.resolve(db, code)
    if link is None or not sharesvc.can_edit(link):
        return json_err("NOT_FOUND", "链接不存在或已失效", 404)
    if link.need_code and not _granted(request, link):
        return json_err("FORBIDDEN", "请先输入提取码", 403)

    node = await sharesvc.content_node(db, link, node_id)
    if node is None:
        return json_err("NOT_FOUND", "文件不存在", 404)

    body = await _payload(request)
    text = body.get("text")
    html = body.get("html")
    if not isinstance(text, str) and not isinstance(html, str):
        return json_err("VALIDATION_ERROR", "内容必须是字符串", 422)

    current = await filesvc.read_content(db, node)
    current_version = sharesvc.content_version(current)
    if body.get("version") != current_version:
        return json_err(
            "CONFLICT",
            "这个文件刚被别人改过，请刷新后再保存",
            409,
            {"version": current_version},
        )

    content_kind = officesvc.detect_kind(node.name, node.mime)
    if isinstance(html, str) and content_kind == officesvc.KIND_WORD:
        result = await filesvc.write_content(db, node, "", html=html)
    elif isinstance(text, str):
        result = await filesvc.write_content(db, node, text)
    else:
        return json_err("VALIDATION_ERROR", "内容必须是字符串", 422)

    fresh = await filesvc.read_content(db, node)
    await sharesvc.touch(db, link)
    return json_ok(
        {
            "ok": True,
            "kind": content_kind,
            "size": result["size"],
            "size_text": result["size_text"],
            "version": sharesvc.content_version(fresh),
        }
    )


@router.get("/share/{code}/download/{node_id}")
async def share_download(
    code: str,
    node_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """仅「可下载」模式下提供下载；其余模式一律 404。"""
    link = await sharesvc.resolve(db, code)
    if link is None or not sharesvc.download_allowed(link):
        return json_err("NOT_FOUND", "链接不存在或已失效", 404)
    if link.need_code and not _granted(request, link):
        return json_err("FORBIDDEN", "请先输入提取码", 403)

    node = await db.get(FileNode, node_id)
    if node is None or node.is_dir or node.deleted_at is not None:
        return json_err("NOT_FOUND", "文件不存在", 404)
    if link.space_id and (node.owner_type != OWNER_SPACE or node.owner_id != link.space_id):
        return json_err("NOT_FOUND", "文件不存在", 404)

    try:
        await sharesvc.touch(db, link, download=True)
    except Exception:  # noqa: BLE001 - 下载次数用尽
        return json_err("SHARE_GONE", "链接已失效", 410)

    stream = await filesvc.open_download(db, node)
    disposition = f"attachment; filename*=UTF-8''{quote(stream.filename)}"
    return StreamingResponse(
        stream.chunks(),
        media_type=stream.mime,
        headers={"Content-Disposition": disposition, "Accept-Ranges": "bytes"},
    )


@router.get("/share/{code}/files/{node_id}/thumb")
async def share_file_thumb(
    code: str,
    node_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """公开分享页的图片缩略图（预览 / 下载模式；投递箱不暴露文件）。"""
    link = await sharesvc.resolve(db, code)
    if link is None or link.mode == MODE_UPLOAD:
        return json_err("NOT_FOUND", "链接不存在或已失效", 404)
    if link.need_code and not _granted(request, link):
        return json_err("FORBIDDEN", "请先输入提取码", 403)

    node = await sharesvc.content_node(db, link, node_id)
    if node is None:
        return json_err("NOT_FOUND", "文件不存在", 404)

    data, mime = await filesvc.open_thumbnail(db, node)
    return Response(
        content=data,
        media_type=mime,
        headers={
            "Cache-Control": "public, max-age=3600",
            "Content-Length": str(len(data)),
        },
    )


__all__ = ["router"]
