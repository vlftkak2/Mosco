"""여신 통제: 수금 삭제 · 감액 · 거래처 변경도 미수가 늘어나므로 한도를 넘으면 승인 (2026-12-04, 3-1 A안).

T03: 결재선 = 승인자 1명(승인자 본인 저장은 바로 저장), 수금/지급은 등록만 통제 · 수정 · 삭제는 통제 꺼짐
→ 아래 승인요청은 모두 '여신 초과' 때문에만 생긴다.
늘어나는 금액 = 원장에서 그 전표를 뺀 잔액 − 지금 잔액 − 새 내용의 차감액 (거래처원장 계산 그대로, 여신은 부가세 포함 잔액).
"""
import json

from helpers import D, T03_APPROVER, T03_USER, create_inbound, execute, inbound_line, ok, one, outbound_line, outbound_payload, rp_payload, scalar
from integrity import assert_consistent, expected_ledger
from test_30_receipt_payment import RP, cash

C = "T03"
CTRL = "/api/control/requests"


def _recv():
    return expected_ledger(C, with_vat=True)["C001"][0]


def _request(requestno):
    row = one("SELECT status, payload FROM approval_request01t WHERE companyid = %s AND requestno = %s", (C, requestno))
    payload = row["payload"] if isinstance(row["payload"], dict) else json.loads(row["payload"])
    return row["status"], payload


def _exists(receiptno):
    return scalar("SELECT COUNT(*) FROM receiptpayment01t WHERE companyid = %s AND receiptno = %s", (C, receiptno)) == 1


