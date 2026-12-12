"""두 번 눌러 동시에 들어온 저장이 둘 다 저장되지 않는다 (12/12 전체 점검 3번).

  - 휴가 신청: 같은 사람의 신청은 한 줄로 선다 (잠금) → 겹치는 기간 검사가 먼저 저장된 신청을 본다.
  - 기초재고 등록: 화면이 보낸 request_key 가 같으면 두 번째는 거절 (매입 · 매출등록과 같은 방식).
"""
import threading
import time

import db
import security
from helpers import ok, rows, scalar
from services.eapproval import EApproval as eapproval
from test_99_payroll_manual_leave_cancel import ADM, C, EMP, call  # noqa: F401

LEAVE = {"kind": "ANNUAL", "date_from": "2026-12-21", "date_to": "2026-12-22", "reason": "사유"}


def test_leave_submit_waits_for_same_person_and_blocks_overlap(call):
    assert call("PUT", ADM, "/api/eapproval/admin", json={"forms": [{"formcode": "LEAVE", "useyn": True, "line": [ADM]}],
                                                          "year": 2026, "leaves": [{"email": EMP, "granted": 15}]}).status_code == 200
    user = security._load_auth_snapshot(C, EMP)
    results = []

    def submit():
        try:
            results.append(eapproval.submit(user, "LEAVE", dict(LEAVE))["docno"])
        except ValueError as error:
            results.append(error)

    # 같은 사람의 신청 잠금을 다른 연결이 잡고 있으면 신청은 기다린다 (= 동시에 들어온 두 신청이 한 줄로 선다)
    with db.connect() as holder, holder.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"eappr-leave:{C}:{EMP.lower()}",))
        first = threading.Thread(target=submit)
        first.start()
        time.sleep(1.0)
        assert first.is_alive() and not results, "잠금 없이 바로 저장됨"
    first.join(30)
    assert len(results) == 1 and isinstance(results[0], str), results

    # 실제로 동시에 두 번: 하나만 저장, 다른 하나는 겹치는 기간으로 거절
    results.clear()
    threads = [threading.Thread(target=submit) for _ in range(2)]
    LEAVE.update(date_from="2026-12-28", date_to="2026-12-28")
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    saved = [r for r in results if isinstance(r, str)]
    errors = [r for r in results if isinstance(r, ValueError)]
    assert len(saved) == 1 and len(errors) == 1 and "같은 기간에 이미 신청한 휴가" in str(errors[0]), results
    assert scalar("""SELECT COUNT(*) FROM eappr_doc01t WHERE companyid = %s AND created_by = %s AND formcode = 'LEAVE'
                      AND status IN ('PENDING', 'APPROVED') AND content->>'date_from' = '2026-12-28'""", (C, EMP)) == 1


def test_opening_stock_same_request_key_saved_once(api):
    body = {"standdate": "2026-01-01", "request_key": "stand-dup-test-0001", "items": [{
        "standdate": "2026-01-01", "itemcode": "I001", "itemname": "", "materialcode": "", "materialname": "",
        "qty": "1", "qtyunit": "", "weight": "10", "warehousecode": "", "unit": "",
    }]}
    # 기존 기초재고 화면 저장과 같은 값을 쓰기 위해 T01 의 코드를 읽어 채운다
    with db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT itemcode, itemname FROM itemcode01t WHERE companyid = 'T01' AND use_yn = 'Y' ORDER BY itemcode LIMIT 1")
        code, name = cursor.fetchone()
        picks = {}
        for group in ("MATERIAL", "QTY", "WAREHOUSE", "PRICE_UNIT"):
            cursor.execute("""SELECT code, code_name FROM codemaster01t WHERE companyid = 'T01' AND groupcode = %s AND UPPER(use_yn) = 'Y'
                              ORDER BY code LIMIT 1""", (group,))
            picks[group] = cursor.fetchone()
    item = body["items"][0]
    item.update(itemcode=code, itemname=name, materialcode=picks["MATERIAL"][0], materialname=picks["MATERIAL"][1],
                qtyunit=picks["QTY"][0], warehousecode=picks["WAREHOUSE"][0], warehousecodename=picks["WAREHOUSE"][1],
                unit=picks["PRICE_UNIT"][0])
    before = scalar("SELECT COUNT(*) FROM standstock01t WHERE companyid = 'T01'")
    last = scalar("SELECT COALESCE(MAX(lineno), 0) FROM standstock01t WHERE companyid = 'T01'")
    try:
        ok(api.post("/api/stock-stand/items", json=body))
        again = api.post("/api/stock-stand/items", json=body)
        assert again.status_code == 409 and "이미 저장된 요청" in again.json()["detail"], again.text
        assert scalar("SELECT COUNT(*) FROM standstock01t WHERE companyid = 'T01'") == before + 1
        # 키가 다르면 (다른 새 줄) 저장된다, 키가 없으면 예전처럼 검사 없음
        ok(api.post("/api/stock-stand/items", json={**body, "request_key": "stand-dup-test-0002"}))
        assert scalar("SELECT COUNT(*) FROM standstock01t WHERE companyid = 'T01'") == before + 2
    finally:
        made = [r["lineno"] for r in rows("SELECT lineno FROM standstock01t WHERE companyid = 'T01' AND lineno > %s", (last,))]
        if made:
            ok(api.delete("/api/stock-stand/items", json={"linenos": made}))
        with db.connect() as connection, connection.cursor() as cursor:
            cursor.execute("DELETE FROM request_key01t WHERE companyid = 'T01' AND request_key LIKE 'stand-dup-test-%%'")
