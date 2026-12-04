"""재고 원가 이력 > 로트 족보(tree): 원 로트부터 형제 가공품 · 다음 흐름까지 읽기만 하고, 값은 기록 그대로인지."""
from helpers import D, create_inbound, create_outbound, inbound_line, lot, ok, outbound_line, rows, snapshot
from integrity import assert_consistent
from test_20_stock_flows import process_payload, transfer
from test_90_returns import sr

C = "T01"


def _history(api, key):
    return ok(api.get("/api/current-stock/lots/cost-history",
                      params={"sourcetype": key[0], "sourceno": key[1], "sourceline": key[2]}))


def _lots(node, out=None):
    out = [] if out is None else out
    out.append(node)
    for step in node["steps"]:
        for child in step["next"]:
            _lots(child, out)
    return out


def test_lot_flow_tree_follows_all_branches_read_only(api):
    # 매입 10개(1000kg) → 4개 이동(W1→W2) → 이동 재고 4개 가공(가공품 A1 · A2 · B) → A1 일부 판매 → 그 매출 반품
    inno, (src,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", warehouse="W1")])
    moved_no = transfer(api, "2026-11-03", "W1", "W2", [(src, 4)])["receiptno"]
    moved = ("INBOUND", moved_no, 2)
    processno = ok(api.post("/api/item-process-register/documents", json=process_payload(moved)))["processno"]
    products = rows("SELECT sourceline, weight, costamt FROM currentstock01t WHERE companyid = %s AND sourceno = %s ORDER BY sourceline",
                    (C, processno))
    a1 = ("INBOUND", processno, products[0]["sourceline"])
    sale = create_outbound(api, "2026-11-11", [outbound_line(a1, 1, 50)])
    back = sr(api, sale, [(1, 1, 50)])["receiptno"]
    assert_consistent(C, "lot flow setup")

    # 어느 로트에서 열어도 같은 원 로트(매입)부터 그린다 · 지금 보는 로트만 is_this · 읽기만 (DB 그대로)
    before = snapshot(C)
    for key in (src, moved, a1, ("INBOUND", processno, products[2]["sourceline"])):
        trail = _history(api, key)
        tree = trail["tree"]
        assert (tree["receiptno"], tree["lineno"]) == (src[1], src[2])
        assert trail["tree_truncated"] is False
        this = [n for n in _lots(tree) if n["is_this"]]
        assert [(n["receiptno"], n["lineno"]) for n in this] == [(key[1], key[2])]
        # 예전 칸(origin · steps · summary)은 그대로 · 같은 로트의 tree 출고 단계 = steps
        assert trail["summary"]["balanced"]
        assert [(s["receiptno"], s["lineno"]) for s in this[0]["steps"]] == [(s["receiptno"], s["lineno"]) for s in trail["steps"]]
    assert snapshot(C) == before

    tree = _history(api, src)["tree"]
    # 매입 로트: 이동출고 한 단계 → 이동 로트 하나
    assert tree["kind"] == "IN" and D(tree["weight"]) == D(1000)
    assert [s["kind"] for s in tree["steps"]] == ["MOVE_OUT"]
    move_step = tree["steps"][0]
    assert (move_step["receiptno"], move_step["lineno"]) == (moved_no, 1)
    moved_node = move_step["next"][0]
    assert (moved_node["receiptno"], moved_node["lineno"], moved_node["kind"]) == (moved_no, 2, "MOVE_IN")
    # 이동 로트: 가공투입 → 최종 가공품 3개 (중간 단계 A 는 로트가 아니므로 없음) · 형제 모두
    assert [s["kind"] for s in moved_node["steps"]] == ["PROCESS_OUT"]
    kids = moved_node["steps"][0]["next"]
    assert sorted(k["lineno"] for k in kids) == sorted(p["sourceline"] for p in products)
    # 값은 기록 그대로: 가공품 원가 · 중량 = 현재고 원 기록, 합계 = 투입 원가 + 가공비
    for kid in kids:
        stored = next(p for p in products if p["sourceline"] == kid["lineno"])
        assert D(kid["weight"]) == lot(C, ("INBOUND", processno, kid["lineno"]))["originalweight"]
        assert D(kid["costamt"]) == stored["costamt"]   # 판매 전에 읽은 가공품 원가 = 이 로트를 만든 원가
    # A1: 매출 → 매출반품(되돌림) 은 끝 단계 (next 없음)
    a1_node = next(k for k in kids if k["lineno"] == a1[2])
    assert [(s["kind"], s["restore"], s["next"]) for s in a1_node["steps"]] == [("OUT", False, []), ("SAL_RET", True, [])]
    assert a1_node["steps"][1]["receiptno"] == back

    ok(api.delete(f"/api/outbound-return/receipts/{back}"))
    ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
    assert ok(api.post("/api/item-process-register/documents/delete", json={"processnos": [processno]}))
    ok(api.delete(f"/api/inoutmove-register/documents/{moved_no}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "lot flow cleanup")
