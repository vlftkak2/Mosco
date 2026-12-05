"""기본 단가기준(Kg · Ton · 수량 · 길이)과 기본 수량단위(EA)는 삭제 · 이름 변경이 안 된다 (2026-12-05).
단가기준은 금액 계산에, EA 는 새 줄의 기본 수량단위로 쓰인다. 순서 · 사용여부 · 설명은 바꿀 수 있다.
새로 추가한 단가기준 · 수량단위는 지금처럼 자유롭게 고치고 지운다."""
from helpers import ok, one

BASE = "/api/code-master/groups"


def _item(code, name, **kw):
    return {"code": code, "codename": name, "property": kw.pop("property", ""), "sortorder": kw.pop("sortorder", 90), "use": kw.pop("use", True),
            "description": kw.pop("description", ""), "is_new": kw.pop("is_new", False)}


def _row(group, code):
    row = one("SELECT code_name, use_yn FROM codemaster01t WHERE companyid = 'T01' AND groupcode = %s AND code = %s", (group, code))
    return row and (row["code_name"], row["use_yn"].strip())


def test_default_price_units_cannot_be_deleted_or_renamed(api):
    for code in ("1", "2", "3", "4"):
        r = api.delete(f"{BASE}/PRICE_UNIT/items/{code}")
        assert r.status_code == 409 and "기본 단가기준" in r.text, r.text
    r = api.post(f"{BASE}/PRICE_UNIT/items/delete", json={"codes": ["3"]})
    assert r.status_code == 409 and "기본 단가기준" in r.text, r.text
    assert _row("PRICE_UNIT", "3")[0] == "수량"
    r = api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("3", "개", sortorder=3)]})
    assert r.status_code == 409 and "기본 단가기준" in r.text, r.text
    assert _row("PRICE_UNIT", "3")[0] == "수량"
    # 이름은 그대로 두고 사용중지 · 다시 사용은 된다
    ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("2", "Ton", sortorder=2, use=False)]}))
    assert _row("PRICE_UNIT", "2") == ("Ton", "N")
    ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("2", "Ton", sortorder=2)]}))
    assert _row("PRICE_UNIT", "2") == ("Ton", "Y")


def test_other_price_units_stay_free(api):
    ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P9", "수량(박스)", is_new=True, property="수량")]}))
    try:
        ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P9", "수량(묶음)")]}))
        assert _row("PRICE_UNIT", "P9")[0] == "수량(묶음)"
    finally:
        ok(api.delete(f"{BASE}/PRICE_UNIT/items/P9"))
    assert _row("PRICE_UNIT", "P9") is None


def test_default_qty_unit_ea_cannot_be_deleted_or_renamed(api):
    r = api.delete(f"{BASE}/QTY/items/1")
    assert r.status_code == 409 and "기본 수량단위" in r.text, r.text
    r = api.post(f"{BASE}/QTY/items/delete", json={"codes": ["1"]})
    assert r.status_code == 409 and "기본 수량단위" in r.text, r.text
    r = api.put(f"{BASE}/QTY", json={"items": [_item("1", "개", sortorder=1)]})
    assert r.status_code == 409 and "기본 수량단위" in r.text, r.text
    assert _row("QTY", "1") == ("EA", "Y")
    ok(api.put(f"{BASE}/QTY", json={"items": [_item("1", "EA", sortorder=1, use=False)]}))
    assert _row("QTY", "1") == ("EA", "N")
    ok(api.put(f"{BASE}/QTY", json={"items": [_item("1", "EA", sortorder=1)]}))
    assert _row("QTY", "1") == ("EA", "Y")
    # 다른 수량단위는 자유롭게
    ok(api.put(f"{BASE}/QTY", json={"items": [_item("Q8", "BOX", is_new=True)]}))
    ok(api.put(f"{BASE}/QTY", json={"items": [_item("Q8", "상자")]}))
    ok(api.delete(f"{BASE}/QTY/items/Q8"))
