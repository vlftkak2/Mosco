"""저장된 가공전표는 수정하지 않고, 승인 대기 중인 요청에 가공품이 들어 있으면 삭제도 막는다 (T04, 12/09).

매출 요청은 '가공전표 + 순번'으로 재고를 가리킨다. 예전엔 서버가 가공전표 수정을 받아 줘서 순번이 다시 매겨지면
승인 때 요청과 다른 제품이 매출됐다 (재현: 폭 500 요청 → 줄 끼워 넣기 수정 → 폭 700 매출).
"""
import threading

from helpers import inbound_line, inbound_payload, lots_of, ok, one, outbound_line, outbound_payload, rows, snapshot
from integrity import assert_consistent
from test_71_control_full import ADMIN, APPROVER, C, REQ, cancel, pending, reject, req_row, settings, t04  # noqa: F401
from test_72_control_scenarios import OFF, only

PR = "/api/item-process-register"
EDIT_REFUSED = "저장된 가공전표는 수정할 수 없습니다."


def coil(api, weight="5000"):
    body = ok(api.put("/api/inbound-register/receipts", APPROVER, json=inbound_payload("2026-11-02", lines=[inbound_line(
        itemcode="I001", itemname="테스트코일", qty="1", weight=weight, unitprice="900", thickness="2.0", width="1219", length=None)])))
    return lots_of(C, body["receiptno"])[0]


def doc(src, products, processno=None, qty="1"):
    """products = [(폭, 중량)] — 모두 원소재 바로 아래 최종 가공품."""
    body = {"processdate": "2026-11-21", "customcode": "V001", "customname": "매입처A", "warehousecode": "W1",
            "warehousecodename": "본사창고", "manager": "", "description": "",
            "sources": [{"stocksourcetype": src[0], "stocksourceno": src[1], "stocksourceline": src[2], "qty": qty,
                         "weight": str(sum(w for _, w in products)),
                         "products": [{"clientid": f"p{i}", "parent_clientid": None, "processid": "1", "processcodename": "등분",
                                       "productname": f"제품{width}", "thickness": "2.0", "width": str(width), "length": None,
                                       "qty": "1", "qtyunit": "1", "weight": str(w), "lossweight": "0", "unit": "KG",
                                       "unitprice": "10", "description": ""} for i, (width, w) in enumerate(products)]}]}
    if processno:
        body["processno"] = processno
    return body


def outputs(processno):
    return [(r["sourceline"], int(r["width"]), int(r["weight"])) for r in rows(
        "SELECT sourceline, width, weight FROM currentstock01t WHERE companyid = %s AND sourceno = %s ORDER BY sourceline",
        (C, processno))]


def make_process(api, products=((600, 2000), (500, 3000))):
    src = coil(api)
    processno = ok(api.post(f"{PR}/documents", ADMIN, json=doc(src, list(products))))["processno"]
    return src, processno


def product_key(processno, line):
    return (one("SELECT sourcetype FROM currentstock01t WHERE companyid = %s AND sourceno = %s AND sourceline = %s",
                (C, processno, line))["sourcetype"], processno, line)


def sale_request(api, processno, line, weight):
    return pending(ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload(
        "2026-11-22", [outbound_line(product_key(processno, line), 1, weight)]))))


def header(api, processno):
    return ok(api.get(f"{PR}/documents/{processno}", ADMIN))["header"]


def delete(api, processno):
    return api.post(f"{PR}/documents/delete", ADMIN, json={"processnos": [processno]})


def cleanup(api):
    settings(api, policies=OFF)
    for r in rows("SELECT requestno FROM approval_request01t WHERE companyid = %s AND status = 'PENDING'", (C,)):
        ok(api.post(f"/api/control/requests/{r['requestno']}/force-reject", ADMIN, json={"reason": "정리"}))
    for r in rows("SELECT receiptno FROM outbound01t WHERE companyid = %s ORDER BY receiptno DESC", (C,)):
        ok(api.delete(f"/api/outbound-register/receipts/{r['receiptno']}", APPROVER))
    for r in rows("SELECT processno FROM process01t WHERE companyid = %s ORDER BY processno DESC", (C,)):
        ok(delete(api, r["processno"]))
    for r in rows("SELECT receiptno FROM inbound01t WHERE companyid = %s ORDER BY receiptno DESC", (C,)):
        ok(api.delete(f"/api/inbound-register/receipts/{r['receiptno']}", APPROVER))
    assert_consistent(C, "cleanup")


