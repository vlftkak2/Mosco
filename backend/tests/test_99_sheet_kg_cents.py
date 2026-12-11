"""시트(원판 · 코일 길이 절단) 생산 · 로스 kg = 소수 둘째 자리, 로스는 0 이상 (12/09).

예전: 투입이 정수 kg 면 품목마다 kg 정수로 반올림 → 올림이 겹치면 생산 합계 > 투입 → 로스 -1kg
      → 계획은 확정되지만 재고가공등록 저장이 거절됨 (로스는 0 이상만).
지금: 늘 0.01kg 로 반올림하고, 합계가 투입을 넘으면 넘친 0.01kg 씩을 많이 올림된 품목부터 뺀다.

1) 계산 함수: 예시 · 경계 · 무작위 대량 (생산 + 로스 = 투입, 로스 ≥ 0, 이론과의 차이 ≤ 0.01)
2) 실제 흐름 (T01): 예전 규칙이면 로스가 마이너스였을 원판 로트로 주문 → 계획 확정 → 재고가공등록 → 매출 → 역순 삭제
3) 원판 두 로트 · 일부 매수 투입(투입 소수 둘째 자리), 이론보다 가벼운 원판(로스 0), 코일 길이 절단(전량 · 일부)
   각 흐름에서 ④ 결과 kg = 재고가공등록 초안 kg = 저장된 가공품 재고 kg
"""
import math
import random
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal as D

import pytest

from helpers import create_inbound, create_outbound, execute, inbound_line, ok, one, outbound_line, rows
from integrity import assert_consistent
from services.ai import sheet_alloc as SA

C = "T01"
OPT = "/api/ai-optimization"
PR = "/api/item-process-register"
T = "1.37"   # 다른 테스트가 남긴 원판(1.2T)과 겹치지 않는 두께 → 이 파일이 만든 로트만 계획에 쓰인다
CENT = D("0.01")


# ── 1) 계산 함수 ─────────────────────────────────────────────────────────────
def check_split(input_kg, theory):
    input_kg = D(str(input_kg))
    theory = [D(str(t)) for t in theory]
    prods, losses = SA.int_split(input_kg, theory)
    assert len(prods) == len(losses) == len(theory)
    assert sum(prods) + sum(losses) == input_kg, (input_kg, theory, prods, losses)
    assert all(x >= 0 for x in prods) and all(x >= 0 for x in losses), (input_kg, theory, prods, losses)
    # 투입의 소수 셋째 자리 끝수는 첫 줄이 갖는다 → 둘째 줄부터는 0.01 단위
    for x in prods[1:] + losses[1:]:
        assert x == x.quantize(CENT), (x, input_kg, theory)
    if sum(theory) <= input_kg:
        for p, t in zip(prods, theory):
            assert abs(p - t) <= CENT, (p, t, input_kg, theory)     # 이론과 0.01kg 이내
    else:
        assert sum(losses) == 0 and sum(prods) == input_kg          # 이론이 더 무거우면 투입을 나누고 로스 0
    return prods, losses


def old_rule(input_kg, theory):
    """예전 규칙 (투입이 정수면 kg 정수 반올림) — 회귀 확인용."""
    input_kg = D(str(input_kg))
    theory = [D(str(t)) for t in theory]
    if sum(theory) > input_kg:
        return None
    step = D(1) if input_kg == input_kg.to_integral_value() else CENT
    prods = [t.quantize(step, rounding=ROUND_HALF_UP) for t in theory]
    return input_kg - sum(prods)


def test_reported_examples():
    prods, losses = check_split(234, [77.6, 77.6, 78.5])
    assert prods == [D("77.60"), D("77.60"), D("78.50")] and sum(losses) == D("0.30")
    assert old_rule(234, [77.6, 77.6, 78.5]) == D(-1)                       # 예전: 로스 -1kg
    prods, losses = check_split("100.01", ["33.335"] * 3)
    assert sorted(prods) == [D("33.33"), D("33.34"), D("33.34")] and sum(losses) == 0
    assert old_rule("100.01", ["33.335"] * 3) == D("-0.01")                 # 예전: 로스 -0.01kg


