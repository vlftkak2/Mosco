"""모스코 쪽(001 + 001과 같은 법인 그룹 사업장) / 고객사 쪽 구분이 필요한 운영 화면 (12/06 사용자 결정)

1) 라이선스 현황: 모스코 · 모스코 사업장은 빼고 고객사만 (목록 · 자동완성 · 확정 청구 모두)
2) 타사재고 현황: 모스코 · 모스코 사업장은 빼고 재고 공개한 고객사만 (요약 · 상세 · 고객사 목록)
3) AI 비용현황: 모스코 · 모스코 사업장 · 고객사 전부
4) 001 에 법인 그룹이 없어도 그룹이 있는 고객사가 빠지지 않는다 (NULL 비교 함정)
5) 접근: 모스코 · 모스코 사업장 계정은 일반 사용자라도 메뉴를 받으면 연다. 고객사는 메뉴 행이 있어도 막힌다.
   메뉴를 안 받은 모스코 일반 사용자도 막힌다. (비밀번호 로그인 → 사업장 전환까지 실제 로그인 흐름으로)
"""
import uuid
from datetime import date

import pytest

import security
from helpers import execute, one, rows
from services.auth.User import hash_password
from services.inventory import SharedStock as shared_stock
from services.masterdata import AiCost as ai_cost
from services.masterdata import LicenseRevenue as license_revenue

PW = "Ps!23456789a"
HQ_USER = "psr.hq@mosco-test.local"        # 001 일반 사용자 (운영 메뉴 받음), T01 사업장 계정도 있음
HQ_PLAIN = "psr.plain@mosco-test.local"    # 001 일반 사용자 (운영 메뉴 없음)
CUST = "psr.cust@mosco-test.local"         # T02 고객사 일반 사용자 (운영 메뉴 행을 SQL 로 억지로 넣음)
EMAILS = (HQ_USER, HQ_PLAIN, CUST)
OPS = ("LICENSE_REVENUE", "SHARED_STOCK", "AI_COST", "COMPANY_REGISTRATION")
REQ_PREFIX = "psr-"
THIS_MONTH = date.today().replace(day=1)


def _set_group(companyid, group):
    execute("UPDATE company01t SET company_group = %s WHERE companyid = %s", (group, companyid))


def _reset_caches():
    security._platform_cache["until"] = 0.0
    security.invalidate_all_access_cache()


def _cleanup(saved):
    for table, column in (("usermenupermission01t", "useremail"), ("usermenufavorite01t", "useremail")):
        execute(f"DELETE FROM {table} WHERE LOWER({column}) = ANY(%s)", ([e.lower() for e in EMAILS],))
    execute("DELETE FROM user01t WHERE LOWER(email) = ANY(%s)", ([e.lower() for e in EMAILS],))
    execute("DELETE FROM aichatusage01t WHERE request_id LIKE %s", (REQ_PREFIX + "%",))
    for companyid, group, head, stock_open in saved:
        execute("UPDATE company01t SET company_group = %s, group_head_yn = %s, stock_open_yn = %s WHERE companyid = %s",
                (group, head, stock_open, companyid))
    _reset_caches()


