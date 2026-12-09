"""승인 통제 시나리오 보강 (test_71 에 없는 경우) — T04 전용 회사, test_71 의 역할 · 도우미를 그대로 쓴다.

  1) 동작별 켜기/끄기: 켜진 동작만 승인, 꺼진 동작은 바로 저장
  2) 금액 기준: 매입 등록 · 매출 수정 · 매출 삭제 · 수금 등록 · 반품 등록, 매출 기타비용 포함
  3) 거래처 엑셀 일괄 등록 · 매출 담당자 변경
  4) 여신: 매출 수정 · 단가 수정 · 대기 요청 합산 · 금액 기준과 여신 동시 · 결재선 본인만이면 한도 넘어도 바로 저장
  5) 요청 전 시험 실행(못 할 저장은 요청 안 만듦) · 승인 때 실패(대기로 남고 사유) · 통제를 꺼도 대기 요청은 승인 가능
  6) 결재자 없음 · 모두 사용중지 → 통제 없이 저장 (매출 · 수금도)
  7) 3단계 결재선 (매입 · 수금): 3차 반려 → 저장 없음, 순서대로 승인 → 저장
"""
import pytest

from helpers import (D, execute, inbound_line, inbound_payload, lots_of, ok, one, outbound_line, outbound_payload, rows,
                     rp_payload, scalar)
from integrity import assert_consistent
from test_30_receipt_payment import RP, cash
from test_71_control_full import (ADMIN, APPROVER, APPROVER2, C, REQ, REQ2, TARGETS, approve, approve_all, cancel, customer_body,
                                  pending, reject, req_row, settings, steps_of, stock_inbound, t04)  # noqa: F401  (t04 = 회사 준비)

OFF = [{"target": t} for t in TARGETS]


def only(**policies):
    """지정한 대상만 켠 정책 목록. only(OUTBOUND={"on_create": True, "create_min": 1000})"""
    return [{"target": t, **policies.get(t, {})} for t in TARGETS]


def direct(body):
    assert not body.get("pending_approval"), body
    return body


def credit_balance(api, key, customcode="C001"):
    """지금 거래처 미수 잔액 (여신 계산과 같은 값): 한도 1원으로 시험 요청을 만들어 읽고 취소한다."""
    execute("UPDATE customer01t SET creditlimit = 1 WHERE companyid = %s AND customercode = %s", (C, customcode))
    body = ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-20", [outbound_line(key, 1, 100, unitprice="1000")],
                                                                                        customcode=customcode)))
    balance = D(req_row(pending(body))["payload"]["credit"]["balance"])
    cancel(api, body["requestno"])
    return balance


@pytest.fixture(autouse=True)
def reset(api):
    yield
    execute("UPDATE customer01t SET creditlimit = NULL WHERE companyid = %s", (C,))
    execute("UPDATE user01t SET useyn = 'Y' WHERE companyid = %s", (C,))
    for r in rows("SELECT requestno FROM approval_request01t WHERE companyid = %s AND status = 'PENDING'", (C,)):
        ok(api.post(f"/api/control/requests/{r['requestno']}/force-reject", ADMIN, json={"reason": "정리"}))
    settings(api)


def cleanup_docs(api):
    """통제를 끄고 남은 매출 · 매입 전표를 지운다."""
    settings(api, policies=OFF)
    for r in rows("SELECT receiptno FROM outboundreturn01t WHERE companyid = %s", (C,)):
        ok(api.delete(f"/api/outbound-return/receipts/{r['receiptno']}", APPROVER))
    for r in rows("SELECT receiptno FROM outbound01t WHERE companyid = %s ORDER BY receiptno DESC", (C,)):
        ok(api.delete(f"/api/outbound-register/receipts/{r['receiptno']}", APPROVER))
    for r in rows("SELECT receiptno FROM inboundreturn01t WHERE companyid = %s", (C,)):
        ok(api.delete(f"/api/inbound-return/receipts/{r['receiptno']}", APPROVER))
    for r in rows("SELECT receiptno FROM inbound01t WHERE companyid = %s ORDER BY receiptno DESC", (C,)):
        ok(api.delete(f"/api/inbound-register/receipts/{r['receiptno']}", APPROVER))
    for r in rows("SELECT receiptno FROM receiptpayment01t WHERE companyid = %s", (C,)):
        ok(api.delete(f"{RP}/{r['receiptno']}", APPROVER))
    assert_consistent(C, "cleanup")


