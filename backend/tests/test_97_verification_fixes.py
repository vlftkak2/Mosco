"""2026-12-01 재검증에서 나온 6건 수정의 회귀 테스트 (막혀야 하는 것 + 막히면 안 되는 것).

B1 배서어음 부도 vs 배서 지급전표 삭제 · 수정: 원래 수금 어음이 결제 · 할인 · 부도 처리됐으면 '보관' 복원을 거부
A1 사업자번호 회사 간 중복 금지(숫자 비교), 발급자 등록 뒤 사업자번호 변경 금지, 다른 회사에 연결된 볼타 발급자 채택 금지
A2 (12/05 변경) 고객사 일반 사용자는 메뉴권한관리를 쓸 수 없음 — 예전에 받은 행이 있어도 꺼짐. 관리자 · 모스코 지원 직원은 어떤 메뉴든 줌
C2 거래처 '수정' 통제가 켜져 있고 이 사용자의 수정이 승인 대상이면 기초잔액 일괄반영 거부
C1 승인 실행(매출 저장)이 여신 확인과 같은 거래처 잠금을 잡음 (경쟁 창을 넓혀 재현)
B2 결재 대기 · 결재선에 걸린 계정 삭제 거부 (사용중지는 허용)

전용 회사 T97 (모듈 시작 때 만들고 끝나면 지움) + A1 은 T01 · T02 의 사업장 정보 (끝나면 원래 값으로 되돌림).
볼타 API 는 프로세스 안에서 가짜로 바꿔 끼운다 (실제 호출 없음).
"""
import secrets
import threading
import time

import pytest
from fastapi.testclient import TestClient

import db
import fixtures_data
import helpers
from helpers import (T01_MASTER, T01_NOMENU, T01_USER, T02_MASTER, execute, inbound_line, inbound_payload, lots_of, ok, one, outbound_line,
                     outbound_payload, rows, rp_payload, scalar)
from integrity import assert_consistent
from test_30_receipt_payment import RP, cash, note

C = "T97"
NAME = "테스트철강97(재검증)"
ADMIN = "t97.admin@mosco-test.local"      # SUBMASTER, 모든 메뉴
MASTER = "t97.master@mosco-test.local"    # MASTER, 메뉴권한관리만
SUB = "t97.sub@mosco-test.local"          # SUBMASTER, 메뉴권한관리만
APPROVER = "t97.ap@mosco-test.local"      # USER, 업무 메뉴 (결재자)
REQ = "t97.req@mosco-test.local"          # USER, 업무 메뉴
REQ2 = "t97.req2@mosco-test.local"        # USER, 업무 메뉴
LIM = "t97.lim@mosco-test.local"          # USER, 메뉴권한관리 + 계정관리 + 매출조회
TGT = "t97.tgt@mosco-test.local"          # USER, 급여 (LIM 에게 없는 메뉴)
WORK_MENUS = ["HOME", "INBOUND_REGISTER", "INBOUND_SEARCH", "OUTBOUND_REGISTER", "OUTBOUND_SEARCH", "OUTBOUND_RETURN",
              "RECEIPT_PAYMENT", "RECEIPT_PAYMENT_SEARCH", "DATA_CUSTOMER", "STOCK_CURRENT",
              "EAPPROVAL_INBOX"]   # 결재자 = 대기결재함 권한 (12/12 승인 통제에도 적용)
TARGETS = ["CUSTOMER", "INBOUND", "INBOUND_RETURN", "OUTBOUND", "OUTBOUND_RETURN", "RECEIPT_PAYMENT"]
PROCESS = RP + "/{}/instrument-process"


