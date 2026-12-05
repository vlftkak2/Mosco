"""기초코드: 단위 · 은행은 전표에 쓰이는 중이면 이름을 바꿀 수 없다 (2026-12-05).

수량단위 · 단가단위 · 은행은 전표 · 거래처에 '이름'으로도 저장된다. 쓰는 중에 이름을 바꾸면 옛 전표는 옛 이름으로 남고,
그 뒤 삭제할 때 사용 중 검사(지금 이름으로 찾음)를 빠져나가던 문제를 막는다.
안 쓰는 코드의 이름 변경 · 쓰는 코드의 순서 · 사용여부 · 설명 변경 · 다른 그룹(창고 등)의 이름 변경은 지금처럼 된다.
"""
from helpers import T01_MASTER, create_inbound, inbound_line, ok, one

BASE = "/api/code-master/groups"


def _item(code, name, **kw):
    return {"code": code, "codename": name, "property": "", "sortorder": kw.pop("sortorder", 90), "use": kw.pop("use", True),
            "description": kw.pop("description", ""), "is_new": kw.pop("is_new", False)}


def _name(group, code):
    row = one("SELECT code_name, use_yn FROM codemaster01t WHERE companyid = 'T01' AND groupcode = %s AND code = %s", (group, code))
    return row and (row["code_name"], row["use_yn"].strip())


def test_rename_blocked_only_while_in_use(api):
    # 새 수량단위 Q9 'BOX': 아직 안 쓰면 이름을 바꿀 수 있다
    ok(api.put(f"{BASE}/QTY", json={"items": [_item("Q9", "BOX", is_new=True)]}))
    ok(api.put(f"{BASE}/QTY", json={"items": [_item("Q9", "BOX-T")]}))
    ok(api.put(f"{BASE}/QTY", json={"items": [_item("Q9", "BOX")]}))
    # 입고에 이름 'BOX' 로 사용 (입고는 코드 또는 이름을 그대로 저장)
    receiptno, _lots = create_inbound(api, "2026-12-04", lines=[inbound_line(qtyunit="BOX")])
    try:
        r = api.put(f"{BASE}/QTY", json={"items": [_item("Q9", "BOX2")]})
        assert r.status_code == 409 and "이름을 바꿀 수 없습니다" in r.text and "BOX → BOX2" in r.text and "입고" in r.text, r.text
        assert _name("QTY", "Q9") == ("BOX", "Y")
        # 이름은 그대로 두고 순서 · 사용여부 · 설명만 바꾸는 저장은 된다
        ok(api.put(f"{BASE}/QTY", json={"items": [_item("Q9", "BOX", sortorder=5, use=False, description="쓰지 않음")]}))
        assert _name("QTY", "Q9") == ("BOX", "N")
        # 앞뒤 공백만 다른 이름은 같은 이름
        ok(api.put(f"{BASE}/QTY", json={"items": [_item("Q9", "  BOX  ")]}))
        # 삭제는 여전히 막힘 (이름이 그대로라 사용 중 검사가 찾는다)
        assert api.delete(f"{BASE}/QTY/items/Q9").status_code == 409
        # 단가단위: 코드('1')로 쓰는 중이어도 이름 변경 불가 (계산 기준이 이름 글자로 정해짐)
        r = api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("1", "킬로그램", sortorder=1)]})
        assert r.status_code == 409 and "이름을 바꿀 수 없습니다" in r.text
        assert _name("PRICE_UNIT", "1")[0] == "Kg"
        # 한 번에 여러 줄: 하나라도 막히면 아무것도 바뀌지 않는다
        r = api.put(f"{BASE}/QTY", json={"items": [_item("4", "SHEET", sortorder=2), _item("Q9", "BOX3")]})
        assert r.status_code == 409 and _name("QTY", "4")[0] == "SH"
        # 다른 그룹(창고)은 지금처럼 이름을 바꿀 수 있다 (전표는 코드로 찾음)
        ok(api.put(f"{BASE}/WAREHOUSE", json={"items": [_item("W1", "본사창고(변경)", sortorder=1)]}))
        ok(api.put(f"{BASE}/WAREHOUSE", json={"items": [_item("W1", "본사창고", sortorder=1)]}))
    finally:
        ok(api.delete(f"/api/inbound-register/receipts/{receiptno}", T01_MASTER))
    # 전표를 지우면 다시 이름을 바꿀 수 있고 삭제도 된다
    ok(api.put(f"{BASE}/QTY", json={"items": [_item("Q9", "BOX2")]}))
    ok(api.delete(f"{BASE}/QTY/items/Q9"))
