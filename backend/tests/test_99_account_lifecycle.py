"""계정 수명주기와 인사 데이터 (2026-12-05 수정 회귀 테스트) — 전용 회사 T06.

1) 계정 이메일(로그인 ID) 변경 → 급여 · 연차 · 결재 문서 · 결재 이력 · 즐겨찾기 · AI 사용기록이 새 이메일로 따라간다.
   새 이메일로 남은 기록(지운 계정)이 있으면 섞이지 않게 막는다.
2) 업무 기록(급여 · 연차 · 결재 문서)이 있는 계정은 삭제하지 않는다 (같은 이메일 새 계정에 옛 기록이 붙는 것 방지).
3) 인사기록부에서 퇴사일 저장 = 퇴사 처리: 확인(409) 후 즉시 비활성 · 세션 종료 · 로그인 거부(퇴직 안내),
   급여 '전월 불러오기'는 퇴사월까지 포함, 계정관리 재활성화는 퇴사일이 있으면 막힌다.
"""
import secrets
from datetime import date

import pytest

import db
import fixtures_data
import security
from helpers import T02_MASTER, Api, execute, ok, one, rows, scalar
from services.auth import User as account_module

C, CNAME = "T06", "계정수명주기"
ADMIN = "lc.admin@mosco-test.local"     # SUBMASTER, 모든 메뉴
ADMIN2 = "lc.admin2@mosco-test.local"   # SUBMASTER
HR = "lc.hr@mosco-test.local"           # 인사기록부만
EMP = "lc.emp@mosco-test.local"         # 직원 (전자결재 · 나의 급여)
APPR = "lc.appr@mosco-test.local"       # 결재선에 있는 직원
BARE = "lc.bare@mosco-test.local"       # 기록 없는 직원
NEW = "lc.emp.new@mosco-test.local"
PASSWORD = "Lifecycle#2026"
EA = "/api/eapproval"
SESS: dict[str, str] = {}


@pytest.fixture(scope="module", autouse=True)
def company(test_database):
    fixtures_data.purge([C])
    with db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT menuid FROM menucatalog01t WHERE access_scope = 'COMPANY' AND assignable AND useyn = 'Y'")
        all_menus = [r[0] for r in cursor.fetchall()]
        cursor.execute("""INSERT INTO company01t (companyid, companyname, company_status, licensed_seats, created_by)
                          VALUES (%s, %s, 'ACTIVE', 20, 'pytest')""", (C, CNAME))
        people = [(ADMIN, "관리자", "SUBMASTER", all_menus), (ADMIN2, "관리자2", "SUBMASTER", all_menus),
                  (HR, "인사담당", "USER", ["HOME", "USER_MANAGEMENT"]), (EMP, "직원", "USER", ["HOME", "EAPPROVAL", "EAPPROVAL_DRAFTS", "EAPPROVAL_MINE", "EAPPROVAL_INBOX", "EAPPROVAL_DONE", "EAPPROVAL_LEAVE", "PAYROLL_MY"]),
                  (APPR, "결재직원", "USER", ["HOME", "EAPPROVAL", "EAPPROVAL_DRAFTS", "EAPPROVAL_MINE", "EAPPROVAL_INBOX", "EAPPROVAL_DONE", "EAPPROVAL_LEAVE"]), (BARE, "새직원", "USER", ["HOME"])]
        hashed = account_module.hash_password(PASSWORD)
        for no, (email, name, authority, menus) in enumerate(people, start=1):
            SESS[email] = secrets.token_hex(16)
            cursor.execute(
                """INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode, session_id, hiredate)
                   VALUES (%s, %s, %s, %s, %s, 'Y', %s, %s, '2020-01-01')""",
                (C, email, name, hashed, authority, f"L{no}", SESS[email]),
            )
            for menuid in menus:
                cursor.execute("""INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
                                  VALUES (%s, %s, %s, 'Y', 'pytest')""", (C, email, menuid))
    yield
    fixtures_data.purge([C])


