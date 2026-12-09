"""승인 대기 중인 요청에 가공품이 들어 있으면 그 가공전표는 수정 · 삭제할 수 없다 (T04, 12/09).

가공전표를 고쳐 저장하면 가공품 순번이 다시 매겨진다. 매출 요청은 '가공전표 + 순번'으로 재고를 가리키므로
막지 않으면 승인 때 요청한 것과 다른 제품이 매출된다 (재현: 폭 500 요청 → 줄 끼워 넣기 → 폭 700 매출).
"""
from helpers import inbound_line, inbound_payload, lots_of, ok, one, outbound_line, outbound_payload, rows
from integrity import assert_consistent
from test_71_control_full import ADMIN, APPROVER, C, REQ, cancel, pending, reject, req_row, settings, t04  # noqa: F401
from test_72_control_scenarios import OFF, only

PR = "/api/item-process-register"


def coil(api, weight="5000"):
    body = ok(api.put("/api/inbound-register/receipts", APPROVER, json=inbound_payload("2026-11-02", lines=[inbound_line(
        itemcode="I001", itemname="테스트코일", qty="1", weight=weight, unitprice="900", thickness="2.0", width="1219", length=None)])))
    return lots_of(C, body["receiptno"])[0]


def doc(src, products, processno=None, expected=None, qty="1"):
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
        body.update(processno=processno, expected_updated_at=expected)
    return body


def outputs(processno):
    return [(r["sourceline"], int(r["width"]), int(r["weight"])) for r in rows(
        "SELECT sourceline, width, weight FROM currentstock01t WHERE companyid = %s AND sourceno = %s ORDER BY sourceline",
        (C, processno))]


def make_process(api, products=((600, 2000), (500, 3000))):
    src = coil(api)
    processno = ok(api.post(f"{PR}/documents", ADMIN, json=doc(src, list(products))))["processno"]
    return src, processno


def sale_request(api, processno, line, weight):
    key = (one("SELECT sourcetype FROM currentstock01t WHERE companyid = %s AND sourceno = %s AND sourceline = %s",
               (C, processno, line))["sourcetype"], processno, line)
    return pending(ok(api.post("/api/outbound-register/receipts", REQ,
                               json=outbound_payload("2026-11-22", [outbound_line(key, 1, weight)]))))


def header(api, processno):
    return ok(api.get(f"{PR}/documents/{processno}", ADMIN))["header"]


def cleanup(api):
    settings(api, policies=OFF)
    for r in rows("SELECT requestno FROM approval_request01t WHERE companyid = %s AND status = 'PENDING'", (C,)):
        ok(api.post(f"/api/control/requests/{r['requestno']}/force-reject", ADMIN, json={"reason": "정리"}))
    for r in rows("SELECT receiptno FROM outbound01t WHERE companyid = %s ORDER BY receiptno DESC", (C,)):
        ok(api.delete(f"/api/outbound-register/receipts/{r['receiptno']}", APPROVER))
    for r in rows("SELECT processno FROM process01t WHERE companyid = %s ORDER BY processno DESC", (C,)):
        ok(api.post(f"{PR}/documents/delete", ADMIN, json={"processnos": [r["processno"]]}))
    for r in rows("SELECT receiptno FROM inbound01t WHERE companyid = %s ORDER BY receiptno DESC", (C,)):
        ok(api.delete(f"/api/inbound-register/receipts/{r['receiptno']}", APPROVER))
    assert_consistent(C, "cleanup")


