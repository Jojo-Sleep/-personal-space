"""空间生命周期：成员退出、所有权转让、解散空间。

对应产品规则（本轮需求）：
1. 空间属于所有者时，他**没有**"直接退出"这一项 —— 只能二选一：
   解散整个空间（连带文件），或把所有权转给别人然后自己退出；
2. 空间属于普通成员时，直接退出，他上传的文件留在空间里。

这里除了接口状态码，重点盯**副作用**：`space_member` 行、`member_count`、
`file_node`、`quota_usage`、`share_link`、`space_invite`、磁盘对象，以及
`/api/spaces` + `/api/bootstrap` 两处计数是否同步（历史上首页与列表就因此不一致）。
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.config import settings
from app.models.file import OWNER_SPACE, FileNode, QuotaUsage
from app.models.ops import ActivityLog
from app.models.share import ShareLink
from app.models.space import Space, SpaceInvite, SpaceMember
from app.services import storage as storagesvc
from conftest import (
    FULL_QUOTA_EMAIL,
    LIN_EMAIL,
    MEMBER_EMAIL,
    VIEWER_EMAIL,
    data_of,
    err_of,
)

pytestmark = pytest.mark.asyncio

SPACE_DESIGN = 1  # 设计共建：lin=owner / chen=editor / zhou=editor / li=viewer
SPACE_CLUB = 3  # 读书会：zhou=owner / chen=editor / li=viewer
LIN_ID = 1
CHEN_ID = 2
ZHOU_ID = 3
LI_ID = 4
WANG_ID = 5  # 王砚：设计共建里的**影子成员**（is_shadow=True）
WANGXIAO_EMAIL = "wang.xiao@team.dev"  # 与设计共建无关的站内用户
ZHOU_EMAIL = "zhou.ye@team.dev"


@pytest.fixture
def isolated_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把存储目录复制到本用例私有目录。

    `conftest` 为了省 copytree 开销让所有用例共享种子存储目录，而解散空间会
    **真的删磁盘对象**——不隔离的话，本用例会顺手删掉后面用例还要读的种子文件。
    """
    source = Path(os.environ["PS_STORAGE_DIR"])
    target = tmp_path / "isolated-files"
    if source.exists():
        shutil.copytree(source, target, dirs_exist_ok=True)
    monkeypatch.setattr(settings, "STORAGE_DIR", target)
    monkeypatch.setattr(storagesvc, "_storage", None)
    return target


async def _count(model, *where) -> int:
    """简单计数（直接读库，不走接口）。"""
    from conftest import session_module

    async with session_module.SessionLocal() as session:
        stmt = select(func.count()).select_from(model)
        for clause in where:
            stmt = stmt.where(clause)
        return int((await session.execute(stmt)).scalar_one() or 0)


async def _space_row(space_id: int) -> Space | None:
    """取空间行（不存在返回 None）。"""
    from conftest import session_module

    async with session_module.SessionLocal() as session:
        return await session.get(Space, space_id)


