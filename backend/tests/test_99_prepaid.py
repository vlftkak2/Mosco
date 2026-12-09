"""요금 단가 · 충전금 (0051, 12/08) — 돈이 움직이는 모든 경로. 볼타는 가짜(test_96 의 fake), DB 흐름은 실제.

시험이 끝날 때마다 장부를 처음부터 다시 더해 본다 (_audit): 줄마다 저장된 잔액 = 앞줄까지의 합계,
계산서마다 장부 합계 = 실패면 0 · 아니면 -(발행할 때 단가).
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
DEFAULTS = dict(issue_fee=150, amend_fee=150, ai_free=300, overdraft=10000, low_balance=10000, ai_order_cost=5, ai_chat_cost=1,
                charge_amounts=[50000, 100000, 300000], ai_packs=[{"count": 100, "price": 1000}, {"count": 300, "price": 2500}, {"count": 1000, "price": 7000}],
                bank_info="시험은행 1-2-3")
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

    def entry(self, qty, kind="TAX", entrytype="CHARGE", companyid=C, expect=200, **kw):
        body = {"companyid": companyid, "kind": kind, "entrytype": entrytype, "qty": qty, "request_key": uuid.uuid4().hex, "memo": "시험", **kw}
        response = self("POST", "/entries", json=body)
        assert response.status_code == expect, response.text
        return response.json()

    def rate(self, companyid=C, expect=200, prepaid=True, **kw):
        response = self("PUT", f"/rates/{companyid}", json={"prepaid": prepaid, **kw})
        assert response.status_code == expect, response.text
        return response.json()


def _audit(companyid=C):
    for kind in ("TAX", "AI"):
        total = 0
        for row in rows("SELECT * FROM prepaid_ledger01t WHERE companyid = %s AND kind = %s ORDER BY ledgerid", (companyid, kind)):
            total += row["qty"]
            assert row["balance"] == total, row
            assert row["vat"] == Prepaid.vat_of(row["supplyamt"])
    for row in rows("""SELECT t.invoiceno, t.status, t.fee, SUM(p.qty) AS net FROM prepaid_ledger01t p
                         JOIN taxinvoice01t t ON t.companyid = p.companyid AND t.clientref = p.refkey
                        WHERE p.companyid = %s AND p.kind = 'TAX' GROUP BY 1, 2, 3""", (companyid,)):
        assert row["net"] == (0 if row["status"] == "FAILED" else -row["fee"]), row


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


def bal(kind="TAX", companyid=C):
    with db.connect() as connection, connection.cursor() as cursor:
        return Prepaid.balance_of(cursor, companyid, kind)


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
                {"ai_packs": [{"count": 100, "price": 1}, {"count": 100, "price": 2}]}, {"ai_packs": [{"count": 0, "price": 1}]}, {"overdraft": -5}):
        assert hq("PUT", "/rates", json={**DEFAULTS, **bad}).status_code in (400, 422), bad
    assert hq("GET", "/rates").json()["default"]["issue_fee"] == 150
    for company in ("001", "NOPE", "*"):                       # 모스코 · 없는 회사 · 기본값 행에는 고객사 설정 · 충전 불가
        hq.rate(company, expect=404)
        hq.entry(1000, companyid=company, expect=404)


# ── 2. 발행 차감 · 실패 환불 ────────────────────────────────────────
def test_postpaid_company_is_never_deducted(api, hq):
    no = send(api)["invoiceno"]
    assert invoice(no)["fee"] == 150 and ledger() == []
    hq.entry(50000)                                            # 충전식으로 바뀐 뒤 결과가 와도 후불로 나간 건은 장부에 안 들어온다
    webhook(api, event(no, False))
    webhook(api, event(no))
    assert ledger() == [("CHARGE", 50000)]


def test_failure_duplicate_and_late_webhooks_settle_once(api, hq):
    hq.entry(50000)
    no = send(api)["invoiceno"]
    assert bal() == 49850
    for _ in range(3):
        assert webhook(api, event(no, False)).status_code == 200
    assert bal() == 50000 and ledger()[1:] == [("USE", -150), ("RETURN", 150)]
    for _ in range(3):                                         # 실패 뒤 성공이 늦게 옴 → 한 번만 다시 차감
        assert webhook(api, event(no)).status_code == 200
    assert bal() == 49850 and ledger()[3:] == [("USE", -150)]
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


def test_force_fail_returns_money(api, hq, monkeypatch):
    def not_yet(key):
        raise bolta.BoltaError(404, "NOT_FOUND", "없음")
    monkeypatch.setattr(bolta, "retrieve", not_yet)
    hq.entry(50000)
    no = send(api)["invoiceno"]
    execute("UPDATE taxinvoice01t SET createdat = now() - interval '25 hours' WHERE companyid = %s AND invoiceno = %s", (C, no))
    for _ in range(2):
        ok(api.post(f"/api/taxinvoice/invoices/{no}/fail"))
    assert bal() == 50000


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
    webhook(api, event(second, False))
    assert bal() == 150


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


def test_parallel_webhooks_return_once(api, hq):
    hq.entry(50000)
    nos = [send(api)["invoiceno"] for _ in range(2)]
    together(*((webhook, api, event(no, False)) for no in nos for _ in range(5)))
    assert bal() == 50000 and [t for t, _ in ledger()].count("RETURN") == 2


# ── 4. 충전 · 정정 · 환불 ───────────────────────────────────────────
def test_request_approve_reject_cancel(api, hq):
    body = {"kind": "TAX", "qty": 100000, "depositor": " 대한  스틸 "}
    assert "충전식" in api.post("/api/prepaid/my/requests", json=body).json()["detail"]           # 후불 고객사
    hq.rate()
    assert api.post("/api/prepaid/my/requests", json={**body, "qty": 70000}).status_code == 400   # 정해진 금액만
    made = ok(api.post("/api/prepaid/my/requests", json=body))
    assert (made["supplyamt"], made["vat"]) == (100000, 10000)
    assert "이미 보낸" in api.post("/api/prepaid/my/requests", json=body).json()["detail"]
    rid = made["requestid"]
    assert api.post(f"/api/prepaid/my/requests/{rid}/cancel", T02_MASTER).status_code == 400      # 남의 요청
    assert bal() == 0                                          # 요청만으로는 잔액이 늘지 않는다
    hq.entry(100000, kind="AI", requestid=rid, expect=404)     # 종류가 다름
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
    rid = ok(api.post("/api/prepaid/my/requests", json=body))["requestid"]
    ok(api.post(f"/api/prepaid/my/requests/{rid}/cancel"))
    hq.entry(100000, requestid=rid, expect=400)
    assert bal() == 100000
    got = ok(api.get("/api/prepaid/my", params={"date_from": "2026-11-01", "date_to": "2026-12-31"}))["requests"]
    assert [r["status"] for r in got] == ["CANCELED", "REJECTED", "DONE"] and got[1]["memo"] == "입금 없음"


def test_request_approved_by_six_people_at_once(api, hq):
    hq.rate()
    rid = ok(api.post("/api/prepaid/my/requests", json={"kind": "TAX", "qty": 50000, "depositor": "a"}))["requestid"]
    done = []

    def run():
        try:
            done.append(Prepaid.add_entry("x", {"companyid": C, "kind": "TAX", "entrytype": "CHARGE", "qty": 50000, "requestid": rid,
                                                "request_key": uuid.uuid4().hex}))
        except ValueError:
            pass
    together(*[(run,)] * 6)
    assert len(done) == 1 and bal() == 50000


def test_double_click_cancel_payback_gift(api, hq):
    key = uuid.uuid4().hex
    hq.entry(100000, request_key=key)
    response = hq("POST", "/entries", json={"companyid": C, "kind": "TAX", "entrytype": "CHARGE", "qty": 100000, "request_key": key})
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
    hq.entry(1000, entrytype="GIFT")
    assert bal() == 10000
    hq.entry(100, ledgerdate=(TODAY + timedelta(days=1)).isoformat(), expect=400)
    for qty in (0, -5, 100_000_001):
        hq.entry(qty, expect=422)
    paid = one("SELECT SUM(supplyamt) AS s, SUM(vat) AS v FROM prepaid_ledger01t WHERE companyid = %s", (C,))
    assert (paid["s"], paid["v"]) == (9150, 915)               # 입금 통계: 취소 · 환불은 빠지고 무상은 0원


def test_switch_back_to_postpaid_only_at_zero(api, hq):
    hq.entry(150)
    hq.rate(prepaid=False, expect=400)
    send(api)
    hq.rate(prepaid=False)
    no = send(api)["invoiceno"]
    assert bal() == 0 and invoice(no)["status"] == "REQUESTED"
    hq.rate()
    send(api)
    assert bal() == -150
    hq.rate(prepaid=False, expect=400)                         # 못 받은 부족분이 있는 채로 후불 전환 불가


def test_ledger_cannot_be_edited_even_by_sql(hq):
    hq.entry(1000)
    for sql in ("UPDATE prepaid_ledger01t SET qty = 999999 WHERE companyid = 'T01'", "DELETE FROM prepaid_ledger01t WHERE companyid = 'T01'"):
        with pytest.raises(psycopg2.Error, match="충전금 장부"):
            execute(sql)
    assert bal() == 1000


# ── 5. AI 횟수 ─────────────────────────────────────────────────────
def ai(feature="ORDER", rid=None):
    with db.connect() as connection, connection.cursor() as cursor:
        message = Prepaid.ai_check(cursor, C, feature)
        if not message:
            Prepaid.ai_use(cursor, C, feature, rid or uuid.uuid4().hex, T01_MASTER)
        return message


def state():
    with db.connect() as connection, connection.cursor() as cursor:
        s = Prepaid.ai_state(cursor, C)
        return s["free_left"], s["balance"]


def test_ai_free_first_then_paid_then_blocked(api, hq):
    assert ai() is None and ledger("AI") == []                 # 후불은 기존 한도 방식 그대로
    hq.rate(ai_free=12)
    ai("ORDER", "same")
    ai("ORDER", "same")                                        # 같은 요청은 한 번만
    assert state() == (7, 0)
    ai("CHAT")
    ai()
    assert state() == (1, 0) and "부족" in ai()
    assert ai("CHAT") is None and state() == (0, 0) and "부족" in ai("CHAT")
    hq.entry(150, kind="AI", expect=400)                       # 묶음에 없는 횟수
    hq.entry(100, kind="AI")
    row = one("SELECT * FROM prepaid_ledger01t WHERE companyid = %s AND kind = 'AI' AND entrytype = 'CHARGE'", (C,))
    assert (row["supplyamt"], row["vat"]) == (1000, 100)
    hq.rate(ai_free=14)                                        # 무료 2회 남음 + 5회 필요 → 2 무료 · 3 충전
    ai()
    assert state() == (0, 97) and bal() == 0                   # 계산서 잔액과 섞이지 않는다
    with db.connect() as connection, connection.cursor() as cursor:   # 지난달 사용은 이번 달 무료 횟수에서 안 빠진다
        cursor.execute("SELECT set_config('mosco.skip_close_check', 'on', true)")
        cursor.execute("UPDATE prepaid_ledger01t SET ledgerdate = %s WHERE companyid = %s AND entrytype = 'USE'", (TODAY.replace(day=1) - timedelta(days=1), C))
    assert state() == (14, 97)


def test_ai_request_keeps_quoted_price(api, hq):
    hq.rate()
    rid = ok(api.post("/api/prepaid/my/requests", json={"kind": "AI", "qty": 300, "depositor": "a"}))["requestid"]
    hq("PUT", "/rates", json={**DEFAULTS, "ai_packs": [{"count": 300, "price": 9000}]})
    hq.entry(300, kind="AI", requestid=rid)
    row = one("SELECT * FROM prepaid_ledger01t WHERE companyid = %s", (C,))
    assert (row["qty"], row["supplyamt"], row["vat"]) == (300, 2500, 250)


def test_real_order_and_chat_records(hq):
    """실제 예약 · 기록 함수로: 처리 중인 요청까지 세고, 성공만 차감, 실패는 0."""
    hq.rate(ai_free=10)
    made = []
    for _ in range(2):
        rid = str(uuid.uuid4())
        made.append((rid, AIOrder._reserve_request(C, "T01", T01_MASTER, uuid.uuid4().hex, rid)["request_hash"]))
    with pytest.raises(AIOrder.AIOrderError, match="부족"):     # 두 건 처리 중(10회) → 세 번째는 거절
        AIOrder._reserve_request(C, "T01", T01_MASTER, uuid.uuid4().hex, str(uuid.uuid4()))
    with pytest.raises(AIChat.AIChatError, match="부족"):
        AIChat._reserve(C, "T01", "m", T01_MASTER, str(uuid.uuid4()), "q")
    for index, (rid, request_hash) in enumerate(made):
        AIOrder._create_analysis_audit(request_id=rid, companyid=C, companyname="T01", username="m", user_email=T01_MASTER, filename="a.pdf", file_sha256="0" * 64)
        usage = AIOrder._record_usage(request_hash, None, index == 0)
        if index == 0:
            AIOrder._update_analysis_audit(C, rid, "response_received", usage=usage)
            assert state() == (10, 0)
            AIOrder._update_analysis_audit(C, rid, "succeeded", usage=usage, extraction={})
        else:
            AIOrder._update_analysis_audit(C, rid, "failed_unknown", error_type="x")
    assert state() == (5, 0) and AIOrder.month_quota(C)["prepaid"]["free_left"] == 5
    zero = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0, "api_calls": 1}
    for success in (True, False):
        rid = str(uuid.uuid4())
        AIChat._reserve(C, "T01", "m", T01_MASTER, rid, "q")
        AIChat._finish(rid, zero, success, [])
    assert state() == (4, 0)


# ── 6. 조회 · 권한 · 회사 분리 ──────────────────────────────────────
def test_screens_agree_with_ledger_and_month_end_bill(api, hq):
    execute("DELETE FROM taxinvoice01t WHERE companyid = %s", (C,))
    post = send(api)["invoiceno"]                              # 후불 1장
    webhook(api, event(post))
    hq.entry(50000)
    pre = send(api)["invoiceno"]                               # 충전식 1장 발행완료 + 1장 실패
    webhook(api, event(pre))
    webhook(api, event(send(api)["invoiceno"], False))
    body = ok(api.get("/api/prepaid/my", params={"date_from": "2026-11-01", "date_to": TODAY.isoformat()}))
    assert body["tax"]["balance"] == 49850 and sum(m["tax"] for m in body["months"]) == 300 and sum(m["tax_count"] for m in body["months"]) == 2
    usage = ok(api.get("/api/taxinvoice/usage", params={"ym": "2026-11"}))
    assert (usage["issued"], usage["failed"], usage["count"], usage["fee"]) == (2, 1, 2, 300)
    row = next(r for r in TaxInvoiceUsage.report(date(2026, 11, 1), date(2026, 11, 30))["companies"] if r["companyid"] == C)
    assert (row["total_fee"], row["total_bill"], row["total_count"], row["total_failed"]) == (300, 150, 2, 1)   # 이미 뺀 150원은 월말에 또 청구하지 않는다
    span = {"kind": "TAX", "date_from": TODAY.isoformat(), "date_to": TODAY.isoformat()}
    page = ok(api.get("/api/prepaid/my/history", params={**span, "size": 2}))
    assert page["total"] == {"count": 4, "charged": 50000, "used": 150, "free": 0} and len(page["items"]) == 2
    second = ok(api.get("/api/prepaid/my/history", params={**span, "size": 2, "page": 2}))["items"]
    assert second[-1]["who"] == "운영사" and second[-1]["entrytype"] == "CHARGE"
    assert hq("GET", "/history", params={**span, "companyid": C}).json()["items"][-1]["who"] == "충전담당"
    listed = hq("GET", "").json()["items"]
    mine = next(i for i in listed if i["companyid"] == C)
    assert (mine["balance"], mine["status"]) == (49850, "정상") and not any(i["companyid"] == "001" for i in listed)
    setup = ok(api.get("/api/taxinvoice/setup"))["billing"]
    assert (setup["prepaid"], setup["balance"], setup["issue_fee"]) == (True, 49850, 150)


def test_permissions_and_company_isolation(api, hq):
    hq.entry(50000)
    calls = [("GET", "", {}), ("GET", "/rates", {}), ("PUT", "/rates", {"json": DEFAULTS}), ("PUT", "/rates/T01", {"json": {"prepaid": True, "issue_fee": 0}}),
             ("POST", "/entries", {"json": {"companyid": C, "kind": "TAX", "entrytype": "CHARGE", "qty": 1, "request_key": "x" * 8}}),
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
    assert other["tax"]["balance"] == 0 and not other["prepaid"]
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
            if action == "fail" and now == "REQUESTED":
                expected += paid
                live[no][1] = "FAILED"
            elif action != "fail":
                expected -= paid if now == "FAILED" else 0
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
