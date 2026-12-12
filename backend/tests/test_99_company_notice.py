"""사내게시판 › 공지사항 (12/12, 0061): 문의게시판 공지사항과 같은 글 · 화면을 회사마다 따로.

1) 공지사항 메뉴(NOTICE) 권한을 받은 사람이 보고 · 등록 · 상단 고정, 답글 없음
2) 지금 회사 글만: 다른 회사는 목록 · 상세 · 수정 · 삭제 모두 못 함 (없는 글처럼 404)
3) 수정 · 삭제 = 작성자 본인 + 그 회사 관리자, 같은 회사 다른 직원은 못 함
4) 문의게시판(/api/board)과 섞이지 않음: 거기서는 사내 공지가 안 보이고, 사내 공지 주소로는 문의게시판 글을 못 씀
5) 메뉴 권한: NOTICE 없으면 막힘 (문의게시판 권한만으로는 못 봄)
6) AI 업무비서: 권한 있는 쪽 공지만 (사내 공지 = 지금 회사 것만)
7) 헤더 알림: 우리 회사 최근 30일 안 연 사내 공지 (내 글 제외), 열면 사라짐, 문의게시판 알림과 안 섞임
8) 운영사(모스코 쪽)라도 다른 회사 사내 공지는 못 봄 (문의게시판 · 사내 공지 · AI 모두)
"""
from unittest.mock import patch

import pytest

import security
from helpers import rows
from helpers import T01_MASTER, T01_NOMENU, T01_USER, T02_MASTER, execute, ok
from services.ai import AIChatTools as tools
from services.system import Board

URL = "/api/company-notice"
MARK = "CN-pytest"


def _cleanup():
    execute("DELETE FROM board01t WHERE title LIKE %s", (MARK + "%",))


@pytest.fixture
def notice(api):
    _cleanup()
    yield api
    execute("""INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
               VALUES ('T01', %s, 'NOTICE', 'Y', 'pytest') ON CONFLICT (companyid, useremail, menuid) DO UPDATE SET useyn = 'Y'""",
            (T01_USER,))
    security.invalidate_all_access_cache()
    _cleanup()


def _post(api, user=T01_USER, title="공지", pinned=False, category="company"):
    return api.post(URL, user, json={"category": category, "title": f"{MARK} {title}", "content": "내용입니다", "pinned": pinned})


def test_write_read_pin_and_no_reply(notice):
    item = ok(_post(notice, pinned=True), 201)["item"]
    assert (item["category"], item["companyid"], item["pinned"], item["status"]) == ("company", "T01", True, "company")
    assert item["can_edit"] and item["can_pin"] and not item["can_reply"] and not item["operator"] and item["replies"] == []
    second = ok(_post(notice, title="두 번째"), 201)["item"]
    listed = ok(notice.get(URL, T01_USER))
    ids = [row["id"] for row in listed["items"] if row["title"].startswith(MARK)]
    assert ids == [item["id"], second["id"]] and listed["can_create"]          # 고정 먼저
    assert [r["status"] for r in listed["items"] if r["id"] in ids] == ["company", "company"]
    found = ok(notice.get(URL, T01_USER, params={"keyword": "두 번째"}))["items"]
    assert [r["id"] for r in found] == [second["id"]]
    off = ok(notice.put(f"{URL}/{item['id']}/pin", T01_USER, json={"pinned": False}))["item"]
    assert not off["pinned"]
    assert notice.post(f"/api/board/{item['id']}/replies", T01_USER, json={"reply": "답글"}).status_code == 404   # 답글 없음


def test_other_company_cannot_see_or_touch(notice):
    item = ok(_post(notice), 201)["item"]
    assert not any(r["id"] == item["id"] for r in ok(notice.get(URL, T02_MASTER))["items"])
    assert notice.get(f"{URL}/{item['id']}", T02_MASTER).status_code == 404
    body = {"category": "company", "title": f"{MARK} 바꿈", "content": "x", "pinned": False}
    assert notice.put(f"{URL}/{item['id']}", T02_MASTER, json=body).status_code == 404
    assert notice.put(f"{URL}/{item['id']}/pin", T02_MASTER, json={"pinned": True}).status_code == 404
    assert notice.delete(f"{URL}/{item['id']}", T02_MASTER).status_code == 404
    assert ok(notice.get(f"{URL}/{item['id']}", T01_USER))["item"]["title"].startswith(MARK)


