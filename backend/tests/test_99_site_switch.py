"""사업장 전환 (0031 법인 그룹 · 0033 사업장 계정): 같은 그룹 고객사끼리 전환하고, 사업장마다 계정 · 메뉴 권한을 따로 둔다.

1) 로그인 계정(home_companyid 없음)만 비밀번호로 로그인. 사업장 계정(home_companyid = 로그인 계정의 고객사)은 비밀번호가 없다.
2) 들어갈 사업장 = 로그인 계정의 고객사 + 사용 중인 사업장 계정이 있는 같은 그룹 고객사. 여러 곳이면 로그인 때 고른다.
3) 세션 · 퇴사 · 비밀번호는 로그인 계정 것, 권한 등급 · 메뉴 · 사용 여부는 그 사업장 계정 것 (추가할 때 로그인 계정 것을 복사, 이후 사업장에서 수정).
4) 사업장 계정 추가: 그 고객사 계정관리에서 같은 그룹 다른 고객사 로그인 계정의 이메일로. 라이선스를 쓴다. 그룹 밖 이메일은 '이미 등록된 이메일'.
5) 모스코(001)에는 사업장 계정을 둘 수 없다. 모스코 MASTER 를 추가하면 사업장에서도 MASTER(그 사업장 업무 메뉴 전부, 모스코 전용 기능은 모스코에서).
6) 고객사 그룹을 바꿔 사업장 계정 연결이 갈라지면 막는다.
"""
import pytest

import db
import security
from helpers import T01_MASTER, T02_MASTER, execute, one, rows, scalar
from services.auth.User import hash_password
from services.masterdata import Company as company_module

USER = "ss.user@mosco-test.local"     # T01 로그인 계정, T02 사업장 계정
NEW = "ss.new@mosco-test.local"
BOSS = "ss.boss@mosco-test.local"     # 모스코(001) MASTER, T01 사업장 계정
PW = "Ss!23456789a"
GENERIC = "계정 정보가 일치하지 않거나 회사 이용 상태를 확인할 수 없습니다."


def _cleanup():
    for email in (USER, NEW, BOSS):
        for table, column in (("usermenupermission01t", "useremail"), ("usermenufavorite01t", "useremail")):
            execute(f"DELETE FROM {table} WHERE companyid IN ('001', 'T01', 'T02', 'T03') AND LOWER({column}) = LOWER(%s)", (email,))
        execute("DELETE FROM user01t WHERE companyid IN ('001', 'T01', 'T02', 'T03') AND LOWER(email) = LOWER(%s)", (email,))
    execute("UPDATE company01t SET company_group = NULL, group_head_yn = 'N' WHERE companyid IN ('T01', 'T02', 'T03')")
    execute("UPDATE company01t SET company_group = NULL WHERE companyid = '001' AND group_head_yn = 'N'")
    security.invalidate_all_access_cache()


