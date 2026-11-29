"""급여 지급항목 설정 (메뉴 PAYROLL_ITEMS = PAYROLL 권한): 추가 · 삭제 · 순서와 급여 흐름 연결.

- 추가 항목 금액은 pay_slip01t.pay_extra 에 저장되고 지급 합계 · 과세 지급액(비과세 한도) · 공제 계산에 들어간다.
- 금액이 있는 항목을 지우면 숨김(useyn N)만 되고, 지난 급여 · 급여대장 · 내 급여현황에 그 이름 · 금액이 그대로 보인다.
- 한 번도 쓰지 않은 추가 항목은 행이 지워진다. 전월 불러오기는 '전월 복사' 항목만 복사한다.
"""
from helpers import T01_NOMENU, T01_USER, T02_MASTER, execute, ok

PAYYM = "2026-07"
NEXT = "2026-08"


def _items(api, user=None):
    return ok(api.get("/api/payroll/items", *(user and [user] or [])))["pay_items"]


def _save(api, items):
    return api.put("/api/payroll/items", json={"items": items})


def _active(defs):
    return [{"key": d["key"], "label": d["label"], "limit": d["limit"], "fixed": d["fixed"]} for d in defs if d["use"]]


def _cleanup():
    execute("DELETE FROM pay_slip01t WHERE companyid = 'T01' AND payym IN (%s, %s)", (PAYYM, NEXT))
    execute("DELETE FROM pay_item01t WHERE companyid = 'T01'")


def test_custom_pay_items_flow(api):
    _cleanup()
    try:
        defs = _items(api)
        assert [d["key"] for d in defs][:2] == ["pay_base", "pay_position"] and all(d["use"] for d in defs)

        # 추가: 과세 '자격수당'(전월 복사) · 비과세 '출산보육'(한도 10만원, 변동) / 기본 항목 '연구수당' 삭제
        active = [d for d in _active(defs) if d["key"] != "pay_research"]
        active += [{"label": "자격수당", "limit": None, "fixed": True}, {"label": "출산보육", "limit": 100000, "fixed": False}]
        saved = ok(_save(api, active))["pay_items"]
        by_label = {d["label"]: d for d in saved}
        cert, child = by_label["자격수당"]["key"], by_label["출산보육"]["key"]
        assert cert.startswith("x") and child.startswith("x") and by_label["연구수당"]["use"] is False
        assert by_label["출산보육"]["limit"] == 100000

        # 이름 중복 · 다른 회사 · 메뉴 없음
        assert _save(api, active + [{"label": "자격수당"}]).status_code == 400
        assert api.get("/api/payroll/items", T01_NOMENU).status_code == 403
        assert cert not in str(ok(api.get("/api/payroll/items", T02_MASTER)))

        # 급여 저장: 추가 항목 금액은 합계 · 과세 지급액에 들어간다 (출산보육 150,000 중 100,000 비과세)
        calc = ok(api.post("/api/payroll/calc", json={"payym": PAYYM, "slip": {"pay_base": 3000000, cert: 50000, child: 150000}}))
        assert calc["pay_total"] == 3200000 and calc["taxable"] == 3100000
        ok(api.put("/api/payroll/slips", json={"payym": PAYYM, "useremail": T01_USER, "paydate": "2026-07-25",
                                                "slip": {"pay_base": 3000000, cert: 50000, child: 150000, "x999": 7}}))
        slip = next(i for i in ok(api.get("/api/payroll/slips", params={"payym": PAYYM}))["items"] if i["useremail"] == T01_USER)
        assert slip["pay_extra"] == {cert: 50000, child: 150000}, "모르는 키(x999)는 버린다"
        assert slip[cert] == 50000 and slip["pay_total"] == 3200000

        # 전월 불러오기: 전월 복사 항목(자격수당)만 복사, 변동 항목(출산보육)은 0
        ok(api.post("/api/payroll/generate", json={"payym": NEXT, "paydate": "2026-08-25"}))
        nxt = next(i for i in ok(api.get("/api/payroll/slips", params={"payym": NEXT}))["items"] if i["useremail"] == T01_USER)
        assert nxt["pay_extra"] == {cert: 50000} and nxt["pay_base"] == 3000000

        # 삭제: 금액이 있는 자격수당은 숨김만, 쓴 적 없는 새 항목은 행이 지워진다
        defs = ok(_save(api, _active(_items(api)) + [{"label": "임시수당", "limit": None, "fixed": False}]))["pay_items"]
        temp = next(d["key"] for d in defs if d["label"] == "임시수당")
        result = ok(_save(api, [d for d in _active(defs) if d["key"] not in (cert, temp)]))
        after = {d["key"]: d for d in result["pay_items"]}
        assert after[cert]["use"] is False and after[cert]["label"] == "자격수당" and temp not in after
        assert result["hidden"] == 1 and result["removed"] == 1
        # 삭제한 항목 이름으로 새 항목을 만들 수 없다 (다시 사용으로 되살린다)
        assert _save(api, _active(result["pay_items"]) + [{"label": "자격수당"}]).status_code == 400

        # 지난 급여는 그대로: 급여입력 목록 · 급여대장 · 내 급여현황
        ok(api.post("/api/payroll/close", json={"payym": PAYYM, "close": True}))
        ledger = ok(api.get("/api/payroll/ledger-period", params={"from_ym": PAYYM, "to_ym": PAYYM}))
        row = next(i for i in ledger["items"] if i["useremail"] == T01_USER)
        assert row[cert] == 50000 and any(d["key"] == cert and d["label"] == "자격수당" for d in ledger["pay_items"])
        mine = ok(api.get("/api/payroll/my", T01_USER))
        slip = next(i for i in mine["items"] if i["payym"] == PAYYM)
        assert slip[cert] == 50000 and slip["pay_total"] == 3200000
        assert any(d["key"] == cert and d["label"] == "자격수당" and d["use"] is False for d in mine["pay_items"])

        # 다시 사용: 같은 키로 되살아난다
        restored = ok(_save(api, _active(result["pay_items"]) + [{"key": cert, "label": "자격수당", "fixed": True}]))["pay_items"]
        assert next(d for d in restored if d["key"] == cert)["use"] is True
    finally:
        execute("UPDATE pay_slip01t SET closeyn = 'N' WHERE companyid = 'T01' AND payym = %s", (PAYYM,))
        _cleanup()
