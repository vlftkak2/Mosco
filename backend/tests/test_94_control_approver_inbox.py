"""승인 통제 결재자도 대기결재함(EAPPROVAL_INBOX) 권한이 있어야 한다 (12/05 결정 '결재자 = 대기결재함 권한', 12/12 통제에도 적용).

전자결재와 같은 기준:
  - 권한이 없는 직원은 결재선에 넣을 수 없고 (결재설정 저장), 결재자 변경으로도 지정할 수 없다.
  - 결재선에 있던 직원의 권한을 회수하면 새 요청은 저장이 막히고 (결재선을 고칠 때까지), 진행 중인 요청은
    그 직원이 승인 · 반려할 수 없다 → 결재설정 › 진행 문서에 '결재 멈춤 · 결재대기함 권한 없음'으로 보인다.
  - 권한을 다시 주면 그대로 승인할 수 있다.
"""
import security
from helpers import execute, ok, rows, scalar
from test_71_control_full import (ADMIN, APPROVER, APPROVER2, C, REQ, REQ2, TARGETS, customer_body, pending, req_row,  # noqa: F401
                                  settings, steps_of, t04)


def _inbox(email: str, on: bool):
    execute("""UPDATE usermenupermission01t SET useyn = %s WHERE companyid = %s AND useremail = %s AND menuid = 'EAPPROVAL_INBOX'""",
            ("Y" if on else "N", C, email))
    security.invalidate_all_access_cache()


def test_control_approver_needs_inbox_permission(api):
    settings(api, lines={**{t: [APPROVER] for t in TARGETS}, "CUSTOMER": [APPROVER, APPROVER2]})
    rq = pending(ok(api.post("/api/create", REQ, json=customer_body("B001", "결재함권한"))))
    _inbox(APPROVER2, False)
    try:
        # 1차는 권한 있음 → 승인 → 2차 차례
        ok(api.post(f"/api/control/requests/{rq}/approve", APPROVER))
        assert steps_of(rq) == [(1, APPROVER, "APPROVED"), (2, APPROVER2, "WAIT")]
        # 2차는 권한 회수 → 승인 · 반려 모두 403, 요청은 그대로 대기
        for path, body in (("approve", None), ("reject", {"reason": "x"})):
            response = api.post(f"/api/control/requests/{rq}/{path}", APPROVER2, json=body)
            assert response.status_code == 403 and "결재대기함" in response.json()["detail"], response.text
        assert req_row(rq)["status"] == "PENDING"
        # 진행 문서: 결재 멈춤 + 이유, 결재자 후보에 권한 없는 직원은 없음
        page = ok(api.get("/api/control/admin/pending", ADMIN))
        doc = next(d for d in page["docs"] if d["docno"] == rq)
        assert doc["blocked"] and [s["problem"] for s in doc["steps"]] == ["", "결재대기함 권한 없음"], doc["steps"]
        assert APPROVER2 not in [a["email"] for a in page["approvers"]] and APPROVER in [a["email"] for a in page["approvers"]]
        detail = ok(api.get(f"/api/control/requests/{rq}", ADMIN))
        assert detail["stalled"] and detail["steps"][1]["problem"] == "결재대기함 권한 없음"
        # 결재자 변경: 권한 없는 직원으로는 안 됨, 권한 있는 직원으로는 됨
        _inbox(REQ2, False)
        response = api.post(f"/api/control/requests/{rq}/change-approver", ADMIN, json={"step": 2, "approver": REQ2})
        assert response.status_code == 400 and "결재대기함 권한" in response.json()["detail"], response.text
        _inbox(REQ2, True)
        ok(api.post(f"/api/control/requests/{rq}/change-approver", ADMIN, json={"step": 2, "approver": REQ2}))
        ok(api.post(f"/api/control/requests/{rq}/approve", REQ2))
        assert req_row(rq)["status"] == "APPROVED"
        assert rows("SELECT 1 FROM customer01t WHERE companyid = %s AND customercode = 'B001'", (C,))

        # 결재설정: 권한 없는 직원은 결재선에 넣을 수 없음, 후보 목록에도 없음
        body = settings(api, lines={"CUSTOMER": [APPROVER2]}, expect=400)
        assert "결재대기함 권한" in body["detail"], body
        assert APPROVER2 not in [u["email"] for u in ok(api.get("/api/control/settings", ADMIN))["users"]]

        # 결재선에 있던 직원의 권한을 회수 → 새 요청은 저장이 막힘 (요청 · 데이터 모두 안 생김), 설정 화면에 표시
        _inbox(APPROVER2, True)
        settings(api, lines={**{t: [APPROVER] for t in TARGETS}, "CUSTOMER": [APPROVER2]})
        _inbox(APPROVER2, False)
        line = next(p for p in ok(api.get("/api/control/settings", ADMIN))["policies"] if p["target"] == "CUSTOMER")["line"]
        assert [(m["email"], m["active"], m["problem"]) for m in line] == [(APPROVER2, False, "결재대기함 권한 없음")]
        count = scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s", (C,))
        response = api.post("/api/create", REQ, json=customer_body("B002", "결재자권한없음"))
        assert response.status_code == 400 and "결재대기함 권한이 없습니다" in response.json()["detail"], response.text
        assert not rows("SELECT 1 FROM customer01t WHERE companyid = %s AND customercode = 'B002'", (C,))
        assert scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s", (C,)) == count
    finally:
        _inbox(APPROVER2, True)
        _inbox(REQ2, True)
        if req_row(rq)["status"] == "PENDING":
            ok(api.post(f"/api/control/requests/{rq}/force-reject", ADMIN, json={"reason": "테스트 정리"}))
        settings(api)
