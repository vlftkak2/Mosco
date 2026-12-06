"""기타비용 거래처 규칙: 화면에서 막는 것을 서버도 똑같이 막는다 (12/06). 금액 반영 방식은 그대로.

  매입 기타비용  거래처 비움            → 저장하지 않음 ("기타비용 N행의 거래처를 입력해 주세요.")
  매출 기타비용  비용여부 '아니오'       → 거래처는 매출처로 저장 (화면이 거래처 칸을 잠그고 매출처를 보내는 것과 같음)
                                          다른 거래처를 보내도 매출처로 저장, 미수 · 미지급 금액은 예전과 같다
"""
from datetime import date

from helpers import (D, T01_MASTER, create_inbound, inbound_line, inbound_payload, ok, outbound_line,
                     outbound_payload, rows, snapshot)
from integrity import assert_consistent

C = "T01"


def _balances():
    from services.receiptpayment import CustomerLedger as ledger
    items = ledger.list_balances(C, date(2000, 1, 1), date(2099, 12, 31))["items"]
    return {r["customcode"]: (D(r["recv_close"]), D(r["pay_close"])) for r in items}


def test_inbound_expense_without_customer_is_blocked(api):
    before = snapshot(C)
    for expense in ({"costcode": "49", "costname": "운반비", "supplyamt": "3000", "vat": "300"},
                    {"costcode": "49", "costname": "운반비", "supplyamt": "3000", "vat": "300", "customcode": "", "customname": ""}):
        response = api.put("/api/inbound-register/receipts", T01_MASTER, json=inbound_payload(
            "2026-11-04", lines=[inbound_line(qty="1", weight="100")],
            expenses=[{"costcode": "49", "costname": "운반비", "supplyamt": "1000", "vat": "100", "customcode": "X001"}, expense]))
        assert response.status_code == 400, response.text
        assert response.json()["detail"] == "기타비용 2행의 거래처를 입력해 주세요."
        assert snapshot(C) == before, "막힌 저장이 데이터를 남겼다"


def test_outbound_cost_no_is_saved_as_sales_customer(api):
    inno, (key,) = create_inbound(api, "2026-11-03", lines=[inbound_line(qty="10", weight="1000", unitprice="800")])
    base = _balances()
    line = outbound_line(key, 1, 100, unitprice="1200")
    # '아니오'인데 다른 거래처(운송사A)를 보냄 → 화면과 같이 매출처(C001)로 저장, 금액은 매출처 미수
    response = api.post("/api/outbound-register/receipts", T01_MASTER, json=outbound_payload("2026-11-08", [line], expenses=[
        {"costcode": "49", "costname": "운반비", "supplyamt": "7000", "vat": "700", "customcode": "X001", "customname": "운송사A", "purchaseyn": "N"},
        {"costcode": "49", "costname": "운반비", "supplyamt": "2000", "vat": "200", "customcode": "X001", "customname": "운송사A", "purchaseyn": "Y"},
    ]))
    outno = ok(response)["receiptno"]
    exp = rows("SELECT customcode, customname, purchaseyn FROM outbound03t WHERE companyid = %s AND receiptno = %s ORDER BY lineno", (C, outno))
    sales_name = rows("SELECT customname FROM outbound01t WHERE companyid = %s AND receiptno = %s", (C, outno))[0]["customname"]
    assert [(e["customcode"], e["customname"], e["purchaseyn"]) for e in exp] == [("C001", sales_name, "N"), ("X001", "운송사A", "Y")], exp
    after = _balances()
    assert after["C001"][0] - base.get("C001", (D(0), D(0)))[0] == D("127000")   # 상품 120,000 + 매출처 부담 7,000
    assert after["X001"][1] - base.get("X001", (D(0), D(0)))[1] == D("2000")     # 운송사A 는 '예' 2,000 만
    assert_consistent(C, "outbound cost N saved as sales customer")

    # 수정 저장도 같은 규칙
    ok(api.put("/api/outbound-register/receipts", T01_MASTER, json=outbound_payload("2026-11-08", [line], receiptno=outno, is_new=False, expenses=[
        {"costcode": "49", "costname": "운반비", "supplyamt": "8000", "vat": "800", "customcode": "X001", "customname": "운송사A", "purchaseyn": "N"},
    ])))
    exp = rows("SELECT customcode, purchaseyn FROM outbound03t WHERE companyid = %s AND receiptno = %s ORDER BY lineno", (C, outno))
    assert [(e["customcode"], e["purchaseyn"]) for e in exp] == [("C001", "N")], exp
    assert_consistent(C, "outbound cost N edit")

    ok(api.delete(f"/api/outbound-register/receipts/{outno}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "outbound cost N deleted")
