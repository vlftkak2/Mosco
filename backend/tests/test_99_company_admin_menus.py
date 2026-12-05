"""고객사의 관리 메뉴(계정관리 · 메뉴권한관리)는 메뉴권한이 아니라 권한(authority)으로 정해진다.
- 고객사 관리자(SUBMASTER): 항상 켜짐 → 자기 회사 계정 · 메뉴에 전권 (자기 메뉴 포함)
- 일반 사용자(USER): 예전에 받은 행이 남아 있어도 꺼짐 → 계정관리 · 메뉴권한관리 API 403
- 메뉴권한관리 화면에서 고객사의 관리 메뉴는 잠겨 보이고(체크는 권한대로), 저장에 섞여 와도 무시된다
- 관리자를 일반 사용자로 내리면 그 즉시 관리 메뉴가 사라지고, 올리면 생긴다"""
import secrets

import pytest

import security
from helpers import execute, rows

C = "T01"
SUB = "mpg.sub@mosco-test.local"       # SUBMASTER, 관리 메뉴 행 없음 (권한만으로 켜지는지)
OLD = "mpg.user@mosco-test.local"      # USER, 예전에 받은 관리 메뉴 행이 남아 있음
PLAIN = "mpg.plain@mosco-test.local"   # USER
ADMIN_MENUS = {"USER_MENU_PERMISSION", "COMPANY_USER_MANAGEMENT"}


def _user(email, authority, menus):
    sid = secrets.token_hex(16)
    execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode, session_id)
               VALUES (%s, %s, %s, 'x', %s, 'Y', %s, %s)""", (C, email, email.split("@")[0][:20], authority, email[:8], sid))
    for menuid in menus:
        execute("""INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
                   VALUES (%s, %s, %s, 'Y', 'pytest')""", (C, email, menuid))
    return sid


def _granted(email):
    return {row["menuid"] for row in rows("""SELECT menuid FROM usermenupermission01t
                                             WHERE companyid = %s AND useremail = %s AND useyn = 'Y'""", (C, email))}


@pytest.fixture
def accounts(api):
    emails = [SUB, OLD, PLAIN]
    execute("DELETE FROM usermenupermission01t WHERE companyid = %s AND useremail = ANY(%s)", (C, emails))
    execute("DELETE FROM user01t WHERE companyid = %s AND email = ANY(%s)", (C, emails))
    sids = {
        SUB: _user(SUB, "SUBMASTER", ["HOME"]),
        OLD: _user(OLD, "USER", ["HOME", *ADMIN_MENUS]),
        PLAIN: _user(PLAIN, "USER", ["HOME"]),
    }
    security.invalidate_all_access_cache()

    def call(method, actor, path, **kwargs):
        token = security.create_access_token({"user_email": actor, "user_company": C, "session_id": sids[actor]})
        return api.client.request(method, path, headers={"Authorization": f"Bearer {token}"}, **kwargs)

    yield call
    execute("DELETE FROM usermenupermission01t WHERE companyid = %s AND useremail = ANY(%s)", (C, emails))
    execute("DELETE FROM user01t WHERE companyid = %s AND email = ANY(%s)", (C, emails))
    security.invalidate_all_access_cache()


def test_admin_menus_follow_authority(accounts):
    call = accounts
    # 관리자: 행이 없어도 관리 메뉴가 켜진다
    mine = call("GET", SUB, "/api/user-menu/mine").json()["menuids"]
    assert ADMIN_MENUS <= set(mine)
    assert call("GET", SUB, "/api/company-users", params={"companyid": C}).status_code == 200
    # 일반 사용자: 예전 행이 남아 있어도 꺼진다
    mine = call("GET", OLD, "/api/user-menu/mine").json()["menuids"]
    assert not ADMIN_MENUS & set(mine)
    assert call("GET", OLD, "/api/company-users", params={"companyid": C}).status_code == 403
    assert call("GET", OLD, "/api/user-menu/users", params={"companyid": C}).status_code == 403
    assert call("PUT", OLD, "/api/user-menu/permissions",
                json={"companyid": C, "useremail": SUB, "menuids": []}).status_code == 403


def test_admin_menus_listed_locked_in_customer_company(accounts):
    call = accounts
    # 목록에는 보이되 잠겨 있고, 체크는 권한대로 (일반 사용자: 해제, 관리자: 체크)
    listed = {item["menuid"]: item for item in
              call("GET", SUB, "/api/user-menu/permissions", params={"companyid": C, "useremail": PLAIN}).json()["items"]}
    for menuid in ADMIN_MENUS:
        assert listed[menuid]["locked"] and not listed[menuid]["granted"]
    listed = {item["menuid"]: item for item in
              call("GET", SUB, "/api/user-menu/permissions", params={"companyid": C, "useremail": SUB}).json()["items"]}
    for menuid in ADMIN_MENUS:
        assert listed[menuid]["locked"] and listed[menuid]["granted"]
    assert not listed["HOME"].get("locked")
    # 저장에 섞여 와도 무시: 일반 사용자에게 생기지 않는다
    response = call("PUT", SUB, "/api/user-menu/permissions",
                    json={"companyid": C, "useremail": PLAIN, "menuids": ["HOME", "USER_MENU_PERMISSION"]})
    assert response.status_code == 200
    assert "USER_MENU_PERMISSION" not in _granted(PLAIN)
    security.invalidate_all_access_cache()
    assert "USER_MENU_PERMISSION" not in call("GET", PLAIN, "/api/user-menu/mine").json()["menuids"]
    # 관리자 본인 저장에서 빠져도 관리 메뉴는 그대로
    assert call("PUT", SUB, "/api/user-menu/permissions",
                json={"companyid": C, "useremail": SUB, "menuids": ["HOME"]}).status_code == 200
    security.invalidate_all_access_cache()
    assert ADMIN_MENUS <= set(call("GET", SUB, "/api/user-menu/mine").json()["menuids"])

def test_submaster_has_full_control_of_menus(accounts):
    call = accounts
    # 일반 사용자에게 관리자 자신에게 없는 메뉴도 줄 수 있고, 자기 메뉴도 바꿀 수 있다
    assert call("PUT", SUB, "/api/user-menu/permissions",
                json={"companyid": C, "useremail": PLAIN, "menuids": ["HOME", "PAYROLL"]}).status_code == 200
    assert _granted(PLAIN) == {"HOME", "PAYROLL"}
    assert call("PUT", SUB, "/api/user-menu/permissions",
                json={"companyid": C, "useremail": SUB, "menuids": ["HOME", "PAYROLL"]}).status_code == 200
    # 자기 메뉴를 저장해도 관리 메뉴는 그대로 (권한으로 정해짐)
    security.invalidate_all_access_cache()
    assert ADMIN_MENUS <= set(call("GET", SUB, "/api/user-menu/mine").json()["menuids"])


def test_promote_and_demote_switch_admin_menus(accounts):
    call = accounts

    def update(email, authority):
        return call("PUT", SUB, "/api/company-users", json={
            "companyid": C, "original_email": email, "email": email, "username": email.split("@")[0][:20],
            "authority": authority, "useyn": "Y", "password": ""})

    # 관리자가 일반 사용자를 관리자로 올린다 → 관리 메뉴가 생긴다
    assert update(PLAIN, "SUBMASTER").status_code == 200
    assert call("GET", PLAIN, "/api/company-users", params={"companyid": C}).status_code == 200
    # 다른 관리자를 다시 일반 사용자로 내린다 → 바로 사라진다
    assert update(PLAIN, "USER").status_code == 200
    assert call("GET", PLAIN, "/api/company-users", params={"companyid": C}).status_code == 403
