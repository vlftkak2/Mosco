"""주문 수량 · 중량: 숫자 칸 = 최종 값, 원문 칸 = AI가 읽은 글자 (12/12, 0059).

- 원문이 순수한 숫자면 숫자 칸이 비어 와도 숫자 칸을 채운다 (목록 총중량 · 재고 배분 · 0 검사가 숫자 칸만 보므로).
- '전량' · '나머지' 처럼 숫자가 아닌 원문은 숫자 칸을 비워 두고 원문만 둔다 (가공 최적화가 '나머지'로 판단).
- 사용자가 숫자를 고쳐도 원문은 지우지 않는다 (가공 최적화 값 보완 포함). 원문 '0' 은 숫자 0 으로 채워져 막힌다.
"""
from decimal import Decimal

from helpers import ok, one, rows
from services.ai.AIOrderManage import _fill_numbers_from_raw

C = "T01"
BASE = "/api/ai-order/confirmed"
OPT = "/api/ai-optimization"


class _Item:
    def __init__(self, quantity=None, quantity_raw=None, weight_kg=None, weight_raw=None):
        self.quantity, self.quantity_raw, self.weight_kg, self.weight_raw = quantity, quantity_raw, weight_kg, weight_raw


def _line(**kw):
    item = {"source_product_name": "테스트시트", "steel_grade": "SS400", "thickness": "1.2", "width": "600", "length": "1200",
            "quantity_unit": "EA"}
    item.update(kw)
    return item


def _create(api, items):
    body = ok(api.post(f"{BASE}/manual", json={"header": {"buyer": "매출처A", "order_date": "2026-11-20"}, "items": items}))
    return body.get("orderid") or body.get("order", {}).get("orderid")


def _db_lines(orderid):
    return {r["lineno"]: r for r in rows("""SELECT lineno, quantity, quantity_raw, weight_kg, weight_raw FROM aiorder02t
                                             WHERE companyid = %s AND orderid = %s ORDER BY lineno""", (C, orderid))}


def test_fill_rule_only_plain_numbers():
    cases = {
        "30": Decimal("30"), " 1,205.5 ": Decimal("1205.5"), "600.125": Decimal("600.125"), "1,234,567": Decimal("1234567"),
        "0": Decimal("0"),
        "전량": None, "나머지": None, "-": None, "1,2": None, "12,34": None, "1.2345": None, "30kg": None, "": None, None: None,
        "١٢": None,  # 다른 문자 체계의 숫자는 숫자로 보지 않는다 (DB 0059 와 같은 규칙)
        "1234567890123": None,  # numeric(15,3) 범위 밖
    }
    for raw, expected in cases.items():
        item = _Item(quantity_raw=raw, weight_raw=raw)
        _fill_numbers_from_raw([item])
        assert item.quantity == expected and item.weight_kg == expected, raw
        assert item.quantity_raw == raw and item.weight_raw == raw, "원문은 그대로"
    # 숫자 칸이 이미 있으면 원문과 달라도 숫자 칸이 최종 값
    item = _Item(quantity=Decimal("5"), quantity_raw="30", weight_kg=Decimal("700"), weight_raw="1,000")
    _fill_numbers_from_raw([item])
    assert (item.quantity, item.weight_kg) == (Decimal("5"), Decimal("700"))


