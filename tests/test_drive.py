"""云空间：面包屑、目录项数、上传/上限/配额、软删除与还原、viewer 越权。"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models.file import FileNode

pytestmark = pytest.mark.asyncio

MB = 1024 * 1024
LIN_ID = 1


async def _node_id(db_session, name: str, *, is_dir: bool = True) -> int:
    """按名称取林知远个人空间的节点 id（测试用查库工具）。"""
    result = await db_session.execute(
        select(FileNode.id).where(
            FileNode.owner_type == "user",
            FileNode.owner_id == LIN_ID,
            FileNode.name == name,
            FileNode.is_dir.is_(is_dir),
        )
    )
    return int(result.scalars().first())


async def _quota(http_client) -> dict:
    """读取个人空间配额视图。"""
    response = await http_client.get("/api/files")
    assert response.status_code == 200
    return response.json()["data"]["quota"]


async def test_breadcrumb_three_levels(auth_client, dbsession):
    """云空间 / 设计稿 / 2026-Q4 三级均可访问且面包屑完整。"""
    http_client = await auth_client("lin@zhiyuan.dev")
    design_id = await _node_id(dbsession, "设计稿")
    q4_id = await _node_id(dbsession, "2026-Q4")

    root = await http_client.get("/drive")
    design = await http_client.get(f"/drive?folder={design_id}")
    q4 = await http_client.get(f"/drive?folder={q4_id}")

    assert root.status_code == 200
    assert design.status_code == 200
    assert q4.status_code == 200
    assert "设计稿" in design.text
    body = q4.text
    assert "设计稿" in body and "2026-Q4" in body
    assert body.index("设计稿") < body.index("2026-Q4"), "面包屑顺序应为 云空间 / 设计稿 / 2026-Q4"


async def test_q4_lists_two_folders_and_six_files(auth_client, dbsession):
    """2026-Q4 目录 8 项 = 2 文件夹 + 6 文件（PRD §6.4）。"""
    http_client = await auth_client("lin@zhiyuan.dev")
    q4_id = await _node_id(dbsession, "2026-Q4")

    response = await http_client.get(f"/api/files?folder={q4_id}")

    assert response.status_code == 200
    items = response.json()["data"]["items"]
    assert len(items) == 8, f"2026-Q4 应为 8 项，实际 {len(items)}"
    dirs = [item for item in items if item["is_dir"]]
    files = [item for item in items if not item["is_dir"]]
    assert len(dirs) == 2
    assert len(files) == 6
    assert {item["name"] for item in dirs} == {"首页改版", "组件库"}


async def test_upload_under_limit_increases_quota(auth_client):
    """≤10MB 上传成功，配额已用同步增加。"""
    http_client = await auth_client("lin@zhiyuan.dev")
    before = await _quota(http_client)
    payload = b"qa-upload-" * 1024  # 11 KB

    response = await http_client.post(
        "/api/files/upload",
        files={"file": ("qa-小文件.txt", payload, "text/plain")},
        data={"owner_type": "user"},
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["size"] == len(payload)
    assert data["quota"]["used"] == before["used"] + len(payload)
    assert data["quota"]["occupied"] == before["occupied"] + len(payload)


async def test_upload_over_limit_rejected(auth_client):
    """10MB 上限：超限被拒，提示「演示版单文件上限 10MB」，且不写配额。"""
    http_client = await auth_client("lin@zhiyuan.dev")
    before = await _quota(http_client)

    response = await http_client.post(
        "/api/files/upload",
        files={"file": ("qa-超大文件.bin", b"0" * (10 * MB + 1), "application/octet-stream")},
        data={"owner_type": "user"},
    )

    assert response.status_code == 413
    body = response.json()
    assert body["code"] == "FILE_TOO_LARGE"
    assert "演示版单文件上限 10MB" in body["message"]
    after = await _quota(http_client)
    assert after["occupied"] == before["occupied"]


async def test_soft_delete_moves_to_trash_without_freeing_quota(auth_client):
    """软删除：进回收站、occupied 不变、trash 增加；还原后回到列表。"""
    http_client = await auth_client("lin@zhiyuan.dev")
    upload = await http_client.post(
        "/api/files/upload",
        files={"file": ("qa-待删除.txt", b"delete-me" * 100, "text/plain")},
        data={"owner_type": "user"},
    )
    node_id = upload.json()["data"]["node_id"]
    before = await _quota(http_client)

    deleted = await http_client.delete(f"/api/files/{node_id}")

    assert deleted.status_code == 200
    after = deleted.json()["data"]["quota"]
    assert after["occupied"] == before["occupied"], "软删除不应释放配额总量"
    assert after["trash"] == before["trash"] + len("delete-me" * 100)
    assert after["used"] == before["used"] - len("delete-me" * 100)

    trash = await http_client.get("/drive/trash")
    assert trash.status_code == 200
    assert "qa-待删除.txt" in trash.text

    listing = await http_client.get("/api/files")
    assert "qa-待删除.txt" not in {item["name"] for item in listing.json()["data"]["items"]}

    restored = await http_client.post(f"/api/files/{node_id}/restore")

    assert restored.status_code == 200
    listing_after = await http_client.get("/api/files")
    assert "qa-待删除.txt" in {item["name"] for item in listing_after.json()["data"]["items"]}
    trash_after = await http_client.get("/drive/trash")
    assert "qa-待删除.txt" not in trash_after.text


async def test_viewer_cannot_create_folder_in_space(auth_client):
    """李潇（设计共建 viewer，ACL 再收窄到 VIEW）建目录 → 403。"""
    viewer = await auth_client("li.yang@team.dev")

    response = await viewer.post(
        "/api/folders",
        json={"owner_type": "space", "owner_id": 1, "name": "qa-越权目录"},
    )

    assert response.status_code == 403
    payload = response.json()
    assert payload["code"] == "FORBIDDEN"
    assert payload["data"] is None


async def test_owner_cannot_read_other_users_node(auth_client):
    """他人个人节点一律 404（不泄露存在性）。"""
    member = await auth_client("chen.shu@team.dev")

    response = await member.get("/api/files/1")

    assert response.status_code == 404


async def test_drive_grid_view_and_sort(auth_client):
    """P1：网格视图与排序参数均可用。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    grid = await http_client.get("/drive?view=grid&sort=name")
    api = await http_client.get("/api/files?view=grid&sort=name")

    assert grid.status_code == 200
    assert api.status_code == 200
    items = api.json()["data"]["items"]
    # 约定：文件夹永远排在文件前面，同组内按名称升序
    dirs = [item["name"] for item in items if item["is_dir"]]
    files = [item["name"] for item in items if not item["is_dir"]]
    assert dirs == sorted(dirs), "文件夹应按名称升序"
    assert files == sorted(files), "文件应按名称升序"
    assert items[: len(dirs)] == [item for item in items if item["is_dir"]], "文件夹应排在前面"
