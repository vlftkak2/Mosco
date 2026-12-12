"""세금계산서 발행 (볼타 대리 정발행) — 볼타 API 는 가짜로 바꿔 끼우고 DB 흐름만 본다 (company T01).

발행 → 접수(REQUESTED) → 웹훅 발행완료(ISSUED · 국세청 승인번호), 발행된 매출의 수정 · 삭제 · 반품 차단,
같은 전표 두 번 발행 차단, 볼타 거절(FAILED)이면 전표가 다시 풀림, 응답을 못 받으면 SENDING → [상태 확인],
수정발행(계약의 해제)이 발행완료되면 매출을 다시 고칠 수 있음, 웹훅 서명 확인, 권한 · 회사 분리.
"""
import base64
import hashlib
import hmac
import json
import itertools
import time
from datetime import date

import pytest

from helpers import T01_MASTER, T01_NOMENU, T02_MASTER, create_inbound, create_outbound, execute, inbound_line, ok, one, outbound_line
from services.taxinvoice import TaxInvoice as tax_module
from services.taxinvoice import bolta

C = "T01"
_KEYS = itertools.count(1)   # 볼타 발행 키는 전체에서 겹치지 않는다 (DB 고유 인덱스)
SECRET = "whsec_" + base64.b64encode(b"test-webhook-secret-key").decode()


class FakeBolta:
    def __init__(self):
        self.sent = []        # (body, clientref)
        self.fail_next = None  # BoltaError to raise on the next issue/amend call
        self.received = {}    # clientref → issuanceKey

    def issue(self, body, clientref):
        self.sent.append((body, clientref))
        if self.fail_next:
            error, self.fail_next = self.fail_next, None
            if error.unknown_outcome:   # 볼타는 받았지만 응답이 끊긴 경우
                self.received[clientref] = f"KEY{next(_KEYS)}"
            raise error
        key = f"KEY{next(_KEYS)}"
        self.received[clientref] = key
        return key

    def amend(self, key, write_date, clientref):
        return self.issue({"amend": key, "date": write_date}, clientref)

    def status(self, clientref):
        if clientref not in self.received:
            raise bolta.BoltaError(400, "INVALID_REQUEST", "not found")
        return {"issuanceKey": self.received[clientref], "clientReferenceId": clientref, "message": "접수"}

    def retrieve(self, key):
        return {"issuanceKey": key, "ntsTransactionId": f"NTS-{key}", "issuedAt": "2026-11-29T10:00:00+09:00", "invoice": {}}


@pytest.fixture
def fake(monkeypatch):
    fb = FakeBolta()
    monkeypatch.setenv("BOLTA_API_KEY", "test_dummy")
    monkeypatch.setenv("BOLTA_WEBHOOK_SECRET", SECRET)
    monkeypatch.setattr(bolta, "issue", fb.issue)
    monkeypatch.setattr(bolta, "amend_termination", fb.amend)
    monkeypatch.setattr(bolta, "status_by_reference", fb.status)
    monkeypatch.setattr(bolta, "retrieve", fb.retrieve)
    monkeypatch.setattr(bolta, "issue_due_date", lambda d: "2099-12-31")
    execute("""UPDATE company01t SET businessno = '123-45-67890', ceoname = '홍길동', businesstype = '도매', industry = '철강',
                      tax_issuerid = 'issuer-T01', tax_issuerenv = 'test', tax_certexpires = now() + interval '300 days',
                      tax_manageremail = 'tax@t01.test' WHERE companyid = %s""", (C,))
    execute("""UPDATE customer01t SET businessno = '2208162517', ceoname = '김대표', email = 'buyer@c001.test'
                WHERE companyid = %s AND customercode = 'C001'""", (C,))
    return fb


