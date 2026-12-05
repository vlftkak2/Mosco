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
    """계산 기준이 없는 옛 코드만 쓰는 이름 규칙: 파이썬과 SQL(매출이익 · 반품 목록)이 같아야 한다."""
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


def test_inbound_search_weight_is_kg_for_ton_lines(api):
    """매입현황 중량은 단가기준과 관계없이 kg (12/05 결정). 톤 단가 줄을 톤으로 바꾸면 요약 총중량에 kg와 톤이 섞였다."""
    inno, _ = create_inbound(api, "2026-12-03", lines=[inbound_line(qty="1", weight="1000", unitprice="900", unit="2"),
                                                     inbound_line(qty="1", weight="500", unitprice="1", unit="1")])
    try:
        body = ok(api.get("/api/inbound-search/details", params={"date_from": "2026-12-03", "date_to": "2026-12-03", "receiptno": inno}))
        assert sorted(D(str(row["weight"])) for row in body["items"] if row["receiptno"] == inno) == [D("500"), D("1000")]
        assert D(str(body["summary"]["total_weight"])) == D("1500")
    finally:
        ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


# ── 12/05 결정: 계산 기준 값이 비면 0원으로 저장되던 것을 막는다 · 단가단위 이름은 겹치지 않게 ──────────────
@pytest.fixture
def unit_meter(api):
    """길이 기준 단가단위 P5 '미터'."""
    execute("DELETE FROM codemaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT' AND code = 'P5'", (C,))
    ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P5", "미터", "길이", is_new=True)]}))
    yield "P5"
    execute("DELETE FROM codemaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT' AND code = 'P5'", (C,))


def _blocked(response, *words):
    assert response.status_code in (400, 409), (response.status_code, response.text[:300])
    detail = response.json().get("detail") or response.json().get("message") or ""
    assert all(word in detail for word in words), detail
    assert "0원" not in detail and "None" not in detail
    return detail


def test_inbound_blocks_empty_base_quantity(api, unit_meter):
    before = scalar("SELECT COUNT(*) FROM inbound01t WHERE companyid = %s", (C,))
    payload = lambda line: {"receiptno": "", "receptdate": "2026-12-03", "customcode": "V001", "customname": "", "manager": "",  # noqa: E731
                            "description": "", "is_new": True, "items": [inbound_line(), line], "expenses": []}
    for line, word in ((inbound_line(length="", unit=unit_meter), "길이를"), (inbound_line(length="0", unit=unit_meter), "길이를"),
                       (inbound_line(length=None, unit=unit_meter), "길이를")):
        _blocked(api.put("/api/inbound-register/receipts", json=payload(line)), "2행", word)
    # 매입의 수량 · 중량은 입력 형식 검사(필수 · 0보다 큰 값)에서 먼저 막힌다
    assert api.put("/api/inbound-register/receipts", json=payload(inbound_line(weight="0"))).status_code == 422
    assert api.put("/api/inbound-register/receipts", json=payload(inbound_line(qty=None))).status_code == 422
    assert scalar("SELECT COUNT(*) FROM inbound01t WHERE companyid = %s", (C,)) == before, "막힌 저장은 아무것도 남기지 않는다"
    # 공급가를 직접 넣은 줄은 그대로 저장된다 (매입 단가는 입력 형식 검사에서 0보다 커야 한다)
    saved = []
    try:
        inno, _ = create_inbound(api, "2026-12-03", lines=[inbound_line(length="", unit=unit_meter, unitprice="100", supplyamt="5000")])
        saved.append(inno)
        assert one("SELECT supplyamt FROM inbound02t WHERE companyid = %s AND receiptno = %s", (C, inno))["supplyamt"] == D("5000")
    finally:
        for inno in saved:
            ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


def test_outbound_blocks_length_unit_on_lot_without_length(api, unit_meter):
    """매출 길이는 재고 로트에서 온다 → 길이 없는 재고를 길이 단가로 팔면 0원 → 막는다 (등록 · 수정 · 단가만 수정)."""
    inno, (src,) = create_inbound(api, "2026-12-03", lines=[inbound_line(length="", qty="10", weight="1000", unit="1")])
    sale = None
    try:
        sales_before = scalar("SELECT COUNT(*) FROM outbound01t WHERE companyid = %s", (C,))
        body = {"receiptno": "", "receptdate": "2026-12-03", "customcode": "C001", "customname": "", "manager": "", "destination": "",
                "description": "", "is_new": True, "expenses": []}
        _blocked(api.post("/api/outbound-register/receipts", json={**body, "items": [outbound_line(src, 2, 200, unitprice="10", unit=unit_meter)]}),
                 "1행", "재고에 길이가 없어", "미터", "공급가를 직접 입력")   # 매출 화면은 단가단위를 못 바꾼다 (12/05 검토 ①)
        assert scalar("SELECT COUNT(*) FROM outbound01t WHERE companyid = %s", (C,)) == sales_before
        # 중량 단가로는 판매 가능 → 수정에서 길이 단가로 바꾸면 막힘
        sale = ok(api.post("/api/outbound-register/receipts", json={**body, "items": [outbound_line(src, 2, 200, unitprice="10")]}))["receiptno"]
        _blocked(api.put("/api/outbound-register/receipts", json={**body, "receiptno": sale, "is_new": False,
                                                                 "items": [outbound_line(src, 2, 200, unitprice="10", unit=unit_meter)]}),
                 "재고에 길이가 없어")
        assert one("SELECT supplyamt FROM outbound02t WHERE companyid = %s AND receiptno = %s", (C, sale))["supplyamt"] == D("2000.00")
        # 단가만 수정: (예전 자료처럼) 길이 단가로 저장된 줄 → 단가를 바꾸면 막힘, 그대로면 통과
        execute("UPDATE outbound02t SET unit = '미터' WHERE companyid = %s AND receiptno = %s", (C, sale))
        lineno = one("SELECT lineno FROM outbound02t WHERE companyid = %s AND receiptno = %s", (C, sale))["lineno"]
        _blocked(api.patch(f"/api/outbound-register/receipts/{sale}/sales-fields", json={"prices": [{"lineno": lineno, "unitprice": "20"}]}),
                 f"순번 {lineno}", "길이", "삭제한 뒤 다른 단가단위로 다시 등록")
        assert one("SELECT unitprice FROM outbound02t WHERE companyid = %s AND receiptno = %s", (C, sale))["unitprice"] == D("10")
        execute("UPDATE outbound02t SET unit = 'Kg' WHERE companyid = %s AND receiptno = %s", (C, sale))
    finally:
        if sale:
            ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
        ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


