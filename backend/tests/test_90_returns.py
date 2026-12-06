"""매입반품 · 매출반품 (inbound/outbound return): 재고 · 수불 · 원가 · 원장 · 매출이익 · 승인통제 · 월마감 · 동시성."""
from datetime import date
from decimal import Decimal

import db
from helpers import (D, T01_MASTER, T01_NOMENU, T02_MASTER, T03_APPROVER, T03_USER, create_inbound, create_outbound,
                     execute, inbound_line, inbound_payload, lot, ok, one, outbound_line, outbound_payload, rows, scalar,
                     snapshot)
from integrity import assert_consistent, expected_ledger
from test_20_stock_flows import process_payload, transfer
from test_60_concurrency_rounding import run_parallel

C = "T01"
# 매입 기타비용 거래처는 필수 (화면 · 서버 같은 규칙, 12/06) → 매입처(V001) 부담 = 예전 빈 거래처와 같은 금액 반영
EXPENSE = {"costcode": "49", "costname": "운반비", "supplyamt": "50000", "vat": "5000", "customcode": "V001", "customname": "",
           "purchaseyn": "N", "description": ""}


def pr(api, orgno, lines, receptdate="2026-11-10", user=T01_MASTER, expect=200, description="불량 반품"):
    response = api.post("/api/inbound-return/receipts", user, json={
        "receptdate": receptdate, "orgreceiptno": orgno, "description": description, "manager": "",
        "items": [{"orglineno": n, "qty": str(q), "weight": str(w)} for n, q, w in lines]})
    assert response.status_code == expect, response.text[:600]
    return response.json()


def sr(api, orgno, lines, receptdate="2026-11-12", user=T01_MASTER, expect=200, description="반품 입고"):
    response = api.post("/api/outbound-return/receipts", user, json={
        "receptdate": receptdate, "orgreceiptno": orgno, "description": description, "manager": "",
        "items": [{"orglineno": n, "qty": str(q), "weight": str(w)} for n, q, w in lines]})
    assert response.status_code == expect, response.text[:600]
    return response.json()


def ledger_row(table, receiptno, lineno=1, kind=None):
    iniotype = "OUT" if table == "PUR_RET" else "IN"
    return one("""SELECT * FROM iniop01t WHERE companyid = %s AND iniotype = %s AND iniokind = %s AND receiptno = %s AND lineno = %s""",
               (C, iniotype, table, receiptno, lineno))


def recv_pay(code):
    return expected_ledger(C).get(code, (D(0), D(0)))


# ── 매입반품 ────────────────────────────────────────────────────────────────
def test_purchase_return_partial_full_amounts_cost_and_ledger(api):
    inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", unitprice="1000")],
                                  expenses=[EXPENSE])
    assert lot(C, key)["costamt"] == D("1050000.00") and lot(C, key)["expamt"] == D("50000.00")
    pay_before = recv_pay("V001")[1]

    # 원전표 불러오기: 반품 가능 양 = 남은 재고
    original = ok(api.get(f"/api/inbound-return/originals/{inno}"))["receipt"]
    assert original["items"][0]["block_reason"] is None and D(original["items"][0]["returnable_weight"]) == D(1000)

    # 잘못된 반품: 남은 양 초과 · 수량만 다 쓰고 중량이 남음 · 원 매입보다 앞선 날짜 · 없는 줄 → 아무것도 바뀌지 않음
    before = snapshot(C)
    pr(api, inno, [(1, 11, 1100)], expect=400)
    pr(api, inno, [(1, 10, 990)], expect=400)
    pr(api, inno, [(1, 1, 100)], receptdate="2026-11-01", expect=400)
    pr(api, inno, [(2, 1, 100)], expect=400)
    assert snapshot(C) == before

    first = pr(api, inno, [(1, 3, 300)])["receiptno"]
    assert first.startswith("RI")
    line = one("SELECT * FROM inboundreturn02t WHERE companyid = %s AND receiptno = %s", (C, first))
    assert (line["supplyamt"], line["vat"], line["unitamt"]) == (D("300000.00"), D("30000.00"), D("330000.00"))
    ledger = ledger_row("PUR_RET", first)
    assert (ledger["costamt"], ledger["expamt"], ledger["qty"], ledger["weight"]) == (D("315000.00"), D("15000.00"), D(3), D(300))
    assert (lot(C, key)["qty"], lot(C, key)["weight"], lot(C, key)["costamt"]) == (D(7), D(700), D("735000.00"))
    assert recv_pay("V001")[1] == pay_before - D(300000)
    assert_consistent(C, "purchase return partial")

    # 원 매입 삭제 불가 (반품이 붙어 있음), 메시지에 반품번호
    response = api.delete(f"/api/inbound-register/receipts/{inno}")
    assert response.status_code == 409 and first in response.text

    second = pr(api, inno, [(1, 7, 700)])["receiptno"]
    total = one("""SELECT SUM(supplyamt) s, SUM(vat) v FROM inboundreturn02t WHERE companyid = %s AND orgreceiptno = %s""", (C, inno))
    assert (total["s"], total["v"]) == (D("1000000.00"), D("100000.00")), "끝 반품은 남은 금액 전부"
    assert (lot(C, key)["qty"], lot(C, key)["weight"], lot(C, key)["costamt"], lot(C, key)["expamt"]) == (0, 0, 0, 0)
    assert pr(api, inno, [(1, 1, 1)], expect=400)   # 다 반품한 뒤 더 없음
    assert_consistent(C, "purchase return full")

    # 매출이익: 매입반품 줄 = 부대비용(운반비) 몫 손실, 물품대금은 0
    gp = ok(api.get("/api/gross-profit/analysis", params={"date_from": "2026-11-01", "date_to": "2026-11-30"}))
    rows_pr = [r for r in gp["items"] if r["receiptno"] in (first, second)]
    assert {r["doc_kind"] for r in rows_pr} == {"PURCHASE_RETURN"}
    assert sum(D(r["purchase_cost"]) for r in rows_pr) == D(50000) and sum(D(r["purchase_amt"]) for r in rows_pr) == 0
    assert sum(D(r["profit_amt"]) for r in rows_pr) == D(-50000)

    # 매입현황: 마이너스 줄
    search = ok(api.get("/api/inbound-search/details", params={"date_from": "2026-11-01", "date_to": "2026-11-30", "receiptno": "RI"}))
    assert {r["kind_label"] for r in search["items"]} == {"매입반품"} and sum(D(r["supplyamt"]) for r in search["items"]) == D(-1000000)

    # 반품 삭제 → 로트 그대로 돌아오고 원 매입 삭제 가능
    ok(api.delete(f"/api/inbound-return/receipts/{second}"))
    ok(api.delete(f"/api/inbound-return/receipts/{first}"))
    assert (lot(C, key)["qty"], lot(C, key)["weight"], lot(C, key)["costamt"], lot(C, key)["expamt"]) == (D(10), D(1000), D("1050000.00"), D("50000.00"))
    assert recv_pay("V001")[1] == pay_before
    assert_consistent(C, "purchase returns deleted")
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "purchase return cleanup")