def test_saved_document_edit_refused_even_with_pending_sale(api, t04):
    src, pno = make_process(api)
    settings(api, policies=only(OUTBOUND={"on_create": True}))
    rq = sale_request(api, pno, 3, 3000)          # 폭 500 · 3000kg
    before = snapshot(C)
    # 줄 끼워 넣기 · 같은 내용 · 비고만 — 모두 거절, 자료 그대로
    for body in (doc(src, [(600, 1000), (700, 3000), (500, 1000)], pno), doc(src, [(600, 2000), (500, 3000)], pno),
                 {**doc(src, [(600, 2000), (500, 3000)], pno), "description": "비고만"}):
        response = api.post(f"{PR}/documents", ADMIN, json=body)
        assert response.status_code == 400 and response.json()["detail"] == EDIT_REFUSED, response.text
    assert snapshot(C) == before and outputs(pno) == [(2, 600, 2000), (3, 500, 3000)]
    # 승인하면 요청한 그 제품(폭 500)이 팔린다
    ok(api.post(f"/api/control/requests/{rq}/approve", APPROVER))
    sold = one("SELECT stocksourceline, width, weight FROM outbound02t WHERE companyid = %s", (C,))
    assert (sold["stocksourceline"], int(sold["width"]), int(sold["weight"])) == (3, 500, 3000)
    assert header(api, pno)["delete_lock_label"] == "매출 사용 · 삭제 불가"
    assert_consistent(C, "approved")
    cleanup(api)


def test_pending_sale_blocks_delete(api, t04):
    src, pno = make_process(api)
    h = header(api, pno)
    assert not h["delete_lock"] and "can_edit" not in h
    settings(api, policies=only(OUTBOUND={"on_create": True}))
    rq = sale_request(api, pno, 3, 3000)
    h = header(api, pno)
    assert h["delete_lock_label"] == "승인 대기 · 삭제 불가"
    assert h["delete_lock"] == "승인 대기 중인 요청이 있어 가공전표를 삭제할 수 없습니다."
    assert h["delete_lock_docs"] == [{"kind": "승인요청", "nos": [rq], "count": 1}]
    before = snapshot(C)
    response = delete(api, pno)
    assert response.status_code == 400
    assert response.json()["detail"] == f"{pno}은 승인 대기 중인 요청({rq})이 있어 삭제할 수 없습니다."
    assert snapshot(C) == before
    # 여러 건 한 번에 삭제: 하나라도 막히면 아무것도 지우지 않는다
    _, free = make_process(api, products=((400, 5000),))
    before = snapshot(C)
    both = api.post(f"{PR}/documents/delete", ADMIN, json={"processnos": [free, pno]})
    assert both.status_code == 400 and pno in both.text and snapshot(C) == before
    ok(delete(api, free))
    cleanup(api)


def test_reject_or_cancel_unlocks_delete(api, t04):
    src, pno = make_process(api)
    settings(api, policies=only(OUTBOUND={"on_create": True}))
    rq = sale_request(api, pno, 2, 2000)
    assert header(api, pno)["delete_lock_label"] == "승인 대기 · 삭제 불가"
    reject(api, rq)
    assert not header(api, pno)["delete_lock"]
    rq2 = sale_request(api, pno, 3, 3000)
    assert header(api, pno)["delete_lock_docs"][0]["nos"] == [rq2]
    cancel(api, rq2)
    assert not header(api, pno)["delete_lock"]
    # 지우고 다시 등록 (= 예전 '수정')
    ok(delete(api, pno))
    raw = one("SELECT qty, weight FROM currentstock01t WHERE companyid = %s AND sourcetype = %s AND sourceno = %s AND sourceline = %s",
              (C, *src))
    assert (int(raw["qty"]), int(raw["weight"])) == (1, 5000)
    again = ok(api.post(f"{PR}/documents", ADMIN, json=doc(src, [(600, 1000), (700, 3000), (500, 1000)])))["processno"]
    assert outputs(again) == [(2, 600, 1000), (3, 700, 3000), (4, 500, 1000)]
    assert_consistent(C, "re-registered")
    cleanup(api)