def _account(companyid, email, authority="USER", home=None, menus=(), code="SS01"):
    execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode, home_companyid)
               VALUES (%s, %s, '사업장사용자', %s, %s, 'Y', %s, %s)""",
            (companyid, email, None if home else hash_password(PW), authority, code, home))
    for menu in menus:
        execute("INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby) VALUES (%s, %s, %s, 'Y', 'pytest')",
                (companyid, email, menu))


@pytest.fixture
def ss(api):
    if not one("SELECT 1 AS x FROM information_schema.columns WHERE table_name = 'user01t' AND column_name = 'home_companyid'"):
        pytest.fail("마이그레이션 0033 이 테스트 DB에 적용되지 않았습니다: scripts/migrate.py --db-name Mosco_test")
    _cleanup()
    execute("UPDATE company01t SET company_group = 'TGRP' WHERE companyid IN ('T01', 'T02')")
    execute("UPDATE company01t SET licensed_seats = GREATEST(licensed_seats, 30) WHERE companyid IN ('T01', 'T02')")
    _account("T01", USER, menus=("HOME", "INBOUND_SEARCH"))
    _account("T02", USER, home="T01", menus=("HOME", "OUTBOUND_SEARCH"), code="SS02")   # T02 에선 다른 메뉴
    security.invalidate_all_access_cache()
    yield api
    _cleanup()


def _login(api, companyid="", email=USER, password=PW):
    return api.client.post("/api/login", json={"email": email, "password": password, "companyid": companyid})


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def _get(api, token, path):
    return api.client.get(path, headers=_bearer(token))


def _switch(api, token, companyid):
    return api.client.post("/api/switch-site", json={"companyid": companyid}, headers=_bearer(token))


def test_1_login_asks_site_and_uses_site_account_menus(ss):
    r = _login(ss)
    assert r.status_code == 200 and r.json()["need_company"] and "access_token" not in r.json()
    companies = r.json()["companies"]
    assert [c["companyid"] for c in companies] == ["T01", "T02"] and all(set(c) == {"companyid", "companyname"} for c in companies)
    body = _login(ss, "T02").json()
    assert body["success"] and body["user_company"] == "T02" and body["home_company"] == "T01"
    mine = _get(ss, body["access_token"], "/api/user-menu/mine").json()
    assert mine["companyid"] == "T02" and "OUTBOUND_SEARCH" in mine["menuids"] and "INBOUND_SEARCH" not in mine["menuids"]
    t1 = _switch(ss, body["access_token"], "T01").json()["access_token"]
    mine = _get(ss, t1, "/api/user-menu/mine").json()
    assert mine["companyid"] == "T01" and "INBOUND_SEARCH" in mine["menuids"] and "OUTBOUND_SEARCH" not in mine["menuids"]
    # 메뉴 권한으로 API 도 갈린다
    assert _get(ss, body["access_token"], "/api/inbound-search/details?date_from=2026-01-01&date_to=2026-01-31").status_code == 403
    assert _get(ss, t1, "/api/inbound-search/details?date_from=2026-01-01&date_to=2026-01-31").status_code == 200


def test_2_site_account_cannot_log_in_and_bad_requests_fail(ss):
    for args in (("T03",), ("ZZZ",), ("T02", USER, "Wrong!2345a")):
        r = _login(ss, *args)
        assert r.status_code == 401 and r.json()["detail"] == GENERIC, (args, r.text)
    assert one("SELECT password FROM user01t WHERE companyid = 'T02' AND email = %s", (USER,))["password"] is None


def test_3_site_account_off_or_ungrouped_closes_site(ss):
    t2 = _login(ss, "T02").json()["access_token"]
    execute("UPDATE user01t SET useyn = 'N' WHERE companyid = 'T02' AND email = %s", (USER,))
    security.invalidate_all_access_cache()
    r = _get(ss, t2, "/api/user-menu/mine")
    assert r.status_code == 401 and r.json()["detail"] == security.SITE_DENIED_MESSAGE
    assert _login(ss).json()["user_company"] == "T01"                                   # 한 곳만 남아 바로 들어감
    execute("UPDATE user01t SET useyn = 'Y' WHERE companyid = 'T02' AND email = %s", (USER,))
    execute("UPDATE company01t SET company_group = NULL WHERE companyid = 'T02'")
    security.invalidate_all_access_cache()
    assert _login(ss).json()["user_company"] == "T01"


def test_4_login_account_stopped_closes_every_site(ss):
    t2 = _login(ss, "T02").json()["access_token"]
    execute("UPDATE user01t SET useyn = 'N' WHERE companyid = 'T01' AND email = %s", (USER,))
    security.invalidate_all_access_cache()
    assert _get(ss, t2, "/api/user-menu/mine").status_code == 401
    assert _login(ss, "T02").status_code == 401


def test_5_switch_keeps_session_and_rejects_other_sites(ss):
    t2 = _login(ss, "T02").json()["access_token"]
    t1 = _switch(ss, t2, "T01").json()["access_token"]
    assert _get(ss, t2, "/api/user-menu/mine").status_code == 200                       # 같은 세션
    assert _switch(ss, t1, "T03").status_code == 403
    _login(ss, "T01")                                                                   # 다시 로그인 → 앞 세션 끊김
    assert _get(ss, t2, "/api/user-menu/mine").status_code == 401


def test_6_site_token_reads_site_data_only(ss):
    execute("INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby) VALUES ('T02', %s, 'INBOUND_SEARCH', 'Y', 'pytest')", (USER,))
    security.invalidate_all_access_cache()
    t2 = _login(ss, "T02").json()["access_token"]
    t1 = _switch(ss, t2, "T01").json()["access_token"]
    params = "?date_from=2000-01-01&date_to=2099-12-31&page_size=200"
    for token, companyid in ((t2, "T02"), (t1, "T01")):
        r = _get(ss, token, "/api/inbound-search/details" + params)
        assert r.status_code == 200, r.text
        receipts = {row["receiptno"] for row in r.json().get("items") or []}
        with db.connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT receiptno FROM inbound01t WHERE companyid = %s", (companyid,))
            expected = {row[0] for row in cursor.fetchall()}
        assert receipts <= expected, companyid


def test_7_own_account_actions_use_login_account(ss):
    t2 = _login(ss, "T02").json()["access_token"]
    assert ss.client.put("/api/user-menu/favorites", json={"menuids": ["OUTBOUND_SEARCH"]}, headers=_bearer(t2)).status_code == 200
    assert scalar("SELECT COUNT(*) FROM usermenufavorite01t WHERE companyid = 'T01' AND useremail = %s", (USER,)) == 1
    r = ss.client.post("/passwordapi/change-password", json={"password": PW, "changepassword": "Ss!23456789b"}, headers=_bearer(t2))
    assert r.status_code == 200, r.text
    assert _get(ss, r.json()["access_token"], "/api/user-menu/mine").json()["companyid"] == "T02"
    assert one("SELECT password FROM user01t WHERE companyid = 'T02' AND email = %s", (USER,))["password"] is None
    assert _login(ss, "T02", password="Ss!23456789b").json()["success"]


def test_8_adding_site_accounts(ss):
    # 새 이메일: 비밀번호 필수
    payload = {"companyid": "T01", "username": "새계정", "email": NEW, "authority": "USER"}
    r = ss.post("/api/company-users", T01_MASTER, json=payload)
    assert r.status_code in (400, 409) and "비밀번호" in r.text
    assert ss.post("/api/company-users", T01_MASTER, json={**payload, "password": PW}).status_code in (200, 201)
    execute("INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby) VALUES ('T01', %s, 'INBOUND_SEARCH', 'Y', 'pytest')", (NEW,))
    # T02 관리자가 같은 그룹 T01 계정 이메일로 추가 → 사업장 계정 (비밀번호 없음, 라이선스 사용, 비밀번호 · 권한을 넣어도 무시 — 등급 · 메뉴는 로그인 계정 것 복사)
    before = scalar("SELECT COUNT(*) FROM user01t WHERE companyid = 'T02' AND useyn = 'Y'")
    r = ss.post("/api/company-users", T02_MASTER, json={**payload, "companyid": "T02", "authority": "SUBMASTER", "password": "Ss!23456789z"})
    assert r.status_code in (200, 201), r.text
    row = one("SELECT home_companyid, password, authority FROM user01t WHERE companyid = 'T02' AND email = %s", (NEW,))
    assert row["home_companyid"] == "T01" and row["password"] is None and row["authority"] == "USER"
    assert scalar("SELECT COUNT(*) FROM user01t WHERE companyid = 'T02' AND useyn = 'Y'") == before + 1
    assert scalar("SELECT COUNT(*) FROM usermenupermission01t WHERE companyid = 'T02' AND useremail = %s AND menuid = 'INBOUND_SEARCH'", (NEW,)) == 1   # 메뉴 복사
    listing = ss.get("/api/company-users", T02_MASTER, params={"companyid": "T02"}).json()
    item = next(x for x in listing["items"] if x["email"] == NEW)
    assert item["home_companyid"] == "T01" and item["home_companyname"]
    assert listing["company"]["company_group"] == "TGRP"
    # 비밀번호는 로그인 계정 것: 사업장 비밀번호로는 못 들어감
    assert _login(ss, "T02", email=NEW, password="Ss!23456789z").status_code == 401
    assert _login(ss, "T02", email=NEW).json()["user_authority"] == "USER"
    # 같은 사업장에 두 번 · 그룹 밖(T03)에는 추가 못 함
    for actor, companyid in ((T02_MASTER, "T02"), ("t03.approver@mosco-test.local", "T03")):
        r = ss.post("/api/company-users", actor, json={**payload, "companyid": companyid})
        assert r.status_code in (400, 403, 409), (companyid, r.text)
        if r.status_code != 403:
            assert "이미 등록된 이메일" in r.text
    # 사업장 계정: 비밀번호 · 이메일은 못 바꿈, 권한은 이 사업장에서
    base = {"companyid": "T02", "original_email": NEW, "email": NEW, "username": "새계정", "authority": "USER", "useyn": "Y"}
    assert ss.put("/api/company-users", T02_MASTER, json={**base, "password": "Ss!23456789c"}).status_code in (400, 409)
    assert ss.put("/api/company-users", T02_MASTER, json={**base, "email": "other@mosco-test.local"}).status_code in (400, 409)
    r = ss.put("/api/company-users", T02_MASTER, json={**base, "username": "사업장이름"}); assert r.status_code == 200, r.text   # 이름 · 권한은 이 사업장에서 (T02 관리자가 이 계정뿐이라 내리지는 못함 — 기존 규칙)
    # 로그인 계정: 사업장 계정이 있으면 이메일 변경 · 삭제를 막는다
    home = {"companyid": "T01", "original_email": NEW, "email": "renamed@mosco-test.local", "username": "새계정", "authority": "USER", "useyn": "Y"}
    r = ss.put("/api/company-users", T01_MASTER, json=home)
    assert r.status_code in (400, 409) and "사업장 계정" in r.text
    r = ss.delete("/api/company-users", T01_MASTER, params={"companyid": "T01", "email": NEW})
    assert r.status_code in (400, 409) and "사업장 계정" in r.text
    # 사업장에서 등급을 바꿀 수 있다 → 그 사업장 토큰만 그 등급, 본사는 그대로
    assert ss.put("/api/company-users", T02_MASTER, json={**base, "authority": "SUBMASTER"}).status_code == 200
    assert one("SELECT authority FROM user01t WHERE companyid = 'T02' AND email = %s", (NEW,))["authority"] == "SUBMASTER"
    security.invalidate_all_access_cache()
    t2 = _login(ss, "T02", email=NEW).json()
    assert t2["user_authority"] == "SUBMASTER"
    assert _get(ss, t2["access_token"], "/api/user-menu/mine").json()["authority"] == "SUBMASTER"
    t1 = _switch(ss, t2["access_token"], "T01").json()
    assert t1["user_authority"] == "USER" and _get(ss, t1["access_token"], "/api/user-menu/mine").json()["authority"] == "USER"
    # 본사 등급을 바꿔도 사업장 계정은 그대로 (사업장에서 고친 값을 덮어쓰지 않는다)
    assert ss.put("/api/company-users", T01_MASTER, json={**home, "email": NEW, "username": "새이름", "authority": "SUBMASTER"}).status_code == 200
    # 다른 회사 직원의 사업장 계정을 플랫폼 관리자로 올릴 수는 없다
    r = ss.put("/api/company-users", T02_MASTER, json={**base, "authority": "MASTER"})
    assert r.status_code in (400, 403, 409), r.text
    # 사업장 계정을 지우면 로그인 계정도 지울 수 있다 (T02 픽스처 관리자도 관리자로 세므로 마지막 관리자 규칙에 걸리지 않음)
    assert ss.delete("/api/company-users", T02_MASTER, params={"companyid": "T02", "email": NEW}).status_code == 200
    assert ss.delete("/api/company-users", T01_MASTER, params={"companyid": "T01", "email": NEW}).status_code == 200


def test_8a_site_master_counts_as_company_admin(ss):
    """사업장의 플랫폼 관리자(모스코 계정을 추가한 경우)도 '마지막 관리자' 규칙에서 관리자로 센다.
    그 사업장의 유일한 고객사 관리자를 플랫폼 관리자로 올릴 수 있고, 관리자가 0명이 되는 강등 · 중지 · 삭제만 막는다."""
    from services.auth import User as account
    _account("001", BOSS, authority="MASTER", code="SS09")
    _account("T02", BOSS, authority="SUBMASTER", home="001", code="SS09")
    admins = [(r["email"], r["authority"]) for r in rows("""SELECT email, authority FROM user01t WHERE companyid = 'T02' AND LOWER(email) <> LOWER(%s)
                                             AND authority IN ('MASTER', 'SUBMASTER')""", (BOSS,))]
    execute("UPDATE user01t SET authority = 'USER' WHERE companyid = 'T02' AND email = ANY(%s)", ([e for e, _ in admins],))
    try:
        def change(authority, useyn="Y"):
            account.update_user(account.UserUpdateInput(companyid="T02", original_email=BOSS, email=BOSS,
                                                        username="사업장사용자", authority=authority, useyn=useyn))
        change("MASTER")                                   # 유일한 고객사 관리자 → 플랫폼 관리자: 관리자는 그대로 1명
        assert one("SELECT authority FROM user01t WHERE companyid = 'T02' AND email = %s", (BOSS,))["authority"] == "MASTER"
        change("SUBMASTER")                                # 되돌리기도 된다
        change("MASTER")
        for authority, useyn in (("USER", "Y"), ("MASTER", "N")):   # 관리자가 0명이 되면 막는다
            with pytest.raises(ValueError, match=account.LAST_COMPANY_ADMIN_MESSAGE):
                change(authority, useyn)
        with pytest.raises(ValueError, match=account.LAST_COMPANY_ADMIN_MESSAGE):
            account.delete_user("T02", BOSS)
    finally:
        for email, authority in admins:
            execute("UPDATE user01t SET authority = %s WHERE companyid = 'T02' AND email = %s", (authority, email))
    change("USER")                                         # 다른 관리자가 있으면 내릴 수 있다


def test_8b_email_check_before_adding(ss):
    """새 계정 화면 이메일 미리 확인: new · site(이름 · 권한 채움) · exists · taken(어느 회사인지 안 알려 줌) · 다른 회사 조회 막힘"""
    def chk(token, companyid, email):
        return ss.get("/api/company-users/email-check", token, params={"companyid": companyid, "email": email})
    assert chk(T02_MASTER, "T02", "nobody.here@mosco-test.local").json()["status"] == "new"
    r = chk(T02_MASTER, "T02", USER.upper()).json()          # T02 에 이미 사업장 계정이 있음
    assert r["status"] == "exists"
    execute("DELETE FROM usermenupermission01t WHERE companyid = 'T02' AND LOWER(useremail) = LOWER(%s)", (USER,))
    execute("DELETE FROM user01t WHERE companyid = 'T02' AND LOWER(email) = LOWER(%s)", (USER,))
    r = chk(T02_MASTER, "T02", USER).json()
    assert r["status"] == "site" and r["home_companyid"] == "T01" and r["username"] == "사업장사용자" and r["authority"] == "USER"
    execute("UPDATE company01t SET company_group = NULL WHERE companyid = 'T02'")
    r = chk(T02_MASTER, "T02", USER).json()
    assert r == {"success": True, "status": "taken"}            # 그룹 밖: 어느 회사 계정인지 알려 주지 않음
    assert chk(T02_MASTER, "T01", USER).status_code == 403    # 다른 회사는 조회 불가


def test_8c_site_account_master_only_from_mosco(ss):
    """12/12: 사업장 계정은 원래 등급을 복사하지만 MASTER 는 모스코(001) 계정만 유지한다.
    고객사의 예전 MASTER 를 사업장 계정으로 추가하면 고객사 관리자(SUBMASTER)로 복사된다 (관리 메뉴 포함)."""
    from services.auth import User as account
    _account("T01", NEW, authority="MASTER", code="SS07")            # 고객사에 남아 있는 예전 MASTER
    r = ss.get("/api/company-users/email-check", T02_MASTER, params={"companyid": "T02", "email": NEW}).json()
    assert r["status"] == "site" and r["authority"] == "SUBMASTER"   # 미리보기도 같은 규칙
    account.create_user(account.UserCreateInput(companyid="T02", username="x", email=NEW, authority="USER"), created_by="pytest")
    assert one("SELECT authority FROM user01t WHERE companyid = 'T02' AND email = %s", (NEW,))["authority"] == "SUBMASTER"
    menus = {x["menuid"] for x in rows("SELECT menuid FROM usermenupermission01t WHERE companyid = 'T02' AND useremail = %s AND useyn = 'Y'", (NEW,))}
    assert {"COMPANY_USER_MANAGEMENT", "USER_MENU_PERMISSION"} <= menus
    # 모스코 MASTER 는 사업장에서도 MASTER (기존 설계 그대로)
    execute("UPDATE company01t SET company_group = 'TGRP' WHERE companyid = '001'")
    _account("001", BOSS, authority="MASTER", code="SS08")
    account.create_user(account.UserCreateInput(companyid="T01", username="x", email=BOSS, authority="USER"), created_by="pytest")
    assert one("SELECT authority, home_companyid FROM user01t WHERE companyid = 'T01' AND email = %s", (BOSS,)) == {"authority": "MASTER", "home_companyid": "001"}


def test_9_group_change_guard(ss):
    with db.connect() as connection, connection.cursor() as cursor:
        for companyid, group in (("T02", "OTHER"), ("T02", ""), ("T01", "OTHER")):
            with pytest.raises(ValueError, match="그룹이 달라지니"):
                company_module._check_company_group(cursor, companyid, group)
        company_module._check_company_group(cursor, "T03", "")
        company_module._check_company_group(cursor, "001", "TGRP")      # 모스코도 그룹을 둘 수 있다


def test_9b_group_head_one_per_group(ss):
    """그룹 본사(0035): 그룹마다 하나, 그룹이 없으면 본사가 될 수 없다."""
    row = one("SELECT * FROM company01t WHERE companyid = 'T02'")
    base = {k: row[k] for k in company_module.CompanyInput.model_fields if k in row and row[k] is not None}
    base["license_unit_price"] = 0
    no_group = company_module.CompanyInput(**{**base, "company_group": "", "group_head_yn": "Y"})
    assert no_group.group_head_yn == "N"
    execute("UPDATE company01t SET group_head_yn = 'Y' WHERE companyid = 'T01'")
    head = company_module.CompanyInput(**{**base, "company_group": "TGRP", "group_head_yn": "Y"})
    with db.connect() as connection, connection.cursor() as cursor:
        with pytest.raises(ValueError, match="이미 본사"):
            company_module._check_group_head(cursor, "T02", head)
        company_module._check_group_head(cursor, "T01", head)            # 자기 자신은 그대로 본사
    execute("UPDATE company01t SET group_head_yn = 'N' WHERE companyid = 'T01'")
    with db.connect() as connection, connection.cursor() as cursor:
        company_module._check_group_head(cursor, "T02", head)            # 본사를 풀면 다른 고객사를 본사로


def test_10_mosco_staff_go_to_sites_but_not_back(ss):
    execute("UPDATE company01t SET company_group = 'TGRP' WHERE companyid = '001'")
    _account("001", BOSS, authority="MASTER", code="SSB")
    _account("T01", BOSS, authority="MASTER", home="001", code="SSB")
    security.invalidate_all_access_cache()

    assert [c["companyid"] for c in _login(ss, email=BOSS).json()["companies"]] == ["001", "T01"]
    body = _login(ss, "T01", email=BOSS).json()
    assert body["user_authority"] == "MASTER"                                            # 플랫폼 관리자 그대로
    mine = _get(ss, body["access_token"], "/api/user-menu/mine").json()
    assert mine["authority"] == "MASTER" and {"INBOUND_SEARCH", "OUTBOUND_SEARCH", "COMPANY_USER_MANAGEMENT"} <= set(mine["menuids"])
    # 12/06 결정: 모스코와 같은 그룹의 사업장(모스코 사업장)도 모스코 전용 메뉴를 쓴다 — 사업장 MASTER 는 그 메뉴까지 열림
    assert {"SHARED_STOCK", "COMPANY_REGISTRATION"} <= set(mine["menuids"])
    assert _get(ss, body["access_token"], "/api/inbound-search/details?date_from=2026-01-01&date_to=2026-01-31").status_code == 200
    assert _get(ss, body["access_token"], "/api/companies").status_code == 200
    assert _get(ss, body["access_token"], "/api/shared-stock/summary").status_code == 200
    # T01 관리자는 이 MASTER 사업장 계정을 고치거나 지울 수 없다
    r = ss.put("/api/company-users", T01_MASTER, json={"companyid": "T01", "original_email": BOSS, "email": BOSS, "username": "x", "authority": "MASTER", "useyn": "N"})
    assert r.status_code == 403, r.text
    back = _switch(ss, body["access_token"], "001").json()
    assert back["user_authority"] == "MASTER" and _get(ss, back["access_token"], "/api/companies").status_code == 200

    # 다른 회사 계정은 모스코(001)에 사업장 계정을 둘 수 없다 (추가 막힘, DB 에 넣어도 무시)
    r = ss.client.post("/api/company-users", json={"companyid": "001", "username": "x", "email": USER, "authority": "USER"},
                       headers=_bearer(back["access_token"]))
    assert r.status_code in (400, 409) and "이미 등록된 이메일" in r.text, r.text
    _account("001", USER, home="T01", code="SSX")
    security.invalidate_all_access_cache()
    assert [c["companyid"] for c in _login(ss).json()["companies"]] == ["T01", "T02"]
    assert _login(ss, "001").status_code == 401