def test_pending_sale_blocks_edit_and_delete(api, t04):
    src, pno = make_process(api)
    assert header(api, pno)["can_edit"] is True and not header(api, pno)["delete_lock"]
    settings(api, policies=only(OUTBOUND={"on_create": True}))
    rq = sale_request(api, pno, 3, 3000)          # 폭 500 · 3000kg
    before = outputs(pno)

    h = header(api, pno)
    assert h["can_edit"] is False
    assert h["delete_lock_label"] == "승인 대기 · 삭제 불가"
    assert h["delete_lock"] == "가공품이 승인 대기 중인 요청에 들어 있어 가공전표를 삭제할 수 없습니다. 요청이 승인 · 반려 · 취소된 뒤 다시 시도해 주세요."
    assert h["delete_lock_docs"] == [{"kind": "승인요청", "nos": [rq], "count": 1}]

    # 줄을 앞에 끼워 넣는 수정 (예전엔 통과 → 승인 때 폭 700 매출)
    edit = api.post(f"{PR}/documents", ADMIN, json=doc(src, [(600, 1000), (700, 3000), (500, 1000)], pno, h.get("updated_at")))
    assert edit.status_code == 400
    assert edit.json()["detail"] == (f"{pno} 가공품이 승인 대기 중인 요청({rq})에 들어 있어 가공전표를 수정할 수 없습니다. "
                                     "요청이 승인 · 반려 · 취소된 뒤 다시 시도해 주세요.")
    # 양이 그대로인 수정(가공처 · 비고만)도 막는다
    same = api.post(f"{PR}/documents", ADMIN, json={**doc(src, [(600, 2000), (500, 3000)], pno, h.get("updated_at")), "description": "비고만"})
    assert same.status_code == 400 and "수정할 수 없습니다" in same.text
    deleted = api.post(f"{PR}/documents/delete", ADMIN, json={"processnos": [pno]})
    assert deleted.status_code == 400
    assert deleted.json()["detail"] == (f"{pno} 가공품이 승인 대기 중인 요청({rq})에 들어 있어 가공전표를 삭제할 수 없습니다. "
                                        "요청이 승인 · 반려 · 취소된 뒤 다시 시도해 주세요.")
    assert outputs(pno) == before

    # 승인하면 요청한 그 제품(폭 500)이 팔린다 → 이후엔 '매출 사용'으로 막힘
    ok(api.post(f"/api/control/requests/{rq}/approve", APPROVER))
    sold = one("SELECT d.stocksourceline, d.width, d.weight FROM outbound02t d WHERE d.companyid = %s", (C,))
    assert (sold["stocksourceline"], int(sold["width"]), int(sold["weight"])) == (3, 500, 3000)
    h = header(api, pno)
    assert h["can_edit"] is False and h["delete_lock_label"] == "매출 사용 · 삭제 불가"
    assert_consistent(C, "approved")
    cleanup(api)


def test_reject_or_cancel_unlocks(api, t04):
    src, pno = make_process(api)
    settings(api, policies=only(OUTBOUND={"on_create": True}))
    rq = sale_request(api, pno, 2, 2000)
    assert header(api, pno)["can_edit"] is False
    reject(api, rq)
    h = header(api, pno)
    assert h["can_edit"] is True and not h["delete_lock"]
    rq2 = sale_request(api, pno, 3, 3000)
    assert header(api, pno)["delete_lock_docs"][0]["nos"] == [rq2]
    cancel(api, rq2)
    h = header(api, pno)
    assert h["can_edit"] is True
    ok(api.post(f"{PR}/documents", ADMIN, json=doc(src, [(600, 1000), (700, 3000), (500, 1000)], pno, h.get("updated_at"))))
    assert outputs(pno) == [(2, 600, 1000), (3, 700, 3000), (4, 500, 1000)]
    assert_consistent(C, "unlocked edit")
    cleanup(api)


def test_two_requests_listed_and_other_document_free(api, t04):
    src, pno = make_process(api)
    src2, other = make_process(api, products=((400, 5000),))
    settings(api, policies=only(OUTBOUND={"on_create": True}))
    r1 = sale_request(api, pno, 2, 2000)
    r2 = sale_request(api, pno, 3, 3000)
    h = header(api, pno)
    assert h["delete_lock_docs"] == [{"kind": "승인요청", "nos": sorted([r1, r2]), "count": 2}]
    edit = api.post(f"{PR}/documents", ADMIN, json=doc(src, [(600, 2000), (500, 3000)], pno, h.get("updated_at")))
    assert edit.status_code == 400 and f"요청({', '.join(sorted([r1, r2]))})" in edit.text
    # 요청이 없는 다른 가공전표는 그대로 수정 · 삭제 가능
    h2 = header(api, other)
    assert h2["can_edit"] is True and not h2["delete_lock"]
    ok(api.post(f"{PR}/documents", ADMIN, json=doc(src2, [(300, 2500), (300, 2500)], other, h2.get("updated_at"))))
    ok(api.post(f"{PR}/documents/delete", ADMIN, json={"processnos": [other]}))
    cleanup(api)


