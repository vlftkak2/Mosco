"""고객사 삭제 (M2, 2026-12-05): 시스템이 자동으로 남기는 기록(변경 기록 audit_log01t · 접속 기록 access_log01t)은
업무 자료가 아니므로 삭제를 막지 않고, 지운 뒤에도 그대로 남긴다.
전표 · 거래처 같은 업무 자료나 AI 사용 기록이 있으면 지금처럼 막는다 (이용상태 종료 안내).
"""
import secrets

import pytest

import db
import security
from helpers import Api, execute, ok, scalar
from helpers import rows as db_rows
from services.auth import User as account_module

PLATFORM = "m2.platform@mosco-test.local"   # 모스코(001) 직원, 고객사등록 메뉴
SID = secrets.token_hex(16)
PASSWORD = "CompanyDel#2026"
CODES = ("M2A", "M2B", "M2C", "M2D", "M2E", "M2F", "M2G")
URL = "/api/companies"
BLOCKED = "업무 자료가 있는 고객사는 삭제할 수 없습니다. 이용상태를 종료로 변경해 주세요."


def _purge():
    for code in CODES:
        for table in ("aiorderusage01t", "customer01t", "codemaster01t", "usermenupermission01t", "user01t", "company_ai_quota01t",
                      "company_license_charge01t", "company_license01t", "company01t", "audit_log01t", "access_log01t"):
            execute(f"DELETE FROM {table} WHERE companyid = %s", (code,))
    execute("DELETE FROM usermenupermission01t WHERE companyid = '001' AND useremail = %s", (PLATFORM,))
    execute("DELETE FROM user01t WHERE companyid = '001' AND email = %s", (PLATFORM,))


@pytest.fixture(scope="module", autouse=True)
def platform_user(test_database):
    _purge()
    execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode, session_id)
               VALUES ('001', %s, '고객사담당', %s, 'USER', 'Y', 'M2P', %s)""",
            (PLATFORM, account_module.hash_password(PASSWORD), SID))
    for menu in ("HOME", "COMPANY_REGISTRATION"):
        execute("""INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
                   VALUES ('001', %s, %s, 'Y', 'pytest')""", (PLATFORM, menu))
    yield
    _purge()


class PlatformApi(Api):
    def _headers(self, user, extra=None):
        if user == PLATFORM:
            token = security.create_access_token({"user_email": PLATFORM, "user_company": "001", "user_companyname": "모스코",
                                                  "session_id": SID})
            return {"Authorization": f"Bearer {token}", **(extra or {})}
        return super()._headers(user, extra)


@pytest.fixture(scope="module")
def pa(app):
    return PlatformApi(app)


def _create(pa, code):
    body = {"companyid": code, "companyname": f"삭제시험{code}", "company_status": "ACTIVE", "licensed_seats": 3}
    ok(pa.post(URL, PLATFORM, json=body), 201)
    assert scalar("SELECT COUNT(*) FROM audit_log01t WHERE companyid = %s AND tablename = 'company01t'", (code,)) >= 1


def _add_user(code, email):
    execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode)
               VALUES (%s, %s, '직원', %s, 'MASTER', 'Y', 'U1')""", (code, email, account_module.hash_password(PASSWORD)))
    execute("""INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
               VALUES (%s, %s, 'HOME', 'Y', 'pytest')""", (code, email))


def _exists(code):
    return scalar("SELECT COUNT(*) FROM company01t WHERE companyid = %s", (code,)) == 1


def test_1_new_company_deletes_and_keeps_audit_log(pa):
    _create(pa, "M2A")
    before = scalar("SELECT COUNT(*) FROM audit_log01t WHERE companyid = 'M2A'")
    ok(pa.delete(f"{URL}/M2A", PLATFORM))
    assert not _exists("M2A")
    for table in ("company_ai_quota01t", "company_license01t", "user01t", "usermenupermission01t"):
        assert scalar(f"SELECT COUNT(*) FROM {table} WHERE companyid = 'M2A'") == 0, table
    # 기록은 남고, 삭제한 사실도 변경 기록에 남는다
    assert scalar("SELECT COUNT(*) FROM audit_log01t WHERE companyid = 'M2A'") > before
    assert scalar("""SELECT COUNT(*) FROM audit_log01t WHERE companyid = 'M2A' AND tablename = 'company01t'
                     AND operation = 'DELETE'""") == 1
    # 운영사 직원이 고객사 관리 화면을 쓴 기록도 그대로 남는다
    assert scalar("SELECT COUNT(*) FROM access_log01t WHERE companyid = '001' AND target_companyid = 'M2A'") >= 1


