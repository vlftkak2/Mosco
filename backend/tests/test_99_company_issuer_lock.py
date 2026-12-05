"""고객사 관리(모스코 직원): 세금계산서 발급자가 등록된 고객사는 사업자번호를 바꿀 수 없다 (12/04 재검증 L2, 12/05 수정).

발급자(볼타)는 등록 때의 사업자번호로 발행한다. 고객사가 쓰는 사업장관리는 이미 막혀 있었는데,
모스코 직원이 쓰는 고객사 관리(PUT /api/companies/{id})에는 이 잠금이 없어 번호가 그냥 바뀌었다.
"""
import secrets

import pytest

import security
from helpers import Api, execute, ok, scalar
from services.auth import User as account_module

PLATFORM = "l2.platform@mosco-test.local"   # 모스코(001) 직원, 고객사등록 메뉴
SID = secrets.token_hex(16)
CODES = ("L2A", "L2B")
URL = "/api/companies"
NUMBER = "999-88-77661"


def _purge():
    for code in CODES:
        for table in ("codemaster01t", "usermenupermission01t", "user01t", "company_ai_quota01t",
                      "company_license_charge01t", "company_license01t", "company01t", "audit_log01t", "access_log01t"):
            execute(f"DELETE FROM {table} WHERE companyid = %s", (code,))
    execute("DELETE FROM usermenupermission01t WHERE companyid = '001' AND useremail = %s", (PLATFORM,))
    execute("DELETE FROM user01t WHERE companyid = '001' AND email = %s", (PLATFORM,))


@pytest.fixture(scope="module", autouse=True)
def platform_user(test_database):
    _purge()
    execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode, session_id)
               VALUES ('001', %s, '고객사담당', %s, 'USER', 'Y', 'L2P', %s)""",
            (PLATFORM, account_module.hash_password("IssuerLock#2026"), SID))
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


def _body(code, businessno, **kw):
    return {"companyid": code, "companyname": f"발급자시험{code}", "businessno": businessno, "company_status": "ACTIVE",
            "licensed_seats": 3, **kw}


def _number(code):
    return scalar("SELECT businessno FROM company01t WHERE companyid = %s", (code,))


def test_issuer_registered_company_keeps_businessno(pa):
    ok(pa.post(URL, PLATFORM, json=_body("L2A", NUMBER)), 201)
    execute("UPDATE company01t SET tax_issuerid = 'bolta-test-issuer' WHERE companyid = 'L2A'")
    for changed in ("999-88-77662", ""):
        response = pa.put(f"{URL}/L2A", PLATFORM, json=_body("L2A", changed))
        assert response.status_code == 409, response.text
        assert response.json()["detail"] == "이 고객사는 세금계산서 발급자(공동인증서)가 등록되어 있어 사업자번호를 바꿀 수 없습니다."
        assert _number("L2A") == NUMBER
    # 번호가 같으면(하이픈 모양만 다름) 다른 정보는 고칠 수 있다
    ok(pa.put(f"{URL}/L2A", PLATFORM, json=_body("L2A", "9998877661", ceoname="새대표")))
    assert scalar("SELECT ceoname FROM company01t WHERE companyid = 'L2A'") == "새대표"
    assert "".join(ch for ch in _number("L2A") if ch.isdigit()) == "9998877661"


def test_company_without_issuer_can_change_businessno(pa):
    ok(pa.post(URL, PLATFORM, json=_body("L2B", "999-88-77663")), 201)
    ok(pa.put(f"{URL}/L2B", PLATFORM, json=_body("L2B", "999-88-77664")))
    assert _number("L2B") == "999-88-77664"