def test_only_author_or_company_admin_edits(notice):
    by_admin = ok(_post(notice, T01_MASTER, title="관리자 글"), 201)["item"]
    seen = ok(notice.get(f"{URL}/{by_admin['id']}", T01_USER))["item"]
    assert not seen["can_edit"] and seen["can_pin"]                         # 같은 회사 다른 직원: 보기 · 고정만
    body = {"category": "company", "title": f"{MARK} 고침", "content": "고친 내용", "pinned": False}
    assert notice.put(f"{URL}/{by_admin['id']}", T01_USER, json=body).status_code == 403
    assert notice.delete(f"{URL}/{by_admin['id']}", T01_USER).status_code == 403
    mine = ok(_post(notice, T01_USER, title="직원 글"), 201)["item"]
    edited = ok(notice.put(f"{URL}/{mine['id']}", T01_USER, json=body))["item"]
    assert edited["title"] == f"{MARK} 고침" and edited["updated_name"]
    assert ok(notice.get(f"{URL}/{mine['id']}", T01_MASTER))["item"]["can_edit"]   # 회사 관리자는 직원 글도 정리
    ok(notice.delete(f"{URL}/{mine['id']}", T01_MASTER))
    assert notice.get(f"{URL}/{mine['id']}", T01_USER).status_code == 404


def test_not_mixed_with_customer_support(notice):
    item = ok(_post(notice), 201)["item"]
    for category in ("notice", "stock", "system"):
        assert not any(r["id"] == item["id"] for r in ok(notice.get("/api/board", T01_USER, params={"category": category}))["items"])
    assert notice.get(f"/api/board/{item['id']}", T01_USER).status_code == 404
    body = {"category": "company", "title": f"{MARK} 문의게시판으로", "content": "x", "pinned": False}
    assert notice.put(f"/api/board/{item['id']}", T01_USER, json=body).status_code == 404
    assert notice.delete(f"/api/board/{item['id']}", T01_USER).status_code == 404
    assert notice.post("/api/board", T01_USER, json=body).status_code == 403              # 문의게시판 주소로 사내 공지 X
    assert _post(notice, category="stock").status_code == 403                              # 사내 공지 주소로 문의 글 X
    assert _post(notice, category="notice").status_code == 403
    assert notice.get("/api/board", T01_USER, params={"category": "company"}).status_code == 422
    summary = ok(notice.get("/api/board/summary", T01_USER))["categories"]
    assert set(summary) == {"notice", "stock", "system"}


def test_operator_support_scope_excludes_company_notices():
    with patch.object(Board, "operator_companies", return_value=frozenset({"001"})):
        scope, args = Board.visibility({"companyid": "001"})
        assert "company" not in scope and args == []
        scope, args = Board.visibility({"companyid": "001"}, Board.COMPANY)
        assert scope == "(category = 'company' AND companyid = %s)" and args == ["001"]   # 모스코도 자기 회사 사내 공지만


def test_menu_permission_required(notice):
    assert notice.get(URL, T01_NOMENU).status_code == 403
    execute("UPDATE usermenupermission01t SET useyn = 'N' WHERE companyid = 'T01' AND useremail = %s AND menuid = 'NOTICE'", (T01_USER,))
    security.invalidate_all_access_cache()
    assert notice.get(URL, T01_USER).status_code == 403                    # 문의게시판 권한만으로는 못 봄
    assert _post(notice).status_code == 403
    assert notice.get("/api/board", T01_USER).status_code == 200


def test_ai_notice_tool_follows_menus(notice):
    item = ok(_post(notice, title="AI 확인"), 201)["item"]
    execute("""INSERT INTO board01t (category, title, content, companyid, companyname, created_by, created_name)
               VALUES ('notice', %s, '운영사 공지', '001', '모스코', 'ops@mosco-test.local', '운영')""", (f"{MARK} 운영사",))

    def boards(companyid, menus):
        user = {"companyid": companyid, "authority": "USER", "menuids": frozenset(menus), "email": "chat@test.local"}
        result = tools.run_tool(user, "notice_list", {"keyword": MARK, "post_id": None})
        return {b["board"]: [n["title"] for n in b["notices"]] for b in result.get("boards", [])}, result

    both, _ = boards("T01", {"NOTICE", "CUSTOMER_SUPPORT"})
    assert both == {"사내 공지": [f"{MARK} AI 확인"], "운영사 공지": [f"{MARK} 운영사"]}
    only_company, _ = boards("T01", {"NOTICE"})
    assert set(only_company) == {"사내 공지"}
    only_support, _ = boards("T01", {"CUSTOMER_SUPPORT"})
    assert set(only_support) == {"운영사 공지"}
    other, _ = boards("T02", {"NOTICE"})
    assert other == {"사내 공지": []}                                         # 다른 회사 사내 공지는 안 보임
    t02 = {"companyid": "T02", "authority": "USER", "menuids": frozenset({"NOTICE", "CUSTOMER_SUPPORT"}), "email": "chat@test.local"}
    assert "error" in tools.run_tool(t02, "notice_list", {"keyword": None, "post_id": item["id"]})
    t01 = dict(t02, companyid="T01")
    assert tools.run_tool(t01, "notice_list", {"keyword": None, "post_id": item["id"]})["board"] == "사내 공지"


