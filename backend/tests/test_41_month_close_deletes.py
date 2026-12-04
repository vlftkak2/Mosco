"""월마감 보강: 마감한 달의 전표는 어떤 경로로도 삭제할 수 없어야 한다 (test_40 에 없는 반품 · 섞인 일괄 삭제 · DB 직접 삭제).

  - 매입반품 · 매출반품: 마감월 전표 삭제 · 마감월 일자로 등록 불가
  - 가공 일괄 삭제에 열린 달 · 마감월 전표가 섞이면 전부 거절 (열린 달 것도 지워지지 않음)
  - DB 트리거: 앱을 거치지 않은 DELETE 로도 8개 전표 헤더(매입 · 매입반품 · 재고이동 · 매출 · 매출반품 · 가공 · 수금/지급 · 기초재고)를 못 지움
"""
import pytest

from helpers import execute, ok, snapshot
from integrity import assert_consistent
from test_40_month_close import C, CLOSED, docs  # noqa: F401  (docs = 10월 · 11월 전표 준비)


def _return_body(orgno, date, qty="1", weight="100"):
    return {"receptdate": date, "orgreceiptno": orgno, "description": "", "manager": "",
            "items": [{"orglineno": 1, "qty": qty, "weight": weight}]}


def test_closed_month_blocks_every_delete(api, docs):
    d = docs
    pr = ok(api.post("/api/inbound-return/receipts", json=_return_body(d["in_oct_unused"], "2026-10-21", qty="1", weight="100")))["receiptno"]
    sr = ok(api.post("/api/outbound-return/receipts", json=_return_body(d["out_oct"], "2026-10-22")))["receiptno"]
    assert_consistent(C, "returns before close")
    ok(api.post("/api/month-close/close", json={"month": CLOSED}))
    try:
        before = snapshot(C)
        calls = [
            ("purchase return delete", "DELETE", f"/api/inbound-return/receipts/{pr}", None),
            ("sales return delete", "DELETE", f"/api/outbound-return/receipts/{sr}", None),
            ("purchase return create in closed month", "POST", "/api/inbound-return/receipts", _return_body(d["in_oct_unused"], "2026-10-23", qty="1", weight="100")),
            ("sales return create in closed month", "POST", "/api/outbound-return/receipts", _return_body(d["out_oct"], "2026-10-23")),
            ("process batch delete (open + closed)", "POST", "/api/item-process-register/documents/delete", {"processnos": [d["pr_nov"], d["pr_oct"]]}),
            ("inbound delete (used lot)", "DELETE", f"/api/inbound-register/receipts/{d['in_oct']}", None),
        ]
        leaks = []
        for label, method, path, body in calls:
            response = api.call(method, path, json=body)
            detail = response.json().get("detail") if response.headers.get("content-type", "").startswith("application/json") else ""
            if response.status_code < 400:
                leaks.append(f"{label}: {response.status_code} {response.text[:200]}")
            elif label != "inbound delete (used lot)" and "마감" not in str(detail):
                leaks.append(f"{label}: rejected for another reason ({response.status_code} {str(detail)[:200]})")
            if snapshot(C) != before:
                leaks.append(f"{label}: data changed although {response.status_code}")
                before = snapshot(C)
        assert not leaks, "closed month was modified:\n  " + "\n  ".join(leaks)

        # 마감월 매입: 화면이 담당자 칸 · 삭제를 잠그도록 서버가 사유를 준다 · 담당자 수정도 서버가 거부
        doc = ok(api.get(f"/api/inbound-register/receipts/{d['in_oct_unused']}"))["receipt"]
        assert doc["delete_lock_label"] == "월마감 · 수정 불가" and "마감" in (doc["edit_lock"] or ""), doc
        response = api.patch(f"/api/inbound-register/receipts/{d['in_oct_unused']}/manager", json={"manager": "마감후변경"})
        assert response.status_code == 400 and "마감" in response.text
        assert snapshot(C) == before

        # DB 직접 삭제: 마감월 헤더는 트리거가 막는다 (한 줄씩, 실패하면 되돌려짐)
        headers = [("inbound01t", "receiptno", d["in_oct_unused"]), ("inboundreturn01t", "receiptno", pr),
                   ("inoutmove01t", "receiptno", d["mv_oct"]), ("outbound01t", "receiptno", d["out_oct"]),
                   ("outboundreturn01t", "receiptno", sr), ("process01t", "processno", d["pr_oct"]),
                   ("receiptpayment01t", "receiptno", d["rp_oct"]), ("standstock01t", "lineno", d["st_oct"])]
        for table, key, value in headers:
            with pytest.raises(Exception) as error:
                execute(f"DELETE FROM {table} WHERE companyid = %s AND {key} = %s", (C, value))
            assert "마감" in str(error.value), (table, str(error.value)[:200])
        assert snapshot(C) == before
        assert_consistent(C, "delete attempts on closed month")
    finally:
        ok(api.post("/api/month-close/reopen", json={"month": CLOSED}))
    # 마감 취소 뒤에는 삭제 가능 (정리)
    ok(api.delete(f"/api/outbound-return/receipts/{sr}"))
    ok(api.delete(f"/api/inbound-return/receipts/{pr}"))
    assert ok(api.get(f"/api/inbound-register/receipts/{d['in_oct_unused']}"))["receipt"]["edit_lock"] is None
    assert_consistent(C, "returns deleted after reopen")
