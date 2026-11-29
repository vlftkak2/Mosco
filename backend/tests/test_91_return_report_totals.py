"""반품이 들어간 뒤 현황표끼리 숫자가 맞는지 (company T01).

채권채무 현황(거래처별 잔액 · 원장) = 채권채무요약(카드 · 구성 · 월말 추이 · 경과기간) = 홈 화면 카드,
매출이익 현황 = 매출이익 분석(현황판) = 홈 매출 · 이익 카드, 매입 카드 = 매입 − 매입반품.
공급가 기준 · 합계(부가세 포함) 기준 둘 다, 그리고 반품 삭제 뒤 캐시가 남지 않는지도 본다.
"""
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from helpers import D, create_inbound, create_outbound, inbound_line, ok, outbound_line, rp_payload, scalar
from integrity import assert_consistent
from integrity_rules import expected_ledger
from test_90_returns import EXPENSE, pr, sr

C = "T01"
P = {"date_from": "2026-11-01", "date_to": "2026-11-30"}
TODAY = datetime.now(ZoneInfo("Asia/Seoul")).date().isoformat()


def n(value) -> Decimal:
    return D(str(value if value is not None else 0))


def balances(api, with_vat):
    return ok(api.get("/api/customer-ledger/balances", params={**P, "with_vat": with_vat}))


def summary_board(api, with_vat, ckey=None, as_of="2026-11-30", date_from="2026-11-01"):
    params = {"as_of": as_of, "with_vat": with_vat}
    if date_from:
        params["date_from"] = date_from
    if ckey:
        params["ckey"] = ckey
    return ok(api.get("/api/customer-balance-dashboard", params=params))


def ledger(api, ckey, with_vat):
    return ok(api.get("/api/customer-ledger/ledger", params={**P, "ckey": ckey, "with_vat": with_vat}))


def check_balance_reports(api, with_vat):
    """채권채무 현황 ↔ 채권채무요약 ↔ 거래처원장: 같은 숫자."""
    totals = balances(api, with_vat)["totals"]
    board = summary_board(api, with_vat)
    s, b = board["summary"], board["breakdown"]
    assert n(s["receivable"]) == n(totals["recv_close"]) and n(s["payable"]) == n(totals["pay_close"])
    assert n(s["open_receivable"]) == n(totals["recv_open"]) and n(s["open_payable"]) == n(totals["pay_open"])
    for key in ("sales", "receipt", "purchase", "payment"):
        assert n(s[f"period_{key}"]) == n(totals[key]), key
    # 카드 마우스 올림(구성) 합 = 카드 숫자 (반품은 빼는 칸)
    assert n(b["sales_goods"]) + n(b["sales_plus"]) - n(b["sales_return"]) == n(s["period_sales"])
    assert (n(b["purchase_goods"]) + n(b["purchase_exp"]) + n(b["purchase_exp_other"]) + n(b["purchase_cost"])
            + n(b["purchase_process"]) - n(b["purchase_return"])) == n(s["period_purchase"])
    # 월말 잔액 추이 마지막 달 = 카드 잔액
    assert n(board["trend"][-1]["recv_balance"]) == n(s["receivable"])
    assert n(board["trend"][-1]["pay_balance"]) == n(s["payable"])
    # 거래처 하나만: 원장 기말 = 요약 카드, 경과기간 합 = 남은 미수 (매출반품은 미수에서 먼저 지운다)
    for code in ("C001", "V001"):
        one = summary_board(api, with_vat, ckey=code)["summary"]
        closing = ledger(api, code, with_vat)["closing"]
        assert n(one["receivable"]) == n(closing["recv"]) and n(one["payable"]) == n(closing["pay"]), code
    c001 = summary_board(api, with_vat, ckey="C001")
    assert sum(n(row["amount"]) for row in c001["aging"]) == max(n(c001["summary"]["receivable"]), D(0))
    return totals, board


