"""12/05 세션 종합 검토에서 나온 ②~⑥ (① 매출 안내 문구는 test_99_price_unit_basis 에서 확인).

② 이미 이름이 겹친 단가단위가 있어도 그룹 저장이 영영 막히지 않는다 (새로 생기는 겹침만 막음)
③ 기초재고: 공급가를 0으로 '직접 입력'해도 기준값 검사를 건너뛰지 않는다 (매입 · 매출과 같음)
④ 현재고 엑셀: 날짜가 틀려 400 이 나도 서버 임시파일이 남지 않는다
⑤ NUL 차단: Content-Type 없이 보낸 JSON 도 검사, 경계값에 'json' 이 든 업로드는 건드리지 않음
⑥ 급여 일괄저장 오류: 이름 + 사원번호 (동명이인 구분)
"""
import asyncio
import glob
import os
import tempfile

import pytest

from helpers import T01_USER, D, execute, ok, one, rows, scalar
from input_guard import MESSAGE, NulInputGuardMiddleware

C = "T01"
BASE = "/api/code-master/groups"


def _item(code, name, prop="", **kw):
    return {"code": code, "codename": name, "property": prop, "sortorder": kw.pop("sortorder", 90), "use": True,
            "description": "", "is_new": kw.pop("is_new", False)}


def _clean_units(codes):
    execute("DELETE FROM codemaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT' AND code = ANY(%s)", (C, list(codes)))


def test_existing_duplicate_names_do_not_lock_price_unit_group(api):
    codes = ("P6", "P7", "P8")
    _clean_units(codes)
    try:
        # 규칙이 생기기 전에 들어간 겹친 이름 (DB 에 직접)
        for code in ("P6", "P7"):
            execute("""INSERT INTO codemaster01t (companyid, companyname, groupcode, groupname, code, code_name, property1, sort_order, use_yn)
                       VALUES (%s, '테스트', 'PRICE_UNIT', '단가단위', %s, %s, '수량', 96, 'Y')""", (C, code, "롤" if code == "P6" else " 롤 "))
        # 순서 변경 · 사용중지 · 겹치지 않는 새 단위는 저장된다
        ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P6", "롤", "수량", sortorder=97)]}))
        ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [{**_item("P7", " 롤 ", "수량"), "use": False}]}))
        ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P8", "박스", "수량", is_new=True)]}))
        # 새로 겹치게 만드는 것은 여전히 막힌다
        response = api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P8", "롤", "수량")]})
        assert response.status_code == 409 and "겹칩니다" in response.json()["detail"], response.text
        assert one("SELECT code_name FROM codemaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT' AND code = 'P8'", (C,))["code_name"] == "박스"
    finally:
        _clean_units(codes)


def test_stock_stand_manual_zero_supply_is_not_a_skip(api):
    execute("DELETE FROM codemaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT' AND code = 'P5'", (C,))
    ok(api.put(f"{BASE}/PRICE_UNIT", json={"items": [_item("P5", "미터", "길이", is_new=True)]}))
    stand = {"itemcode": "I001", "itemname": "테스트코일", "materialcode": "1", "materialname": "SS400", "thickness": "2.0",
             "width": "1219", "length": None, "qty": "3", "qtyunit": "1", "weight": "900", "warehousecode": "W1",
             "warehousecodename": "본사창고", "unit": "P5", "unitprice": "500"}
    before = {row["lineno"] for row in rows("SELECT lineno FROM standstock01t WHERE companyid = %s", (C,))}
    added = []
    try:
        response = api.post("/api/stock-stand/items", json={"standdate": "2026-12-01",
                                                            "items": [{**stand, "supplyamt": "0", "supplyamt_manual": True}]})
        assert response.status_code in (400, 409) and "길이를" in response.json()["detail"], response.text
        # 0이 아닌 공급가를 직접 넣으면 지금처럼 저장된다
        ok(api.post("/api/stock-stand/items", json={"standdate": "2026-12-01",
                                                    "items": [{**stand, "supplyamt": "5000", "supplyamt_manual": True}]}))
        added = [row["lineno"] for row in rows("SELECT lineno FROM standstock01t WHERE companyid = %s", (C,)) if row["lineno"] not in before]
        assert len(added) == 1
        assert one("SELECT supplyamt FROM standstock01t WHERE companyid = %s AND lineno = %s", (C, added[0]))["supplyamt"] == D("5000")
    finally:
        if added:
            ok(api.delete("/api/stock-stand/items", json={"delete_all": False, "linenos": added}))
        execute("DELETE FROM codemaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT' AND code = 'P5'", (C,))


