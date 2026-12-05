"""12/05 결정 두 가지.

1) 전표번호는 모두 '등록한 날' 기준 (매입등록과 같은 방식). 예전에는 재고가공(PR) · 수금지급(RP)만 전표일 기준이었다.
   기초재고(ST) 번호도 다른 전표처럼 일련번호 5자리.
2) 매출등록에서 공급가를 직접 입력할 수 있다 (매입등록과 같은 규칙: 넣으면 그 값, 비우면 기준량 × 단가, 부가세는 10%).
   저장된 매출의 단가 수정(sales-fields)에서도 공급가를 고칠 수 있고, 단가를 바꾸면 다시 자동 계산된다.
   승인 통제(변경 내용 · 여신)와 매출반품(저장된 공급가를 비율로 나눔)도 직접 입력한 공급가를 쓴다.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

import helpers
from helpers import (D, create_inbound, create_outbound, inbound_line, lots_of, ok, one, outbound_line, outbound_payload, rows,
                     rp_payload, snapshot)
from integrity import assert_consistent
from test_20_stock_flows import process_payload, stand_item
from test_71_control_full import APPROVER, C as C4, REQ, approve, pending, settings, stock_inbound, t04  # noqa: F401

C = "T01"
TODAY = datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y%m%d")
OUT = "/api/outbound-register/receipts"


def _line(outno, lineno=1, company=C):
    return one("""SELECT d.unitprice, d.supplyamt, d.vat, d.unitamt, i.supplyamt AS i_supply, i.vat AS i_vat, i.unitamt AS i_unitamt
                  FROM outbound02t d JOIN iniop01t i ON i.companyid = d.companyid AND i.iniotype = 'OUT' AND i.receiptno = d.receiptno
                   AND i.lineno = d.lineno
                  WHERE d.companyid = %s AND d.receiptno = %s AND d.lineno = %s""", (company, outno, lineno))


def _amounts(row):
    return row["supplyamt"], row["vat"], row["unitamt"]


# ── 1) 전표번호 = 등록한 날 ──────────────────────────────────────────────
def test_process_and_receipt_numbers_use_registration_date(api):
    inno, (src,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", unitprice="1000")])
    assert inno.startswith(f"IN{TODAY}")
    processno = ok(api.post("/api/item-process-register/documents", json=process_payload(src, processdate="2026-11-10")))["processno"]
    assert processno.startswith(f"PR{TODAY}") and len(processno) == len(f"PR{TODAY}") + 5, processno
    rpno = ok(api.put("/api/receipt-payment/documents", json=rp_payload("2026-11-12", "RECEIPT", "C001", "매출처A",
                                                                        [{"cashamt": "1000"}])))["receiptno"]
    assert rpno.startswith(f"RP{TODAY}") and len(rpno) == len(f"RP{TODAY}") + 5, rpno
    # 전표일은 입력한 날짜 그대로
    assert str(one("SELECT processdate FROM process01t WHERE companyid = %s AND processno = %s", (C, processno))["processdate"]) == "2026-11-10"
    assert str(one("SELECT receiptdate FROM receiptpayment01t WHERE companyid = %s AND receiptno = %s", (C, rpno))["receiptdate"]) == "2026-11-12"
    # 같은 날 두 번째 번호는 이어서
    rpno2 = ok(api.put("/api/receipt-payment/documents", json=rp_payload("2026-10-01", "RECEIPT", "C001", "매출처A",
                                                                         [{"cashamt": "500"}])))["receiptno"]
    assert int(rpno2[-5:]) == int(rpno[-5:]) + 1
    ok(api.delete(f"/api/receipt-payment/documents/{rpno2}"))
    ok(api.delete(f"/api/receipt-payment/documents/{rpno}"))
    ok(api.post("/api/item-process-register/documents/delete", json={"processnos": [processno]}))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "registration-date numbers")


def test_opening_stock_number_has_five_digit_sequence(api):
    before = {r["lineno"] for r in rows("SELECT lineno FROM standstock01t WHERE companyid = %s", (C,))}
    ok(api.post("/api/stock-stand/items", json={"standdate": "2026-11-01", "items": [stand_item(qty="2")]}))
    ok(api.post("/api/stock-stand/items", json={"standdate": "2026-11-01", "items": [stand_item(qty="3")]}))
    new = sorted(r["lineno"] for r in rows("SELECT lineno FROM standstock01t WHERE companyid = %s", (C,)) if r["lineno"] not in before)
    numbers = [one("SELECT sourceno FROM currentstock01t WHERE companyid = %s AND sourcetype = 'OPENING' AND sourceline = %s",
                   (C, line))["sourceno"] for line in new]
    for number in numbers:
        assert number.startswith(f"ST{TODAY}") and len(number) == len(f"ST{TODAY}") + 5, number
    assert int(numbers[1][-5:]) == int(numbers[0][-5:]) + 1
    ok(api.delete("/api/stock-stand/items", json={"delete_all": False, "linenos": new}))
    assert_consistent(C, "opening numbers")


# ── 2) 매출 공급가 직접 입력 ─────────────────────────────────────────────
@pytest.fixture
def lot_key(api):
    inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", unitprice="1000")])
    yield key
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "manual supply cleanup")


def test_manual_supply_on_create_update_and_price_edit(api, lot_key):
    # 자동: 333.333kg × 1,350 = 449,999.55 (원 미만) → 직접 450,000 으로
    auto = dict(outbound_line(lot_key, 1, "333.333", unitprice="1350"))
    manual = {**auto, "supplyamt": "450000"}
    outno = create_outbound(api, "2026-11-05", [manual])
    assert _amounts(_line(outno)) == (D("450000.00"), D("45000.00"), D("495000.00"))
    assert (_line(outno)["i_supply"], _line(outno)["i_vat"]) == (D("450000.00"), D("45000.00")), "수불장도 같은 금액"
    assert_consistent(C, "manual supply create")

    # 빈 값 · 0 = 자동 계산 (매입등록과 같은 규칙)
    out_auto = create_outbound(api, "2026-11-05", [{**auto, "supplyamt": ""}])
    assert _line(out_auto)["supplyamt"] == D("449999.55")
    ok(api.delete(f"{OUT}/{out_auto}"))

    # 전체 저장(수정)에서도 직접 입력한 공급가가 유지된다 (화면은 저장된 공급가를 다시 보낸다)
    ok(api.put(OUT, json=outbound_payload("2026-11-05", [manual], receiptno=outno, is_new=False)))
    assert _line(outno)["supplyamt"] == D("450000.00")
    # 수정에서 공급가를 빼고 보내면 자동 계산
    ok(api.put(OUT, json=outbound_payload("2026-11-05", [auto], receiptno=outno, is_new=False)))
    assert _line(outno)["supplyamt"] == D("449999.55")

    # 저장된 매출: 공급가만 고치기
    ok(api.patch(f"{OUT}/{outno}/sales-fields", json={"prices": [{"lineno": 1, "unitprice": "1350", "supplyamt": "450000"}]}))
    row = _line(outno)
    assert (row["unitprice"], *_amounts(row)) == (D("1350"), D("450000.00"), D("45000.00"), D("495000.00"))
    assert (row["i_supply"], row["i_unitamt"]) == (D("450000.00"), D("495000.00"))
    assert_consistent(C, "manual supply sales-fields")
    # 단가만 바꾸면 다시 자동 계산
    ok(api.patch(f"{OUT}/{outno}/sales-fields", json={"prices": [{"lineno": 1, "unitprice": "1400"}]}))
    assert _line(outno)["supplyamt"] == D("466666.20")   # 333.333 × 1,400
    # 같은 값이면 바뀌는 줄 없음
    assert ok(api.patch(f"{OUT}/{outno}/sales-fields", json={"prices": [{"lineno": 1, "unitprice": "1400"}]}))["price_count"] == 0
    # 음수는 받지 않는다
    assert api.patch(f"{OUT}/{outno}/sales-fields", json={"prices": [{"lineno": 1, "unitprice": "1400", "supplyamt": "-1"}]}).status_code == 422
    ok(api.delete(f"{OUT}/{outno}"))


def test_manual_supply_flows_to_return_and_blocks_after_return(api, lot_key):
    outno = create_outbound(api, "2026-11-05", [{**outbound_line(lot_key, 4, 400, unitprice="1000"), "supplyamt": "500000"}])
    # 반품 2/4 → 저장된 공급가(직접 입력)를 비율로: 250,000
    retno = ok(api.post("/api/outbound-return/receipts", json={
        "receptdate": "2026-11-12", "orgreceiptno": outno, "description": "", "manager": "",
        "items": [{"orglineno": 1, "qty": "2", "weight": "200"}]}))["receiptno"]
    ret = one("SELECT supplyamt, vat FROM outboundreturn02t WHERE companyid = %s AND receiptno = %s", (C, retno))
    assert (ret["supplyamt"], ret["vat"]) == (D("250000.00"), D("25000.00"))
    assert_consistent(C, "return of manual supply")
    # 반품이 붙은 매출은 공급가도 고칠 수 없다 (단가와 같은 규칙)
    before = snapshot(C)
    assert api.patch(f"{OUT}/{outno}/sales-fields", json={"prices": [{"lineno": 1, "unitprice": "1000", "supplyamt": "510000"}]}).status_code in (400, 409)
    assert snapshot(C) == before
    ok(api.delete(f"/api/outbound-return/receipts/{retno}"))
    ok(api.delete(f"{OUT}/{outno}"))


def test_manual_supply_through_approval(api):
    """승인 통제: 요청 금액 · 변경 내용이 직접 입력한 공급가를 쓰고, 승인하면 그 값으로 저장된다."""
    settings(api)
    try:
        inno, key = stock_inbound(api)
        rq = pending(ok(api.post(OUT, REQ, json=outbound_payload("2026-11-05", [
            {**outbound_line(key, 2, 200, unitprice="1000"), "supplyamt": "260000"}]))))
        assert one("SELECT amount FROM approval_request01t WHERE companyid = %s AND requestno = %s", (C4, rq))["amount"] == D("260000")
        outno = approve(api, rq)
        assert _amounts(_line(outno, company=C4)) == (D("260000.00"), D("26000.00"), D("286000.00"))
        # 저장된 매출의 공급가 수정 요청 → 변경 내용에 '공급가'
        rq = pending(ok(api.patch(f"{OUT}/{outno}/sales-fields", REQ, json={"prices": [{"lineno": 1, "unitprice": "1000", "supplyamt": "255000"}]})))
        labels = [c.get("label") or c.get("field") for c in ok(api.get(f"/api/control/requests/{rq}", APPROVER)).get("changes") or []]
        assert any("공급가" in str(label) for label in labels), labels
        approve(api, rq)
        assert _line(outno, company=C4)["supplyamt"] == D("255000.00")
        assert_consistent(C4, "manual supply approval")
        ok(api.delete(f"{OUT}/{outno}", APPROVER))
        ok(api.delete(f"/api/inbound-register/receipts/{inno}", APPROVER))
    finally:
        settings(api, policies=[], lines={})
