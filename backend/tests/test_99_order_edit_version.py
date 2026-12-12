"""주문서관리 상세 저장 (12/12 가 · 라).

가) 두 사람이 같은 주문 상세를 고치면 나중 저장이 앞 사람 내용을 지우던 문제
    · 화면이 불러온 버전(GET 의 version)을 저장 때 보내고, 그 사이 품목 · 진행상태 · 재고 연결이 바뀌었으면 409
    · 주문 정보(헤더)만 바뀐 것은 충돌이 아니다 · 버전을 보내지 않으면 예전처럼 저장
라) 재고 연결 뒤 품목 폭 · 길이를 바꾸면 이제 들어가지 않는 재고 연결이 남던 문제 → 저장 때 그 연결만 지운다
"""
import threading

import pytest

from helpers import ok, one, rows
from integrity import assert_consistent
from services.ai import AIOrderManage as order_manage
from test_99_plan_link_weight_productno import C, ORD, T, _coil, _link, _order, _sheets

FIELDS = ("lineno", "itemname", "steelgrade", "surface", "size", "thickness", "width", "length", "quantity",
          "quantity_unit", "weight_kg", "notes", "quantity_raw", "weight_raw")


def _detail(api, orderid):
    return ok(api.get(f"{ORD}/{orderid}"))


def _items(detail, changes=None):
    """GET 결과 → 저장 형식 (changes = {lineno: {칸: 값}})."""
    out = []
    for item in detail["items"]:
        row = {k: item.get(k) for k in FIELDS}
        row.update((changes or {}).get(item["lineno"], {}))
        out.append(row)
    return out


def _new_line(width="700", length=None):
    return {"lineno": None, "itemname": "테스트코일", "steelgrade": "SS400", "thickness": T, "width": width, "length": length,
            "quantity": "1", "quantity_unit": "EA", "weight_kg": "500"}


def _save(api, orderid, items, version):
    body = {"items": items}
    if version is not False:
        body["base_version"] = version
    return api.put(f"{ORD}/{orderid}/items", json=body)


def _drop(api, *orderids):
    for orderid in orderids:
        api.post(f"{ORD}/{orderid}/recall-from-optimization", json={"linenos": [1]})
        ok(_link(api, orderid))
        ok(api.call("DELETE", f"{ORD}/{orderid}"))


# ── 가) 동시 수정 ─────────────────────────────────────────────────────────────
def test_version_is_returned_and_moves_on_each_save(api):
    a = _order(api, send=False)
    first = _detail(api, a)
    assert first["version"] and len(first["version"]) == 32
    assert _detail(api, a)["version"] == first["version"], "바뀐 것이 없으면 버전도 같다"
    saved = ok(_save(api, a, _items(first, {1: {"notes": "메모"}}), first["version"]))
    again = _detail(api, a)
    assert saved["version"] == again["version"] != first["version"], "저장 응답의 버전 = 다시 불러온 버전"
    assert saved["unlinked"] == 0
    # 이어서 고칠 때는 새 버전으로 (같은 사람이 연달아 저장)
    ok(_save(api, a, _items(again, {1: {"notes": "메모2"}}), saved["version"]))
    _drop(api, a)


def test_later_save_with_old_version_does_not_wipe_earlier_save(api):
    """A · B 가 같은 주문을 열고, A 가 줄을 추가해 저장 → B 가 예전 화면으로 저장하면 409 (A 의 줄 · 내용이 남는다)."""
    a = _order(api, send=False)
    opened = _detail(api, a)                       # 두 사람이 같은 시점에 연 화면
    ok(_save(api, a, _items(opened) + [_new_line()], opened["version"]))   # A: 줄 추가
    stale = _save(api, a, _items(opened, {1: {"width": "650"}}), opened["version"])   # B: 줄 추가 전 화면 그대로
    assert stale.status_code == 409, stale.text
    assert "다른 사용자가 이 주문의 상세 품목을 먼저 바꿨습니다" in stale.json()["detail"]
    lines = rows("SELECT lineno, width FROM aiorder02t WHERE companyid = %s AND orderid = %s ORDER BY lineno", (C, a))
    assert [(r["lineno"], float(r["width"])) for r in lines] == [(1, 600.0), (2, 700.0)], "A 가 추가한 줄 · 원래 폭이 그대로"
    # B 가 다시 조회하면 저장된다
    fresh = _detail(api, a)
    ok(_save(api, a, _items(fresh, {1: {"width": "650"}}), fresh["version"]))
    assert len(rows("SELECT 1 FROM aiorder02t WHERE companyid = %s AND orderid = %s", (C, a))) == 2
    _drop(api, a)