def _account(companyid, email, menus=(), home=None, code="PS01"):
    execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode, home_companyid)
               VALUES (%s, %s, '운영확인', %s, 'USER', 'Y', %s, %s)""",
            (companyid, email, None if home else hash_password(PW), code, home))
    for menu in ("HOME", *menus):
        execute("INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby) VALUES (%s, %s, %s, 'Y', 'pytest')",
                (companyid, email, menu))


def _chat_usage(companyid, cost):
    execute("""INSERT INTO aichatusage01t (request_id, companyid, companyname, user_email, usage_day, usage_month, status, model,
                                           estimated_cost_usd)
               VALUES (%s, %s, %s, 'psr.ai@mosco-test.local', CURRENT_DATE, %s, 'complete', 'test-model', %s)""",
            (REQ_PREFIX + uuid.uuid4().hex[:20], companyid, companyid, THIS_MONTH, cost))


@pytest.fixture
def psr(api):
    saved = [(r["companyid"], r["company_group"], r["group_head_yn"], r["stock_open_yn"])
             for r in rows("SELECT companyid, company_group, group_head_yn, stock_open_yn FROM company01t WHERE companyid IN ('001', 'T01', 'T02', 'T03')")]
    _cleanup(saved)
    # 001 + T01 = 모스코 그룹 (T01 = 모스코 사업장), T02 = 그룹 없는 고객사, T03 = 다른 그룹 고객사
    _set_group("001", "PSRG")
    _set_group("T01", "PSRG")
    _set_group("T02", None)
    _set_group("T03", "PSRC")
    execute("UPDATE company01t SET stock_open_yn = 'Y' WHERE companyid IN ('001', 'T01', 'T02', 'T03')")
    _account("001", HQ_USER, OPS)
    _account("T01", HQ_USER, OPS, home="001", code="PS02")      # 모스코 직원의 모스코 사업장 계정 (일반 사용자)
    _account("001", HQ_PLAIN, code="PS03")
    _account("T02", CUST, OPS, code="PS04")                     # 고객사: 운영 메뉴 행이 있어도 막혀야 한다
    for companyid, cost in (("001", 1.5), ("T01", 2.25), ("T02", 3.0), ("T03", 0.75)):
        _chat_usage(companyid, cost)
    _reset_caches()
    yield api
    _cleanup(saved)


def _ids(items):
    return {item["companyid"] for item in items}


def test_1_license_revenue_customers_only(psr):
    report = license_revenue.report(THIS_MONTH, THIS_MONTH)
    ids = _ids(report["companies"])
    assert {"T02", "T03"} <= ids and not ids & {"001", "T01"}
    assert report["summary"]["registered_count"] == len(report["companies"])
    assert license_revenue.report(THIS_MONTH, THIS_MONTH, "T01")["companies"] == []   # 모스코 사업장을 골라도 비어 있다
    found = {item["ckey"] for item in license_revenue.search_companies("T0")}
    assert {"T02", "T03"} <= found and "T01" not in found


def test_2_shared_stock_customers_only(psr):
    summary_ids = _ids(shared_stock.summary()["companies"])
    assert {"T02", "T03"} <= summary_ids and not summary_ids & {"001", "T01"}
    assert shared_stock.summary(companyid="T01")["companies"] == []
    detail = shared_stock.items()
    assert {"T02", "T03"} <= _ids(detail["companies"]) and not _ids(detail["companies"]) & {"001", "T01"}
    assert not {row["companyid"] for row in detail["items"]} & {"001", "T01"}


def test_3_ai_cost_every_company(psr):
    report = ai_cost.report(THIS_MONTH, THIS_MONTH)
    cost = {row["companyid"]: row["cost_now"] for row in report["companies"]}
    for companyid, expected in (("001", 1.5), ("T01", 2.25), ("T02", 3.0), ("T03", 0.75)):
        assert cost.get(companyid, 0) >= expected, companyid
    found = {item["ckey"] for item in ai_cost.search_companies("0")}
    assert "001" in found


def test_4_mosco_without_group_keeps_grouped_customers(psr):
    _set_group("001", None)
    _set_group("T01", None)
    _reset_caches()
    license_ids = _ids(license_revenue.report(THIS_MONTH, THIS_MONTH)["companies"])
    stock_ids = _ids(shared_stock.summary()["companies"])
    for ids in (license_ids, stock_ids):
        assert {"T01", "T02", "T03"} <= ids and "001" not in ids   # T03(다른 그룹)이 빠지면 NULL 함정


def _login(api, email, companyid=""):
    response = api.client.post("/api/login", json={"email": email, "password": PW, "companyid": companyid})
    assert response.status_code == 200, response.text
    return response.json()


def _get(api, token, path, **params):
    return api.client.get(path, headers={"Authorization": f"Bearer {token}"}, params=params)


PERIOD = {"date_from": THIS_MONTH.isoformat(), "date_to": THIS_MONTH.isoformat()}
SCREENS = (("/api/license-revenue", PERIOD), ("/api/shared-stock/summary", {}), ("/api/ai-cost", PERIOD), ("/api/companies", {}))


def test_5_login_access_by_side_not_by_grade(psr):
    # 모스코 일반 사용자 (메뉴 받음): 비밀번호 로그인 → 사업장을 고르라고 함 → 001 로 들어가 네 화면 모두 열림
    first = _login(psr, HQ_USER)
    assert first.get("need_company") and {c["companyid"] for c in first["companies"]} == {"001", "T01"}
    hq = _login(psr, HQ_USER, "001")
    assert hq["user_authority"] == "USER"
    menus = set(_get(psr, hq["access_token"], "/api/user-menu/mine").json()["menuids"])
    assert set(OPS) <= menus
    for path, params in SCREENS:
        assert _get(psr, hq["access_token"], path, **params).status_code == 200, path
    # 라이선스 현황 · AI 비용현황 응답도 회사 범위가 맞는지 (로그인한 토큰으로)
    lic = _get(psr, hq["access_token"], "/api/license-revenue", **PERIOD).json()
    assert not _ids(lic["companies"]) & {"001", "T01"}
    ai = _get(psr, hq["access_token"], "/api/ai-cost", **PERIOD).json()
    assert {"001", "T01", "T02", "T03"} <= _ids(ai["companies"])

    # 같은 사람이 모스코 사업장(T01)으로 전환: 일반 사용자 그대로, 네 화면 모두 열림
    site = psr.client.post("/api/switch-site", json={"companyid": "T01"}, headers={"Authorization": f"Bearer {hq['access_token']}"})
    assert site.status_code == 200, site.text
    site = site.json()
    assert site["user_company"] == "T01" and site["user_authority"] == "USER"
    assert set(OPS) <= set(_get(psr, site["access_token"], "/api/user-menu/mine").json()["menuids"])
    for path, params in SCREENS:
        assert _get(psr, site["access_token"], path, **params).status_code == 200, path

    # 메뉴를 안 받은 모스코 일반 사용자: 막힘
    plain = _login(psr, HQ_PLAIN)
    for path, params in SCREENS:
        assert _get(psr, plain["access_token"], path, **params).status_code == 403, path

    # 고객사 일반 사용자: 운영 메뉴 행이 있어도 메뉴에 안 보이고 막힘
    cust = _login(psr, CUST)
    assert not set(OPS) & set(_get(psr, cust["access_token"], "/api/user-menu/mine").json()["menuids"])
    for path, params in SCREENS:
        assert _get(psr, cust["access_token"], path, **params).status_code == 403, path


def test_6_site_leaves_mosco_group_loses_access(psr):
    """모스코 사업장이 그룹에서 빠지면(고객사가 되면) 운영 메뉴가 바로 닫힌다 (캐시 10초 안에서는 비움으로 즉시)."""
    hq = _login(psr, HQ_USER, "T01")
    assert _get(psr, hq["access_token"], "/api/ai-cost", **PERIOD).status_code == 200
    execute("DELETE FROM usermenupermission01t WHERE companyid = 'T01' AND LOWER(useremail) = LOWER(%s)", (HQ_USER,))
    execute("DELETE FROM user01t WHERE companyid = 'T01' AND LOWER(email) = LOWER(%s)", (HQ_USER,))
    _set_group("T01", None)
    _reset_caches()
    assert _get(psr, hq["access_token"], "/api/ai-cost", **PERIOD).status_code in (401, 403)
    lic = _get(psr, _login(psr, HQ_USER)["access_token"], "/api/license-revenue", **PERIOD).json()
    assert "T01" in _ids(lic["companies"])      # 이제 고객사 → 라이선스 현황에 나온다
