"""매출 조정중량(+/−)과 원가: kg 당 원가가 그대로 유지되고, 끝까지 팔면 원가가 끝전까지 맞는지.

원가 규칙(services/inventory/stock_cost.py): 빠지는 원가 = 남은 원가 × (빠지는 총중량 ÷ 남은 중량), 마지막은 남은 원가 전부.
→ 조정(+)으로 실측 중량이 더 나가도 kg 당 원가는 같고, 판 원가 합계 + 남은 원가 = 매입 원가.
"""
from decimal import Decimal as D

import db
from helpers import T01_MASTER, create_inbound, create_outbound, inbound_line, ok, outbound_line, outbound_payload, rows
from integrity import assert_consistent
from test_90_returns import EXPENSE, sr

C = "T01"


def _lot(key):
    return rows("""SELECT qty, weight, costamt, expamt FROM currentstock01t
                   WHERE companyid = %s AND sourcetype = %s AND sourceno = %s AND sourceline = %s""", (C, *key))[0]


def _out_cost(outno):
    r = rows("SELECT SUM(costamt) AS cost, SUM(expamt) AS exp, SUM(weight) AS weight FROM iniop01t "
             "WHERE companyid = %s AND iniotype = 'OUT' AND receiptno = %s", (C, outno))[0]
    return D(r["cost"]), D(r["exp"]), D(r["weight"])


def test_adjweight_sales_keep_cost_per_kg_and_close_to_zero(api):
    # 10개 · 1,000kg · 공급가 1,000,000 + 기타비용 50,000 → 원가 1,050,000 (kg 당 1,050)
    inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", unitprice="1000")], expenses=[EXPENSE])
    start = _lot(key)
    total_cost, total_exp = D(start["costamt"]), D(start["expamt"])
    assert total_cost == D("1050000") and total_exp == D("50000"), start

    # 조정 + : 2개를 200kg + 5kg = 205kg (실측이 더 나감)
    a = create_outbound(api, "2026-11-05", [outbound_line(key, 2, 205, adjweight="5", unitprice="1000")])
    cost_a, exp_a, weight_a = _out_cost(a)
    assert (weight_a, cost_a, exp_a) == (D(205), D("215250"), D("10250")), (weight_a, cost_a, exp_a)   # 205kg × 1,050
    lot = _lot(key)
    assert (D(lot["qty"]), D(lot["weight"]), D(lot["costamt"])) == (D(8), D(795), D("834750"))
    assert D(lot["costamt"]) / D(lot["weight"]) == D(1050), "조정 + 뒤에도 남은 재고 kg 당 원가는 그대로"

    # 조정 − : 3개를 300kg − 2kg = 298kg
    b = create_outbound(api, "2026-11-06", [outbound_line(key, 3, 298, adjweight="-2", unitprice="1000")])
    cost_b, _exp_b, _w = _out_cost(b)
    assert cost_b == D("312900"), cost_b    # 298kg × 1,050

    # 수량을 다 팔지 않으면서 중량을 다 쓰면 막는다 (수량만 남은 재고 방지)
    left = _lot(key)
    response = api.post("/api/outbound-register/receipts", T01_MASTER,
                        json=outbound_payload("2026-11-07", [outbound_line(key, 2, str(left["weight"]), adjweight="0", unitprice="1000")]))
    assert response.status_code == 400 and "수량" in response.text, response.text[:300]

    # 남은 5개 · 497kg 전부 → 남은 원가 전부
    c = create_outbound(api, "2026-11-08", [outbound_line(key, 5, 497, unitprice="1000")])
    cost_c, _exp_c, _w = _out_cost(c)
    end = _lot(key)
    assert (D(end["qty"]), D(end["weight"]), D(end["costamt"]), D(end["expamt"])) == (0, 0, 0, 0), end
    assert cost_a + cost_b + cost_c == total_cost, "판 원가 합계 = 매입 원가 (끝전까지)"
    assert_consistent(C, "adjweight sales")   # 원장 · 매출이익 · 수불 독립 계산

    # 조정 + 매출의 반품: 1개 (수량 몫 102.5kg) → 판 원가의 절반이 재고로 돌아오고 kg 당 1,050 유지
    ret = sr(api, a, [(1, 1, "102.5")])["receiptno"]
    back = _lot(key)
    assert (D(back["qty"]), D(back["weight"]), D(back["costamt"])) == (D(1), D("102.5"), D("107625")), back
    assert_consistent(C, "adjweight sale returned")

    # 원가 재계산 스크립트가 저장된 원가를 그대로 다시 만든다
    from services.inventory import stock_cost
    cols = "SELECT iniotype, receiptno, lineno, costamt, expamt, feeamt FROM iniop01t WHERE companyid = %s ORDER BY 1, 2, 3"
    lots_sql = "SELECT sourcetype, sourceno, sourceline, costamt, expamt, feeamt FROM currentstock01t WHERE companyid = %s ORDER BY 1, 2, 3"
    before = (rows(cols, (C,)), rows(lots_sql, (C,)))
    with db.connect() as connection, connection.cursor() as cursor:
        result = stock_cost.rebuild_stock_costs(cursor, C)
        cursor.execute(cols, (C,))
        ledger_after = cursor.fetchall()
        cursor.execute(lots_sql, (C,))
        lots_after = cursor.fetchall()
        connection.rollback()
    assert not result["missing_lots"] and not result["weight_mismatch"], result
    assert [tuple(r.values()) for r in before[0]] == [tuple(r) for r in ledger_after], "재계산 = 저장 (수불)"
    assert [tuple(r.values()) for r in before[1]] == [tuple(r) for r in lots_after], "재계산 = 저장 (로트)"

    ok(api.delete(f"/api/outbound-return/receipts/{ret}"))
    for no in (c, b, a):
        ok(api.delete(f"/api/outbound-register/receipts/{no}"))
    restored = _lot(key)
    assert (D(restored["qty"]), D(restored["weight"]), D(restored["costamt"])) == (D(10), D(1000), total_cost), restored
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "adjweight cleanup")