def sign(body: bytes, msg_id="msg_1", ts=None):
    ts = str(int(ts if ts is not None else time.time()))
    key = base64.b64decode(SECRET.removeprefix("whsec_"))
    sig = base64.b64encode(hmac.new(key, f"{msg_id}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    return {"webhook-id": msg_id, "webhook-timestamp": ts, "webhook-signature": f"v1,{sig}", "content-type": "application/json"}


def webhook(api, payload: dict, headers=None):
    body = json.dumps(payload).encode()
    return api.client.post("/api/taxinvoice/webhook/bolta", content=body, headers=headers or sign(body))


def issue(api, receiptnos, user=T01_MASTER, writedate="2026-11-20", expect=200, **group):
    response = api.post("/api/taxinvoice/issue", user, json={
        "writedate": writedate, "purpose": "CLAIM", "taxtype": "TAXABLE",
        "groups": [{"customcode": "C001", "receiptnos": receiptnos, **group}]})
    assert response.status_code == expect, response.text[:600]
    return response.json()


def blocked(response):
    assert response.status_code in (400, 409) and "세금계산서" in response.text, response.text[:300]
    return True


def delete_sale(api, no):
    return api.delete(f"/api/outbound-register/receipts/{no}")


def invoice(no):
    return one("SELECT * FROM taxinvoice01t WHERE companyid = %s AND invoiceno = %s", (C, no))


def sale(api, day="2026-11-05", qty=2, weight=200, unitprice="1500"):
    _, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", unitprice="1000")])
    return create_outbound(api, day, [outbound_line(key, qty, weight, unitprice=unitprice)])


# ── 계산 (DB 없음) ─────────────────────────────────────────────────
def test_build_items_detail_receipt_rows_and_month_total():
    day = date(2026, 11, 5)
    one_receipt = [{"receiptno": "S1", "receptdate": day, "lines": [
        {"lineno": 1, "name": "SPCC", "spec": "1.2 × 1219 × 2438", "qty": 3, "supplyamt": "10000.40", "vat": "1000.04"},
        {"lineno": 2, "name": "SECC", "qty": 1, "supplyamt": 5000, "vat": 500}],
        "expenses": [{"name": "운반비", "supplyamt": 20000, "vat": 2000}],
        "returns": [{"orglineno": 1, "name": "SPCC", "qty": 1, "supplyamt": "1000.70", "vat": "100.07"}]}]
    items = tax_module.build_items(one_receipt, day, "TAXABLE")
    assert [i["name"] for i in items] == ["SPCC", "SECC", "운반비"]   # 반품은 따로 적지 않고 원래 품목 줄에서 뺀다
    assert items[0] == {"date": "2026-11-05", "name": "SPCC", "supplyCost": 9000, "tax": 900,
                        "specification": "1.2 × 1219 × 2438", "quantity": 2.0}
    assert tax_module.check_amounts(items, "TAXABLE") == (34000, 3400)   # 9,000 + 5,000 + 20,000

    many = [{"receiptno": f"S{n}", "receptdate": day, "lines": [{"name": "A", "supplyamt": 100, "vat": 10},
                                                               {"name": "B", "supplyamt": 100, "vat": 10}]} for n in range(3)]
    rows = tax_module.build_items(many, day, "TAXABLE")
    assert [(r["name"], r["supplyCost"], r["tax"]) for r in rows] == [("A 외 1건", 200, 20)] * 3
    month = tax_module.build_items(many * 6, date(2026, 11, 30), "TAXABLE")   # 18장 > 16줄
    assert month == [{"date": "2026-11-30", "name": "11월 매출 합계 (전표 18건)", "supplyCost": 3600, "tax": 360}]

    with pytest.raises(ValueError, match="영세율"):
        tax_module.check_amounts(items, "ZERO_RATE")
    with pytest.raises(ValueError, match="0원 이하"):
        tax_module.check_amounts([{"supplyCost": -10, "tax": -1}], "TAXABLE")


def test_build_items_never_sends_minus_lines():
    """음수 줄이 있는 세금계산서는 볼타에서 '계약의 해제' 수정발행이 안 된다 → 음수 줄은 만들지 않고, 합계는 그대로 (12/08)."""
    day = date(2026, 11, 5)

    def receipt(no, *lines, expenses=(), returns=()):
        return {"receiptno": no, "receptdate": day, "expenses": list(expenses), "returns": list(returns),
                "lines": [{"lineno": n, "name": name, "qty": qty, "supplyamt": s, "vat": s // 10} for n, (name, qty, s) in enumerate(lines, 1)]}

    def back(line, qty, s):
        return {"orglineno": line, "name": "X", "qty": qty, "supplyamt": s, "vat": s // 10}

    def built(*receipts):
        return [(i["name"], i["supplyCost"], i["tax"], i.get("quantity")) for i in tax_module.build_items(list(receipts), day, "TAXABLE")]

    discount = {"name": "할인", "supplyamt": -500, "vat": -50}
    # 전량 반품한 품목은 빠지고, 두 번 나눠 반품해도 합쳐서 뺀다
    assert built(receipt("S1", ("A", 2, 2000), ("B", 5, 5000), returns=[back(1, 2, 2000), back(2, 1, 1000), back(2, 1, 1000)])) \
        == [("B", 3000, 300, 3.0)]
    # 음수 기타비용(할인) → 전표 1줄로, 여러 전표 중 하나가 음수 → 월 합계 1줄로 묶는다
    assert built(receipt("S2", ("A", 2, 2000), expenses=[discount])) == [("A", 1500, 150, None)]
    assert built(receipt("S3", ("A", 2, 2000)), receipt("S4", expenses=[discount])) == [("11월 매출 합계 (전표 2건)", 1500, 150, None)]
    # 원래 줄을 못 찾은 반품도 금액에서는 빠뜨리지 않는다
    assert built(receipt("S5", ("A", 2, 2000), returns=[back(9, 1, 1000)])) == [("A", 1000, 100, None)]


def test_return_before_issue_is_netted_into_its_line(api, fake):
    no = sale(api, day="2026-11-11")            # 2매 200kg · 300,000원
    response = api.post("/api/outbound-return/receipts", json={"receptdate": "2026-11-12", "orgreceiptno": no, "description": "",
                                                               "manager": "", "items": [{"orglineno": 1, "qty": "1", "weight": "100"}]})
    assert response.status_code in (200, 201), response.text[:300]
    target = next(t for t in ok(api.get("/api/taxinvoice/targets", params={"date_from": "2026-11-01", "date_to": "2026-11-30"}))["items"]
                  if t["receiptno"] == no)
    assert (target["supplyamt"], target["vat"], target["returncnt"]) == (150000, 15000, 1)
    assert issue(api, [no])["results"][0]["status"] == "REQUESTED"
    (item,) = fake.sent[-1][0]["items"]
    assert (item["supplyCost"], item["tax"], item["quantity"]) == (150000, 15000, 1.0) and "반품" not in item["name"]


def test_wrong_buyer_number_or_long_email_is_stopped_before_sending(api, fake):
    """번호가 틀린 거래처 · 100자를 넘는 이메일은 볼타로 보내지 않는다 (거절 건도 이용료에 들어가므로)."""
    no = sale(api, day="2026-11-13")
    execute("UPDATE customer01t SET businessno = '2208162518' WHERE companyid = %s AND customercode = 'C001'", (C,))
    row = next(t for t in ok(api.get("/api/taxinvoice/targets", params={"date_from": "2026-11-01", "date_to": "2026-11-30"}))["items"]
               if t["receiptno"] == no)
    assert row["missing"] == ["사업자등록번호"]
    result = issue(api, [no])["results"][0]
    assert result["status"] == "FAILED" and "사업자등록번호가 올바르지 않습니다" in result["message"]
    execute("UPDATE customer01t SET businessno = '2208162517' WHERE companyid = %s AND customercode = 'C001'", (C,))
    result = issue(api, [no], email="a" * 95 + "@b.test")["results"][0]
    assert result["status"] == "FAILED" and "이메일" in result["message"]
    assert fake.sent == [] and not one("SELECT 1 FROM taxinvoice01t WHERE companyid = %s AND receiptnos @> ARRAY[%s]::varchar[]", (C, no))


def test_issuer_not_linked_when_number_changes_during_registration(api, fake, monkeypatch):
    def register(bizno, name, ceo):
        execute("UPDATE company01t SET businessno = '999-99-99999' WHERE companyid = %s", (C,))
        return {"issuerId": "issuer-old-number"}
    monkeypatch.setattr(bolta, "register_issuer", register)
    execute("UPDATE company01t SET tax_issuerid = NULL, tax_issuerenv = NULL WHERE companyid = %s", (C,))
    with pytest.raises(ValueError, match="방금 변경"):
        tax_module.certificate_url({"companyid": C, "menuids": [tax_module.MENU], "email": "a@t01.test"})
    assert one("SELECT tax_issuerid FROM company01t WHERE companyid = %s", (C,))["tax_issuerid"] is None


def test_webhook_signature_rules():
    body = b'{"eventType":"X"}'
    headers = sign(body, ts=1_800_000_000)
    assert bolta.verify_webhook(headers, body, SECRET, now=1_800_000_100)
    assert not bolta.verify_webhook(headers, body + b" ", SECRET, now=1_800_000_100)       # 본문이 바뀜
    assert not bolta.verify_webhook(headers, body, SECRET, now=1_800_000_000 + 301)       # 5분 넘김
    assert not bolta.verify_webhook(headers, body, "whsec_" + base64.b64encode(b"other").decode(), now=1_800_000_100)
    assert not bolta.verify_webhook({}, body, SECRET)


# ── 발행 흐름 ──────────────────────────────────────────────────────
def test_issue_webhook_protection_and_cancel(api, fake):
    no = sale(api)
    targets = ok(api.get("/api/taxinvoice/targets", params={"date_from": "2026-11-01", "date_to": "2026-11-30"}))["items"]
    row = next(t for t in targets if t["receiptno"] == no)
    assert row["missing"] == [] and row["invoiceno"] is None and row["supplyamt"] == 300000 and row["vat"] == 30000

    result = issue(api, [no])["results"][0]
    assert result["status"] == "REQUESTED", result
    inv = invoice(result["invoiceno"])
    key = inv["issuancekey"]
    assert (inv["status"], inv["supplyamt"], inv["vat"], inv["fee"]) == ("REQUESTED", 300000, 30000, 150) and key.startswith("KEY")
    body, clientref = fake.sent[-1]
    # 요청자 관리번호: 회사-임의값-계산서번호 (데이터를 지워 번호가 다시 시작돼도 볼타에서 겹치지 않게), DB 에 저장한 값과 같다
    assert clientref.startswith("T01-") and clientref.endswith(inv["invoiceno"]) and clientref != f"T01-{inv['invoiceno']}"
    assert one("SELECT clientref FROM taxinvoice01t WHERE companyid = %s AND invoiceno = %s", (C, inv["invoiceno"]))["clientref"] == clientref
    assert body["supplier"]["identificationNumber"] == "1234567890" and body["supplier"]["manager"]["email"] == "tax@t01.test"
    assert body["supplier"]["businessType"] == "도매" and body["supplier"]["businessItem"] == "철강"
    assert body["supplied"]["identificationNumber"] == "2208162517" and body["supplied"]["managers"] == [{"email": "buyer@c001.test"}]
    assert sum(i["supplyCost"] for i in body["items"]) == 300000 and body["purpose"] == "CLAIM"

    # 같은 전표를 다시 발행할 수 없다 · 발행된 매출은 삭제 · 반품 불가 (화면 잠금 사유도 같다)
    again = issue(api, [no])["results"][0]
    assert again["status"] == "FAILED" and "이미 세금계산서" in again["message"]
    assert blocked(delete_sale(api, no))
    assert blocked(api.post("/api/outbound-return/receipts", json={"receptdate": "2026-11-12", "orgreceiptno": no, "description": "",
                                                                   "manager": "", "items": [{"orglineno": 1, "qty": "1", "weight": "100"}]}))
    assert "세금계산서" in (ok(api.get(f"/api/outbound-register/receipts/{no}"))["receipt"].get("edit_lock") or "")

    # 웹훅: 서명이 틀리면 거절, 맞으면 발행완료 + 국세청 승인번호, 같은 웹훅이 다시 와도 그대로
    success = {"eventType": "TAX_INVOICE_ISSUANCE_SUCCESS", "data": {"issuanceKey": key, "taxInvoiceUrl": "https://bolta.test/v/1"}}
    bad = json.dumps(success).encode()
    assert webhook(api, success, headers={**sign(bad), "webhook-signature": "v1,AAAA"}).status_code == 400
    assert webhook(api, success).status_code == 200
    assert webhook(api, {"eventType": "TAX_INVOICE_ISSUANCE_FAILURE", "data": {"issuanceKey": key, "cause": {}}}).status_code == 200
    inv = invoice(result["invoiceno"])
    assert (inv["status"], inv["ntsno"], inv["invoiceurl"]) == ("ISSUED", f"NTS-{key}", "https://bolta.test/v/1")

    # 이용료 (12/12 결정: 돈이 빠진 날의 달). 어느 회사든 자기 회사 것만
    #   고객사(T01): 충전금 장부 그대로 → 충전금현황과 같은 금액, 장부에 없는 계산서 행은 세지 않는다
    #   모스코(001): 장부가 없으므로 발행 요청한 날(createdat)의 달 · 발행완료만, 작성일자 달은 상관없다
    this = date.today().strftime("%Y-%m")
    def usage_now(user=T01_MASTER, ym=this):
        body = ok(api.get("/api/taxinvoice/usage", user, params={"ym": ym}))
        return body["issued"], body["failed"], body["count"], body["fee"]
    before = usage_now()
    mine = next(m for m in ok(api.get("/api/prepaid/my", params={"date_from": f"{this}-01", "date_to": f"{this}-01"}))["months"] if m["month"] == this)
    assert (before[2], before[3]) == (mine["tax_count"], mine["tax"])
    other = usage_now(T02_MASTER)
    hq = {"companyid": "001", "authority": "MASTER", "menuids": frozenset()}
    hq_before = tax_module.usage(hq, this)
    # 12/12 결정: 볼타가 접수한 건(볼타 키 있음)은 실패해도 비용이 나가므로 센다, 접수 안 된 건만 뺀다
    rows_in = (("TXLIVE0001", C, "ISSUED", None, "2026-11-20", "now()", "K1"),
               ("TXLIVE0002", "001", "ISSUED", None, "2026-10-31", "now()", "K2"),                    # 작성일자 10월 · 오늘 요청 → 이번 달
               ("TXLIVE0003", "001", "FAILED", "INVALID_REQUEST", "2026-11-21", "now()", None),       # 요청 단계 거절(키 없음) → 안 셈
               ("TXLIVE0004", "001", "FAILED", "NOT_RECEIVED", "2026-11-21", "now()", None),          # 접수 안 됨 → 안 셈
               ("TXLIVE0006", "001", "FAILED", "INVALID_INPUT", "2026-11-21", "now()", "K6"),         # 접수 후 국세청 실패 → 셈 · 이용료
               ("TXLIVE0005", "001", "ISSUED", None, date.today().isoformat(), "now() - interval '45 days'", "K5"))   # 지난달 요청 → 이번 달 아님
    try:
        for live_no, company, status, code, writedate, created, key_in in rows_in:
            execute(f"""INSERT INTO taxinvoice01t (companyid, companyname, invoiceno, writedate, purpose, taxtype, customcode, customname,
                           supplied_bizno, supplied_email, supplyamt, vat, totalamt, status, env, clientref, errorcode, issuancekey, issuedat, createdat, fee, cost)
                       VALUES (%s, 'x', %s, %s, 'CLAIM', 'TAXABLE', 'C001', 'x', '1234567890', 'a@b.c',
                               1000, 100, 1100, %s, 'live', %s, %s, %s, now(), {created}, 100, 90)""",
                    (company, live_no, writedate, status, f"ref-{live_no}", code, key_in and f"KEY-TXLIVE-{key_in}"))
        assert usage_now() == before and usage_now(T02_MASTER) == other     # 장부에 없는 행은 고객사 이용료에 없다
        hq_after = tax_module.usage(hq, this)
        assert {k: hq_after[k] - hq_before[k] for k in ("issued", "failed", "count", "fee")} == {"issued": 1, "failed": 1, "count": 2, "fee": 200}
        assert hq_after["pending"] == 0
    finally:
        execute("DELETE FROM taxinvoice01t WHERE invoiceno LIKE 'TXLIVE%%' AND clientref LIKE 'ref-TXLIVE%%'")

    # 수정발행: 접수 중에는 원 매출이 여전히 잠겨 있고, 취소가 발행완료되면 풀린다
    cancel = ok(api.post(f"/api/taxinvoice/invoices/{inv['invoiceno']}/cancel", json={"writedate": "2026-11-25"}))
    assert cancel["status"] == "REQUESTED"
    assert fake.sent[-1][0] == {"amend": key, "date": "2026-11-25"}
    canceled = invoice(cancel["invoiceno"])
    assert (canceled["kind"], canceled["orginvoiceno"], canceled["supplyamt"]) == ("CANCEL", inv["invoiceno"], -300000)
    assert api.post(f"/api/taxinvoice/invoices/{inv['invoiceno']}/cancel", json={"writedate": "2026-11-25"}).status_code == 400
    assert blocked(delete_sale(api, no))
    ok(api.post(f"/api/taxinvoice/invoices/{cancel['invoiceno']}/refresh"))   # 웹훅 대신 상태 확인 → 발행완료
    assert invoice(cancel["invoiceno"])["status"] == "ISSUED"
    assert delete_sale(api, no).status_code == 200


def test_rejected_and_lost_response(api, fake):
    no = sale(api, day="2026-11-06")
    # 볼타가 거절(400) → 실패로 남고 전표는 다시 발행할 수 있다 (새 번호)
    fake.fail_next = bolta.BoltaError(400, "INVALID_REQUEST", "공급받는자 사업자등록번호가 유효하지 않습니다.")
    failed = issue(api, [no])["results"][0]
    assert failed["status"] == "FAILED" and "사업자등록번호" in failed["message"]
    assert invoice(failed["invoiceno"])["status"] == "FAILED"

    # 응답이 끊김(연결 실패) → 확인 필요(SENDING), 매출은 잠김 → [상태 확인]이 요청자 관리번호로 접수를 찾아 이어 간다
    fake.fail_next = bolta.BoltaError(0, "NETWORK", "연결 실패")
    lost = issue(api, [no])["results"][0]
    assert lost["status"] == "SENDING" and lost["invoiceno"] != failed["invoiceno"]
    assert blocked(delete_sale(api, no))
    checked = ok(api.post(f"/api/taxinvoice/invoices/{lost['invoiceno']}/refresh"))
    assert checked["status"] == "ISSUED" and checked["ntsno"].startswith("NTS-")
    assert len([s for s in fake.sent if s[1].endswith(lost["invoiceno"])]) == 1   # 같은 요청을 다시 보내지 않았다


def test_rules_permissions_and_tenant_isolation(api, fake):
    no = sale(api, day="2026-11-07")
    # 작성일자와 다른 달 · 미래 날짜 · 다른 거래처 묶음 거절
    assert "같은 달" in issue(api, [no], writedate="2026-10-31")["results"][0]["message"]
    assert issue(api, [no], writedate="2099-01-01", expect=400)
    other = issue(api, [no], customcode="C999")["results"][0]
    assert other["status"] == "FAILED"
    # 인증서가 만료되면 발행 전에 막는다
    execute("UPDATE company01t SET tax_certexpires = now() - interval '1 day' WHERE companyid = %s", (C,))
    assert "인증서" in issue(api, [no], expect=400)["detail"]
    execute("UPDATE company01t SET tax_certexpires = now() + interval '300 days' WHERE companyid = %s", (C,))
    # 메뉴 권한 없음 → 403, 다른 회사는 T01 세금계산서를 못 본다
    assert api.get("/api/taxinvoice/setup", T01_NOMENU).status_code == 403
    done = issue(api, [no])["results"][0]
    assert done["status"] == "REQUESTED"
    assert api.post(f"/api/taxinvoice/invoices/{done['invoiceno']}/refresh", T02_MASTER).status_code == 404
    t02 = ok(api.get("/api/taxinvoice/invoices", T02_MASTER, params={"date_from": "2026-11-01", "date_to": "2026-11-30"}))
    assert t02["items"] == []
    setup = ok(api.get("/api/taxinvoice/setup"))
    assert setup["issuer"]["cert_ok"] and setup["missing"] == [] and setup["env"] == "test"


def test_preview_matches_issue_items(api, fake):
    a, b = sale(api, day="2026-11-08"), sale(api, day="2026-11-09", qty=1, weight=100)
    body = {"writedate": "2026-11-20", "taxtype": "TAXABLE", "groups": [{"customcode": "C001", "receiptnos": [a]}]}
    one_receipt = ok(api.post("/api/taxinvoice/preview", json=body))["groups"][0]
    assert one_receipt["mode"] == "품목별" and one_receipt["supplyamt"] == 300000
    body["groups"][0]["receiptnos"] = [a, b]
    two = ok(api.post("/api/taxinvoice/preview", json=body))["groups"][0]
    assert two["mode"] == "전표별 1줄" and len(two["items"]) == 2 and two["supplyamt"] == 450000
    issued = issue(api, [a, b])["results"][0]
    assert fake.sent[-1][0]["items"] == two["items"]            # 미리보기 = 실제로 보낸 품목
    assert invoice(issued["invoiceno"])["supplyamt"] == two["supplyamt"]
    assert api.post("/api/taxinvoice/preview", T01_NOMENU, json=body).status_code == 403


def test_expense_yes_no_split(api, fake):
    """기타비용: 비용여부 '아니오'(매출처 부담) = 세금계산서에 넣는다, '예'(다른 거래처에 줄 비용) = 넣지 않는다."""
    _, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", unitprice="1000")])
    no = create_outbound(api, "2026-11-10", [outbound_line(key, 2, 200, unitprice="1500")], expenses=[
        {"costcode": "49", "costname": "운반비", "supplyamt": "20000", "vat": "2000", "customcode": "X001", "customname": "운송사A", "purchaseyn": "Y"},
        {"costcode": "49", "costname": "운반비", "supplyamt": "5000", "vat": "500", "customcode": "", "customname": "", "purchaseyn": "N"},
    ])
    row = next(t for t in ok(api.get("/api/taxinvoice/targets", params={"date_from": "2026-11-01", "date_to": "2026-11-30"}))["items"]
               if t["receiptno"] == no)
    assert (row["supplyamt"], row["vat"]) == (300000 + 5000, 30000 + 500)          # 예(20,000)는 빠진다
    items = issue(api, [no])["results"][0]
    sent = fake.sent[-1][0]["items"]
    assert [(i["name"], i["supplyCost"], i["tax"]) for i in sent][-1] == ("운반비", 5000, 500)
    assert sum(i["supplyCost"] for i in sent) == 305000 and len(sent) == 2
    assert invoice(items["invoiceno"])["supplyamt"] == 305000


def test_pending_approval_blocks_issue_and_invoiced_blocks_requests(api, fake):
    from services.control import Approval as approval_module

    no = sale(api, day="2026-11-09")
    # 단가 수정 등 승인 대기 중인 요청이 걸린 매출은 목록에 '승인 대기'로 나오고 발행을 거절한다
    execute("""INSERT INTO approval_request01t (companyid, requestno, target, action, op, payload, status, ref_no)
               VALUES (%s, 'AR-TX-PENDING', 'OUTBOUND', 'UPDATE', 'sales_fields', '{}'::jsonb, 'PENDING', %s)""", (C, no))
    try:
        row = next(r for r in ok(api.get("/api/taxinvoice/targets", params={"date_from": "2026-11-01", "date_to": "2026-11-30"}))["items"]
                   if r["receiptno"] == no)
        assert row["pending"] == "AR-TX-PENDING"
        result = issue(api, [no])["results"][0]
        assert result["status"] == "FAILED" and "승인 대기" in result["message"]
        assert not one("SELECT 1 FROM taxinvoice01t WHERE companyid = %s AND receiptnos @> ARRAY[%s]::varchar[]", (C, no))
    finally:
        execute("DELETE FROM approval_request01t WHERE companyid = %s AND requestno = 'AR-TX-PENDING'", (C,))

    # 요청이 처리되면 발행되고, 발행된 매출은 수정 · 삭제 · 반품 승인요청 자체를 만들지 않는다 (담당자 변경은 상관없음)
    assert issue(api, [no])["results"][0]["status"] == "REQUESTED"
    user = {"companyid": C, "email": T01_MASTER, "authority": "MASTER", "menuids": frozenset()}
    for target, op, data, ref in (("OUTBOUND", "sales_fields", {}, no), ("OUTBOUND", "delete", {}, no),
                                  ("OUTBOUND_RETURN", "save", {"item": {"orgreceiptno": no}}, None)):
        with pytest.raises(ValueError, match="세금계산서"):
            approval_module.intercept(user, target, "UPDATE" if op != "save" else "CREATE", op, data, "test", ref_no=ref)
    assert approval_module.intercept(user, "OUTBOUND", "UPDATE", "manager", {"receiptno": no, "manager": ""}, "test", ref_no=no) is None


def test_auto_check_only_pending_within_a_day(api, fake, monkeypatch):
    """서버 자동 확인 (12/06): 접수 · 확인 필요 건만, 발행 1분 뒤 ~ 하루 동안만 볼타에 묻는다. 성공 · 실패 건은 묻지 않는다."""
    fresh = issue(api, [sale(api)])["results"][0]          # 방금 발행 → 1분이 안 돼서 아직 안 묻는다
    due = issue(api, [sale(api)])["results"][0]            # 2분 전 발행 → 묻는다 → 성공
    stale = issue(api, [sale(api)])["results"][0]          # 이틀 전 발행 → 안 묻고 '확인 필요'로 보인다
    execute("UPDATE taxinvoice01t SET createdat = now() - interval '2 minutes' WHERE companyid = %s AND invoiceno = %s", (C, due["invoiceno"]))
    execute("UPDATE taxinvoice01t SET createdat = now() - interval '2 days' WHERE companyid = %s AND invoiceno = %s", (C, stale["invoiceno"]))
    asked = []
    monkeypatch.setattr(bolta, "retrieve", lambda key: asked.append(key) or fake.retrieve(key))

    tax_module.auto_check_once()
    assert invoice(due["invoiceno"])["status"] == "ISSUED" and invoice(due["invoiceno"])["ntsno"]
    assert invoice(fresh["invoiceno"])["status"] == "REQUESTED" and invoice(stale["invoiceno"])["status"] == "REQUESTED"
    assert invoice(fresh["invoiceno"])["issuancekey"] not in asked and invoice(stale["invoiceno"])["issuancekey"] not in asked

    asked.clear()
    tax_module.auto_check_once()                            # 성공한 건은 다시 묻지 않는다
    assert invoice(due["invoiceno"])["issuancekey"] not in asked

    rows = {r["invoiceno"]: r for r in ok(api.get("/api/taxinvoice/invoices", params={"date_from": "2026-11-01", "date_to": "2026-11-30"}))["items"]}
    assert rows[stale["invoiceno"]]["statuslabel"] == "확인 필요" and rows[fresh["invoiceno"]]["statuslabel"] == "접수"
    assert rows[due["invoiceno"]]["statuslabel"] == "성공"


def test_spec_drops_zero_length_only():
    """규격 (12/06): 길이가 0이면 '두께 × 폭'만, 두께 · 폭이 0이면 그대로 0으로 적는다."""
    spec = tax_module._spec
    assert spec({"thickness": "0.8", "width": "400", "length": "0"}) == "0.8 × 400"
    assert spec({"thickness": "0.8", "width": "400", "length": None}) == "0.8 × 400"
    assert spec({"thickness": "0.8", "width": "400", "length": "2438"}) == "0.8 × 400 × 2438"
    assert spec({"thickness": "0", "width": "400", "length": "2438"}) == "0 × 400 × 2438"
    assert spec({"thickness": 0, "width": 0, "length": 0}) == ""


def test_test_key_invoices_do_not_lock_after_switching_to_live(api, fake, monkeypatch):
    """테스트 키로 보낸 장은 국세청에 가지 않았다 → 운영(live) 키로 바꾸면 매출을 잠그지 않고 다시 발행할 수 있다."""
    from services.taxinvoice import guard
    no = sale(api)
    issued = issue(api, [no])["results"][0]
    with __import__("db").connect() as connection, connection.cursor() as cursor:
        assert guard.active_invoice(cursor, C, no) == issued["invoiceno"]
    monkeypatch.setenv("BOLTA_API_KEY", "live_dummy")
    with __import__("db").connect() as connection, connection.cursor() as cursor:
        assert guard.active_invoice(cursor, C, no) is None
    target = [r for r in ok(api.get("/api/taxinvoice/targets", params={"date_from": "2026-11-01", "date_to": "2026-11-30"}))["items"]
              if r["receiptno"] == no][0]
    assert target["invoiceno"] is None


def test_not_received_never_overrides_a_received_invoice(api, fake):
    """'접수 안 됨' 실패 판정은 볼타 키가 아직 없는 SENDING 행에만 — 그사이 다른 확인이 키를 저장했으면 그대로 둔다."""
    no = sale(api)
    fake.fail_next = bolta.BoltaError(0, "NETWORK", "timeout")
    lost = issue(api, [no])["results"][0]
    assert lost["status"] == "SENDING"
    execute("""UPDATE taxinvoice01t SET createdat = now() - interval '10 minutes', issuancekey = 'KEY-RACE-' || invoiceno
                WHERE companyid = %s AND invoiceno = %s""", (C, lost["invoiceno"]))
    fake.received.clear()                                   # 볼타 조회는 '없음'(400)을 돌려준다
    api.post(f"/api/taxinvoice/invoices/{lost['invoiceno']}/refresh")
    assert invoice(lost["invoiceno"])["status"] != "FAILED"


def test_service_side_refusal_is_not_billed_and_hides_vendor_text(api, fake):
    """볼타가 키 · 포인트 · 요청 과다로 받지 않은 건: 실패로 풀어 주되 일반 안내 문구, 이용료에서 제외."""
    no = sale(api)
    failed_before = ok(api.get("/api/taxinvoice/usage", params={"ym": date.today().strftime("%Y-%m")}))["failed"]
    fake.fail_next = bolta.BoltaError(402, "INSUFFICIENT_POINTS", "포인트가 부족합니다")
    failed = issue(api, [no])["results"][0]
    assert failed["status"] == "FAILED" and "포인트" not in failed["message"] and "관리자" in failed["message"]
    row = invoice(failed["invoiceno"])
    assert (row["status"], row["errorcode"]) == ("FAILED", "SERVICE_ERROR")
    assert ok(api.get("/api/taxinvoice/usage", params={"ym": date.today().strftime("%Y-%m")}))["failed"] == failed_before   # 이용료 제외
    assert issue(api, [no])["results"][0]["status"] == "REQUESTED"      # 같은 매출을 다시 발행할 수 있다


def test_force_fail_only_after_a_day_and_never_over_issued(api, fake, monkeypatch):
    """결과 미확인 건 실패 처리 (12/06 A안 1번): 고객사 담당자가 자기 회사 건을, 하루가 지난 뒤에만.
    누르기 직전 볼타에 한 번 더 묻고 발행됐으면 바꾸지 않는다. 실패 처리하면 다시 발행할 수 있다. 볼타가 접수한 건이라 이용료는 되돌리지 않는다(12/12)."""
    def not_yet(key):
        raise bolta.BoltaError(404, "NOT_FOUND", "존재하지 않는 요청")
    monkeypatch.setattr(bolta, "retrieve", not_yet)
    no = sale(api)
    stuck = issue(api, [no])["results"][0]
    path = f"/api/taxinvoice/invoices/{stuck['invoiceno']}/fail"
    assert api.post(path).status_code == 400                                     # 하루가 안 됨
    assert invoice(stuck["invoiceno"])["status"] == "REQUESTED"
    execute("UPDATE taxinvoice01t SET createdat = now() - interval '25 hours' WHERE companyid = %s AND invoiceno = %s", (C, stuck["invoiceno"]))
    listed = [r for r in ok(api.get("/api/taxinvoice/invoices", params={"date_from": "2026-11-01", "date_to": "2026-11-30"}))["items"]
              if r["invoiceno"] == stuck["invoiceno"]][0]
    assert listed["failable"] and listed["statuslabel"] == "확인 필요"
    assert api.post(path, T02_MASTER).status_code in (403, 404)                  # 다른 회사는 못 건드린다
    assert api.post(path, T01_NOMENU).status_code == 403                         # 메뉴 권한 없는 사용자
    before = ok(api.get("/api/taxinvoice/usage", params={"ym": date.today().strftime("%Y-%m")}))
    failed_before, fee_before = before["failed"], before["fee"]
    failed = ok(api.post(path))
    row = invoice(stuck["invoiceno"])
    assert (failed["status"], row["errorcode"]) == ("FAILED", "MANUAL_FAILED") and not failed["failable"]
    after = ok(api.get("/api/taxinvoice/usage", params={"ym": date.today().strftime("%Y-%m")}))
    assert after["failed"] == failed_before + 1 and after["fee"] == fee_before   # 볼타가 접수한 건이라 이용료는 그대로 (12/12 결정)
    assert issue(api, [no])["results"][0]["status"] == "REQUESTED"              # 매출 잠금이 풀려 다시 발행

    monkeypatch.setattr(bolta, "retrieve", fake.retrieve)                         # 그사이 국세청 발행이 끝난 건
    done = issue(api, [sale(api)])["results"][0]
    execute("UPDATE taxinvoice01t SET createdat = now() - interval '25 hours' WHERE companyid = %s AND invoiceno = %s", (C, done["invoiceno"]))
    response = api.post(f"/api/taxinvoice/invoices/{done['invoiceno']}/fail")
    assert response.status_code == 400 and "발행이 완료" in response.text
    assert invoice(done["invoiceno"])["status"] == "ISSUED"


def test_invoice_list_says_when_cut(api, fake, monkeypatch):
    issue(api, [sale(api)]); issue(api, [sale(api)])
    monkeypatch.setattr(tax_module, "LIST_LIMIT", 1)
    body = ok(api.get("/api/taxinvoice/invoices", params={"date_from": "2026-11-01", "date_to": "2026-11-30"}))
    assert body["truncated"] is True and len(body["items"]) == 1


def test_target_amount_rounds_per_line_like_invoice(api, fake):
    """국세청은 원 단위만 → 세금계산서는 줄마다 원 미만 버림. '발행할 매출' 금액도 같은 방식이라 몇 원 차이가 나지 않는다."""
    _, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(qty="10", weight="1000", unitprice="1000")])
    no = create_outbound(api, "2026-11-05", [outbound_line(key, 1, 100), outbound_line(key, 1, 100)])
    execute("UPDATE outbound02t SET supplyamt = 1000.60, vat = 100.06 WHERE companyid = %s AND receiptno = %s", (C, no))
    target = [r for r in ok(api.get("/api/taxinvoice/targets", params={"date_from": "2026-11-01", "date_to": "2026-11-30"}))["items"]
              if r["receiptno"] == no][0]
    assert (target["supplyamt"], target["vat"]) == (2000, 200)                # 원 미만 버림 (12/06): 줄마다 1000.60 → 1000, 합계 2001.20 → 2001 이 아님
    preview = ok(api.post("/api/taxinvoice/preview", json={"writedate": "2026-11-20", "groups": [{"customcode": "C001", "receiptnos": [no]}]}))
    assert (preview["groups"][0]["supplyamt"], preview["groups"][0]["vat"]) == (2000, 200)
    # 억지로 바꾼 금액을 되돌린다 (안 그러면 뒤 테스트의 정합성 검사가 이 전표에서 걸린다)
    execute("UPDATE outbound02t SET supplyamt = 150000, vat = 15000 WHERE companyid = %s AND receiptno = %s", (C, no))


def test_certificate_registration_runs_once_on_double_click(api, fake, monkeypatch):
    import threading
    calls = []
    def register(bizno, name, ceo):
        calls.append(bizno); time.sleep(0.4)
        return {"issuerId": f"issuer-{len(calls)}"}
    monkeypatch.setattr(bolta, "register_issuer", register)
    monkeypatch.setattr(bolta, "certificate_url", lambda issuer: f"https://cert.test/{issuer}")
    execute("UPDATE company01t SET tax_issuerid = NULL, tax_issuerenv = NULL WHERE companyid = %s", (C,))
    user = {"companyid": C, "menuids": [tax_module.MENU], "email": "a@t01.test"}
    urls = []
    threads = [threading.Thread(target=lambda: urls.append(tax_module.certificate_url(user)["url"])) for _ in range(2)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert len(calls) == 1 and urls == ["https://cert.test/issuer-1"] * 2
    assert one("SELECT tax_issuerid FROM company01t WHERE companyid = %s", (C,))["tax_issuerid"] == "issuer-1"
