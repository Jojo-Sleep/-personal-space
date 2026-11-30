"""邀请码管理（`PATCH/DELETE /api/invites/{id}`）与分享链接删除、短链 scheme。

覆盖产品口径里的几条硬约束：
- 改角色 / 有效期（0 = 永久）/ 次数上限都立刻生效并落库；
- **省略** `expires_in_days` = 保持原有效期，已过期的不会因为改别的字段续期；
- 新次数上限小于已用次数 → 422，不允许把已发出的邀请"改小到作废"；
- 只读成员（viewer）改或删 → 403，不存在的 id → 404；
- 删除后管理列表 / 空间详情 `links` 不再出现；
- 分享短链带 `https://` scheme。
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import update

from app.db.base import app_time
from app.models.space import SpaceInvite
from conftest import (
    ADMIN_EMAIL,
    LIN_EMAIL,
    OPS_EMAIL,
    VIEWER_EMAIL,
    data_of,
    err_of,
)

pytestmark = pytest.mark.asyncio

SPACE_ID = 1  # 设计共建
SHARE_CODE = "design-a7f3"


async def _create_invite(owner, **body) -> dict:
    """在空间 1 造一个邀请，返回 payload。"""
    created = data_of(
        await owner.post(
            f"/api/spaces/{SPACE_ID}/invites", json={"role": "viewer", **body}
        )
    )
    return created["invite"]


async def _invite_ids(owner) -> list[int]:
    listing = data_of(await owner.get(f"/api/spaces/{SPACE_ID}/invites"))
    return [row["id"] for row in listing["invites"]]


# ---------------------------------------------------------------------------
# 改设置
# ---------------------------------------------------------------------------


async def test_patch_invite_role_takes_effect(auth_client):
    """改角色：响应与列表都变成新角色。"""
    owner = await auth_client(LIN_EMAIL)
    invite = await _create_invite(owner, role="viewer")
    assert invite["role"] == "viewer"

    updated = data_of(
        await owner.patch(f"/api/invites/{invite['id']}", json={"role": "admin"})
    )["invite"]

    assert updated["role"] == "admin"
    assert updated["role_label"] == "管理员"

    listing = data_of(await owner.get(f"/api/spaces/{SPACE_ID}/invites"))["invites"]
    assert {row["id"]: row["role"] for row in listing}[invite["id"]] == "admin"


async def test_patch_invite_expiry_zero_means_permanent(auth_client):
    """`expires_in_days=0` → `expires_at=None`，文案变成「永久有效」。"""
    owner = await auth_client(LIN_EMAIL)
    invite = await _create_invite(owner, expires_in_days=7)
    assert invite["expires_at"] is not None

    updated = data_of(
        await owner.patch(f"/api/invites/{invite['id']}", json={"expires_in_days": 0})
    )["invite"]

    assert updated["expires_at"] is None
    assert updated["expiry_text"] == "永久有效"


async def test_patch_invite_omitted_expiry_does_not_renew(auth_client, dbsession):
    """只改角色、不传有效期：已过期的邀请仍是过期，不会顺手续期。"""
    owner = await auth_client(LIN_EMAIL)
    invite = await _create_invite(owner, expires_in_days=1)

    await dbsession.execute(
        update(SpaceInvite)
        .where(SpaceInvite.id == invite["id"])
        .values(expires_at=app_time() - timedelta(days=1))
    )
    await dbsession.commit()

    updated = data_of(
        await owner.patch(f"/api/invites/{invite['id']}", json={"role": "editor"})
    )["invite"]

    assert updated["role"] == "editor"
    assert updated["status"] == "expired", "改角色不应把过期邀请续期"
    assert updated["expires_at"] is not None


async def test_patch_invite_max_uses(auth_client):
    """次数上限：改成正整数生效，改回 `null` = 不限次数。"""
    owner = await auth_client(LIN_EMAIL)
    invite = await _create_invite(owner)

    limited = data_of(
        await owner.patch(f"/api/invites/{invite['id']}", json={"max_uses": 3})
    )["invite"]
    assert limited["max_uses"] == 3
    assert limited["uses_text"] == "已用 0 / 3 次"

    unlimited = data_of(
        await owner.patch(f"/api/invites/{invite['id']}", json={"max_uses": None})
    )["invite"]
    assert unlimited["max_uses"] is None
    assert "不限次数" in unlimited["uses_text"]


async def test_patch_invite_max_uses_below_used_count_is_422(auth_client):
    """新上限 < 已用次数 → 422，且文案带上已用次数。"""
    owner = await auth_client(LIN_EMAIL)
    invite = await _create_invite(owner, max_uses=5)
    code = invite["code"]

    first = await auth_client(ADMIN_EMAIL)
    assert (await first.post(f"/api/join/{code}")).status_code == 200
    second = await auth_client(OPS_EMAIL)
    assert (await second.post(f"/api/join/{code}")).status_code == 200

    response = await owner.patch(
        f"/api/invites/{invite['id']}", json={"max_uses": 1}
    )

    assert response.status_code == 422
    assert err_of(response)["code"] == "VALIDATION_ERROR"
    assert "使用次数不能小于已使用次数 2" in response.json()["message"]


async def test_patch_invite_rejects_illegal_values(auth_client):
    """非法角色 / 越界有效期 / 越界次数一律 422。"""
    owner = await auth_client(LIN_EMAIL)
    invite = await _create_invite(owner)

    for body in (
        {"role": "owner"},
        {"expires_in_days": 366},
        {"expires_in_days": -1},
        {"max_uses": 0},
        {"max_uses": 1000},
    ):
        response = await owner.patch(f"/api/invites/{invite['id']}", json=body)
        assert response.status_code == 422, f"{body} 应被拒绝：{response.text[:200]}"


# ---------------------------------------------------------------------------
# 权限与 404
# ---------------------------------------------------------------------------


async def test_viewer_cannot_update_or_delete_invite(auth_client):
    """只读成员（李潇）改 / 删邀请 → 403。"""
    owner = await auth_client(LIN_EMAIL)
    invite = await _create_invite(owner)
    viewer = await auth_client(VIEWER_EMAIL)

    patched = await viewer.patch(
        f"/api/invites/{invite['id']}", json={"role": "editor"}
    )
    assert patched.status_code == 403
    assert err_of(patched)["code"] == "FORBIDDEN"

    deleted = await viewer.delete(f"/api/invites/{invite['id']}")
    assert deleted.status_code == 403
    assert err_of(deleted)["code"] == "FORBIDDEN"


async def test_missing_invite_is_404(auth_client):
    """不存在的邀请 id → 404（改与删都一样）。"""
    owner = await auth_client(LIN_EMAIL)

    patched = await owner.patch("/api/invites/99999", json={"role": "editor"})
    assert patched.status_code == 404

    deleted = await owner.delete("/api/invites/99999")
    assert deleted.status_code == 404


# ---------------------------------------------------------------------------
# 删除
# ---------------------------------------------------------------------------


async def test_delete_invite_removes_it_from_list(auth_client):
    """删除后 `GET /api/spaces/{id}/invites` 不再出现该邀请。"""
    owner = await auth_client(LIN_EMAIL)
    invite = await _create_invite(owner)
    assert invite["id"] in await _invite_ids(owner)

    deleted = data_of(await owner.delete(f"/api/invites/{invite['id']}"))

    assert deleted == {"ok": True, "id": invite["id"]}
    assert invite["id"] not in await _invite_ids(owner)


async def test_delete_share_removes_it_from_space_detail(auth_client):
    """删除分享链接后，空间详情 `links` 里不再出现。"""
    owner = await auth_client(LIN_EMAIL)

    detail = data_of(await owner.get(f"/api/spaces/{SPACE_ID}"))
    target = next(link for link in detail["links"] if link["code"] == SHARE_CODE)

    deleted = data_of(await owner.delete(f"/api/shares/{target['id']}"))
    assert deleted == {"ok": True, "id": target["id"]}

    after = data_of(await owner.get(f"/api/spaces/{SPACE_ID}"))
    assert SHARE_CODE not in [link["code"] for link in after["links"]]


async def test_delete_share_requires_reshare_privilege(auth_client):
    """只读成员删分享链接 → 403（与 PATCH 同源鉴权）。"""
    viewer = await auth_client(VIEWER_EMAIL)
    response = await viewer.delete("/api/shares/1")
    assert response.status_code == 403
    assert err_of(response)["code"] == "FORBIDDEN"


async def test_share_urls_include_scheme(auth_client):
    """链接卡里的 `url` 必须带 `https://`，前端可以直接复制打开。"""
    owner = await auth_client(LIN_EMAIL)
    detail = data_of(await owner.get(f"/api/spaces/{SPACE_ID}"))

    assert detail["links"], "空间 1 至少应有一条演示链接"
    for link in detail["links"]:
        assert link["url"].startswith("https://space.zhiyuan.dev/s/"), (
            f"短链缺少 scheme：{link['url']}"
        )