def test_receipt_delete_and_reduce_follow_credit_limit(api):
    inno, (key,) = create_inbound(api, "2026-11-02", user=T03_APPROVER, lines=[inbound_line(qty="10", weight="1000")])
    out = ok(api.post("/api/outbound-register/receipts", T03_APPROVER,
                      json=outbound_payload("2026-11-05", [outbound_line(key, 2, 200, unitprice="1000")])))["receiptno"]   # 매출 200,000
    put = lambda amount, **kw: ok(api.put(RP, T03_APPROVER, json=rp_payload(kw.get("day", "2026-11-10"), "RECEIPT", "C001", "매출처A", [cash(amount)])))["receiptno"]  # noqa: E731
    r1, r2 = put(120000), put(5000)
    base = _recv()
    execute("UPDATE customer01t SET creditlimit = %s WHERE companyid = %s AND customercode = 'C001'", (base + 30000, C))   # 여유 30,000
    execute("""INSERT INTO control_policy01t (companyid, companyname, target, on_create, created_by)
               VALUES (%s, 'T03', 'CREDIT', 'Y', 'pytest') ON CONFLICT (companyid, target) DO UPDATE SET on_create = 'Y'""", (C,))
    try:
        # ① 수금 120,000 삭제 → 미수 +120,000 > 여유 30,000 → 승인요청, 전표는 그대로
        body = ok(api.delete(f"{RP}/{r1}", T03_USER))
        assert body.get("pending_approval") is True and body["reason"] == "CREDIT" and "초과" in body["reason_text"], body
        req1 = body["requestno"]
        status, payload = _request(req1)
        credit = payload["credit"]
        assert status == "PENDING" and _exists(r1) and _recv() == base
        assert (D(credit["balance"]), D(credit["this"]), D(credit["pending"])) == (base.quantize(D(1)), D(120000), D(0)), credit
        assert D(credit["over"]) == D(90000)

        # ② 대기 중인 삭제(120,000)도 합산 → 5,000 삭제만으로도 초과 (여유 30,000 안이지만)
        body = ok(api.delete(f"{RP}/{r2}", T03_USER))
        assert body.get("pending_approval") is True and body["reason"] == "CREDIT", body
        req2 = body["requestno"]
        assert D(_request(req2)[1]["credit"]["pending"]) == D(120000)
        ok(api.post(f"{CTRL}/{req2}/reject", T03_APPROVER, json={"reason": "한도"}))
        ok(api.post(f"{CTRL}/{req1}/reject", T03_APPROVER, json={"reason": "한도"}))
        assert _exists(r1) and _exists(r2) and _recv() == base

        # ③ 한도 안의 감액(120,000 → 100,000, +20,000)은 지금처럼 바로 저장
        body = ok(api.put(RP, T03_USER, json=rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", [cash(100000)], receiptno=r1)))
        assert not body.get("pending_approval") and _recv() == base + 20000, body
        # ④ 늘리는 수정 · 새 수금 등록(미수 감소)은 여신과 무관 (등록은 원래 통제 대상이라 승인요청이지만 여신 사유 아님)
        body = ok(api.put(RP, T03_USER, json=rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", [cash(110000)], receiptno=r1)))
        assert not body.get("pending_approval") and _recv() == base + 10000
        body = ok(api.put(RP, T03_USER, json=rp_payload("2026-11-12", "RECEIPT", "C001", "매출처A", [cash(1000)])))
        assert body.get("pending_approval") is True and body["reason"] != "CREDIT"
        assert _request(body["requestno"])[1].get("credit") is None
        ok(api.post(f"{CTRL}/{body['requestno']}/reject", T03_APPROVER, json={"reason": "테스트"}))

        # ⑤ 거래처 변경(C001 → C002): C001 미수 +110,000 → 승인요청
        body = ok(api.put(RP, T03_USER, json=rp_payload("2026-11-10", "RECEIPT", "C002", "매출처B", [cash(110000)], receiptno=r1)))
        assert body.get("pending_approval") is True and body["reason"] == "CREDIT", body
        credit = _request(body["requestno"])[1]["credit"]
        assert credit["customcode"] == "C001" and D(credit["this"]) == D(110000)
        ok(api.post(f"{CTRL}/{body['requestno']}/reject", T03_APPROVER, json={"reason": "한도"}))

        # ⑥ 승인하면 삭제된다 (승인 실행 = 같은 잠금)
        body = ok(api.delete(f"{RP}/{r2}", T03_USER))   # +5,000: 여유 20,000 안 → 바로 삭제
        assert not body.get("pending_approval") and not _exists(r2), body
        body = ok(api.delete(f"{RP}/{r1}", T03_USER))
        assert body.get("pending_approval") is True
        ok(api.post(f"{CTRL}/{body['requestno']}/approve", T03_APPROVER))
        assert not _exists(r1) and _recv() == base + 125000
        assert_consistent(C, "receipt credit approve")

        # ⑦ 결재선 본인(승인자)은 한도를 넘어도 바로 처리 (매출과 같은 규칙)
        r3 = put(50000)
        execute("UPDATE customer01t SET creditlimit = 1 WHERE companyid = %s AND customercode = 'C001'", (C,))
        body = ok(api.delete(f"{RP}/{r3}", T03_APPROVER))
        assert not body.get("pending_approval") and not _exists(r3)
    finally:
        execute("DELETE FROM control_policy01t WHERE companyid = %s AND target = 'CREDIT'", (C,))
        execute("UPDATE customer01t SET creditlimit = NULL WHERE companyid = %s AND customercode = 'C001'", (C,))
    # ⑧ 여신 통제가 꺼져 있으면 예전처럼 바로 삭제
    r4 = put(70000)
    body = ok(api.delete(f"{RP}/{r4}", T03_USER))
    assert not body.get("pending_approval") and not _exists(r4)
    for no in (r1, r2):
        if _exists(no):
            ok(api.delete(f"{RP}/{no}", T03_APPROVER))
    ok(api.delete(f"/api/outbound-register/receipts/{out}", T03_APPROVER))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}", T03_APPROVER))
    assert_consistent(C, "receipt credit cleanup")


def test_concurrent_receipt_deletes_cannot_pass_limit_together(api):
    from test_60_concurrency_rounding import run_parallel

    inno, (key,) = create_inbound(api, "2026-11-02", user=T03_APPROVER, lines=[inbound_line(qty="10", weight="1000")])
    out = ok(api.post("/api/outbound-register/receipts", T03_APPROVER,
                      json=outbound_payload("2026-11-05", [outbound_line(key, 2, 200, unitprice="1000")])))["receiptno"]
    rs = [ok(api.put(RP, T03_APPROVER, json=rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", [cash(20000)])))["receiptno"] for _ in range(2)]
    base = _recv()
    execute("UPDATE customer01t SET creditlimit = %s WHERE companyid = %s AND customercode = 'C001'", (base + 30000, C))   # 하나만 들어감
    execute("""INSERT INTO control_policy01t (companyid, companyname, target, on_create, created_by)
               VALUES (%s, 'T03', 'CREDIT', 'Y', 'pytest') ON CONFLICT (companyid, target) DO UPDATE SET on_create = 'Y'""", (C,))
    try:
        results = run_parallel([lambda no=no: api.delete(f"{RP}/{no}", T03_USER) for no in rs])
        bodies = [r.json() for r in results]
        assert all(r.status_code == 200 for r in results), [r.text[:200] for r in results]
        assert sorted(bool(b.get("pending_approval")) for b in bodies) == [False, True], bodies
        assert _recv() == base + 20000
        ok(api.post(f"{CTRL}/{next(b['requestno'] for b in bodies if b.get('pending_approval'))}/reject", T03_APPROVER, json={"reason": "한도"}))
    finally:
        execute("DELETE FROM control_policy01t WHERE companyid = %s AND target = 'CREDIT'", (C,))
        execute("UPDATE customer01t SET creditlimit = NULL WHERE companyid = %s AND customercode = 'C001'", (C,))
    for no in rs:
        if _exists(no):
            ok(api.delete(f"{RP}/{no}", T03_APPROVER))
    ok(api.delete(f"/api/outbound-register/receipts/{out}", T03_APPROVER))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}", T03_APPROVER))
    assert_consistent(C, "receipt credit concurrency")
