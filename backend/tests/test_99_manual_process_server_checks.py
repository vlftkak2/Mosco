"""수기 재고가공등록: 화면만 하던 검사를 서버도 한다 (12/12 나).

1) 입고창고 = 원소재가 있는 창고 (화면은 고른 재고의 창고로 자동 · 다른 창고 재고는 함께 못 고름)
2) 원소재 투입 중량 = 현재고 중량 × 투입 수량 ÷ 현재고 수량 (소수 둘째 자리) · 수량을 다 쓰면 중량 전부 · 수량 0 불가
3) 가공품 두께 · 폭 · 길이: 품목 가공규칙이 '바꿈(Y)'인 칸만 바꿀 수 있고 나머지는 원소재 규격 그대로 (규칙 없는 공정은 모두 그대로)
계획에서 불러온 전표는 계획 검사(투입 · 차수 중량 · 줄 구성)를 따로 받는다 (test_99_plan_link_weight_productno).
막힌 저장은 아무것도 바꾸지 않는다.
"""
import copy
from contextlib import contextmanager

import pytest

from helpers import create_inbound, execute, inbound_line, ok, one, rows, snapshot
from integrity import assert_consistent
from test_20_stock_flows import process_payload

C = "T01"
REG = "/api/item-process-register/documents"


def _refused(api, payload, *words):
    before = snapshot(C)
    response = api.post(REG, json=payload)
    assert response.status_code == 400, (response.status_code, response.text[:300])
    for word in words:
        assert word in response.json()["detail"], response.text
    assert snapshot(C) == before, "막힌 저장은 아무것도 바꾸지 않는다"
    return response.json()["detail"]


def _saved(api, payload):
    processno = ok(api.post(REG, json=payload))["processno"]
    ok(api.post(f"{REG}/delete", json={"processnos": [processno]}))
    return processno


def _simple(src, qty, weight, *, width="1219", length="2438", thickness="1.2", processid="1", warehouse=None):
    """원소재 1줄 → 가공품 1줄 (중량 = 투입 중량)."""
    payload = process_payload(src, qty=str(qty), weight=str(weight))
    payload["sources"][0]["products"] = [{
        "clientid": "P", "processid": processid, "processcodename": "등분", "productname": "가공품", "thickness": thickness,
        "width": width, "length": length, "qty": str(max(qty, 1)), "qtyunit": "EA", "weight": str(weight), "unit": "KG", "unitprice": "0"}]
    if warehouse:
        payload["warehousecode"], payload["warehousecodename"] = warehouse
    return payload


@contextmanager
def _rule(itemcode, processid, **flags):
    old = one("SELECT thicknessyn, widthyn, lengthyn FROM itemprocessrule01t WHERE companyid = %s AND itemcode = %s AND processid = %s",
              (C, itemcode, processid))
    sets = ", ".join(f"{k}yn = %s" for k in flags)
    execute(f"UPDATE itemprocessrule01t SET {sets} WHERE companyid = %s AND itemcode = %s AND processid = %s",
            (*flags.values(), C, itemcode, processid))
    try:
        yield
    finally:
        execute("UPDATE itemprocessrule01t SET thicknessyn = %s, widthyn = %s, lengthyn = %s WHERE companyid = %s AND itemcode = %s AND processid = %s",
                (old["thicknessyn"], old["widthyn"], old["lengthyn"], C, itemcode, processid))