def test_reserved_raw_material_does_not_lock_document(api, t04):
    """원소재(코일) 쪽 예약은 순번이 바뀌지 않으므로 전표 수정을 막지 않는다 — 양을 줄이는 수정만 DB 검사로 막힌다."""
    src = coil(api, weight="6000")
    pno = ok(api.post(f"{PR}/documents", ADMIN, json=doc(src, [(600, 2000), (500, 2000)], qty="0")))["processno"]   # 2000kg 남음
    settings(api, policies=only(OUTBOUND={"on_create": True}))
    rq = pending(ok(api.post("/api/outbound-register/receipts", REQ,
                             json=outbound_payload("2026-11-22", [outbound_line(src, 1, 2000)]))))
    h = header(api, pno)
    assert h["can_edit"] is True and not h["delete_lock"]
    ok(api.post(f"{PR}/documents", ADMIN, json=doc(src, [(600, 2500), (500, 1500)], pno, h.get("updated_at"), qty="0")))
    more = api.post(f"{PR}/documents", ADMIN, json=doc(src, [(600, 3000), (500, 2000)], pno, header(api, pno).get("updated_at"), qty="0"))
    assert more.status_code == 400 and rq in more.text, more.text
    assert req_row(rq)["status"] == "PENDING"
    assert_consistent(C, "raw reserved")
    cleanup(api)


def test_edit_and_request_at_the_same_time(api, t04):
    """수정 저장과 매출 요청이 동시에 와도, 남은 요청은 늘 요청한 그 제품(폭 500)을 가리킨다."""
    import threading

    outcomes = []
    for round_no in range(6):
        src, pno = make_process(api)
        settings(api, policies=only(OUTBOUND={"on_create": True}))
        key = (one("SELECT sourcetype FROM currentstock01t WHERE companyid = %s AND sourceno = %s AND sourceline = 3",
                   (C, pno))["sourcetype"], pno, 3)
        h = header(api, pno)
        barrier = threading.Barrier(2)
        out = {}

        def do_edit():
            barrier.wait()
            out["edit"] = api.post(f"{PR}/documents", ADMIN, json=doc(src, [(600, 1000), (700, 3000), (500, 1000)], pno, h.get("updated_at")))

        def do_request():
            barrier.wait()
            out["req"] = api.post("/api/outbound-register/receipts", REQ,
                                  json=outbound_payload("2026-11-22", [outbound_line(key, 1, 3000)]))

        threads = [threading.Thread(target=do_edit), threading.Thread(target=do_request)]
        [t.start() for t in threads]
        [t.join(60) for t in threads]
        edit, req = out["edit"], out["req"]
        requested = req.status_code == 200 and req.json().get("pending_approval")
        if edit.status_code == 400:
            # 요청이 먼저 → 수정은 막히고 요청은 폭 500 그대로
            assert "승인 대기 중인 요청" in edit.text and requested, (edit.text, req.text)
            assert outputs(pno)[1] == (3, 500, 3000)
        else:
            # 수정이 먼저 → 요청은 (수정 뒤 재고를 보고) 거절되거나, 수정 뒤의 3번 줄을 보고 만들어진다
            assert edit.status_code == 200, edit.text
            assert req.status_code in (200, 400), req.text
            assert outputs(pno) == [(2, 600, 1000), (3, 700, 3000), (4, 500, 1000)]
        for r in rows("SELECT requestno, reservations FROM approval_request01t WHERE companyid = %s AND status = 'PENDING'", (C,)):
            for res in r["reservations"]:
                line = one("SELECT width, weight FROM currentstock01t WHERE companyid = %s AND sourceno = %s AND sourceline = %s",
                           (C, res["sourceno"], res["sourceline"]))
                assert line and line["weight"] >= float(res["weight"]), (round_no, r["requestno"], res, outputs(pno))
        outcomes.append((edit.status_code, req.status_code))
        assert_consistent(C, f"race {round_no}")
        cleanup(api)
    print("동시 처리 결과 (수정, 요청):", outcomes)
