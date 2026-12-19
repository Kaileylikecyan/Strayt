"""项目 CRUD（文档 F4）：type 不可改、软删可恢复。"""

from __future__ import annotations

from app.db.models import File as FileRow
from app.storage.local import get_storage


def _mk(client, auth, name="导游词", type_="recite") -> dict:
    r = client.post("/api/v1/projects", headers=auth, json={"name": name, "type": type_})
    assert r.status_code == 201, r.text
    return r.json()


def test_create_and_list(client, auth) -> None:
    a = _mk(client, auth, "A")
    b = _mk(client, auth, "B", "graph")
    got = client.get("/api/v1/projects", headers=auth).json()
    assert {p["id"] for p in got} == {a["id"], b["id"]}


def test_type_cannot_change(client, auth) -> None:
    """type 决定加工管线，创建后必须锁死。PATCH 里根本没这个字段。"""
    p = _mk(client, auth, type_="recite")
    r = client.patch(f"/api/v1/projects/{p['id']}", headers=auth, params={"name": "改名"})
    assert r.status_code == 200
    assert r.json()["name"] == "改名"
    assert r.json()["type"] == "recite"

    # 试图改 type → Pydantic 拒绝（路由不提供该参数）
    r2 = client.patch(f"/api/v1/projects/{p['id']}", headers=auth, params={"type": "graph"})
    assert r2.status_code in (422, 405)


def test_soft_delete_then_restore(client, auth) -> None:
    p = _mk(client, auth)
    assert client.delete(f"/api/v1/projects/{p['id']}", headers=auth).status_code == 204

    live = client.get("/api/v1/projects", headers=auth).json()
    assert p["id"] not in {x["id"] for x in live}

    trash = client.get("/api/v1/projects", headers=auth, params={"include_deleted": "true"}).json()
    assert p["id"] in {x["id"] for x in trash}

    r = client.post(f"/api/v1/projects/{p['id']}/restore", headers=auth)
    assert r.status_code == 200
    assert r.json()["deleted_at"] is None


def test_soft_delete_moves_files_to_recycle_and_restore_brings_them_back(
    client, auth, db_session
) -> None:
    """删项目必须连带搬走资料实体；恢复项目要一并搬回，不能只复活项目行。"""
    p = _mk(client, auth, "带资料的项目")
    f = client.post(
        f"/api/v1/files?project_id={p['id']}",
        headers=auth,
        files={"file": ("a.pdf", b"%PDF-1.4\nproject recycle\n%%EOF\n", "application/pdf")},
    ).json()
    row = db_session.get(FileRow, f["id"])
    st = get_storage()
    entity = st.abs_path(row.server_path)
    assert entity.exists()

    assert client.delete(f"/api/v1/projects/{p['id']}", headers=auth).status_code == 204
    assert not entity.exists(), "删项目必须把项目内资料实体搬进回收站"

    # 回收站视图：项目在，文件也在（项目在回收站时允许查看其文件）
    trash_files = client.get(
        "/api/v1/files",
        headers=auth,
        params={"project_id": p["id"], "include_deleted": "true"},
    ).json()
    assert [x["id"] for x in trash_files] == [f["id"]]

    r = client.post(f"/api/v1/projects/{p['id']}/restore", headers=auth)
    assert r.status_code == 200, r.text
    assert r.json()["deleted_at"] is None
    assert entity.exists(), "恢复项目必须把资料实体搬回 storage"

    db_session.rollback()
    assert db_session.get(FileRow, f["id"]).deleted_at is None
    live = client.get("/api/v1/files", headers=auth, params={"project_id": p["id"]}).json()
    assert [x["id"] for x in live] == [f["id"]]


def test_project_name_must_be_unique(client, auth) -> None:
    """同名项目会让选项目时选错；软删后允许重用同名（不做 DB 唯一索引）。"""
    a = _mk(client, auth, "同名")
    r = client.post("/api/v1/projects", headers=auth, json={"name": "同名", "type": "recite"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "conflict"

    b = _mk(client, auth, "另一个")
    r2 = client.patch(f"/api/v1/projects/{b['id']}", headers=auth, params={"name": "同名"})
    assert r2.status_code == 409

    # 改成自己现有的名字不该报错
    r3 = client.patch(f"/api/v1/projects/{a['id']}", headers=auth, params={"name": "同名"})
    assert r3.status_code == 200

    # 删掉后同名可重建
    assert client.delete(f"/api/v1/projects/{a['id']}", headers=auth).status_code == 204
    again = client.post("/api/v1/projects", headers=auth, json={"name": "同名", "type": "recite"})
    assert again.status_code == 201, again.text


def test_404_body_shape(client, auth) -> None:
    r = client.get("/api/v1/projects/deadbeef", headers=auth)
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


def _profile(client, auth) -> str:
    key = client.post(
        "/api/v1/settings/api-keys",
        headers=auth,
        json={"provider": "deepseek", "secret": "sk-test-abcdefgh", "label": "测试"},
    ).json()
    r = client.post(
        "/api/v1/settings/model-profiles",
        headers=auth,
        json={"name": "默认档案", "text_key_id": key["id"], "text_model": "deepseek-chat"},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_bind_model_profile_after_create(client, auth) -> None:
    """项目建好后必须能补绑模型档案，否则图谱任务永远报「未绑定」且无从下手。"""
    p = _mk(client, auth, "图谱", "graph")
    assert p["api_profile_json"] is None

    pid = _profile(client, auth)
    r = client.put(
        f"/api/v1/projects/{p['id']}/model-profile",
        headers=auth,
        json={"api_profile_id": pid},
    )
    assert r.status_code == 200, r.text
    assert r.json()["api_profile_json"] == {"model_profile_id": pid}

    r2 = client.put(
        f"/api/v1/projects/{p['id']}/model-profile",
        headers=auth,
        json={"api_profile_id": None},
    )
    assert r2.status_code == 200 and r2.json()["api_profile_json"] is None


def test_create_project_with_profile(client, auth) -> None:
    pid = _profile(client, auth)
    r = client.post(
        "/api/v1/projects",
        headers=auth,
        json={"name": "图谱", "type": "graph", "api_profile_id": pid},
    )
    assert r.status_code == 201, r.text
    assert r.json()["api_profile_json"] == {"model_profile_id": pid}


def test_bind_unknown_profile_rejected(client, auth) -> None:
    p = _mk(client, auth, "图谱", "graph")
    r = client.put(
        f"/api/v1/projects/{p['id']}/model-profile",
        headers=auth,
        json={"api_profile_id": "nope"},
    )
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


def test_goal_upsert(client, auth) -> None:
    p = _mk(client, auth)
    r1 = client.put(
        f"/api/v1/projects/{p['id']}/goal", headers=auth, json={"exam_date": "2026-12-20"}
    )
    assert r1.status_code == 200 and r1.json()["exam_date"] == "2026-12-20"

    r2 = client.put(
        f"/api/v1/projects/{p['id']}/goal", headers=auth, json={"exam_date": "2027-01-05"}
    )
    assert r2.json()["id"] == r1.json()["id"], "同一项目只能一个 goal"
    assert r2.json()["exam_date"] == "2027-01-05"
