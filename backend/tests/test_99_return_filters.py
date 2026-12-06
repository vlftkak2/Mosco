"""매입반품 · 매출반품 조회조건 (2026-12-06): 매입등록 · 매출등록과 같은 조건
- 기간 · 거래처(코드 또는 이름) · 창고(상세 줄 코드 또는 이름) · 반품전표번호 + 원전표번호
- 예전 검색어(q)도 그대로 (AI 업무비서가 씀)"""
from helpers import create_inbound, create_outbound, inbound_line, ok, one, outbound_line
from integrity import assert_consistent
from test_90_returns import pr, sr

C = "T01"


def _nos(api, kind, **params):
    listing = ok(api.get(f"/api/{kind}-return/receipts", params={"date_from": "2026-11-01", "date_to": "2026-11-30", "page_size": 200, **params}))
    return {row["receiptno"] for row in listing["items"]}


def test_return_list_filters(api):
    inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000")])
    pret = pr(api, inno, [(1, 1, 100)])["receiptno"]
    sale = create_outbound(api, "2026-11-05", [outbound_line(key, 4, 400)])
    sret = sr(api, sale, [(1, 1, 100)])["receiptno"]
    try:
        for kind, no, org in (("inbound", pret, inno), ("outbound", sret, sale)):
            detail = ok(api.get(f"/api/{kind}-return/receipts/{no}"))["receipt"]
            line = one(f"SELECT warehousecode, warehousecodename FROM {kind}return02t WHERE companyid = %s AND receiptno = %s AND lineno = 1", (C, no))
            assert no in _nos(api, kind)
            # 반품전표번호 · 원전표번호 (일부만 넣어도)
            assert _nos(api, kind, receiptno=no) == {no}
            assert no in _nos(api, kind, receiptno=no[-5:])
            assert no in _nos(api, kind, orgreceiptno=org) and _nos(api, kind, orgreceiptno=org) <= _nos(api, kind, orgreceiptno=org[-6:])
            assert not _nos(api, kind, receiptno="없는전표번호")
            # 거래처: 코드 또는 이름
            assert no in _nos(api, kind, customer=detail["customcode"])
            assert no in _nos(api, kind, customer=detail["customname"])
            assert not _nos(api, kind, customer="없는거래처zz")
            # 창고: 상세 줄의 코드 또는 이름
            assert no in _nos(api, kind, warehouse=line["warehousecode"])
            if line.get("warehousecodename"):
                assert no in _nos(api, kind, warehouse=line["warehousecodename"])
            assert not _nos(api, kind, warehouse="없는창고zz")
            # 조건을 함께 쓰면 모두 맞는 것만
            assert _nos(api, kind, receiptno=no, customer=detail["customcode"], warehouse=line["warehousecode"]) == {no}
            assert not _nos(api, kind, receiptno=no, customer="없는거래처zz")
            # 기간 밖
            assert no not in _nos(api, kind, date_from="2026-12-01", date_to="2026-12-31")
            # 예전 검색어 q 그대로
            assert no in _nos(api, kind, q=org)
    finally:
        ok(api.delete(f"/api/outbound-return/receipts/{sret}"))
        ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
        ok(api.delete(f"/api/inbound-return/receipts/{pret}"))
        ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
        assert_consistent(C, "return filters cleanup")
