"""사용중지 거래처도 수금 · 지급은 된다 (2026-12-05, 전체 재검증 B7 A안).

거래를 끊고(사용중지) 남은 미수 · 미지급을 나중에 받거나 줄 때 '잠깐 사용으로 되돌리기' 없이 바로 등록한다.
매입 · 매출 새 전표는 예전처럼 막힌다.
"""
import json

from helpers import (D, T01_MASTER, T03_APPROVER, T03_USER, create_inbound, execute, inbound_line, inbound_payload, ok, one,
                     outbound_line, outbound_payload, rp_payload)
from integrity import assert_consistent, expected_ledger
from test_30_receipt_payment import RP, cash

OUT = "/api/outbound-register/receipts"
IN = "/api/inbound-register/receipts"


def _use(companyid, code, flag):
    execute("UPDATE customer01t SET useyn = %s WHERE companyid = %s AND customercode = %s", (flag, companyid, code))


def test_inactive_customer_receipt_and_payment(api):
    C = "T01"
    inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000")])   # 재고 (V001 사용 중일 때)
    base_c002, base_v001 = expected_ledger(C)["C002"], expected_ledger(C)["V001"]
    _use(C, "C002", "N")
    _use(C, "V001", "N")
    docs = []
    try:
        # ① 남은 미수(기초 10만)를 사용중지 매출처에서 수금 → 바로 저장, 원장 반영
        body = ok(api.put(RP, T01_MASTER, json=rp_payload("2026-11-10", "RECEIPT", "C002", "옛 이름", [cash(100000)])))
        docs.append(body["receiptno"])
        row = one("SELECT customcode, customname FROM receiptpayment01t WHERE companyid = %s AND receiptno = %s", (C, body["receiptno"]))
        assert (row["customcode"], row["customname"]) == ("C002", "매출처B")   # 이름은 거래처 마스터 값
        assert expected_ledger(C)["C002"][0] == base_c002[0] - 100000
        # ② 남은 미지급(기초 5만)을 사용중지 매입처에 지급
        body = ok(api.put(RP, T01_MASTER, json=rp_payload("2026-11-10", "PAYMENT", "V001", "매입처A", [cash(50000)])))
        docs.append(body["receiptno"])
        assert expected_ledger(C)["V001"][1] == base_v001[1] - 50000
        # ③ 저장된 수금 수정 · 거래처를 다른 사용중지 거래처로 바꾸기도 된다
        ok(api.put(RP, T01_MASTER, json=rp_payload("2026-11-10", "RECEIPT", "C002", "매출처B", [cash(90000)], receiptno=docs[0])))
        ok(api.put(RP, T01_MASTER, json=rp_payload("2026-11-10", "PAYMENT", "C002", "매출처B", [cash(50000)], receiptno=docs[1])))
        ok(api.put(RP, T01_MASTER, json=rp_payload("2026-11-10", "PAYMENT", "V001", "매입처A", [cash(50000)], receiptno=docs[1])))
        assert_consistent(C, "inactive customer receipt/payment")
        # ④ 없는 거래처 코드는 계속 막힌다
        bad = api.put(RP, T01_MASTER, json=rp_payload("2026-11-10", "RECEIPT", "NOPE", "없음", [cash(1000)]))
        assert bad.status_code == 400 and "등록되지 않은 거래처" in bad.text, bad.text
        # ⑤ 매입 · 매출 새 전표는 계속 막힌다
        sale = api.post(OUT, T01_MASTER, json=outbound_payload("2026-11-05", [outbound_line(key, 1, 100)], customcode="C002"))
        assert sale.status_code == 400 and "사용할 수 없는 코드" in sale.json()["detail"], sale.text
        purchase = api.put(IN, T01_MASTER, json=inbound_payload("2026-11-05", customcode="V001", lines=[inbound_line()]))
        assert purchase.status_code == 400 and "사용 여부를 확인" in purchase.json()["detail"], purchase.text
        # ⑥ 수금 · 지급 거래처 찾기: 사용 중 먼저, 사용중지도 표시
        found = ok(api.get("/api/receipt-payment/customers", T01_MASTER, params={"q": ""}))["customers"]
        flags = [c["useyn"] for c in found]
        assert flags == sorted(flags, reverse=True), flags   # Y 먼저
        assert {"C002", "V001"} <= {c["customcode"] for c in found if c["useyn"] == "N"}
    finally:
        _use(C, "C002", "Y")
        _use(C, "V001", "Y")
    for doc in docs:
        ok(api.delete(f"{RP}/{doc}", T01_MASTER))
    assert expected_ledger(C)["C002"] == base_c002 and expected_ledger(C)["V001"] == base_v001
    ok(api.delete(f"{IN}/{inno}", T01_MASTER))
    assert_consistent(C, "inactive customer cleanup")


def test_inactive_customer_receipt_through_approval(api):
    """통제 회사(T03): 일반 직원의 사용중지 거래처 수금 → 승인요청 → 승인하면 저장 (승인 실행도 같은 규칙)."""
    C = "T03"
    base = expected_ledger(C).get("C002")
    _use(C, "C002", "N")
    receiptno = None
    try:
        body = ok(api.put(RP, T03_USER, json=rp_payload("2026-11-10", "RECEIPT", "C002", "매출처B", [cash(30000)])))
        assert body.get("pending_approval") is True, body
        result = ok(api.post(f"/api/control/requests/{body['requestno']}/approve", T03_APPROVER))
        receiptno = result["result_no"]
        row = one("SELECT customcode, created_by FROM receiptpayment01t WHERE companyid = %s AND receiptno = %s", (C, receiptno))
        assert (row["customcode"], row["created_by"]) == ("C002", T03_USER)
        req = one("SELECT payload FROM approval_request01t WHERE companyid = %s AND requestno = %s", (C, body["requestno"]))
        payload = req["payload"] if isinstance(req["payload"], dict) else json.loads(req["payload"])
        assert payload["party"] in ("매출처B", "C002")
        assert_consistent(C, "inactive customer approved receipt")
    finally:
        _use(C, "C002", "Y")
    if receiptno:
        ok(api.delete(f"{RP}/{receiptno}", T03_APPROVER))
    assert expected_ledger(C).get("C002") == base
    assert_consistent(C, "inactive customer approval cleanup")


def test_deactivate_warning_balance_is_vat_included(api):
    """거래처관리 사용중지 확인창의 잔액 = 부가세 포함 (실제 받을 돈). 매출 15만 + 부가세 1.5만 → 미수 16.5만 늘어남."""
    C = "T01"
    before = D(ok(api.get("/api/customer-balance", T01_MASTER, params={"customercode": "C002"}))["receivable"])
    inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000")])
    sale = ok(api.post(OUT, T01_MASTER, json=outbound_payload("2026-11-05", [outbound_line(key, 1, 100)], customcode="C002")))["receiptno"]
    try:
        after = D(ok(api.get("/api/customer-balance", T01_MASTER, params={"customercode": "C002"}))["receivable"])
        assert after - before == D(165000), (before, after)
        assert after == expected_ledger(C, with_vat=True)["C002"][0]
    finally:
        ok(api.delete(f"{OUT}/{sale}", T01_MASTER))
        ok(api.delete(f"{IN}/{inno}", T01_MASTER))
    assert_consistent(C, "deactivate warning balance")
