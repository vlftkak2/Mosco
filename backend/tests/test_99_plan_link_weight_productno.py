"""AI주문 → 가공최적화 → 재고가공등록 구멍 2 · 4 · 5번 (12/12).

2) 확정 계획이 잡은 원자재를 다른 주문에 연결 → 그 계획 재고가공등록이 막히던 문제
   · 계획확정 재고는 새로 연결 불가 (이미 연결돼 있던 공유 재고는 유지 가능) · 선택 창에 planned_by 표시
   · 반대 방향: 아직 계획되지 않은 다른 주문에 연결된 재고는 최적화 후보에서 빠지고 확정도 거절
4) 계획 전표 저장: 투입중량 · 등분 차수 중량은 계획 그대로 (제품별 중량은 실측 조정 가능)
5) 제품번호: 새로 붙이는 번호는 회사 안 가공품 · 현재고 번호와 겹치면 안 됨 (화면이 미리 받은 번호가 겹치면 다음 번호)
"""
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from helpers import create_inbound, inbound_line, ok, one, rows
from integrity import assert_consistent
from services.ai import AIOrderManage as order_manage, AIOrderOptimization as optimization
from test_20_stock_flows import process_payload

C = "T01"
OPT = "/api/ai-optimization"
ORD = "/api/ai-order/confirmed"
PR = "/api/item-process-register"
T = "2.37"   # 이 파일만 쓰는 두께 → 다른 테스트가 남긴 재고가 후보에 끼지 않는다


def _coil(api, weight="3000", width="1219"):
    inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(itemcode="I001", itemname="테스트코일", qty="1", weight=weight,
                                                                          unitprice="900", thickness=T, width=width, length=None)])
    return inno, key


def _sheets(api, *qtys):
    lines = [inbound_line(itemname="테스트시트", qty=str(q), weight=str(280 * q), thickness=T, width="1219", length="2438") for q in qtys]
    return create_inbound(api, "2026-11-02", lines=lines)


def _order(api, name="테스트코일", width="600", length=None, qty="1", weight="1000", send=True):
    item = {"source_product_name": name, "steel_grade": "SS400", "thickness": T, "width": width, "quantity": qty,
            "quantity_unit": "EA", "weight_kg": weight}
    if length:
        item["length"] = length
    body = ok(api.post(f"{ORD}/manual", json={"header": {"buyer": "매출처A", "order_date": "2026-11-20"}, "items": [item]}))
    orderid = body.get("orderid") or body["order"]["orderid"]
    if send:
        ok(api.post(f"{ORD}/{orderid}/send-to-optimization", json={"linenos": [1]}))
    return orderid


def _link(api, orderid, *keys):
    return api.put(f"{ORD}/{orderid}/items/1/stock-matches",
                   json={"sources": [{"sourcetype": k[0], "sourceno": k[1], "sourceline": k[2]} for k in keys]})


def _sid(key):
    return f"STOCK|{key[0]}|{key[1]}|{key[2]}"


def _analyze(api, orderid, raw_id=None, **settings):
    if raw_id:
        settings["raw_id"] = raw_id
    return ok(api.post(f"{OPT}/analyze", json={"keys": [{"orderid": orderid, "lineno": 1}], "settings": settings}))


def _confirm(api, orderid, result, **settings):
    plan = result["plans"][0]
    return api.post(f"{OPT}/plans", json={"planno": "", "keys": [{"orderid": orderid, "lineno": 1}],
                                         "settings": {**settings, "raw_id": result["raw"]["id"]}, "status": "CONFIRMED",
                                         "plan_id": plan["id"], "expect": plan["signature"]})


def _drop_order(api, orderid):
    api.post(f"{ORD}/{orderid}/recall-from-optimization", json={"linenos": [1]})
    ok(api.call("DELETE", f"{ORD}/{orderid}"))


def _draft(api, planno):
    return ok(api.get(f"{PR}/plans/{planno}/draft"))


