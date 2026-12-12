"""실패 처리한 계산서가 뒤늦게 발행되는 경우 (12/12 전체 점검 1번).

볼타가 접수했지만 하루 넘게 결과가 없어 [실패 처리]한 장(MANUAL_FAILED)은 8일 동안 계속 묻는다 → 뒤늦게 발행완료될 수 있다.
  - 같은 매출을 다시 발행하기 직전에 그 장을 볼타에 한 번 더 묻는다. 이미 발행됐으면 다시 발행하지 않는다 (두 장 방지).
  - 그래도 다시 발행한 뒤에 옛 장이 발행되면 두 장 모두 목록 · 상세에 '중복 발행'(duplicateof)으로 보인다.
    한 장을 수정발행(취소)하면 표시가 사라진다.
  - 이용료: 볼타가 접수한 장은 각각 이용료 (12/12 결정). 뒤늦게 발행완료돼도 같은 장을 두 번 빼지 않는다.
"""
from helpers import execute, ok, scalar
from services.taxinvoice import TaxInvoice as tax_module
from services.taxinvoice import bolta
from test_96_tax_invoice import C, fake, invoice, issue, sale  # noqa: F401

RANGE = {"date_from": "2026-11-01", "date_to": "2026-11-30"}


def _not_yet(key):
    raise bolta.BoltaError(404, "NOT_FOUND", "존재하지 않는 요청")


def _force_failed(api, no):
    """발행 → 하루 넘게 결과 없음 → [실패 처리] (볼타 접수됨 = MANUAL_FAILED)."""
    stuck = issue(api, [no])["results"][0]
    execute("UPDATE taxinvoice01t SET createdat = now() - interval '25 hours' WHERE companyid = %s AND invoiceno = %s", (C, stuck["invoiceno"]))
    ok(api.post(f"/api/taxinvoice/invoices/{stuck['invoiceno']}/fail"))
    assert (invoice(stuck["invoiceno"])["status"], invoice(stuck["invoiceno"])["errorcode"]) == ("FAILED", "MANUAL_FAILED")
    return stuck["invoiceno"]


def _listed(api):
    return {r["invoiceno"]: r for r in ok(api.get("/api/taxinvoice/invoices", params=RANGE))["items"]}


def _tax_rows(invoiceno):
    return scalar("""SELECT COUNT(*) FROM prepaid_ledger01t p JOIN taxinvoice01t t ON t.companyid = p.companyid AND t.clientref = p.refkey
                      WHERE p.companyid = %s AND t.invoiceno = %s AND p.kind = 'TAX'""", (C, invoiceno))


def test_reissue_rechecks_late_invoice_first(api, fake, monkeypatch):
    monkeypatch.setattr(bolta, "retrieve", _not_yet)
    no = sale(api)
    old = _force_failed(api, no)
    monkeypatch.setattr(bolta, "retrieve", fake.retrieve)          # 그사이 국세청 발행이 끝남
    sent = len(fake.sent)
    result = issue(api, [no])["results"][0]
    assert result["status"] == "FAILED" and old in result["message"], result   # '이미 세금계산서(old)에 들어 있습니다'
    assert len(fake.sent) == sent, "볼타에 다시 보내지 않음"
    assert invoice(old)["status"] == "ISSUED"
    assert not _listed(api)[old].get("duplicateof")


def test_late_issue_after_reissue_is_flagged_until_one_is_canceled(api, fake, monkeypatch):
    monkeypatch.setattr(bolta, "retrieve", _not_yet)
    no = sale(api)
    old = _force_failed(api, no)
    new = issue(api, [no])["results"][0]["invoiceno"]                # 다시 확인해도 아직 결과 없음 → 다시 발행
    assert invoice(new)["status"] == "REQUESTED"
    monkeypatch.setattr(bolta, "retrieve", fake.retrieve)
    ok(api.post(f"/api/taxinvoice/invoices/{new}/refresh"))
    charged = _tax_rows(old)
    ok(api.post(f"/api/taxinvoice/invoices/{old}/refresh"))          # 옛 장이 뒤늦게 발행완료 → 두 장
    assert invoice(old)["status"] == invoice(new)["status"] == "ISSUED"
    assert _tax_rows(old) == charged, "같은 장의 이용료를 다시 빼지 않음"
    listed = _listed(api)
    assert listed[old]["duplicateof"] == new and listed[new]["duplicateof"] == old
    # 다른 회사 목록에는 보이지 않는다 (회사 안에서만 비교)
    assert tax_module.LIST_COLUMNS.count("d.companyid = taxinvoice01t.companyid") == 1
    # 한 장을 수정발행(취소)하면 표시가 사라진다
    cancel = ok(api.post(f"/api/taxinvoice/invoices/{old}/cancel", json={"writedate": "2026-11-25"}))
    ok(api.post(f"/api/taxinvoice/invoices/{cancel['invoiceno']}/refresh"))
    listed = _listed(api)
    assert not listed[old].get("duplicateof") and not listed[new].get("duplicateof")
    assert not listed[cancel["invoiceno"]].get("duplicateof")
