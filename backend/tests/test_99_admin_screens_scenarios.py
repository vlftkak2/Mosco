"""어드민 화면 시나리오 (12/08): 고객사관리 과금 → 라이선스현황, 타사재고현황, 사용량현황, 세금계산서 이용현황, 접근 권한.

금액은 고객사관리 API 로 저장하고 라이선스현황 API 로 읽어 손으로 계산한 값과 맞춘다 (지난달 상황은 날짜를 과거로 넣어 만든다).
"""
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

import security
from helpers import execute, ok, rows, scalar
from services.auth.User import hash_password
from services.masterdata import LicenseCharge

KST = ZoneInfo("Asia/Seoul")
PW = "As!23456789a"
TODAY = datetime.now(KST).date()
THIS = TODAY.replace(day=1)
CO = "ASC1"                    # 시나리오용 고객사
SITE = "ASC2"                  # 모스코 그룹 사업장
ALL = (CO, SITE)
OPS = ("COMPANY_REGISTRATION", "LICENSE_REVENUE", "SHARED_STOCK", "AI_COST")   # 12/12 세금계산서 이용현황은 AI_COST 화면의 탭
# 이름: (회사, 권한, 운영 메뉴 행을 넣었는지, 다섯 화면이 열려야 하는지)
PEOPLE = {
    "hq_master": ("001", "MASTER", False, True), "hq_user_menu": ("001", "USER", True, True), "hq_user_plain": ("001", "USER", False, False),
    "site_master": (SITE, "MASTER", False, True),   # 본사 MASTER 가 사업장으로 들어온 경우 (사업장 계정)
    "site_user_menu": (SITE, "USER", True, True), "site_admin_plain": (SITE, "SUBMASTER", False, False),
    "cust_master": (CO, "MASTER", True, False), "cust_admin": (CO, "SUBMASTER", True, False), "cust_user": (CO, "USER", True, False),
}