def test_stale_delete_of_new_line_is_refused(api):
    """예전 화면에는 A 가 추가한 줄이 없다 → 그대로 저장하면 그 줄이 지워지던 경우 (재고 연결도 함께 지워졌음)."""
    inno, coil = _coil(api)
    a = _order(api, send=False)
    opened = _detail(api, a)
    ok(_save(api, a, _items(opened) + [_new_line()], opened["version"]))
    ok(api.put(f"{ORD}/{a}/items/2/stock-matches", json={"sources": [{"sourcetype": coil[0], "sourceno": coil[1], "sourceline": coil[2]}]}))
    assert _save(api, a, _items(opened), opened["version"]).status_code == 409
    assert rows("SELECT 1 FROM aiorder03t WHERE companyid = %s AND orderid = %s AND lineno = 2", (C, a)), "연결이 남아 있다"
    ok(api.put(f"{ORD}/{a}/items/2/stock-matches", json={"sources": []}))
    _drop(api, a)
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


def test_header_edit_is_not_a_conflict(api):
    a = _order(api, send=False)
    opened = _detail(api, a)
    ok(api.put(f"{ORD}/{a}", json={"buyer": "매출처B", "order_date": "2026-11-20"}))   # 다른 사람이 주문 정보만 바꿈
    assert _detail(api, a)["version"] == opened["version"]
    ok(_save(api, a, _items(opened, {1: {"notes": "헤더 변경 뒤"}}), opened["version"]))
    assert one("SELECT buyer FROM aiorder01t WHERE companyid = %s AND orderid = %s", (C, a))["buyer"] == "매출처B"
    _drop(api, a)


def test_send_to_optimization_or_link_by_someone_else_is_a_conflict(api):
    inno, coil = _coil(api)
    a = _order(api, send=False)
    opened = _detail(api, a)
    # 다른 사람이 가공 최적화로 보냄 → 예전 화면의 수정은 409 (예전엔 보낸 줄이라 조용히 건너뛰어 수정이 사라졌음)
    ok(api.post(f"{ORD}/{a}/send-to-optimization", json={"linenos": [1]}))
    assert _save(api, a, _items(opened, {1: {"width": "650"}}), opened["version"]).status_code == 409
    ok(api.post(f"{ORD}/{a}/recall-from-optimization", json={"linenos": [1]}))
    # 다른 사람이 재고를 연결 → 409
    opened = _detail(api, a)
    ok(_link(api, a, coil))
    assert _save(api, a, _items(opened, {1: {"notes": "x"}}), opened["version"]).status_code == 409
    # 내가 연결한 경우: 연결 응답의 버전으로 이어서 저장 (화면이 그렇게 한다)
    opened = _detail(api, a)
    linked = ok(_link(api, a))
    assert linked["version"] == _detail(api, a)["version"] != opened["version"]
    ok(_save(api, a, _items(opened, {1: {"notes": "y"}}), linked["version"]))
    _drop(api, a)
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


def test_without_version_saves_as_before(api):
    a = _order(api, send=False)
    opened = _detail(api, a)
    ok(_save(api, a, _items(opened) + [_new_line()], opened["version"]))
    ok(_save(api, a, _items(opened, {1: {"notes": "버전 없음"}}), False))   # 예전 화면 · 다른 클라이언트
    assert len(rows("SELECT 1 FROM aiorder02t WHERE companyid = %s AND orderid = %s", (C, a))) == 1
    _drop(api, a)


