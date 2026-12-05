"""승인 대기 중인 수금 전표의 어음은 지급(배서)에 쓸 수 없다 (2026-12-05, 전체 재검증 M4 / CT-B12).

예전: 수금 전표 삭제 승인을 기다리는 동안 그 어음을 지급에 배서할 수 있었고(200), 그 뒤 삭제 승인은 매번 실패했다.
지금: 요청이 끝날 때까지 보유증권 불러오기 목록에서 빠지고, 저장(직접 · 승인요청 모두)도 막힌다.
      승인 · 반려로 요청이 끝나면 예전처럼 쓸 수 있다.
"""
import pytest

from helpers import ok, rp_payload, scalar
from test_30_receipt_payment import RP, note
from test_97_verification_fixes import ADMIN, APPROVER, C, TARGETS, settings, t97  # noqa: F401

HELD = "/api/receipt-payment/held-instruments"


@pytest.fixture(autouse=True)
def _fresh_tokens(api):
    """t97 이 이 모듈에서 계정을 새로 만들므로(세션 새로 발급) 앞 모듈에서 받아 둔 토큰은 버린다."""
    for email in [e for e in api._tokens if e.startswith("t97.")]:
        api._tokens.pop(email)


def _receipt(api, no):
    return ok(api.put(RP, ADMIN, json=rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", [note(50000, no)])))["receiptno"]


def _endorse(api, receiptno):
    items = [{"instrumentamt": "1", "source_receiptno": receiptno, "source_lineno": 1}]
    return api.put(RP, ADMIN, json=rp_payload("2026-11-15", "PAYMENT", "V001", "매입처A", items))


def _held_numbers(api, no):
    return [row["instrumentno"] for row in ok(api.get(HELD, ADMIN, params={"keyword": no}))["items"]]


def _requests():
    return scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s", (C,))


def _exists(receiptno):
    return bool(scalar("SELECT COUNT(*) FROM receiptpayment01t WHERE companyid = %s AND receiptno = %s", (C, receiptno)))


def _delete_request(api, receiptno):
    body = ok(api.delete(f"{RP}/{receiptno}", ADMIN))
    assert body.get("pending_approval") is True, body
    return body["requestno"]


def test_pending_delete_blocks_endorse_until_approved(api):
    settings(api)   # 통제 끔
    receiptno = _receipt(api, "M4-A-001")
    try:
        settings(api, policies=[{"target": t, "on_delete": t == "RECEIPT_PAYMENT", "on_create": t == "RECEIPT_PAYMENT"} for t in TARGETS])
        assert _held_numbers(api, "M4-A-001") == ["M4-A-001"]
        requestno = _delete_request(api, receiptno)
        # 보유증권 불러오기 목록에서 빠진다
        assert _held_numbers(api, "M4-A-001") == []
        # 지급 저장도 막힌다 — 지급 등록이 통제 대상이어도 승인요청을 만들지 않는다
        before = _requests()
        response = _endorse(api, receiptno)
        assert response.status_code == 400, response.text
        detail = response.json()["detail"]
        assert detail == (f"1행 증권({receiptno}-1)은 승인 대기 중인 요청({requestno})에 걸려 있어 지금은 사용할 수 없습니다. "
                          "승인 또는 반려된 뒤 다시 선택해 주세요."), detail
        assert _requests() == before
        # 통제를 꺼도 (직접 저장) 막힌다
        settings(api)
        assert _endorse(api, receiptno).status_code == 400
        # 삭제 승인은 그대로 된다
        ok(api.post(f"/api/control/requests/{requestno}/approve", APPROVER))
        assert not _exists(receiptno)
    finally:
        settings(api)
        if _exists(receiptno):
            ok(api.delete(f"{RP}/{receiptno}", ADMIN))


def test_rejected_request_frees_instrument(api):
    settings(api)
    receiptno = _receipt(api, "M4-B-001")
    paymentno = None
    try:
        settings(api, policies=[{"target": t, "on_delete": t == "RECEIPT_PAYMENT"} for t in TARGETS])
        requestno = _delete_request(api, receiptno)
        assert _endorse(api, receiptno).status_code == 400
        ok(api.post(f"/api/control/requests/{requestno}/reject", APPROVER, json={"reason": "테스트 반려"}))
        # 반려로 요청이 끝나면 다시 목록에 나오고 배서할 수 있다
        assert _held_numbers(api, "M4-B-001") == ["M4-B-001"]
        response = _endorse(api, receiptno)
        paymentno = ok(response)["receiptno"]
        assert scalar("""SELECT instrumentstatus FROM receiptpayment02t WHERE companyid = %s AND receiptno = %s AND lineno = 1""",
                      (C, receiptno)) == "ENDORSED"
    finally:
        settings(api)
        if paymentno and _exists(paymentno):
            ok(api.delete(f"{RP}/{paymentno}", ADMIN))
        if _exists(receiptno):
            ok(api.delete(f"{RP}/{receiptno}", ADMIN))
