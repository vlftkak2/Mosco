"""결재자 변경으로 '이미 승인한 사람'을 다음 단계에 다시 넣지 못한다 (2026-12-05, 전체 재검증 C7).

예전: 1차를 승인한 A 를 관리자가 2차 결재자로 바꾸면 A 혼자 두 번 승인해 끝낼 수 있었다.
지금: 이미 승인한 직원은 다른 단계 결재자로 지정할 수 없다. 다른 직원으로 바꾸는 것은 그대로 된다.
"""
from helpers import ok, outbound_payload, outbound_line
from test_71_control_full import (ADMIN, APPROVER, APPROVER2, REQ, REQ2, approve_all, pending, req_row, steps_of,  # noqa: F401
                                  stock_inbound, t04, two_step)


def test_approved_person_cannot_be_reassigned_to_next_step(api, two_step):
    inno, key = stock_inbound(api)
    rq = pending(ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 1, 100)]))))
    try:
        ok(api.post(f"/api/control/requests/{rq}/approve", APPROVER))   # 1차 승인 → 2차 차례
        assert steps_of(rq) == [(1, APPROVER, "APPROVED"), (2, APPROVER2, "WAIT")]
        # 1차 승인한 사람을 2차로: 막힘, 결재선 그대로
        response = api.post(f"/api/control/requests/{rq}/change-approver", ADMIN, json={"step": 2, "approver": APPROVER})
        assert response.status_code == 400 and "이미 이 요청을 승인한 직원" in response.json()["detail"], response.text
        assert steps_of(rq) == [(1, APPROVER, "APPROVED"), (2, APPROVER2, "WAIT")]
        # 승인하지 않은 다른 직원으로는 바꿀 수 있다 (요청자 · 관리자 본인은 예전처럼 막힘)
        assert api.post(f"/api/control/requests/{rq}/change-approver", ADMIN, json={"step": 2, "approver": REQ}).status_code == 400
        assert api.post(f"/api/control/requests/{rq}/change-approver", ADMIN, json={"step": 2, "approver": ADMIN}).status_code == 400
        ok(api.post(f"/api/control/requests/{rq}/change-approver", ADMIN, json={"step": 2, "approver": REQ2}))
        assert steps_of(rq) == [(1, APPROVER, "APPROVED"), (2, REQ2, "WAIT")]
        # 원래대로 돌려 두고 승인 마무리
        ok(api.post(f"/api/control/requests/{rq}/change-approver", ADMIN, json={"step": 2, "approver": APPROVER2}))
        result_no = approve_all(api, rq)
    finally:
        if req_row(rq)["status"] == "PENDING":
            ok(api.post(f"/api/control/requests/{rq}/force-reject", ADMIN, json={"reason": "테스트 정리"}))
            result_no = None
    if result_no:
        approve_all(api, pending(ok(api.delete(f"/api/outbound-register/receipts/{result_no}", REQ))))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}", APPROVER))
