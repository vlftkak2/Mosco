"""L9 (12/05 결정): 홈 대시보드도 메뉴 권한이 있는 항목만 보여 준다.

  매출 · 최근 매출   : 매출현황 · 매출등록 · 매출이익 메뉴 중 하나
  매입 · 최근 매입   : 매입현황 · 매입등록 메뉴 중 하나
  현재고 · 장기재고  : 현재고현황 메뉴
  매출이익 · 미수금  : 예전과 같음 (매출이익 · 채권채무 메뉴)
권한 없는 항목은 응답에서 빠지고, 권한 있는 사람이 보는 숫자는 예전과 같다.
결과 캐시는 권한별로 따로라 섞이지 않는다.
"""
from datetime import date

import report_cache
from helpers import create_inbound, create_outbound, inbound_line, ok, outbound_line
from integrity import assert_consistent
from services.dashboard import HomeOverview as home

C = "T01"
FROM, TO, TODAY = date(2026, 11, 1), date(2026, 11, 30), date(2026, 11, 30)
SECTIONS = ("sales", "purchase", "stock", "profit", "balance", "recent_inbound", "recent_outbound")


def _user(menus, authority="USER", companyid=C):
    return {"companyid": companyid, "authority": authority, "menuids": frozenset(menus), "email": "home@test.local"}


def _view(menus, **kw):
    return home.overview(_user(menus, **kw), FROM, TO, TODAY, False)


def _shown(result):
    return {key for key in SECTIONS if key in result}


def test_sections_follow_menu_permissions(api):
    inno, (key,) = create_inbound(api, "2026-11-03", lines=[inbound_line(qty="10", weight="1000", unitprice="1000")])
    outno = create_outbound(api, "2026-11-05", [outbound_line(key, 2, 200, unitprice="1300")])
    try:
        report_cache.clear()
        everything = {"OUTBOUND_SEARCH", "INBOUND_SEARCH", "STOCK_CURRENT", "GROSS_PROFIT", "CUSTOMER_LEDGER"}
        full = _view(everything)
        assert _shown(full) == set(SECTIONS)
        assert full["permissions"] == {"profit": True, "balance": True, "sales": True, "purchase": True, "stock": True}
        assert full["sales"]["total"]["sales"] > 0 and full["purchase"]["total"]["amount"] > 0 and full["stock"]["lots"] > 0
        assert any(row["receiptno"] == outno for row in full["recent_outbound"])
        assert any(row["receiptno"] == inno for row in full["recent_inbound"])

        # 홈만: 매출 · 매입 · 재고 · 이익 · 미수 모두 없음 (예전에는 매출 · 매입 · 재고 · 최근 전표가 보였다)
        bare = _view(set())
        assert _shown(bare) == set()
        assert bare["permissions"] == {"profit": False, "balance": False, "sales": False, "purchase": False, "stock": False}
        assert set(bare) == {"period", "permissions"}

        # 하나씩
        assert _shown(_view({"OUTBOUND_SEARCH"})) == {"sales", "recent_outbound"}
        assert _shown(_view({"OUTBOUND_REGISTER"})) == {"sales", "recent_outbound"}
        assert _shown(_view({"INBOUND_SEARCH"})) == {"purchase", "recent_inbound"}
        assert _shown(_view({"INBOUND_REGISTER"})) == {"purchase", "recent_inbound"}
        assert _shown(_view({"STOCK_CURRENT"})) == {"stock"}
        # 매출이익 화면에도 매출이 나오므로 매출이익 메뉴면 매출도 보인다 (최근 매출 전표 포함)
        assert _shown(_view({"GROSS_PROFIT_DASHBOARD"})) == {"sales", "recent_outbound", "profit"}
        assert _shown(_view({"CUSTOMER_BALANCE_DASHBOARD"})) == {"balance"}
        # 비슷한 이름이어도 다른 메뉴는 열지 않는다
        assert _shown(_view({"INBOUND_RETURN", "OUTBOUND_RETURN", "STOCK_HISTORY", "STOCK_INITIAL", "SHARED_STOCK"})) == set()

        # 보이는 항목의 숫자는 전부 권한일 때와 같다
        only_sales = _view({"OUTBOUND_SEARCH"})
        assert only_sales["sales"] == full["sales"] and only_sales["recent_outbound"] == full["recent_outbound"]
        only_stock = _view({"STOCK_CURRENT"})
        assert only_stock["stock"] == full["stock"]

        # 모스코 MASTER 는 전부 (메뉴 목록이 비어 있어도)
        master = home.overview(_user(set(), authority="MASTER", companyid="001"), FROM, TO, TODAY, True)
        assert _shown(master) == set(SECTIONS)

        # 캐시: 권한이 넓은 사람이 먼저 봐도 좁은 사람에게 섞여 나오지 않는다 (같은 조건으로 번갈아 조회)
        for _ in range(2):
            assert _shown(_view(everything)) == set(SECTIONS)
            assert _shown(_view(set())) == set()
    finally:
        ok(api.delete(f"/api/outbound-register/receipts/{outno}"))
        ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
        assert_consistent(C, "home dashboard permissions")


def test_route_uses_login_menus(api):
    """실제 API: 로그인한 계정의 메뉴 권한으로 판단한다 (화면이 숨기는 것만이 아니라 응답 자체에 없다)."""
    data = ok(api.get("/api/dashboard/overview", params={"date_from": "2026-11-01", "date_to": "2026-11-30"}))
    shown = {key for key in SECTIONS if key in data}
    flags = data["permissions"]
    assert ("sales" in shown) == flags["sales"] and ("recent_outbound" in shown) == flags["sales"]
    assert ("purchase" in shown) == flags["purchase"] and ("recent_inbound" in shown) == flags["purchase"]
    assert ("stock" in shown) == flags["stock"]
    assert ("profit" in shown) == flags["profit"] and ("balance" in shown) == flags["balance"]