def test_edge_cases():
    assert SA.int_split(100, []) == ([], [])
    check_split(100, [100])                        # 이론 = 투입 → 로스 0
    check_split(0, [0])
    check_split(10, [0, 0, 0])                     # 이론 0 (나눌 기준 없음)
    check_split("100.005", ["33.335"] * 3)         # 투입 소수 셋째 자리
    check_split("99.999", [100, 50])               # 이론 > 투입 → 비율 배부, 로스 0
    check_split("0.02", ["0.005", "0.005", "0.005"])   # 아주 작은 품목 (반올림 0.01 → 넘침 보정)
    check_split(1, ["0.004"] * 5)                  # 0.00 으로 내려가는 품목
    check_split("7800", ["2599.995"] * 3)          # 올림 3번 겹침
    check_split("12345.678", ["1234.5675"] * 10)


@pytest.mark.parametrize("seed", range(4))
def test_random_property(seed):
    rnd = random.Random(seed)
    for _ in range(8000):
        n = rnd.randint(1, 12)
        theory = [D(str(round(rnd.uniform(0.001, 3000), rnd.choice((2, 3, 4, 6))))) for _ in range(n)]
        total = sum(theory)
        kind = rnd.random()
        if kind < 0.35:      # 투입이 이론 합계에 아주 가깝게 (넘침 보정이 일어나는 구간)
            input_kg = (total + D(str(rnd.choice((0, 0.001, 0.002, 0.004, 0.005, 0.009))))).quantize(D("0.001"), rounding=ROUND_CEILING)
        elif kind < 0.55:    # 정수 kg 투입 (원판 로트 대부분)
            input_kg = D(math.ceil(total) + rnd.randint(0, 3))
        elif kind < 0.7:     # 이론보다 가벼움
            input_kg = (total * D(str(rnd.uniform(0.8, 0.999)))).quantize(D("0.001"))
        else:
            input_kg = (total * D(str(rnd.uniform(1, 1.3)))).quantize(rnd.choice((D("1"), CENT, D("0.001"))))
        check_split(input_kg, theory)


def test_lot_weights_partial_and_whole():
    pieces = [{"key": "a", "width": 600, "length": 1200}, {"key": "b", "width": 600, "length": 1000}]
    patterns = [{"sheets": 3, "columns": [{"pieces": [["a", 1200], ["b", 1000]]}, {"pieces": [["a", 1200], ["b", 1000]]}]}]
    for weight, qty in ((D("1400"), 5), (D("84.06"), 3), (D("84"), 3), (D("1400.555"), 7)):
        lot = {"sourcetype": "INBOUND", "sourceno": "X", "sourceline": 1, "qty": qty, "weight": weight}
        alloc = SA.plan_allocation(patterns, pieces, [lot], D("9.42"))
        part = alloc["parts"][0]
        use_input = weight if part["use"] >= qty else (weight * part["use"] / qty).quantize(CENT, rounding=ROUND_HALF_UP)
        assert part["input"] == use_input
        assert part["production"] + part["loss"] == part["input"]
        assert all(r["loss"] >= 0 and r["weight"] >= 0 for r in part["rows"])


# ── 2) · 3) 실제 흐름 ─────────────────────────────────────────────────────────
def _order(api, items):
    body = ok(api.post("/api/ai-order/confirmed/manual", json={"header": {"buyer": "매출처A", "order_date": "2026-11-20"}, "items": [
        {"source_product_name": name, "steel_grade": "SS400", "thickness": T, "width": str(w), "length": str(l) if l else None,
         "quantity": str(q), "quantity_unit": "EA", "weight_kg": str(kg)} for name, w, l, q, kg in items]}))
    orderid = body.get("orderid") or body["order"]["orderid"]
    linenos = list(range(1, len(items) + 1))
    ok(api.post(f"/api/ai-order/confirmed/{orderid}/send-to-optimization", json={"linenos": linenos}))
    return [{"orderid": orderid, "lineno": n} for n in linenos]


def _analyze(api, keys, raw_id=None):
    settings = {"raw_id": raw_id} if raw_id else {}
    return ok(api.post(f"{OPT}/analyze", json={"keys": keys, "settings": settings}))


