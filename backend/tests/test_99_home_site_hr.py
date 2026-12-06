"""사람 기준 인사 데이터 (12/06 결정): 한 사람의 연차 · 휴가 · 급여는 소속 사업장(로그인 계정의 고객사) 한 곳에만.
 HS1 = 소속 사업장(본사), HS2 = 같은 법인 그룹의 다른 사업장. EMP 는 HS1 로그인 계정 + HS2 사업장 계정.
 - HS2 급여등록 대상 · 저장에서 EMP 가 빠진다 (HS1 에서는 그대로)
 - HS2 에 들어가 있어도 나의 급여 · 나의 휴가 · 연차 현황은 HS1 기준
 - HS2 에서는 휴가신청서를 임시저장 · 신청할 수 없다 (다른 양식은 된다)
 - HS2 휴가설정 연차표 · 휴가현황에서 EMP 가 빠지고, 연차를 저장하려 하면 안내
"""
import secrets

import pytest

import security
from helpers import execute

H, S = "HS1", "HS2"
GROUP = "HSGRP"
EMP = "hs.emp@mosco-test.local"       # HS1 직원 (HS2 사업장 계정도 있음)
ADM1 = "hs.adm1@mosco-test.local"     # HS1 인사 담당
ADM2 = "hs.adm2@mosco-test.local"     # HS2 인사 담당
LEAVE_MSG = "휴가신청은 소속 사업장으로 전환한 뒤 작성해 주세요."
ADMIN_MENUS = ["PAYROLL", "PAYROLL_LEDGER", "EAPPROVAL_LEAVE_SETTING", "EAPPROVAL_LEAVE_LEDGER"]
EMP_MENUS = ["EAPPROVAL", "EAPPROVAL_LEAVE", "PAYROLL_MY"]


def _cleanup():
    for c in (H, S):
        for table in ("eappr_doc01t", "eappr_leave01t", "pay_slip01t", "usermenupermission01t", "user01t"):
            execute(f"DELETE FROM {table} WHERE companyid = %s", (c,))
    execute("DELETE FROM company01t WHERE companyid IN (%s, %s)", (H, S))


@pytest.fixture
def call(api):
    _cleanup()
    for c, name in ((H, "소속상사"), (S, "현장상사")):
        execute("""INSERT INTO company01t (companyid, companyname, company_status, licensed_seats, company_group, created_by)
                   VALUES (%s, %s, 'ACTIVE', 50, %s, 'pytest')""", (c, name, GROUP))
    sids = {EMP: secrets.token_hex(16), ADM1: secrets.token_hex(16), ADM2: secrets.token_hex(16)}
    people = [(H, EMP, None, "E01", EMP_MENUS), (S, EMP, H, None, EMP_MENUS),
              (H, ADM1, None, "A01", ADMIN_MENUS), (S, ADM2, None, "A02", ADMIN_MENUS)]
    for i, (c, email, home, empno, menus) in enumerate(people):
        execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode, session_id, home_companyid, empno, hiredate)
                   VALUES (%s, %s, %s, %s, 'USER', 'Y', %s, %s, %s, %s, '2020-01-01')""",
                (c, email, email.split("@")[0], None if home else "x", f"H{i}", None if home else sids[email], home, empno))
        for menuid in menus:
            execute("INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby) VALUES (%s, %s, %s, 'Y', 'pytest')",
                    (c, email, menuid))
    execute("INSERT INTO eappr_leave01t (companyid, companyname, useremail, leaveyear, granted_days, created_by) VALUES (%s, 'x', %s, 2026, 15, 'pytest')", (H, EMP))
    security.invalidate_all_access_cache()

    def _call(method, actor, path, at=None, **kwargs):
        home = H if actor != ADM2 else S
        token = security.create_access_token({"user_email": actor, "user_company": at or home, "home_company": home, "session_id": sids[actor]})
        return api.client.request(method, path, headers={"Authorization": f"Bearer {token}"}, **kwargs)

    yield _call
    _cleanup()
    security.invalidate_all_access_cache()


def test_payroll_only_at_home(call):
    site = call("GET", ADM2, "/api/payroll/slips", params={"payym": "2026-11"}).json()
    assert EMP not in [c["email"] for c in site["candidates"]]
    bad = call("PUT", ADM2, "/api/payroll/slips/bulk", json={"payym": "2026-11", "paydate": "2026-11-25", "rows": [{"useremail": EMP, "slip": {}}]})
    assert bad.status_code == 400 and bad.json()["detail"] == "다른 사업장 소속 직원의 급여는 소속 사업장에서 등록해 주세요."
    home = call("GET", ADM1, "/api/payroll/slips", params={"payym": "2026-11"}).json()
    assert EMP in [c["email"] for c in home["candidates"]]


def test_my_payroll_shows_home_slips_at_site(call):
    assert call("POST", ADM1, "/api/payroll/generate", json={"payym": "2026-11", "paydate": "2026-11-25"}).status_code == 200
    assert call("POST", ADM1, "/api/payroll/close", json={"payym": "2026-11", "close": True}).status_code == 200
    at_site = call("GET", EMP, "/api/payroll/my", at=S).json()
    assert [i["payym"] for i in at_site["items"]] == ["2026-11"]
    assert at_site["home"] == {"companyid": H, "companyname": "소속상사", "at_site": True}
    assert call("GET", EMP, "/api/payroll/my").json()["home"]["at_site"] is False


def test_my_leave_and_status_use_home(call):
    mine = call("GET", EMP, "/api/eapproval/my-leave", params={"year": 2026}, at=S).json()
    assert mine["current"]["granted"] == 15 and mine["home"]["at_site"] is True
    forms = call("GET", EMP, "/api/eapproval/forms", at=S).json()
    assert forms["leave"]["granted"] == 15 and forms["home"]["companyname"] == "소속상사"


def test_leave_writing_blocked_at_site(call):
    body = {"formcode": "LEAVE", "content": {"kind": "ANNUAL", "date_from": "2026-12-14", "date_to": "2026-12-14", "reason": "개인 사유"}}
    for kind in ("draft", "submit"):
        res = call("POST", EMP, f"/api/eapproval/docs/{kind}", at=S, json=body)
        assert res.status_code == 400 and res.json()["detail"] == LEAVE_MSG, res.text
    trip = {"formcode": "TRIP", "content": {"title": "현장 방문", "destination": "현장", "date_from": "2026-12-14", "date_to": "2026-12-14", "purpose": "점검"}}
    assert call("POST", EMP, "/api/eapproval/docs/draft", at=S, json=trip).status_code == 200
    home = call("POST", EMP, "/api/eapproval/docs/draft", json=body)
    assert home.status_code == 200, home.text


def test_site_leave_admin_skips_site_accounts(call):
    admin = call("GET", ADM2, "/api/eapproval/admin", params={"year": 2026}).json()
    row = next(u for u in admin["users"] if u["email"] == EMP)
    assert row["site"] is True and "granted" not in row
    res = call("PUT", ADM2, "/api/eapproval/admin", json={"year": 2026, "leaves": [{"email": EMP, "granted": 10}]})
    assert res.status_code == 400 and res.json()["detail"] == "emp님의 연차는 소속 사업장에서 등록해 주세요.".replace("emp", "hs.emp")
    ledger = call("GET", ADM2, "/api/eapproval/leave-ledger", params={"year": 2026}).json()
    assert EMP not in [r["useremail"] for r in ledger["items"]]
    assert EMP in [r["useremail"] for r in call("GET", ADM1, "/api/eapproval/leave-ledger", params={"year": 2026}).json()["items"]]
