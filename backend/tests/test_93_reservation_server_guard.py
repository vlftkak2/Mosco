"""승인 대기 예약 재고를 서버가 막는지 (company T01, 2026-12-12).

매출 승인요청이 예약한 재고(로트)는 재고 선택창에서 통째로 빠진다. 열어 둔 선택창 · 직접 호출로 저장해도
가공 · 재고이동 · 주문 재고 연결 · 가공계획 확정 · 기초재고 줄 삭제가 서버에서 막혀야 한다 (남은 양 안에서 조금만 써도).
예약은 승인 대기 요청 행을 직접 넣어 만든다 (T01 은 승인 통제가 꺼진 회사라 AI 주문 · 계획 도구를 그대로 쓸 수 있다).
"""
import json
import uuid
from contextlib import contextmanager

from helpers import create_inbound, execute, inbound_line, ok, rows, snapshot
from integrity import assert_consistent
from test_20_stock_flows import process_payload, stand_item, transfer
from test_92_plan_stock_links import OPT, _cleanup_order, _order

C = "T01"


@contextmanager
def reserved(*keys, qty="1", weight="1"):
    requestno = "RSV-" + uuid.uuid4().hex[:10].upper()
    execute(
        """INSERT INTO approval_request01t (companyid, requestno, target, action, op, payload, reservations, status)
           VALUES (%s, %s, 'OUTBOUND', 'CREATE', 'CREATE', '{}'::jsonb, %s::jsonb, 'PENDING')""",
        (C, requestno, json.dumps([{"sourcetype": k[0], "sourceno": k[1], "sourceline": k[2], "qty": qty, "weight": weight}
                                   for k in keys])))
    try:
        yield requestno
    finally:
        execute("DELETE FROM approval_request01t WHERE companyid = %s AND requestno = %s", (C, requestno))


def blocked(response, requestno):
    assert response.status_code in (400, 409), (response.status_code, response.text[:300])   # 기초재고 삭제는 409
    assert "예약" in response.text and requestno in response.text, response.text[:300]


def test_transfer_and_process_cannot_use_reserved_lot(api):
    inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", warehouse="W1")])
    with reserved(key, qty="6", weight="600") as requestno:
        before = snapshot(C)
        # 남은 4개 안에서 1개만 옮겨도 막힘 (선택창과 같은 규칙: 로트 전체)
        blocked(api.post("/api/inoutmove-register/documents", json={
            "receiptno": "", "receptdate": "2026-11-03", "fromwarehousecode": "W1", "towarehousecode": "W2",
            "manager": "", "description": "",
            "items": [{"stocksourcetype": key[0], "stocksourceno": key[1], "stocksourceline": key[2], "qty": "1"}]}), requestno)
        blocked(api.post("/api/item-process-register/documents", json=process_payload(key, processdate="2026-11-10")), requestno)
        assert snapshot(C) == before, "막힌 저장은 아무것도 바꾸지 않는다"
    # 예약이 풀리면 같은 저장이 된다
    moved_no = transfer(api, "2026-11-03", "W1", "W2", [(key, 1)])["receiptno"]
    ok(api.delete(f"/api/inoutmove-register/documents/{moved_no}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "reservation guard: transfer/process")


def test_order_stock_link_cannot_use_reserved_lot(api):
    inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000")])
    body = ok(api.post("/api/ai-order/confirmed/manual", json={"header": {"buyer": "매출처A", "order_date": "2026-11-20"}, "items": [
        {"source_product_name": "테스트시트", "steel_grade": "SS400", "thickness": "1.2", "width": "600", "length": "1200",
         "quantity": "1", "quantity_unit": "EA", "weight_kg": "10"}]}))
    orderid = body.get("orderid") or body.get("order", {}).get("orderid")
    path = f"/api/ai-order/confirmed/{orderid}/items/1/stock-matches"
    source = {"sourcetype": key[0], "sourceno": key[1], "sourceline": key[2]}
    with reserved(key) as requestno:
        blocked(api.put(path, json={"sources": [source]}), requestno)
        assert rows("SELECT 1 FROM aiorder03t WHERE companyid = %s AND orderid = %s", (C, orderid)) == []
        ok(api.put(path, json={"sources": []}))   # 연결 초기화는 예약과 상관없이 된다
    ok(api.put(path, json={"sources": [source]}))
    ok(api.put(path, json={"sources": []}))
    ok(api.delete(f"/api/ai-order/confirmed/{orderid}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


def test_plan_confirm_and_opening_delete_cannot_use_reserved_lot(api):
    before = {r["lineno"] for r in rows("SELECT lineno FROM standstock01t WHERE companyid = %s", (C,))}
    ok(api.post("/api/stock-stand/items", json={"standdate": "2026-11-01", "items": [stand_item(qty="1", weight="5000")]}))
    (lineno,) = [r["lineno"] for r in rows("SELECT lineno FROM standstock01t WHERE companyid = %s", (C,)) if r["lineno"] not in before]
    sourceno = rows("SELECT sourceno FROM currentstock01t WHERE companyid = %s AND sourcetype = 'OPENING' AND sourceline = %s",
                    (C, lineno))[0]["sourceno"]
    key = ("OPENING", sourceno, lineno)
    keys = _order(api, name="테스트코일", thickness="2.0", width="600", weight="1000")
    raw_id = f"STOCK|OPENING|{sourceno}|{lineno}"
    result = ok(api.post(f"{OPT}/analyze", json={"keys": keys, "settings": {"raw_id": raw_id}}))   # 예약 전에 계산해 둔 화면
    plan = result["plans"][0]
    with reserved(key) as requestno:
        saved = api.post(f"{OPT}/plans", json={"planno": "", "keys": keys, "settings": {"raw_id": result["raw"]["id"]},
                                              "status": "CONFIRMED", "plan_id": plan["id"], "expect": plan["signature"]})
        assert saved.status_code == 400, saved.text[:300]   # 다시 계산에서 빠지거나(재고 바뀜) 예약 검사에서 막힌다
        assert rows("SELECT 1 FROM aiplan01t WHERE companyid = %s AND status = 'CONFIRMED' AND stocksourceno = %s",
                    (C, sourceno)) == []
        blocked(api.call("DELETE", "/api/stock-stand/items", json={"delete_all": False, "linenos": [lineno]}), requestno)
    _cleanup_order(api, keys)
    ok(api.call("DELETE", "/api/stock-stand/items", json={"delete_all": False, "linenos": [lineno]}))
    assert_consistent(C, "reservation guard: plan/opening")
