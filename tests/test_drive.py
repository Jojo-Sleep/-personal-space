"""云空间（D2/M2）：面包屑、目录项数、上传/上限/配额、软删除与还原、viewer 越权。

全部断言在 `/api/files*` 上：SPA 的 `DriveView` 只是把这批 JSON 喂给 `FileRow` /
`Drawer` / 分页组件。页面壳本身由 `test_pages.py` 负责，不在这里重复。
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models.file import FileNode
from conftest import LIN_EMAIL, VIEWER_EMAIL, data_of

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
    return data_of(await http_client.get("/api/files"))["quota"]


async def test_breadcrumb_three_levels(auth_client, dbsession):
    """云空间 / 设计稿 / 2026-Q4 三级面包屑完整且顺序正确。"""
    http_client = await auth_client(LIN_EMAIL)
    q4_id = await _node_id(dbsession, "2026-Q4")

    data = data_of(await http_client.get("/api/files", params={"folder": q4_id}))

    names = [crumb["name"] for crumb in data["breadcrumb"]]
    assert names == ["云空间", "设计稿", "2026-Q4"], f"面包屑顺序不对：{names}"
    assert data["breadcrumb"][-1]["current"] is True
    assert data["breadcrumb"][0]["href"] == "/drive?folder="
    assert data["root"]["label"] == "云空间"
    assert data["root"]["owner_type"] == "user"


async def test_q4_lists_two_folders_and_six_files(auth_client, dbsession):
    """2026-Q4 目录 8 项 = 2 文件夹 + 6 文件（PRD §6.4）。"""
    http_client = await auth_client(LIN_EMAIL)
    q4_id = await _node_id(dbsession, "2026-Q4")

    data = data_of(await http_client.get("/api/files", params={"folder": q4_id}))

    assert data["total"] == 8, f"2026-Q4 应为 8 项，实际 {data['total']}"
    dirs = [item for item in data["items"] if item["is_dir"]]
    files = [item for item in data["items"] if not item["is_dir"]]
    assert len(dirs) == 2 and len(files) == 6
    assert {item["name"] for item in dirs} == {"首页改版", "组件库"}


async def test_root_listing_exposes_masks_root_and_sort_options(auth_client):
    """`/api/files` 的 SPA 新增语义字段齐全（masks / root / spaces / sort_options）。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/files"))

    assert data["masks"] == {
        "can_upload": True,
        "can_edit": True,
        "can_delete": True,
        "can_share": True,
    }
    assert data["root"]["label"] == "云空间"
    assert set(data) >= {"items", "breadcrumb", "total", "quota", "masks", "root", "spaces",
                         "sort_options", "view", "trash"}
    assert len(data["sort_options"]) >= 4


async def test_trash_mode_only_allows_delete(auth_client):
    """`trash=1`：masks 只保留 `can_delete`，并给出回收站横幅与条数。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/files", params={"trash": 1}))

    assert data["trash"] is True
    assert data["masks"] == {
        "can_upload": False,
        "can_edit": False,
        "can_delete": True,
        "can_share": False,
    }
    assert data["trash_count"] == len(data["items"]) > 0
    assert "仍占用配额" in data["trash_banner"]


async def test_upload_under_limit_increases_quota(auth_client):
    """≤10MB 上传成功：返回的 `size` 与写入字节一致，配额已用同步增加。"""
    http_client = await auth_client(LIN_EMAIL)
    before = await _quota(http_client)
    payload = b"qa-upload-" * 1024  # 11 KB

    data = data_of(
        await http_client.post(
            "/api/files/upload",
            files={"file": ("qa-小文件.txt", payload, "text/plain")},
            data={"owner_type": "user"},
        )
    )

    assert data["size"] == len(payload)
    assert data["name"] == "qa-小文件.txt"
    assert data["quota"]["used"] == before["used"] + len(payload)
    assert data["quota"]["occupied"] == before["occupied"] + len(payload)

    # 字节一致性：下载回来的内容必须与上传完全相等
    downloaded = await http_client.get(f"/api/files/{data['node_id']}/download")
    assert downloaded.content == payload


async def test_upload_over_limit_rejected(auth_client):
    """10MB 上限：超限被拒（413 FILE_TOO_LARGE），且不写配额。"""
    http_client = await auth_client(LIN_EMAIL)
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
    http_client = await auth_client(LIN_EMAIL)
    payload = b"delete-me" * 100
    upload = data_of(
        await http_client.post(
            "/api/files/upload",
            files={"file": ("qa-待删除.txt", payload, "text/plain")},
            data={"owner_type": "user"},
        )
    )
    node_id = upload["node_id"]
    before = await _quota(http_client)

    deleted = data_of(await http_client.delete(f"/api/files/{node_id}"))

    after = deleted["quota"]
    assert after["occupied"] == before["occupied"], "软删除不应释放配额总量"
    assert after["trash"] == before["trash"] + len(payload)
    assert after["used"] == before["used"] - len(payload)

    trash = data_of(await http_client.get("/api/files", params={"trash": 1}))
    assert "qa-待删除.txt" in {item["name"] for item in trash["items"]}

    listing = data_of(await http_client.get("/api/files"))
    assert "qa-待删除.txt" not in {item["name"] for item in listing["items"]}

    restored = data_of(await http_client.post(f"/api/files/{node_id}/restore"))
    assert restored["ok"] is True

    listing_after = data_of(await http_client.get("/api/files"))
    assert "qa-待删除.txt" in {item["name"] for item in listing_after["items"]}
    trash_after = data_of(await http_client.get("/api/files", params={"trash": 1}))
    assert "qa-待删除.txt" not in {item["name"] for item in trash_after["items"]}


async def test_viewer_cannot_create_folder_in_space(auth_client):
    """李潇（设计共建 viewer）建目录 → 403 FORBIDDEN。"""
    viewer = await auth_client(VIEWER_EMAIL)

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
    """网格视图与排序参数：文件夹永远在前，同组内按名称升序。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/files", params={"view": "grid", "sort": "name"}))

    assert data["view"] == "grid"
    items = data["items"]
    dirs = [item["name"] for item in items if item["is_dir"]]
    files = [item["name"] for item in items if not item["is_dir"]]
    assert dirs == sorted(dirs), "文件夹应按名称升序"
    assert files == sorted(files), "文件应按名称升序"
    assert [item["is_dir"] for item in items] == sorted(
        (item["is_dir"] for item in items), reverse=True
    ), "文件夹应排在前面"


async def test_search_filters_directory_listing(auth_client):
    """`?q=` 在当前目录内过滤（文件名包含关键词）。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/files", params={"q": "设计稿"}))

    assert data["items"], "「设计稿」应有命中"
    assert all("设计稿" in item["name"] for item in data["items"])
