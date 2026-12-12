"""요금 단가 · 충전금 (0051, 12/08 · 0055 충전금 하나, 12/09) — 돈이 움직이는 모든 경로. 볼타는 가짜(test_96 의 fake), DB 흐름은 실제.
충전금(원) 하나를 세금계산서와 AI 가 같이 쓴다. AI 는 원가(달러 × 환율) × 배수만큼 차감.

12/11: 후불 없음 — 고객사는 모두 충전식, 모스코 · 모스코 사업장은 충전금을 쓰지 않는다.
시험이 끝날 때마다 장부를 처음부터 다시 더해 본다 (_audit): 줄마다 저장된 잔액 = 앞줄까지의 합계,
계산서마다 장부 합계 = 볼타가 접수하지 않은 실패면 0 · 아니면 -(발행할 때 단가)
(12/12 결정: 볼타 API 로 비용이 나갈 수 있는 건은 전부 차감 — 접수된 뒤 실패한 건도 되돌리지 않는다).
"""
import random
import threading
import uuid
from datetime import date, timedelta

import psycopg2
import pytest

import db
import security
from helpers import T01_MASTER, T01_NOMENU, T02_MASTER, execute, ok, one, rows
from services.ai import AIChat, AIOrder
from services.auth.User import hash_password
from services.masterdata import Prepaid, TaxInvoiceUsage
from services.taxinvoice import TaxInvoice as tax_module
from services.taxinvoice import bolta
from test_96_tax_invoice import fake, invoice, issue, sale, webhook  # noqa: F401  (fixture)

C = "T01"
HQ, PLAIN, PW = "prepaid.hq@mosco-test.local", "prepaid.plain@mosco-test.local", "Pp!23456789a"
USER = {"companyid": C, "companyname": "T01", "email": T01_MASTER, "username": "m", "menuids": ["TAX_INVOICE", "PLAN_USAGE"]}
ADMIN = "/api/prepaid-admin"
DEFAULTS = dict(issue_fee=150, amend_fee=150, overdraft=10000, low_balance=10000, ai_markup_pct=200, usd_krw=1400,
                charge_amounts=[50000, 100000, 300000], bank_info="시험은행 1-2-3")
TODAY = Prepaid._today()


def _clean():
    with db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT set_config('mosco.skip_close_check', 'on', true)")
        for table in ("prepaid_ledger01t", "prepaid_request01t", "billing_rate01t", "aiorderusage01t", "aichatusage01t"):
            cursor.execute(f"DELETE FROM {table} WHERE companyid IN ('T01', 'T02')")
        cursor.execute("DELETE FROM audit_log01t WHERE tablename = 'billing_rate01t' AND companyid IN ('T01', 'T02')")
        for email in (HQ, PLAIN):
            cursor.execute("DELETE FROM usermenupermission01t WHERE useremail = %s", (email,))
            cursor.execute("DELETE FROM user01t WHERE email = %s", (email,))
    Prepaid.save_default("pytest", DEFAULTS)


class Hq:
    """모스코 계정으로 실제 로그인한 API."""
    def __init__(self, api, email=HQ):
        response = api.client.post("/api/login", json={"email": email, "password": PW, "companyid": "001"})
        assert response.status_code == 200, response.text
        self.api, self.headers = api, {"Authorization": f"Bearer {response.json()['access_token']}"}

    def __call__(self, method, path, **kw):
        return self.api.client.request(method, ADMIN + path, headers=self.headers, **kw)

    def entry(self, qty, entrytype="CHARGE", companyid=C, expect=200, **kw):
        body = {"companyid": companyid, "entrytype": entrytype, "qty": qty, "request_key": uuid.uuid4().hex, "memo": "시험", **kw}
        response = self("POST", "/entries", json=body)
        assert response.status_code == expect, response.text
        return response.json()

    def rate(self, companyid=C, expect=200, **kw):
        response = self("PUT", f"/rates/{companyid}", json=kw)
        assert response.status_code == expect, response.text
        return response.json()


def _audit(companyid=C):
    with db.connect() as connection, connection.cursor() as cursor:   # 잔액은 마지막 줄 = 전체 합계
        cursor.execute("SELECT COALESCE(SUM(qty), 0) FROM prepaid_ledger01t WHERE companyid = %s", (companyid,))
        summed = cursor.fetchone()[0]
        assert Prepaid.balance_of(cursor, companyid) == summed
    total = 0
    for row in rows("SELECT * FROM prepaid_ledger01t WHERE companyid = %s ORDER BY ledgerid", (companyid,)):
        total += row["qty"]
        assert row["balance"] == total, row                   # 계산서 · AI 가 한 잔액
        assert row["vat"] == Prepaid.vat_of(row["supplyamt"])
        assert row["kind"] == "TAX" or (row["entrytype"], row["supplyamt"]) == ("USE", 0) and row["qty"] < 0 < row["cost_krw"], row
    for row in rows("""SELECT t.invoiceno, t.status, t.fee, t.issuancekey, SUM(p.qty) AS net FROM prepaid_ledger01t p
                         JOIN taxinvoice01t t ON t.companyid = p.companyid AND t.clientref = p.refkey
                        WHERE p.companyid = %s AND p.kind = 'TAX' GROUP BY 1, 2, 3, 4""", (companyid,)):
        billable = row["status"] != "FAILED" or bool(row["issuancekey"])
        assert row["net"] == (-row["fee"] if billable else 0), row