class LcApi(Api):
    def _headers(self, user, extra=None):
        if user in SESS:
            token = security.create_access_token({"user_email": user, "user_company": C, "user_companyname": CNAME, "session_id": SESS[user]})
            return {"Authorization": f"Bearer {token}", **(extra or {})}
        return super()._headers(user, extra)


@pytest.fixture(scope="module")
def lc(app):
    return LcApi(app)


def _account(email, new_email=None, useyn="Y", name="직원", **kw):
    return {"companyid": C, "original_email": email, "email": new_email or email, "username": name, "authority": "USER", "useyn": useyn, **kw}


def _info(email, **kw):
    return {"email": email, "empno": "", "team": "", "position": "", "worktype": "REGULAR", "birthdate": None, "mobile": "",
            "hiredate": "2020-01-01", "retiredate": None, **kw}


def _login(lc, email, password=PASSWORD):
    return lc.client.post("/api/login", json={"email": email, "password": password})


def _slips(lc, ym):
    return {i["useremail"]: i for i in ok(lc.get("/api/payroll/slips", ADMIN, params={"payym": ym}))["items"]}


# ── 1. 이메일 변경 ────────────────────────────────────────────────────
def test_1_email_change_carries_work_records(lc):
    # 급여 (마감) · 연차 · 휴가 승인 · 즐겨찾기 · AI 사용기록 · EMP 가 결재했던 이력
    ok(lc.put("/api/payroll/slips", ADMIN, json={"payym": "2026-10", "useremail": EMP, "paydate": "2026-10-25",
                                                  "slip": {"pay_base": 3_000_000, "bankname": "국민"}}))
    ok(lc.post("/api/payroll/close", ADMIN, json={"payym": "2026-10", "close": True}))
    ok(lc.put(f"{EA}/admin", ADMIN, json={"year": 2026, "leaves": [{"email": EMP, "granted": 15}],
                                           "forms": [{"formcode": "LEAVE", "useyn": True, "line": [ADMIN]},
                                                     {"formcode": "TRIP", "useyn": True, "line": [EMP]}]}))
    leave = ok(lc.post(f"{EA}/docs/submit", EMP, json={"formcode": "LEAVE", "content": {
        "kind": "ANNUAL", "reason": "개인", "date_from": "2026-11-02", "date_to": "2026-11-03"}}))["docno"]
    ok(lc.post(f"{EA}/docs/{leave}/approve", ADMIN, json={}))
    trip = ok(lc.post(f"{EA}/docs/submit", ADMIN, json={"formcode": "TRIP", "content": {
        "title": "출장", "destination": "부산", "purpose": "고객", "date_from": "2026-11-04"}}))["docno"]
    ok(lc.post(f"{EA}/docs/{trip}/approve", EMP, json={}))
    ok(lc.put(f"{EA}/admin", ADMIN, json={"forms": [{"formcode": "TRIP", "useyn": False, "line": []}]}))   # 결재선에서 빼야 이메일 변경 가능
    execute("INSERT INTO usermenufavorite01t (companyid, useremail, menuid) VALUES (%s, %s, 'PAYROLL_MY')", (C, EMP))
    execute("""INSERT INTO aichatusage01t (request_id, companyid, user_email, usage_day, usage_month, status, model)
               VALUES (%s, %s, %s, CURRENT_DATE, date_trunc('month', CURRENT_DATE)::date, 'complete', 'm')""", (secrets.token_hex(8), C, EMP))
    # 통제 승인요청: EMP 가 신청한 것 1건 + EMP 가 결재했던 이력 1건 (끝난 것)
    steps_done = '[{"step": 1, "approver": "%s", "status": "APPROVED"}, {"step": 2, "approver": "%s", "status": "APPROVED"}]'
    execute("""INSERT INTO approval_request01t (companyid, requestno, target, action, op, payload, status, created_by, steps)
               VALUES (%s, 'LC-REQ-1', 'OUTBOUND', 'CREATE', 'save', '{}'::jsonb, 'APPROVED', %s, %s::jsonb),
                      (%s, 'LC-REQ-2', 'OUTBOUND', 'CREATE', 'save', '{}'::jsonb, 'APPROVED', %s, %s::jsonb)""",
            (C, EMP, steps_done % (ADMIN, ADMIN2), C, ADMIN, steps_done % (ADMIN2, EMP)))
    before =(len(ok(lc.get("/api/payroll/my", EMP))["items"]), ok(lc.get(f"{EA}/leave", EMP, params={"year": 2026})))

    ok(lc.put("/api/company-users", ADMIN, json=_account(EMP, NEW.upper())))
    SESS[NEW] = SESS[EMP]
    assert ok(lc.get("/api/payroll/my", NEW))["items"][0]["pay_base"] == 3_000_000
    assert len(ok(lc.get("/api/payroll/my", NEW))["items"]) == before[0]
    after_leave = ok(lc.get(f"{EA}/leave", NEW, params={"year": 2026}))
    assert (after_leave["granted"], after_leave["used"]) == (before[1]["granted"], before[1]["used"]) == (15, 2)
    assert [i["docno"] for i in ok(lc.get(f"{EA}/my-leave", NEW, params={"year": 2026}))["items"]] == [leave]
    assert ok(lc.get(f"{EA}/docs/{leave}", NEW))   # 본인 문서로 열린다
    for table, column in (("pay_slip01t", "useremail"), ("eappr_leave01t", "useremail"), ("eappr_doc01t", "created_by"),
                          ("eappr_step01t", "approver"), ("usermenufavorite01t", "useremail"), ("aichatusage01t", "user_email")):
        assert scalar(f"SELECT COUNT(*) FROM {table} WHERE companyid = %s AND {column} = %s", (C, EMP)) == 0, table
        assert scalar(f"SELECT COUNT(*) FROM {table} WHERE companyid = %s AND {column} = %s", (C, NEW)) >= 1, table
    assert one("SELECT created_by FROM eappr_doc01t WHERE companyid = %s AND docno = %s", (C, trip))["created_by"] == ADMIN
    req = {r["requestno"]: r for r in rows("SELECT requestno, created_by, steps FROM approval_request01t WHERE companyid = %s", (C,))}
    assert req["LC-REQ-1"]["created_by"] == NEW and req["LC-REQ-2"]["created_by"] == ADMIN
    assert [s["approver"] for s in req["LC-REQ-2"]["steps"]] == [ADMIN2, NEW], "결재 이력 순서 유지 · 이메일만 바뀜"
    assert [s["approver"] for s in req["LC-REQ-1"]["steps"]] == [ADMIN, ADMIN2]
    # 급여등록 화면엔 이름 · 다음 달 불러오기는 고정값 복사
    assert _slips(lc, "2026-10")[NEW]["username"] == "직원"
    ok(lc.post("/api/payroll/generate", ADMIN, json={"payym": "2026-11", "paydate": "2026-11-25"}))
    assert _slips(lc, "2026-11")[NEW]["pay_base"] == 3_000_000 and _slips(lc, "2026-11")[NEW]["bankname"] == "국민"
    # 원래 이메일로 되돌리기 (양방향 동작)
    ok(lc.put("/api/company-users", ADMIN, json=_account(NEW, EMP)))
    assert scalar("SELECT COUNT(*) FROM pay_slip01t WHERE companyid = %s AND useremail = %s", (C, NEW)) == 0
    assert len(ok(lc.get("/api/payroll/my", EMP))["items"]) == before[0]


