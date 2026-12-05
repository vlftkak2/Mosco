"""단가단위 계산 기준 (2026-12-05, 설정 탭 점검 3-4).

금액 계산 기준(중량 · 톤 · 수량 · 길이)을 단가단위 '이름 글자'로 추측하지 않고, 기초코드 › 단가단위의 '계산 기준'(property1)으로 정한다.
예전에는 이름이 "개"인 단가단위가 조용히 중량으로 계산됐다 (10개 × 100원 → 1000kg × 100원 = 100,000원).
매입 · 매출 · 기초재고 · 재고이전 · 승인통제 · 매출이익 · 반품이 모두 services/masterdata/PriceUnit.py 를 쓴다.
"""
from decimal import Decimal

import pytest

from helpers import (D, create_inbound, execute, inbound_line, ok, one, outbound_line, rows, scalar)
from services.control import Approval as approval_module
from services.masterdata import PriceUnit as price_unit_module

C = "T01"
BASE = "/api/code-master/groups"
UNIT = "P7"          # 이 테스트가 만드는 단가단위: 이름 "개", 계산 기준 수량


def _item(code, name, prop="", **kw):
    return {"code": code, "codename": name, "property": prop, "sortorder": kw.pop("sortorder", 90), "use": True,
            "description": "", "is_new": kw.pop("is_new", False)}


def _basis(code):
    row = one("SELECT property1 FROM codemaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT' AND code = %s", (C, code))
    return row and (row["property1"] or "").strip()


@pytest.fixture
def unit_ea(api):
    """이름이 '개'인 수량 단가단위 (예전 이름 규칙으로는 중량으로 계산되던 이름)."""
    execute("DELETE FROM codemaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT' AND code = %s", (C, UNIT))
    ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item(UNIT, "개", "수량", is_new=True)]}))
    yield UNIT
    execute("DELETE FROM codemaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT' AND code = %s", (C, UNIT))


def test_new_price_unit_needs_basis_and_defaults_are_fixed(api):
    execute("DELETE FROM codemaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT' AND code = 'P8'", (C,))
    try:
        # 새 단가단위는 계산 기준이 필수
        r = api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P8", "박스", is_new=True)]})
        assert r.status_code == 409 and "계산 기준을 선택해 주세요" in r.text and "P8" not in (_basis("P8") or "")
        r = api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P8", "박스", "개수", is_new=True)]})
        assert r.status_code == 409 and "계산 기준" in r.text
        ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P8", "박스", "수량", is_new=True)]}))
        assert _basis("P8") == "수량"
        # 쓰지 않은 코드는 기준을 바꿀 수 있고, 비워 보내면 지금 값 그대로
        ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P8", "박스", "길이")]}))
        assert _basis("P8") == "길이"
        ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P8", "박스(묶음)")]}))
        assert _basis("P8") == "길이"
        # 기본 4개는 기준 고정 (같은 값 · 빈 값은 그대로 통과)
        r = api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("1", "Kg", "수량", sortorder=1)]})
        assert r.status_code == 409 and "계산 기준은 바꿀 수 없습니다" in r.text
        ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("1", "Kg", "중량", sortorder=1), _item("2", "Ton", "", sortorder=2)]}))
        assert (_basis("1"), _basis("2")) == ("중량", "톤")
        # 엑셀 일괄등록도 같은 기준
        r = api.post("/api/code-master/bulk", json={"items": [{"groupcode": "PRICE_UNIT", "code": "P9", "codename": "장", "property": "",
                                                      "sortorder": 99, "use": True, "description": ""}]})
        assert r.status_code == 409 and "계산 기준을 선택해 주세요" in r.text
    finally:
        execute("DELETE FROM codemaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT' AND code IN ('P8', 'P9')", (C,))