def _payload(draft, planno):
    sources = draft["sources"] if draft.get("sources") else [{"stock": draft["stock"], "source": draft["source"], "products": draft["products"]}]
    stock = sources[0]["stock"]
    return {"processdate": "2026-11-21", "customcode": "P001", "customname": "가공처A", "warehousecode": stock["warehousecode"],
            "warehousecodename": stock["warehousecodename"], "manager": "", "description": "", "planno": planno,
            "sources": [{"stocksourcetype": s["stock"]["sourcetype"], "stocksourceno": s["stock"]["sourceno"],
                         "stocksourceline": s["stock"]["sourceline"], "qty": str(s["source"]["qty"]), "weight": str(s["source"]["weight"]),
                         "products": [{"clientid": p["key"], "parent_clientid": p.get("parent"), "processid": p.get("processid") or "7",
                                       "processcodename": p.get("processcodename") or "절단", "productno": None,
                                       "productname": p.get("productname") or "제품", "thickness": p.get("thickness"),
                                       "width": p.get("width"), "length": p.get("length"), "qty": str(p["qty"]),
                                       "qtyunit": p.get("qtyunit") or "EA", "weight": str(p["weight"]),
                                       "lossweight": str(p.get("lossweight") or 0), "unit": "KG", "unitprice": "20",
                                       "description": ""} for p in s["products"]]} for s in sources]}


def _leaves(source):
    parents = {p["parent_clientid"] for p in source["products"] if p.get("parent_clientid")}
    return [p for p in source["products"] if p["clientid"] not in parents]


# ── 2) 계획확정 재고 ↔ 주문 연결 ───────────────────────────────────────────────
def test_plan_held_coil_cannot_be_linked_to_another_order_and_plan_still_registers(api):
    inno, coil = _coil(api)
    a = _order(api)
    planned = _confirm(api, a, _analyze(api, a, _sid(coil)))
    assert planned.status_code == 200, planned.text
    planno = planned.json()["planno"]

    b = _order(api, send=False)
    cands = ok(api.get(f"{ORD}/{b}/items/1/stock-candidates", params={"thickness_from": T, "thickness_to": T, "itemname": ""}))["candidates"]
    row = next(c for c in cands if (c["stocksourceno"], c["stocksourceline"]) == (coil[1], coil[2]))
    assert row["planned_by"] == planno, "선택 창에 계획확정 표시"
    refused = _link(api, b, coil)
    assert refused.status_code == 400 and f"가공계획이 확정된 재고는 연결할 수 없습니다 (재고 {coil[1]}-{coil[2]} · 계획 {planno})" in refused.text
    assert not rows("SELECT 1 FROM aiorder03t WHERE companyid = %s AND orderid = %s", (C, b))

    # 계획은 그대로 재고가공등록 된다 (예전엔 B 연결 때문에 거절)
    saved = ok(api.post(f"{PR}/documents", json=_payload(_draft(api, planno), planno)))
    assert one("SELECT status FROM aiplan01t WHERE companyid = %s AND planno = %s", (C, planno))["status"] == "DONE"
    # 가공등록 뒤에는 계획이 잡은 재고가 아니다 → 남은 코일이 있으면 연결 가능 (원샷이라 코일을 다 써서 재고 없음)
    ok(api.post(f"{PR}/documents/delete", json={"processnos": [saved["processno"]]}))
    ok(api.post(f"{OPT}/plans/{planno}/cancel", json={}))
    assert _link(api, b, coil).status_code == 200, "계획 취소 뒤에는 연결 가능"
    ok(_link(api, b))
    _drop_order(api, a)
    _drop_order(api, b)
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "plan held link")


