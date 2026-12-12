"""다단계 가공(한 전표 안에서 상위 공정 → 하위 공정)의 목록 금액.

가공등록 목록 · 가공현황의 공급가 · 부가세 · 합계금액 = 모든 단계 가공비 합 (가공 상세 · 거래처원장과 같은 값).
수량 · 중량은 최종 제품(하위 공정이 없는 줄)만 센다 — 같은 철을 두 번 세지 않도록.
"""
from decimal import Decimal

from helpers import D, create_inbound, inbound_line, ok, one
from integrity import assert_consistent

C = "T01"
REG = "/api/item-process-register/documents"
SEARCH = "/api/item-process-search/documents"


def _payload(src):
    # 원소재 4개 · 400kg → A(등분 200kg × 50원) → A1 · A2(절단 100kg × 10원) / B(절단 200kg, 가공비 직접 7,000원)
    return {
        "processno": None, "processdate": "2026-11-10", "customcode": "P001", "customname": "가공처A",
        "warehousecode": "W1", "warehousecodename": "본사창고", "manager": "", "description": "",   # 원소재 창고 그대로
        "sources": [{
            "stocksourcetype": src[0], "stocksourceno": src[1], "stocksourceline": src[2], "qty": "4", "weight": "400",
            "products": [
                {"clientid": "A", "processid": "1", "processcodename": "등분", "productname": "가공품A", "thickness": "1.2",
                 "width": "600", "length": "2438", "qty": "4", "qtyunit": "EA", "weight": "200", "unit": "KG", "unitprice": "50"},
                {"clientid": "A1", "parent_clientid": "A", "processid": "7", "processcodename": "절단", "productname": "가공품A1",
                 "thickness": "1.2", "width": "600", "length": "1219", "qty": "2", "qtyunit": "EA", "weight": "100",
                 "unit": "KG", "unitprice": "10"},
                {"clientid": "A2", "parent_clientid": "A", "processid": "7", "processcodename": "절단", "productname": "가공품A2",
                 "thickness": "1.2", "width": "600", "length": "1219", "qty": "2", "qtyunit": "EA", "weight": "100",
                 "unit": "KG", "unitprice": "10"},
                {"clientid": "B", "processid": "7", "processcodename": "절단", "productname": "가공품B", "thickness": "1.2",
                 "width": "619", "length": "2438", "qty": "4", "qtyunit": "EA", "weight": "200", "unit": "KG",
                 "unitprice": "0", "supplyamt": "7000"},
            ],
        }],
    }


def _row(body: dict, processno: str) -> dict:
    for key in ("items", "documents", "rows", "details"):
        for row in body.get(key) or []:
            if row.get("processno") == processno:
                return row
    raise AssertionError(f"{processno} 이 목록에 없습니다: {list(body)}")


def test_multistage_process_list_amounts_include_every_stage(api):
    inno, (src,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", unitprice="1000")])
    processno = ok(api.post(REG, json=_payload(src)))["processno"]
    try:
        detail = one("""SELECT SUM(supplyamt) AS supplyamt, SUM(vat) AS vat, SUM(unitamt) AS unitamt
                          FROM process02t WHERE companyid = %s AND processno = %s AND linetype = 'PRODUCT'""", (C, processno))
        # 상위 A 200kg × 50 = 10,000 + A1 · A2 각 1,000 + B 7,000 = 19,000 (중간 단계 A 포함)
        assert detail["supplyamt"] == D("19000")

        params = {"page": 1, "page_size": 50, "date_from": "2026-11-01", "date_to": "2026-11-30", "processno": processno}
        for url in (REG, SEARCH):
            row = _row(ok(api.get(url, params=params)), processno)
            for key in ("supplyamt", "vat", "unitamt"):
                assert Decimal(str(row[key])) == detail[key], (url, key, row[key], detail[key])
            # 수량 · 중량은 최종 제품만: A1 + A2 + B
            assert Decimal(str(row["qty"])) == D("8"), (url, row["qty"])
            assert Decimal(str(row["weight"])) == D("400"), (url, row["weight"])
        assert_consistent(C, "multistage process list")   # 거래처원장 가공처 미지급 = 모든 단계 가공비
    finally:
        ok(api.post(f"{REG}/delete", json={"processnos": [processno]}))
        ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "multistage process cleanup")
