"""가공계획 확정 재고 표시 · 막기 · 문구, 임시저장 계획의 원자재 재고 변경 알림 (company T01).

- 확정 계획이 잡은 재고(원판 여러 로트 포함)는 매출 · 재고이동 · 가공 · 매입반품 선택 창에서 '계획확정 PL…' 으로 표시되고,
  저장(메뉴)에서는 SaaS 문구로 막힌다. 기초재고 목록도 표시, 줄 삭제 · 전체 삭제 막힘.
- 임시저장 계획은 재고를 잡지 않는다 → 그 사이 출고 · 재고이동 · 다른 계획 확정이 생기면 목록 · 불러오기에서 stock_issue 로 알린다.
"""
from helpers import create_inbound, create_outbound, inbound_line, ok, outbound_line, rows
from integrity import assert_consistent
from test_20_stock_flows import stand_item, transfer

C = "T01"
OPT = "/api/ai-optimization"
WIDE = {"date_from": "2026-11-01", "date_to": "2026-11-30"}


def _order(api, *, name, thickness, width, length=None, qty="1", weight="1000"):
    item = {"source_product_name": name, "steel_grade": "SS400", "thickness": thickness, "width": width,
            "quantity": qty, "quantity_unit": "EA", "weight_kg": weight}
    if length:
        item["length"] = length
    body = ok(api.post("/api/ai-order/confirmed/manual", json={"header": {"buyer": "매출처A", "order_date": "2026-11-20"}, "items": [item]}))
    orderid = body.get("orderid") or body.get("order", {}).get("orderid")
    ok(api.post(f"/api/ai-order/confirmed/{orderid}/send-to-optimization", json={"linenos": [1]}))
    return [{"orderid": orderid, "lineno": 1}]


def _plan(api, keys, status, raw_id=None, planno=""):
    settings = {"raw_id": raw_id} if raw_id else {}
    result = ok(api.post(f"{OPT}/analyze", json={"keys": keys, "settings": settings}))
    plan = result["plans"][0]
    saved = api.post(f"{OPT}/plans", json={"planno": planno, "keys": keys, "settings": {**settings, "raw_id": result["raw"]["id"]},
                                          "status": status, "plan_id": plan["id"], "expect": plan["signature"]})
    return saved, plan, result


def _cleanup_order(api, keys):
    ok(api.post(f"/api/ai-order/confirmed/{keys[0]['orderid']}/recall-from-optimization", json={"linenos": [1]}))


def _linked(api, path, sourceno, sourceline, **params):
    items = ok(api.get(path, params={"page_size": 100, **params}))["items"]
    row = next(r for r in items if (r.get("sourceno") or r.get("stocksourceno")) == sourceno
               and int(r.get("sourceline") or r.get("stocksourceline")) == sourceline)
    return row.get("linked_orders")