def test_save_fills_numbers_keeps_raw_and_list_total(api):
    orderid = _create(api, [
        _line(quantity_raw="30", weight_raw="1,205.5"),                    # AI가 숫자를 원문 칸에만 준 경우
        _line(quantity="10", quantity_raw="10", weight_kg="300", weight_raw="300"),
        _line(quantity="4", quantity_raw="4", weight_raw="전량"),          # 숫자가 아닌 원문
    ])
    lines = _db_lines(orderid)
    assert (lines[1]["quantity"], lines[1]["weight_kg"]) == (Decimal("30"), Decimal("1205.5"))
    assert (lines[1]["quantity_raw"], lines[1]["weight_raw"]) == ("30", "1,205.5")
    assert (lines[2]["quantity"], lines[2]["weight_kg"]) == (Decimal("10"), Decimal("300"))
    assert lines[3]["weight_kg"] is None and lines[3]["weight_raw"] == "전량"

    listed = next(o for o in ok(api.get(BASE, params={"orderid": orderid}))["items"] if o["orderid"] == orderid)
    assert Decimal(str(listed["total_weight"])) == Decimal("1505.5"), "목록 총중량에 원문 숫자도 들어간다"
    detail = ok(api.get(f"{BASE}/{orderid}"))["items"]
    assert [(Decimal(str(i["weight_kg"])) if i["weight_kg"] is not None else None, i["weight_raw"]) for i in detail] == [
        (Decimal("1205.5"), "1,205.5"), (Decimal("300"), "300"), (None, "전량")]
    ok(api.delete(f"{BASE}/{orderid}"))


def test_edit_keeps_raw_and_zero_raw_is_rejected(api):
    orderid = _create(api, [_line(quantity="10", quantity_raw="10", weight_kg="300", weight_raw="300")])
    detail = ok(api.get(f"{BASE}/{orderid}"))["items"][0]

    def put(**kw):
        item = {"lineno": detail["lineno"], "itemname": "테스트시트", "steelgrade": "SS400", "thickness": "1.2", "width": "600",
                "length": "1200", "quantity_unit": "EA", "quantity_raw": "10", "weight_raw": "300"}
        item.update(kw)
        return api.put(f"{BASE}/{orderid}/items", json={"items": [item]})

    # 사용자가 숫자를 고침 → 숫자 칸 = 고친 값, 원문은 AI 값 그대로
    ok(put(quantity="12", weight_kg="350"))
    line = _db_lines(orderid)[detail["lineno"]]
    assert (line["quantity"], line["weight_kg"], line["quantity_raw"], line["weight_raw"]) == (Decimal("12"), Decimal("350"), "10", "300")

    # 화면이 원문과 같은 값을 숫자 없이 보내도 숫자 칸이 채워진다
    ok(put(quantity=None, weight_kg=None))
    line = _db_lines(orderid)[detail["lineno"]]
    assert (line["quantity"], line["weight_kg"]) == (Decimal("10"), Decimal("300"))

    # 원문 '0' → 숫자 0 으로 채워져 0 검사에 걸린다 (예전엔 원문만 남아 통과했음)
    bad = put(quantity=None, quantity_raw="0", weight_kg="300")
    assert bad.status_code == 400 and "수량 0" in bad.text, bad.text
    assert _db_lines(orderid)[detail["lineno"]]["quantity"] == Decimal("10"), "막히면 그대로"
    ok(api.delete(f"{BASE}/{orderid}"))


def test_optimization_edit_keeps_raw_and_number_wins(api):
    orderid = _create(api, [_line(length=None, quantity="1", quantity_raw="1", weight_raw="전량")])  # 코일 '전량' 주문
    ok(api.post(f"{BASE}/{orderid}/send-to-optimization", json={"linenos": [1]}))

    def queue_row():
        items = ok(api.get(f"{OPT}/queue", params={"status": "WAITING"}))["items"]
        return next(r for r in items if r["orderid"] == orderid and r["lineno"] == 1)

    assert queue_row()["remainder"] is True, "숫자 없는 '전량' → 나머지 생산"
    ok(api.put(f"{OPT}/lines/{orderid}/1", json={"weight_kg": "800"}))
    line = _db_lines(orderid)[1]
    assert (line["weight_kg"], line["weight_raw"]) == (Decimal("800"), "전량"), "숫자만 바뀌고 원문은 그대로"
    row = queue_row()
    assert row["remainder"] is False and row["weight"] == 800, "숫자를 넣으면 숫자가 최종 값"

    ok(api.post(f"{BASE}/{orderid}/recall-from-optimization", json={"linenos": [1]}))
    ok(api.delete(f"{BASE}/{orderid}"))
    assert one("SELECT 1 FROM aiorder01t WHERE companyid = %s AND orderid = %s", (C, orderid)) is None