def test_current_stock_export_bad_date_leaves_no_temp_file(api):
    pattern = os.path.join(tempfile.gettempdir(), "current_stock_*.xlsx")
    before = set(glob.glob(pattern))
    for params in ({"date_from": "2026-13-45"}, {"date_from": "2026-12-05", "date_to": "2026-12-01"}):
        response = api.get("/api/current-stock/items/export", params=params)
        assert response.status_code == 400, response.text
    assert set(glob.glob(pattern)) - before == set(), "잘못된 날짜로 끝난 요청이 임시파일을 남겼다"


def _call_guard(headers, body, method="POST"):
    seen = {}

    async def app(scope, receive, send):
        message = await receive()
        seen["body"] = message.get("body", b"")
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    sent = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": method, "path": "/api/x", "raw_path": b"/api/x", "query_string": b"", "headers": headers}
    asyncio.run(NulInputGuardMiddleware(app)(scope, receive, send))
    return sent[0]["status"], seen.get("body")


def test_guard_checks_json_without_content_type_and_skips_multipart():
    status, _ = _call_guard([], b'{"q": "a\\u0000b"}')
    assert status == 400, "Content-Type 없이 보낸 JSON 의 NUL 도 막아야 한다"
    status, _ = _call_guard([(b"content-type", b"application/vnd.api+json")], b'{"q": "a\\u0000b"}')
    assert status == 400
    # 경계값에 json 이 든 업로드: 파일 내용의 NUL 바이트는 정상 → 그대로 앱에 전달
    upload = b"--abcjsonxyz\r\nContent-Disposition: form-data; name=\"f\"; filename=\"a.png\"\r\n\r\n\x89PNG\x00\x00\r\n--abcjsonxyz--\r\n"
    status, passed = _call_guard([(b"content-type", b"multipart/form-data; boundary=abcjsonxyz")], upload)
    assert status == 200 and passed == upload
    # 평범한 요청은 그대로
    assert _call_guard([(b"content-type", b"application/json; charset=utf-8")], b'{"q": "\\\\u0000"}')[0] == 200
    assert _call_guard([], b"", method="GET")[0] == 200
    assert MESSAGE


@pytest.fixture
def t01_user_empno():
    old = one("SELECT empno FROM user01t WHERE companyid = %s AND email = %s", (C, T01_USER))["empno"]
    execute("UPDATE user01t SET empno = 'RV-0612' WHERE companyid = %s AND email = %s", (C, T01_USER))
    yield "RV-0612"
    execute("UPDATE user01t SET empno = %s WHERE companyid = %s AND email = %s", (old, C, T01_USER))


def test_payroll_bulk_error_shows_name_and_empno(api, t01_user_empno):
    name = one("SELECT username FROM user01t WHERE companyid = %s AND email = %s", (C, T01_USER))["username"]
    execute("DELETE FROM pay_slip01t WHERE companyid = 'T01' AND payym = '2026-06'")
    response = api.put("/api/payroll/slips/bulk", json={
        "payym": "2026-06", "paydate": "2026-06-25", "rows": [{"useremail": T01_USER, "slip": {"pay_base": -1}}]})
    assert response.status_code in (400, 409, 422), response.text
    detail = str(response.json().get("detail"))
    assert f"{name}(사원번호 {t01_user_empno})의 급여를 저장하지 못했습니다." in detail, detail
    assert T01_USER not in detail
    assert scalar("SELECT COUNT(*) FROM pay_slip01t WHERE companyid = 'T01' AND payym = '2026-06'") == 0