# ── 1) 동작별 켜기 / 끄기 ─────────────────────────────────────────────
def test_21_action_toggles(api):
    inno, key = stock_inbound(api)
    # 매출: 등록만 켬 → 등록은 요청, 수정 · 담당자 · 단가 · 삭제는 바로
    settings(api, policies=only(OUTBOUND={"on_create": True}))
    approve(api, pending(ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 2, 200)])))))
    outno = rows("SELECT receiptno FROM outbound01t WHERE companyid = %s", (C,))[0]["receiptno"]
    direct(ok(api.put("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 3, 300)], receiptno=outno, is_new=False))))
    direct(ok(api.patch(f"/api/outbound-register/receipts/{outno}/manager", REQ, json={"manager": "바로"})))
    direct(ok(api.patch(f"/api/outbound-register/receipts/{outno}/sales-fields", REQ, json={"prices": [{"lineno": 1, "unitprice": "1600"}]})))
    assert one("SELECT manager FROM outbound01t WHERE companyid = %s AND receiptno = %s", (C, outno))["manager"] == "바로"
    # 삭제만 켬 → 삭제는 요청, 등록은 바로
    settings(api, policies=only(OUTBOUND={"on_delete": True}))
    direct(ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-06", [outbound_line(key, 1, 100)]))))
    rq = pending(ok(api.delete(f"/api/outbound-register/receipts/{outno}", REQ)))
    assert req_row(rq)["action"] == "DELETE" and req_row(rq)["payload"]["reasons"] == ["ACTION"]
    approve(api, rq)
    # 거래처: 수정만 켬 → 등록은 바로, 수정은 요청
    settings(api, policies=only(CUSTOMER={"on_update": True}))
    direct(ok(api.post("/api/create", REQ, json=customer_body("T201", "토글거래처"))))
    approve(api, pending(ok(api.post("/api/update", REQ, json=customer_body("T201", "토글거래처", ceoname="김")))))
    assert one("SELECT ceoname FROM customer01t WHERE companyid = %s AND customercode = 'T201'", (C,))["ceoname"] == "김"
    # 모두 끔 → 수금도 바로
    settings(api, policies=OFF)
    direct(ok(api.put(RP, REQ, json=rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", [cash(9_000_000)]))))
    cleanup_docs(api)


# ── 2) 금액 기준 (대상 · 동작마다) ──────────────────────────────────────
def test_22_amount_thresholds(api):
    # 매입 등록 100만원 이상 (1kg × 1,000원)
    settings(api, policies=only(INBOUND={"on_create": True, "create_min": 1_000_000}))
    small = direct(ok(api.put("/api/inbound-register/receipts", REQ, json=inbound_payload("2026-11-03", lines=[inbound_line(qty="5", weight="500")]))))
    rq = pending(ok(api.put("/api/inbound-register/receipts", REQ, json=inbound_payload("2026-11-03", lines=[inbound_line(qty="15", weight="1500")]))))
    assert req_row(rq)["amount"] == D(1_500_000) and req_row(rq)["payload"]["reasons"] == ["AMOUNT"]
    inno = approve(api, rq)
    key = lots_of(C, inno)[0]

    # 매출: 물품은 기준 미만이지만 기타비용을 더하면 넘음 → 요청 (공급가 = 물품 + 기타비용)
    settings(api, policies=only(OUTBOUND={"on_create": True, "create_min": 500_000, "on_update": True, "update_min": 600_000,
                                          "on_delete": True, "delete_min": 700_000}))
    expense = [{"costname": "운반비", "supplyamt": "200000", "vat": "20000"}]
    rq = pending(ok(api.post("/api/outbound-register/receipts", REQ,
                             json=outbound_payload("2026-11-05", [outbound_line(key, 4, 400, unitprice="1000")], expenses=expense))))
    assert req_row(rq)["amount"] == D(600_000) and req_row(rq)["payload"]["amounts"] == {"goods": "400000", "expenses": "200000"}
    outno = approve(api, rq)
    # 매출 수정: 바꾸기 전 · 후 중 큰 금액으로 본다 (12/08) → 60만 전표를 50만으로 줄여도 요청, 50만이 된 뒤 50만 저장은 바로, 70만원 → 요청
    approve(api, pending(ok(api.put("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 5, 500, unitprice="1000")],
                                                                                                  receiptno=outno, is_new=False)))))
    direct(ok(api.put("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 5, 500, unitprice="1000")],
                                                                                    receiptno=outno, is_new=False))))
    rq = pending(ok(api.put("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 7, 700, unitprice="1000")],
                                                                                         receiptno=outno, is_new=False))))
    assert req_row(rq)["amount"] == D(700_000)
    approve(api, rq)
    # 매출 삭제: 저장된 금액 70만원 ≥ 70만 → 요청
    rq = pending(ok(api.delete(f"/api/outbound-register/receipts/{outno}", REQ)))
    assert req_row(rq)["amount"] == D(700_000)
    approve(api, rq)
    # 삭제 기준보다 작은 전표는 바로 삭제
    small_out = direct(ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 1, 100, unitprice="1000")]))))
    direct(ok(api.delete(f"/api/outbound-register/receipts/{small_out['receiptno']}", REQ)))

    # 수금 등록 기준
    settings(api, policies=only(RECEIPT_PAYMENT={"on_create": True, "create_min": 100_000}))
    direct(ok(api.put(RP, REQ, json=rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", [cash(99_999)]))))
    rq = pending(ok(api.put(RP, REQ, json=rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", [cash(100_000)]))))
    assert req_row(rq)["amount"] == D(100_000)   # 기준과 같으면 승인 (이상)
    reject(api, rq)

    # 매입반품 등록 기준 (반품 금액 = 원 단가 × 반품 중량)
    settings(api, policies=only(INBOUND_RETURN={"on_create": True, "create_min": 300_000}))
    def ret(weight):
        return api.post("/api/inbound-return/receipts", REQ, json={"receptdate": "2026-11-04", "orgreceiptno": inno, "description": "", "manager": "",
                                                                   "items": [{"orglineno": 1, "qty": str(weight // 100), "weight": str(weight)}]})   # 100kg/개 (수량 몫 중량 이내)
    direct(ok(ret(100)))
    rq = pending(ok(ret(300)))
    assert req_row(rq)["amount"] == D(300_000)
    cancel(api, rq)
    assert small["receiptno"]
    cleanup_docs(api)


# ── 3) 거래처 엑셀 일괄 등록 · 매출 담당자 변경 ─────────────────────────
def test_23_bulk_customer_and_outbound_manager(api):
    settings(api, policies=only(CUSTOMER={"on_create": True}, OUTBOUND={"on_update": True}))
    bulk = [customer_body(f"B{n:03d}", f"일괄{n}") for n in range(1, 4)]
    rq = pending(ok(api.post("/api/bulk-create", REQ, json={"customers": bulk})))
    assert req_row(rq)["op"] == "bulk_create" and "3건" in req_row(rq)["summary"]
    assert not rows("SELECT 1 FROM customer01t WHERE companyid = %s AND customercode LIKE 'B0%%'", (C,))
    reject(api, rq)
    assert not rows("SELECT 1 FROM customer01t WHERE companyid = %s AND customercode LIKE 'B0%%'", (C,))
    approve(api, pending(ok(api.post("/api/bulk-create", REQ, json={"customers": bulk}))))
    assert scalar("SELECT COUNT(*) FROM customer01t WHERE companyid = %s AND customercode LIKE 'B0%%'", (C,)) == 3

    inno, key = stock_inbound(api)
    outno = direct(ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 1, 100)]))))["receiptno"]
    rq = pending(ok(api.patch(f"/api/outbound-register/receipts/{outno}/manager", REQ, json={"manager": "새담당"})))
    # 대기 중엔 그 전표를 다른 경로로도 못 고침
    assert api.patch(f"/api/outbound-register/receipts/{outno}/sales-fields", APPROVER, json={"prices": [{"lineno": 1, "unitprice": "9"}]}).status_code in (400, 409)
    approve(api, rq)
    assert one("SELECT manager FROM outbound01t WHERE companyid = %s AND receiptno = %s", (C, outno))["manager"] == "새담당"
    direct(ok(api.patch(f"/api/outbound-register/receipts/{outno}/manager", REQ, json={"manager": "새담당"})))   # 바뀐 것 없음 → 바로
    cleanup_docs(api)


# ── 4) 여신 ────────────────────────────────────────────────────────────
def test_24_credit_cases(api):
    inno, key = stock_inbound(api, qty="50", weight="5000")
    settings(api, policies=OFF, credit_on=True)
    base = credit_balance(api, key)

    # 매출 수정: 기존 10만 → 30만, 한도 = 잔액(이 전표 빼고) + 20만 → 수정은 여신 초과 (여신 금액은 부가세 포함: × 1.1)
    execute("UPDATE customer01t SET creditlimit = NULL WHERE companyid = %s", (C,))
    outno = direct(ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 1, 100, unitprice="1000")]))))["receiptno"]
    execute("UPDATE customer01t SET creditlimit = %s WHERE companyid = %s AND customercode = 'C001'", (base + 200_000, C))
    direct(ok(api.put("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 2, 150, unitprice="1000")],
                                                                                    receiptno=outno, is_new=False))))   # 16.5만 ≤ 한도
    body = ok(api.put("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 3, 300, unitprice="1000")],
                                                                                    receiptno=outno, is_new=False)))
    assert body.get("pending_approval") and body["reason"] == "CREDIT", body
    credit = req_row(body["requestno"])["payload"]["credit"]
    assert D(credit["this"]) == 330_000 and D(credit["delta"]) == 165_000 and D(credit["balance"]) == base, credit
    reject(api, body["requestno"])

    # 단가 수정으로 한도 초과 (150kg × 2,000 = 30만, 부가세 포함 33만)
    body = ok(api.patch(f"/api/outbound-register/receipts/{outno}/sales-fields", REQ, json={"prices": [{"lineno": 1, "unitprice": "2000"}]}))
    assert body.get("pending_approval") and body["reason"] == "CREDIT", body
    approve(api, body["requestno"])
    assert one("SELECT unitprice FROM outbound02t WHERE companyid = %s AND receiptno = %s", (C, outno))["unitprice"] == D(2000)

    # 대기 요청 합산 + 금액 기준과 여신 동시: 매출 등록 5만원 이상 승인
    settings(api, policies=only(OUTBOUND={"on_create": True, "create_min": 50_000}), credit_on=True)
    now = credit_balance(api, key)
    execute("UPDATE customer01t SET creditlimit = %s WHERE companyid = %s AND customercode = 'C001'", (now + 150_000, C))
    first = pending(ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-06", [outbound_line(key, 1, 100, unitprice="1000")]))))
    assert req_row(first)["payload"]["reasons"] == ["AMOUNT"]   # 11만(부가세 포함): 한도 안, 금액 기준만
    # 같은 로트는 대기 요청이 통째로 예약하므로(일부만 써도) 다른 로트로
    assert api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-06", [outbound_line(key, 1, 100, unitprice="1000")])).status_code == 400
    _inno2, key2 = stock_inbound(api, qty="10", weight="1000")
    second = ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-06", [outbound_line(key2, 1, 100, unitprice="1000")])))
    reasons = req_row(pending(second))["payload"]["reasons"]
    assert reasons == ["AMOUNT", "CREDIT"], reasons   # 대기 11만 + 이번 11만 > 15만
    assert D(req_row(second["requestno"])["payload"]["credit"]["pending"]) == 110_000
    cancel(api, first)
    cancel(api, second["requestno"])

    # 결재선이 본인뿐이면(APPROVER 가 매출 1단계) 한도를 넘어도 바로 저장 — 승인할 다른 사람이 없음
    execute("UPDATE customer01t SET creditlimit = 1 WHERE companyid = %s AND customercode = 'C001'", (C,))
    direct(ok(api.post("/api/outbound-register/receipts", APPROVER, json=outbound_payload("2026-11-07", [outbound_line(key, 1, 100)]))))
    # 같은 상황에서 일반 직원은 요청
    cancel(api, pending(ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-07", [outbound_line(key, 1, 100)])))))
    execute("UPDATE customer01t SET creditlimit = NULL WHERE companyid = %s", (C,))
    cleanup_docs(api)


# ── 5) 시험 실행 · 승인 때 실패 · 통제를 꺼도 대기 요청은 승인 ──────────────
def test_25_trial_run_failure_and_policy_change(api):
    inno, key = stock_inbound(api)
    # 재고를 일부 판 매입 → 삭제 요청은 만들지 않음 (시험 실행에서 막힘)
    settings(api, policies=only(INBOUND={"on_delete": True}))
    outno = direct(ok(api.post("/api/outbound-register/receipts", APPROVER, json=outbound_payload("2026-11-05", [outbound_line(key, 1, 100)]))))["receiptno"]
    count = scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s", (C,))
    assert api.delete(f"/api/inbound-register/receipts/{inno}", REQ).status_code in (400, 409)
    assert scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s", (C,)) == count
    # 반품 가능 양보다 많은 매출반품 → 요청 안 만듦
    settings(api, policies=only(OUTBOUND_RETURN={"on_create": True}))
    assert api.post("/api/outbound-return/receipts", REQ, json={"receptdate": "2026-11-06", "orgreceiptno": outno, "description": "", "manager": "",
                                                                "items": [{"orglineno": 1, "qty": "5", "weight": "500"}]}).status_code == 400
    assert scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s", (C,)) == count

    # 거래처코드 중복: 요청 때 막는다
    settings(api, policies=only(CUSTOMER={"on_create": True}))
    count = scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s", (C,))
    #  ① 이미 등록된 코드 → 요청 안 만듦 (저장 때와 같은 검사)
    response = api.post("/api/create", REQ, json=customer_body("C001", "이미있음"))
    assert response.status_code == 400 and "이미 등록된 거래처코드" in response.json()["detail"], response.text
    assert scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s", (C,)) == count
    #  ② 대기 중인 등록 요청의 코드 → 다른 직원 · 대소문자 달라도 막음, 엑셀 일괄 등록에 섞여 있어도 막음
    a = pending(ok(api.post("/api/create", REQ, json=customer_body("D001", "중복1"))))
    for user, code in ((REQ2, "D001"), (REQ, "d001")):
        response = api.post("/api/create", user, json=customer_body(code, "중복2"))
        assert response.status_code == 400 and a in response.json()["detail"], response.text
    response = api.post("/api/bulk-create", REQ2, json={"customers": [customer_body("D009", "일괄"), customer_body("D001", "일괄중복")]})
    assert response.status_code == 400 and a in response.json()["detail"], response.text
    #  ③ 통제를 꺼도(바로 저장) 대기 요청의 코드는 못 씀 → 대기 요청이 승인 때 실패하지 않게
    settings(api, policies=OFF)
    response = api.post("/api/create", APPROVER, json=customer_body("D001", "바로저장"))
    assert response.status_code == 400 and a in response.json()["detail"], response.text
    #  ④ 엑셀 일괄 등록 요청의 코드도 단건 등록을 막음
    settings(api, policies=only(CUSTOMER={"on_create": True}))
    bulk = pending(ok(api.post("/api/bulk-create", REQ, json={"customers": [customer_body("D010", "일괄10"), customer_body("D011", "일괄11")]})))
    response = api.post("/api/create", REQ2, json=customer_body("D011", "단건"))
    assert response.status_code == 400 and bulk in response.json()["detail"], response.text
    #  ⑤ 처리되면(승인 · 반려 · 취소) 다시 쓸 수 있음: 승인된 코드는 이미 등록이라 막히고, 취소된 코드는 다시 요청 가능
    approve(api, a)
    assert api.post("/api/create", REQ2, json=customer_body("D001", "승인뒤")).status_code == 400
    cancel(api, bulk)
    approve(api, pending(ok(api.post("/api/create", REQ2, json=customer_body("D011", "취소뒤")))))
    assert one("SELECT customername FROM customer01t WHERE companyid = %s AND customercode = 'D011'", (C,))["customername"] == "취소뒤"
    #  코드를 비운 등록(자동 번호)은 서로 막지 않음
    blank1 = pending(ok(api.post("/api/create", REQ, json=customer_body("", "자동1"))))
    blank2 = pending(ok(api.post("/api/create", REQ2, json=customer_body("", "자동2"))))
    approve(api, blank1)
    approve(api, blank2)

    # 요청 뒤 통제를 꺼도 대기 요청은 그대로 승인 · 저장
    settings(api, policies=only(CUSTOMER={"on_create": True}))
    rq = pending(ok(api.post("/api/create", REQ, json=customer_body("D002", "끈뒤승인"))))
    settings(api, policies=OFF)
    approve(api, rq)
    assert rows("SELECT 1 FROM customer01t WHERE companyid = %s AND customercode = 'D002'", (C,))
    cleanup_docs(api)


# ── 6) 결재자 없음 · 모두 사용중지 → 통제 없이 저장 ──────────────────────
def test_26_inactive_approver_blocks_save(api):
    """결재선에 사용중지된 결재자가 있으면 건너뛰지 않고 저장을 막는다 (전자결재 신청과 같은 규칙)."""
    import security
    inno, key = stock_inbound(api)
    settings(api)   # 모두 켬, 결재선 = APPROVER
    execute("UPDATE user01t SET useyn = 'N' WHERE companyid = %s AND email = %s", (C, APPROVER))
    security.invalidate_user_access_cache(C, APPROVER)
    try:
        count = scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s", (C,))
        for method, path, body in (("POST", "/api/outbound-register/receipts", outbound_payload("2026-11-05", [outbound_line(key, 1, 100)])),
                                   ("PUT", RP, rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", [cash(1000)])),
                                   ("POST", "/api/create", customer_body("E001", "결재자없음"))):
            response = api.call(method, path, REQ, json=body)
            assert response.status_code == 400 and "사용할 수 없는 계정" in response.json()["detail"], (path, response.text)
        assert scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s", (C,)) == count
        assert scalar("SELECT COUNT(*) FROM outbound01t WHERE companyid = %s", (C,)) == 0
        # 결재선 2단계 중 1명만 사용중지여도 막음 (남은 사람만 결재하지 않음)
        execute("UPDATE user01t SET useyn = 'Y' WHERE companyid = %s", (C,))
        settings(api, lines={**{t: [APPROVER] for t in TARGETS}, "CUSTOMER": [APPROVER, APPROVER2]})
        execute("UPDATE user01t SET useyn = 'N' WHERE companyid = %s AND email = %s", (C, APPROVER))
        response = api.post("/api/create", REQ, json=customer_body("E002", "한명만"))
        assert response.status_code == 400 and "사용할 수 없는 계정" in response.json()["detail"], response.text
        # 결재선을 고치면(사용중지 직원을 빼면) 다시 승인요청
        settings(api, lines={**{t: [APPROVER2] for t in TARGETS}})
        rq = pending(ok(api.post("/api/create", REQ, json=customer_body("E003", "고친뒤"))))
        assert steps_of(rq) == [(1, APPROVER2, "WAIT")]
        ok(api.post(f"/api/control/requests/{rq}/approve", APPROVER2))
        assert req_row(rq)["status"] == "APPROVED"
    finally:
        execute("UPDATE user01t SET useyn = 'Y' WHERE companyid = %s", (C,))
        security.invalidate_user_access_cache(C, APPROVER)
    settings(api)
    cleanup_docs(api)


# ── 7) 3단계 결재선: 매입 · 수금 ────────────────────────────────────────
def test_27_three_step_inbound_and_rp(api):
    settings(api, lines={**{t: [APPROVER] for t in TARGETS}, "INBOUND": [APPROVER, APPROVER2, ADMIN], "RECEIPT_PAYMENT": [APPROVER, APPROVER2, ADMIN]})
    # 매입: 1 · 2차 승인 뒤 3차 반려 → 저장 없음
    rq = pending(ok(api.put("/api/inbound-register/receipts", REQ, json=inbound_payload("2026-11-03", lines=[inbound_line(qty="2", weight="200")]))))
    assert steps_of(rq) == [(1, APPROVER, "WAIT"), (2, APPROVER2, "WAIT"), (3, ADMIN, "WAIT")]
    ok(api.post(f"/api/control/requests/{rq}/approve", APPROVER))
    ok(api.post(f"/api/control/requests/{rq}/approve", APPROVER2))
    assert scalar("SELECT COUNT(*) FROM inbound01t WHERE companyid = %s", (C,)) == 0
    ok(api.post(f"/api/control/requests/{rq}/reject", ADMIN, json={"reason": "3차 반려"}))
    assert steps_of(rq) == [(1, APPROVER, "APPROVED"), (2, APPROVER2, "APPROVED"), (3, ADMIN, "REJECTED")]
    assert scalar("SELECT COUNT(*) FROM inbound01t WHERE companyid = %s", (C,)) == 0
    # 수금: 3단계 모두 승인 → 저장, 작성자는 요청자
    rq = pending(ok(api.put(RP, REQ, json=rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", [cash(30000)]))))
    rpno = approve_all(api, rq)
    assert one("SELECT created_by FROM receiptpayment01t WHERE companyid = %s AND receiptno = %s", (C, rpno))["created_by"] == REQ
    # 관리자(통제관리 권한)도 결재선에 있으면 결재 가능 — 위에서 ADMIN 이 3차로 승인 · 반려함
    assert [s[2] for s in steps_of(rq)] == ["APPROVED", "APPROVED", "APPROVED"]
    cleanup_docs(api)