def test_stock_stand_blocks_empty_base_quantity(api, unit_meter):
    stand = {"itemcode": "I001", "itemname": "테스트코일", "materialcode": "1", "materialname": "SS400", "thickness": "2.0",
             "width": "1219", "length": None, "qty": "3", "qtyunit": "1", "weight": "900", "warehousecode": "W1",
             "warehousecodename": "본사창고", "unit": unit_meter, "unitprice": "500"}
    before = {row["lineno"] for row in rows("SELECT lineno FROM standstock01t WHERE companyid = %s", (C,))}
    _blocked(api.post("/api/stock-stand/items", json={"standdate": "2026-12-01", "items": [stand]}), "1행", "길이를")
    added = []
    try:
        # 중량 단가로 등록 → 단가 수정에서 길이 단가로 바꾸면 막힘
        ok(api.post("/api/stock-stand/items", json={"standdate": "2026-12-01", "items": [{**stand, "unit": "1"}]}))
        added = [row["lineno"] for row in rows("SELECT lineno FROM standstock01t WHERE companyid = %s", (C,)) if row["lineno"] not in before]
        assert len(added) == 1
        _blocked(api.put("/api/stock-stand/items/prices", json={"items": [{"lineno": added[0], "unit": unit_meter, "unitprice": "500"}]}),
                 f"순번 {added[0]}", "기초재고에 길이가 없어")
        assert one("SELECT unit, supplyamt FROM standstock01t WHERE companyid = %s AND lineno = %s", (C, added[0])) == {"unit": "1", "supplyamt": D("450000.00")}
    finally:
        if added:
            ok(api.delete("/api/stock-stand/items", json={"delete_all": False, "linenos": added}))


def test_price_unit_names_must_be_unique(api):
    """매출상세는 단가단위를 이름으로 저장 → 같은 이름이 둘이면 어느 계산 기준인지 몰라 금액이 틀어졌다 (12/05 재검증 P1)."""
    codes = ("P6", "P7", "P8", "P9")
    clean = lambda: execute("DELETE FROM codemaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT' AND code = ANY(%s)", (C, list(codes)))  # noqa: E731
    count = lambda: scalar("SELECT COUNT(*) FROM codemaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT'", (C,))  # noqa: E731
    clean()
    try:
        ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P7", "개", "수량", is_new=True)]}))
        base = count()
        for name, words in (("개", ("'개'", "겹칩니다")), (" 개 ", ("겹칩니다",)), ("kg", ("겹칩니다", "1")),   # 기본 'Kg' 와 대소문자만 다름
                            ("1", ("코드(1)",)), ("P7", ("코드(P7)",))):
            _blocked(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P6", name, "중량", is_new=True)]}), *words)
            assert count() == base, f"막힌 저장 '{name}' 은 아무것도 남기지 않는다"
        # 한 번에 둘을 같은 이름으로
        _blocked(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P8", "롤", "수량", is_new=True), _item("P9", "롤", "중량", is_new=True)]}),
                 "겹칩니다")
        # 기존 코드의 이름을 다른 코드와 같게 바꾸기 (전표에 안 쓰인 코드)
        ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P8", "롤", "수량", is_new=True)]}))
        _blocked(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P8", "개", "수량")]}), "겹칩니다")
        assert one("SELECT code_name FROM codemaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT' AND code = 'P8'", (C,))["code_name"] == "롤"
        # 사용중지 코드와도 겹치면 안 된다 (옛 전표가 그 이름을 쓴다)
        ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [{**_item("P8", "롤", "수량"), "use": False}]}))
        _blocked(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P9", "롤", "중량", is_new=True)]}), "겹칩니다")
        # 일괄 등록도 같은 규칙 (전부 되돌림)
        bulk = lambda *names: api.post("/api/code-master/bulk", json={"items": [  # noqa: E731
            {"groupcode": "PRICE_UNIT", "code": code, "codename": name, "property": "수량", "sortorder": 99, "use": True, "description": ""}
            for code, name in names]})
        before = count()
        _blocked(bulk(("P9", "개")), "겹칩니다")
        _blocked(bulk(("P6", "박스"), ("P9", "박스")), "겹칩니다")
        assert count() == before
        # 겹치지 않는 이름은 그대로 된다
        ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P9", "박스", "수량", is_new=True)]}))
    finally:
        clean()
