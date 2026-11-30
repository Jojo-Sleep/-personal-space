"""在线文档（新建 / 读内容 / 存内容）的接口与权限覆盖。

覆盖点（对应本轮需求）：
1. 四种 kind 都能新建，节点是文件且扩展名/体积正确；
2. 新建出来的 docx/xlsx/pptx 下载后是**合法 ZIP**（OOXML 的最低证据，防止空壳文件）；
3. `GET /content` → `PUT /content` → `GET /content` 往返一致（文本 + Excel）；
4. 保存后 `node.size` 与配额账本 `used_bytes` 的增量一致；
5. 空间权限：viewer 存不进去（403），editor 可以（200）；
6. 不支持的类型（zip）返回 `kind="unsupported"` 且 `editable=false`；
7. 两种降级：种子占位文件（字节不是真 OOXML）与存储对象缺失。
"""

from __future__ import annotations

import io
import zipfile

import pytest
from sqlalchemy import select

from app.models.file import OWNER_SPACE, FileNode
from app.services import storage as storagesvc
from conftest import LIN_EMAIL, MEMBER_EMAIL, VIEWER_EMAIL, data_of, err_of

pytestmark = pytest.mark.asyncio

LIN_ID = 1
SPACE_DESIGN_ID = 1  # 设计共建：lin=owner / chen=editor / li=viewer

DOC_ENDPOINT = "/api/files/doc"


async def _create(http_client, kind: str, **extra) -> dict:
    """调新建接口并返回 data。"""
    body = {"owner_type": "user", "kind": kind, **extra}
    return data_of(await http_client.post(DOC_ENDPOINT, json=body))


def _zip_names(payload: bytes) -> set[str]:
    """把下载到的字节当 ZIP 解开（坏文件会在这里抛 BadZipFile）。"""
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        return set(archive.namelist())


# ---------------------------------------------------------------------------
# 1. 新建
# ---------------------------------------------------------------------------


async def test_create_all_four_kinds(auth_client, dbsession):
    """四种文档都能新建：is_dir=False、扩展名正确、size>0。"""
    http_client = await auth_client(LIN_EMAIL)
    expected = {
        "word": (".docx", "新建文档.docx"),
        "excel": (".xlsx", "新建表格.xlsx"),
        "ppt": (".pptx", "新建演示.pptx"),
        "text": (".txt", "新建文本.txt"),
    }

    for kind, (ext, default_name) in expected.items():
        created = await _create(http_client, kind)

        assert created["kind"] == kind
        assert created["name"] == default_name, f"{kind} 默认名应为 {default_name}"
        assert created["name"].endswith(ext)
        assert created["size"] > 0, f"{kind} 初始内容不能为空"
        assert created["quota"]["used"] >= created["size"]

        dbsession.expire_all()
        node = await dbsession.get(FileNode, created["node_id"])
        assert node is not None
        assert node.is_dir is False
        assert node.name == created["name"]
        assert int(node.size) == created["size"]
        assert node.storage_key, "新建文档必须落盘"


async def test_create_keeps_user_extension_and_dedupes(auth_client, dbsession):
    """用户给的名字优先（缺扩展名自动补），同名自动加 (1)。"""
    http_client = await auth_client(LIN_EMAIL)

    bare = await _create(http_client, "word", name="QA 无扩展名")
    assert bare["name"] == "QA 无扩展名.docx", "缺扩展名时应补上 kind 的扩展名"

    custom = await _create(http_client, "word", name="QA 自定义.md")
    assert custom["name"] == "QA 自定义.md", "用户给了别的扩展名就以用户为准"

    again = await _create(http_client, "text")
    twice = await _create(http_client, "text")
    assert again["name"] == "新建文本.txt"
    assert twice["name"] == "新建文本(1).txt"


async def test_create_rejects_bad_kind_and_slash_name(auth_client):
    """非法 kind → 422；名字含斜杠 → 422。"""
    http_client = await auth_client(LIN_EMAIL)

    bad_kind = await http_client.post(DOC_ENDPOINT, json={"kind": "pdf"})
    assert bad_kind.status_code == 422
    assert err_of(bad_kind)["code"] == "VALIDATION_ERROR"

    bad_name = await http_client.post(
        DOC_ENDPOINT, json={"kind": "word", "name": "a/b.docx"}
    )
    assert bad_name.status_code == 422
    assert "斜杠" in err_of(bad_name)["message"]


