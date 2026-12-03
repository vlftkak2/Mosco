"""고객사 관리자(SUBMASTER)로 만들거나 올리면 기본 관리 메뉴(메뉴권한관리 · 계정관리)가 자동으로 켜진다 (company T02)."""
from helpers import execute, rows

from services.auth import User as user_module

C = "T02"
NEW = "t02.sub.new@mosco-test.local"
PROMOTED = "t02.sub.promoted@mosco-test.local"
PASSWORD = "Pytest!2345"


def _menus(email):
    return {r["menuid"] for r in rows(
        "SELECT menuid FROM usermenupermission01t WHERE companyid = %s AND LOWER(useremail) = LOWER(%s) AND useyn = 'Y'",
        (C, email))}


def _cleanup():
    for email in (NEW, PROMOTED):
        execute("DELETE FROM usermenupermission01t WHERE companyid = %s AND LOWER(useremail) = LOWER(%s)", (C, email))
        execute("DELETE FROM user01t WHERE companyid = %s AND LOWER(email) = LOWER(%s)", (C, email))


def test_submaster_gets_default_admin_menus():
    _cleanup()
    try:
        # 새로 만든 SUBMASTER: 기본 관리 메뉴 2개만 켜진다 / 일반 사용자: 아무 메뉴도 없다
        user_module.create_user(user_module.UserCreateInput(
            companyid=C, username="새관리자", email=NEW, password=PASSWORD, authority="SUBMASTER"), created_by="pytest")
        assert _menus(NEW) == set(user_module.SUBMASTER_DEFAULT_MENUS)
        user_module.create_user(user_module.UserCreateInput(
            companyid=C, username="승격대상", email=PROMOTED, password=PASSWORD, authority="USER"), created_by="pytest")
        assert _menus(PROMOTED) == set()

        # USER → SUBMASTER 로 올리면 켜진다. 이름만 고치는 수정(이미 SUBMASTER)은 꺼 둔 메뉴를 다시 켜지 않는다
        def update(authority, username="승격대상"):
            user_module.update_user(user_module.UserUpdateInput(
                companyid=C, original_email=PROMOTED, email=PROMOTED, username=username, authority=authority),
                actor_email="pytest")

        update("SUBMASTER")
        assert _menus(PROMOTED) == set(user_module.SUBMASTER_DEFAULT_MENUS)
        execute("UPDATE usermenupermission01t SET useyn = 'N' WHERE companyid = %s AND useremail = %s AND menuid = 'COMPANY_USER_MANAGEMENT'",
                (C, PROMOTED))
        update("SUBMASTER", username="승격관리자")
        assert _menus(PROMOTED) == {"USER_MENU_PERMISSION"}
        # SUBMASTER → USER 로 내려도 메뉴는 자동으로 빼지 않는다 (관리자가 메뉴권한관리에서 정리)
        update("USER")
        assert _menus(PROMOTED) == {"USER_MENU_PERMISSION"}
    finally:
        _cleanup()