def test_shared_link_made_before_plan_is_kept(api):
    """A · B 가 같은 코일을 공유 연결 → A 계획 확정 → B 는 기존 연결을 그대로 저장할 수 있다 (새 재고 추가 X)."""
    inno, coil = _coil(api, weight="4000")
    _, coil2 = _coil(api, weight="2000")
    a = _order(api, send=False)
    b = _order(api, send=False)
    ok(_link(api, a, coil))
    ok(_link(api, b, coil))
    ok(api.post(f"{ORD}/{a}/send-to-optimization", json={"linenos": [1]}))
    result = _analyze(api, a, _sid(coil), processmode="PARTIAL", partialweight="2000")
    assert result["raw"]["id"] == _sid(coil) and result["raw"]["linked"], "공유 연결 재고는 후보에 남는다"
    planned = _confirm(api, a, result, processmode="PARTIAL", partialweight="2000")
    assert planned.status_code == 200, planned.text
    planno = planned.json()["planno"]
    assert _link(api, b, coil).status_code == 200, "이미 연결돼 있던 공유 재고는 그대로 저장"
    both = _link(api, b, coil, coil2)
    assert both.status_code == 200, "계획 안 잡힌 재고 추가는 가능"
    cands = ok(api.get(f"{ORD}/{b}/items/1/stock-candidates", params={"thickness_from": T, "thickness_to": T, "itemname": ""}))["candidates"]
    assert next(c for c in cands if c["stocksourceno"] == coil[1])["planned_by"] == planno
    ok(api.post(f"{OPT}/plans/{planno}/cancel", json={}))
    ok(_link(api, b))
    _drop_order(api, a)
    _drop_order(api, b)
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    ok(api.delete(f"/api/inbound-register/receipts/{coil2[1]}"))