def _add_user(cursor, email, authority, menus, index):
    sid = secrets.token_hex(16)
    fixtures_data.SESSIONS[email] = sid
    helpers._COMPANY_OF[email] = C
    cursor.execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode, session_id)
                      VALUES (%s, %s, %s, 'x', %s, 'Y', %s, %s)""",
                   (C, email, email.split("@")[0][:20], authority, f"T97U{index}", sid))
    for menuid in menus:
        cursor.execute("""INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
                          VALUES (%s, %s, %s, 'Y', 'pytest')""", (C, email, menuid))


@pytest.fixture(scope="module", autouse=True)
def t97():
    fixtures_data.purge((C,))
    with db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("""INSERT INTO company01t (companyid, companyname, company_status, licensed_seats, created_by)
                          VALUES (%s, %s, 'ACTIVE', 30, 'pytest')""", (C, NAME))
        cursor.execute("""INSERT INTO codemaster01t (companyid, companyname, groupcode, groupname, code, code_name, use_yn)
                          SELECT %s, %s, groupcode, groupname, code, code_name, use_yn FROM codemaster01t WHERE companyid = 'T01'""", (C, NAME))
        cursor.execute("""INSERT INTO customer01t (companyid, companyname, customercode, customername, useyn, openingreceivable, openingpayable)
                          SELECT %s, %s, customercode, customername, useyn, openingreceivable, openingpayable
                          FROM customer01t WHERE companyid = 'T01' AND customercode IN ('C001','C002','V001','P001','X001')""", (C, NAME))
        cursor.execute("""INSERT INTO itemcode01t (companyid, companyname, itemcode, itemname, itemtypecode, itemtypecodenm, use_yn)
                          SELECT %s, %s, itemcode, itemname, itemtypecode, itemtypecodenm, use_yn FROM itemcode01t WHERE companyid = 'T01'""", (C, NAME))
        cursor.execute("SELECT menuid FROM menucatalog01t WHERE access_scope = 'COMPANY' AND assignable AND useyn = 'Y'")
        all_menus = [r[0] for r in cursor.fetchall()]
        for index, (email, authority, menus) in enumerate((
                (ADMIN, "SUBMASTER", all_menus), (MASTER, "MASTER", ["HOME", "USER_MENU_PERMISSION"]),
                (SUB, "SUBMASTER", ["HOME", "USER_MENU_PERMISSION"]), (APPROVER, "USER", WORK_MENUS),
                (REQ, "USER", WORK_MENUS), (REQ2, "USER", WORK_MENUS),
                (LIM, "USER", ["HOME", "USER_MENU_PERMISSION", "COMPANY_USER_MANAGEMENT", "OUTBOUND_SEARCH"]),
                (TGT, "USER", ["HOME", "PAYROLL"]))):
            _add_user(cursor, email, authority, menus, index)
    fixtures_data.COMPANIES[C] = NAME
    yield
    fixtures_data.purge((C,))
    fixtures_data.COMPANIES.pop(C, None)


def settings(api, policies=None, lines=None, credit_on=False, expect=200):
    policies = policies if policies is not None else [{"target": t} for t in TARGETS]   # 기본: 모두 끔
    lines = lines if lines is not None else {t: [APPROVER] for t in TARGETS}
    response = api.put("/api/control/settings", ADMIN, json={"policies": policies, "lines": lines, "credit_on": credit_on})
    assert response.status_code == expect, response.text[:500]
    return response.json()


def run_together(*calls):
    """여러 요청을 동시에 출발시킨다 (각 스레드가 자기 TestClient 를 쓴다)."""
    out = [None] * len(calls)
    barrier = threading.Barrier(len(calls))

    def worker(index, fn):
        barrier.wait()
        try:
            out[index] = fn()
        except Exception as error:   # noqa: BLE001 — 결과로 돌려 받아 단정문에서 보인다
            out[index] = error

    threads = [threading.Thread(target=worker, args=(i, fn), name=f"t97-worker-{i}") for i, fn in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    return out


def code_of(response):
    return getattr(response, "status_code", repr(response))


# ═══ B1 배서어음 부도 vs 배서 지급전표 삭제 ═══════════════════════════════════
def _receipt_with_note(api, no):
    return ok(api.put(RP, ADMIN, json=rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", [note(50000, no)])))["receiptno"]


def _endorse(api, receiptno, extra=None):
    items = [{"instrumentamt": "1", "source_receiptno": receiptno, "source_lineno": 1}] + (extra or [])
    return ok(api.put(RP, ADMIN, json=rp_payload("2026-11-15", "PAYMENT", "V001", "매입처A", items)))["receiptno"]


def _status(receiptno, lineno=1):
    return one("""SELECT instrumentstatus, processdate FROM receiptpayment02t
                  WHERE companyid = %s AND receiptno = %s AND lineno = %s""", (C, receiptno, lineno))


def _exists(receiptno):
    return bool(one("SELECT 1 FROM receiptpayment01t WHERE companyid = %s AND receiptno = %s", (C, receiptno)))


def _cleanup_pair(api, receiptno, paymentno):
    st = _status(receiptno) or {}
    if st.get("instrumentstatus") == "HELD" and st.get("processdate") is not None:   # 깨진 상태(수정 전 버그) → SQL 로 정리
        execute("DELETE FROM receiptpayment01t WHERE companyid = %s AND receiptno IN (%s, %s)", (C, receiptno, paymentno))
        return
    if st.get("instrumentstatus") == "DISHONORED":
        ok(api.post(PROCESS.format(receiptno), ADMIN, json={"action": "CANCEL", "processmemo": "", "lines": [{"lineno": 1}]}))
    if _exists(paymentno):
        ok(api.delete(f"{RP}/{paymentno}", ADMIN))
    ok(api.delete(f"{RP}/{receiptno}", ADMIN))


def test_b1_dishonor_vs_endorsed_payment_delete_race(api, app):
    """동시에 부도(원 수금전표)와 배서 지급전표 삭제: 부도가 사라지면(보관 + 처리일) 안 된다. 8회 반복."""
    outcomes = []
    for i in range(8):
        receiptno = _receipt_with_note(api, f"T97-RACE-{i}")
        paymentno = _endorse(api, receiptno)
        c1, c2 = TestClient(app, raise_server_exceptions=False), TestClient(app, raise_server_exceptions=False)
        h_admin, h_req = api._headers(ADMIN), api._headers(REQ)
        res = run_together(
            lambda: c1.post(PROCESS.format(receiptno), headers=h_admin,
                            json={"action": "DISHONOR", "processdate": "2026-11-25", "processmemo": "", "lines": [{"lineno": 1}]}),
            lambda: c2.delete(f"{RP}/{paymentno}", headers=h_req))
        codes = [code_of(r) for r in res]
        st = _status(receiptno)
        payment_left = _exists(paymentno)
        outcomes.append((codes, st["instrumentstatus"], payment_left))
        try:
            _check_race_outcome(codes, st, payment_left, paymentno, outcomes)
            assert_consistent(C, f"B1 race {i}")
        finally:
            _cleanup_pair(api, receiptno, paymentno)
    assert_consistent(C, "B1 race cleanup")


def _check_race_outcome(codes, st, payment_left, paymentno, outcomes):
    # 부도 유실 금지: 처리일이 있으면 반드시 부도 상태, 보관이면 처리일 없음
    assert not (st["instrumentstatus"] == "HELD" and st["processdate"] is not None), outcomes
    assert not (codes[0] == 200 and codes[1] == 200 and st["instrumentstatus"] != "DISHONORED"), outcomes
    if codes[1] == 200:
        # 삭제가 먼저: 어음은 보관으로 돌아오고, 뒤이은 부도는 보관 어음의 부도(200) 또는 거부(4xx)
        assert not payment_left, outcomes
        if codes[0] == 200:
            assert st["instrumentstatus"] == "DISHONORED" and st["processdate"] is not None, outcomes
        else:
            assert 400 <= codes[0] < 500 and st == {"instrumentstatus": "HELD", "processdate": None}, outcomes
    else:
        # 부도가 먼저: 삭제는 거부되고 원 어음 · 지급 행 모두 부도로 남는다
        assert codes[0] == 200 and codes[1] == 409 and payment_left, outcomes
        assert st["instrumentstatus"] == "DISHONORED" and st["processdate"] is not None, outcomes
        assert _status(paymentno)["instrumentstatus"] == "DISHONORED", outcomes


def test_b1_restore_refuses_processed_source_instrument(api):
    """경쟁 창을 그대로 만든 상태(원 수금 어음만 부도 커밋, 지급 행은 아직 배서): 삭제 · 수정 모두 거부, 상태 보존."""
    receiptno = _receipt_with_note(api, "T97-WIN-1")
    paymentno = _endorse(api, receiptno)
    execute("""UPDATE receiptpayment02t SET instrumentstatus = 'DISHONORED', processdate = '2026-11-25'
               WHERE companyid = %s AND receiptno = %s AND lineno = 1""", (C, receiptno))
    response = api.delete(f"{RP}/{paymentno}", ADMIN)
    assert response.status_code == 409 and "처리취소" in response.text and receiptno in response.text, response.text
    response = api.put(RP, ADMIN, json=rp_payload("2026-11-15", "PAYMENT", "V001", "매입처A", [cash(1)], receiptno=paymentno))
    assert response.status_code == 400 and "처리취소" in response.text, response.text
    assert _exists(paymentno)
    st = _status(receiptno)
    assert st["instrumentstatus"] == "DISHONORED" and str(st["processdate"]) == "2026-11-25"
    assert _status(paymentno)["instrumentstatus"] == "ENDORSED"   # 지급 행은 그대로 (수정이 되돌려짐)
    # 결제 · 할인도 같은 규칙 (처리일이 없어도 상태만으로 거부)
    for status in ("SETTLED", "DISCOUNTED"):
        execute("""UPDATE receiptpayment02t SET instrumentstatus = %s, processdate = NULL
                   WHERE companyid = %s AND receiptno = %s AND lineno = 1""", (status, C, receiptno))
        assert api.delete(f"{RP}/{paymentno}", ADMIN).status_code == 409, status
    # 되돌리면 삭제 가능 → 보관 복귀
    execute("""UPDATE receiptpayment02t SET instrumentstatus = 'ENDORSED', processdate = NULL
               WHERE companyid = %s AND receiptno = %s AND lineno = 1""", (C, receiptno))
    ok(api.delete(f"{RP}/{paymentno}", ADMIN))
    assert _status(receiptno)["instrumentstatus"] == "HELD"
    ok(api.delete(f"{RP}/{receiptno}", ADMIN))
    assert_consistent(C, "B1 window")


def test_b1_allowed_delete_and_edit_of_endorsing_payment(api):
    """막히면 안 되는 것: 배서 상태 그대로인 지급전표의 삭제 · 수정."""
    receiptno = _receipt_with_note(api, "T97-OK-1")
    # 삭제 → 보관 복귀
    paymentno = _endorse(api, receiptno)
    assert _status(receiptno)["instrumentstatus"] == "ENDORSED"
    ok(api.delete(f"{RP}/{paymentno}", REQ))
    assert _status(receiptno) == {"instrumentstatus": "HELD", "processdate": None}
    # 같은 어음을 유지한 채 수정(일자 · 적요 변경) → 여전히 배서, 배서 1건
    paymentno = _endorse(api, receiptno)
    items = [{"instrumentamt": "1", "source_receiptno": receiptno, "source_lineno": 1}]
    ok(api.put(RP, REQ, json=rp_payload("2026-11-16", "PAYMENT", "V001", "매입처A", items, receiptno=paymentno, description="수정")))
    assert _status(receiptno)["instrumentstatus"] == "ENDORSED"
    assert scalar("SELECT COUNT(*) FROM receiptpayment02t WHERE companyid = %s AND source_receiptno = %s", (C, receiptno)) == 1
    assert one("SELECT receiptdate, description FROM receiptpayment01t WHERE companyid = %s AND receiptno = %s",
               (C, paymentno)) == {"receiptdate": __import__("datetime").date(2026, 11, 16), "description": "수정"}
    # 어음을 빼고 현금만으로 수정 → 원 수금 어음은 보관 복귀
    ok(api.put(RP, REQ, json=rp_payload("2026-11-16", "PAYMENT", "V001", "매입처A", [cash(1000)], receiptno=paymentno)))
    assert _status(receiptno)["instrumentstatus"] == "HELD"
    ok(api.delete(f"{RP}/{paymentno}", REQ))
    ok(api.delete(f"{RP}/{receiptno}", ADMIN))
    assert_consistent(C, "B1 allowed")


# ═══ A1 사업자번호 · 볼타 발급자 ═══════════════════════════════════════════════
def _free_biznos(count):
    from services.masterdata.Workplace import valid_businessno

    used = {r["d"] for r in rows("SELECT regexp_replace(COALESCE(businessno, ''), '[^0-9]', '', 'g') AS d FROM company01t")}
    found = []
    for n in range(1009700000, 1009900000):
        s = str(n)
        if s not in used and valid_businessno(s):
            found.append(s)
            if len(found) == count:
                return found
    raise AssertionError("no free businessno")


def _hy(s):
    return f"{s[:3]}-{s[3:5]}-{s[5:]}"


def _workplace(businessno, ceoname="대표"):
    return {"ceoname": ceoname, "ownertype": "INDIV", "businessno": businessno, "ledgerstartdate": "2026-01-01"}


COMPANY_COLS = "businessno, ceoname, ownertype, ledgerstartdate, tax_issuerid, tax_issuerenv, tax_certexpires"


@pytest.fixture
def biz(monkeypatch):
    """T01 · T02 사업장 정보를 저장했다가 되돌린다. 볼타는 가짜 (네트워크 호출은 예외로 막음)."""
    from services.taxinvoice import bolta

    saved = {r["companyid"]: r for r in rows(f"SELECT companyid, {COMPANY_COLS} FROM company01t WHERE companyid IN ('T01','T02')")}

    def no_network(*args, **kwargs):
        raise AssertionError("real Bolta API must not be called")

    monkeypatch.setattr(bolta, "_request", no_network)
    monkeypatch.setenv("BOLTA_API_KEY", "test_dummy")
    x, y, z = _free_biznos(3)
    execute("""UPDATE company01t SET businessno = %s, ceoname = '갑대표', tax_issuerid = 'iss-t97-T01', tax_issuerenv = 'test'
               WHERE companyid = 'T01'""", (_hy(x),))
    execute("UPDATE company01t SET businessno = NULL, ceoname = NULL, tax_issuerid = NULL, tax_issuerenv = NULL WHERE companyid = 'T02'")
    yield x, y, z
    for companyid, r in saved.items():
        execute(f"""UPDATE company01t SET businessno = %s, ceoname = %s, ownertype = %s, ledgerstartdate = %s, tax_issuerid = %s,
                    tax_issuerenv = %s, tax_certexpires = %s WHERE companyid = %s""",
                (r["businessno"], r["ceoname"], r["ownertype"], r["ledgerstartdate"], r["tax_issuerid"], r["tax_issuerenv"],
                 r["tax_certexpires"], companyid))


def test_a1_businessno_unique_across_companies(api, biz):
    x, y, z = biz
    # 다른 회사(T01)의 사업자번호: 숫자만 · 하이픈 · 공백 섞어도 모두 거부, 저장 안 됨
    for value in (x, _hy(x), f"{x[:3]} {x[3:5]} {x[5:]}"):
        response = api.put("/api/workplace", T02_MASTER, json=_workplace(value))
        assert response.status_code == 409 and "사업자번호" in response.text, (value, response.text)
    assert one("SELECT businessno FROM company01t WHERE companyid = 'T02'")["businessno"] is None
    # 허용: 비어 있는 번호, 같은 내 번호를 다른 형식으로 다시 저장, 발급자 등록 전 번호 변경
    ok(api.put("/api/workplace", T02_MASTER, json=_workplace(y)))
    ok(api.put("/api/workplace", T02_MASTER, json=_workplace(_hy(y), ceoname="을대표")))
    ok(api.put("/api/workplace", T02_MASTER, json=_workplace(z)))
    assert one("SELECT businessno FROM company01t WHERE companyid = 'T02'")["businessno"].replace("-", "") == z
    # T01 도 T02 번호를 가져갈 수 없음
    assert api.put("/api/workplace", T01_MASTER, json=_workplace(z, "갑대표")).status_code == 409
    # 고객사 등록 · 수정(001 화면)에서 쓰는 같은 검사
    from services.masterdata.Workplace import ensure_unique_businessno

    with db.connect() as connection, connection.cursor() as cursor:
        with pytest.raises(ValueError):
            ensure_unique_businessno(cursor, _hy(x), "T02")
        with pytest.raises(ValueError):
            ensure_unique_businessno(cursor, x, None)       # 새 고객사
        ensure_unique_businessno(cursor, _hy(x), "T01")      # 자기 번호
        ensure_unique_businessno(cursor, "", "T02")          # 빈 번호
        ensure_unique_businessno(cursor, None, None)


def test_workplace_start_date_menu_permission_and_month_close(api, biz):
    """시스템 시작일은 사업장관리 한 곳에서만 바꾼다: 메뉴권한이 있으면 누구나, 월마감된 기간에 영향 없이."""
    x, _, _ = biz
    assert not scalar("SELECT COUNT(*) FROM monthclose01t WHERE companyid = 'T01'"), "T01 에 남은 월마감이 없어야 함"
    execute("UPDATE company01t SET ledgerstartdate = '2026-01-01' WHERE companyid = 'T01'")
    start = lambda: str(one("SELECT ledgerstartdate FROM company01t WHERE companyid = 'T01'")["ledgerstartdate"])
    body = lambda value, ceo="갑대표": {**_workplace(x, ceo), "ledgerstartdate": value}

    # 사업장관리 메뉴권한을 받은 일반 사용자도 바꿀 수 있다 (메뉴권한 없는 계정은 화면 자체가 403)
    ok(api.put("/api/workplace", T01_USER, json=body("2026-02-01", "을대표")))
    assert start() == "2026-02-01"
    assert api.put("/api/workplace", T01_NOMENU, json=body("2026-01-01")).status_code == 403
    assert start() == "2026-02-01"
    # 2026-03 까지 월마감 → 마감 기간에 영향을 주는 변경은 409, 다른 칸 저장은 그대로 허용
    execute("INSERT INTO monthclose01t (companyid, companyname, closemonth, closed_by) VALUES ('T01', 'T01', '2026-03-01', 'pytest')")
    try:
        response = api.put("/api/workplace", T01_MASTER, json=body("2026-04-01"))
        assert response.status_code == 409 and "월마감" in response.text, response.text
        assert start() == "2026-02-01"
        ok(api.put("/api/workplace", T01_MASTER, json=body("2026-02-01", "병대표")))
    finally:
        execute("DELETE FROM monthclose01t WHERE companyid = 'T01' AND closemonth = '2026-03-01'")
    # 거래처원장에서 바꾸는 API 는 없앴다 (조회만)
    assert api.put("/api/customer-ledger/settings", T01_MASTER, json={"ledgerstartdate": None}).status_code == 405
    assert ok(api.get("/api/customer-ledger/settings", T01_MASTER))["ledgerstartdate"] == "2026-02-01"


def test_a1_businessno_locked_after_issuer_registration(api, biz):
    x, y, _ = biz
    # T01 은 발급자 등록됨 → 번호 변경 거부 (비우기 포함), 같은 번호로 다른 칸 수정은 허용
    response = api.put("/api/workplace", T01_MASTER, json=_workplace(y, "갑대표"))
    assert response.status_code == 409 and "발급자" in response.text, response.text
    assert one("SELECT businessno FROM company01t WHERE companyid = 'T01'")["businessno"] == _hy(x)
    ok(api.put("/api/workplace", T01_MASTER, json=_workplace(x, "갑대표변경")))   # 하이픈 없이 같은 번호
    assert one("SELECT ceoname FROM company01t WHERE companyid = 'T01'")["ceoname"] == "갑대표변경"


def test_a1_cert_url_does_not_adopt_other_company_issuer(api, biz, monkeypatch):
    from services.taxinvoice import bolta

    x, _, _ = biz
    # 예전부터 두 회사가 같은 번호를 쓰던 경우(지금은 화면으로 못 만듦 → SQL 로 재현)
    execute("UPDATE company01t SET businessno = %s, ceoname = '을대표' WHERE companyid = 'T02'", (x,))
    calls = []

    def register(*args, **kwargs):
        calls.append(("register", args))
        raise bolta.BoltaError(409, "DUPLICATE", "already registered")

    monkeypatch.setattr(bolta, "register_issuer", register)
    monkeypatch.setattr(bolta, "list_issuers", lambda: [{"issuerId": "iss-t97-T01", "identificationNumber": x, "taxRegistrationId": None}])
    monkeypatch.setattr(bolta, "certificate_url", lambda issuer_id: calls.append(("cert_url", issuer_id)) or "https://example.invalid/cert")
    response = api.post("/api/taxinvoice/cert/url", T02_MASTER)
    assert response.status_code == 400 and "다른 회사" in response.text, response.text
    assert one("SELECT tax_issuerid FROM company01t WHERE companyid = 'T02'")["tax_issuerid"] is None
    assert not [c for c in calls if c[0] == "cert_url"], calls
    # 허용: 같은 번호의 발급자가 어느 회사에도 연결돼 있지 않으면 (등록 응답 유실 등) 그대로 채택
    monkeypatch.setattr(bolta, "list_issuers", lambda: [{"issuerId": "iss-t97-free", "identificationNumber": x, "taxRegistrationId": None}])
    assert ok(api.post("/api/taxinvoice/cert/url", T02_MASTER))["url"] == "https://example.invalid/cert"
    assert one("SELECT tax_issuerid FROM company01t WHERE companyid = 'T02'")["tax_issuerid"] == "iss-t97-free"


def test_a1_cert_url_new_registration_still_works(api, biz, monkeypatch):
    from services.taxinvoice import bolta

    _, y, _ = biz
    ok(api.put("/api/workplace", T02_MASTER, json=_workplace(y, "을대표")))
    monkeypatch.setattr(bolta, "register_issuer", lambda *a, **k: {"issuerId": "iss-t97-new"})
    monkeypatch.setattr(bolta, "certificate_url", lambda issuer_id: f"https://example.invalid/{issuer_id}")
    assert ok(api.post("/api/taxinvoice/cert/url", T02_MASTER))["url"].endswith("iss-t97-new")
    assert one("SELECT tax_issuerid FROM company01t WHERE companyid = 'T02'")["tax_issuerid"] == "iss-t97-new"


# ═══ A2 메뉴 부여: 고객사는 관리자만 ═══════════════════════════════════════════
def _menus(email):
    return {r["menuid"] for r in rows("""SELECT menuid FROM usermenupermission01t
                                         WHERE companyid = %s AND useremail = %s AND useyn = 'Y'""", (C, email))}


def _grant(api, actor, target, menus):
    return api.put("/api/user-menu/permissions", actor, json={"companyid": C, "useremail": target, "menuids": menus})


def test_a2_plain_user_cannot_use_menu_permission(api):
    # LIM 은 일반 사용자인데 예전에 받은 메뉴권한관리 · 계정관리 행이 남아 있다 → 권한(일반 사용자)이 우선해 꺼짐
    before = _menus(TGT)
    assert _grant(api, LIM, TGT, ["HOME", "OUTBOUND_SEARCH"]).status_code == 403
    assert api.get("/api/company-users", LIM, params={"companyid": C}).status_code == 403
    assert _menus(TGT) == before


@pytest.mark.parametrize("actor", [MASTER, SUB], ids=["MASTER", "SUBMASTER"])
def test_a2_company_admin_grants_freely(api, actor):
    # 관리자 본인에게는 메뉴권한관리뿐이어도 어떤 회사 메뉴든 줄 수 있다
    ok(_grant(api, actor, TGT, ["HOME", "PAYROLL", "TAX_INVOICE", "CONTROL_MANAGEMENT"]))
    assert {"TAX_INVOICE", "CONTROL_MANAGEMENT"} <= _menus(TGT)
    ok(_grant(api, actor, TGT, ["HOME", "PAYROLL"]))


def test_a2_platform_support_staff_grants_freely():
    """모스코(001) 직원이 고객사 계정 메뉴를 관리할 때는 제한 없음 (001 데이터는 건드리지 않도록 서비스 직접 호출)."""
    from services.auth import UserMenu as user_menu

    actor = {"companyid": "001", "authority": "USER", "email": "support@mosco.local",
             "menuids": frozenset({"HOME", "USER_MENU_PERMISSION"})}
    data = user_menu.UserMenuPermissionInput(companyid=C, useremail=TGT, menuids=["HOME", "PAYROLL", "TAX_INVOICE"])
    user_menu.save_user_menu_permissions(data, actor["email"], True, actor=actor)
    assert "TAX_INVOICE" in _menus(TGT)
    data = user_menu.UserMenuPermissionInput(companyid=C, useremail=TGT, menuids=["HOME", "PAYROLL"])
    user_menu.save_user_menu_permissions(data, actor["email"], True, actor=actor)
    assert _menus(TGT) == {"HOME", "PAYROLL"}


# ═══ C2 기초잔액 일괄반영 × 거래처 수정 통제 ═══════════════════════════════════
def _opening(code="C001"):
    return one("SELECT openingreceivable FROM customer01t WHERE companyid = %s AND customercode = %s", (C, code))["openingreceivable"]


def _apply_opening(api, user, amount, dry_run=False, code="C001"):
    return api.post("/api/opening-balances", user, json={
        "rows": [{"customercode": code, "openingreceivable": str(amount), "openingpayable": "0"}], "dry_run": dry_run})


def test_c2_opening_balance_bulk_blocked_when_customer_update_controlled(api):
    settings(api, policies=[{"target": t, "on_update": t == "CUSTOMER"} for t in TARGETS])
    try:
        before = _opening()
        response = _apply_opening(api, REQ, 7777777)
        assert response.status_code == 409 and "승인통제" in response.text, response.text
        assert _opening() == before
        # 미리보기(dry_run)는 그대로 된다
        ok(_apply_opening(api, REQ, 7777777, dry_run=True))
        assert _opening() == before
        # 결재선이 본인뿐인 결재자는 승인 없이 저장되는 사람 → 일괄반영 허용 (intercept 와 같은 판단)
        ok(_apply_opening(api, APPROVER, 1234))
        assert _opening() == 1234
        # 결재선에 사용중지 결재자가 있으면 건너뛰지 않고 막는다 (2026-12-03 결정 · 전자결재와 같은 규칙) → 일괄반영도 막힘
        execute("UPDATE user01t SET useyn = 'N' WHERE companyid = %s AND email = %s", (C, APPROVER))
        try:
            response = _apply_opening(api, REQ, 4321)
            assert response.status_code == 409 and "사용할 수 없는 계정" in response.text, response.text
            assert _opening() == 1234
        finally:
            execute("UPDATE user01t SET useyn = 'Y' WHERE companyid = %s AND email = %s", (C, APPROVER))
    finally:
        execute("UPDATE customer01t SET openingreceivable = 0 WHERE companyid = %s AND customercode = 'C001'", (C,))
        settings(api)


def test_c2_opening_balance_pending_checks_only_changed_customers(api):
    """2026-12-06: 승인 대기 검사는 금액이 실제로 바뀌는 거래처만 (양식 파일엔 모든 거래처가 들어 있음).
    금액을 고치지 않은 거래처에 대기 요청이 있어도 반영되고, 고친 거래처에 대기 요청이 있으면 막는다 (요청번호를 알려 줌)."""
    amounts = lambda code: one("SELECT openingreceivable AS r, openingpayable AS p FROM customer01t WHERE companyid = %s AND customercode = %s", (C, code))  # noqa: E731
    c002 = one("SELECT customername FROM customer01t WHERE companyid = %s AND customercode = 'C002'", (C,))["customername"]
    original = {code: amounts(code) for code in ("C001", "C002")}   # 끝나면 원래 값으로 (뒤 테스트가 C002 잔액을 씀)
    settings(api, policies=[{"target": t, "on_update": t == "CUSTOMER"} for t in TARGETS])
    body = {"companyid": "", "companyname": "", "customercode": "C002", "customername": c002, "tradetype": "매출처",
            "ownertype": "CORP", "useryn": "Y", "ceoname": "대기중"}
    requestno = ok(api.post("/api/update", REQ, json=body))["requestno"]
    settings(api)   # 통제를 꺼도 대기 요청은 남아 있다
    try:
        before = amounts("C002")
        same = {"customercode": "C002", "openingreceivable": str(before["r"]), "openingpayable": str(before["p"])}
        rows_ = lambda amount, c002_row: {"rows": [{"customercode": "C001", "openingreceivable": str(amount), "openingpayable": "0"}, c002_row]}  # noqa: E731
        # ① C002 는 그대로(대기 요청 있음) · C001 만 바뀜 → 반영됨
        preview = ok(api.post("/api/opening-balances", REQ, json={**rows_(2468, same), "dry_run": True}))
        assert preview["changed_count"] == 1 and preview["pending_count"] == 0, preview
        ok(api.post("/api/opening-balances", REQ, json={**rows_(2468, same), "dry_run": False}))
        assert _opening("C001") == 2468 and amounts("C002") == before
        # ② C002 금액도 고침 → 미리보기에 대기 표시, 반영은 409 (C001 도 바뀌지 않음 = 전부 취소)
        changed = {**same, "openingreceivable": str(before["r"] + 1000)}
        preview = ok(api.post("/api/opening-balances", REQ, json={**rows_(1357, changed), "dry_run": True}))
        assert preview["pending_count"] == 1 and preview["pending"][0]["requestno"] == requestno, preview
        assert preview["changed"][0]["customercode"] == "C002" and preview["changed"][0]["pending_requestno"] == requestno, preview
        response = api.post("/api/opening-balances", REQ, json={**rows_(1357, changed), "dry_run": False})
        assert response.status_code == 409 and requestno in response.json()["detail"] and "C002" in response.json()["detail"], response.text
        assert _opening("C001") == 2468 and amounts("C002") == before
        # ③ 요청이 처리(취소)되면 반영됨
        ok(api.post(f"/api/control/requests/{requestno}/cancel", REQ))
        ok(api.post("/api/opening-balances", REQ, json={**rows_(1357, changed), "dry_run": False}))
        assert _opening("C001") == 1357 and amounts("C002")["r"] == before["r"] + 1000
    finally:
        execute("UPDATE approval_request01t SET status = 'CANCELED' WHERE companyid = %s AND requestno = %s AND status = 'PENDING'", (C, requestno))
        for code, value in original.items():
            execute("UPDATE customer01t SET openingreceivable = %s, openingpayable = %s WHERE companyid = %s AND customercode = %s", (value["r"], value["p"], C, code))
        settings(api)


def test_c2_opening_balance_bulk_allowed_when_control_off(api):
    settings(api)   # 모두 끔
    # 다른 대상(매출)의 통제만 켜져 있어도 거래처 일괄반영은 허용
    settings(api, policies=[{"target": t, "on_create": t == "OUTBOUND", "on_update": t == "OUTBOUND"} for t in TARGETS])
    try:
        ok(_apply_opening(api, REQ, 5555))
        assert _opening() == 5555
    finally:
        execute("UPDATE customer01t SET openingreceivable = 0 WHERE companyid = %s AND customercode = 'C001'", (C,))
        settings(api)


# ═══ C1 승인 실행 × 여신 확인 ═══════════════════════════════════════════════════
def _stock(api, qty="30", weight="3000"):
    receiptno = ok(api.put("/api/inbound-register/receipts", ADMIN, json=inbound_payload(
        "2026-11-02", lines=[inbound_line(qty=qty, weight=weight, unitprice="500")])))["receiptno"]
    return receiptno, lots_of(C, receiptno)[0]


def _receivable(code="C002"):
    from services.receiptpayment import CustomerLedger as ledger

    with db.connect() as connection, connection.cursor() as cursor:
        return ledger.receivable_balance(cursor, C, code)


def _force_reject_all(api):
    for r in rows("SELECT requestno FROM approval_request01t WHERE companyid = %s AND status = 'PENDING'", (C,)):
        ok(api.post(f"/api/control/requests/{r['requestno']}/force-reject", ADMIN, json={"reason": "정리"}))


@pytest.mark.parametrize("round_", [1, 2])
def test_c1_credit_check_vs_concurrent_approval(api, app, monkeypatch, round_):
    """한도 100만(기초미수 10만): 95만 매출 요청이 대기 → 다른 직원의 50만 매출(여신 확인 중)과 그 요청의 승인이 겹침.
    예전에는 확인이 대기 합계를 읽은 뒤 승인이 커밋돼 같은 금액이 양쪽에서 빠져 한도 초과 매출이 승인 없이 저장됐다."""
    from services.receiptpayment import CustomerLedger as ledger

    settings(api, credit_on=True)
    execute("UPDATE customer01t SET creditlimit = 1000000 WHERE companyid = %s AND customercode = 'C002'", (C,))
    inbound_a, lot_a = _stock(api)
    inbound_b, lot_b = _stock(api)
    created = []
    try:
        body = ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload(
            "2026-11-12", [outbound_line(lot_a, 10, 950, unitprice="1000")], customcode="C002")))
        assert body.get("pending_approval") is True, body
        requestno = body["requestno"]

        original = ledger.receivable_balance

        def slow(cursor, companyid, code, exclude_docno=None, **kw):
            value = original(cursor, companyid, code, exclude_docno, **kw)
            if threading.current_thread() is not threading.main_thread():   # 요청 처리 스레드에서만
                time.sleep(1.2)   # 경쟁 창을 넓힌다 (확인이 잔액을 읽은 뒤 대기 합계를 읽기 전)
            return value

        monkeypatch.setattr(ledger, "receivable_balance", slow)
        c1, c2 = TestClient(app, raise_server_exceptions=False), TestClient(app, raise_server_exceptions=False)
        h_req2, h_ap = api._headers(REQ2), api._headers(APPROVER)

        def new_sale():
            return c1.post("/api/outbound-register/receipts", headers=h_req2, json=outbound_payload(
                "2026-11-12", [outbound_line(lot_b, 5, 500, unitprice="1000")], customcode="C002"))

        def approve():
            time.sleep(0.4)
            return c2.post(f"/api/control/requests/{requestno}/approve", headers=h_ap)

        sale, approval = run_together(new_sale, approve)
        monkeypatch.setattr(ledger, "receivable_balance", original)
        assert code_of(sale) == 200 and code_of(approval) == 200, (code_of(sale), getattr(sale, "text", ""), getattr(approval, "text", ""))
        approved = one("SELECT status, result_no FROM approval_request01t WHERE companyid = %s AND requestno = %s", (C, requestno))
        assert approved["status"] == "APPROVED" and approved["result_no"], approved   # 승인 자체는 정상 동작
        created.append(approved["result_no"])
        sale_body = sale.json()
        balance = _receivable()
        # 한도를 넘는 매출이 승인 없이 저장되면 안 된다: 새 매출은 요청(대기)이 되어야 한다
        assert sale_body.get("pending_approval") is True, (sale_body, balance)
        assert balance == 1050000, balance   # 기초 10만 + 승인된 95만 (새 50만은 대기)
        assert_consistent(C, f"C1 round {round_}")
    finally:
        _force_reject_all(api)
        for no in created + [r["receiptno"] for r in rows("SELECT receiptno FROM outbound01t WHERE companyid = %s", (C,))]:
            if one("SELECT 1 FROM outbound01t WHERE companyid = %s AND receiptno = %s", (C, no)):
                ok(api.delete(f"/api/outbound-register/receipts/{no}", ADMIN))
        for no in (inbound_a, inbound_b):
            ok(api.delete(f"/api/inbound-register/receipts/{no}", ADMIN))
        execute("UPDATE customer01t SET creditlimit = NULL WHERE companyid = %s", (C,))
        settings(api)
    assert_consistent(C, "C1 cleanup")


def test_c1_plain_outbound_approval_still_works(api):
    """막히면 안 되는 것: 여신 통제 + 매출 등록 통제에서 요청 → 승인 → 매출 저장."""
    settings(api, policies=[{"target": t, "on_create": t == "OUTBOUND"} for t in TARGETS], credit_on=True)
    execute("UPDATE customer01t SET creditlimit = 99000000 WHERE companyid = %s AND customercode = 'C001'", (C,))
    inbound, lot = _stock(api)
    try:
        body = ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-12", [outbound_line(lot, 2, 200)])))
        assert body.get("pending_approval") is True, body
        result = ok(api.post(f"/api/control/requests/{body['requestno']}/approve", APPROVER))
        assert result["status"] == "APPROVED" and result["result_no"], result
        assert one("SELECT customcode FROM outbound01t WHERE companyid = %s AND receiptno = %s", (C, result["result_no"]))["customcode"] == "C001"
        ok(api.delete(f"/api/outbound-register/receipts/{result['result_no']}", ADMIN))
    finally:
        _force_reject_all(api)
        ok(api.delete(f"/api/inbound-register/receipts/{inbound}", ADMIN))
        execute("UPDATE customer01t SET creditlimit = NULL WHERE companyid = %s", (C,))
        settings(api)
    assert_consistent(C, "C1 plain")


# ═══ B2 결재자 계정 삭제 ═════════════════════════════════════════════════════════
@pytest.fixture
def victim(api):
    email = "t97.del@mosco-test.local"
    with db.connect() as connection, connection.cursor() as cursor:
        _add_user(cursor, email, "USER", ["HOME"], 90)
    yield email
    execute("DELETE FROM eappr_step01t WHERE companyid = %s AND docno LIKE 'T97-%%'", (C,))
    execute("DELETE FROM eappr_doc01t WHERE companyid = %s AND docno LIKE 'T97-%%'", (C,))
    execute("DELETE FROM eappr_line01t WHERE companyid = %s AND formcode = 'T97FORM'", (C,))
    execute("DELETE FROM eappr_form01t WHERE companyid = %s AND formcode = 'T97FORM'", (C,))
    execute("DELETE FROM control_line01t WHERE companyid = %s AND approver = %s", (C, email))
    execute("DELETE FROM approval_request01t WHERE companyid = %s AND requestno LIKE 'T97-REQ-%%'", (C,))
    execute("DELETE FROM usermenupermission01t WHERE companyid = %s AND useremail = %s", (C, email))
    execute("DELETE FROM user01t WHERE companyid = %s AND email = %s", (C, email))
    execute("DELETE FROM user01t WHERE companyid = %s AND email LIKE 't97.renamed%%'", (C,))   # 이메일 변경 테스트가 중간에 실패한 경우


def _delete_user(api, email):
    return api.delete("/api/company-users", ADMIN, params={"companyid": C, "email": email})


def _user_exists(email):
    return bool(one("SELECT 1 FROM user01t WHERE companyid = %s AND email = %s", (C, email)))


def _eappr_doc(docno, approver, step_status="WAIT", doc_status="PENDING"):
    execute("""INSERT INTO eappr_form01t (companyid, companyname, formcode, formname, useyn, created_by)
               VALUES (%s, %s, 'T97FORM', '테스트양식', 'Y', 'pytest') ON CONFLICT DO NOTHING""", (C, NAME))
    execute("""INSERT INTO eappr_doc01t (companyid, companyname, docno, formcode, title, status, content, current_step, created_by)
               VALUES (%s, %s, %s, 'T97FORM', '테스트', %s, '{}'::jsonb, 1, %s)""", (C, NAME, docno, doc_status, REQ))
    execute("""INSERT INTO eappr_step01t (companyid, companyname, docno, step, approver, status, created_by)
               VALUES (%s, %s, %s, 1, %s, %s, 'pytest')""", (C, NAME, docno, approver, step_status))


def test_b2_delete_blocked_for_pending_eapproval_approver(api, victim):
    _eappr_doc("T97-D1", victim)
    response = _delete_user(api, victim)
    assert response.status_code == 409 and "전자결재" in response.text, response.text
    assert _user_exists(victim)
    assert one("SELECT status FROM eappr_doc01t WHERE companyid = %s AND docno = 'T97-D1'", (C,))["status"] == "PENDING"


def test_b2_delete_blocked_for_eapproval_line_and_control_line(api, victim):
    execute("""INSERT INTO eappr_line01t (companyid, companyname, formcode, step, approver, created_by)
               VALUES (%s, %s, 'T97FORM', 1, %s, 'pytest')""", (C, NAME, victim))
    response = _delete_user(api, victim)
    assert response.status_code == 409 and "결재선" in response.text, response.text
    execute("DELETE FROM eappr_line01t WHERE companyid = %s AND formcode = 'T97FORM'", (C,))
    execute("""INSERT INTO control_line01t (companyid, companyname, target, step, approver, created_by)
               VALUES (%s, %s, 'INBOUND', 9, %s, 'pytest')""", (C, NAME, victim))
    response = _delete_user(api, victim)
    assert response.status_code == 409 and "승인 통제 결재선" in response.text, response.text
    # 결재선에 있어도 사용중지(퇴사 처리)는 허용
    ok(api.put("/api/company-users", ADMIN, json={"companyid": C, "original_email": victim, "email": victim,
                                                  "username": "퇴사자", "authority": "USER", "useyn": "N", "password": "",
                                                  # 결재자 사용중지 경고(영향 안내)를 확인하고 진행한 경우
                                                  "confirm_approver_deactivate": True}))
    assert one("SELECT useyn FROM user01t WHERE companyid = %s AND email = %s", (C, victim))["useyn"] == "N"
    assert _user_exists(victim)


def test_b2_delete_blocked_for_pending_control_request_approver(api, victim):
    import json

    steps = [{"step": 1, "approver": victim.upper(), "status": "WAIT", "acted_at": None, "acted_by": None, "comment": None}]
    execute("""INSERT INTO approval_request01t (companyid, companyname, requestno, target, action, op, summary, payload, reservations,
                                                status, current_step, steps, created_by)
               VALUES (%s, %s, 'T97-REQ-1', 'INBOUND', 'DELETE', 'delete', 'x', '{}'::jsonb, '[]'::jsonb, 'PENDING', 1, %s::jsonb, %s)""",
            (C, NAME, json.dumps(steps), REQ))
    response = _delete_user(api, victim)
    assert response.status_code == 409 and "통제 요청" in response.text, response.text
    # 이미 처리된 요청(승인 완료)의 결재자였던 것은 막지 않는다
    execute("UPDATE approval_request01t SET status = 'APPROVED' WHERE companyid = %s AND requestno = 'T97-REQ-1'", (C,))
    ok(_delete_user(api, victim))
    assert not _user_exists(victim)


def test_b2_delete_allowed_for_user_not_in_any_line(api, victim):
    # 끝난 문서(완료)의 결재 단계 이력만 있는 계정 · 아무 결재선에도 없는 계정은 삭제 가능
    _eappr_doc("T97-D2", victim, step_status="APPROVED", doc_status="APPROVED")
    ok(_delete_user(api, victim))
    assert not _user_exists(victim)


# ── B2-2: 결재자 계정의 이메일(로그인 ID) 변경 ────────────────────────────────────
def _rename(api, email, new_email, useyn="Y"):
    return api.put("/api/company-users", ADMIN, json={"companyid": C, "original_email": email, "email": new_email,
                                                      "username": "이름변경", "authority": "USER", "useyn": useyn, "password": "",
                                                      "confirm_approver_deactivate": True})


def test_b2_email_change_blocked_for_approver(api, victim):
    execute("""INSERT INTO control_line01t (companyid, companyname, target, step, approver, created_by)
               VALUES (%s, %s, 'INBOUND', 9, %s, 'pytest')""", (C, NAME, victim))
    new_email = "t97.renamed@mosco-test.local"
    response = _rename(api, victim, new_email)
    assert response.status_code == 409 and "이메일을 바꿀 수 없습니다" in response.text, response.text
    assert _user_exists(victim) and not _user_exists(new_email)
    # 같은 이메일로 이름 · 사용여부만 바꾸는 것은 허용 (결재선 그대로)
    ok(_rename(api, victim, victim))
    ok(_rename(api, victim, victim.upper(), useyn="N"))   # 대소문자만 다른 같은 이메일 = 바뀐 것 아님
    assert one("SELECT COUNT(*) AS n FROM control_line01t WHERE companyid = %s AND approver = %s", (C, victim))["n"] == 1


def test_b2_email_change_blocked_for_pending_eapproval_and_allowed_otherwise(api, victim):
    _eappr_doc("T97-D3", victim)
    new_email = "t97.renamed2@mosco-test.local"
    response = _rename(api, victim, new_email)
    assert response.status_code == 409 and "전자결재" in response.text, response.text
    # 문서가 끝나면 (결재 이력만 남음) 이메일 변경 가능
    execute("UPDATE eappr_doc01t SET status = 'APPROVED' WHERE companyid = %s AND docno = 'T97-D3'", (C,))
    execute("UPDATE eappr_step01t SET status = 'APPROVED' WHERE companyid = %s AND docno = 'T97-D3'", (C,))
    ok(_rename(api, victim, new_email))
    assert _user_exists(new_email) and not _user_exists(victim)
    ok(_rename(api, new_email, victim))   # 원래대로 (픽스처 정리용)