async def _member_role(space_id: int, user_id: int) -> str:
    """成员角色（不是成员返回空串）。"""
    from conftest import session_module

    async with session_module.SessionLocal() as session:
        row = (
            await session.execute(
                select(SpaceMember.role).where(
                    SpaceMember.space_id == space_id,
                    SpaceMember.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
    return str(row) if row else ""


# ---------------------------------------------------------------------------
# 卡片字段：前端靠 is_owner / role_label 决定显示哪个菜单项
# ---------------------------------------------------------------------------


async def test_cards_expose_owner_flag_and_role(auth_client):
    """所有者卡片 `is_owner=true`，成员卡片带中文角色名。"""
    lin = await auth_client(LIN_EMAIL)
    data = data_of(await lin.get("/api/spaces"))
    card = next(item for item in data["cards"] if item["space"]["id"] == SPACE_DESIGN)
    assert card["is_owner"] is True
    assert card["role"] == "owner"
    assert card["role_label"] == "所有者"
    assert card["owner_id"] == LIN_ID

    chen = await auth_client(MEMBER_EMAIL)
    data = data_of(await chen.get("/api/spaces"))
    card = next(item for item in data["cards"] if item["space"]["id"] == SPACE_DESIGN)
    assert card["is_owner"] is False
    assert card["role"] == "editor"
    assert card["role_label"] == "编辑"


# ---------------------------------------------------------------------------
# 1. 普通成员退出
# ---------------------------------------------------------------------------


async def test_member_leave_removes_membership_only(auth_client):
    """陈舒退出设计共建：成员行没了，空间和文件都还在，两侧计数同步减 1。"""
    before_files = await _count(FileNode, FileNode.owner_type == OWNER_SPACE, FileNode.owner_id == SPACE_DESIGN)
    assert await _member_role(SPACE_DESIGN, CHEN_ID) == "editor"

    chen = await auth_client(MEMBER_EMAIL)
    data = data_of(await chen.post(f"/api/spaces/{SPACE_DESIGN}/leave", json={}))

    assert data["ok"] is True
    assert data["space_id"] == SPACE_DESIGN
    # 设计共建有 7 行成员（4 真实 + 3 影子），走一个剩 6
    assert data["member_count"] == 6

    assert await _member_role(SPACE_DESIGN, CHEN_ID) == ""
    space = await _space_row(SPACE_DESIGN)
    assert space is not None and space.member_count == 6
    # 文件属于空间，不跟着人走
    assert (
        await _count(FileNode, FileNode.owner_type == OWNER_SPACE, FileNode.owner_id == SPACE_DESIGN)
        == before_files
    )

    # `/api/spaces` 与 `/api/bootstrap`（侧栏）都要少一个空间
    cards = data_of(await chen.get("/api/spaces"))["cards"]
    assert SPACE_DESIGN not in [item["space"]["id"] for item in cards]
    nav = data_of(await chen.get("/api/bootstrap"))["nav"]["spaces"]
    assert SPACE_DESIGN not in [item["id"] for item in nav]
    assert SPACE_CLUB in [item["id"] for item in nav]


async def test_member_leave_twice_is_404(auth_client):
    """退出后再退一次 → 404（不是 200 也不是 403）。"""
    chen = await auth_client(MEMBER_EMAIL)
    data_of(await chen.post(f"/api/spaces/{SPACE_CLUB}/leave", json={}))

    response = await chen.post(f"/api/spaces/{SPACE_CLUB}/leave", json={})
    assert response.status_code == 404
    assert err_of(response)["code"] == "NOT_FOUND"


async def test_outsider_cannot_leave(auth_client):
    """压根不是成员的人调退出 → 404，不泄露空间是否存在。"""
    outsider = await auth_client(WANGXIAO_EMAIL)
    response = await outsider.post(f"/api/spaces/{SPACE_DESIGN}/leave", json={})
    assert response.status_code == 404


async def test_owner_cannot_leave_directly(auth_client):
    """所有者直接退出 → 409，并提示走转让或解散；成员行与所有权都不变。"""
    lin = await auth_client(LIN_EMAIL)
    response = await lin.post(f"/api/spaces/{SPACE_DESIGN}/leave", json={})

    assert response.status_code == 409
    body = err_of(response)
    assert body["code"] == "CONFLICT"
    assert "转让" in body["message"] and "解散" in body["message"]

    assert await _member_role(SPACE_DESIGN, LIN_ID) == "owner"
    space = await _space_row(SPACE_DESIGN)
    assert space is not None and space.owner_id == LIN_ID
    cards = data_of(await lin.get("/api/spaces"))["cards"]
    assert SPACE_DESIGN in [item["space"]["id"] for item in cards]


async def test_viewer_level_member_can_leave(auth_client):
    """只读成员也能自己退出（退出是身份权利，不走 MANAGE_MEMBERS）。"""
    li = await auth_client(VIEWER_EMAIL)
    data = data_of(await li.post(f"/api/spaces/{SPACE_DESIGN}/leave", json={}))
    assert data["ok"] is True
    assert await _member_role(SPACE_DESIGN, LI_ID) == ""


# ---------------------------------------------------------------------------
# 2. 转让所有权（转让后原所有者退出）
# ---------------------------------------------------------------------------


async def test_transfer_moves_owner_and_removes_sender(auth_client):
    """林知远把设计共建转给周野：周野变 owner，林知远不再是成员。"""
    lin = await auth_client(LIN_EMAIL)
    data = data_of(
        await lin.post(f"/api/spaces/{SPACE_DESIGN}/transfer", json={"to_user_id": ZHOU_ID})
    )

    assert data["ok"] is True
    assert data["owner_id"] == ZHOU_ID
    assert data["owner_name"] == "周野"
    assert data["left"] is True
    assert data["member_count"] == 6  # 7 行 → 转出方退出

    space = await _space_row(SPACE_DESIGN)
    assert space is not None and space.owner_id == ZHOU_ID
    assert await _member_role(SPACE_DESIGN, ZHOU_ID) == "owner"
    assert await _member_role(SPACE_DESIGN, LIN_ID) == ""

    # 原所有者已经出局：详情变 restricted，列表里也没有这个空间了
    detail = data_of(await lin.get(f"/api/spaces/{SPACE_DESIGN}"))
    assert detail["restricted"] is True
    cards = data_of(await lin.get("/api/spaces"))["cards"]
    assert SPACE_DESIGN not in [item["space"]["id"] for item in cards]


async def test_new_owner_can_manage_after_transfer(auth_client, dbsession):
    """接手的人立刻拥有所有者能力：可以改角色、可以解散。"""
    lin = await auth_client(LIN_EMAIL)
    data_of(await lin.post(f"/api/spaces/{SPACE_DESIGN}/transfer", json={"to_user_id": ZHOU_ID}))

    zhou = await auth_client(ZHOU_EMAIL)
    detail = data_of(await zhou.get(f"/api/spaces/{SPACE_DESIGN}"))
    assert detail["card"]["is_owner"] is True
    assert detail["card"]["can_manage"] is True

    # 改角色（原先只有所有者能做的操作）
    changed = data_of(
        await zhou.post(f"/api/spaces/{SPACE_DESIGN}/members/{CHEN_ID}", json={"role": "viewer"})
    )
    assert changed["badge"]["role"] == "viewer"

    dissolved = data_of(await zhou.delete(f"/api/spaces/{SPACE_DESIGN}"))
    assert dissolved["ok"] is True


async def test_transfer_to_self_rejected(auth_client):
    """转给自己 → 422。"""
    lin = await auth_client(LIN_EMAIL)
    response = await lin.post(
        f"/api/spaces/{SPACE_DESIGN}/transfer", json={"to_user_id": LIN_ID}
    )
    assert response.status_code == 422
    assert err_of(response)["code"] == "VALIDATION_ERROR"


async def test_transfer_to_shadow_member_rejected(auth_client):
    """影子成员（演示占位、账号登不进来）不能接管空间 → 422。"""
    lin = await auth_client(LIN_EMAIL)
    response = await lin.post(
        f"/api/spaces/{SPACE_DESIGN}/transfer", json={"to_user_id": WANG_ID}
    )
    assert response.status_code == 422
    assert "占位" in err_of(response)["message"]


async def test_transfer_to_outsider_rejected(auth_client):
    """转给不是成员的人 → 422（先邀请再加入）。"""
    lin = await auth_client(LIN_EMAIL)
    response = await lin.post(
        f"/api/spaces/{SPACE_DESIGN}/transfer", json={"to_user_id": 999999}
    )
    assert response.status_code == 422
    assert "还不是这个空间的成员" in err_of(response)["message"]


async def test_transfer_requires_owner(auth_client):
    """编辑 / 只读角色转让所有权 → 403（MANAGE_SPACE 只有 owner 有）。"""
    chen = await auth_client(MEMBER_EMAIL)
    response = await chen.post(
        f"/api/spaces/{SPACE_DESIGN}/transfer", json={"to_user_id": ZHOU_ID}
    )
    assert response.status_code == 403
    assert err_of(response)["code"] == "FORBIDDEN"


async def test_transfer_rejects_bad_payload(auth_client):
    """`to_user_id` 缺失或不是数字 → 422，不是 500。"""
    lin = await auth_client(LIN_EMAIL)
    for payload in ({}, {"to_user_id": "abc"}, {"to_user_id": None}):
        response = await lin.post(f"/api/spaces/{SPACE_DESIGN}/transfer", json=payload)
        assert response.status_code == 422, payload
        assert err_of(response)["code"] == "VALIDATION_ERROR"


# ---------------------------------------------------------------------------
# 3. 解散空间
# ---------------------------------------------------------------------------


async def test_dissolve_purges_everything(auth_client, isolated_storage: Path):
    """解散设计共建：空间/成员/文件/配额/链接/邀请全清，磁盘对象也删掉。"""
    lin = await auth_client(LIN_EMAIL)
    # 先真的往空间里传一个文件：种子里的空间节点多是占位元数据（没有落盘对象），
    # 要验"磁盘也被清理"就得有一个确实存在的对象。
    uploaded = data_of(
        await lin.post(
            "/api/files/upload",
            data={"owner_type": "space", "owner_id": str(SPACE_DESIGN)},
            files={"file": ("解散测试.txt", b"hello space", "text/plain")},
        )
    )
    node = await _node_by_id(uploaded["node_id"])
    assert node is not None and node.storage_key
    sample_path = storagesvc.get_storage().path_of(node.storage_key)
    assert sample_path.is_file()

    before_cards = len(data_of(await lin.get("/api/spaces"))["cards"])

    data = data_of(await lin.delete(f"/api/spaces/{SPACE_DESIGN}"))

    assert data["ok"] is True
    assert data["name"] == "设计共建"
    assert data["files"] > 0
    assert data["freed_bytes"] > 0
    assert data["member_count"] == 7

    # 数据库：空间相关的七张表都干净了
    assert await _space_row(SPACE_DESIGN) is None
    assert await _count(SpaceMember, SpaceMember.space_id == SPACE_DESIGN) == 0
    assert (
        await _count(FileNode, FileNode.owner_type == OWNER_SPACE, FileNode.owner_id == SPACE_DESIGN)
        == 0
    )
    assert (
        await _count(
            QuotaUsage, QuotaUsage.owner_type == OWNER_SPACE, QuotaUsage.owner_id == SPACE_DESIGN
        )
        == 0
    )
    assert await _count(ShareLink, ShareLink.space_id == SPACE_DESIGN) == 0
    assert await _count(SpaceInvite, SpaceInvite.space_id == SPACE_DESIGN) == 0

    # 磁盘：对象真的没了
    assert not sample_path.exists()

    # 接口：详情 404，列表少一张卡
    assert (await lin.get(f"/api/spaces/{SPACE_DESIGN}")).status_code == 404
    assert len(data_of(await lin.get("/api/spaces"))["cards"]) == before_cards - 1
    nav = data_of(await lin.get("/api/bootstrap"))["nav"]["spaces"]
    assert SPACE_DESIGN not in [item["id"] for item in nav]


async def test_dissolve_keeps_activity_trail(auth_client):
    """解散后仍留下一条活动记录（`activity_log.space_id` 无外键，故意保留）。"""
    lin = await auth_client(LIN_EMAIL)
    data_of(await lin.delete(f"/api/spaces/{SPACE_DESIGN}"))

    assert await _count(ActivityLog, ActivityLog.action == "SPACE_DELETED") == 1
    from conftest import session_module

    async with session_module.SessionLocal() as session:
        row = (
            await session.execute(
                select(ActivityLog).where(ActivityLog.action == "SPACE_DELETED")
            )
        ).scalar_one()
    assert row.space_id == SPACE_DESIGN
    assert "设计共建" in row.title


async def test_transfer_and_leave_write_activity(auth_client):
    """转让与退出也进活动流（转让是一次 SPACE_OWNER_CHANGED）。"""
    lin = await auth_client(LIN_EMAIL)
    data_of(await lin.post(f"/api/spaces/{SPACE_DESIGN}/transfer", json={"to_user_id": CHEN_ID}))
    assert await _count(ActivityLog, ActivityLog.action == "SPACE_OWNER_CHANGED") == 1

    li = await auth_client(VIEWER_EMAIL)
    data_of(await li.post(f"/api/spaces/{SPACE_DESIGN}/leave", json={}))
    assert await _count(ActivityLog, ActivityLog.action == "MEMBER_LEFT") == 1


async def test_dissolve_requires_owner(auth_client):
    """编辑角色解散 → 403；空间原封不动。"""
    chen = await auth_client(MEMBER_EMAIL)
    response = await chen.delete(f"/api/spaces/{SPACE_DESIGN}")
    assert response.status_code == 403
    assert err_of(response)["code"] == "FORBIDDEN"
    assert await _space_row(SPACE_DESIGN) is not None


async def test_dissolve_requires_membership(auth_client):
    """外人删别人家空间 → 403（不是 404，因为他能说出 id：这里直接按所有者判定）。"""
    outsider = await auth_client(FULL_QUOTA_EMAIL)
    response = await outsider.delete(f"/api/spaces/{SPACE_DESIGN}")
    assert response.status_code == 403
    assert await _space_row(SPACE_DESIGN) is not None


async def test_dissolve_missing_space_is_404(auth_client):
    """删不存在的空间 → 404。"""
    lin = await auth_client(LIN_EMAIL)
    response = await lin.delete("/api/spaces/99999")
    assert response.status_code == 404


async def test_space_count_matches_after_lifecycle(auth_client):
    """退出之后，首页统计卡与列表页仍然同口径。

    统计卡读 `count_spaces`（COUNT），列表读 `spaces_of_user`（SELECT）——两份实现，
    历史上正是这里漏过 `user_id` 导致首页 4、列表 2。用一轮真实的生命周期操作复验。
    """
    zhou = await auth_client(ZHOU_EMAIL)
    before = data_of(await zhou.get("/api/spaces"))["cards"]
    # 4 号空间「2026 校招」里周野是 admin（所有者是林知远），可以直接退出
    data_of(await zhou.post("/api/spaces/4/leave", json={}))

    cards = data_of(await zhou.get("/api/spaces"))["cards"]
    assert len(cards) == len(before) - 1

    dashboard = data_of(await zhou.get("/api/dashboard"))
    card = next(item for item in dashboard["stats"] if item["key"] == "spaces")
    assert int(str(card["value"]).replace(",", "")) == len(cards)


async def _node_by_id(node_id: int) -> FileNode | None:
    """按 id 取文件节点。"""
    from conftest import session_module

    async with session_module.SessionLocal() as session:
        return await session.get(FileNode, node_id)
