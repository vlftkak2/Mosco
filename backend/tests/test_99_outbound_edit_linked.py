"""매출 수정: 원래 쓰던 재고라도 늘려 쓰는 만큼은 '주문 · 계획 연결' 검사를 받는다 (12/12 AI 주문 점검 2번).

예전에는 수정 중인 전표에 원래 있던 재고면 양과 관계없이 연결 검사를 건너뛰어,
1매 쓰던 원판을 주문에 연결한 뒤 매출을 고쳐 10매로 늘리면 연결된 재고가 출고됐다.
원래 쓰던 양 안에서 고치는 것(단가 · 줄이기 · 그대로)은 지금처럼 된다 (승인 예약 검사와 같은 기준).
"""
from helpers import lot, ok, outbound_line, outbound_payload
from integrity import assert_consistent
from test_99_plan_link_weight_productno import C, OPT, ORD, _analyze, _confirm, _drop_order, _link, _order, _sheets

OUT = "/api/outbound-register/receipts"


def _sale(api, key, qty, receiptno=None, unitprice="1500"):
    body = outbound_payload("2026-11-21", [outbound_line(key, qty, 280 * qty, unitprice=unitprice)],
                            receiptno=receiptno or "", is_new=receiptno is None)
    return (api.post if receiptno is None else api.put)(OUT, json=body)


def test_edit_cannot_take_more_of_lot_linked_to_order(api):
    inno, (sheets,) = _sheets(api, 10)
    outno = ok(_sale(api, sheets, 1))["receiptno"]
    b = _order(api, name="테스트시트", width="600", length="1200", qty="2", weight="30", send=False)
    ok(_link(api, b, sheets))

    ok(_sale(api, sheets, 1, outno, unitprice="1600"))                     # 원래 양 그대로 · 단가만 → 된다
    more = _sale(api, sheets, 5, outno)                                       # 1매 → 5매 (늘린 4매는 연결된 재고에서)
    assert more.status_code == 400 and "주문에 연결된 재고" in more.text and b in more.text, more.text
    assert lot(C, sheets)["qty"] == 9, "거절되면 재고는 그대로"
    ok(_link(api, b))                                                         # 연결을 풀면 늘릴 수 있다
    ok(_sale(api, sheets, 5, outno))
    assert lot(C, sheets)["qty"] == 5
    ok(_link(api, b, sheets))
    ok(_sale(api, sheets, 3, outno))                                          # 줄이는 것은 연결돼 있어도 된다
    assert lot(C, sheets)["qty"] == 7
    assert_consistent(C)
    ok(_link(api, b))
    ok(api.call("DELETE", f"{ORD}/{b}"))
    ok(api.delete(f"{OUT}/{outno}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


def test_edit_cannot_take_more_of_lot_held_by_confirmed_plan(api):
    inno, (sheets,) = _sheets(api, 12)
    outno = ok(_sale(api, sheets, 1))["receiptno"]
    a = _order(api, name="테스트시트", width="600", length="1200", qty="30", weight="205")   # 원판 약 8매 → 남은 11매 안
    planned = _confirm(api, a, _analyze(api, a))
    assert planned.status_code == 200, planned.text
    planno = planned.json()["planno"]

    ok(_sale(api, sheets, 1, outno, unitprice="1700"))
    more = _sale(api, sheets, 3, outno)
    assert more.status_code == 400 and "가공계획이 확정된 재고" in more.text and planno in more.text, more.text
    assert lot(C, sheets)["qty"] == 11
    assert_consistent(C)
    ok(api.post(f"{OPT}/plans/{planno}/cancel", json={}))
    _drop_order(api, a)
    ok(api.delete(f"{OUT}/{outno}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


def test_inbound_of_lot_held_by_plan_cannot_be_deleted(api):
    """매입은 저장 후 수정할 수 없고 삭제만 된다 → 확정 계획이 잡은 원자재의 매입은 지울 수 없다."""
    inno, (sheets,) = _sheets(api, 12)
    a = _order(api, name="테스트시트", width="600", length="1200", qty="30", weight="205")
    planned = _confirm(api, a, _analyze(api, a))
    assert planned.status_code == 200, planned.text
    planno = planned.json()["planno"]
    gone = api.delete(f"/api/inbound-register/receipts/{inno}")
    assert gone.status_code in (400, 409) and "가공계획이 확정된 재고" in gone.text and planno in gone.text, gone.text
    assert lot(C, sheets)["qty"] == 12
    ok(api.post(f"{OPT}/plans/{planno}/cancel", json={}))
    _drop_order(api, a)
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
