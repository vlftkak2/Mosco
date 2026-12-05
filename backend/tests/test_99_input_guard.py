"""입력값 NUL 문자 · 현재고 날짜 칸 (12/04 재검증 L4 · L5, 12/05 수정).

L4: 검색어 · 입력칸에 NUL 문자가 섞이면 DB 단계 오류로 237개 API 가 서버 오류(500)를 냈다.
    거래처 엑셀은 영어 내부 문구까지 보였다. → 요청 입구(input_guard.py)에서 400 + 쉬운 문구.
L5: 현재고 조회 · 엑셀의 날짜 칸에 날짜가 아닌 글자 → 500. → 400 + 쉬운 문구.
"""
import pytest

from helpers import T01_MASTER
from input_guard import MESSAGE

NUL = chr(0)

NUL_PATHS = [
    ("/api/item-master/items", {"q": f"a{NUL}b"}),
    ("/api/export", {"q": NUL}),
    ("/api/current-stock/items", {"item_search": NUL}),
    ("/api/inbound-search/details", {"receiptno": f"IN{NUL}"}),
]


@pytest.mark.parametrize("path, params", NUL_PATHS)
def test_nul_in_query_is_400_not_500(api, path, params):
    response = api.get(path, params=params)
    assert response.status_code == 400, (response.status_code, response.text[:300])
    assert response.json()["detail"] == MESSAGE
    assert "NUL" not in response.text and "literal" not in response.text


def test_nul_in_path_and_json_body(api):
    assert api.get("/api/outbound-register/receipts/OUT%00").json()["detail"] == MESSAGE
    # JSON 본문 안의 NUL — 저장 요청
    response = api.put("/api/code-master/groups/PRICE_UNIT", json={"items": [
        {"code": "P9", "codename": f"a{NUL}b", "property": "중량", "sortorder": 1, "use": True, "description": "", "is_new": True}]})
    assert response.status_code == 400 and response.json()["detail"] == MESSAGE
    # 키 이름에 들어간 NUL 도
    response = api.put("/api/code-master/groups/PRICE_UNIT", json={"items": [], NUL: 1})
    assert response.status_code == 400 and response.json()["detail"] == MESSAGE


def test_normal_text_with_backslash_u0000_letters_is_allowed(api):
    """글자 그대로 '\\u0000' 을 검색 · 입력하는 것은 NUL 이 아니다 — 막지 않는다."""
    response = api.get("/api/item-master/items", params={"q": "\\u0000"})
    assert response.status_code == 200, response.text[:300]
    response = api.put("/api/code-master/groups/PRICE_UNIT", json={"items": [], "memo": "\\u0000"})
    assert response.json().get("detail") != MESSAGE


def test_file_upload_with_nul_bytes_is_not_blocked(api):
    """사진 · 엑셀 파일 안의 NUL 바이트는 정상 — 업로드(multipart)는 검사하지 않는다."""
    response = api.client.post("/api/workplace/none", headers=api._headers(T01_MASTER),
                               files={"file": ("seal.png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", "image/png")})
    assert response.status_code != 500
    assert response.json().get("detail") != MESSAGE


@pytest.mark.parametrize("params, word", [
    ({"date_from": "abc"}, "시작일을"), ({"date_to": "2026-13-45"}, "종료일을"), ({"date_from": "2026-1-5"}, "시작일을"),
])
def test_current_stock_bad_date_is_400(api, params, word):
    for path in ("/api/current-stock/items", "/api/current-stock/items/export"):
        response = api.get(path, params=params)
        assert response.status_code == 400, (path, response.status_code, response.text[:300])
        assert word in response.json()["detail"] and "날짜로 입력해 주세요" in response.json()["detail"]


def test_current_stock_dates_still_work(api):
    assert api.get("/api/current-stock/items", params={"date_from": "", "date_to": ""}).status_code == 200
    body = api.get("/api/current-stock/items", params={"date_from": "2026-01-01", "date_to": "2026-12-31"}).json()
    assert body["success"] is True
    response = api.get("/api/current-stock/items", params={"date_from": "2026-12-31", "date_to": "2026-01-01"})
    assert response.status_code == 400 and "시작일은 종료일보다 늦을 수 없습니다" in response.json()["detail"]