# ---------------------------------------------------------------------------
# 2. 下载必须是真文件
# ---------------------------------------------------------------------------


async def test_downloaded_office_files_are_valid_ooxml(auth_client):
    """docx/xlsx/pptx 下载后是合法 ZIP 且含 `[Content_Types].xml`。"""
    http_client = await auth_client(LIN_EMAIL)

    for kind in ("word", "excel", "ppt"):
        created = await _create(http_client, kind)
        response = await http_client.get(f"/api/files/{created['node_id']}/download")

        assert response.status_code == 200
        names = _zip_names(response.content)
        assert "[Content_Types].xml" in names, f"{kind} 不是有效的 OOXML 容器"
        assert any(name.endswith(".xml") for name in names)


# ---------------------------------------------------------------------------
# 3. 读 → 存 → 再读
# ---------------------------------------------------------------------------


async def test_text_content_roundtrip(auth_client):
    """文本文档：初始提示语可读、保存后原样读回、editable=True。"""
    http_client = await auth_client(LIN_EMAIL)
    created = await _create(http_client, "text")
    node_id = created["node_id"]

    before = data_of(await http_client.get(f"/api/files/{node_id}/content"))
    assert before["kind"] == "text"
    assert before["editable"] is True
    assert before["id"] == node_id
    assert before["text"].strip(), "新建文本文档应有初始提示语"

    new_text = "第一行\n第二行\n\n第四行\n"
    saved = data_of(
        await http_client.put(f"/api/files/{node_id}/content", json={"text": new_text})
    )
    assert saved["ok"] is True
    assert saved["size"] == len(new_text.encode("utf-8"))

    after = data_of(await http_client.get(f"/api/files/{node_id}/content"))
    assert after["text"] == new_text, "纯文本往返必须逐字节一致"
    assert after["size_text"] == saved["size_text"]


async def test_excel_content_roundtrip(auth_client):
    """Excel：Tab 分隔的表格往返一致。

    已知归一化点：行内逗号会在保存时拆成列（`build_bytes` 的 CSV 友好设计），
    行尾的空单元格不写进文件，因此也不回来（空列不携带信息）。
    """
    http_client = await auth_client(LIN_EMAIL)
    created = await _create(http_client, "excel")
    node_id = created["node_id"]

    sheet = "项目\t数量\n设计稿\t12\n合计\t3"
    await http_client.put(f"/api/files/{node_id}/content", json={"text": sheet})

    after = data_of(await http_client.get(f"/api/files/{node_id}/content"))
    assert after["kind"] == "excel"
    assert after["editable"] is True
    assert after["text"].rstrip("\n") == sheet.rstrip("\n")


async def test_ppt_content_roundtrip_with_pages(auth_client):
    """PPT：单独一行 `---` 分页，标题在最前，往返一致。"""
    http_client = await auth_client(LIN_EMAIL)
    created = await _create(http_client, "ppt")
    node_id = created["node_id"]

    slides = "封面标题\n要点甲\n要点乙\n---\n第二页标题\n要点丙"
    await http_client.put(f"/api/files/{node_id}/content", json={"text": slides})

    after = data_of(await http_client.get(f"/api/files/{node_id}/content"))
    assert after["kind"] == "ppt"
    assert after["text"].rstrip("\n") == slides


async def test_word_content_roundtrip_keeps_blank_lines(auth_client):
    """Word：空行保留成空段落（用户的排版意图不能丢）。"""
    http_client = await auth_client(LIN_EMAIL)
    created = await _create(http_client, "word")
    node_id = created["node_id"]

    body = "标题\n\n正文第一段\n正文第二段"
    await http_client.put(f"/api/files/{node_id}/content", json={"text": body})

    after = data_of(await http_client.get(f"/api/files/{node_id}/content"))
    assert after["text"].rstrip("\n") == body