def test_two_requests_listed(api, t04):
    src, pno = make_process(api)
    settings(api, policies=only(OUTBOUND={"on_create": True}))
    r1 = sale_request(api, pno, 2, 2000)
    r2 = sale_request(api, pno, 3, 3000)
    assert header(api, pno)["delete_lock_docs"] == [{"kind": "승인요청", "nos": sorted([r1, r2]), "count": 2}]
    response = delete(api, pno)
    assert response.status_code == 400 and f"요청({', '.join(sorted([r1, r2]))})" in response.text
    cleanup(api)


def test_reserved_raw_material_does_not_lock_delete(api, t04):
    """원소재(코일) 쪽 예약은 가공전표 삭제를 막지 않는다 — 삭제는 코일을 되돌려 늘리기만 한다."""
    src = coil(api, weight="6000")
    pno = ok(api.post(f"{PR}/documents", ADMIN, json=doc(src, [(600, 2000), (500, 2000)], qty="0")))["processno"]   # 2000kg 남음
    settings(api, policies=only(OUTBOUND={"on_create": True}))
    rq = pending(ok(api.post("/api/outbound-register/receipts", REQ,
                             json=outbound_payload("2026-11-22", [outbound_line(src, 1, 2000)]))))
    assert not header(api, pno)["delete_lock"]
    ok(delete(api, pno))
    assert req_row(rq)["status"] == "PENDING"
    # 코일이 6000kg 으로 돌아와 '남은 코일 전부(1개 · 2000kg)' 요청은 승인 때 매출 규칙에 걸린다 → 저장 없이 대기로 남고 사유를 보여 준다
    before = snapshot(C)
    refused = api.post(f"/api/control/requests/{rq}/approve", APPROVER)
    assert refused.status_code == 400 and "중량 4,000.000이 남아" in refused.text, refused.text
    assert req_row(rq)["status"] == "PENDING" and snapshot(C) == before
    reject(api, rq)
    assert_consistent(C, "raw reserved")
    cleanup(api)


def test_delete_and_request_at_the_same_time(api, t04):
    """가공 삭제와 그 가공품 매출 요청이 동시에 와도 한쪽만 된다 (요청이 남으면 전표도 남고, 전표가 지워지면 요청은 거절)."""
    outcomes = []
    for round_no in range(8):
        src, pno = make_process(api)
        settings(api, policies=only(OUTBOUND={"on_create": True}))
        key = product_key(pno, 3)
        barrier = threading.Barrier(2)
        out = {}

        def do_delete():
            barrier.wait()
            out["delete"] = delete(api, pno)

        def do_request():
            barrier.wait()
            out["req"] = api.post("/api/outbound-register/receipts", REQ,
                                  json=outbound_payload("2026-11-22", [outbound_line(key, 1, 3000)]))

        threads = [threading.Thread(target=do_delete), threading.Thread(target=do_request)]
        [t.start() for t in threads]
        [t.join(60) for t in threads]
        deleted, req = out["delete"], out["req"]
        requested = req.status_code == 200 and req.json().get("pending_approval")
        if deleted.status_code == 200:
            assert not requested and req.status_code == 400, (round_no, req.text)
            assert not outputs(pno)
        else:
            assert deleted.status_code == 400 and "승인 대기 중인 요청(" in deleted.text and requested, (deleted.text, req.text)
            assert outputs(pno) == [(2, 600, 2000), (3, 500, 3000)]
        assert not rows("""SELECT 1 FROM approval_request01t q CROSS JOIN LATERAL jsonb_to_recordset(q.reservations)
                               AS r(sourcetype varchar, sourceno varchar, sourceline integer)
                           WHERE q.companyid = %s AND q.status = 'PENDING' AND NOT EXISTS (
                               SELECT 1 FROM currentstock01t s WHERE s.companyid = q.companyid AND s.sourcetype = r.sourcetype
                                 AND s.sourceno = r.sourceno AND s.sourceline = r.sourceline)""", (C,)), "요청이 없는 재고를 가리킴"
        outcomes.append((deleted.status_code, req.status_code))
        assert_consistent(C, f"race {round_no}")
        cleanup(api)
    print("동시 처리 결과 (삭제, 요청):", outcomes)
