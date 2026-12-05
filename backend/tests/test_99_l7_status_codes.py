"""L7: 막는 동작 · 문구는 그대로, 응답 코드만 맞춘다.

- 다른 사람이 먼저 고친 매출을 옛 화면에서 저장(expected_updated_at 이 옛 값) → 409
- 이미 삭제된 매출을 다시 삭제 → 404 (승인 가로채기의 '대상 없음' 검사)
"""
from helpers import T01_MASTER, create_inbound, create_outbound, inbound_line, ok, outbound_line, outbound_payload


def test_stale_update_409_and_redelete_404(api):
    inno, (key,) = create_inbound(api, "2026-11-03", lines=[inbound_line(qty="10", weight="1000", unitprice="800")])
    line = outbound_line(key, 2, 200, unitprice="1200")
    outno = create_outbound(api, "2026-11-08", [line])
    try:
        payload = outbound_payload("2026-11-08", [line], receiptno=outno, is_new=False)
        payload["expected_updated_at"] = "2000-01-01T00:00:00+09:00"
        stale = api.put("/api/outbound-register/receipts", T01_MASTER, json=payload)
        assert stale.status_code == 409, stale.text
        assert "먼저 수정했습니다" in stale.json()["detail"]
    finally:
        ok(api.delete(f"/api/outbound-register/receipts/{outno}"))
    again = api.delete(f"/api/outbound-register/receipts/{outno}")
    assert again.status_code == 404, again.text
    assert "찾을 수 없습니다" in again.json()["detail"]
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


def test_other_value_errors_keep_their_codes(api):
    """원인이 다른 ValueError 는 예전 코드 그대로 (처리기가 건드리지 않음)."""
    bad = api.put("/api/outbound-register/receipts", T01_MASTER, json=outbound_payload("2026-11-08", [], receiptno=None, is_new=True))
    assert bad.status_code in (400, 422), bad.text
