"""저장된 매출전표의 기타비용 수정 (화면: 저장된 전표도 잠기지 않았으면 기타비용 탭에서 고친 뒤 [저장]).

화면은 기타비용이 바뀌면 전표 전체를 다시 저장한다 (PUT, 재고 추가와 같은 경로).
→ 재고 · 원가 · 수불장은 그대로, 기타비용 · 거래처원장(운송사 미지급 · 매출처 미수)만 바뀌어야 한다.
"""
from decimal import Decimal as D

from helpers import T01_MASTER, create_inbound, create_outbound, inbound_line, ok, outbound_line, outbound_payload, rows
from integrity import assert_consistent

C = "T01"


def _stock_and_ledger(outno):
    stock = rows("SELECT qty, weight, costamt FROM currentstock01t WHERE companyid = %s ORDER BY sourceno, sourceline", (C,))
    iniop = rows("""SELECT qty, weight, costamt, supplyamt FROM iniop01t
                    WHERE companyid = %s AND receiptno = %s ORDER BY lineno""", (C, outno))
    return stock, iniop


def test_saved_outbound_expense_edit_keeps_stock_and_updates_expenses(api):
    inno, (key,) = create_inbound(api, "2026-11-03", lines=[inbound_line(qty="10", weight="1000", unitprice="800")])
    line = outbound_line(key, 2, 200, unitprice="1200")
    outno = create_outbound(api, "2026-11-08", [line], expenses=[
        {"costcode": "49", "costname": "운반비", "supplyamt": "20000", "vat": "2000", "customcode": "X001", "customname": "운송사A", "purchaseyn": "Y"},
    ])
    before_stock, before_iniop = _stock_and_ledger(outno)

    # 기타비용만 바꿔서 다시 저장 (금액 변경 + 매출처 부담 행 추가)
    ok(api.put("/api/outbound-register/receipts", T01_MASTER, json=outbound_payload("2026-11-08", [line], receiptno=outno, is_new=False, expenses=[
        {"costcode": "49", "costname": "운반비", "supplyamt": "30000", "vat": "3000", "customcode": "X001", "customname": "운송사A", "purchaseyn": "Y"},
        {"costcode": "49", "costname": "운반비", "supplyamt": "5000", "vat": "500", "customcode": "", "customname": "", "purchaseyn": "N"},
    ])))

    exp = rows("SELECT customcode, purchaseyn, supplyamt FROM outbound03t WHERE companyid = %s AND receiptno = %s ORDER BY lineno", (C, outno))
    assert [(e["customcode"], e["purchaseyn"], D(e["supplyamt"])) for e in exp] == [("X001", "Y", D("30000")), ("C001", "N", D("5000"))], exp   # N = 매출처로 저장 (화면과 같음)
    after_stock, after_iniop = _stock_and_ledger(outno)
    assert after_stock == before_stock, "기타비용만 바꿨는데 재고가 바뀌었다"
    assert after_iniop == before_iniop, "기타비용만 바꿨는데 수불장(원가 · 금액)이 바뀌었다"
    assert_consistent(C, "saved outbound expense edit")   # 원장(운송사 미지급 33,000 · 매출처 +5,500) 독립 계산과 일치

    ok(api.delete(f"/api/outbound-register/receipts/{outno}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "saved outbound expense edit cleaned")


def test_saved_outbound_price_edit_flows_to_ledger_profit_and_iniop(api):
    """판매단가 수정(sales-fields) → 매출상세 · 수불장 금액 · 원장 · 매출이익이 함께 바뀌고 재고 · 원가는 그대로."""
    inno, (key,) = create_inbound(api, "2026-11-03", lines=[inbound_line(qty="10", weight="1000", unitprice="800")])
    outno = create_outbound(api, "2026-11-08", [outbound_line(key, 2, 200, unitprice="1200")])
    before_stock = rows("SELECT qty, weight, costamt FROM currentstock01t WHERE companyid = %s ORDER BY sourceno, sourceline", (C,))
    before_cost = rows("SELECT costamt FROM iniop01t WHERE companyid = %s AND receiptno = %s", (C, outno))

    ok(api.patch(f"/api/outbound-register/receipts/{outno}/sales-fields", T01_MASTER,
                 json={"prices": [{"lineno": 1, "unitprice": "1500"}]}))

    line = rows("SELECT unitprice, supplyamt, vat FROM outbound02t WHERE companyid = %s AND receiptno = %s", (C, outno))[0]
    iniop = rows("SELECT supplyamt, costamt FROM iniop01t WHERE companyid = %s AND receiptno = %s", (C, outno))[0]
    assert D(line["unitprice"]) == D("1500") and D(line["supplyamt"]) == D(iniop["supplyamt"]), (line, iniop)
    assert D(line["supplyamt"]) != D("240000"), "단가를 바꿨는데 공급가가 그대로다"   # 200kg × 1,200 → 1,500
    assert rows("SELECT qty, weight, costamt FROM currentstock01t WHERE companyid = %s ORDER BY sourceno, sourceline", (C,)) == before_stock
    assert [r["costamt"] for r in before_cost] == [iniop["costamt"]], "단가 수정으로 원가가 바뀌면 안 된다"
    assert_consistent(C, "saved outbound price edit")   # 원장 · 매출이익을 서비스와 다른 SQL 로 다시 계산해 비교

    ok(api.delete(f"/api/outbound-register/receipts/{outno}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "saved outbound price edit cleaned")