def test_confirmed_sheet_plan_greys_every_lot_and_blocks_with_saas_messages(api):
    inno, (k1, k2) = create_inbound(api, "2026-11-02", lines=[
        inbound_line(itemname="테스트시트", qty="5", weight="1400", thickness="1.2", width="1219", length="2438"),
        inbound_line(itemname="테스트시트", qty="5", weight="1400", thickness="1.2", width="1219", length="2438")])
    keys = _order(api, name="테스트시트", thickness="1.2", width="600", length="1200", qty="30", weight="205")
    saved, plan, _ = _plan(api, keys, "CONFIRMED")
    assert saved.status_code == 200, saved.text
    planno = saved.json()["planno"]
    assert [(lot["sourceline"], lot["use"]) for lot in plan["lots_used"]] == [(1, 5), (2, 3)], "원판 두 로트를 쓰는 계획"

    # 선택 창: 대표 로트(1행)뿐 아니라 2행도 '계획확정'
    for path in ("/api/outbound-register/available-stock", "/api/inoutmove-register/available-stock",
                 "/api/item-process-register/available-stock"):
        for line in (1, 2):
            assert _linked(api, path, inno, line) == planno, (path, line)
    lines = {r["lineno"]: r["block_reason"] for r in ok(api.get(
        "/api/inbound-return/original-lines", params={**WIDE, "receiptno": inno, "only_returnable": False}))["items"]}
    assert lines == {1: f"계획확정 {planno}", 2: f"계획확정 {planno}"}
    assert ok(api.get("/api/inbound-return/original-lines", params={**WIDE, "receiptno": inno}))["total"] == 0

    # 메뉴(저장): SaaS 문구로 막힘
    sale = api.post("/api/outbound-register/receipts", json={"receiptno": "", "receptdate": "2026-11-21", "customcode": "C001",
        "customname": "", "manager": "", "destination": "", "description": "", "is_new": True, "expenses": [],
        "items": [outbound_line(k2, 1, 280)]})
    assert sale.status_code == 400
    assert sale.json()["detail"] == (f"가공계획이 확정된 재고는 사용할 수 없습니다 (재고 {inno}-2 · 계획 {planno}). "
                                     "가공 최적화에서 계획을 취소한 후 다시 시도해 주세요.")
    moved = api.post("/api/inoutmove-register/documents", json={"receiptno": "", "receptdate": "2026-11-21", "fromwarehousecode": "W1",
        "towarehousecode": "W2", "manager": "", "description": "", "items": [
            {"stocksourcetype": k2[0], "stocksourceno": k2[1], "stocksourceline": k2[2], "qty": "1"}]})
    assert moved.status_code == 400 and "가공계획이 확정된 재고는" in moved.text
    ret = api.post("/api/inbound-return/receipts", json={"receptdate": "2026-11-21", "orgreceiptno": inno,
                                                        "items": [{"orglineno": 2, "qty": "1", "weight": "280"}]})
    assert ret.status_code == 400 and "가공계획이 확정된 재고는 반품할 수 없습니다" in ret.text

    # 계획 취소 → 다시 선택 가능
    ok(api.post(f"{OPT}/plans/{planno}/cancel", json={}))
    assert _linked(api, "/api/outbound-register/available-stock", inno, 2) is None
    _cleanup_order(api, keys)
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "sheet plan links cleanup")


def test_opening_stock_held_by_plan_is_marked_and_not_deletable(api):
    before = {r["lineno"] for r in rows("SELECT lineno FROM standstock01t WHERE companyid = %s", (C,))}
    ok(api.post("/api/stock-stand/items", json={"standdate": "2026-11-01", "items": [stand_item(qty="1", weight="5000")]}))
    (lineno,) = [r["lineno"] for r in rows("SELECT lineno FROM standstock01t WHERE companyid = %s", (C,)) if r["lineno"] not in before]
    sourceno = rows("SELECT sourceno FROM currentstock01t WHERE companyid = %s AND sourcetype = 'OPENING' AND sourceline = %s",
                    (C, lineno))[0]["sourceno"]
    keys = _order(api, name="테스트코일", thickness="2.0", width="600", weight="1000")
    saved, _plan_row, _ = _plan(api, keys, "CONFIRMED", raw_id=f"STOCK|OPENING|{sourceno}|{lineno}")
    assert saved.status_code == 200, saved.text
    planno = saved.json()["planno"]
    item = next(r for r in ok(api.get("/api/stock-stand/items", params={"standdate": "2026-11-01"}))["items"] if r["lineno"] == lineno)
    assert item["linked_orders"] == planno and not item["delete_block"]
    one = api.call("DELETE", "/api/stock-stand/items", json={"delete_all": False, "linenos": [lineno]})
    assert one.status_code in (400, 409) and "가공계획이 확정된 재고는 삭제할 수 없습니다" in one.text, one.text
    ok(api.post(f"{OPT}/plans/{planno}/cancel", json={}))
    _cleanup_order(api, keys)
    ok(api.call("DELETE", "/api/stock-stand/items", json={"delete_all": False, "linenos": [lineno]}))
    assert_consistent(C, "opening plan cleanup")