async def test_save_rejects_non_string_text(auth_client):
    """`text` 不是字符串 → 422（不允许 null / number / 对象）。"""
    http_client = await auth_client(LIN_EMAIL)
    created = await _create(http_client, "text")

    response = await http_client.put(
        f"/api/files/{created['node_id']}/content", json={"text": None}
    )

    assert response.status_code == 422
    assert "字符串" in err_of(response)["message"]


# ---------------------------------------------------------------------------
# 4. 体积与配额
# ---------------------------------------------------------------------------


async def test_save_updates_size_and_quota(auth_client, dbsession):
    """保存后 node.size 等于新字节数，配额 `occupied` 的增量等于体积差。"""
    http_client = await auth_client(LIN_EMAIL)
    created = await _create(http_client, "text")
    node_id = created["node_id"]

    quota_before = data_of(await http_client.get("/api/files"))["quota"]
    payload = "配额校验" * 1000  # 4000 字符 / 12000 字节
    saved = data_of(
        await http_client.put(f"/api/files/{node_id}/content", json={"text": payload})
    )
    quota_after = data_of(await http_client.get("/api/files"))["quota"]

    assert saved["size"] == len(payload.encode("utf-8"))
    assert quota_after["occupied"] - quota_before["occupied"] == (
        saved["size"] - created["size"]
    )

    dbsession.expire_all()
    node = await dbsession.get(FileNode, node_id)
    assert node is not None
    assert int(node.size) == saved["size"]
    assert node.sha256, "保存后必须重算 sha256"


# ---------------------------------------------------------------------------
# 5. 空间权限
# ---------------------------------------------------------------------------


async def test_space_viewer_cannot_save_editor_can(auth_client):
    """共享空间：viewer 的 `editable=false` 且 PUT 403，editor 可以 200。"""
    owner = await auth_client(LIN_EMAIL)
    created = await _create(
        owner, "text", owner_type=OWNER_SPACE, owner_id=SPACE_DESIGN_ID
    )
    node_id = created["node_id"]

    viewer = await auth_client(VIEWER_EMAIL)
    readable = data_of(await viewer.get(f"/api/files/{node_id}/content"))
    assert readable["kind"] == "text"
    assert readable["editable"] is False, "只读角色不应看到可编辑状态"

    denied = await viewer.put(f"/api/files/{node_id}/content", json={"text": "改不动"})
    assert denied.status_code == 403
    assert err_of(denied)["code"] == "FORBIDDEN"

    editor = await auth_client(MEMBER_EMAIL)
    assert data_of(await editor.get(f"/api/files/{node_id}/content"))["editable"] is True
    allowed = await editor.put(f"/api/files/{node_id}/content", json={"text": "陈舒改名"})
    assert allowed.status_code == 200
    assert data_of(await editor.get(f"/api/files/{node_id}/content"))["text"] == "陈舒改名"


async def test_create_document_in_space_requires_upload_permission(auth_client):
    """共享空间新建文档：viewer 403，editor 200 且带 space_id。"""
    viewer = await auth_client(VIEWER_EMAIL)
    denied = await viewer.post(
        DOC_ENDPOINT,
        json={"owner_type": OWNER_SPACE, "owner_id": SPACE_DESIGN_ID, "kind": "text"},
    )
    assert denied.status_code == 403

    editor = await auth_client(MEMBER_EMAIL)
    created = await _create(
        editor, "word", owner_type=OWNER_SPACE, owner_id=SPACE_DESIGN_ID
    )
    assert created["node_id"] > 0
    assert created["name"] == "新建文档.docx"


# ---------------------------------------------------------------------------
# 6/7. 降级：不支持类型、占位文件、存储缺失
# ---------------------------------------------------------------------------


async def test_unsupported_type_content(auth_client):
    """zip 之类：kind=unsupported、text 为空、editable=false、有提示。"""
    http_client = await auth_client(LIN_EMAIL)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("readme.txt", "hello")
    upload = data_of(
        await http_client.post(
            "/api/files/upload",
            files={"file": ("QA 内容包.zip", archive.getvalue(), "application/zip")},
            data={"owner_type": "user"},
        )
    )

    content = data_of(await http_client.get(f"/api/files/{upload['node_id']}/content"))

    assert content["kind"] == "unsupported"
    assert content["text"] == ""
    assert content["editable"] is False
    assert "不支持" in content["hint"]

    # 不支持的类型也不能保存
    denied = await http_client.put(
        f"/api/files/{upload['node_id']}/content", json={"text": "硬写"}
    )
    assert denied.status_code == 422