def test_reports_agree_after_returns(api):
    before = {vat: balances(api, vat)["totals"] for vat in (False, True)}
    gp_before = ok(api.get("/api/gross-profit/analysis", params=P))["total"]
    home_before = ok(api.get("/api/dashboard/overview", params=P))

    inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", unitprice="1000")],
                                  expenses=[EXPENSE])
    inno2, _ = create_inbound(api, "2026-11-03", lines=[inbound_line(qty="5", weight="500", unitprice="1200")], expenses=[EXPENSE])
    sale = create_outbound(api, "2026-11-05", [outbound_line(key, 6, 600, unitprice="1500")])
    rno = ok(api.put("/api/receipt-payment/documents", json=rp_payload("2026-11-08", "RECEIPT", "C001", "매출처A",
                                                                        [{"cashamt": "500000"}])))["receiptno"]
    back = sr(api, sale, [(1, 2, 200)])["receiptno"]
    ret = pr(api, inno2, [(1, 2, 200)])["receiptno"]

    # 1) 기간 증감: 매출 900,000 − 반품 300,000 · 매입 1,000,000 + 50,000 + 600,000 + 50,000 − 반품 240,000
    expected = {False: {"sales": D(600000), "receipt": D(500000), "purchase": D(1460000)},
                True: {"sales": D(660000), "receipt": D(500000), "purchase": D(1606000)}}
    for vat in (False, True):
        totals, _board = check_balance_reports(api, vat)
        for field, amount in expected[vat].items():
            assert n(totals[field]) - n(before[vat][field]) == amount, (vat, field)

    # 2) 독립 계산(integrity_rules) = 원장 기말 (공급가 기준, 원장 시작일 없음 전제)
    if not ok(api.get("/api/customer-ledger/settings")).get("ledgerstartdate"):
        independent = expected_ledger(C)
        assert n(ledger(api, "C001", False)["closing"]["recv"]) == independent["C001"][0]
        assert n(ledger(api, "V001", False)["closing"]["pay"]) == independent["V001"][1]

    # 3) 매출이익: 현황 = 현황판 = 홈 (반품 줄 포함)
    gp = ok(api.get("/api/gross-profit/analysis", params=P))["total"]
    assert n(gp["sales_amt"]) - n(gp_before["sales_amt"]) == D(600000)
    board = ok(api.get("/api/gross-profit-dashboard/summary", params=P))["total"]
    assert round(float(board["sales"]), 2) == round(float(gp["sales_amt"]) + float(gp["sales_plus"]), 2)
    assert round(float(board["profit"]), 2) == round(float(gp["profit_amt"]), 2)
    home = ok(api.get("/api/dashboard/overview", params=P))
    assert round(float(home["sales"]["total"]["sales"]), 2) == round(float(board["sales"]), 2)
    assert round(float(home["profit"]["total"]["profit"]), 2) == round(float(board["profit"]), 2)

    # 4) 홈 매입 카드 = 매입 공급가 − 매입반품 공급가 (DB 직접 합계와 같음), 반품액은 따로
    raw = scalar("""SELECT COALESCE(SUM(d.supplyamt), 0) FROM inbound01t h JOIN inbound02t d USING (companyid, receiptno)
                    WHERE h.companyid = %s AND h.receptdate BETWEEN '2026-11-01' AND '2026-11-30'""", (C,))
    returned = scalar("""SELECT COALESCE(SUM(d.supplyamt), 0) FROM inboundreturn01t h JOIN inboundreturn02t d USING (companyid, receiptno)
                         WHERE h.companyid = %s AND h.receptdate BETWEEN '2026-11-01' AND '2026-11-30'""", (C,))
    purchase = home["purchase"]["total"]
    assert n(purchase["amount"]) == n(raw) - n(returned) and n(purchase["return"]["amount"]) == n(returned)
    assert n(purchase["amount"]) - n(home_before["purchase"]["total"]["amount"]) == D(1000000 + 600000 - 240000)
    trend_month = next(row for row in home["purchase"]["trend"] if row["month"] == "2026-11")
    assert n(trend_month["amount"]) == n(purchase["amount"])
    # 홈 미수금 카드 = 채권채무요약(오늘 기준)
    today_board = summary_board(api, False, as_of=TODAY, date_from=None)
    assert n(home["balance"]["receivable"]) == n(today_board["summary"]["receivable"])

    # 5) 반품 삭제 → 바로 다음 조회에 반영 (캐시가 옛 숫자를 주지 않음)
    recv_with_return = n(summary_board(api, False, ckey="C001")["summary"]["receivable"])
    ok(api.delete(f"/api/outbound-return/receipts/{back}"))
    assert n(summary_board(api, False, ckey="C001")["summary"]["receivable"]) == recv_with_return + D(300000)
    gp_after = ok(api.get("/api/gross-profit/analysis", params=P))["total"]
    assert n(gp_after["sales_amt"]) - n(gp["sales_amt"]) == D(300000)
    check_balance_reports(api, False)

    ok(api.delete(f"/api/inbound-return/receipts/{ret}"))
    ok(api.delete(f"/api/receipt-payment/documents/{rno}"))
    ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno2}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    for vat in (False, True):
        assert balances(api, vat)["totals"] == before[vat]
    assert_consistent(C, "report totals cleanup")