def test_2_email_change_blocked_by_leftover_records(lc):
    """예전에 지운 계정이 남긴 기록(같은 이메일)이 있으면 그 이메일로 바꾸지 않는다 — 기록이 섞이지 않게."""
    ghost = "lc.ghost@mosco-test.local"
    execute("""INSERT INTO pay_slip01t (companyid, payym, useremail, paydate, pay_base) VALUES (%s, '2025-01', %s, '2025-01-25', 1)""", (C, ghost))
    try:
        r = lc.put("/api/company-users", ADMIN, json=_account(EMP, ghost))
        assert r.status_code == 409 and "급여 기록이 남아 있어" in r.text
        assert one("SELECT 1 AS x FROM user01t WHERE companyid = %s AND email = %s", (C, EMP))   # 아무것도 안 바뀜
        assert scalar("SELECT COUNT(*) FROM pay_slip01t WHERE companyid = %s AND useremail = %s", (C, EMP)) >= 1
    finally:
        execute("DELETE FROM pay_slip01t WHERE companyid = %s AND useremail = %s", (C, ghost))


# ── 2. 삭제 차단 ──────────────────────────────────────────────────────
def test_3_delete_blocked_when_work_records(lc):
    r = lc.delete("/api/company-users", ADMIN, params={"companyid": C, "email": EMP})
    assert r.status_code == 409 and "업무 기록" in r.text and "급여" in r.text and "사용중지" in r.text
    assert one("SELECT 1 AS x FROM user01t WHERE companyid = %s AND email = %s", (C, EMP))
    # 연차 발생일수만 있어도 막힌다
    ok(lc.put(f"{EA}/admin", ADMIN, json={"year": 2026, "leaves": [{"email": BARE, "granted": 3}]}))
    assert lc.delete("/api/company-users", ADMIN, params={"companyid": C, "email": BARE}).status_code == 409
    ok(lc.put(f"{EA}/admin", ADMIN, json={"year": 2026, "leaves": [{"email": BARE, "granted": ""}]}))
    # 통제 승인요청만 있어도 막힌다 (보낸문서함에 신청자 이메일로 보이는 기록)
    execute("""INSERT INTO approval_request01t (companyid, requestno, target, action, op, payload, status, created_by)
               VALUES (%s, 'LC-REQ-3', 'OUTBOUND', 'CREATE', 'save', '{}'::jsonb, 'REJECTED', %s)""", (C, BARE))
    r = lc.delete("/api/company-users", ADMIN, params={"companyid": C, "email": BARE})
    assert r.status_code == 409 and "통제 승인요청 1건" in r.text
    execute("DELETE FROM approval_request01t WHERE companyid = %s AND requestno = 'LC-REQ-3'", (C,))
    # 기록 없는 계정은 지워진다 (메뉴 권한은 FK 로 같이 지워짐)
    temp = "lc.temp@mosco-test.local"
    ok(lc.post("/api/company-users", ADMIN, json={"companyid": C, "companyname": "", "email": temp, "username": "임시",
                                                  "password": PASSWORD, "authority": "USER", "useyn": "Y"}), 201)
    ok(lc.delete("/api/company-users", ADMIN, params={"companyid": C, "email": temp}))
    assert scalar("SELECT COUNT(*) FROM usermenupermission01t WHERE companyid = %s AND useremail = %s", (C, temp)) == 0


