"""승인 통제 (2026-12-08): 금액 조건은 바꾸기 전 · 후 중 큰 금액으로, 결재자 '변경 내용'에는 저장되는 칸이 모두 보이게 (T04)."""
import pytest

from helpers import D, inbound_line, inbound_payload, lots_of, ok, one, outbound_line, outbound_payload, rp_payload
from integrity import assert_consistent
from test_30_receipt_payment import RP, cash, note
from test_71_control_full import APPROVER, C, REQ, approve, pending, reject, req_row, settings, stock_inbound, t04  # noqa: F401
from test_72_control_scenarios import OFF, cleanup_docs, direct, only, reset  # noqa: F401

OUT = "/api/outbound-register/receipts"
MIN = 5_000_000


@pytest.fixture
def lot(api):
    settings(api, policies=OFF)
    _inno, key = stock_inbound(api)
    yield key
    cleanup_docs(api)
    assert_consistent(C, "control amount/changes")


def sale(api, key, price="1000", **kw):
    return direct(ok(api.post(OUT, REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 1, 100, unitprice=price)], **kw))))["receiptno"]


def edit(api, no, lines, **kw):
    return ok(api.put(OUT, REQ, json=outbound_payload("2026-11-05", lines, receiptno=no, is_new=False, **kw)))


def price(api, no, unitprice, **kw):
    return ok(api.patch(f"{OUT}/{no}/sales-fields", REQ, json={"prices": [{"lineno": 1, "unitprice": str(unitprice), **kw}]}))


def changes(api, requestno):
    return {c["label"]: (c["before"], c["after"]) for c in ok(api.get(f"/api/control/requests/{requestno}", APPROVER))["changes"]}


def supply(no):
    return one("SELECT SUM(supplyamt) s FROM outbound02t WHERE companyid = %s AND receiptno = %s", (C, no))["s"]


# ── 금액 조건 ─────────────────────────────────────────────────────────
def test_outbound_update_min_uses_larger_amount(api, lot):
    no = sale(api, lot)                                                   # 10만
    settings(api, policies=only(OUTBOUND={"on_update": True, "update_min": MIN, "on_delete": True, "delete_min": MIN}))
    direct(price(api, no, "49999.99"))                                    # 4,999,999 → 바로
    assert supply(no) == D("4999999.00")
    rq = pending(price(api, no, "50000"))                                 # 정확히 500만 → 승인
    assert req_row(rq)["amount"] == D(MIN)
    reject(api, rq)
    rq = pending(price(api, no, "1000", supplyamt="100000000"))           # 공급가 직접 입력
    assert req_row(rq)["amount"] == D(100_000_000)
    detail = ok(api.get(f"/api/control/requests/{rq}", APPROVER))
    assert D(detail["lines"][0]["supply"]) == D(100_000_000)              # 품목도 바뀐 금액
    approve(api, rq)
    assert supply(no) == D(100_000_000)
    # 1억 → 작게: 단가 수정 · 전표 수정 모두 승인, 승인 전에는 그대로
    for make in (lambda: price(api, no, "1001"), lambda: edit(api, no, [outbound_line(lot, 1, 100, unitprice="1001")])):
        rq = pending(make())
        assert req_row(rq)["amount"] == D(100_100) and supply(no) == D(100_000_000)
        reject(api, rq)
    direct_manager = ok(api.patch(f"{OUT}/{no}/manager", REQ, json={"manager": "담당"}))
    reject(api, pending(direct_manager))                                  # 1억 전표의 담당자 변경 = 지금처럼 승인
    reject(api, pending(ok(api.delete(f"{OUT}/{no}", REQ))))


def test_outbound_expense_counts_and_small_edits_stay_direct(api, lot):
    no = sale(api, lot)
    settings(api, policies=only(OUTBOUND={"on_update": True, "update_min": MIN}))
    direct(edit(api, no, [outbound_line(lot, 2, 200, unitprice="2000")]))
    big = [{"costname": "운반비", "supplyamt": "5000000", "vat": "0"}]
    rq = pending(edit(api, no, [outbound_line(lot, 2, 200, unitprice="2000")], expenses=big))
    approve(api, rq)
    pending_again = pending(edit(api, no, [outbound_line(lot, 2, 200, unitprice="2000")]))   # 큰 비용을 빼는 것도 승인
    assert changes(api, pending_again)["운반비"][1] == "(삭제)"
    reject(api, pending_again)