# ── 1) 입고창고 ─────────────────────────────────────────────────────────────
def test_products_go_to_the_source_warehouse(api):
    inno, (w1,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", warehouse="W1")])
    _, (w2,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", warehouse="W2")])
    detail = _refused(api, _simple(w1, 4, 400, warehouse=("W2", "제2창고")), "본사창고 창고에 있습니다")
    assert detail == "테스트시트 원소재는 본사창고 창고에 있습니다. 가공품은 원소재와 같은 창고로 입고해 주세요."
    # 두 원소재가 서로 다른 창고 (화면은 함께 고를 수 없음)
    both = _simple(w1, 4, 400)
    second = copy.deepcopy(both["sources"][0])
    second.update({"stocksourcetype": w2[0], "stocksourceno": w2[1], "stocksourceline": w2[2]})
    both["sources"].append(second)
    _refused(api, both, "제2창고 창고에 있습니다")
    # 같은 창고면 저장되고 가공품도 그 창고에
    processno = ok(api.post(REG, json=_simple(w2, 4, 400)))["processno"]
    assert {r["warehousecode"] for r in rows("SELECT warehousecode FROM currentstock01t WHERE companyid = %s AND sourceno = %s",
                                             (C, processno))} == {"W2"}
    ok(api.post(f"{REG}/delete", json={"processnos": [processno]}))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    ok(api.delete(f"/api/inbound-register/receipts/{w2[1]}"))
    assert_consistent(C, "manual process warehouse")


# ── 2) 투입 수량 · 중량 비율 ──────────────────────────────────────────────────────
@pytest.mark.parametrize("qty, weight, good", [
    (4, "400", True),          # 10장 1000kg 중 4장 = 400kg
    (4, "300", False),         # 비율과 다름 (예전엔 저장됨 → 남은 재고 원가가 틀어짐)
    (4, "500", False),
    (10, "1000", True),        # 다 씀 = 중량 전부
    (10, "999", False),        # 다 쓰는데 중량을 덜 뺌 → 0장 1kg 재고가 남던 경우
    (0, "100", False),         # 수량 0 (수기가공은 불가 · 코일 부분 투입은 계획 전표만)
])
def test_source_weight_follows_quantity_ratio(api, qty, weight, good):
    inno, (src,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000")])
    payload = _simple(src, qty, weight)
    if good:
        _saved(api, payload)
    else:
        _refused(api, payload, "투입" if qty else "투입 수량을 입력해 주세요")
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


def test_rounding_matches_the_screen(api):
    """3장 1000kg 중 1장 = 333.33kg (화면과 같은 소수 둘째 자리) · 끝자리 0.01 차이까지는 받는다."""
    inno, (src,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="3", weight="1000")])
    _saved(api, _simple(src, 1, "333.33"))
    _saved(api, _simple(src, 1, "333.34"))
    detail = _refused(api, _simple(src, 1, "334"), "333.33kg")
    assert detail.startswith("테스트시트의 투입 중량은 투입 수량에 맞춰 333.33kg이어야 합니다 (입력 334.000kg).")
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


def test_coil_must_be_used_whole_in_manual_process(api):
    """코일 1개 3000kg: 수기가공은 수량 1 = 3000kg 전부 (일부만 쓰는 코일 가공은 가공최적화 계획으로)."""
    inno, (coil,) = create_inbound(api, "2026-11-02", lines=[inbound_line(itemcode="I001", itemname="테스트코일", qty="1", weight="3000",
                                                                           thickness="1.2", width="1219", length=None)])
    _refused(api, _simple(coil, 1, "1500", length=None), "3,000.00kg")
    _saved(api, _simple(coil, 1, "3000", length=None))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


# ── 3) 가공규칙의 규격 칸 ─────────────────────────────────────────────────────
def test_dimensions_follow_process_rule(api):
    inno, (src,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000")])
    # 테스트 규칙: 등분(1) · 절단(7) = 폭 · 길이 Y, 두께 N
    _saved(api, _simple(src, 4, 400, width="600", length="1219"))
    detail = _refused(api, _simple(src, 4, 400, thickness="1.0"), "두께는")
    assert detail == ("가공품의 두께는 가공규칙에서 바꿀 수 없는 칸이라 원소재와 같아야 합니다 (원소재 1.2, 입력 1). "
                      "품목 가공규칙을 확인해 주세요.")
    with _rule("I002", "1", width="N"):
        _refused(api, _simple(src, 4, 400, width="600"), "폭은")
        _saved(api, _simple(src, 4, 400, width="1219", length="1000"))   # 길이는 여전히 바꿀 수 있음
    with _rule("I002", "1", thickness="Y"):
        _saved(api, _simple(src, 4, 400, thickness="1.0"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


def test_process_without_rule_keeps_source_dimensions(api):
    """그 품목에 규칙이 없는 공정이면 두께 · 폭 · 길이 모두 원소재 그대로 (화면도 세 칸 다 잠김)."""
    execute("""INSERT INTO codemaster01t (companyid, companyname, groupcode, groupname, code, code_name, use_yn)
               VALUES (%s, 'T01', 'PROCESS', '공정구분', '9', '검사', 'Y')""", (C,))
    inno, (src,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000")])
    try:
        _refused(api, _simple(src, 4, 400, width="600", processid="9"), "폭은")
        _refused(api, _simple(src, 4, 400, length="1000", processid="9"), "길이는")
        _saved(api, _simple(src, 4, 400, processid="9"))
    finally:
        ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
        execute("DELETE FROM codemaster01t WHERE companyid = %s AND groupcode = 'PROCESS' AND code = '9'", (C,))


def test_child_products_are_checked_too(api):
    """하위 가공품도 같은 규칙 (process_payload: 등분 → 절단 2개)."""
    inno, (src,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000")])
    payload = process_payload(src)
    _saved(api, copy.deepcopy(payload))
    payload["sources"][0]["products"][1]["thickness"] = "2.0"
    _refused(api, payload, "가공품A1의 두께는")
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