def test_purchase_return_blocked_once_stock_used(api):
    inno, (k1, k2, k3) = create_inbound(api, "2026-11-02", lines=[
        inbound_line(qty="10", weight="1000"), inbound_line(qty="10", weight="1000"), inbound_line(qty="10", weight="1000")])
    # 일부 반품 후 남은 재고를 팔면 그 뒤로는 반품 불가
    part = pr(api, inno, [(1, 2, 200)])["receiptno"]
    sale = create_outbound(api, "2026-11-05", [outbound_line(k1, 1, 100)])
    before = snapshot(C)
    response = api.post("/api/inbound-return/receipts", json={"receptdate": "2026-11-10", "orgreceiptno": inno, "items": [
        {"orglineno": 1, "qty": "1", "weight": "100"}]})
    assert response.status_code == 400 and "매출" in response.text
    assert snapshot(C) == before
    lines = {line["lineno"]: line for line in ok(api.get(f"/api/inbound-return/originals/{inno}"))["receipt"]["items"]}
    assert lines[1]["block_reason"] == "매출 사용" and D(lines[1]["returnable_qty"]) == 0
    assert lines[2]["block_reason"] is None

    # 팔린 뒤 전량 매출반품으로 수량이 돌아와도 매입반품은 불가 (사용 기록으로 판단)
    back = sr(api, sale, [(1, 1, 100)])["receiptno"]
    assert lot(C, k1)["qty"] == D(8)
    pr(api, inno, [(1, 1, 100)], expect=400)

    # 가공 · 재고이동에 쓰인 줄도 불가
    process = ok(api.post("/api/item-process-register/documents", json=process_payload(k2, processdate="2026-11-06")))
    pr(api, inno, [(2, 1, 100)], expect=400)
    moved = transfer(api, "2026-11-06", "W1", "W2", [(k3, 1)])["receiptno"]
    pr(api, inno, [(3, 1, 100)], expect=400)
    assert_consistent(C, "purchase return blocked")

    # 정리: 반품을 먼저 지워야 원전표 · 사용 전표를 지울 수 있다
    assert api.delete(f"/api/outbound-register/receipts/{sale}").status_code == 409   # 매출반품이 붙음
    ok(api.delete(f"/api/outbound-return/receipts/{back}"))
    ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
    ok(api.post("/api/item-process-register/documents/delete", json={"processnos": [process["processno"]]}))
    ok(api.delete(f"/api/inoutmove-register/documents/{moved}"))
    ok(api.delete(f"/api/inbound-return/receipts/{part}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "purchase return blocked cleanup")


# ── 매출반품 ────────────────────────────────────────────────────────────────
def test_sales_return_cost_restore_ledger_profit_and_protection(api):
    inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", unitprice="1000")],
                                  expenses=[EXPENSE])
    sale = create_outbound(api, "2026-11-05", [outbound_line(key, 6, 600, unitprice="1500")])
    sold = one("SELECT costamt, expamt FROM iniop01t WHERE companyid = %s AND iniotype = 'OUT' AND receiptno = %s", (C, sale))
    assert (sold["costamt"], sold["expamt"]) == (D("630000.00"), D("30000.00"))
    recv_before = recv_pay("C001")[0]

    before = snapshot(C)
    sr(api, sale, [(1, 7, 700)], expect=400)            # 판 양 초과
    sr(api, sale, [(1, 6, 590)], expect=400)            # 수량 전부인데 중량이 남음
    sr(api, sale, [(1, 1, 100)], receptdate="2026-11-04", expect=400)   # 원 매출보다 앞선 날
    assert snapshot(C) == before

    first = sr(api, sale, [(1, 2, 200)])["receiptno"]
    assert first.startswith("RO")
    back = ledger_row("SAL_RET", first)
    assert (back["costamt"], back["expamt"]) == (D("210000.00"), D("10000.00")), "판 원가 × 반품 비율"
    line = one("SELECT * FROM outboundreturn02t WHERE companyid = %s AND receiptno = %s", (C, first))
    assert (line["supplyamt"], line["vat"]) == (D("300000.00"), D("30000.00"))
    assert (lot(C, key)["qty"], lot(C, key)["weight"], lot(C, key)["costamt"]) == (D(6), D(600), D("630000.00"))
    assert recv_pay("C001")[0] == recv_before - D(300000)
    assert_consistent(C, "sales return partial")

    # 반품이 붙은 매출: 수정 · 삭제 · 단가 수정 불가, 담당자는 가능
    snap = snapshot(C)
    edit = outbound_payload("2026-11-05", [outbound_line(key, 5, 500, unitprice="1500")], receiptno=sale, is_new=False)
    assert api.put("/api/outbound-register/receipts", json=edit).status_code == 400
    assert api.delete(f"/api/outbound-register/receipts/{sale}").status_code == 409
    assert api.patch(f"/api/outbound-register/receipts/{sale}/sales-fields", json={"prices": [{"lineno": 1, "unitprice": "1600"}]}).status_code == 400
    assert snapshot(C) == snap
    ok(api.patch(f"/api/outbound-register/receipts/{sale}/sales-fields", json={"manager": "반품담당"}))
    detail = ok(api.get(f"/api/outbound-register/receipts/{sale}"))["receipt"]
    assert detail["edit_lock"] and "매출반품" in detail["edit_lock"]

    # 매출이익: 반품한 날 매출 − · 원가 −
    gp = ok(api.get("/api/gross-profit/analysis", params={"date_from": "2026-11-01", "date_to": "2026-11-30"}))
    mine = [r for r in gp["items"] if r["receiptno"] in (sale, first)]
    assert sum(D(r["sales_amt"]) for r in mine) == D(600000)
    assert sum(D(r["purchase_amt"]) + D(r["purchase_cost"]) for r in mine) == D(420000)
    # 매출현황: 마이너스 줄
    out = ok(api.get("/api/outbound-search/details", params={"date_from": "2026-11-01", "date_to": "2026-11-30", "receiptno": first}))
    assert [(r["kind_label"], D(r["supplyamt"])) for r in out["items"]] == [("매출반품", D(-300000))]

    # 나머지 전량 반품 → 판 원가 · 금액과 끝전까지 일치
    second = sr(api, sale, [(1, 4, 400)])["receiptno"]
    restored = scalar("""SELECT SUM(i.costamt) FROM iniop01t i JOIN outboundreturn02t x ON x.companyid = i.companyid
                           AND x.receiptno = i.receiptno AND x.lineno = i.lineno
                         WHERE i.companyid = %s AND i.iniokind = 'SAL_RET' AND x.orgreceiptno = %s""", (C, sale))
    assert restored == D("630000.00")
    assert (lot(C, key)["qty"], lot(C, key)["costamt"]) == (D(10), D("1050000.00"))
    lines = ok(api.get(f"/api/outbound-return/originals/{sale}"))["receipt"]["items"]
    assert lines[0]["block_reason"] == "반품 완료"
    assert_consistent(C, "sales return full")

    # 되돌린 재고를 다시 팔면 그 반품은 삭제 불가 → 그 매출을 지우면 가능
    resale = create_outbound(api, "2026-11-20", [outbound_line(key, 10, 1000, unitprice="1400")])
    snap = snapshot(C)
    assert api.delete(f"/api/outbound-return/receipts/{second}").status_code == 409
    detail = ok(api.get(f"/api/outbound-return/receipts/{second}"))["receipt"]
    assert detail["edit_lock"]
    assert snapshot(C) == snap
    ok(api.delete(f"/api/outbound-register/receipts/{resale}"))
    ok(api.delete(f"/api/outbound-return/receipts/{second}"))
    ok(api.delete(f"/api/outbound-return/receipts/{first}"))
    assert (lot(C, key)["qty"], lot(C, key)["costamt"]) == (D(4), D("420000.00"))
    assert recv_pay("C001")[0] == recv_before
    assert_consistent(C, "sales returns deleted")
    ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "sales return cleanup")