async def test_folder_content_is_rejected(auth_client, dbsession):
    """文件夹读/写内容都返回 422（不是 500）。"""
    http_client = await auth_client(LIN_EMAIL)
    result = await dbsession.execute(
        select(FileNode.id).where(
            FileNode.owner_type == "user",
            FileNode.owner_id == LIN_ID,
            FileNode.is_dir.is_(True),
        )
    )
    folder_id = int(result.scalars().first())

    read = await http_client.get(f"/api/files/{folder_id}/content")
    assert read.status_code == 422
    write = await http_client.put(f"/api/files/{folder_id}/content", json={"text": "x"})
    assert write.status_code == 422


async def test_seed_placeholder_docx_degrades_to_readonly(auth_client, dbsession):
    """种子里的 `年度计划.docx` 只有占位字节：不抛错，降级为只读空内容。"""
    http_client = await auth_client(LIN_EMAIL)
    result = await dbsession.execute(
        select(FileNode.id).where(
            FileNode.owner_type == "user",
            FileNode.owner_id == LIN_ID,
            FileNode.name == "年度计划.docx",
        )
    )
    node_id = int(result.scalars().first())

    content = data_of(await http_client.get(f"/api/files/{node_id}/content"))

    assert content["kind"] == "word", "扩展名仍是 docx，类型不该被抹成 unsupported"
    assert content["text"] == ""
    assert content["editable"] is False, "占位文件即使本人也不可编辑（写进去只会清空）"
    assert content["hint"]


async def test_save_text_file_without_storage_key_creates_one(auth_client, dbsession):
    """种子文本文件没有存储键（只有元数据）：保存时应补建对象，而不是报错。"""
    http_client = await auth_client(LIN_EMAIL)
    result = await dbsession.execute(
        select(FileNode.id, FileNode.name).where(
            FileNode.owner_type == "user",
            FileNode.owner_id == LIN_ID,
            FileNode.is_dir.is_(False),
            FileNode.storage_key.is_(None),
            FileNode.mime.like("text/%"),
            FileNode.deleted_at.is_(None),
        )
    )
    row = result.first()
    if row is None:
        pytest.skip("种子数据里没有「无存储键的文本文件」")

    node_id = int(row.id)
    saved = data_of(
        await http_client.put(f"/api/files/{node_id}/content", json={"text": "补建对象"})
    )
    assert saved["size"] == len("补建对象".encode("utf-8"))

    after = data_of(await http_client.get(f"/api/files/{node_id}/content"))
    assert after["text"] == "补建对象"

    dbsession.expire_all()
    node = await dbsession.get(FileNode, node_id)
    assert node is not None
    assert node.storage_key, "保存后必须补上存储键"
    assert storagesvc.get_storage().exists(node.storage_key)


async def test_missing_storage_object_degrades_to_readonly(auth_client, dbsession):
    """存储对象被删掉（只复制了库没复制文件）：返回占位提示而不是 500。"""
    http_client = await auth_client(LIN_EMAIL)
    created = await _create(http_client, "word")
    node_id = created["node_id"]

    dbsession.expire_all()
    node = await dbsession.get(FileNode, node_id)
    assert node is not None and node.storage_key
    storagesvc.get_storage().delete(node.storage_key)

    content = data_of(await http_client.get(f"/api/files/{node_id}/content"))

    assert content["kind"] == "word"
    assert content["text"] == ""
    assert content["editable"] is False
    assert "占位" in content["hint"]

    # 占位文件仍可被覆盖保存（key 会按需重建）
    saved = data_of(
        await http_client.put(f"/api/files/{node_id}/content", json={"text": "救回来了"})
    )
    assert saved["size"] > 0
    after = data_of(await http_client.get(f"/api/files/{node_id}/content"))
    assert after["editable"] is True
    assert after["text"].rstrip("\n") == "救回来了"