def back(months: int) -> date:
    index = THIS.year * 12 + THIS.month - 1 - months
    return date(index // 12, index % 12 + 1, 1)


def mail(name):
    name = "hq_master" if name == "site_master" else name   # 같은 사람
    return f"asc.{name}@mosco-test.local"


def _purge():
    for table in ("aiorderanalysis01t", "aichatusage01t", "taxinvoice01t", "usermenufavorite01t", "usermenupermission01t", "user01t",
                  "company_license_charge01t", "company_license01t", "codemaster01t", "company01t"):
        execute(f"DELETE FROM {table} WHERE companyid = ANY(%s)", (list(ALL),))
    for table, column in (("usermenufavorite01t", "useremail"), ("usermenupermission01t", "useremail"), ("user01t", "email")):
        execute(f"DELETE FROM {table} WHERE {column} LIKE 'asc.%%@mosco-test.local'")


def _reset():
    security._platform_cache["until"] = 0.0
    security.invalidate_all_access_cache()


@pytest.fixture
def adm(api):
    group = scalar("SELECT company_group FROM company01t WHERE companyid = '001'")
    _purge()
    execute("UPDATE company01t SET company_group = 'ASCG' WHERE companyid = '001'")
    for code, name, grp in ((CO, "시나리오고객사", None), (SITE, "시나리오사업장", "ASCG")):
        execute("""INSERT INTO company01t (companyid, companyname, company_status, licensed_seats, company_group, created_by)
                   VALUES (%s, %s, 'ACTIVE', 10, %s, 'pytest')""", (code, name, grp))
    hashed = hash_password(PW)
    for n, (name, (company, authority, menu, _)) in enumerate(PEOPLE.items()):
        home = "001" if name == "site_master" else None
        execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode, home_companyid)
                   VALUES (%s, %s, %s, %s, %s, 'Y', %s, %s)""", (company, mail(name), name, None if home else hashed, authority, f"AS{n:02d}", home))
        for menuid in ("HOME", *(OPS if menu else ())):
            execute("INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby) VALUES (%s, %s, %s, 'Y', 'pytest')",
                    (company, mail(name), menuid))
    _reset()
    yield Admin(api)
    _purge()
    execute("UPDATE company01t SET company_group = %s WHERE companyid = '001'", (group,))
    _reset()


class Admin:
    def __init__(self, api):
        self.client = api.client
        self.tokens = {}

    def call(self, method, path, who="hq_master", **kw):
        if who not in self.tokens:
            body = ok(self.client.post("/api/login", json={"email": mail(who), "password": PW, "companyid": PEOPLE[who][0]}))
            self.tokens[who] = body["access_token"]
        return self.client.request(method, path, headers={"Authorization": f"Bearer {self.tokens[who]}"}, **kw)

    def save(self, seats=10, price=0, start=None, end=None, status="ACTIVE", code=CO, expect=200, **kw):
        body = {"companyid": code, "companyname": "시나리오고객사" if code == CO else "시나리오사업장", "company_status": status,
                "licensed_seats": seats, "license_unit_price": price, "license_start": start and start.isoformat(),
                "license_end": end and end.isoformat(), "company_group": "ASCG" if code == SITE else "", **kw}
        response = self.call("PUT", f"/api/companies/{code}", json=body)
        assert response.status_code == expect, response.text
        return response.json()

    def revenue(self, months=4, code=CO):
        """라이선스현황의 [.. 지난달, 이번 달] 금액"""
        body = ok(self.call("GET", "/api/license-revenue", params={"date_from": back(months - 1).isoformat(), "date_to": THIS.isoformat(), "companyid": code}))
        return body["companies"][0]["amounts"] if body["companies"] else None

    def listed(self, code=CO):
        return next(r for r in ok(self.call("GET", "/api/companies", params={"q": code}))["items"] if r["companyid"] == code)


# ── 라이선스: 고객사관리 → 라이선스현황 ───────────────────────────────
def test_fee_is_seats_times_price_from_start_month(adm):
    adm.save(seats=5 + 5, price=30000, start=back(2).replace(day=20))            # 두 달 전 20일 시작 → 그 달도 한 달 치
    assert adm.revenue() == [0, 300000, 300000, 300000]
    assert float(adm.listed()["license_fee"]) == 300000
    assert scalar("SELECT COUNT(*) FROM company_license_charge01t WHERE companyid = %s", (CO,)) == 2   # 이번 달은 아직 확정 전
    assert LicenseCharge.close_all_now() == 0                                    # 여러 번 돌아도 같다


def test_price_and_seat_change_apply_from_this_month(adm):
    adm.save(price=30000, start=back(2))
    adm.save(seats=20, price=40000, start=back(2))
    assert adm.revenue() == [0, 300000, 300000, 800000]


def test_server_was_off_fills_missing_months(adm):
    adm.save(price=10000, start=back(3))
    execute("DELETE FROM company_license_charge01t WHERE companyid = %s AND charge_month >= %s", (CO, back(2)))
    assert adm.revenue() == [100000, 0, 0, 100000]
    LicenseCharge.close_all_now()
    assert adm.revenue() == [100000, 100000, 100000, 100000]


def test_suspend_then_resume_skips_paused_months(adm):
    stop = back(3).replace(day=15)
    adm.save(price=10000, start=back(3), end=stop, status="SUSPENDED")           # 석 달 전 15일 정지
    assert adm.revenue() == [100000, 0, 0, 0]
    assert not float(adm.listed()["license_fee"] or 0)                           # 이번 달 청구가 없으면 목록도 '-'
    adm.save(price=10000, start=back(3))                                         # 이번 달 다시 이용중 → 쉰 달은 청구 안 함
    assert adm.revenue() == [100000, 0, 0, 100000]


def test_future_start_and_mosco_site_are_not_counted(adm):
    nxt = back(-1)
    adm.save(price=10000, start=nxt)
    assert adm.revenue() == [0, 0, 0, 0] and not float(adm.listed()["license_fee"] or 0)
    adm.save(code=SITE, price=10000, start=back(2))
    assert adm.revenue(code=SITE) is None                                        # 모스코 사업장은 현황에 없다


def test_price_without_start_or_reversed_period_is_refused(adm):
    adm.save(price=10000, expect=422)
    adm.save(price=10000, start=THIS, end=THIS - timedelta(days=1), expect=422)


# 무료 · 유료 · 재계약 · 정지를 오갈 때 지난 매출이 맞는지 (12/08). 금액은 [석 달 전, 두 달 전, 지난달, 이번 달], 10개 × 10,000원 = 100,000
W = 100000


def test_free_then_paid_is_not_billed_back(adm):
    adm.save(price=0, start=back(3))
    assert adm.revenue() == [0, 0, 0, 0] and adm.call("GET", "/api/license-revenue", params=PERIOD).json()["summary"]["mrr"] >= 0
    adm.save(price=10000, start=back(3))
    assert adm.revenue() == [0, 0, 0, W]
    LicenseCharge.close_all_now()
    adm.save(price=10000, start=back(3), ceoname="다른 칸만 수정")
    assert adm.revenue() == [0, 0, 0, W]


def test_zero_seats_then_seats_is_not_billed_back(adm):
    execute("UPDATE user01t SET useyn = 'N' WHERE companyid = %s", (CO,))
    adm.save(seats=0, price=10000, start=back(3))
    adm.save(seats=10, price=10000, start=back(3))
    assert adm.revenue() == [0, 0, 0, W]


def test_free_then_paid_from_a_later_start(adm):
    """무료로 쓰다가 '지난달부터 유료'라고 시작일까지 바꾸면 지난달부터 청구한다."""
    adm.save(price=0, start=back(3))
    adm.save(price=10000, start=back(1))
    assert adm.revenue() == [0, 0, W, W]


def test_first_registration_still_bills_from_past_start(adm):
    adm.save(price=10000, start=back(2))      # 시작일과 요금을 함께 처음 넣으면 시작월부터
    assert adm.revenue() == [0, W, W, W]


@pytest.mark.parametrize("keep_start", [True, False])
def test_paid_then_free_keeps_history(adm, keep_start):
    adm.save(price=10000, start=back(3))
    start = back(3) if keep_start else None
    adm.save(price=0, start=start)
    assert adm.revenue() == [W, W, W, 0]
    adm.save(price=0, start=start, ceoname="또 저장")
    LicenseCharge.close_all_now()
    assert adm.revenue() == [W, W, W, 0]
    assert adm.call("DELETE", f"/api/companies/{CO}").status_code == 409         # 청구 이력이 있으면 삭제도 막힌다
    for again in (THIS, THIS.replace(day=2)):                                    # 이번 달부터 다시 유료 → 지난 매출 유지
        adm.save(price=20000, start=again)
        assert adm.revenue() == [W, W, W, 2 * W]


def test_cleared_start_put_back_does_not_bill_free_months(adm):
    adm.save(price=10000, start=back(3))
    adm.save(price=0)
    execute("DELETE FROM company_license_charge01t WHERE companyid = %s AND charge_month >= %s", (CO, back(2)))   # 두 달 전부터 무료였던 상황
    adm.save(price=10000, start=back(3))
    assert adm.revenue() == [W, 0, 0, W]


def test_cleared_start_then_new_contract_bills_from_new_start(adm):
    adm.save(price=10000, start=back(3))
    adm.save(price=0)
    execute("DELETE FROM company_license_charge01t WHERE companyid = %s AND charge_month >= %s", (CO, back(2)))
    adm.save(price=10000, start=back(1))
    assert adm.revenue() == [W, 0, W, W]
    adm.save(price=10000, start=THIS)                                            # 새 계약 시작일 정정: 예전 계약 매출은 그대로
    assert adm.revenue() == [W, 0, 0, W]


def test_renewal_after_end_keeps_old_revenue(adm):
    last_day = back(2) - timedelta(days=1)
    adm.save(price=10000, start=back(3), end=last_day, status="CLOSED")
    adm.save(price=20000, start=back(1))                                         # 한 달 쉬고 재계약
    assert adm.revenue() == [W, 0, 2 * W, 2 * W]


def test_renewal_in_the_same_month_keeps_old_revenue(adm):
    adm.save(price=10000, start=back(3), end=back(2).replace(day=10), status="CLOSED")
    adm.save(price=20000, start=back(2).replace(day=20))
    assert adm.revenue() == [W, W, 2 * W, 2 * W]                                 # 두 달 전은 이미 확정된 금액 그대로


def test_yearly_renewal_keeps_old_revenue(adm):
    adm.save(price=10000, start=back(3), end=THIS - timedelta(days=1))
    adm.save(price=10000, start=THIS, end=back(-12))
    assert adm.revenue() == [W, W, W, W]


def test_date_correction_removes_only_wrong_months(adm):
    adm.save(price=10000, start=back(3))
    adm.save(price=10000, start=back(1))                                         # 시작일을 잘못 넣어 고침
    assert adm.revenue() == [0, 0, W, W]
    adm.save(price=10000, start=back(2))                                         # 앞으로 당기면 그 달도 청구
    assert adm.revenue() == [0, W, W, W]
    adm.save(price=10000, start=back(2), end=back(1) - timedelta(days=1), status="CLOSED")   # 지난달 전에 끝난 것으로 정정
    assert adm.revenue() == [0, W, 0, 0]


def test_stopped_company_needs_end_date(adm):
    adm.save(price=10000, start=back(1))
    for status in ("CLOSED", "SUSPENDED"):
        for price, start in ((10000, back(1)), (0, None)):
            body = adm.save(price=price, start=start, status=status, expect=422)
            assert "과금 종료일을 입력해 주세요" in str(body)
        adm.save(price=10000, start=back(1), end=TODAY, status=status)
        assert adm.revenue() == [0, 0, W, W]                                     # 끝난 달까지만 청구
        nxt = ok(adm.call("GET", "/api/license-revenue", params={"date_from": back(-1).isoformat(), "date_to": back(-2).isoformat(), "companyid": CO}))
        assert nxt["companies"][0]["amounts"] == [0, 0]                          # 다음 달부터는 없다
    adm.save(price=10000, start=back(1))                                         # 이용중 · 승인대기는 종료일 없이 저장
    adm.save(price=10000, start=back(1), status="PENDING")


# ── 타사재고 ─────────────────────────────────────────────────────────
def test_shared_stock_follows_consent_and_status(adm):
    def visible():
        a = {c["companyid"] for c in ok(adm.call("GET", "/api/shared-stock/summary"))["companies"]}
        b = {c["companyid"] for c in ok(adm.call("GET", "/api/shared-stock/items"))["companies"]}
        assert a == b
        return a & set(ALL)
    assert visible() == set()
    adm.save(stock_open_yn="Y", expect=422)                                      # 동의일 필수
    adm.save(stock_open_yn="Y", stock_open_date=TODAY.isoformat())
    adm.save(code=SITE, stock_open_yn="Y", stock_open_date=TODAY.isoformat())
    assert visible() == {CO}                                                     # 모스코 사업장은 공개로 해도 안 나온다
    adm.save(stock_open_yn="Y", stock_open_date=(TODAY + timedelta(days=1)).isoformat())
    assert visible() == set()                                                    # 동의일이 되기 전에는 안 보인다
    adm.save(stock_open_yn="Y", stock_open_date=TODAY.isoformat(), status="SUSPENDED", end=TODAY)
    assert visible() == set()
    adm.save(stock_open_yn="N")
    assert visible() == set()


# ── 연동비용 ─────────────────────────────────────────────────────────
def test_ai_cost_counts_only_real_calls(adm):
    def order(status, cost, when, error=None):
        execute("""INSERT INTO aiorderanalysis01t (request_id, companyid, companyname, username, useremail, sourcefilename, file_sha256, model,
                                                  status, estimated_cost_usd, error_type, created_at)
                   VALUES (%s, %s, 'x', 'x', %s, 'a.pdf', %s, 'test', %s, %s, %s, %s)""",
                (str(uuid.uuid4()), CO, mail("cust_user"), uuid.uuid4().hex * 2, status, cost, error, when))
    first = datetime(THIS.year, THIS.month, 1, 0, 30, tzinfo=KST)
    order("succeeded", 0.02, first)                                              # 1일 00:30 KST → 이번 달
    order("succeeded", 0.04, first - timedelta(hours=1))                         # 전날 23:30 → 지난달
    order("succeeded", 0, first, "reorder_copy")                                 # [새 주문으로 저장] 복사본: AI 를 안 불렀다
    order("failed_unknown", 0, first, "timeout")
    for status, cost in (("complete", 0.01), ("failed", 0.005)):
        execute("""INSERT INTO aichatusage01t (request_id, companyid, companyname, user_email, usage_day, usage_month, status, model, estimated_cost_usd)
                   VALUES (%s, %s, 'x', %s, %s, %s, %s, 'test', %s)""", (uuid.uuid4().hex, CO, mail("cust_user"), THIS, THIS, status, cost))
    body = ok(adm.call("GET", "/api/ai-cost", params={"date_from": back(1).isoformat(), "date_to": THIS.isoformat(), "companyid": CO}))
    (row,), (user,) = body["companies"], body["users"]
    assert row["costs"] == pytest.approx([0.04, 0.035]) and row["failed"] == [0, 1] and row["chat_calls"] == [0, 1]
    assert row["calls"] == [1, 1] and row["used_month"] == 1 and "ai_used_month" not in adm.listed()   # 12/11 고객사관리 AI 한도 · 사용 칸 없앰
    assert (user["order_calls"], user["calls_now"]) == (2, 2) and user["total_cost"] == pytest.approx(0.075)   # 이번 달 = 주문서 1 + 업무비서 1
    assert body["summary"]["cost_per_call"] == pytest.approx(0.02)


# ── 세금계산서 이용현황 ────────────────────────────────────────────────
def test_tax_usage_status_needs_certificate(adm):
    def status():
        body = ok(adm.call("GET", "/api/tax-invoice-usage", params={"date_from": THIS.isoformat(), "date_to": THIS.isoformat(), "companyid": CO}))
        return (body["companies"][0]["status"] if body["companies"] else None), body["summary"]["ready_count"]
    assert status() == (None, 0)
    execute("UPDATE company01t SET tax_issuerid = 'asc', tax_issuerenv = 'test' WHERE companyid = %s", (CO,))
    assert status() == ("미등록", 0)                                             # [인증서 등록]만 누르고 인증서는 안 올린 상태
    execute("UPDATE company01t SET tax_certexpires = now() + interval '90 days' WHERE companyid = %s", (CO,))
    assert status() == ("준비 완료", 1)


# ── 접근: 모스코 · 모스코 사업장만 ─────────────────────────────────────
PERIOD = {"date_from": THIS.isoformat(), "date_to": THIS.isoformat()}
READS = (("/api/companies", {}), ("/api/license-revenue", PERIOD), ("/api/license-revenue/companies", {"keyword": "A"}),
         ("/api/shared-stock/summary", {}), ("/api/shared-stock/items", {}), ("/api/ai-cost", PERIOD), ("/api/ai-cost/companies", {"keyword": "A"}),
         ("/api/ai-cost/questions", {**PERIOD, "companyid": CO, "email": mail("cust_user")}),
         ("/api/tax-invoice-usage", PERIOD), ("/api/tax-invoice-usage/companies", {"keyword": "A"}))


@pytest.mark.parametrize("who", list(PEOPLE))
def test_access_matrix(adm, who):
    allowed = PEOPLE[who][3]
    for path, params in READS:
        assert adm.call("GET", path, who, params=params).status_code == (200 if allowed else 403), (who, path)
        assert adm.client.get(path, params=params).status_code == 401, path      # 로그인 안 함
    if who == "hq_master":
        return                                                                   # 본사 MASTER 는 메뉴 행 없이 전부 연다
    menus = set(ok(adm.call("GET", "/api/user-menu/mine", who))["menuids"])
    assert (set(OPS) <= menus) if allowed else not (set(OPS) & menus), (who, menus & set(OPS))
    if not allowed:                                                              # 등록 · 수정 · 삭제도 막힘
        body = {"companyid": CO, "companyname": "몰래수정", "company_status": "ACTIVE", "licensed_seats": 999}
        assert adm.call("POST", "/api/companies", who, json={**body, "companyid": "ASC9"}).status_code == 403
        assert adm.call("PUT", f"/api/companies/{CO}", who, json=body).status_code == 403
        assert adm.call("DELETE", f"/api/companies/{CO}", who).status_code == 403
        assert scalar("SELECT companyname FROM company01t WHERE companyid = %s", (CO,)) == "시나리오고객사"


def test_only_headquarters_can_grant_admin_menus(adm):
    def grant(who, company, target):
        response = adm.call("PUT", "/api/user-menu/permissions", who, json={"companyid": company, "useremail": mail(target), "menuids": ["HOME", *OPS]})
        assert response.status_code != 404 and response.status_code != 405 and response.status_code != 422, response.text
        _reset()
        return response.status_code, set(OPS) & {r["menuid"] for r in rows(
            "SELECT menuid FROM usermenupermission01t WHERE companyid = %s AND useremail = %s AND useyn = 'Y'", (company, mail(target)))}
    execute("DELETE FROM usermenupermission01t WHERE useremail = ANY(%s) AND menuid = ANY(%s)", ([mail("cust_user"), mail("site_user_menu")], list(OPS)))
    assert grant("cust_admin", CO, "cust_user")[1] == set()                      # 고객사 관리자는 못 준다
    assert grant("hq_master", CO, "cust_user")[1] == set()                       # 모스코도 고객사 계정에는 못 준다
    assert grant("site_admin_plain", SITE, "site_user_menu")[1] == set()         # 모스코 사업장 관리자도 못 준다
    assert grant("hq_master", SITE, "site_user_menu") == (200, set(OPS))         # 모스코 본사만
