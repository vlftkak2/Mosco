"""계정 삭제: 다른 회사 계정은 무엇을 조회하기 전에 거절한다 (12/09 고객사 분리 전수 점검).

전에는 회사 · 계정을 먼저 찾은 뒤 권한을 봐서, 거절 문구(403 / 404 '찾을 수 없음' / 409 '○○ 계정은 …')로
다른 회사에 그 이메일 계정이 있는지, 이름이 무엇인지 알 수 있었다.
"""
import pytest

from helpers import T01_MASTER, T01_USER, T02_MASTER, execute, ok, scalar
from services.auth import User as user_module

URL = "/api/company-users"
TEMP = "t02.temp-delete@mosco-test.local"


def _user_rows(companyid):
    return scalar("SELECT count(*) FROM user01t WHERE companyid = %s", (companyid,))


def test_other_company_gets_same_answer_whether_account_exists_or_not(api):
    before = _user_rows("T01")
    answers = [api.delete(URL, T02_MASTER, params=params) for params in (
        {"companyid": "T01", "email": T01_USER},                       # 있는 계정
        {"companyid": "T01", "email": T01_MASTER},                     # 있는 관리자 계정
        {"companyid": "T01", "email": "nobody@mosco-test.local"},      # 없는 계정
        {"companyid": "ZZ_NO_COMPANY", "email": T01_USER},             # 없는 회사
    )]
    assert {r.status_code for r in answers} == {403}, [(r.status_code, r.text) for r in answers]
    assert {r.json()["detail"] for r in answers} == {"다른 회사 계정은 삭제할 수 없습니다."}
    assert _user_rows("T01") == before


def test_service_refuses_before_looking_anything_up():
    actor = {"companyid": "T02", "email": T02_MASTER, "authority": "MASTER"}
    for companyid, email in (("T01", T01_USER), ("ZZ_NO_COMPANY", "nobody@x.local")):
        with pytest.raises(PermissionError, match="다른 회사 계정은 삭제할 수 없습니다"):
            user_module.delete_user(companyid, email, actor=actor)


def test_own_company_delete_still_works(api):
    execute("DELETE FROM user01t WHERE companyid = 'T02' AND email = %s", (TEMP,))
    execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode)
               VALUES ('T02', %s, 'T02임시', 'x', 'USER', 'Y', 'T02X')""", (TEMP,))
    try:
        missing = api.delete(URL, T02_MASTER, params={"companyid": "T02", "email": "nobody@mosco-test.local"})
        assert missing.status_code == 404, missing.text     # 자기 회사는 지금처럼 '찾을 수 없음'
        ok(api.delete(URL, T02_MASTER, params={"companyid": "T02", "email": TEMP}))
        assert scalar("SELECT count(*) FROM user01t WHERE companyid = 'T02' AND email = %s", (TEMP,)) == 0
        own = api.delete(URL, T02_MASTER, params={"companyid": "T02", "email": T02_MASTER})
        assert own.status_code == 409 and "현재 로그인한 관리자 계정" in own.text
    finally:
        execute("DELETE FROM user01t WHERE companyid = 'T02' AND email = %s", (TEMP,))