# ── 3. 퇴사 처리 ──────────────────────────────────────────────────────
def test_4_retire_requires_confirm_then_deactivates(lc):
    assert _login(lc, EMP).status_code == 200
    SESS[EMP] = one("SELECT session_id FROM user01t WHERE companyid = %s AND email = %s", (C, EMP))["session_id"]
    assert lc.get("/api/payroll/my", EMP).status_code == 200
    # 1차: 확인 요청 (아무것도 안 바뀜)
    r = lc.put("/api/users", HR, json=_info(EMP, retiredate="2026-11-15"))
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["code"] == "RETIRE_DEACTIVATE" and any("로그인 차단" in line for line in detail["items"])
    row = one("SELECT useyn, retiredate, session_id FROM user01t WHERE companyid = %s AND email = %s", (C, EMP))
    assert row["useyn"] == "Y" and row["retiredate"] is None and row["session_id"]
    # 2차: 확인 → 즉시 비활성 · 세션 종료
    item = ok(lc.put("/api/users", HR, json=_info(EMP, retiredate="2026-11-15", confirm_retire=True)))["item"]
    assert item["deactivated"] is True and item["useyn"] == "N" and item["workstatus"] == "RETIRED" and "로그인을 차단했습니다" in item["notice"]
    row = one("SELECT useyn, session_id, updated_by FROM user01t WHERE companyid = %s AND email = %s", (C, EMP))
    assert (row["useyn"], row["session_id"], row["updated_by"]) == ("N", None, HR)
    r = lc.get("/api/payroll/my", EMP)
    assert r.status_code == 401, "기존 토큰 즉시 거부"
    assert r.json()["detail"] == "퇴직 처리된 계정입니다 (퇴사일 2026-11-15). 접속이 종료되었습니다.", r.text   # 화면이 그대로 보여 줌
    # 로그인: 비밀번호가 맞을 때만 퇴직 안내, 틀리면 일반 실패 문구 (계정 존재 여부 비노출)
    r = _login(lc, EMP)
    assert r.status_code == 401 and "퇴직 처리된 계정" in r.text and "2026-11-15" in r.text and "관리자에게 문의" in r.text
    r = _login(lc, EMP, "wrong-password")
    assert r.status_code == 401 and "퇴직" not in r.text
    # 다시 저장해도(퇴사일 유지) 확인 없이 저장 — 이미 비활성
    item = ok(lc.put("/api/users", HR, json=_info(EMP, retiredate="2026-11-15", team="영업")))["item"]
    assert item["deactivated"] is False and item["team"] == "영업"


