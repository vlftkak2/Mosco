"""집계 결과 캐시(report_cache)가 데이터를 틀리게 보여 주지 않는지.

같은 조건으로 두 번 조회하면 두 번째는 캐시를 쓰지만, 그 회사에서 저장 · 수정 · 삭제가 일어나면
바로 다음 조회는 새 숫자여야 한다 (매출이익 현황 · 매출이익분석 · 거래처원장 목록 · 채권채무 현황 · 홈).
다른 회사의 저장은 이 회사 캐시에 영향을 주지 않아도 되지만, 숫자가 섞이면 안 된다.
"""
from helpers import D, T02_MASTER, create_inbound, create_outbound, ok, outbound_line
from integrity import assert_consistent

import report_cache

C = "T01"
PERIOD = {"date_from": "2026-11-01", "date_to": "2026-11-30"}


def _reports(api):
    profit = ok(api.get("/api/gross-profit-dashboard/summary", params=PERIOD))["total"]
    analysis = ok(api.get("/api/gross-profit/analysis", params=PERIOD))
    balances = ok(api.get("/api/customer-ledger/balances", params=PERIOD))
    dashboard = ok(api.get("/api/customer-balance-dashboard", params={"date_from": "2026-11-01", "as_of": "2026-11-30"}))
    home = ok(api.get("/api/dashboard/overview", params=PERIOD))
    return {
        "profit_sales": D(profit["sales"]),
        "analysis_lines": len(analysis.get("rows") or analysis.get("items") or []),
        "balances": {row.get("ckey") or row.get("customcode"): (D(row.get("recv_close") or 0), D(row.get("pay_close") or 0))
                     for row in balances.get("items") or balances.get("rows") or []},
        "receivable": D(dashboard["summary"]["receivable"]),
        "home_sales": D(home["sales"]["total"]["sales"] or 0),
    }


def test_cache_is_invalidated_by_company_writes(api):
    report_cache.clear()
    receiptno, lots = create_inbound(api, "2026-11-03")
    first = _reports(api)
    again = _reports(api)                       # 같은 조건: 캐시
    assert again == first

    outno = create_outbound(api, "2026-11-04", [outbound_line(lots[0], 1, 100, unitprice="2000")])
    after_sale = _reports(api)                  # 저장 직후: 새 숫자
    assert after_sale["profit_sales"] > first["profit_sales"]
    assert after_sale["home_sales"] > first["home_sales"]
    assert after_sale["receivable"] > first["receivable"]
    assert after_sale["balances"] != first["balances"]
    assert_consistent(C, "after sale with cache")   # 서비스 숫자 = 독립 계산

    ok(api.delete(f"/api/outbound-register/receipts/{outno}"))
    after_delete = _reports(api)                # 삭제 직후: 원래 숫자로
    assert after_delete["profit_sales"] == first["profit_sales"]
    assert after_delete["home_sales"] == first["home_sales"]
    assert after_delete["receivable"] == first["receivable"]
    assert after_delete["balances"] == first["balances"]
    assert_consistent(C, "after delete with cache")

    ok(api.delete(f"/api/inbound-register/receipts/{receiptno}"))


def test_other_company_cache_is_separate(api):
    report_cache.clear()
    mine = _reports(api)
    theirs = ok(api.get("/api/gross-profit-dashboard/summary", T02_MASTER, params=PERIOD))["total"]
    # 다른 회사 조회가 이 회사 캐시를 덮거나 섞지 않는다
    assert _reports(api) == mine
    assert ok(api.get("/api/gross-profit-dashboard/summary", T02_MASTER, params=PERIOD))["total"] == theirs