def test_two_saves_at_the_same_moment_only_one_wins(api):
    a = _order(api, send=False)
    opened = _detail(api, a)
    results, gate = [], threading.Barrier(2)

    def save(width):
        gate.wait(10)
        try:
            order_manage.update_order_items(C, a, [order_manage_item(opened, width)], "both", opened["version"])
            results.append("ok")
        except order_manage.OrderChangedError:
            results.append("changed")

    threads = [threading.Thread(target=save, args=(w,)) for w in ("610", "620")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert sorted(results) == ["changed", "ok"], results
    _drop(api, a)


def order_manage_item(detail, width):
    from routes.ai.AIOrderManage_routes import ConfirmedItemUpdate
    return ConfirmedItemUpdate(**{**_items(detail)[0], "width": width})


# ── 라) 폭 · 길이를 바꾸면 들어가지 않는 연결은 지운다 ─────────────────────────────
@pytest.mark.parametrize("change, kept", [
    ({"width": "1100"}, True),                    # 1100 × 2000 → 1219 × 2438 에 들어감
    ({"width": "1300"}, False),                   # 1300 > 1219 · 회전해도 2000 > 1219
    ({"length": "2500"}, False),                  # 길이가 원판보다 김
    ({"width": "1219", "length": "2438"}, True),  # 원판과 딱 같음
    ({"notes": "규격 그대로", "quantity": "3"}, True),   # 폭 · 길이 그대로 → 다시 보지 않음
])
def test_sheet_link_is_dropped_only_when_it_no_longer_fits(api, change, kept):
    inno, keys = _sheets(api, 5)
    sheet = keys[0]
    a = _order(api, name="테스트시트", width="1000", length="2000", send=False)
    ok(_link(api, a, sheet))
    opened = _detail(api, a)
    saved = ok(_save(api, a, _items(opened, {1: change}), opened["version"]))
    left = rows("SELECT 1 FROM aiorder03t WHERE companyid = %s AND orderid = %s", (C, a))
    assert bool(left) is kept and saved["unlinked"] == (0 if kept else 1), (change, saved)
    assert saved["version"] == _detail(api, a)["version"]
    _drop(api, a)
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "resize link")


def test_shared_sheet_link_only_resized_order_loses_it(api):
    """같은 원판을 두 주문이 공유 연결 → A 만 맞지 않게 바꾸면 A 의 연결만 지워지고 B 는 그대로."""
    inno, keys = _sheets(api, 5)
    a = _order(api, name="테스트시트", width="1000", length="2000", send=False)
    b = _order(api, name="테스트시트", width="1000", length="2000", send=False)
    ok(_link(api, a, keys[0]))
    ok(_link(api, b, keys[0]))
    opened = _detail(api, a)
    dropped = ok(_save(api, a, _items(opened, {1: {"width": "1500"}}), opened["version"]))
    assert dropped["unlinked"] == 1
    assert not rows("SELECT 1 FROM aiorder03t WHERE companyid = %s AND orderid = %s", (C, a))
    assert rows("SELECT 1 FROM aiorder03t WHERE companyid = %s AND orderid = %s", (C, b)), "B 의 연결은 그대로"
    _drop(api, a, b)
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


def test_coil_order_link_follows_link_rule(api):
    """코일 주문(길이 없음)은 연결할 때도 규격을 보지 않는다(가공 최적화가 판단) → 폭을 바꿔도 연결은 그대로 둔다."""
    inno, coil = _coil(api, width="1219")
    a = _order(api, send=False)
    ok(_link(api, a, coil))
    opened = _detail(api, a)
    kept = ok(_save(api, a, _items(opened, {1: {"width": "1250"}}), opened["version"]))
    assert kept["unlinked"] == 0 and rows("SELECT 1 FROM aiorder03t WHERE companyid = %s AND orderid = %s", (C, a))
    assert _link(api, a, coil).status_code == 200, "연결 저장도 같은 규칙으로 받아 준다"
    _drop(api, a)
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