def _alerts(api, user):
    return [item for item in ok(api.get(f"{URL}/notifications", user))["items"] if item["title"].startswith(MARK)]


def test_header_alert_for_new_company_notice(notice):
    item = ok(_post(notice, T01_MASTER, title="새 소식"), 201)["item"]
    alerts = _alerts(notice, T01_USER)
    assert [(a["id"], a["kind"], a["category"]) for a in alerts] == [(item["id"], "company", "company")]
    assert ok(notice.get(f"{URL}/notifications", T01_USER))["count"] >= 1
    assert _alerts(notice, T01_MASTER) == []                                  # 내가 쓴 공지는 알리지 않음
    assert _alerts(notice, T02_MASTER) == []                                  # 다른 회사
    assert not any(i["id"] == item["id"] for i in ok(notice.get("/api/board/notifications", T01_USER))["items"])   # 문의게시판 알림과 안 섞임
    ok(notice.get(f"{URL}/{item['id']}", T01_USER))                           # 열면 사라짐
    assert _alerts(notice, T01_USER) == []
    old = ok(_post(notice, T01_MASTER, title="오래된 공지"), 201)["item"]
    execute("UPDATE board01t SET created_at = now() - interval '31 days' WHERE id = %s", (old["id"],))
    assert _alerts(notice, T01_USER) == []                                    # 30일 지난 공지는 알리지 않음
    assert notice.get(f"{URL}/notifications", T01_NOMENU).status_code == 403


def test_operator_cannot_see_other_company_notice(notice):
    """T02 를 잠시 모스코 법인 그룹(운영사)으로 넣고, T01 사내 공지가 어디로도 보이지 않는지."""
    item = ok(_post(notice, title="운영사도 못 봄"), 201)["item"]
    saved = {r["companyid"]: r["company_group"] for r in rows("SELECT companyid, company_group FROM company01t WHERE companyid IN ('001', 'T02')")}
    try:
        execute("UPDATE company01t SET company_group = 'CNPYTEST' WHERE companyid IN ('001', 'T02')")
        Board._OPERATOR_CACHE["until"] = 0.0
        security._platform_cache["until"] = 0.0
        security.invalidate_all_access_cache()
        assert ok(notice.get("/api/board", T02_MASTER, params={"category": "stock"}))["is_operator"]
        for category in ("notice", "stock", "system"):
            assert not any(r["id"] == item["id"] for r in ok(notice.get("/api/board", T02_MASTER, params={"category": category}))["items"])
        assert notice.get(f"/api/board/{item['id']}", T02_MASTER).status_code == 404
        assert notice.get(f"{URL}/{item['id']}", T02_MASTER).status_code == 404
        assert not any(r["id"] == item["id"] for r in ok(notice.get(URL, T02_MASTER))["items"])
        assert not any(i["id"] == item["id"] for i in ok(notice.get("/api/board/notifications", T02_MASTER))["items"])
        assert _alerts(notice, T02_MASTER) == []
        t02 = {"companyid": "T02", "authority": "MASTER", "menuids": frozenset({"NOTICE", "CUSTOMER_SUPPORT"}), "email": T02_MASTER}
        assert "error" in tools.run_tool(t02, "notice_list", {"keyword": None, "post_id": item["id"]})
    finally:
        for companyid, group in saved.items():
            execute("UPDATE company01t SET company_group = %s WHERE companyid = %s", (group, companyid))
        Board._OPERATOR_CACHE["until"] = 0.0
        security._platform_cache["until"] = 0.0
        security.invalidate_all_access_cache()