def _confirm(api, keys, result):
    plan = result["plans"][0]
    saved = ok(api.post(f"{OPT}/plans", json={"planno": "", "keys": keys, "settings": {"raw_id": result["raw"]["id"]},
                                              "status": "CONFIRMED", "plan_id": plan["id"], "expect": plan["signature"]}))
    return saved["planno"], plan


def _recall(api, keys):
    ok(api.post(f"/api/ai-order/confirmed/{keys[0]['orderid']}/recall-from-optimization", json={"linenos": [k["lineno"] for k in keys]}))
    ok(api.call("DELETE", f"/api/ai-order/confirmed/{keys[0]['orderid']}"))


def _draft_payload(draft, planno):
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


def _sizes(plan):
    out = {}
    for x in plan["pieces"]:
        if x.get("produced_qty"):
            key = (D(str(x["width"])).quantize(D("0.001")), D(str(x["length"])).quantize(D("0.001")))
            w, l = out.get(key, (D(0), D(0)))
            out[key] = (w + D(str(x["int_produced"])).quantize(CENT), l + D(str(x["int_loss"])).quantize(D("0.001")))
    return out


def _run_plan_to_sale(api, keys, result, label, after_confirm=None):
    """확정 → 초안(④ 와 같은 kg) → 저장 → 매출 → 매출 삭제 → 가공 삭제 → 계획 취소. 원자재 재고가 처음과 같아야 한다."""
    planno, plan = _confirm(api, keys, result)
    if after_confirm:
        after_confirm(planno)
    assert all(D(str(x["int_loss"])) >= 0 and D(str(x["int_produced"])) >= 0 for x in plan["pieces"]), plan["pieces"]
    assert D(str(plan["int_production"])) + D(str(plan["int_loss"])) == D(str(plan["int_input"])).quantize(D("0.001"))
    draft = ok(api.get(f"{PR}/plans/{planno}/draft"))
    sources = draft["sources"] if draft.get("sources") else [{"stock": draft["stock"], "source": draft["source"], "products": draft["products"]}]
    raws = {(s["stock"]["sourcetype"], s["stock"]["sourceno"], s["stock"]["sourceline"]):
            one("SELECT qty, weight, costamt FROM currentstock01t WHERE companyid = %s AND sourcetype = %s AND sourceno = %s AND sourceline = %s",
                (C, s["stock"]["sourcetype"], s["stock"]["sourceno"], s["stock"]["sourceline"])) for s in sources}
    drafted = {}
    for s in sources:
        assert sum(D(str(p["weight"])) + D(str(p["lossweight"])) for p in s["products"]) == D(str(s["source"]["weight"])), (label, s)
        for p in s["products"]:
            assert D(str(p["lossweight"])) >= 0 and D(str(p["weight"])) == D(str(p["weight"])).quantize(CENT), (label, p)
            key = (D(str(p["width"])).quantize(D("0.001")), D(str(p["length"])).quantize(D("0.001")))
            w, l = drafted.get(key, (D(0), D(0)))
            drafted[key] = (w + D(str(p["weight"])), l + D(str(p["lossweight"])).quantize(D("0.001")))
    assert drafted == _sizes(plan), (label, "④ 결과와 재고가공등록 초안 kg 가 다름", drafted, _sizes(plan))

    saved = ok(api.post(f"{PR}/documents", json=_draft_payload(draft, planno)))
    pno = saved["processno"]
    stock = rows("SELECT sourcetype, sourceline, qty, weight, costamt FROM currentstock01t WHERE companyid = %s AND sourceno = %s ORDER BY sourceline",
                 (C, pno))
    # 가공품 재고 중량 = 제품 중량 + 배부 로스 (원소재 투입중량이 그대로 가공품 재고로 넘어감)
    assert sorted(D(str(r["weight"])) for r in stock) == sorted(
        D(str(p["weight"])) + D(str(p["lossweight"])) for s in sources for p in s["products"])
    assert sum(D(str(r["weight"])) for r in stock) == sum(D(str(s["source"]["weight"])) for s in sources)
    used_cost = sum(D(str(raws[k]["costamt"])) for k in raws) - sum(
        D(str(one("SELECT costamt FROM currentstock01t WHERE companyid = %s AND sourcetype = %s AND sourceno = %s AND sourceline = %s",
                  (C, *k))["costamt"])) for k in raws)
    fees = D(str(one("SELECT COALESCE(SUM(supplyamt), 0) AS s FROM process02t WHERE companyid = %s AND processno = %s", (C, pno))["s"]))
    assert sum(D(str(r["costamt"])) for r in stock) == used_cost + fees, (label, "가공품 원가 = 투입 원가 + 가공비")
    assert_consistent(C, f"{label} 가공 저장")

    top = max(stock, key=lambda r: r["weight"])
    sale = create_outbound(api, "2026-11-22", [outbound_line((top["sourcetype"], pno, top["sourceline"]), top["qty"], top["weight"])])
    assert_consistent(C, f"{label} 매출")
    assert api.post(f"{PR}/documents/delete", json={"processnos": [pno]}).status_code == 400
    ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
    ok(api.post(f"{PR}/documents/delete", json={"processnos": [pno]}))
    assert one("SELECT status FROM aiplan01t WHERE companyid = %s AND planno = %s", (C, planno))["status"] == "CONFIRMED"
    for k, before in raws.items():
        after = one("SELECT qty, weight, costamt FROM currentstock01t WHERE companyid = %s AND sourcetype = %s AND sourceno = %s AND sourceline = %s",
                    (C, *k))
        assert after == before, (label, k, before, after)
    ok(api.post(f"{OPT}/plans/{planno}/cancel", json={}))
    assert_consistent(C, f"{label} 되돌림")
    return plan, draft


