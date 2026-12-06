"""휴가현황 (EAPPROVAL_LEAVE_LEDGER, 0038): 직원별 부여 · 사용 · 결재중 · 잔여 · 월별 사용.
- 권한은 화면 하나에 하나: 휴가현황 권한만 있으면 열리고, 휴가설정 권한만으로는 안 열린다
- 연차 · 반차 · 반반차만, 시작일의 해 기준. 월별은 승인된 휴가를 평일로 달에 나눈다 (해를 넘긴 날은 12월)
- 그 해에 재직한 직원만 (퇴사일이 지난 해면 빠짐), 퇴사자는 RETIRED"""
import json
import secrets

import pytest

import security
from helpers import execute

C = "T01"
VIEWER = "ll.viewer@mosco-test.local"     # 휴가현황만
SETTER = "ll.setter@mosco-test.local"     # 휴가설정만
EMP = "ll.emp@mosco-test.local"           # 재직 직원
GONE = "ll.gone@mosco-test.local"         # 2025-06-30 퇴사
SITE = "ll.site@mosco-test.local"         # 다른 법인 직원의 사업장 계정 (빠져야 함)
EMAILS = [VIEWER, SETTER, EMP, GONE, SITE]
DOC_PREFIX = "LLT"


def _cleanup():
    execute("DELETE FROM eappr_doc01t WHERE companyid = %s AND docno LIKE %s", (C, f"{DOC_PREFIX}%"))
    execute("DELETE FROM eappr_leave01t WHERE companyid = %s AND useremail = ANY(%s)", (C, EMAILS))
    execute("DELETE FROM usermenupermission01t WHERE companyid = %s AND useremail = ANY(%s)", (C, EMAILS))
    execute("DELETE FROM user01t WHERE companyid = %s AND email = ANY(%s)", (C, EMAILS))


def _doc(no: int, email: str, status: str, kind: str, date_from: str, date_to: str, days: float):
    content = {"kind": kind, "date_from": date_from, "date_to": date_to, "days": days, "reason": "테스트"}
    execute("""INSERT INTO eappr_doc01t (companyid, companyname, docno, formcode, title, status, content, current_step, created_by)
               VALUES (%s, 'T', %s, 'LEAVE', '휴가', %s, %s::jsonb, 1, %s)""",
            (C, f"{DOC_PREFIX}{no:04d}", status, json.dumps(content), email))


@pytest.fixture
def call(api):
    _cleanup()
    sids = {}
    people = [(VIEWER, "EAPPROVAL_LEAVE_LEDGER", None), (SETTER, "EAPPROVAL_LEAVE_SETTING", None), (EMP, None, None), (GONE, None, "2025-06-30")]
    for i, (email, menu, retired) in enumerate(people):
        sids[email] = secrets.token_hex(16)
        execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode, session_id, team, empno, hiredate, retiredate)
                   VALUES (%s, %s, %s, 'x', 'USER', %s, %s, %s, '영업팀', %s, '2020-01-01', %s)""",
                (C, email, email.split("@")[0], "N" if retired else "Y", f"LL{i}", sids[email], f"LL{i}", retired))
        if menu:
            execute("INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby) VALUES (%s, %s, %s, 'Y', 'pytest')", (C, email, menu))
    execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode, home_companyid)
               VALUES (%s, %s, 'site', NULL, 'USER', 'Y', 'LLS', 'T02')""", (C, SITE))
    execute("INSERT INTO eappr_leave01t (companyid, companyname, useremail, leaveyear, granted_days, created_by) VALUES (%s, 'T', %s, 2025, 15, 'pytest')", (C, EMP))
    _doc(1, EMP, "APPROVED", "ANNUAL", "2025-01-30", "2025-02-04", 4)      # 1월 2일(목·금) + 2월 2일(월·화)
    _doc(2, EMP, "APPROVED", "HALF_AM", "2025-03-05", "2025-03-05", 0.5)
    _doc(3, EMP, "APPROVED", "ANNUAL", "2025-12-31", "2026-01-02", 3)      # 해를 넘긴 날 → 12월
    _doc(4, EMP, "PENDING", "ANNUAL", "2025-07-01", "2025-07-01", 1)       # 결재중 (월별에는 없음)
    _doc(5, EMP, "APPROVED", "SICK", "2025-04-01", "2025-04-01", 1)        # 병가: 연차 차감 아님
    _doc(6, EMP, "REJECTED", "ANNUAL", "2025-05-01", "2025-05-01", 1)      # 반려: 안 셈
    _doc(7, GONE, "APPROVED", "QUARTER", "2025-02-10", "2025-02-10", 0.25)
    security.invalidate_all_access_cache()

    def _call(actor, year):
        token = security.create_access_token({"user_email": actor, "user_company": C, "session_id": sids[actor]})
        return api.client.get("/api/eapproval/leave-ledger", params={"year": year}, headers={"Authorization": f"Bearer {token}"})

    yield _call
    _cleanup()
    security.invalidate_all_access_cache()


def test_permission_is_its_own(call):
    assert call(VIEWER, 2025).status_code == 200
    assert call(SETTER, 2025).status_code == 403


def test_numbers_and_months(call):
    rows = {r["useremail"]: r for r in call(VIEWER, 2025).json()["items"]}
    emp = rows[EMP]
    assert (emp["granted"], emp["used"], emp["pending"], emp["remain"]) == (15, 7.5, 1, 6.5)
    assert emp["registered"] is True and emp["status"] == "ACTIVE"
    assert (emp["m1"], emp["m2"], emp["m3"], emp["m4"], emp["m5"], emp["m7"], emp["m12"]) == (2, 2, 0.5, 0, 0, 0, 3)
    assert sum(emp[f"m{m}"] for m in range(1, 13)) == emp["used"]
    gone = rows[GONE]
    assert gone["status"] == "RETIRED" and gone["registered"] is False and gone["used"] == 0.25 and gone["m2"] == 0.25


def test_retired_left_out_after_their_year(call):
    emails = {r["useremail"] for r in call(VIEWER, 2026).json()["items"]}
    assert EMP in emails and GONE not in emails


def test_site_accounts_left_out(call):
    emails = {r["useremail"] for r in call(VIEWER, 2025).json()["items"]}
    assert SITE not in emails and EMP in emails


def test_my_leave_remain_matches_ledger(call):
    """나의 휴가 잔여 = 발생 − 사용 − 결재중 (휴가현황 · 휴가설정 · 휴가신청서와 같은 계산, 12/06)."""
    from services.eapproval import EApproval as eappr
    mine = eappr.my_leave({"companyid": C, "email": EMP, "menuids": ("EAPPROVAL_LEAVE",)}, 2025)["current"]
    ledger = next(r for r in call(VIEWER, 2025).json()["items"] if r["useremail"] == EMP)
    assert (mine["granted"], mine["used"], mine["pending"], mine["remain"]) == (15, 7.5, 1, 6.5)
    assert mine["remain"] == ledger["remain"]
    status = eappr.leave_status({"companyid": C, "email": EMP}, 2025)
    assert status["remain"] == mine["remain"]