def test_amounts_follow_basis_not_unit_name(api, unit_ea):
    """'개'(계산 기준 수량): 매입 · 매출 · 재고이전 · 기초재고 · 매출이익이 모두 수량 × 단가."""
    inno, (src,) = create_inbound(api, "2026-12-03", lines=[inbound_line(qty="10", weight="1000", unitprice="100", unit=unit_ea)])
    sale = moved = None
    stand_lines = []
    try:
        line = one("SELECT supplyamt FROM inbound02t WHERE companyid = %s AND receiptno = %s", (C, inno))
        assert line["supplyamt"] == D("1000.00"), "10개 × 100원 (예전: 1000kg × 100원 = 100,000원)"

        body = ok(api.post("/api/outbound-register/receipts", json={
            "receiptno": "", "receptdate": "2026-12-03", "customcode": "C001", "customname": "", "manager": "", "destination": "",
            "description": "", "is_new": True, "expenses": [], "items": [outbound_line(src, 4, 400, unitprice="250", unit=unit_ea)]}))
        sale = body["receiptno"]
        assert one("SELECT supplyamt FROM outbound02t WHERE companyid = %s AND receiptno = %s", (C, sale))["supplyamt"] == D("1000.00")

        # 매출 단가 수정도 같은 기준 (4개 × 300원)
        lineno = one("SELECT lineno FROM outbound02t WHERE companyid = %s AND receiptno = %s", (C, sale))["lineno"]
        ok(api.patch(f"/api/outbound-register/receipts/{sale}/sales-fields", json={"prices": [{"lineno": lineno, "unitprice": "300"}]}))
        assert one("SELECT supplyamt FROM outbound02t WHERE companyid = %s AND receiptno = %s", (C, sale))["supplyamt"] == D("1200.00")

        # 재고이전: 남은 6개 중 2개 → 2 × 재고 단가 100
        body = ok(api.post("/api/inoutmove-register/documents", json={
            "receiptno": "", "receptdate": "2026-12-03", "fromwarehousecode": "W1", "towarehousecode": "W2", "manager": "",
            "description": "", "items": [{"stocksourcetype": src[0], "stocksourceno": src[1], "stocksourceline": src[2], "qty": "2"}]}))
        moved = body["receiptno"]
        moved_amounts = {r["supplyamt"] for r in rows("SELECT supplyamt FROM iniop01t WHERE companyid = %s AND receiptno = %s AND iniokind LIKE 'MOVE%%'", (C, moved))}
        assert moved_amounts == {D("200.00")}, "재고이동 수불(출 · 입) 공급가 = 2개 × 100원"

        # 매출이익: 원가 기준 단위가 수량
        gp = ok(api.get("/api/gross-profit/analysis", params={"date_from": "2026-12-03", "date_to": "2026-12-03"}))
        mine = [row for row in gp["items"] if row["receiptno"] == sale]
        assert mine and {row["cost_unit"] for row in mine} == {"QTY"}

        # 전표에 쓰인 단가단위는 계산 기준을 바꿀 수 없다
        r = api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item(unit_ea, "개", "중량")]})
        assert r.status_code == 409 and "계산 기준을 바꿀 수 없습니다" in r.text and "수량 → 중량" in r.text
        assert _basis(unit_ea) == "수량"

        # 기초재고: 3개 × 500원
        before = {row["lineno"] for row in rows("SELECT lineno FROM standstock01t WHERE companyid = %s", (C,))}
        ok(api.post("/api/stock-stand/items", json={"standdate": "2026-12-01", "items": [{
            "itemcode": "I001", "itemname": "테스트코일", "materialcode": "1", "materialname": "SS400", "thickness": "2.0",
            "width": "1219", "length": None, "qty": "3", "qtyunit": "1", "weight": "900", "warehousecode": "W1",
            "warehousecodename": "본사창고", "unit": unit_ea, "unitprice": "500"}]}))
        stand_lines = [row["lineno"] for row in rows("SELECT lineno, supplyamt FROM standstock01t WHERE companyid = %s", (C,))
                       if row["lineno"] not in before]
        assert one("SELECT supplyamt FROM standstock01t WHERE companyid = %s AND lineno = %s", (C, stand_lines[0]))["supplyamt"] == D("1500.00")
    finally:
        if stand_lines:
            ok(api.delete("/api/stock-stand/items", json={"delete_all": False, "linenos": stand_lines}))
        if moved:
            ok(api.delete(f"/api/inoutmove-register/documents/{moved}"))
        if sale:
            ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
        ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