def test_split_returns_round_to_exact_totals(api):
    # 끝전이 나는 단가 · 중량: 세 번 나눠 반품해도 합계 = 원 줄 (금액 · 부가세 · 원가)
    inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="3", weight="1000", unitprice="333.33")])
    sale = create_outbound(api, "2026-11-05", [outbound_line(key, 3, 1000, unitprice="777.77")])
    returns = [sr(api, sale, [(1, 1, w)])["receiptno"] for w in ("333", "333")] + [sr(api, sale, [(1, 1, "334")])["receiptno"]]
    org = one("SELECT supplyamt, vat FROM outbound02t WHERE companyid = %s AND receiptno = %s", (C, sale))
    got = one("SELECT SUM(supplyamt) s, SUM(vat) v FROM outboundreturn02t WHERE companyid = %s AND orgreceiptno = %s", (C, sale))
    assert (got["s"], got["v"]) == (org["supplyamt"], org["vat"])
    assert lot(C, key)["costamt"] == D("333330.00"), "전량 반품 → 로트 원가 원래대로"
    assert_consistent(C, "split sales returns")
    for no in reversed(returns):
        ok(api.delete(f"/api/outbound-return/receipts/{no}"))
    ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
    # 매입반품도 같은 방식 (수량 기준 단가: 3개를 1개씩)
    inno2, (key2,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="3", weight="1000", unitprice="100000.01", unit="3")])
    prs = [pr(api, inno2, [(1, 1, w)])["receiptno"] for w in ("333", "333", "334")]
    org = one("SELECT supplyamt, vat FROM inbound02t WHERE companyid = %s AND receiptno = %s", (C, inno2))
    got = one("SELECT SUM(supplyamt) s, SUM(vat) v FROM inboundreturn02t WHERE companyid = %s AND orgreceiptno = %s", (C, inno2))
    assert (got["s"], got["v"]) == (org["supplyamt"], org["vat"])
    assert one("SELECT supplyamt FROM inboundreturn02t WHERE companyid = %s AND receiptno = %s", (C, prs[0]))["supplyamt"] == D("100000.01")
    assert_consistent(C, "split purchase returns")
    for no in prs:
        ok(api.delete(f"/api/inbound-return/receipts/{no}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno2}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "split cleanup")


def test_return_screens_history_and_lot_cost_trail(api):
    inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000")])
    sale = create_outbound(api, "2026-11-05", [outbound_line(key, 4, 400)])
    back = sr(api, sale, [(1, 1, 100)])["receiptno"]
    ret = pr(api, inno, [(1, 1, 100)], expect=400)   # 이미 팔린 로트
    assert "매출" in ret["detail"]
    # 목록 · 상세 · 원전표 목록
    listing = ok(api.get("/api/outbound-return/receipts", params={"q": sale}))
    assert [row["receiptno"] for row in listing["items"]] == [back] and listing["items"][0]["orgreceiptno"] == sale
    detail = ok(api.get(f"/api/outbound-return/receipts/{back}"))["receipt"]
    assert detail["orgreceiptno"] == sale and detail["items"][0]["costamt"] is not None and detail["edit_lock"] is None
    originals = ok(api.get("/api/outbound-return/originals", params={"q": sale}))["items"]
    assert originals[0]["receiptno"] == sale and D(originals[0]["returned_weight"]) == D(100)
    # 재고수불: 상세구분으로 찾기
    hist = ok(api.get("/api/iniop-stock/items", params={"iniotype": "SAL_RET", "date_from": "2026-11-01", "date_to": "2026-11-30"}))
    assert [item["receiptno"] for item in hist["items"]] == [back]
    # 로트 원가 이력: 매출 → 매출반품(되돌림) 단계, 산식 일치
    trail = ok(api.get("/api/current-stock/lots/cost-history", params={"sourcetype": key[0], "sourceno": key[1], "sourceline": key[2]}))
    steps = trail["steps"]
    assert [s["kind"] for s in steps] == ["OUT", "SAL_RET"] and all(s["matches"] for s in steps)
    summary = trail["summary"]
    assert summary["balanced"]
    # 다른 회사는 볼 수 없고, 메뉴 권한 없으면 403
    assert api.get(f"/api/outbound-return/receipts/{back}", T02_MASTER).status_code == 404
    sr(api, sale, [(1, 1, 100)], user=T02_MASTER, expect=400)
    assert api.get("/api/outbound-return/receipts", T01_NOMENU).status_code == 403
    assert api.get("/api/inbound-return/receipts", T01_NOMENU).status_code == 403
    ok(api.delete(f"/api/outbound-return/receipts/{back}"))
    ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "return screens cleanup")


def test_transfer_delete_blocked_after_sale_and_full_return(api):
    """재고이동 삭제는 지금 남은 양이 아니라 사용 기록으로 막는다 (매출 뒤 전량 반품되어 양이 돌아와도)."""
    inno, (src,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", warehouse="W1")])
    moved_no = transfer(api, "2026-11-03", "W1", "W2", [(src, 4)])["receiptno"]
    moved = ("INBOUND", moved_no, 2)
    sale = create_outbound(api, "2026-11-05", [outbound_line(moved, 4, 400)])
    back = sr(api, sale, [(1, 4, 400)])["receiptno"]
    assert lot(C, moved)["qty"] == D(4)
    before = snapshot(C)
    assert api.delete(f"/api/inoutmove-register/documents/{moved_no}").status_code == 409
    assert snapshot(C) == before
    ok(api.delete(f"/api/outbound-return/receipts/{back}"))
    ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
    ok(api.delete(f"/api/inoutmove-register/documents/{moved_no}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "transfer hole cleanup")


def test_opening_stock_reprice_with_sales_return(api):
    from test_20_stock_flows import stand_item
    before_lines = {r["lineno"] for r in rows("SELECT lineno FROM standstock01t WHERE companyid = %s", (C,))}
    ok(api.post("/api/stock-stand/items", json={"standdate": "2026-11-01", "items": [stand_item(qty="10", weight="1000")]}))
    (lineno,) = [r["lineno"] for r in rows("SELECT lineno FROM standstock01t WHERE companyid = %s", (C,)) if r["lineno"] not in before_lines]
    key = ("OPENING", scalar("SELECT sourceno FROM currentstock01t WHERE companyid = %s AND sourcetype = 'OPENING' AND sourceline = %s",
                             (C, lineno)), lineno)
    sale = create_outbound(api, "2026-11-05", [outbound_line(key, 6, 600)])
    back = sr(api, sale, [(1, 3, 300)])["receiptno"]
    ok(api.put("/api/stock-stand/items/prices", json={"items": [{"lineno": lineno, "unit": "1", "unitprice": "1100"}]}))
    sold = scalar("SELECT costamt FROM iniop01t WHERE companyid = %s AND iniotype = 'OUT' AND receiptno = %s", (C, sale))
    restored = ledger_row("SAL_RET", back)["costamt"]
    assert (sold, restored) == (D("660000.00"), D("330000.00")), "새 단가로 매출 · 반품 원가 모두 다시 나눔"
    assert lot(C, key)["costamt"] == D(1100000) - sold + restored
    assert_consistent(C, "opening reprice with return")
    ok(api.delete(f"/api/outbound-return/receipts/{back}"))
    ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
    ok(api.delete("/api/stock-stand/items", json={"delete_all": False, "linenos": [lineno]}))
    assert_consistent(C, "opening reprice cleanup")


def test_rebuild_stock_costs_reproduces_return_costs(api):
    from services.inventory import stock_cost
    inno, (k1, k2) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", unitprice="1234.5"),
                                                             inbound_line(qty="7", weight="777", unitprice="999")],
                                    expenses=[EXPENSE])
    p1 = pr(api, inno, [(2, 2, 222)])["receiptno"]
    sale = create_outbound(api, "2026-11-05", [outbound_line(k1, 5, 500), outbound_line(k2, 5, 555)])
    s1 = sr(api, sale, [(1, 2, 200), (2, 1, 111)])["receiptno"]
    s2 = sr(api, sale, [(1, 3, 300)], receptdate="2026-11-13")["receiptno"]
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
    assert [tuple(r.values()) for r in before[0]] == [tuple(r) for r in ledger_after], "재계산 결과 = 저장 결과 (수불)"
    assert [tuple(r.values()) for r in before[1]] == [tuple(r) for r in lots_after], "재계산 결과 = 저장 결과 (로트)"
    assert_consistent(C, "rebuild with returns")
    for no in (s2, s1):
        ok(api.delete(f"/api/outbound-return/receipts/{no}"))
    ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
    ok(api.delete(f"/api/inbound-return/receipts/{p1}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "rebuild cleanup")


def test_concurrent_returns_never_exceed(api):
    inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000")])
    # 같은 매입 줄: 매입반품 6개 vs 매출 6개 동시 → 하나만
    results = run_parallel([
        lambda: api.post("/api/inbound-return/receipts", json={"receptdate": "2026-11-10", "orgreceiptno": inno,
                                                               "items": [{"orglineno": 1, "qty": "6", "weight": "600"}]}),
        lambda: api.post("/api/outbound-register/receipts", json=outbound_payload("2026-11-05", [outbound_line(key, 6, 600)])),
    ])
    codes = sorted(r.status_code for r in results)
    assert codes == [200, 400], [r.text[:200] for r in results]
    assert_consistent(C, "pr vs sale race")
    pr_no = scalar("SELECT receiptno FROM inboundreturn01t WHERE companyid = %s AND orgreceiptno = %s", (C, inno))
    sale_no = scalar("SELECT receiptno FROM outbound01t WHERE companyid = %s AND receiptno IN "
                     "(SELECT receiptno FROM outbound02t WHERE companyid = %s AND stocksourceno = %s)", (C, C, inno))
    if pr_no:
        ok(api.delete(f"/api/inbound-return/receipts/{pr_no}"))
    if sale_no:
        ok(api.delete(f"/api/outbound-register/receipts/{sale_no}"))
    # 같은 매출 줄을 두 사람이 동시에 6개씩 반품 (판 10개) → 하나만
    sale = create_outbound(api, "2026-11-05", [outbound_line(key, 10, 1000)])
    results = run_parallel([
        (lambda: api.post("/api/outbound-return/receipts", json={"receptdate": "2026-11-12", "orgreceiptno": sale,
                                                                "items": [{"orglineno": 1, "qty": "6", "weight": "600"}]}))
        for _ in range(2)])
    assert sorted(r.status_code for r in results) == [200, 400], [r.text[:200] for r in results]
    assert scalar("SELECT SUM(qty) FROM outboundreturn02t WHERE companyid = %s AND orgreceiptno = %s", (C, sale)) == D(6)
    assert_consistent(C, "double sales return race")
    # 반품 저장 중 원 매출 수정 동시 → 둘 다 성공해도 정합 (반품 뒤 수정은 막힘)
    for no in [r["receiptno"] for r in rows("SELECT receiptno FROM outboundreturn01t WHERE companyid = %s", (C,))]:
        ok(api.delete(f"/api/outbound-return/receipts/{no}"))
    ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "concurrency cleanup")


def test_double_submit_with_request_key(api):
    inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000")])
    payload = {"receptdate": "2026-11-10", "orgreceiptno": inno, "request_key": "pr-double-0001",
               "items": [{"orglineno": 1, "qty": "1", "weight": "100"}]}
    results = run_parallel([lambda: api.post("/api/inbound-return/receipts", json=payload) for _ in range(3)])
    assert sorted(r.status_code for r in results) == [200, 400, 400]
    assert scalar("SELECT COUNT(*) FROM inboundreturn01t WHERE companyid = %s AND orgreceiptno = %s", (C, inno)) == 1
    no = scalar("SELECT receiptno FROM inboundreturn01t WHERE companyid = %s AND orgreceiptno = %s", (C, inno))
    ok(api.delete(f"/api/inbound-return/receipts/{no}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "double submit cleanup")


def test_month_close_blocks_returns(api):
    inno, (key,) = create_inbound(api, "2026-09-02", lines=[inbound_line(qty="10", weight="1000")])
    sale = create_outbound(api, "2026-09-05", [outbound_line(key, 4, 400)])
    back = sr(api, sale, [(1, 1, 100)], receptdate="2026-09-20")["receiptno"]
    ok(api.post("/api/month-close/close", json={"month": "2026-09"}))
    try:
        before = snapshot(C)
        sr(api, sale, [(1, 1, 100)], receptdate="2026-09-25", expect=400)
        assert api.delete(f"/api/outbound-return/receipts/{back}").status_code == 409
        assert ok(api.get(f"/api/outbound-return/receipts/{back}"))["receipt"]["edit_lock"]
        assert snapshot(C) == before
        # 마감된 달의 매출도 다음 달 날짜로는 반품 가능 (새 전표)
        later = sr(api, sale, [(1, 1, 100)], receptdate="2026-10-02")["receiptno"]
        assert_consistent(C, "return after close")
        ok(api.delete(f"/api/outbound-return/receipts/{later}"))
        # DB 트리거도 막는다
        with db.connect() as connection, connection.cursor() as cursor:
            try:
                cursor.execute("DELETE FROM outboundreturn01t WHERE companyid = %s AND receiptno = %s", (C, back))
                raise AssertionError("month-close trigger did not fire")
            except Exception as error:  # noqa: BLE001
                assert "마감" in str(error)
                connection.rollback()
    finally:
        ok(api.post("/api/month-close/reopen", json={"month": "2026-09"}))
    ok(api.delete(f"/api/outbound-return/receipts/{back}"))
    ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "month close cleanup")


# ── 승인통제 (T03) ───────────────────────────────────────────────────────────
def _policy(target, on_create="N", on_delete="N"):
    execute("""INSERT INTO control_policy01t (companyid, companyname, target, on_create, on_update, on_delete, created_by)
               VALUES ('T03', 'x', %s, %s, 'N', %s, 'pytest')
               ON CONFLICT (companyid, target) DO UPDATE SET on_create = EXCLUDED.on_create, on_delete = EXCLUDED.on_delete""",
            (target, on_create, on_delete))


def test_return_approval_requests_reservations_and_credit(api):
    T = "T03"
    _policy("INBOUND_RETURN", on_create="Y", on_delete="Y")
    _policy("OUTBOUND_RETURN", on_create="Y", on_delete="Y")
    try:
        inno, (key,) = create_inbound(api, "2026-11-02", user=T03_APPROVER, lines=[inbound_line(qty="10", weight="1000")])
        # 매입반품 요청 → 반품할 재고 예약 (그동안 매출 불가), 승인하면 반품 전표
        body = pr(api, inno, [(1, 6, 600)], user=T03_USER)
        assert body.get("pending_approval") is True, body
        req = one("SELECT * FROM approval_request01t WHERE companyid = %s AND requestno = %s", (T, body["requestno"]))
        assert req["target"] == "INBOUND_RETURN" and D(req["amount"]) == D(600000)
        assert [(r["sourceno"], D(r["qty"])) for r in req["reservations"]] == [(inno, D(6))]
        assert scalar("SELECT COUNT(*) FROM inboundreturn01t WHERE companyid = %s", (T,)) == 0
        response = api.post("/api/outbound-register/receipts", T03_APPROVER, json=outbound_payload("2026-11-05", [outbound_line(key, 5, 500)]))
        assert response.status_code == 400, response.text
        detail = ok(api.get(f"/api/control/requests/{body['requestno']}", T03_APPROVER))
        assert detail["lines"] and detail["lines"][0]["itemname"] and detail["party"] == "매입처A"
        result = ok(api.post(f"/api/control/requests/{body['requestno']}/approve", T03_APPROVER))
        prno = result["result_no"]
        assert prno.startswith("RI") and lot(T, key)["qty"] == D(4)
        assert_consistent(T, "approved purchase return")

        # 판매 후 매출반품 요청 → 원 매출 수정 · 삭제 불가 (요청 대기 중), 승인
        sale = ok(api.post("/api/outbound-register/receipts", T03_APPROVER, json=outbound_payload("2026-11-05", [outbound_line(key, 4, 400)])))["receiptno"]
        body = sr(api, sale, [(1, 2, 200)], user=T03_USER)
        assert body.get("pending_approval") is True, body
        assert api.delete(f"/api/outbound-register/receipts/{sale}", T03_APPROVER).status_code == 409
        assert ok(api.get(f"/api/outbound-register/receipts/{sale}", T03_APPROVER))["receipt"]["edit_lock"]
        srno = ok(api.post(f"/api/control/requests/{body['requestno']}/approve", T03_APPROVER))["result_no"]
        assert srno.startswith("RO") and lot(T, key)["qty"] == D(2)
        assert_consistent(T, "approved sales return")

        # 매출반품 삭제 요청: 되돌린 재고 예약 + (여신 통제) 한도 초과면 사유 CREDIT
        execute("UPDATE customer01t SET creditlimit = 100 WHERE companyid = 'T03' AND customercode = 'C001'")
        execute("""INSERT INTO control_policy01t (companyid, companyname, target, on_create, on_update, on_delete, created_by)
                   VALUES ('T03', 'x', 'CREDIT', 'Y', 'N', 'N', 'pytest')
                   ON CONFLICT (companyid, target) DO UPDATE SET on_create = 'Y'""")
        _policy("OUTBOUND_RETURN", on_create="Y", on_delete="N")   # 삭제 통제는 꺼도 여신 초과면 승인요청
        body = ok(api.delete(f"/api/outbound-return/receipts/{srno}", T03_USER))
        assert body.get("pending_approval") is True and body["reason"] == "CREDIT", body
        req = one("SELECT * FROM approval_request01t WHERE companyid = %s AND requestno = %s", (T, body["requestno"]))
        assert [(r["sourceno"], D(r["qty"])) for r in req["reservations"]] == [(inno, D(2))]
        ok(api.post(f"/api/control/requests/{body['requestno']}/reject", T03_APPROVER, json={"reason": "한도"}))
        execute("UPDATE customer01t SET creditlimit = NULL WHERE companyid = 'T03' AND customercode = 'C001'")
        execute("UPDATE control_policy01t SET on_create = 'N' WHERE companyid = 'T03' AND target = 'CREDIT'")

        # 매입반품 삭제 요청 → 승인
        body = ok(api.delete(f"/api/inbound-return/receipts/{prno}", T03_USER))
        assert body.get("pending_approval") is True
        assert api.delete(f"/api/inbound-return/receipts/{prno}", T03_APPROVER).status_code == 409   # 대기 중엔 누구도
        ok(api.post(f"/api/control/requests/{body['requestno']}/approve", T03_APPROVER))
        assert scalar("SELECT COUNT(*) FROM inboundreturn01t WHERE companyid = %s", (T,)) == 0
        ok(api.delete(f"/api/outbound-return/receipts/{srno}", T03_APPROVER))
        ok(api.delete(f"/api/outbound-register/receipts/{sale}", T03_APPROVER))
        assert_consistent(T, "return approval cleanup")
    finally:
        execute("DELETE FROM control_policy01t WHERE companyid = 'T03' AND target IN ('INBOUND_RETURN', 'OUTBOUND_RETURN', 'CREDIT')")
        execute("UPDATE customer01t SET creditlimit = NULL WHERE companyid = 'T03'")


def test_profit_summary_path_matches_detail_with_returns(api):
    """홈 · 매출이익 분석(현황판)이 쓰는 경량 계산 = 매출이익 현황 상세 계산 (반품 줄 포함)."""
    from services.outbound import GrossProfit, GrossProfitDashboard
    inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", unitprice="1000")],
                                  expenses=[EXPENSE])
    sale = create_outbound(api, "2026-11-05", [outbound_line(key, 6, 600, unitprice="1500")])
    back = sr(api, sale, [(1, 2, 200)])["receiptno"]
    inno2, _ = create_inbound(api, "2026-11-03", lines=[inbound_line(qty="5", weight="500", unitprice="1200")], expenses=[EXPENSE])
    ret = pr(api, inno2, [(1, 2, 200)])["receiptno"]
    detail = GrossProfit.analyze(C, date(2026, 11, 1), date(2026, 11, 30))["total"]
    summary = GrossProfitDashboard.dashboard(C, date(2026, 11, 1), date(2026, 11, 30), include_last_year=False)["total"]
    assert round(summary["sales"], 2) == round(float(detail["sales_amt"]) + float(detail["sales_plus"]), 2)
    assert round(summary["profit"], 2) == round(float(detail["profit_amt"]), 2)
    assert round(summary["cost_of_goods"], 2) == round(sum(float(detail[k]) for k in ("purchase_amt", "purchase_cost", "process_amt", "material_amt")), 2)
    ok(api.delete(f"/api/inbound-return/receipts/{ret}"))
    ok(api.delete(f"/api/outbound-return/receipts/{back}"))
    ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno2}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "summary path cleanup")


def test_original_line_picker_lists_lines_with_same_rules(api):
    """원전표 줄 선택 창: 줄을 펼쳐 보여 주고, '반품 가능만'은 저장 규칙과 같은 줄만 (매출된 줄 · 전량 반품된 줄 제외)."""
    inno, (key1, key2) = create_inbound(api, "2026-11-02", lines=[
        inbound_line(qty="10", weight="1000", unitprice="1000"), inbound_line(qty="4", weight="400", unitprice="1000")])
    sale = create_outbound(api, "2026-11-05", [outbound_line(key1, 2, 200)])
    p = {"date_from": "2026-11-01", "date_to": "2026-11-30", "receiptno": inno}

    lines = ok(api.get("/api/inbound-return/original-lines", params=p))["items"]
    assert [(r["receiptno"], r["lineno"]) for r in lines] == [(inno, 2)], "매출에 쓰인 1행은 빠진다"
    assert D(lines[0]["returnable_weight"]) == D(400) and lines[0]["block_reason"] is None
    every = ok(api.get("/api/inbound-return/original-lines", params={**p, "only_returnable": False}))
    assert every["total"] == 2 and {r["lineno"]: r["block_reason"] for r in every["items"]} == {1: "매출 사용", 2: None}
    # 같은 원전표의 get_original 과 같은 판단
    detail = {r["lineno"]: r["block_reason"] for r in ok(api.get(f"/api/inbound-return/originals/{inno}"))["receipt"]["items"]}
    assert detail == {1: "매출 사용", 2: None}
    # '반품 가능만' = '전체' 중 불가 사유가 없는 줄 (빠른 조회 경로와 자세한 판정이 같은 규칙인지, 일부 반품 · 원전표 여러 장 섞어서)
    part = pr(api, inno, [(2, 1, 100)])["receiptno"]
    inno2, _ = create_inbound(api, "2026-11-03", lines=[inbound_line(qty="3", weight="300"), inbound_line(qty="2", weight="200")])
    wide = {"date_from": "2026-11-01", "date_to": "2026-11-30"}
    for kind in ("inbound", "outbound"):
        everything = ok(api.get(f"/api/{kind}-return/original-lines", params={**wide, "only_returnable": False, "page_size": 100}))["items"]
        fast = ok(api.get(f"/api/{kind}-return/original-lines", params={**wide, "page_size": 100}))
        expect = [(r["receiptno"], r["lineno"]) for r in everything if r["block_reason"] is None]
        assert [(r["receiptno"], r["lineno"]) for r in fast["items"]] == expect and fast["total"] == len(expect), kind
    ok(api.delete(f"/api/inbound-return/receipts/{part}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno2}"))
    # 조회조건 (품명 · 두께 불일치면 없음)
    assert ok(api.get("/api/inbound-return/original-lines", params={**p, "item_search": "없는품명"}))["total"] == 0

    out = ok(api.get("/api/outbound-return/original-lines", params={**p, "receiptno": sale}))["items"]
    assert len(out) == 1 and D(out[0]["returnable_weight"]) == D(200) and out[0]["customcode"] == "C001"
    back = sr(api, sale, [(1, 2, 200)])["receiptno"]
    assert ok(api.get("/api/outbound-return/original-lines", params={**p, "receiptno": sale}))["total"] == 0, "전량 반품된 줄은 빠진다"
    gone = ok(api.get("/api/outbound-return/original-lines", params={**p, "receiptno": sale, "only_returnable": False}))["items"]
    assert gone[0]["block_reason"] == "반품 완료"

    ok(api.delete(f"/api/outbound-return/receipts/{back}"))
    ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "line picker cleanup")