def test_stock_linked_to_unplanned_order_is_not_a_candidate_and_cannot_be_confirmed(api, monkeypatch):
    inno, coil = _coil(api)
    b = _order(api, send=False)
    ok(_link(api, b, coil))                  # B(미전송)가 코일을 잡아 둠
    a = _order(api)
    result = _analyze(api, a)
    assert all(c["id"] != _sid(coil) for c in result["candidates"]), "다른 주문에 연결된 재고는 후보에서 빠진다"
    forced = _analyze(api, a, _sid(coil))
    assert not forced.get("raw") or forced["raw"]["id"] != _sid(coil)

    # 확정 저장이 다시 계산한 직후(잠금 전)에 B 가 연결한 경우 (경합): 잠금 안의 확인에서 거절
    ok(_link(api, b))
    before = _analyze(api, a, _sid(coil))
    assert before["raw"]["id"] == _sid(coil)
    real_analyze = optimization.analyze

    def analyze_then_link(*args, **kwargs):
        result = real_analyze(*args, **kwargs)
        order_manage.save_stock_matches(C, b, 1, [SimpleNamespace(sourcetype=coil[0], sourceno=coil[1], sourceline=coil[2])])
        return result
    monkeypatch.setattr(optimization, "analyze", analyze_then_link)
    late = _confirm(api, a, before)
    monkeypatch.setattr(optimization, "analyze", real_analyze)
    assert late.status_code == 400 and f"아직 계획되지 않은 다른 주문({b}-1)에 연결되어 있어 확정할 수 없습니다" in late.text, late.text
    assert not rows("SELECT 1 FROM aiplan01t WHERE companyid = %s AND status = 'CONFIRMED' AND stocksourceno = %s", (C, coil[1]))

    # B 도 함께 담으면 확정 가능 (B 연결 = 담은 품목 연결)
    ok(api.post(f"{ORD}/{b}/send-to-optimization", json={"linenos": [1]}))
    keys = [{"orderid": a, "lineno": 1}, {"orderid": b, "lineno": 1}]
    both = ok(api.post(f"{OPT}/analyze", json={"keys": keys, "settings": {"raw_id": _sid(coil)}}))
    assert both["raw"]["id"] == _sid(coil)
    plan = both["plans"][0]
    saved = api.post(f"{OPT}/plans", json={"planno": "", "keys": keys, "settings": {"raw_id": _sid(coil)}, "status": "CONFIRMED",
                                           "plan_id": plan["id"], "expect": plan["signature"]})
    assert saved.status_code == 200, saved.text
    planno = saved.json()["planno"]
    ok(api.post(f"{PR}/documents", json=_payload(_draft(api, planno), planno)))   # 등록도 막히지 않는다
    processno = one("SELECT processno FROM aiplan01t WHERE companyid = %s AND planno = %s", (C, planno))["processno"]
    ok(api.post(f"{PR}/documents/delete", json={"processnos": [processno]}))
    ok(api.post(f"{OPT}/plans/{planno}/cancel", json={}))
    _drop_order(api, a)
    api.post(f"{ORD}/{b}/recall-from-optimization", json={"linenos": [1]})
    ok(_link(api, b))
    ok(api.call("DELETE", f"{ORD}/{b}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "unplanned link")


def test_sheet_lot_linked_elsewhere_is_left_out_of_plan_lots(api):
    inno, (lot1, lot2) = _sheets(api, 5, 5)
    b = _order(api, name="테스트시트", width="600", length="1200", qty="2", weight="30", send=False)
    ok(_link(api, b, lot2))
    a = _order(api, name="테스트시트", width="600", length="1200", qty="30", weight="205")   # 원판 8매 필요 (로트 2개를 써야 함)
    result = _analyze(api, a)
    for c in result["candidates"]:
        assert all((lot["sourceno"], lot["sourceline"]) != (lot2[1], lot2[2]) for lot in (c.get("lots") or [])), c
    plan = result["plans"][0] if result.get("plans") else None
    if plan and result["raw"]["kind"] == "STOCK":
        assert all(lot["sourceline"] != lot2[2] for lot in plan.get("lots_used") or [])
        refused = _confirm(api, a, result)   # 1로트 5매로는 8매가 모자라 확정 불가
        assert refused.status_code == 400
    ok(_link(api, b))
    _drop_order(api, a)
    ok(api.call("DELETE", f"{ORD}/{b}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


# ── 4) 계획 전표 투입중량 ─────────────────────────────────────────────────────
def _coil_plan(api, **settings):
    inno, coil = _coil(api)
    a = _order(api)
    planned = _confirm(api, a, _analyze(api, a, _sid(coil), **settings), **settings)
    assert planned.status_code == 200, planned.text
    return inno, a, planned.json()["planno"]


def _cleanup_plan(api, inno, orderid, planno):
    ok(api.post(f"{OPT}/plans/{planno}/cancel", json={}))
    _drop_order(api, orderid)
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


def test_coil_plan_input_weight_must_match_plan(api):
    inno, a, planno = _coil_plan(api)
    draft = _draft(api, planno)
    payload = _payload(draft, planno)
    src = payload["sources"][0]
    leaf = _leaves(src)[0]
    # 100kg 덜 투입 (제품 중량도 100kg 줄여 합계는 맞춤) → 거절
    src["weight"] = str(D(src["weight"]) - 100)
    leaf["weight"] = str(D(leaf["weight"]) - 100)
    bad = api.post(f"{PR}/documents", json=payload)
    assert bad.status_code == 400 and f"{planno} 계획의 투입중량은" in bad.text, bad.text
    # 더 투입해도 거절
    payload = _payload(draft, planno)
    src = payload["sources"][0]
    src["weight"] = str(D(src["weight"]) + 1)
    _leaves(src)[0]["weight"] = str(D(_leaves(src)[0]["weight"]) + 1)
    assert api.post(f"{PR}/documents", json=payload).status_code == 400
    assert one("SELECT status FROM aiplan01t WHERE companyid = %s AND planno = %s", (C, planno))["status"] == "CONFIRMED"

    # 제품별 중량은 실측으로 옮길 수 있다 (투입 · 합계 그대로)
    payload = _payload(draft, planno)
    leaves = _leaves(payload["sources"][0])
    assert len(leaves) >= 2
    leaves[0]["weight"] = str(D(leaves[0]["weight"]) - 5)
    leaves[1]["weight"] = str(D(leaves[1]["weight"]) + 5)
    saved = ok(api.post(f"{PR}/documents", json=payload))
    assert one("SELECT status FROM aiplan01t WHERE companyid = %s AND planno = %s", (C, planno))["status"] == "DONE"
    ok(api.post(f"{PR}/documents/delete", json={"processnos": [saved["processno"]]}))
    _cleanup_plan(api, inno, a, planno)
    assert_consistent(C, "coil weight")


def test_split_plan_run_weights_must_match_plan(api):
    inno, a, planno = _coil_plan(api, processmode="SPLIT")
    draft = _draft(api, planno)
    assert draft["runs"] >= 2
    payload = _payload(draft, planno)
    src = payload["sources"][0]
    runs = [p for p in src["products"] if not p.get("parent_clientid")]
    assert len(runs) >= 2
    # 차수 사이로 10kg 옮김 (투입 합계 그대로, 하위 칼 중량도 맞춤) → 거절
    for run, delta in ((runs[0], -10), (runs[1], 10)):
        run["weight"] = str(D(run["weight"]) + delta)
        child = next(p for p in src["products"] if p.get("parent_clientid") == run["clientid"])
        child["weight"] = str(D(child["weight"]) + delta)
    bad = api.post(f"{PR}/documents", json=payload)
    assert bad.status_code == 400 and "등분 차수 중량" in bad.text, bad.text
    saved = ok(api.post(f"{PR}/documents", json=_payload(draft, planno)))   # 계획 그대로는 저장
    ok(api.post(f"{PR}/documents/delete", json={"processnos": [saved["processno"]]}))
    _cleanup_plan(api, inno, a, planno)


def test_sheet_plans_input_weight_must_match_plan(api):
    # 원판 로트
    inno, (lot1, lot2) = _sheets(api, 5, 7)
    a = _order(api, name="테스트시트", width="600", length="1200", qty="30", weight="205")
    planned = _confirm(api, a, _analyze(api, a))
    assert planned.status_code == 200, planned.text
    planno = planned.json()["planno"]
    payload = _payload(_draft(api, planno), planno)
    src = payload["sources"][-1]
    src["weight"] = str(D(src["weight"]) - 50)
    _leaves(src)[0]["weight"] = str(D(_leaves(src)[0]["weight"]) - 50)
    bad = api.post(f"{PR}/documents", json=payload)
    assert bad.status_code == 400 and "투입중량" in bad.text, bad.text
    ok(api.post(f"{OPT}/plans/{planno}/cancel", json={}))
    _drop_order(api, a)
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))

    # 코일 길이 절단: 예전엔 계획보다 '더' 투입하면 통과 → 이제 계획 그대로만
    inno, coil = _coil(api, weight="5000.5")
    a = _order(api, name="테스트코일", width="600", length="1200", qty="20", weight="140")
    planned = _confirm(api, a, _analyze(api, a, _sid(coil)))
    assert planned.status_code == 200, planned.text
    planno = planned.json()["planno"]
    payload = _payload(_draft(api, planno), planno)
    src = payload["sources"][0]
    src["weight"] = str(D(src["weight"]) + 100)
    _leaves(src)[0]["lossweight"] = str(D(_leaves(src)[0]["lossweight"]) + 100)
    bad = api.post(f"{PR}/documents", json=payload)
    assert bad.status_code == 400 and "투입중량" in bad.text, bad.text
    saved = ok(api.post(f"{PR}/documents", json=_payload(_draft(api, planno), planno)))
    ok(api.post(f"{PR}/documents/delete", json={"processnos": [saved["processno"]]}))
    _cleanup_plan(api, inno, a, planno)
    assert_consistent(C, "sheet weights")


# ── 5) 제품번호 ──────────────────────────────────────────────────────────────
def _numbered(src, numbers, **kw):
    payload = process_payload(src, **kw)
    for p in payload["sources"][0]["products"]:
        if p["clientid"] in numbers:
            p["productno"] = numbers[p["clientid"]]
    return payload


def _product_numbers(processno):
    return sorted(r["productname"] for r in rows("""SELECT productname FROM process02t WHERE companyid = %s AND processno = %s
                                                     AND linetype = 'PRODUCT' AND productname IS NOT NULL""", (C, processno)))


def test_typed_duplicate_product_numbers_are_refused(api):
    inno, (src,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", unitprice="1000")])
    # 한 전표 안에서 같은 번호
    same = api.post(f"{PR}/documents", json=_numbered(src, {"A1": "MY-0001", "A2": "my-0001 "}))
    assert same.status_code == 400 and "제품번호 my-0001은 이미 사용 중입니다" in same.text, same.text
    first = ok(api.post(f"{PR}/documents", json=_numbered(src, {"A1": "MY-0001", "A2": "MY-0002", "B": "MY-0003"})))
    assert _product_numbers(first["processno"]) == ["MY-0001", "MY-0002", "MY-0003"]
    # 다른 전표 · 대소문자만 다른 번호
    again = api.post(f"{PR}/documents", json=_numbered(src, {"A1": "my-0002"}, qty="1", weight="100", child_weights=("25", "25")))
    assert again.status_code == 400 and "이미 사용 중" in again.text
    # 매입 재고의 제품번호와 같은 번호도 거절
    stock_no = one("SELECT productname FROM currentstock01t WHERE companyid = %s AND sourceno = %s", (C, src[1]))["productname"]
    if stock_no:
        clash = api.post(f"{PR}/documents", json=_numbered(src, {"A1": stock_no}, qty="1", weight="100", child_weights=("25", "25")))
        assert clash.status_code == 400
    # 전표를 지우면 번호를 다시 쓸 수 있다
    ok(api.post(f"{PR}/documents/delete", json={"processnos": [first["processno"]]}))
    reused = ok(api.post(f"{PR}/documents", json=_numbered(src, {"A1": "MY-0001"})))
    ok(api.post(f"{PR}/documents/delete", json={"processnos": [reused["processno"]]}))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "typed numbers")


def test_prefetched_numbers_that_got_taken_are_renumbered(api):
    inno, (src,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", unitprice="1000")])
    name = one("SELECT COALESCE(productname, itemname) AS n FROM currentstock01t WHERE companyid = %s AND sourceno = %s", (C, src[1]))["n"]
    nxt = lambda: ok(api.post(f"{PR}/product-numbers/next", json={"productdate": "2026-11-10", "source_productname": name}))["productno"]
    n1 = nxt()
    n2 = n1[:-5] + f"{int(n1[-5:]) + 1:05d}"
    # 두 사람이 같은 번호를 미리 받음 → 먼저 저장한 쪽이 그 번호, 나중 쪽은 다음 번호로
    first = ok(api.post(f"{PR}/documents", json=_numbered(src, {"A1": n1, "A2": n2}, qty="2", weight="200", child_weights=("50", "50"))))
    second = ok(api.post(f"{PR}/documents", json=_numbered(src, {"A1": n1, "A2": n2}, qty="2", weight="200", child_weights=("50", "50"))))
    assert first["product_numbers"]["A1"] == n1 and first["product_numbers"]["A2"] == n2
    got = second["product_numbers"]
    assert got["A1"] not in (n1, n2) and got["A2"] not in (n1, n2) and got["A1"] != got["A2"], got
    everything = rows("""SELECT UPPER(BTRIM(productname)) AS n FROM process02t WHERE companyid = %s AND linetype = 'PRODUCT'
                          AND processno IN (%s, %s) AND productname IS NOT NULL""", (C, first["processno"], second["processno"]))
    assert len(everything) == len({r["n"] for r in everything}), "두 전표 제품번호가 모두 다름"
    # 번호를 비우면 서버가 붙이고, 이미 쓴 번호와 겹치지 않는다
    blank = ok(api.post(f"{PR}/documents", json=_numbered(src, {"A1": "", "A2": None}, qty="2", weight="200", child_weights=("50", "50"))))
    assert not {blank["product_numbers"]["A1"], blank["product_numbers"]["A2"]} & {n1, n2, got["A1"], got["A2"]}
    for doc in (blank, second, first):
        ok(api.post(f"{PR}/documents/delete", json={"processnos": [doc["processno"]]}))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "renumber")


def test_transfer_keeps_product_number_and_plan_products_get_unique_numbers(api):
    """재고이동은 같은 제품번호로 새 줄을 만든다 (검사 대상 아님) · 계획 전표 제품번호도 서로 다름."""
    inno, a, planno = _coil_plan(api)
    saved = ok(api.post(f"{PR}/documents", json=_payload(_draft(api, planno), planno)))
    numbers = [n.upper() for n in saved["product_numbers"].values() if n]
    assert numbers and len(numbers) == len(set(numbers))
    ok(api.post(f"{PR}/documents/delete", json={"processnos": [saved["processno"]]}))
    _cleanup_plan(api, inno, a, planno)