def test_2_company_whose_user_only_logged_in_deletes(pa):
    _create(pa, "M2B")
    email = "m2b.user@mosco-test.local"
    _add_user("M2B", email)
    response = pa.client.post("/api/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    assert scalar("SELECT COUNT(*) FROM access_log01t WHERE companyid = 'M2B'") >= 1   # 로그인 기록이 생겼다
    ok(pa.delete(f"{URL}/M2B", PLATFORM))
    assert not _exists("M2B")
    assert scalar("SELECT COUNT(*) FROM user01t WHERE companyid = 'M2B'") == 0
    assert scalar("SELECT COUNT(*) FROM access_log01t WHERE companyid = 'M2B'") >= 1   # 접속 기록은 남는다


def test_3_company_with_business_data_is_still_blocked(pa):
    _create(pa, "M2C")
    execute("""INSERT INTO customer01t (companyid, companyname, customercode, customername)
               VALUES ('M2C', '삭제시험M2C', 'C001', '거래처')""")
    response = pa.delete(f"{URL}/M2C", PLATFORM)
    assert response.status_code == 409, response.text
    # 안내는 짧게: 내부 테이블 이름을 보여 주지 않는다
    assert response.json()["detail"] == BLOCKED
    assert _exists("M2C")
    execute("DELETE FROM customer01t WHERE companyid = 'M2C'")
    ok(pa.delete(f"{URL}/M2C", PLATFORM))       # 업무 자료를 지우면 삭제된다
    assert not _exists("M2C")


def test_4_company_that_used_ai_is_still_blocked(pa):
    _create(pa, "M2D")
    execute("""INSERT INTO aiorderusage01t (request_hash, companyid, companyname, user_hash, usage_day, usage_month, status, model)
               VALUES (%s, 'M2D', '삭제시험M2D', 'h', CURRENT_DATE, date_trunc('month', CURRENT_DATE)::date, 'complete', 'test')""",
            (secrets.token_hex(16),))
    response = pa.delete(f"{URL}/M2D", PLATFORM)
    assert response.status_code == 409 and response.json()["detail"] == BLOCKED, response.text
    assert _exists("M2D")


def test_5_platform_company_never_deletes(pa):
    response = pa.delete(f"{URL}/001", PLATFORM)
    assert response.status_code == 409, response.text
    assert _exists("001")


def test_new_company_gets_default_codes_and_can_still_be_deleted(pa):
    """고객사 등록 때 단가기준 4개 · 수량단위 EA 가 들어가고, 그것만 있으면 삭제를 막지 않는다."""
    _create(pa, "M2E")
    codes = {(r["groupcode"], r["code"], r["code_name"]) for r in db_rows("SELECT groupcode, code, code_name FROM codemaster01t WHERE companyid = %s", ("M2E",))}
    assert codes == {("PRICE_UNIT", "1", "Kg"), ("PRICE_UNIT", "2", "Ton"), ("PRICE_UNIT", "3", "수량"),
                     ("PRICE_UNIT", "4", "길이"), ("QTY", "1", "EA")}
    ok(pa.delete(f"{URL}/M2E", PLATFORM))
    assert scalar("SELECT COUNT(*) FROM codemaster01t WHERE companyid = 'M2E'") == 0
    assert scalar("SELECT COUNT(*) FROM company01t WHERE companyid = 'M2E'") == 0


def test_company_with_own_codes_cannot_be_deleted(pa):
    """코드를 직접 추가했으면 업무 자료로 보고 지금처럼 막는다."""
    _create(pa, "M2F")
    execute("""INSERT INTO codemaster01t (companyid, companyname, groupcode, groupname, code, code_name, sort_order, use_yn)
               VALUES ('M2F', '삭제시험M2F', 'QTY', '수량단위', '2', 'B/D', 2, 'Y')""")
    response = pa.delete(f"{URL}/M2F", PLATFORM)
    assert response.status_code == 409 and response.json()["detail"] == BLOCKED


def test_7_company_with_tax_issuer_is_blocked(pa):
    """세금계산서 발급자(공동인증서)가 있는 고객사는 업무 자료가 없어도 지우지 않고, 계정 · 권한도 그대로 둔다 (12/08)."""
    _create(pa, "M2G")
    _add_user("M2G", "m2g.user@mosco-test.local")
    for env, expires in (("test", None), ("live", "2099-12-31")):     # 인증서를 아직 안 올렸어도, 어느 환경이어도 막는다
        execute("UPDATE company01t SET tax_issuerid = 'iss-m2g', tax_issuerenv = %s, tax_certexpires = %s WHERE companyid = 'M2G'", (env, expires))
        response = pa.delete(f"{URL}/M2G", PLATFORM)
        assert response.status_code == 409, response.text
        assert response.json()["detail"] == "세금계산서 인증서 등록을 시작한 고객사는 삭제할 수 없습니다. 이용상태를 종료로 변경해 주세요."
        assert _exists("M2G")
    for table in ("user01t", "usermenupermission01t", "company_license01t"):
        assert scalar(f"SELECT COUNT(*) FROM {table} WHERE companyid = 'M2G'") >= 1, table
    # 안내대로 '종료'로 바꿀 수 있고, 종료한 뒤에도 삭제는 막힌다
    ok(pa.put(f"{URL}/M2G", PLATFORM, json={"companyid": "M2G", "companyname": "삭제시험M2G", "company_status": "CLOSED", "licensed_seats": 3,
                                                "license_end": "2026-12-08"}))
    assert pa.delete(f"{URL}/M2G", PLATFORM).status_code == 409
    for empty in ("", None):                                           # 발급자가 없으면 지금처럼 삭제된다
        execute("UPDATE company01t SET tax_issuerid = %s WHERE companyid = 'M2G'", (empty,))
    ok(pa.delete(f"{URL}/M2G", PLATFORM))
    assert not _exists("M2G")