def test_lock_messages_name_the_blocking_documents(api):
    """매입등록은 반품이 붙은 걸 미리 알려 주고, 매출반품 삭제 불가는 다시 쓴 전표번호를 알려 준다."""
    inno, (k1, k2) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000"), inbound_line(qty="10", weight="1000")])
    assert ok(api.get(f"/api/inbound-register/receipts/{inno}"))["receipt"]["delete_lock"] is None
    ret = pr(api, inno, [(2, 1, 100)])["receiptno"]
    lock = ok(api.get(f"/api/inbound-register/receipts/{inno}"))["receipt"]["delete_lock"]
    assert ret in lock and "삭제할 수 없습니다" in lock
    sale = create_outbound(api, "2026-11-05", [outbound_line(k1, 10, 1000)])
    back = sr(api, sale, [(1, 3, 300)], receptdate="2026-11-06")["receiptno"]
    resale = create_outbound(api, "2026-11-07", [outbound_line(k1, 3, 300)])
    assert resale in ok(api.get(f"/api/outbound-return/receipts/{back}"))["receipt"]["edit_lock"]
    response = api.delete(f"/api/outbound-return/receipts/{back}")
    assert response.status_code == 409 and resale in response.text
    assert "매출반품" in ok(api.get(f"/api/outbound-register/receipts/{sale}"))["receipt"]["edit_lock"]
    ok(api.delete(f"/api/outbound-register/receipts/{resale}"))
    ok(api.delete(f"/api/outbound-return/receipts/{back}"))
    ok(api.delete(f"/api/outbound-register/receipts/{sale}"))
    ok(api.delete(f"/api/inbound-return/receipts/{ret}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))
    assert_consistent(C, "lock messages cleanup")


def test_outbound_edit_and_sales_return_on_crossed_lots_never_deadlock(api):
    """매출 X 가 로트 A · B, 매출 Y 가 B 를 쓸 때 Y 를 A 까지 쓰게 고치는 것과 X 의 매출반품이 동시에 와도 교착(500) 없이 끝난다."""
    import os
    for round_no in range(int(os.getenv("CROSSED_ROUNDS", "6"))):
        inno, (ka, kb) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000"), inbound_line(qty="10", weight="1000")])
        x = create_outbound(api, "2026-11-05", [outbound_line(ka, 2, 200), outbound_line(kb, 2, 200)])
        y = create_outbound(api, "2026-11-05", [outbound_line(kb, 2, 200)])
        edit = outbound_payload("2026-11-05", [outbound_line(kb, 2, 200), outbound_line(ka, 2, 200)], receiptno=y, is_new=False)
        calls = [lambda: api.put("/api/outbound-register/receipts", json=edit),
                 lambda: api.post("/api/outbound-return/receipts", json={"receptdate": "2026-11-06", "orgreceiptno": x, "items": [
                     {"orglineno": 1, "qty": "1", "weight": "100"}, {"orglineno": 2, "qty": "1", "weight": "100"}]})]
        results = run_parallel(calls)
        assert all(not isinstance(r, Exception) and r.status_code == 200 for r in results), \
            [getattr(r, "status_code", r) for r in results]
        assert_consistent(C, f"crossed lots round {round_no}")
        ok(api.delete(f"/api/outbound-return/receipts/{results[1].json()['receiptno']}"))
        ok(api.delete(f"/api/outbound-register/receipts/{y}"))
        ok(api.delete(f"/api/outbound-register/receipts/{x}"))
        ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


def test_plan_confirm_and_purchase_return_race(api):
    """가공계획 확정과 매입반품이 같은 재고로 동시에 오면 둘 중 하나만 된다 (확정이 재고 줄을 잠그고 남은 양을 다시 본다)."""
    import time
    for n in range(16):
        delay = (n % 8) * 0.03   # 반품이 먼저 / 확정이 먼저 / 확정이 재고를 기다리는 순간 — 여러 순서가 나오게
        inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(itemcode="I001", itemname="테스트코일", qty="1", weight="5000",
                                                                             thickness="2.0", width="1219", length=None)])
        order = ok(api.post("/api/ai-order/confirmed/manual", json={
            "header": {"buyer": "매출처A", "order_date": "2026-11-20"},
            "items": [{"source_product_name": "테스트코일", "steel_grade": "SS400", "thickness": "2.0", "width": "600",
                       "quantity": "1", "quantity_unit": "EA", "weight_kg": "1000"}]}))
        orderid = order.get("orderid") or order.get("order", {}).get("orderid")
        ok(api.post(f"/api/ai-order/confirmed/{orderid}/send-to-optimization", json={"linenos": [1]}))
        keys = [{"orderid": orderid, "lineno": 1}]
        mine = f"STOCK|INBOUND|{inno}|1"
        result = ok(api.post("/api/ai-optimization/analyze", json={"keys": keys, "settings": {"raw_id": mine}}))
        assert result["raw"]["id"] == mine
        plan = result["plans"][0]
        confirm, ret = run_parallel([
            lambda: api.post("/api/ai-optimization/plans", json={"keys": keys, "settings": {"raw_id": mine}, "status": "CONFIRMED",
                                                                 "plan_id": plan["id"], "expect": plan["signature"]}),
            lambda: (time.sleep(delay), api.post("/api/inbound-return/receipts", json={
                "receptdate": "2026-11-10", "orgreceiptno": inno, "items": [{"orglineno": 1, "qty": "1", "weight": "5000"}]}))[1]])
        assert [confirm.status_code, ret.status_code].count(200) == 1, (confirm.text[:200], ret.text[:200])
        if confirm.status_code == 200:
            ok(api.post(f"/api/ai-optimization/plans/{confirm.json()['planno']}/cancel", json={}))
        else:
            ok(api.delete(f"/api/inbound-return/receipts/{ret.json()['receiptno']}"))
        ok(api.post(f"/api/ai-order/confirmed/{orderid}/recall-from-optimization", json={"linenos": [1]}))
    assert_consistent(C, "plan confirm race")