def _find_negative_case(api):
    """예전 규칙이면 로스가 마이너스였을 원판 로트(정수 kg) — 주문 조합을 바꿔 가며 찾는다."""
    big, _ = create_inbound(api, "2026-11-02", lines=[inbound_line(itemname="테스트시트", qty="200", weight="56000", thickness=T,
                                                                    width="1219", length="2438")])
    try:
        rnd = random.Random(1209)
        # 품목 2개로는 예전 규칙에서도 마이너스가 안 난다 (올림 2번 < 정수 1kg 넘침) → 3품목
        for _ in range(80):
            lengths = rnd.sample(range(400, 1216), 3)
            combo = [("테스트시트", 600, length, rnd.randint(2, 12), 40) for length in lengths]
            keys = _order(api, combo)
            plan = _analyze(api, keys)["plans"][0]
            _recall(api, keys)
            sheets = int(plan["sheets"])
            pieces = [{"key": x["key"], "width": x["width"], "length": x["length"]} for x in plan["pieces"]]
            lot = {"sourcetype": "INBOUND", "sourceno": "X", "sourceline": 1, "qty": sheets, "weight": D(10 ** 6)}
            (part,) = SA.split_lots(plan["sheet_patterns"], [lot])
            theory = [D(str(x["width"])) * D(str(x["length"])) * D(str(plan["factor"])) / D(1_000_000) * part["counts"][x["key"]]
                      for x in pieces if part["counts"].get(x["key"])]
            weight = D(math.ceil(sum(theory)))
            if len(theory) >= 3 and old_rule(weight, theory) is not None and old_rule(weight, theory) < 0:
                return combo, sheets, weight, theory
        return None
    finally:
        ok(api.delete(f"/api/inbound-register/receipts/{big}"))


