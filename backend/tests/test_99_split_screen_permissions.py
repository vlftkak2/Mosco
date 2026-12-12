"""메뉴권한은 화면 하나에 하나 (0028). 화면 권한만 받은 사람은 그 화면 API 만 쓴다.
- 대기결재함 / 완료결재함 / 보낸문서함 / 임시저장함 / 문서작성 은 각각 따로 (0036: 결재함 → 대기 · 완료)
- 급여대장 · 급여설정 은 급여등록과 따로
- 휴가설정 · 양식관리 는 결재설정(전자결재)과 따로 (휴가설정 없으면 연차 정보 안 보임)
- 결재자가 될 수 있는 사람 = 대기결재함 권한이 있는 사람 (완료결재함 권한만으로는 안 됨)"""
import secrets

import pytest

import security
from helpers import execute, rows
from services.eapproval import EApproval as eappr
import db as _db

C = "T01"
INBOX = "split.inbox@mosco-test.local"      # 대기결재함만
DONE = "split.done@mosco-test.local"        # 완료결재함만
MINE = "split.mine@mosco-test.local"        # 보낸문서함만
LEDGER = "split.ledger@mosco-test.local"    # 급여대장만
LEAVE = "split.leave@mosco-test.local"      # 휴가설정만
FORMS = "split.forms@mosco-test.local"      # 양식관리만
OPTIM = "split.optim@mosco-test.local"      # 가공최적화만
MENUS = {
    INBOX: ["EAPPROVAL_INBOX"],
    DONE: ["EAPPROVAL_DONE"],
    MINE: ["EAPPROVAL_MINE"],
    LEDGER: ["PAYROLL_LEDGER"],
    LEAVE: ["EAPPROVAL_LEAVE_SETTING"],
    FORMS: ["EAPPROVAL_FORM_MANAGE"],
    OPTIM: ["AI_OPTIMIZATION"],
}


@pytest.fixture
def call(api):
    emails = list(MENUS)
    execute("DELETE FROM usermenupermission01t WHERE companyid = %s AND useremail = ANY(%s)", (C, emails))
    execute("DELETE FROM user01t WHERE companyid = %s AND email = ANY(%s)", (C, emails))
    sids = {}
    for email, menus in MENUS.items():
        sids[email] = secrets.token_hex(16)
        execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode, session_id)
                   VALUES (%s, %s, %s, 'x', 'USER', 'Y', %s, %s)""",
                (C, email, email.split("@")[0][:20], email[6:14], sids[email]))
        for menuid in menus:
            execute("""INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
                       VALUES (%s, %s, %s, 'Y', 'pytest')""", (C, email, menuid))
    security.invalidate_all_access_cache()

    def _call(method, actor, path, **kwargs):
        token = security.create_access_token({"user_email": actor, "user_company": C, "session_id": sids[actor]})
        return api.client.request(method, path, headers={"Authorization": f"Bearer {token}"}, **kwargs)

    yield _call
    execute("DELETE FROM usermenupermission01t WHERE companyid = %s AND useremail = ANY(%s)", (C, emails))
    execute("DELETE FROM user01t WHERE companyid = %s AND email = ANY(%s)", (C, emails))
    security.invalidate_all_access_cache()


def test_catalog_one_row_per_screen():
    names = {r["menuid"]: r["menuname"] for r in rows("SELECT menuid, menuname FROM menucatalog01t WHERE assignable")}
    assert names["EAPPROVAL"] == "문서작성"
    assert names["EAPPROVAL_INBOX"] == "결재대기함"
    assert names["EAPPROVAL_DONE"] == "결재완료함"
    assert names["EAPPROVAL_MINE"] == "보낸문서함"
    assert names["EAPPROVAL_DRAFTS"] == "임시저장함"
    assert names["EAPPROVAL_FORM_MANAGE"] == "양식관리"
    assert names["EAPPROVAL_LEAVE_SETTING"] == "휴가설정"
    assert names["PAYROLL_LEDGER"] == "급여대장"
    assert names["PAYROLL_ITEMS"] == "급여설정"


def test_eapproval_boxes_are_separate(call):
    assert call("GET", INBOX, "/api/eapproval/docs", params={"box": "todo"}).status_code == 200
    assert call("GET", INBOX, "/api/eapproval/docs", params={"box": "mine"}).status_code == 403
    assert call("GET", INBOX, "/api/eapproval/docs", params={"box": "drafts"}).status_code == 403
    assert call("POST", INBOX, "/api/eapproval/docs/draft", json={"formcode": "X", "content": {}}).status_code == 403
    assert call("GET", MINE, "/api/eapproval/docs", params={"box": "mine"}).status_code == 200
    assert call("GET", MINE, "/api/eapproval/docs", params={"box": "todo"}).status_code == 403
    assert call("GET", MINE, "/api/eapproval/my-leave").status_code == 403
    # 0036: 대기결재함 · 완료결재함도 따로
    assert call("GET", INBOX, "/api/eapproval/docs", params={"box": "done"}).status_code == 403
    assert call("GET", DONE, "/api/eapproval/docs", params={"box": "done"}).status_code == 200
    assert call("GET", DONE, "/api/eapproval/docs", params={"box": "todo"}).status_code == 403
    assert call("POST", DONE, "/api/eapproval/docs/X/approve", json={}).status_code in (403, 404, 422)


def test_payroll_ledger_separate(call):
    assert call("GET", LEDGER, "/api/payroll/ledger-period", params={"from_ym": "2026-01", "to_ym": "2026-03"}).status_code == 200
    assert call("GET", LEDGER, "/api/payroll/items").status_code == 403
    assert call("POST", LEDGER, "/api/payroll/close", json={"payym": "2026-01", "closed": True}).status_code in (403, 422)


def test_leave_setting_vs_form_manage(call):
    leave = call("GET", LEAVE, "/api/eapproval/admin")
    assert leave.status_code == 200
    forms = call("GET", FORMS, "/api/eapproval/admin")
    assert forms.status_code == 200
    # 양식관리만 가진 사람은 연차 정보를 못 본다 (결재자 고르기용 이름만)
    assert all("granted_days" not in u and "hiredate" not in u for u in forms.json()["users"])
    # 휴가설정만 가진 사람은 양식을 못 만든다
    assert call("POST", LEAVE, "/api/eapproval/admin/forms", json={"formname": "t", "category": ""}).status_code in (403, 422)
    assert call("GET", LEAVE, "/api/eapproval/admin/pending").status_code == 403
    assert call("GET", FORMS, "/api/eapproval/admin/pending").status_code == 403


def test_approver_needs_inbox(call):
    with _db.connect() as conn, conn.cursor() as cursor:
        state = eappr._approver_state(cursor, C)
    assert state[INBOX]["problem"] == ""
    assert state[MINE]["problem"] == "결재대기함 권한 없음"
    assert state[DONE]["problem"] == "결재대기함 권한 없음"   # 완료결재함만으로는 결재자가 될 수 없다


def test_optimization_only_gets_item_name_suggest(call):
    """가공최적화 › 이력 탭 품명 자동완성 (12/12): 가공최적화 권한만으로 품명 추천은 되고, 품목 검색창 · 코드 조회는 여전히 안 된다."""
    assert call("GET", OPTIM, "/api/item-master/items/suggest", params={"q": "S"}).status_code == 200
    assert call("GET", OPTIM, "/api/item-master/items/picker", params={"q": "S"}).status_code == 403
    assert call("GET", INBOX, "/api/item-master/items/suggest", params={"q": "S"}).status_code == 403
