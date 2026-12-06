"""세금계산서 발행 (볼타 대리 정발행) — 볼타 API 는 가짜로 바꿔 끼우고 DB 흐름만 본다 (company T01).

발행 → 접수(REQUESTED) → 웹훅 발행완료(ISSUED · 국세청 승인번호), 발행된 매출의 수정 · 삭제 · 반품 차단,
같은 전표 두 번 발행 차단, 볼타 거절(FAILED)이면 전표가 다시 풀림, 응답을 못 받으면 SENDING → [상태 확인],
취소발행(계약의 해제)이 발행완료되면 매출을 다시 고칠 수 있음, 웹훅 서명 확인, 권한 · 회사 분리.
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
        {"name": "SPCC", "spec": "1.2 × 1219 × 2438", "qty": 3, "supplyamt": "10000.40", "vat": "1000.04"},
        {"name": "SECC", "qty": 1, "supplyamt": 5000, "vat": 500}],
        "expenses": [{"name": "운반비", "supplyamt": 20000, "vat": 2000}],
        "returns": [{"name": "SPCC", "supplyamt": 1000, "vat": 100}]}]
    items = tax_module.build_items(one_receipt, day, "TAXABLE")
    assert [i["name"] for i in items] == ["SPCC", "SECC", "운반비", "반품 SPCC"]
    assert items[0] == {"date": "2026-11-05", "name": "SPCC", "supplyCost": 10000, "tax": 1000,
                        "specification": "1.2 × 1219 × 2438", "quantity": 3.0}
    assert "quantity" not in items[3] and items[3]["supplyCost"] == -1000
    assert tax_module.check_amounts(items, "TAXABLE") == (34000, 3400)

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
    assert (inv["status"], inv["supplyamt"], inv["vat"], inv["fee"]) == ("REQUESTED", 300000, 30000, 100) and key.startswith("KEY")
    body, clientref = fake.sent[-1]
    assert clientref == f"T01-{inv['invoiceno']}"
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

    # 이용료(고객사 청구)는 모스코 · 모스코 사업장만 본다: 고객사(T01)는 탭도 없고 조회도 거절
    assert ok(api.get("/api/taxinvoice/setup"))["usage_visible"] is False
    assert api.get("/api/taxinvoice/usage", params={"ym": "2026-11"}).status_code == 403
    # 모스코는 전체 고객사를 보되, 테스트 키로 보낸 장은 이용료 집계(운영 live)에 들어가지 않는다
    mosco = {"companyid": "001", "authority": "MASTER", "menuids": frozenset(), "email": "mosco@test.local"}
    assert all(row["companyid"] != C for row in tax_module.usage(mosco, "2026-11")["items"])

    # 취소발행: 접수 중에는 원 매출이 여전히 잠겨 있고, 취소가 발행완료되면 풀린다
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

    # 응답이 끊김(연결 실패) → 전송중, 매출은 잠김 → [상태 확인]이 요청자 관리번호로 접수를 찾아 이어 간다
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