def test_5_retired_payroll_and_screens(lc):
    # 퇴사월(11월)까지 급여 대상, 12월부터 제외 · 관리자는 지난 급여 조회 가능
    execute("DELETE FROM pay_slip01t WHERE companyid = %s AND payym IN ('2026-11', '2026-12')", (C,))
    data = ok(lc.get("/api/payroll/slips", ADMIN, params={"payym": "2026-11"}))
    assert EMP in {c["email"] for c in data["candidates"]}
    ok(lc.post("/api/payroll/generate", ADMIN, json={"payym": "2026-11", "paydate": "2026-11-25"}))
    assert _slips(lc, "2026-11")[EMP]["pay_base"] == 3_000_000
    ok(lc.post("/api/payroll/generate", ADMIN, json={"payym": "2026-12", "paydate": "2026-12-25"}))
    assert EMP not in _slips(lc, "2026-12")
    assert EMP in {i["useremail"] for i in ok(lc.get("/api/payroll/ledger-period", ADMIN, params={"from_ym": "2026-10", "to_ym": "2026-11"}))["items"]}
    # 휴가설정 연차 목록에서는 빠지고, 인사기록부 목록에는 퇴사로 보인다
    assert EMP not in {u["email"] for u in ok(lc.get(f"{EA}/admin", ADMIN, params={"year": 2026}))["users"]}
    listed = {u["email"]: u for u in ok(lc.get("/api/users", HR))["items"]}
    assert (listed[EMP]["useyn"], listed[EMP]["workstatus"]) == ("N", "RETIRED")


def test_6_reactivation_path(lc):
    # 퇴사일이 있으면 계정관리에서 '사용'으로 못 바꾼다
    r = lc.put("/api/company-users", ADMIN, json=_account(EMP))
    assert r.status_code == 409 and "사용으로 바꿀 수 없습니다" in r.text and "인사기록부" in r.text
    # 퇴사일 삭제 → 비활성 유지 안내 → 계정관리에서 사용 → 로그인
    item = ok(lc.put("/api/users", HR, json=_info(EMP)))["item"]
    assert item["useyn"] == "N" and item["workstatus"] == "ACTIVE" and "아직 중지" in item["notice"]
    ok(lc.put("/api/company-users", ADMIN, json=_account(EMP)))
    assert _login(lc, EMP).status_code == 200


