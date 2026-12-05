"""계정관리 (12/05 변경): 고객사에서는 고객사 관리자(SUBMASTER)만 쓴다.
일반 사용자는 예전에 계정관리 메뉴 행을 받았어도 쓸 수 없고, 관리자는 자기 회사 계정에 전권(관리자 추가 · 승격 · 비밀번호 재설정 · 삭제)."""
import secrets

import pytest

import security
from helpers import execute, one

C = "T01"
ACTOR = "iso.acct@mosco-test.local"        # USER + 계정관리 메뉴만
SUB = "iso.sub@mosco-test.local"           # SUBMASTER + 계정관리 메뉴
RICH = "iso.rich@mosco-test.local"         # USER + 급여 메뉴 (ACTOR 에게 없는 메뉴)
PLAIN = "iso.plain@mosco-test.local"       # USER, 메뉴 없음
NEW = "iso.new@mosco-test.local"
PW = "Passw0rd!x"


def _user(email, authority, menus):
    sid = secrets.token_hex(16)
    execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode, session_id)
               VALUES (%s, %s, %s, 'x', %s, 'Y', %s, %s)""", (C, email, email.split("@")[0][:20], authority, email[:8], sid))
    for menuid in menus:
        execute("""INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
                   VALUES (%s, %s, %s, 'Y', 'pytest')""", (C, email, menuid))
    return sid


@pytest.fixture
def accounts(api):
    emails = (ACTOR, SUB, RICH, PLAIN, NEW)
    execute("DELETE FROM user01t WHERE companyid = %s AND email = ANY(%s)", (C, list(emails)))
    sids = {
        ACTOR: _user(ACTOR, "USER", ["HOME", "COMPANY_USER_MANAGEMENT"]),
        SUB: _user(SUB, "SUBMASTER", ["HOME", "COMPANY_USER_MANAGEMENT"]),
        RICH: _user(RICH, "USER", ["HOME", "PAYROLL"]),
        PLAIN: _user(PLAIN, "USER", []),
    }
    security.invalidate_all_access_cache()

    def call(method, actor, json=None, params=None):
        token = security.create_access_token({"user_email": actor, "user_company": C, "session_id": sids[actor]})
        return api.client.request(method, "/api/company-users", json=json, params=params,
                                  headers={"Authorization": f"Bearer {token}"})

    yield call
    execute("DELETE FROM user01t WHERE companyid = %s AND email = ANY(%s)", (C, list(emails)))
    security.invalidate_all_access_cache()


def _update(email, authority="USER", password="", username="변경"):
    return {"companyid": C, "original_email": email, "email": email, "username": username,
            "authority": authority, "useyn": "Y", "password": password}


def _password(email):
    return one("SELECT password FROM user01t WHERE companyid = %s AND email = %s", (C, email))["password"]


def test_plain_user_cannot_use_account_management(accounts):
    call = accounts
    # ACTOR 는 일반 사용자인데 계정관리 메뉴 행이 남아 있다 → 권한(일반 사용자)이 우선해 꺼짐
    assert call("GET", ACTOR, params={"companyid": C}).status_code == 403
    assert call("POST", ACTOR, json={"companyid": C, "username": "새직원", "email": NEW, "password": PW}).status_code == 403
    assert call("PUT", ACTOR, json=_update(PLAIN, password=PW)).status_code == 403
    assert call("DELETE", ACTOR, params={"companyid": C, "email": PLAIN}).status_code == 403
    assert not one("SELECT 1 FROM user01t WHERE email = %s", (NEW,))
    assert _password(PLAIN) == "x"


def test_submaster_has_full_control_of_company_accounts(accounts):
    call = accounts
    # 관리자 추가 · 일반 사용자를 관리자로 승격
    assert call("POST", SUB, json={"companyid": C, "username": "새관리자", "email": NEW, "password": PW,
                                   "authority": "SUBMASTER"}).status_code == 201
    assert call("PUT", SUB, json=_update(PLAIN, "SUBMASTER")).status_code == 200
    # 자기에게 없는 메뉴(급여)를 가진 계정의 비밀번호도 재설정할 수 있다
    before = _password(RICH)
    assert call("PUT", SUB, json=_update(RICH, password=PW)).status_code == 200
    assert _password(RICH) != before
    # 다른 관리자 계정 삭제도 가능 (자기 계정 · 마지막 관리자는 여전히 막힘)
    assert call("DELETE", SUB, params={"companyid": C, "email": NEW}).status_code == 200
    assert call("DELETE", SUB, params={"companyid": C, "email": SUB}).status_code == 409
    # 다른 회사 계정은 여전히 못 다룬다
    assert call("GET", SUB, params={"companyid": "T02"}).status_code == 403