def test_approval_line_amount_uses_basis():
    units = {"P7": price_unit_module.QTY, "개": price_unit_module.QTY, "2": price_unit_module.TON}
    line = {"unit": "P7", "qty": "3", "weight": "300", "length": "0", "unitprice": "10"}
    assert approval_module._line_amount(line, units) == Decimal("30.00")
    assert approval_module._line_amount({**line, "unit": "2"}, units) == Decimal("3.00")      # 0.3톤 × 10
    assert approval_module._line_amount({**line, "supplyamt": "77"}, units) == Decimal("77")  # 직접 넣은 공급가


@pytest.mark.parametrize("name, expected", [
    ("Kg", "WEIGHT"), ("Ton", "TON"), ("톤", "TON"), ("수량", "QTY"), ("EA", "QTY"), ("PCS", "QTY"), ("길이", "LENGTH"),
    ("M", "LENGTH"), ("METER", "LENGTH"), ("개", "WEIGHT"), ("박스", "WEIGHT"),
])
def test_legacy_name_rule_same_in_python_and_sql(name, expected):
    """계산 기준이 없는 옛 코드만 쓰는 이름 규칙: 파이썬과 SQL(매출이익 · 매입현황 · 반품 목록)이 같아야 한다."""
    assert price_unit_module.guess_basis("9", name) == expected
    assert scalar(f"SELECT {price_unit_module.guess_sql(repr('9 ' + name))}") == expected


def test_legacy_code_without_basis_falls_back_to_name(api):
    """마이그레이션 전 자료(property1 비어 있음)는 예전 이름 규칙 그대로 — 저장된 금액이 바뀌지 않게."""
    execute("""INSERT INTO codemaster01t (companyid, companyname, groupcode, groupname, code, code_name, sort_order, use_yn)
               VALUES (%s, '테스트', 'PRICE_UNIT', '단가단위', 'P6', 'EA', 96, 'Y') ON CONFLICT DO NOTHING""", (C,))
    try:
        import db
        with db.connect() as connection, connection.cursor() as cursor:
            bases = price_unit_module.load(cursor, C)
        assert bases["P6"] == "QTY" and bases["EA"] == "QTY"
        assert bases["1"] in ("WEIGHT",) and price_unit_module.basis_of(bases, "없는값") == "WEIGHT"
        assert scalar(f"SELECT {price_unit_module.basis_sql(repr('P6'), repr(C))}") == "QTY"
        assert scalar(f"SELECT {price_unit_module.basis_sql(repr('Ton'), repr(C))}") == "TON"
    finally:
        execute("DELETE FROM codemaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT' AND code = 'P6'", (C,))


def test_approval_amount_uses_lot_length_for_length_basis(api):
    """매출 입력 줄에는 길이가 없다 → 승인 요청 금액 · 여신 '이번 매출'이 길이 기준 줄을 0 원으로 보던 문제 (12/05 실자료 검증에서 발견).
    매출 저장과 같이 재고 로트의 길이로 계산해야 한다."""
    execute("DELETE FROM codemaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT' AND code = 'P5'", (C,))
    ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P5", "미터", "길이", is_new=True)]}))
    inno, (src,) = create_inbound(api, "2026-12-03", lines=[inbound_line(qty="10", weight="1000", length="2438", unitprice="100", unit="P5")])
    try:
        import db
        line = {"stocksourcetype": src[0], "stocksourceno": src[1], "stocksourceline": src[2], "qty": "2", "weight": "200", "unit": "P5", "unitprice": "10"}
        with db.connect() as connection, connection.cursor() as cursor:
            goods, _ = approval_module._payload_amounts(cursor, C, "OUTBOUND", {"items": [line], "expenses": []})
            assert goods == Decimal("24380.00"), "길이 2438 × 단가 10 (예전: 0)"
            filled = approval_module._with_lot_length(cursor, C, [line, {**line, "length": "100"}])
            assert [Decimal(str(x["length"])) for x in filled] == [Decimal("2438"), Decimal("100")]   # 넣은 길이는 그대로
    finally:
        ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
        execute("DELETE FROM codemaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT' AND code = 'P5'", (C,))