def test_receipt_update_min_uses_larger_amount(api, lot):
    no = direct(ok(api.put(RP, REQ, json=rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", [cash(100_000_000)]))))["receiptno"]
    settings(api, policies=only(RECEIPT_PAYMENT={"on_update": True, "update_min": MIN}))
    def save(amount):
        return ok(api.put(RP, REQ, json=rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", [cash(amount)], receiptno=no)))
    rq = pending(save(1000))
    assert req_row(rq)["amount"] == D(1000)
    approve(api, rq)
    direct(save(4_999_999))
    reject(api, pending(save(MIN)))


def test_receipt_min_counts_loss_and_gain(api, lot):
    """현금 1원 + 잡손실 1억: 미수가 1억 줄어드는 전표 → 등록 · 수정 · 삭제 모두 조건 금액에 잡손실 · 잡이익을 더한다."""
    every = {"on_create": True, "create_min": MIN, "on_update": True, "update_min": MIN, "on_delete": True, "delete_min": MIN}
    def save(no="", **kw):
        return ok(api.put(RP, REQ, json=rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", [cash(1, **kw)], receiptno=no)))
    settings(api, policies=only(RECEIPT_PAYMENT=every))
    reject(api, pending(save(lossamt=100_000_000)))
    reject(api, pending(save(chargeamt=MIN)))
    no = direct(save(lossamt=MIN - 2))["receiptno"]                       # 합계 4,999,999 → 바로
    rq = pending(save(no, lossamt=100_000_000))
    assert req_row(rq)["amount"] == D(1)                                  # 화면 금액(실제 받은 돈)은 지금처럼
    approve(api, rq)
    reject(api, pending(save(no)))
    reject(api, pending(ok(api.delete(f"{RP}/{no}", REQ))))


# ── 변경 내용 ─────────────────────────────────────────────────────────
def test_receipt_changes_show_party_type_and_memo(api, lot):
    no = direct(ok(api.put(RP, REQ, json=rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", [cash(500)]))))["receiptno"]
    settings(api, policies=only(RECEIPT_PAYMENT={"on_update": True}))
    rq = pending(ok(api.put(RP, REQ, json=rp_payload("2026-11-11", "PAYMENT", "V001", "매입처A", [cash("500.5", description="메모", chargeamt=3)], receiptno=no))))
    assert changes(api, rq) == {"구분": ("수금", "지급"), "거래처": ("매출처A", "매입처A"), "일자": ("2026-11-10", "2026-11-11"),
                                "현금": ("500원", "500.5원"), "잡이익": ("0원", "3원"), "상세 비고": ("(없음)", "메모")}
    reject(api, rq)


def test_receipt_changes_show_every_instrument_field(api, lot):
    base = [note(1000, "CH-1"), note(2000, "CH-2")]
    no = direct(ok(api.put(RP, REQ, json=rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", base))))["receiptno"]
    settings(api, policies=only(RECEIPT_PAYMENT={"on_update": True}))
    def diff(items):
        rq = pending(ok(api.put(RP, REQ, json=rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", items, receiptno=no))))
        result = changes(api, rq)
        reject(api, rq)
        return result
    assert diff(list(reversed(base))) == {}                               # 순서만 바뀐 것은 변경 아님
    for field, value, label in (("maturitydate", "2027-12-31", "만기일"), ("issuedate", "2026-11-02", "발행일"), ("issuercompany", "발행사B", "발행회사"),
                                ("issuer", "홍길동", "발행자"), ("issuekind", "OWN", "발행구분"), ("instrumenttype", "ELECTRONIC", "종류"),
                                ("instrumentno", "CH-9", "번호"), ("custodyaccount", "123", "보관계좌"), ("custodybank", "은행", "보관은행"),
                                ("description", "메모", "비고")):
        result = diff([{**base[0], field: value}, base[1]])
        assert f"약속어음 CH-1 {label}" in result, (field, result)
        assert not any("CH-2" in key for key in result), result
    # 두 어음의 금액을 서로 바꿔도 (합계는 그대로) 보인다
    assert diff([note(2000, "CH-1"), note(1000, "CH-2")]) == {"약속어음 CH-1 금액": ("1,000원", "2,000원"), "약속어음 CH-2 금액": ("2,000원", "1,000원")}
    assert diff([base[0], base[1], note(1, "CH-3")])["약속어음 CH-3"][0] == "(없음)"
    assert diff([base[0]])["약속어음 CH-2"][1] == "(삭제)"


def test_outbound_changes_show_expense_bearer_and_line_fields(api, lot):
    exp = {"costname": "운반비", "supplyamt": "300000", "vat": "30000", "purchaseyn": "N"}
    no = sale(api, lot, expenses=[exp])
    settings(api, policies=only(OUTBOUND={"on_update": True}))
    line = outbound_line(lot, 1, 100, unitprice="1000")
    def diff(lines=None, expenses=None):
        rq = pending(edit(api, no, lines or [line], expenses=expenses or [exp]))
        result = changes(api, rq)
        reject(api, rq)
        return result
    assert diff() == {}
    assert diff(expenses=[{**exp, "purchaseyn": "Y", "customcode": "X001"}]) == {"운반비 부담": ("매출처 부담", "우리 부담 · 운송사A 지급")}
    assert diff(expenses=[{**exp, "vat": "0"}]) == {"운반비 부가세": ("30,000원", "0원")}
    assert diff(expenses=[{**exp, "description": "메모"}]) == {"운반비 비고": ("(없음)", "메모")}
    def suffixes(result):
        return {next((s for s in ("단가단위", "조정중량", "공급가", "비고", "수량", "중량", "단가") if k.endswith(" " + s)), "줄"): v for k, v in result.items() if k != "금액 합계"}
    assert suffixes(diff([{**line, "description": "줄메모"}])) == {"비고": ("(없음)", "줄메모")}
    assert suffixes(diff([{**line, "adjweight": "5"}])) == {"조정중량": ("0kg", "5kg")}
    assert suffixes(diff([{**line, "unit": "2"}])) == {"단가단위": ("Kg", "Ton"), "공급가": ("100,000원", "100원")}
    assert suffixes(diff([{**line, "supplyamt": "100000.4"}])) == {"공급가": ("100,000원", "100,000.4원")}
    assert suffixes(diff([{**line, "unitprice": "1000.01"}])) == {"단가": ("1,000원", "1,000.01원")}
    # 같은 재고를 두 줄로 나누면 두 번째 줄이 추가로 보인다
    split = suffixes(diff([{**line, "weight": "60", "qty": "0.6"}, {**line, "weight": "40", "qty": "0.4"}]))
    assert split == {"수량": ("1개", "0.6개"), "중량": ("100kg", "60kg"), "줄": ("(없음)", "0.4개 · 40kg · 단가 1,000원")}
