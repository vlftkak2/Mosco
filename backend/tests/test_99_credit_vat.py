"""여신 통제는 부가세 포함 금액으로 본다 (2026-12-05, 전체 재검증 C6 A안).

예전: 미수 잔액 = 공급가 매출 − 부가세 포함 수금 → 다 받은 거래처가 미수 −(부가세)로 잡혀 한도가 그만큼 느슨했다.
지금: 미수 잔액 · 이번 매출 · 기타비용 · 단가 수정 · 반품 삭제 · 대기 요청 모두 부가세 포함.
T03: 결재선 = 승인자 1명. 이 파일에서는 매출 등록 통제를 끄고(여신만 보이게) 끝나면 되돌린다.
"""
import json

from helpers import D, T03_APPROVER, T03_USER, create_inbound, execute, inbound_line, ok, one, outbound_line, outbound_payload, rp_payload, scalar
from integrity import assert_consistent, expected_ledger
from test_30_receipt_payment import RP, cash

C = "T03"
OUT = "/api/outbound-register/receipts"
CTRL = "/api/control/requests"


def _recv_vat():
    return expected_ledger(C, with_vat=True)["C001"][0]


def _recv_supply():
    return expected_ledger(C)["C001"][0]


def _credit(requestno):
    row = one("SELECT payload FROM approval_request01t WHERE companyid = %s AND requestno = %s", (C, requestno))
    payload = row["payload"] if isinstance(row["payload"], dict) else json.loads(row["payload"])
    return payload.get("reasons") or [], payload.get("credit") or {}


def _limit(value):
    execute("UPDATE customer01t SET creditlimit = %s WHERE companyid = %s AND customercode = 'C001'", (value, C))


def _policy_outbound_create(flag):
    execute("UPDATE control_policy01t SET on_create = %s WHERE companyid = %s AND target = 'OUTBOUND'", (flag, C))


def _credit_on(flag):
    execute("""INSERT INTO control_policy01t (companyid, companyname, target, on_create, created_by)
               VALUES (%s, 'T03', 'CREDIT', %s, 'pytest') ON CONFLICT (companyid, target) DO UPDATE SET on_create = EXCLUDED.on_create""",
            (C, flag))


def _reject(requestno):
    ok(api_ref[0].post(f"{CTRL}/{requestno}/reject", T03_APPROVER, json={"reason": "테스트"}))


api_ref = []