def test_7_retire_guards(lc):
    # 본인 · 상위 권한 · 다른 회사
    assert lc.put("/api/users", HR, json=_info(HR, retiredate="2026-12-01", confirm_retire=True)).status_code == 403
    r = lc.put("/api/users", HR, json=_info(ADMIN2, retiredate="2026-12-01", confirm_retire=True))
    assert r.status_code == 403 and "고객사 관리자" in r.text and "SUBMASTER" not in r.text   # 화면 안내에 내부 권한 코드 노출 금지
    assert lc.put("/api/users", T02_MASTER, json=_info(BARE, retiredate="2026-12-01", confirm_retire=True)).status_code == 404
    assert one("SELECT useyn FROM user01t WHERE companyid = %s AND email = %s", (C, ADMIN2))["useyn"] == "Y"
    # 고객사 관리자는 다른 관리자를 퇴사 처리할 수 있다
    ok(lc.put("/api/users", ADMIN, json=_info(ADMIN2, retiredate="2026-12-01", confirm_retire=True)))
    assert one("SELECT useyn FROM user01t WHERE companyid = %s AND email = %s", (C, ADMIN2))["useyn"] == "N"


def test_8_retire_approver_and_future_date(lc):
    ok(lc.put(f"{EA}/admin", ADMIN, json={"forms": [{"formcode": "TRIP", "useyn": True, "line": [APPR]}]}))
    # 계정관리 '사용중지' 확인창: 짧은 줄 (막히는 곳만)
    r = lc.put("/api/company-users", ADMIN, json=_account(APPR, useyn="N", name="결재직원"))
    assert r.status_code == 409 and r.json()["detail"]["short"] == ["저장 · 신청이 막힘: 전자결재(출장신청서)"], r.text
    future = date(date.today().year + 1, 1, 31).isoformat()
    r = lc.put("/api/users", HR, json=_info(APPR, retiredate=future))
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["blocking"] and any("결재선" in line for line in detail["items"]) and "미래" in detail["message"]
    ok(lc.put("/api/users", HR, json=_info(APPR, retiredate=future, confirm_retire=True)))
    assert one("SELECT useyn FROM user01t WHERE companyid = %s AND email = %s", (C, APPR))["useyn"] == "N"
    # 비활성 결재자가 든 결재선 → 신청은 기존 규칙대로 막힘 (결재선을 고치라는 안내)
    r = lc.post(f"{EA}/docs/submit", ADMIN, json={"formcode": "TRIP", "content": {"title": "t", "destination": "d", "purpose": "p", "date_from": "2026-12-07"}})
    assert r.status_code == 400 and "사용할 수 없는 계정" in r.text


def test_9_self_password_only_with_current_password(lc):
    """A3: 계정관리(/api/company-users)로 본인 비밀번호를 현재 비밀번호 확인 없이 바꾸지 못한다 → 비밀번호 변경 메뉴로."""
    r = lc.put("/api/company-users", ADMIN, json={**_account(ADMIN, name="관리자"), "authority": "SUBMASTER", "password": "NewPass#2026x"})
    assert r.status_code == 403 and "비밀번호 변경" in r.text, r.text
    assert account_module.verify_password(PASSWORD, one("SELECT password FROM user01t WHERE companyid = %s AND email = %s", (C, ADMIN))["password"])
    # 대소문자만 다른 이메일로 보내도 같은 본인
    r = lc.put("/api/company-users", ADMIN, json={**_account(ADMIN.upper(), ADMIN, name="관리자"), "authority": "SUBMASTER", "password": "NewPass#2026x"})
    assert r.status_code == 403
    # 다른 직원 비밀번호 재설정은 지금처럼 된다
    ok(lc.put("/api/company-users", ADMIN, json={**_account(BARE, name="새직원"), "password": "Reset#2026xy"}))
    assert account_module.verify_password("Reset#2026xy", one("SELECT password FROM user01t WHERE companyid = %s AND email = %s", (C, BARE))["password"])
    # 본인 이름 등 비밀번호 없는 수정은 그대로
    ok(lc.put("/api/company-users", ADMIN, json={**_account(ADMIN, name="관리자"), "authority": "SUBMASTER"}))
