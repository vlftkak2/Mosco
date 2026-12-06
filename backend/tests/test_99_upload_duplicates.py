"""엑셀 일괄등록 중복 막기 (2026-12-06)
- 거래처: 같은 거래처명이 파일 안 · 이미 등록 · 승인 대기 중인 등록 요청에 있으면 막는다 (같은 파일을 다시 올려 두 번 등록되는 것 방지)
- 기초코드: 같은 그룹에 같은 코드명이 파일 안 · 이미 등록된 것과 겹치면 막는다 (코드를 비운 파일을 다시 올려 두 번 등록되는 것 방지)"""
from helpers import execute, ok, scalar

C = "T01"


def _customer(name, code=""):
    return {"companyid": "", "companyname": "", "customercode": code, "customername": name, "tradetype": "매출처",
            "ownertype": "CORP", "useryn": "Y"}


def test_customer_bulk_blocks_same_name(api):
    names = ("ZU중복상사A", "ZU중복상사B")
    customers = lambda: scalar("SELECT COUNT(*) FROM customer01t WHERE companyid = %s AND customername LIKE 'ZU중복상사%%'", (C,))  # noqa: E731
    try:
        ok(api.post("/api/bulk-create", json={"customers": [_customer(name) for name in names]}))
        assert customers() == 2
        # 같은 파일 다시 → 막고 하나도 등록하지 않음 (공백 · 대소문자만 다른 이름도 같은 이름)
        for again in ([_customer(names[0])], [_customer(" zu중복상사a "), _customer("ZU중복상사C")], [_customer("ZU중복상사B  ")]):
            response = api.post("/api/bulk-create", json={"customers": again})
            assert response.status_code == 400 and "이미 등록된 거래처명" in response.json()["detail"], response.text
        # 파일 안에서 겹침
        response = api.post("/api/bulk-create", json={"customers": [_customer("ZU중복상사D"), _customer("ZU중복상사d")]})
        assert response.status_code == 400 and "파일 안에 같은 거래처명" in response.json()["detail"], response.text
        assert customers() == 2
        # 겹치지 않으면 그대로 등록
        ok(api.post("/api/bulk-create", json={"customers": [_customer("ZU중복상사E")]}))
        assert customers() == 3
    finally:
        execute("DELETE FROM customer01t WHERE companyid = %s AND customername LIKE 'ZU중복상사%%'", (C,))


def test_code_bulk_blocks_same_name(api):
    item = lambda code, name: {"groupcode": "SURFACE", "code": code, "codename": name, "property": "", "sortorder": 0, "use": True, "description": ""}  # noqa: E731
    codes = lambda: scalar("SELECT COUNT(*) FROM codemaster01t WHERE companyid = %s AND groupcode = 'SURFACE' AND code_name LIKE 'ZU표면%%'", (C,))  # noqa: E731
    try:
        ok(api.post("/api/code-master/bulk", json={"items": [item("", "ZU표면1"), item("", "ZU표면2")]}))
        assert codes() == 2
        # 코드를 비운 같은 파일 다시 → 막음
        response = api.post("/api/code-master/bulk", json={"items": [item("", "ZU표면1"), item("", "ZU표면3")]})
        assert response.status_code == 409 and "이미 등록된 코드명" in response.json()["detail"], response.text
        # 파일 안에서 겹침
        response = api.post("/api/code-master/bulk", json={"items": [item("", "ZU표면4"), item("", "zu표면4")]})
        assert response.status_code == 409 and "파일 안에서 겹칩니다" in response.json()["detail"], response.text
        assert codes() == 2
        # 다른 그룹의 같은 이름은 괜찮음
        ok(api.post("/api/code-master/bulk", json={"items": [{**item("", "ZU표면1"), "groupcode": "QTY"}]}))
    finally:
        execute("DELETE FROM codemaster01t WHERE companyid = %s AND code_name LIKE 'ZU표면%%'", (C,))