def test_credit_uses_vat_included_amounts(api):
    api_ref[:] = [api]
    in1, (k1,) = create_inbound(api, "2026-11-02", user=T03_APPROVER, lines=[inbound_line(qty="10", weight="1000")])
    in2, (k2,) = create_inbound(api, "2026-11-02", user=T03_APPROVER, lines=[inbound_line(qty="10", weight="1000")])
    in3, (k3,) = create_inbound(api, "2026-11-02", user=T03_APPROVER, lines=[inbound_line(qty="10", weight="1000")])
    sales, receipts, returns = [], [], []
    _policy_outbound_create("N")
    _credit_on("Y")
    try:
        # ① C6 상황: 매출 10만 + 부가세 1만, 수금 11만 → 다 받음
        base, base_supply = _recv_vat(), _recv_supply()
        sales.append(ok(api.post(OUT, T03_APPROVER, json=outbound_payload("2026-11-05", [outbound_line(k1, 1, 100, unitprice="1000")])))["receiptno"])
        receipts.append(ok(api.put(RP, T03_APPROVER, json=rp_payload("2026-11-06", "RECEIPT", "C001", "매출처A", [cash(110000)])))["receiptno"])
        assert _recv_vat() == base                    # 부가세 포함: 미수 그대로 (다 받음)
        assert _recv_supply() == base_supply - 10000   # 채권채무 현황 공급가 기준 값은 예전 그대로 (−1만)

        # ② 경계: 이번 11만(부가세 포함)으로 정확히 한도 = 통과, 1원이라도 넘으면 승인요청
        _limit(base + 110000)
        body = ok(api.post(OUT, T03_USER, json=outbound_payload("2026-11-07", [outbound_line(k1, 1, 100, unitprice="1000")])))
        assert not body.get("pending_approval"), body
        sales.append(body["receiptno"])
        body = ok(api.post(OUT, T03_USER, json=outbound_payload("2026-11-07", [outbound_line(k2, 1, 1, unitprice="1000")])))
        assert body.get("pending_approval") is True and body["reason"] == "CREDIT", body
        reasons, credit = _credit(body["requestno"])
        assert reasons == ["CREDIT"]
        assert (D(credit["balance"]), D(credit["this"]), D(credit["over"])) == (base + 110000, D(1100), D(1100)), credit
        _reject(body["requestno"])

        # ③ 기타비용: 매출처 부담은 부가세 포함, 비용(운송사)은 빠짐
        _limit(1)
        exps = [{"costcode": "49", "costname": "운반비", "supplyamt": "5000", "vat": "500", "customcode": "", "customname": "",
                 "purchaseyn": "N", "description": ""},
                {"costcode": "49", "costname": "운반비", "supplyamt": "3000", "vat": "0", "customcode": "", "customname": "",
                 "purchaseyn": "N", "description": ""},
                {"costcode": "49", "costname": "운반비", "supplyamt": "7000", "vat": "700", "customcode": "X001", "customname": "운송사A",
                 "purchaseyn": "Y", "description": ""}]
        body = ok(api.post(OUT, T03_USER, json=outbound_payload("2026-11-08", [outbound_line(k2, 1, 10, unitprice="1000")], expenses=exps)))
        _, credit = _credit(body["requestno"])
        assert D(credit["this"]) == D(11000 + 5500 + 3000), credit   # 물품 1.1만 + 5,500 + 3,000 (부가세 0) , 운송사 비용 제외
        _reject(body["requestno"])

        # ④ 매출 수정: 10만 → 20만 (부가세 포함 11만 → 22만), 잔액은 이 전표를 뺀 값
        x = ok(api.post(OUT, T03_APPROVER, json=outbound_payload("2026-11-09", [outbound_line(k3, 1, 100, unitprice="1000")])))["receiptno"]
        sales.append(x)
        now = _recv_vat()
        body = ok(api.put(OUT, T03_USER, json=outbound_payload("2026-11-09", [outbound_line(k3, 2, 200, unitprice="1000")], receiptno=x, is_new=False)))
        assert body.get("pending_approval") is True and body["reason"] == "CREDIT", body
        _, credit = _credit(body["requestno"])
        assert (D(credit["this"]), D(credit["delta"]), D(credit["balance"])) == (D(220000), D(110000), now - 110000), credit
        _reject(body["requestno"])

        # ⑤ 단가 수정 1,000 → 1,500 (100kg): 16.5만, 늘어나는 5.5만
        body = ok(api.patch(f"{OUT}/{x}/sales-fields", T03_USER, json={"prices": [{"lineno": 1, "unitprice": "1500"}]}))
        assert body.get("pending_approval") is True and body["reason"] == "CREDIT", body
        _, credit = _credit(body["requestno"])
        assert (D(credit["this"]), D(credit["delta"])) == (D(165000), D(55000)), credit
        ok(api.post(f"{CTRL}/{body['requestno']}/approve", T03_APPROVER))
        line = one("SELECT supplyamt, vat FROM outbound02t WHERE companyid = %s AND receiptno = %s", (C, x))
        assert (line["supplyamt"], line["vat"]) == (D(150000), D(15000))
        assert _recv_vat() == now + 55000
        assert_consistent(C, "credit vat price change")

        # ⑥ 매출반품 삭제: 반품 금액(부가세 포함)만큼 미수가 다시 생김
        back = ok(api.post("/api/outbound-return/receipts", T03_APPROVER, json={
            "receptdate": "2026-11-10", "orgreceiptno": x, "description": "", "manager": "",
            "items": [{"orglineno": 1, "qty": "1", "weight": "100"}]}))["receiptno"]
        returns.append(back)
        body = ok(api.delete(f"/api/outbound-return/receipts/{back}", T03_USER))
        assert body.get("pending_approval") is True and body["reason"] == "CREDIT", body
        _, credit = _credit(body["requestno"])
        assert D(credit["this"]) == D(165000), credit
        _reject(body["requestno"])

        # ⑦ 수금 삭제: 수금은 원래 부가세 포함 금액 → 11만 그대로
        body = ok(api.delete(f"{RP}/{receipts[0]}", T03_USER))
        assert body.get("pending_approval") is True and body["reason"] == "CREDIT", body
        _, credit = _credit(body["requestno"])
        assert D(credit["this"]) == D(110000), credit
        _reject(body["requestno"])

        # ⑧ 여신 내역이 없는 대기 요청(여신 통제를 켜기 전에 만든 요청): 요청 금액 × 1.1 로 합산
        _credit_on("N")
        _policy_outbound_create("Y")
        first = ok(api.post(OUT, T03_USER, json=outbound_payload("2026-11-11", [outbound_line(k2, 1, 10, unitprice="1000")])))
        assert first.get("pending_approval") is True and _credit(first["requestno"])[1] == {}
        _credit_on("Y")
        _limit(1)
        second = ok(api.post(OUT, T03_USER, json=outbound_payload("2026-11-11", [outbound_line(k1, 1, 10, unitprice="1000")])))
        reasons, credit = _credit(second["requestno"])
        assert "CREDIT" in reasons and D(credit["pending"]) == D(11000), credit
        _reject(first["requestno"])
        _reject(second["requestno"])
        _policy_outbound_create("N")

        # ⑨ 결재선 본인(승인자)은 한도를 넘어도 바로 저장 (그대로)
        body = ok(api.post(OUT, T03_APPROVER, json=outbound_payload("2026-11-12", [outbound_line(k2, 1, 10, unitprice="1000")])))
        assert not body.get("pending_approval"), body
        sales.append(body["receiptno"])
        assert_consistent(C, "credit vat scenarios")
    finally:
        _credit_on("N")
        execute("DELETE FROM control_policy01t WHERE companyid = %s AND target = 'CREDIT'", (C,))
        _policy_outbound_create("Y")
        _limit(None)
    for no in returns:
        ok(api.delete(f"/api/outbound-return/receipts/{no}", T03_APPROVER))
    for no in receipts:
        ok(api.delete(f"{RP}/{no}", T03_APPROVER))
    for no in reversed(sales):
        ok(api.delete(f"{OUT}/{no}", T03_APPROVER))
    for no in (in1, in2, in3):
        ok(api.delete(f"/api/inbound-register/receipts/{no}", T03_APPROVER))
    assert scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s AND status = 'PENDING'", (C,)) == 0
    assert_consistent(C, "credit vat cleanup")