@pytest.fixture
def hq(api, fake):  # noqa: F811
    _clean()
    for code, email, menus in (("PPHQ", HQ, ("HOME", "PREPAID_BALANCE")), ("PPPL", PLAIN, ("HOME",))):
        execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode)
                   VALUES ('001', %s, '충전담당', %s, 'USER', 'Y', %s)""", (email, hash_password(PW), code))
        for menu in menus:
            execute("INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby) VALUES ('001', %s, %s, 'Y', 'pytest')", (email, menu))
    security.invalidate_all_access_cache()
    yield Hq(api)
    _audit()
    _clean()
    security.invalidate_all_access_cache()


def bal(companyid=C):
    with db.connect() as connection, connection.cursor() as cursor:
        return Prepaid.balance_of(cursor, companyid)


def ledger(kind="TAX"):
    return [(r["entrytype"], r["qty"]) for r in rows("SELECT entrytype, qty FROM prepaid_ledger01t WHERE companyid = %s AND kind = %s ORDER BY ledgerid", (C, kind))]


def event(no, good=True):
    return {"eventType": "TAX_INVOICE_ISSUANCE_" + ("SUCCESS" if good else "FAILURE"),
            "data": {"issuanceKey": invoice(no)["issuancekey"], "cause": {"code": "NTS", "message": "국세청 거절"}}}


def send(api, no=None, **kw):
    return issue(api, [no or sale(api)], **kw)["results"][0]


def cancel(api, no):
    return api.post(f"/api/taxinvoice/invoices/{no}/cancel", json={"writedate": "2026-11-20"})


def together(*jobs):
    threads = [threading.Thread(target=fn, args=args) for fn, *args in jobs]
    [t.start() for t in threads]
    [t.join(60) for t in threads]


# ── 1. 단가 ────────────────────────────────────────────────────────
def test_rate_default_exception_zero_and_past_invoices_keep_price(api, hq):
    hq.entry(100000)
    first = send(api)["invoiceno"]
    assert hq("PUT", "/rates", json={**DEFAULTS, "issue_fee": 180, "amend_fee": 120}).status_code == 200
    second = send(api)["invoiceno"]
    hq.rate(issue_fee=110)                                    # 고객사 예외 (수정발행은 비움 = 기본 120)
    third = send(api)["invoiceno"]
    hq.rate(issue_fee=0)                                      # 0원은 '비움'이 아니라 무료
    free = send(api)["invoiceno"]
    hq.rate()                                                 # 다시 비우면 기본값
    last = send(api)["invoiceno"]
    assert [invoice(n)["fee"] for n in (first, second, third, free, last)] == [150, 180, 110, 0, 180]
    assert bal() == 100000 - 150 - 180 - 110 - 0 - 180
    webhook(api, event(first))
    canceled = ok(cancel(api, first))["invoiceno"]
    assert invoice(canceled)["fee"] == 120 and bal() == 99260
    webhook(api, event(first, False))                          # 발행완료 뒤 늦게 온 실패 웹훅은 무시
    assert bal() == 99260
    log = hq("GET", "/rates", params={"companyid": C}).json()["history"]
    assert [c["new"] for h in log for c in h["changes"] if c["key"] == "issue_fee"] == [None, 0, 110] and log[0]["who"] == "충전담당"
    default_log = hq("GET", "/rates").json()["history"][0]["changes"]
    assert {(c["key"], c["old"], c["new"]) for c in default_log} == {("issue_fee", 150, 180), ("amend_fee", 150, 120)}


def test_bad_rates_are_refused(hq):
    for bad in ({"issue_fee": -1}, {"issue_fee": 1.5}, {"issue_fee": None}, {"charge_amounts": []}, {"charge_amounts": [0]},
                {"ai_markup_pct": 50}, {"ai_markup_pct": 1001}, {"usd_krw": 0}, {"overdraft": -5}):
        assert hq("PUT", "/rates", json={**DEFAULTS, **bad}).status_code in (400, 422), bad
    assert hq("GET", "/rates").json()["default"]["issue_fee"] == 150
    for company in ("001", "NOPE", "*"):                       # 모스코 · 없는 회사 · 기본값 행에는 고객사 설정 · 충전 불가
        hq.rate(company, expect=404)
        hq.entry(1000, companyid=company, expect=404)


# ── 2. 발행 차감 · 실패 (12/12: 볼타가 접수한 뒤 실패는 차감 유지, 접수 안 된 실패만 되돌림) ─────────
def test_every_customer_is_prepaid_and_platform_never(api, hq):
    """12/11 후불 없앰: 충전한 적 없는 고객사도 첫 장부터 차감(부족 허용 안에서). 모스코 쪽은 장부 · AI 차감이 없다."""
    no = send(api)["invoiceno"]
    assert invoice(no)["fee"] == 150 and ledger() == [("USE", -150)] and bal() == -150
    webhook(api, event(no, False))                             # 볼타가 접수한 뒤 실패 → 되돌리지 않는다 (12/12)
    assert bal() == -150 and ledger() == [("USE", -150)]
    with db.connect() as connection, connection.cursor() as cursor:
        assert Prepaid.rates(cursor, C)["prepaid"] and not Prepaid.rates(cursor, "001")["prepaid"]
        assert Prepaid.ai_check(cursor, "001", "ORDER") is None                       # 모스코는 잔액과 상관없이
        Prepaid.ai_use(cursor, "001", "ORDER", uuid.uuid4().hex, "x", 1)
    assert bal("001") == 0 and one("SELECT COUNT(*) AS n FROM prepaid_ledger01t WHERE companyid = '001'")["n"] == 0
    with pytest.raises(ValueError, match="고객사만"):
        Prepaid.create_request({"companyid": "001"}, 100000, "a")
    assert hq("PUT", f"/rates/{C}", json={"prepaid": False}).status_code in (200, 422)   # 예전 칸을 보내도 후불이 되지 않는다
    with db.connect() as connection, connection.cursor() as cursor:
        assert Prepaid.rates(cursor, C)["prepaid"]


def test_failure_duplicate_and_late_webhooks_settle_once(api, hq):
    """접수 뒤 실패 웹훅이 여러 번 와도 · 실패 뒤 성공이 늦게 와도 · 다시 실패가 와도 차감은 처음 한 번 그대로."""
    hq.entry(50000)
    no = send(api)["invoiceno"]
    assert bal() == 49850
    for _ in range(3):
        assert webhook(api, event(no, False)).status_code == 200
    assert bal() == 49850 and ledger()[1:] == [("USE", -150)] and invoice(no)["status"] == "FAILED"
    for _ in range(3):                                         # 실패 뒤 성공이 늦게 옴 → 발행완료, 더 빼지 않는다
        assert webhook(api, event(no)).status_code == 200
    assert bal() == 49850 and ledger()[1:] == [("USE", -150)] and invoice(no)["status"] == "ISSUED"
    webhook(api, event(no, False))
    assert bal() == 49850


@pytest.mark.parametrize("error", [(400, "INVALID_INPUT", "입력 오류"), (402, "POINT", "포인트 부족"), (429, "RATE", "요청 과다")])
def test_vendor_refusal_returns_all(api, hq, fake, error):  # noqa: F811
    hq.entry(50000)
    fake.fail_next = bolta.BoltaError(*error)
    assert send(api)["status"] == "FAILED" and bal() == 50000


def test_unknown_outcome_keeps_deduction_until_known(api, hq, fake):  # noqa: F811
    hq.entry(50000)
    for received in (True, False):
        before = bal()
        fake.fail_next = bolta.BoltaError(503, "TIMEOUT", "응답 없음")
        no = send(api)["invoiceno"]
        assert invoice(no)["status"] == "SENDING" and bal() == before - 150
        if not received:
            fake.received.clear()                              # 볼타에 접수되지 않은 것으로 밝혀짐
            execute("UPDATE taxinvoice01t SET createdat = now() - interval '10 minutes' WHERE companyid = %s AND invoiceno = %s", (C, no))
        for _ in range(2):
            api.post(f"/api/taxinvoice/invoices/{no}/refresh")
        assert (invoice(no)["status"], bal()) == (("ISSUED", before - 150) if received else ("FAILED", before))


def test_force_fail_keeps_fee_when_accepted(api, hq, monkeypatch):
    """12/12: 볼타가 접수한 건을 [실패 처리]해도 이용료는 그대로 (볼타 비용이 나갈 수 있음)."""
    def not_yet(key):
        raise bolta.BoltaError(404, "NOT_FOUND", "없음")
    monkeypatch.setattr(bolta, "retrieve", not_yet)
    hq.entry(50000)
    no = send(api)["invoiceno"]
    execute("UPDATE taxinvoice01t SET createdat = now() - interval '25 hours' WHERE companyid = %s AND invoiceno = %s", (C, no))
    for _ in range(2):
        ok(api.post(f"/api/taxinvoice/invoices/{no}/fail"))
    assert (invoice(no)["status"], invoice(no)["errorcode"]) == ("FAILED", "MANUAL_FAILED")
    assert bal() == 49850 and ledger()[1:] == [("USE", -150)]


def test_force_fail_returns_money_when_never_accepted(api, hq, fake):  # noqa: F811
    """응답을 못 받고(확인 필요) 볼타에도 접수되지 않은 건을 [실패 처리] → 접수 안 됨 · 이용료 되돌림."""
    hq.entry(50000)
    fake.fail_next = bolta.BoltaError(503, "TIMEOUT", "응답 없음")
    no = send(api)["invoiceno"]
    fake.received.clear()
    execute("UPDATE taxinvoice01t SET createdat = now() - interval '25 hours' WHERE companyid = %s AND invoiceno = %s", (C, no))
    assert invoice(no)["status"] == "SENDING" and bal() == 49850
    for _ in range(2):
        api.post(f"/api/taxinvoice/invoices/{no}/fail")
    assert (invoice(no)["status"], invoice(no)["errorcode"], invoice(no)["issuancekey"]) == ("FAILED", "NOT_RECEIVED", None)
    assert bal() == 50000 and ledger()[1:] == [("USE", -150), ("RETURN", 150)]


def test_late_issue_after_force_fail_is_charged_again(api, hq, fake, monkeypatch):  # noqa: F811
    """구멍 막기 (12/11): 실패 처리한 뒤 볼타에서 늦게 발행 완료가 오면 다시 발행완료 · 이용료 다시 차감.
    실패 처리 뒤 같은 매출을 다시 발행했어도 두 장 모두 이용료를 낸다 (한 장만 내던 구멍)."""
    def not_yet(key):
        raise bolta.BoltaError(404, "NOT_FOUND", "없음")
    monkeypatch.setattr(bolta, "retrieve", not_yet)
    hq.entry(50000)
    no = sale(api)
    first = send(api, no)["invoiceno"]
    execute("UPDATE taxinvoice01t SET createdat = now() - interval '25 hours' WHERE companyid = %s AND invoiceno = %s", (C, first))
    ok(api.post(f"/api/taxinvoice/invoices/{first}/fail"))
    assert bal() == 49850 and (invoice(first)["status"], invoice(first)["errorcode"]) == ("FAILED", "MANUAL_FAILED")   # 접수된 건: 그대로
    second = send(api, no)["invoiceno"]                       # 매출이 풀려 다시 발행
    assert bal() == 49700
    monkeypatch.setattr(bolta, "retrieve", fake.retrieve)     # 그사이 국세청에서 첫 장도 발행 완료
    for _ in range(2):
        api.post(f"/api/taxinvoice/invoices/{first}/refresh")
    assert invoice(first)["status"] == "ISSUED" and bal() == 49700   # 이미 빠져 있어 더 빼지 않는다
    tax_module.auto_check_once()                               # 자동 확인이 또 돌아도 한 번만
    assert bal() == 49700 and invoice(second)["status"] == "REQUESTED"


def test_failed_amend_returns_and_can_retry(api, hq, fake):  # noqa: F811
    hq.entry(50000)
    no = send(api)["invoiceno"]
    webhook(api, event(no))
    fake.fail_next = bolta.BoltaError(400, "X", "거절")
    assert cancel(api, no).status_code == 400 and bal() == 49850
    ok(cancel(api, no))
    assert bal() == 49700


def test_validation_error_before_sending_costs_nothing(api, hq):
    hq.entry(50000)
    execute("UPDATE customer01t SET businessno = '2208162518' WHERE companyid = %s AND customercode = 'C001'", (C,))
    assert send(api)["status"] == "FAILED" and bal() == 50000 and len(ledger()) == 1


# ── 3. 잔액 부족 ───────────────────────────────────────────────────
def test_overdraft_boundary_blocks_issue_but_not_amend(api, hq, fake):  # noqa: F811
    def count():
        return one("SELECT COUNT(*) AS n FROM taxinvoice01t WHERE companyid = %s", (C,))["n"]
    hq.rate(overdraft=300)
    first, second = send(api)["invoiceno"], send(api)["invoiceno"]
    assert bal() == -300                                       # 한도와 정확히 같으면 된다
    no, sent, made = sale(api), len(fake.sent), count()
    blocked = send(api, no)
    assert blocked["status"] == "FAILED" and "잔액이 부족" in blocked["message"]
    assert len(fake.sent) == sent and count() == made          # 볼타에도 안 보내고 흔적도 없음
    webhook(api, event(first))
    ok(cancel(api, first))
    assert bal() == -450                                       # 수정발행은 막지 않는다
    hq.rate(overdraft=300, issue_fee=0)
    assert send(api)["status"] == "REQUESTED"                  # 0원 단가는 잔액과 상관없이
    hq.rate(overdraft=0)
    hq.entry(600)
    assert bal() == 150 and send(api, no)["status"] == "REQUESTED" and bal() == 0
    assert send(api)["status"] == "FAILED" and bal() == 0
    webhook(api, event(second, False))                         # 접수 뒤 실패는 되돌리지 않는다 (12/12)
    assert bal() == 0


def test_parallel_issue_never_passes_limit(api, hq):
    """잔액 450원(3장) · 한도 0원에 8장을 동시에 → 정확히 3장만."""
    hq.rate(overdraft=0)
    hq.entry(450)
    sales, results, barrier = [sale(api) for _ in range(8)], [], threading.Barrier(8)

    def run(no):
        barrier.wait()
        results.append(tax_module.issue(USER, {"writedate": "2026-11-20", "groups": [{"customcode": "C001", "receiptnos": [no]}]})["results"][0]["status"])
    together(*((run, no) for no in sales))
    assert sorted(results) == ["FAILED"] * 5 + ["REQUESTED"] * 3 and bal() == 0


def test_parallel_webhooks_return_once(api, hq, fake):  # noqa: F811
    """같은 실패 웹훅이 동시에 여러 번: 접수된 건은 장부가 그대로, 접수 안 된 건(응답 없음 → 접수 안 됨)은 한 번만 되돌린다."""
    hq.entry(50000)
    nos = [send(api)["invoiceno"] for _ in range(2)]
    together(*((webhook, api, event(no, False)) for no in nos for _ in range(5)))
    assert bal() == 49700 and [t for t, _ in ledger()].count("RETURN") == 0
    fake.fail_next = bolta.BoltaError(503, "TIMEOUT", "응답 없음")
    lost = send(api)["invoiceno"]
    fake.received.clear()
    execute("UPDATE taxinvoice01t SET createdat = now() - interval '10 minutes' WHERE companyid = %s AND invoiceno = %s", (C, lost))
    together(*((api.post, f"/api/taxinvoice/invoices/{lost}/refresh") for _ in range(5)))
    assert invoice(lost)["status"] == "FAILED" and bal() == 49700 and [t for t, _ in ledger()].count("RETURN") == 1


# ── 4. 충전 · 정정 · 환불 ───────────────────────────────────────────
def test_request_approve_reject_cancel(api, hq):
    body = {"qty": 100000, "depositor": " 대한  스틸 "}
    assert api.post("/api/prepaid/my/requests", json={**body, "qty": 70000}).status_code == 400   # 정해진 금액만
    made = ok(api.post("/api/prepaid/my/requests", json=body))
    assert (made["supplyamt"], made["vat"]) == (100000, 10000)
    assert "이미 보낸" in api.post("/api/prepaid/my/requests", json=body).json()["detail"]
    rid = made["requestid"]
    assert api.post(f"/api/prepaid/my/requests/{rid}/cancel", T02_MASTER).status_code == 400      # 남의 요청
    assert bal() == 0                                          # 요청만으로는 잔액이 늘지 않는다
    hq.entry(50000, requestid=rid, expect=400)                 # 요청과 다른 금액
    hq.entry(100000, companyid="T02", requestid=rid, expect=404)
    hq.entry(100000, requestid=rid)
    hq.entry(100000, requestid=rid, expect=400)                # 두 번 승인 불가
    assert bal() == 100000 and api.post(f"/api/prepaid/my/requests/{rid}/cancel").status_code == 400
    row = one("SELECT * FROM prepaid_ledger01t WHERE companyid = %s", (C,))
    assert (row["supplyamt"], row["vat"], row["depositor"]) == (100000, 10000, "대한 스틸")

    rid = ok(api.post("/api/prepaid/my/requests", json=body))["requestid"]
    assert hq("POST", f"/requests/{rid}/reject", json={"memo": ""}).status_code == 400
    assert hq("POST", f"/requests/{rid}/reject", json={"memo": "입금 없음"}).status_code == 200
    hq.entry(100000, requestid=rid, expect=400)
    my = lambda: ok(api.get("/api/prepaid/my", params={"date_from": "2026-11-01", "date_to": "2026-12-31"}))["requests"]  # noqa: E731
    got = my()                                                 # 방금 반려된 요청은 사유를 보도록 남는다
    assert [(r["status"], r["memo"]) for r in got] == [("REJECTED", "입금 없음")]
    rid = ok(api.post("/api/prepaid/my/requests", json=body))["requestid"]
    assert [r["status"] for r in my()] == ["PENDING"]          # 대기 중인 것만
    ok(api.post(f"/api/prepaid/my/requests/{rid}/cancel"))
    hq.entry(100000, requestid=rid, expect=400)
    assert bal() == 100000 and my() == []                      # 취소 · 완료는 칸에 남지 않는다


def test_request_approved_by_six_people_at_once(api, hq):
    rid = ok(api.post("/api/prepaid/my/requests", json={"qty": 50000, "depositor": "a"}))["requestid"]
    done = []

    def run():
        try:
            done.append(Prepaid.add_entry("x", {"companyid": C, "entrytype": "CHARGE", "qty": 50000, "requestid": rid,
                                                "request_key": uuid.uuid4().hex}))
        except ValueError:
            pass
    together(*[(run,)] * 6)
    assert len(done) == 1 and bal() == 50000


def test_double_click_cancel_payback(api, hq):
    key = uuid.uuid4().hex
    hq.entry(100000, request_key=key)
    response = hq("POST", "/entries", json={"companyid": C, "entrytype": "CHARGE", "qty": 100000, "request_key": key})
    assert response.status_code in (400, 409) and bal() == 100000
    send(api)
    charge, use = (one("SELECT ledgerid FROM prepaid_ledger01t WHERE companyid = %s AND entrytype = %s", (C, t))["ledgerid"] for t in ("CHARGE", "USE"))
    assert hq("POST", f"/entries/{use}/cancel", json={"memo": "x"}).status_code == 404       # 차감은 취소 대상이 아니다
    assert hq("POST", f"/entries/{charge}/cancel", json={"memo": " "}).status_code == 400
    assert hq("POST", f"/entries/{charge}/cancel", json={"memo": "금액 잘못"}).json()["balance"] == -150
    assert hq("POST", f"/entries/{charge}/cancel", json={"memo": "또"}).status_code == 400 and bal() == -150
    hq.entry(10000)
    hq.entry(9851, entrytype="PAYBACK", expect=400)
    hq.entry(100, entrytype="PAYBACK", memo="", expect=400)
    hq.entry(850, entrytype="PAYBACK")
    hq.entry(1000, entrytype="GIFT", expect=422)               # 무상 지급은 없앴다 (입금 충전 · 환불만)
    assert bal() == 9000
    hq.entry(100, ledgerdate=(TODAY + timedelta(days=1)).isoformat(), expect=400)
    for qty in (0, -5, 100_000_001):
        hq.entry(qty, expect=422)
    paid = one("SELECT SUM(supplyamt) AS s, SUM(vat) AS v FROM prepaid_ledger01t WHERE companyid = %s", (C,))
    assert (paid["s"], paid["v"]) == (9150, 915)               # 입금 통계: 취소 · 환불은 빠지고 무상은 0원


def test_ledger_cannot_be_edited_even_by_sql(hq):
    hq.entry(1000)
    for sql in ("UPDATE prepaid_ledger01t SET qty = 999999 WHERE companyid = 'T01'", "DELETE FROM prepaid_ledger01t WHERE companyid = 'T01'"):
        with pytest.raises(psycopg2.Error, match="충전금 장부"):
            execute(sql)
    assert bal() == 1000


# ── 5. AI 비용 ─────────────────────────────────────────────────────
def ai(feature="ORDER", rid=None, usd=0.01):
    with db.connect() as connection, connection.cursor() as cursor:
        message = Prepaid.ai_check(cursor, C, feature)
        if not message:
            Prepaid.ai_use(cursor, C, feature, rid or uuid.uuid4().hex, T01_MASTER, usd)
        return message


def ai_rows():
    return [(r["qty"], r["cost_krw"], r["refno"]) for r in rows("SELECT * FROM prepaid_ledger01t WHERE companyid = %s AND kind = 'AI' ORDER BY ledgerid", (C,))]


def test_ai_cost_times_markup_from_one_wallet(api, hq):
    assert "잔액" in ai() and ai_rows() == []                   # 고객사는 잔액 0원이면 막힘
    hq.entry(1000)
    ai("ORDER", "same")
    ai("ORDER", "same")                                        # 같은 요청은 한 번만
    assert ai_rows() == [(-28, 14, "AI 주문서인식")] and bal() == 972   # 0.01달러 × 1,400원 = 14원 원가 × 2배
    ai("CHAT", usd=0.0001234)                                  # 0.17원 원가 → 원 단위 올림 1원, 차감 0.35원 → 1원
    ai(usd=0)                                                  # 비용 0 이면 기록하지 않는다
    assert ai_rows()[1:] == [(-1, 1, "AI 업무비서")] and bal() == 971
    assert hq("PUT", "/rates", json={**DEFAULTS, "ai_markup_pct": 300, "usd_krw": 1500}).status_code == 200
    ai()
    assert ai_rows()[-1][:2] == (-45, 15) and bal() == 926
    ai(usd=1)                                                  # 남은 잔액보다 비싸도 이미 끝난 요청은 차감 (마이너스)
    assert bal() == 926 - 4500 and "잔액" in ai("CHAT")
    send(api)                                                  # 계산서는 마이너스 한도 안에서 같은 잔액으로
    assert bal() == 926 - 4500 - 150
    span = {"date_from": TODAY.isoformat(), "date_to": TODAY.isoformat()}
    mine = ok(api.get("/api/prepaid/my/history", params=span))["items"]
    admin = hq("GET", "/history", params={**span, "companyid": C}).json()["items"]
    assert "cost_krw" not in mine[1] and admin[1]["cost_krw"] == 1500 and mine[1]["qty"] == -4500   # 원가는 모스코 화면에만
    month = next(m for m in ok(api.get("/api/prepaid/my", params=span))["months"] if m["current"])
    assert (month["ai"], month["ai_count"], month["tax"], month["tax_count"]) == (28 + 1 + 45 + 4500, 4, 150, 1)


def test_real_order_and_chat_records(hq):
    """실제 예약 · 기록 함수로: 성공만 원가 × 배수 차감, 실패는 0, 잔액 0원이면 새 요청을 받지 않는다."""
    hq.entry(3000)   # 주문서인식 예약 2건(0.5달러 × 1,400원 × 2배 = 1,400원씩)이 동시에 들어갈 만큼 (12/12 예약 금액도 잔액에서 뺌)
    made = []
    for _ in range(2):
        rid = str(uuid.uuid4())
        made.append((rid, AIOrder._reserve_request(C, "T01", T01_MASTER, uuid.uuid4().hex, rid)["request_hash"]))
    for index, (rid, request_hash) in enumerate(made):
        AIOrder._create_analysis_audit(request_id=rid, companyid=C, companyname="T01", username="m", user_email=T01_MASTER, filename="a.pdf", file_sha256="0" * 64)
        usage = {**AIOrder._record_usage(request_hash, None, index == 0), "estimated_cost_usd": 0.01}
        if index == 0:
            AIOrder._update_analysis_audit(C, rid, "response_received", usage=usage)
            assert bal() == 3000                               # 성공이 확정되기 전에는 빼지 않는다
            AIOrder._update_analysis_audit(C, rid, "succeeded", usage=usage, extraction={})
        else:
            AIOrder._update_analysis_audit(C, rid, "failed_unknown", usage=usage, error_type="x")
    quota = AIOrder.month_quota(C)["prepaid"]                  # 주문서인식 화면: 이번 달 사용 금액 · 잔액 (횟수 대신)
    assert bal() == 2972 and (quota["balance"], quota["used_amount"]) == (2972, 28) and AIOrder.month_quota("001")["prepaid"] is None
    tokens = {"input_tokens": 20000, "cached_input_tokens": 0, "output_tokens": 3000, "reasoning_tokens": 0, "api_calls": 1}
    costs = []
    for success in (True, False):
        rid = str(uuid.uuid4())
        AIChat._reserve(C, "T01", "m", T01_MASTER, rid, "q")
        costs.append(AIChat._finish(rid, tokens, success, []))
    with db.connect() as connection, connection.cursor() as cursor:
        price = Prepaid.ai_price(Prepaid.rates(cursor, C), costs[0])[0]
    assert price > 0 and bal() == 2972 - price                  # 실패한 대화는 토큰을 썼어도 고객사 충전금에서는 안 뺀다
    hq.entry(bal(), entrytype="PAYBACK")
    with pytest.raises(AIOrder.AIOrderError, match="잔액"):
        AIOrder._reserve_request(C, "T01", T01_MASTER, uuid.uuid4().hex, str(uuid.uuid4()))
    with pytest.raises(AIChat.AIChatError, match="잔액"):
        AIChat._reserve(C, "T01", "m", T01_MASTER, str(uuid.uuid4()), "q")


# ── 6. 조회 · 권한 · 회사 분리 ──────────────────────────────────────
def test_screens_agree_with_ledger(api, hq, fake):  # noqa: F811
    """12/12 결정 A: 모든 화면이 '돈이 빠진 날'의 달로 센다 → 충전금현황 · 충전금관리 · 세금계산서 이용 탭 · 이용현황 금액이 같다.
    시험 계산서는 작성일자가 11/20 이고 오늘 발행한다 (월말 작성 · 다음 달 발행과 같은 경우) → 오늘이 속한 달로 센다.
    1장 발행완료 + 1장 접수 뒤 실패(12/12: 이용료 받음) + 1장 결과 대기(빠진 돈이라 센다) + 1장 볼타가 받지 않음(아무 데도 안 셈)."""
    execute("DELETE FROM taxinvoice01t WHERE companyid = %s", (C,))
    hq.entry(50000)
    pre = send(api)["invoiceno"]
    webhook(api, event(pre))
    webhook(api, event(send(api)["invoiceno"], False))
    waiting = send(api)["invoiceno"]
    fake.fail_next = bolta.BoltaError(400, "INVALID_INPUT", "입력 오류")   # 요청 단계에서 거절 → 차감 + 되돌림 (같은 날, 0)
    assert send(api)["status"] == "FAILED"
    assert invoice(waiting)["status"] == "REQUESTED" and invoice(pre)["writedate"].isoformat() == "2026-11-20"
    this = TODAY.strftime("%Y-%m")
    body = ok(api.get("/api/prepaid/my", params={"date_from": "2026-11-01", "date_to": TODAY.isoformat()}))
    month = {m["month"]: m for m in body["months"]}
    assert body["balance"] == 49550 and body["prepaid"] and (month[this]["tax"], month[this]["tax_count"]) == (450, 3)
    usage = ok(api.get("/api/taxinvoice/usage", params={"ym": this}))
    # 정발행 = 발행완료 + 결과 대기, 실패 = 접수 뒤 실패(이용료 받음), 이용 건수 = 셋의 합 = 충전금현황 건수
    assert (usage["issued"], usage["failed"], usage["pending"], usage["count"], usage["fee"]) == (2, 1, 1, 3, 450)
    if this != "2026-11":                                      # 작성일자 달(11월)에는 들어가지 않는다
        assert ok(api.get("/api/taxinvoice/usage", params={"ym": "2026-11"}))["fee"] == 0 and month["2026-11"]["tax"] == 0
    row = next(r for r in TaxInvoiceUsage.report(TODAY, TODAY)["companies"] if r["companyid"] == C)
    assert (row["total_fee"], row["total_count"], row["total_failed"], row["total_pending"]) == (450, 3, 1, 1) and "total_bill" not in row
    span = {"date_from": TODAY.isoformat(), "date_to": TODAY.isoformat()}
    page = ok(api.get("/api/prepaid/my/history", params={**span, "size": 2}))
    # 장부: 충전 + 차감 3 + (거절된 건) 차감 · 되돌림 = 6줄
    assert page["total"] == {"count": 6, "charged": 50000, "used": 450} and len(page["items"]) == 2
    items = ok(api.get("/api/prepaid/my/history", params={**span, "size": 10}))["items"]
    # 화면: 접수 뒤 실패한 차감 줄만 '접수 후 발행 실패' (1줄) · 거절된 건은 차감 줄에 표시 없이 되돌림 줄이 짝
    assert sorted((i["entrytype"], i["chargedfail"]) for i in items if i["entrytype"] in ("USE", "RETURN") and i["chargedfail"]) == [("USE", True)]
    refused = [i for i in items if i["entrytype"] == "RETURN"]
    assert len(refused) == 1 and not any(i["chargedfail"] for i in items if i["refno"] == refused[0]["refno"])
    last = ok(api.get("/api/prepaid/my/history", params={**span, "size": 2, "page": 3}))["items"]
    assert last[-1]["who"] == "운영사" and last[-1]["entrytype"] == "CHARGE"
    assert hq("GET", "/history", params={**span, "companyid": C}).json()["items"][-1]["who"] == "충전담당"
    listed = hq("GET", "").json()["items"]
    mine = next(i for i in listed if i["companyid"] == C)
    assert (mine["balance"], mine["tax_month"], mine["low"]) == (49550, 450, False) and "prepaid" not in mine
    assert not any(i["companyid"] == "001" for i in listed)
    setup = ok(api.get("/api/taxinvoice/setup"))["billing"]
    assert (setup["prepaid"], setup["balance"], setup["issue_fee"]) == (True, 49550, 150)
    webhook(api, event(waiting, False))                        # 결과 대기가 접수 뒤 실패로 끝나도 이용료는 그대로 · 실패로 옮겨 센다
    usage = ok(api.get("/api/taxinvoice/usage", params={"ym": this}))
    month = {m["month"]: m for m in ok(api.get("/api/prepaid/my", params=span))["months"]}
    assert (usage["fee"], usage["pending"], usage["failed"], usage["issued"], usage["count"], month[this]["tax"]) == (450, 0, 2, 1, 3, 450)
    assert next(i for i in hq("GET", "").json()["items"] if i["companyid"] == C)["tax_month"] == 450


def test_permissions_and_company_isolation(api, hq):
    hq.entry(50000)
    calls = [("GET", "", {}), ("GET", "/rates", {}), ("PUT", "/rates", {"json": DEFAULTS}), ("PUT", "/rates/T01", {"json": {"issue_fee": 0}}),
             ("POST", "/entries", {"json": {"companyid": C, "entrytype": "CHARGE", "qty": 1, "request_key": "x" * 8}}),
             ("POST", "/entries/1/cancel", {"json": {"memo": "x"}}), ("POST", "/requests/1/reject", {"json": {"memo": "x"}})]
    execute("""INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby) VALUES ('T01', %s, 'PREPAID_BALANCE', 'Y', 'pytest')
               ON CONFLICT DO NOTHING""", (T01_MASTER,))        # 고객사 계정에 메뉴 행을 억지로 넣어도
    security.invalidate_all_access_cache()
    plain = Hq(api, PLAIN)
    for method, path, kw in calls:
        assert api.call(method, ADMIN + path, T01_MASTER, **kw).status_code == 403, path
        assert plain(method, path, **kw).status_code == 403, path
        assert api.client.request(method, ADMIN + path, **kw).status_code in (401, 403), path
    execute("DELETE FROM usermenupermission01t WHERE useremail = %s AND menuid = 'PREPAID_BALANCE'", (T01_MASTER,))
    span = {"date_from": TODAY.isoformat(), "date_to": TODAY.isoformat()}
    assert api.get("/api/prepaid/my", T01_NOMENU, params=span).status_code == 403
    other = ok(api.get("/api/prepaid/my", T02_MASTER, params={**span, "companyid": C}))
    assert other["balance"] == 0 and other["prepaid"]           # T02 자기 회사 (C 를 넘겨도 무시)
    assert ok(api.get("/api/prepaid/my/history", T02_MASTER, params={**span, "companyid": C}))["items"] == []
    assert bal() == 50000


# ── 7. 무작위 ──────────────────────────────────────────────────────
@pytest.mark.parametrize("seed", range(3))
def test_random_days(api, hq, fake, seed):  # noqa: F811
    """충전 · 취소 · 환불 · 발행 · 실패 · 늦은 성공 · 단가 변경을 섞어 60번. 손으로 따로 센 잔액과 늘 같아야 한다."""
    rng = random.Random(seed)
    hq.entry(20000)
    expected, fee, live = 20000, 150, {}
    for _ in range(60):
        action = rng.choice(["issue", "issue", "issue", "fail", "late", "done", "charge", "undo", "payback", "rate", "refuse"])
        if action in ("issue", "refuse"):
            if action == "refuse":
                fake.fail_next = bolta.BoltaError(400, "X", "거절")
            result = send(api)
            if action == "issue":
                assert result["status"] == "REQUESTED"
                live[result["invoiceno"]] = [fee, "REQUESTED"]
                expected -= fee
        elif action in ("fail", "late", "done") and live:
            no = rng.choice(list(live))
            paid, now = live[no]
            webhook(api, event(no, action != "fail"))
            # 12/12: 접수된 건은 실패해도 · 늦게 성공해도 처음 뺀 금액 그대로 (paid 는 바뀌지 않음)
            if action == "fail" and now == "REQUESTED":
                live[no][1] = "FAILED"
            elif action != "fail":
                live[no][1] = "ISSUED"
        elif action == "charge":
            amount = rng.randint(1, 9999)
            hq.entry(amount)
            expected += amount
        elif action == "undo":
            row = one("""SELECT ledgerid, qty FROM prepaid_ledger01t p WHERE companyid = %s AND entrytype = 'CHARGE' AND qty < 10000
                            AND NOT EXISTS (SELECT 1 FROM prepaid_ledger01t x WHERE x.cancelof = p.ledgerid) LIMIT 1""", (C,))
            if row:
                assert hq("POST", f"/entries/{row['ledgerid']}/cancel", json={"memo": "정정"}).status_code == 200
                expected -= row["qty"]
        elif action == "payback" and expected > 10000:
            hq.entry(77, entrytype="PAYBACK")
            expected -= 77
        elif action == "rate":
            fee = rng.choice([0, 90, 150, 201])
            hq.rate(issue_fee=fee)
        assert bal() == expected, action


# ── 8. 충전금관리 목록: 서버에서 검색 · 보기 · 쪽 나누기 ─────────────────────
def test_admin_list_search_filter_and_pages(api, hq):
    hq.entry(5000)                                             # T01: 충전식 · 잔액 5,000 < 부족 기준 10,000 → 충전 필요
    def get(**params):
        response = hq("GET", "", params=params)
        assert response.status_code == 200, response.text
        return response.json()
    every = get(size=100)
    assert every["total"] == len(every["items"]) and every["summary"]["customers"] == every["total"]
    low = get(status="low", size=100)
    assert [i["companyid"] for i in low["items"] if i["companyid"] in ("T01", "T02")] == ["T01", "T02"] and all(i["low"] for i in low["items"])   # T02 = 0원 (충전 전)
    assert hq("GET", "", params={"status": "postpaid"}).status_code == 422   # 후불 보기는 없앴다
    assert [i["companyid"] for i in get(q="T01")["items"]] == ["T01"] and get(q="%")["total"] == 0   # % 는 글자 그대로
    one_page = get(size=1, page=2)
    assert len(one_page["items"]) == 1 and one_page["total"] == every["total"] and one_page["items"][0]["companyid"] == every["items"][1]["companyid"]
    assert hq("GET", "", params={"status": "nope"}).status_code == 422
    rid = ok(api.post("/api/prepaid/my/requests", json={"qty": 50000, "depositor": "a"}))["requestid"]
    asked = get(q="T02")                                       # 다른 고객사만 보는 쪽에서도 요청은 보인다
    assert [(r["requestid"], r["companyname"], r["balance"]) for r in asked["requests"]] == [(rid, one("SELECT companyname FROM company01t WHERE companyid = 'T01'")["companyname"], 5000)]


# ── 9. 헤더 종 충전금 알림: 고객사 단계 · 모스코 충전 필요 고객사 · 충전 요청 ─────────────
def test_need_level_rules():
    lv = Prepaid.need_level
    assert lv(False, -99999, 150, 0, 10000) is None                    # 모스코 쪽은 알리지 않는다
    assert lv(True, 20000, 150, 10000, 10000) is None
    assert lv(True, 9999, 150, 10000, 10000) == "low"
    assert lv(True, 0, 150, 10000, 10000) == "empty"                    # 0원 → AI 멈춤 (정발행은 마이너스 허용으로 아직 됨)
    assert lv(True, -9851, 150, 10000, 10000) == "limit"                # 다음 정발행이 -10,000 을 넘음
    assert lv(True, 100, 150, 0, 0) == "limit"                          # 잔액은 있어도 1건 이용료보다 적고 허용 0원


def test_alerts_mine_and_admin(api, hq):
    mine = lambda: ok(api.get("/api/prepaid/my/alert"))              # noqa: E731
    def admin():
        response = hq("GET", "/alerts")
        assert response.status_code == 200, response.text
        found = [c for c in response.json()["companies"] if c["companyid"] == "T01"]
        return [(c["companyid"], c["level"]) for c in found], response.json()
    assert mine()["level"] == "empty" and admin()[0] == [("T01", "empty")]   # 충전 전 = 0원 (후불 없음)
    hq.entry(20000)
    assert mine()["level"] is None and admin()[0] == []
    hq.entry(15000, "PAYBACK")                                          # 5,000 < 부족 기준 10,000
    assert (mine()["level"], mine()["balance"]) == ("low", 5000) and admin()[0] == [("T01", "low")]
    hq.entry(5000, "PAYBACK")                                           # 0원
    assert mine()["level"] == "empty" and admin()[0] == [("T01", "empty")]
    hq.rate(overdraft=0)                                                # 허용 0원 → 정발행도 막힘
    assert mine()["level"] == "limit" and admin()[0] == [("T01", "limit")]
    assert hq("GET", "", params={"status": "low", "q": "T01"}).json()["total"] == 1   # 목록 '충전 필요'도 같은 기준
    rid = ok(api.post("/api/prepaid/my/requests", json={"qty": 50000, "depositor": "a"}))["requestid"]
    assert mine()["pending"] == 1 and rid in [r["requestid"] for r in admin()[1]["requests"]]
    assert api.get(ADMIN + "/alerts").status_code in (401, 403)        # 고객사는 모스코 알림을 못 본다