def test_lot_that_used_to_give_minus_loss_now_registers(api):
    found = _find_negative_case(api)
    assert found, "예전 규칙으로 로스가 마이너스가 되는 주문 조합을 찾지 못함 (조합 목록 늘리기)"
    combo, sheets, weight, theory = found
    print(f"재현: 주문 {[(c[2], c[3]) for c in combo]} → 원판 {sheets}매 {weight}kg, 이론 {[str(t) for t in theory]}, 예전 로스 {old_rule(weight, theory)}kg")
    inno, _ = create_inbound(api, "2026-11-02", lines=[inbound_line(itemname="테스트시트", qty=str(sheets), weight=str(weight),
                                                                     thickness=T, width="1219", length="2438")])
    keys = _order(api, combo)
    result = _analyze(api, keys)
    plan = result["plans"][0]
    assert [lot["sourceno"] for lot in plan["lots_used"]] == [inno] and D(str(plan["int_input"])) == weight
    assert D(str(plan["int_loss"])) >= 0

    def as_if_confirmed_before_fix(planno):
        """배포 전에 예전 규칙으로 확정된 계획처럼: 저장된 생산 · 로스 kg 를 예전 값(로스 -1)으로 바꿔 둔다.
        재고가공등록은 저장된 kg 가 아니라 매수 · 로트로 다시 계산하므로 그대로 등록돼야 한다."""
        execute("""UPDATE aiplan01t SET productweight = %s, lossweight = %s,
                          pattern = jsonb_set(pattern, '{plan,int_loss}', to_jsonb(-1))
                   WHERE companyid = %s AND planno = %s""", (weight + 1, -1, C, planno))
    _run_plan_to_sale(api, keys, result, "예전 마이너스 원판", after_confirm=as_if_confirmed_before_fix)
    _recall(api, keys)
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "minus case cleanup")


def test_two_lots_partial_use(api):
    inno, (k1, k2) = create_inbound(api, "2026-11-02", lines=[
        inbound_line(itemname="테스트시트", qty="5", weight="1400", thickness=T, width="1219", length="2438"),
        inbound_line(itemname="테스트시트", qty="7", weight="1960.555", thickness=T, width="1219", length="2438")])
    keys = _order(api, [("테스트시트", 600, 1200, 30, 205)])
    result = _analyze(api, keys)
    plan = result["plans"][0]
    assert [(lot["sourceline"], lot["use"]) for lot in plan["lots_used"]] == [(1, 5), (2, 3)]
    _, draft = _run_plan_to_sale(api, keys, result, "두 로트 · 일부 투입")
    weights = sorted(D(str(s["source"]["weight"])) for s in draft["sources"])
    assert weights == sorted([D("1400"), (D("1960.555") * 3 / 7).quantize(CENT, rounding=ROUND_HALF_UP)])
    _recall(api, keys)
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "two lots cleanup")


def test_sheet_lighter_than_theory(api):
    """원판 실중량이 이론보다 가벼움 → 투입을 이론 비율로 나누고 로스 0."""
    inno, _ = create_inbound(api, "2026-11-02", lines=[inbound_line(itemname="테스트시트", qty="2", weight="50", thickness=T,
                                                                     width="1219", length="2438")])
    keys = _order(api, [("테스트시트", 600, 1200, 8, 55)])
    result = _analyze(api, keys)
    plan = result["plans"][0]
    assert D(str(plan["int_loss"])) == 0 and D(str(plan["int_production"])) == D(50)
    _run_plan_to_sale(api, keys, result, "이론보다 가벼운 원판")
    _recall(api, keys)
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


@pytest.mark.parametrize("coil_weight", ["3000", "5000.5"])
def test_coil_length_cut(api, coil_weight):
    """코일 길이 절단: 전량(3000) · 일부(5000.5 → 코일이 남음). 생산 0.01kg · 로스 ≥ 0 · ④ = 초안 = 재고."""
    inno, (coil,) = create_inbound(api, "2026-11-02", lines=[inbound_line(itemcode="I001", itemname="테스트코일", qty="1", weight=coil_weight,
                                                                           unitprice="900", thickness=T, width="1219", length=None)])
    keys = _order(api, [("테스트코일", 600, 1200, 20, 140)])
    result = _analyze(api, keys, raw_id=f"STOCK|{coil[0]}|{coil[1]}|{coil[2]}")
    plan = result["plans"][0]
    assert plan.get("coil") is True
    _, draft = _run_plan_to_sale(api, keys, result, f"코일 길이 절단 {coil_weight}")
    left = D(coil_weight) - D(str(draft["source"]["weight"]))
    assert D(str(draft["source"]["qty"])) == (0 if left > 0 else 1)
    _recall(api, keys)
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "coil cleanup")