def test_draft_plan_reports_stock_changes(api):
    inno, (k1, k2) = create_inbound(api, "2026-11-02", lines=[
        inbound_line(itemname="테스트시트", qty="5", weight="1400", thickness="1.2", width="1219", length="2438"),
        inbound_line(itemname="테스트시트", qty="5", weight="1400", thickness="1.2", width="1219", length="2438")])
    keys = _order(api, name="테스트시트", thickness="1.2", width="600", length="1200", qty="30", weight="205")
    saved, plan, result = _plan(api, keys, "DRAFT")
    assert saved.status_code == 200, saved.text
    draft = saved.json()["planno"]

    def issue():
        listed = next(p for p in ok(api.get(f"{OPT}/plans", params={"status": "DRAFT"}))["items"] if p["planno"] == draft)
        detail = ok(api.get(f"{OPT}/plans/{draft}"))["header"]
        assert listed["stock_issue"] == detail.get("stock_issue")
        return listed["stock_issue"]

    assert issue() is None
    # 임시저장은 재고를 잡지 않는다 → 매출 가능, 남은 4매 ≥ 필요 3매 → '재고 변경'
    s1 = create_outbound(api, "2026-11-21", [outbound_line(k2, 1, 280)])
    assert issue() == "재고 변경"
    # 더 팔아 2매 < 필요 3매 → '재고 부족'
    s2 = create_outbound(api, "2026-11-21", [outbound_line(k2, 2, 560)])
    assert issue() == "재고 부족"
    # 남은 2매 전부 재고이동 → '재고 없음'
    moved = transfer(api, "2026-11-22", "W1", "W2", [(k2, 2)])["receiptno"]
    assert issue() == "재고 없음"
    # 이 계획으로 확정하면 서버가 다시 계산 → 재고 변경 문구
    confirm = api.post(f"{OPT}/plans", json={"planno": draft, "keys": keys, "settings": {"raw_id": result["raw"]["id"]},
                                             "status": "CONFIRMED", "plan_id": plan["id"], "expect": plan["signature"]})
    assert confirm.status_code == 400
    print("확정 거절 문구:", confirm.json()["detail"])
    assert confirm.json()["detail"] == ("선택한 원자재의 재고가 변경되었습니다 (출고 · 재고이동 · 가공 또는 다른 계획 확정). "
                                        "다시 계산된 원자재 후보를 확인한 후 저장하세요.") \
        or confirm.json()["detail"].startswith("계산 결과가 변경되었습니다 ("), confirm.text
    ok(api.delete(f"/api/inoutmove-register/documents/{moved}"))
    ok(api.delete(f"/api/outbound-register/receipts/{s2}"))
    ok(api.delete(f"/api/outbound-register/receipts/{s1}"))
    assert issue() is None, "되돌리면 알림도 사라진다"

    # 같은 로트로 다른 주문 계획을 먼저 확정 → '계획확정 PL…'
    other = _order(api, name="테스트시트", thickness="1.2", width="600", length="1200", qty="30", weight="205")
    saved2, _p, _r = _plan(api, other, "CONFIRMED")
    assert saved2.status_code == 200, saved2.text
    assert issue() == f"계획확정 {saved2.json()['planno']}"
    ok(api.post(f"{OPT}/plans/{saved2.json()['planno']}/cancel", json={}))
    _cleanup_order(api, other)
    ok(api.post(f"{OPT}/plans/{draft}/cancel", json={}))
    _cleanup_order(api, keys)
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "draft issue cleanup")


def test_coil_draft_reports_shortage_after_partial_sale(api):
    inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(itemcode="I001", itemname="테스트코일", qty="1", weight="5000",
                                                                         thickness="2.0", width="1219", length=None)])
    keys = _order(api, name="테스트코일", thickness="2.0", width="600", weight="1000")
    saved, _plan_row, _ = _plan(api, keys, "DRAFT", raw_id=f"STOCK|INBOUND|{inno}|1")
    draft = saved.json()["planno"]
    sale = create_outbound(api, "2026-11-21", [outbound_line(key, "0.1", 500)])
    listed = next(p for p in ok(api.get(f"{OPT}/plans", params={"status": "DRAFT"}))["items"] if p["planno"] == draft)
    assert listed["stock_issue"] in ("재고 부족", "재고 변경")
    ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
    ok(api.post(f"{OPT}/plans/{draft}/cancel", json={}))
    _cleanup_order(api, keys)
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "coil draft cleanup")
