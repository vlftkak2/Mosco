"""전자결재 전체 시나리오 (T05 전용 회사): 결재 카테고리의 모든 메뉴 — 문서작성 · 임시저장함 · 보낸문서함 · 결재함 ·
양식관리 · 결재설정(결재 · 통제 탭의 전자결재 양식, 진행 문서) — 추가 · 수정 · 삭제 · 권한 · 결재 흐름.
(승인 통제 쪽은 test_71 · test_72)

역할
  ADMIN : SUBMASTER, 모든 메뉴
  W1 W2 : USER, 전자결재(EAPPROVAL)만 — 작성자
  A1 A2 : USER, 전자결재만 — 결재자
  FM    : USER, 양식·결재선(EAPPROVAL_FORM)만 — 전자결재 권한 없음
  NOE   : USER, HOME 만 — 전자결재 권한 없음
"""
import secrets

import pytest

import db
import fixtures_data
import helpers
import security
from helpers import T02_MASTER, execute, ok, one, rows, scalar

C = "T05"
NAME = "테스트철강5(전자결재)"
ADMIN = "t05.admin@mosco-test.local"
W1 = "t05.w1@mosco-test.local"
W2 = "t05.w2@mosco-test.local"
A1 = "t05.a1@mosco-test.local"
A2 = "t05.a2@mosco-test.local"
FM = "t05.fm@mosco-test.local"
NOE = "t05.noe@mosco-test.local"
MON, TUE, WED, SAT, SUN = "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-05", "2026-12-06"
BASE = "/api/eapproval"


@pytest.fixture(scope="module", autouse=True)
def t05():
    fixtures_data.purge((C,))
    with db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("""INSERT INTO company01t (companyid, companyname, company_status, licensed_seats, created_by)
                          VALUES (%s, %s, 'ACTIVE', 20, 'pytest')""", (C, NAME))
        cursor.execute("SELECT menuid FROM menucatalog01t WHERE access_scope = 'COMPANY' AND assignable AND useyn = 'Y'")
        all_menus = [r[0] for r in cursor.fetchall()]
        # 결재 문서 화면 권한 전부 (0028 부터 화면마다) · 결재 관리 화면 권한 전부
        docs = ["HOME", "EAPPROVAL", "EAPPROVAL_DRAFTS", "EAPPROVAL_MINE", "EAPPROVAL_INBOX", "EAPPROVAL_DONE", "EAPPROVAL_LEAVE"]
        users = ((ADMIN, "SUBMASTER", all_menus), (W1, "USER", docs), (W2, "USER", docs), (A1, "USER", docs), (A2, "USER", docs),
                 (FM, "USER", ["HOME", "EAPPROVAL_FORM", "EAPPROVAL_FORM_MANAGE", "EAPPROVAL_LEAVE_SETTING"]), (NOE, "USER", ["HOME"]))
        for index, (email, authority, menus) in enumerate(users):
            sid = fixtures_data.SESSIONS.get(email) or secrets.token_hex(16)   # 다시 만들 때도 같은 접속 번호 (세션 전체 api 가 토큰을 기억함)
            fixtures_data.SESSIONS[email] = sid
            helpers._COMPANY_OF[email] = C
            cursor.execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode, session_id)
                              VALUES (%s, %s, %s, 'x', %s, 'Y', %s, %s)""",
                           (C, email, email.split("@")[0], authority, f"T5U{index}", sid))
            for menuid in menus:
                cursor.execute("""INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
                                  VALUES (%s, %s, %s, 'Y', 'pytest')""", (C, email, menuid))
    fixtures_data.COMPANIES[C] = NAME
    yield
    fixtures_data.purge((C,))
    fixtures_data.COMPANIES.pop(C, None)


# ── 도우미 ─────────────────────────────────────────────────────────────
def lines(api, user=ADMIN, expect=200, **forms):
    """forms: REPORT=[A1, A2] (사용 켬) · TRIP=None (끔 · 결재선 비움)"""
    body = [{"formcode": code, "useyn": line is not None, "line": line or []} for code, line in forms.items()]
    response = api.put(f"{BASE}/admin", user, json={"forms": body})
    assert response.status_code == expect, response.text[:400]
    return response.json()


def report(title="주간 보고", **kw):
    return {"title": title, "report_type": "WEEKLY", "done": "실적", "plan": "계획", "date_from": MON, "date_to": TUE, **kw}


def submit(api, user, formcode="REPORT", content=None, docno=None, expect=200):
    response = api.post(f"{BASE}/docs/submit", user, json={"formcode": formcode, "content": content or report(), "docno": docno})
    assert response.status_code == expect, response.text[:400]
    return response.json()


def doc(docno):
    return one("SELECT * FROM eappr_doc01t WHERE companyid = %s AND docno = %s", (C, docno))


def steps(docno):
    return [(r["step"], r["approver"], r["status"]) for r in rows(
        "SELECT step, approver, status FROM eappr_step01t WHERE companyid = %s AND docno = %s ORDER BY step", (C, docno))]


def act(api, user, docno, kind, comment="", expect=200):
    response = api.post(f"{BASE}/docs/{docno}/{kind}", user, json={"comment": comment} if kind != "withdraw" else None)
    assert response.status_code == expect, (user, kind, response.status_code, response.text[:300])
    return response.json() if response.status_code == 200 else response.json()


def box(api, user, name, **params):
    return [d["docno"] for d in ok(api.get(f"{BASE}/docs", user, params={"box": name, **params}))["items"]]


def set_menu(email, menuid, on):
    execute("UPDATE usermenupermission01t SET useyn = %s WHERE companyid = %s AND useremail = %s AND menuid = %s",
            ("Y" if on else "N", C, email, menuid))
    security.invalidate_user_access_cache(C, email)


def set_active(email, on):
    execute("UPDATE user01t SET useyn = %s WHERE companyid = %s AND email = %s", ("Y" if on else "N", C, email))
    security.invalidate_user_access_cache(C, email)


# ── 1) 권한 · 결재설정(전자결재 양식) 저장 검증 ───────────────────────
def test_01_permissions_and_line_settings(api):
    # 설정 화면: 양식·결재선 권한만 (전자결재만 있는 직원 · 권한 없는 직원 X)
    for user in (W1, A1, NOE):
        assert api.get(f"{BASE}/admin", user).status_code == 403, user
        lines(api, user=user, expect=403, REPORT=[A1])
    assert api.get(f"{BASE}/admin", FM).status_code == 200
    # 문서 작성 · 목록: 전자결재 권한만 (양식 관리자 FM · NOE X)
    for user in (FM, NOE):
        assert api.get(f"{BASE}/forms", user).status_code == 403, user
        assert api.get(f"{BASE}/docs", user, params={"box": "mine"}).status_code == 403, user
        assert api.post(f"{BASE}/docs/draft", user, json={"formcode": "REPORT", "content": report()}).status_code == 403, user
    # 결재선 검증: 같은 사람 두 번 · 다른 회사 · 사용중지 · 사용 켬 + 결재선 없음
    lines(api, expect=400, REPORT=[A1, A1])
    lines(api, expect=400, REPORT=[T02_MASTER])
    set_active(A2, False)
    try:
        lines(api, expect=400, REPORT=[A1, A2])
    finally:
        set_active(A2, True)
    lines(api, expect=400, REPORT=[])
    # 없는 양식 코드는 무시
    data = lines(api, REPORT=[A1, A2], NOPE=[A1])
    assert next(f for f in data["forms"] if f["formcode"] == "REPORT")["line"] == [A1, A2]
    assert not rows("SELECT 1 FROM eappr_line01t WHERE companyid = %s AND formcode = 'NOPE'", (C,))
    # 쓰는 사람에게는 사용 중인 양식과 결재선이 보인다
    forms = {f["formcode"]: f for f in ok(api.get(f"{BASE}/forms", W1))["forms"]}
    assert "REPORT" in forms and [s["approver"] for s in forms["REPORT"]["line"]] == [A1, A2]
    # 기본 양식은 처음에 '사용 안 함' (결재선을 정하고 켠다) → 작성 목록에 없고 신청하면 '사용하지 않는 양식'
    assert "TRIP" not in forms and "LEAVE" not in forms
    assert one("SELECT useyn FROM eappr_form01t WHERE companyid = %s AND formcode = 'TRIP'", (C,))["useyn"] == "N"
    trip = {"title": "출장", "destination": "부산", "purpose": "미팅", "date_from": MON, "date_to": TUE}
    assert "사용하지 않는" in submit(api, W1, "TRIP", trip, expect=400)["detail"]
    # 결재선 없이 켜기는 저장 단계에서 막힘
    lines(api, expect=400, TRIP=[])


# ── 2) 임시저장 → 수정 → 신청 → 1차 → 2차 승인 (순서 · 권한 · 목록) ────────────
def test_02_draft_submit_two_step_approve(api):
    lines(api, REPORT=[A1, A2])
    draft = ok(api.post(f"{BASE}/docs/draft", W1, json={"formcode": "REPORT", "content": {"title": "초안"}}))["docno"]
    assert doc(draft)["status"] == "DRAFT" and draft in box(api, W1, "drafts")
    # 임시저장은 작성자만 보고 · 고치고 · 지운다 (결재자 · 관리자 · 다른 작성자 X)
    for user in (A1, W2, ADMIN, FM):
        assert api.get(f"{BASE}/docs/{draft}", user).status_code == 403, user
    assert api.post(f"{BASE}/docs/draft", W2, json={"formcode": "REPORT", "content": report(), "docno": draft}).status_code == 403
    assert api.delete(f"{BASE}/docs/{draft}", W2).status_code == 403
    submit(api, W2, docno=draft, expect=403)
    # 고친 임시저장 (빈칸 허용) → 필수칸 없이 신청은 불가
    ok(api.post(f"{BASE}/docs/draft", W1, json={"formcode": "REPORT", "content": {"title": "고친 초안"}, "docno": draft}))
    assert doc(draft)["title"] == "고친 초안"
    submit(api, W1, content={"title": "빈칸"}, docno=draft, expect=400)
    assert doc(draft)["status"] == "DRAFT"
    # 신청 (같은 문서번호로)
    body = submit(api, W1, content=report("2단계"), docno=draft)
    assert body["docno"] == draft and body["status"] == "PENDING"
    assert steps(draft) == [(1, A1, "WAIT"), (2, A2, "WAIT")] and doc(draft)["current_step"] == 1
    assert draft not in box(api, W1, "drafts") and draft in box(api, W1, "mine")
    # 차례: 2차 · 작성자 · 다른 직원 · 관리자는 승인 · 반려 불가
    for user in (A2, W1, W2, ADMIN):
        act(api, user, draft, "approve", expect=403)
        act(api, user, draft, "reject", "x", expect=403)
    assert draft in box(api, A1, "todo") and draft in box(api, A2, "todo"), "2차도 결재할 문서에 '대기'로 보임"
    assert ok(api.get(f"{BASE}/summary", A1))["todo"] == 1 and ok(api.get(f"{BASE}/summary", A2))["todo"] == 0
    d = ok(api.get(f"{BASE}/docs/{draft}", A2))
    assert not d["can_approve"] and d["my_wait_step"] == 2
    # 신청 후 수정 · 삭제 불가
    assert api.post(f"{BASE}/docs/draft", W1, json={"formcode": "REPORT", "content": report(), "docno": draft}).status_code == 400
    assert api.delete(f"{BASE}/docs/{draft}", W1).status_code == 400
    # 1차 승인 (의견) → 2차 차례, 회수 불가
    assert act(api, A1, draft, "approve", "확인")["status"] == "PENDING"
    assert steps(draft)[0] == (1, A1, "APPROVED") and doc(draft)["current_step"] == 2
    act(api, A1, draft, "approve", expect=403)
    act(api, W1, draft, "withdraw", expect=400)
    assert draft in box(api, A1, "done") and draft not in box(api, A1, "todo")
    # 2차 승인 → 완료
    assert act(api, A2, draft, "approve")["status"] == "APPROVED"
    row = doc(draft)
    assert row["status"] == "APPROVED" and row["current_step"] is None and row["completed_at"] is not None
    act(api, A2, draft, "approve", expect=400)
    act(api, A2, draft, "reject", "늦은 반려", expect=400)
    assert ok(api.get(f"{BASE}/docs/{draft}", W1))["status"] == "APPROVED"
    assert draft in box(api, W1, "mine", status="APPROVED") and draft not in box(api, W1, "mine", status="REJECTED")


# ── 3) 반려 (사유 필수) · 회수 · 임시저장 삭제 ──────────────────────────────
def test_03_reject_withdraw_delete(api):
    lines(api, REPORT=[A1, A2])
    no = submit(api, W1)["docno"]
    act(api, A1, no, "reject", "", expect=400)   # 사유 필수
    act(api, A1, no, "reject", "다시 작성")
    assert doc(no)["status"] == "REJECTED" and steps(no) == [(1, A1, "REJECTED"), (2, A2, "WAIT")]
    act(api, A2, no, "approve", expect=400)
    act(api, W1, no, "withdraw", expect=400)   # 반려된 문서는 회수 X
    # 2차 반려
    no = submit(api, W1)["docno"]
    act(api, A1, no, "approve")
    act(api, A2, no, "reject", "2차 반려")
    assert doc(no)["status"] == "REJECTED" and steps(no) == [(1, A1, "APPROVED"), (2, A2, "REJECTED")]
    # 회수: 아무도 결재 전 → 임시저장으로, 결재선 기록 지움 → 다시 신청 가능 → 회수 → 삭제
    no = submit(api, W1)["docno"]
    act(api, W2, no, "withdraw", expect=403)   # 남의 문서
    act(api, W1, no, "withdraw")
    assert doc(no)["status"] == "DRAFT" and steps(no) == [] and doc(no)["submitted_at"] is None
    assert submit(api, W1, docno=no)["status"] == "PENDING"
    act(api, W1, no, "withdraw")
    ok(api.delete(f"{BASE}/docs/{no}", W1))
    assert doc(no) is None
    assert api.delete(f"{BASE}/docs/{no}", W1).status_code == 404
    assert api.delete(f"{BASE}/docs/EA-2026-99999", W1).status_code == 404


# ── 4) 작성자가 결재선에 있을 때 · 결재선이 본인뿐일 때 ─────────────────────
def test_04_writer_in_line(api):
    lines(api, REPORT=[A1, W1, A2])
    no = submit(api, W1)["docno"]
    assert steps(no) == [(1, A1, "WAIT"), (2, A2, "WAIT")], "본인 단계는 빠지고 번호가 당겨짐"
    act(api, W1, no, "withdraw")
    ok(api.delete(f"{BASE}/docs/{no}", W1))
    # W2 가 쓰면 W1 이 2차 결재자
    no = submit(api, W2)["docno"]
    assert steps(no) == [(1, A1, "WAIT"), (2, W1, "WAIT"), (3, A2, "WAIT")]
    act(api, A1, no, "approve"); act(api, W1, no, "approve"); act(api, A2, no, "approve")  # noqa: E702
    assert doc(no)["status"] == "APPROVED"
    # 결재선이 본인뿐 → 본인 단계 자동 승인으로 바로 완료
    lines(api, REPORT=[W1])
    no = submit(api, W1)
    assert no["status"] == "APPROVED" and steps(no["docno"]) == [(1, W1, "APPROVED")]


# ── 5) 사용 안 하는 양식 · 결재선 문제 · 남의/없는 문서번호 ─────────────────────
def test_05_form_off_and_line_problems(api):
    lines(api, REPORT=[A1], TRIP=None)
    trip = {"title": "출장", "destination": "부산", "purpose": "미팅", "date_from": MON, "date_to": TUE}
    assert "사용하지 않는" in submit(api, W1, "TRIP", trip, expect=400)["detail"]
    # 특이점: 사용 안 하는 양식도 임시저장은 된다 (신청 때 막힘)
    draft = ok(api.post(f"{BASE}/docs/draft", W1, json={"formcode": "TRIP", "content": trip}))["docno"]
    submit(api, W1, "TRIP", trip, docno=draft, expect=400)
    ok(api.delete(f"{BASE}/docs/{draft}", W1))
    # 결재선에 사용중지 직원 → 신청 불가 (통제와 다름: 통제는 사용중지 결재자를 건너뜀)
    lines(api, REPORT=[A1, A2])
    set_active(A2, False)
    try:
        assert "사용할 수 없는 계정" in submit(api, W1, expect=400)["detail"]
    finally:
        set_active(A2, True)
    # 없는 양식 · 없는 · 남의 · 다른 회사 문서번호
    submit(api, W1, "NOPE", {}, expect=400)
    submit(api, W1, docno="EA-2026-99999", expect=404)
    other = ok(api.post(f"{BASE}/docs/draft", W2, json={"formcode": "REPORT", "content": report()}))["docno"]
    submit(api, W1, docno=other, expect=403)
    assert doc(other)["status"] == "DRAFT" and doc(other)["created_by"] == W2
    ok(api.delete(f"{BASE}/docs/{other}", W2))


# ── 6) 결재선 고정(신청 때 복사) · 결재자 권한 회수 · 사용중지 · 진행 문서 관리 ──
def test_06_snapshot_and_pending_admin(api):
    lines(api, REPORT=[A1, A2])
    no = submit(api, W1)["docno"]
    lines(api, REPORT=[A2])
    assert steps(no) == [(1, A1, "WAIT"), (2, A2, "WAIT")], "결재선을 바꿔도 신청된 문서는 그대로"
    # 1차 결재자가 결재함 권한을 잃으면 결재 못 함 → 진행 문서에 '결재 멈춤'
    set_menu(A1, "EAPPROVAL_INBOX", False)
    try:
        act(api, A1, no, "approve", expect=403)
        pending = ok(api.get(f"{BASE}/admin/pending", FM))
        item = next(d for d in pending["docs"] if d["docno"] == no)
        assert item["blocked"] and pending["blocked_total"] >= 1 and pending["docs"][0]["blocked"], "멈춘 문서가 위로"
        assert A1 not in [a["email"] for a in pending["approvers"]]
        # 결재자 변경: 권한 · 단계 · 대상 검증
        change = lambda user, step, who: api.post(f"{BASE}/admin/docs/{no}/approver", user, json={"step": step, "approver": who})  # noqa: E731
        assert change(W1, 1, W2).status_code == 403        # 양식 관리 권한 없음
        assert change(A2, 1, W2).status_code == 403
        assert change(FM, 1, A2).status_code == 400        # 이미 2차에 있음
        assert change(FM, 1, W1).status_code == 400        # 신청자 본인
        assert change(FM, 1, A1).status_code == 400        # 지금과 같음
        assert change(FM, 1, NOE).status_code == 400       # 전자결재 권한 없음
        assert change(FM, 1, FM).status_code == 400        # 전자결재 권한 없음 (양식 관리자)
        assert change(FM, 1, T02_MASTER).status_code == 400
        assert change(FM, 9, W2).status_code == 404
        ok(change(FM, 1, W2))
        assert steps(no)[0] == (1, W2, "WAIT")
        act(api, W2, no, "approve")
        assert change(FM, 1, A2).status_code == 400        # 이미 결재한 단계
    finally:
        set_menu(A1, "EAPPROVAL_INBOX", True)
    # 관리자 반려: 권한 · 사유 필수 · 처리 뒤 다시 X
    assert api.post(f"{BASE}/admin/docs/{no}/reject", W1, json={"comment": "x"}).status_code == 403
    assert api.post(f"{BASE}/admin/docs/{no}/reject", FM, json={"comment": " "}).status_code == 400
    ok(api.post(f"{BASE}/admin/docs/{no}/reject", FM, json={"comment": "중복 문서"}))
    row = one("SELECT status, comment FROM eappr_step01t WHERE companyid = %s AND docno = %s AND step = 2", (C, no))
    assert doc(no)["status"] == "REJECTED" and row["status"] == "REJECTED" and row["comment"].startswith("[관리자 반려")
    assert api.post(f"{BASE}/admin/docs/{no}/reject", FM, json={"comment": "again"}).status_code == 400
    # 양식 관리 권한만으로는 문서 내용(휴가 사유 등)을 못 봄 — 작성자 · 결재선만
    assert api.get(f"{BASE}/docs/{no}", FM).status_code == 403
    assert api.get(f"{BASE}/docs/{no}", ADMIN).status_code == 403, "전자결재 권한이 있어도 결재선 밖이면 X"
    # 결재선 밖 직원은 문서를 못 봄
    assert api.get(f"{BASE}/docs/{no}", NOE).status_code == 403


# ── 7) 휴가: 연차 발생 · 기간 검사 · 중복 · 반차 시간 · 사용/잔여 ──────────────
def test_07_leave(api):
    lines(api, LEAVE=[A1])
    # 연차 발생 일수 검증
    assert api.put(f"{BASE}/admin", ADMIN, json={"year": 2026, "leaves": [{"email": W1, "granted": -1}]}).status_code == 400
    assert api.put(f"{BASE}/admin", ADMIN, json={"year": 2026, "leaves": [{"email": W1, "granted": 100}]}).status_code == 400
    for value in ("abc", "NaN", "Infinity"):
        bad = api.put(f"{BASE}/admin", ADMIN, json={"year": 2026, "leaves": [{"email": W1, "granted": value}]})
        assert bad.status_code == 400, f"발생 일수 {value} → {bad.status_code} {bad.text[:200]}"
    ok(api.put(f"{BASE}/admin", ADMIN, json={"year": 2026, "leaves": [{"email": W1, "granted": 2}, {"email": "nobody@x", "granted": 5}]}))
    assert one("SELECT granted_days FROM eappr_leave01t WHERE companyid = %s AND useremail = %s", (C, W1))["granted_days"] == 2
    leave = lambda **kw: {"kind": "ANNUAL", "reason": "개인", "date_from": MON, "date_to": TUE, **kw}  # noqa: E731
    submit(api, W1, "LEAVE", leave(date_from=SAT, date_to=SUN), expect=400)        # 주말뿐
    submit(api, W1, "LEAVE", leave(date_from=TUE, date_to=MON), expect=400)        # 종료 < 시작
    submit(api, W1, "LEAVE", leave(kind="NOPE"), expect=400)
    submit(api, W1, "LEAVE", leave(reason=""), expect=400)
    no = submit(api, W1, "LEAVE", leave())["docno"]
    assert doc(no)["content"]["days"] == "2"
    submit(api, W1, "LEAVE", leave(date_from=TUE, date_to=TUE), expect=400)       # 겹침 (결재중 포함)
    st = ok(api.get(f"{BASE}/leave", W1))
    assert (st["granted"], st["used"], st["pending"], st["remain"]) == (2, 0, 2, 0)
    act(api, A1, no, "approve")
    st = ok(api.get(f"{BASE}/leave", W1))
    assert (st["used"], st["pending"], st["remain"]) == (2, 0, 0)
    mine = ok(api.get(f"{BASE}/my-leave", W1))
    assert mine["current"]["used"] == 2 and [i["docno"] for i in mine["items"]] == [no]
    # 반차: 시간 비우면 회사 시간대로, 다른 시간이면 거부, 주말 거부
    half = submit(api, W1, "LEAVE", {"kind": "HALF_AM", "reason": "병원", "date_from": WED})
    assert doc(half["docno"])["content"]["time_from"] == "09:00" and doc(half["docno"])["content"]["days"] == "0.5"
    submit(api, W1, "LEAVE", {"kind": "HALF_PM", "reason": "x", "date_from": WED, "time_from": "13:00", "time_to": "18:00"}, expect=400)
    submit(api, W1, "LEAVE", {"kind": "HALF_PM", "reason": "x", "date_from": SAT}, expect=400)
    # 같은 날 오후반차는 시간이 안 겹치면 됨, 반반차가 오전반차와 겹치면 거부
    pm = submit(api, W1, "LEAVE", {"kind": "HALF_PM", "reason": "x", "date_from": WED})["docno"]
    submit(api, W1, "LEAVE", {"kind": "QUARTER", "reason": "x", "date_from": WED, "time_from": "09:00", "time_to": "11:00"}, expect=400)
    # 특이점: 발생 일수를 넘는 신청도 막지 않는다 (잔여 0 인데 2.5일 신청 → 결재중 · 초과로 표시)
    st = ok(api.get(f"{BASE}/leave", W1))
    assert st["pending"] == 1.0 and st["over"] == 1.0, st
    # 연차에서 빼지 않는 휴가(병가)는 사용 일수에 안 들어감
    sick = submit(api, W2, "LEAVE", {"kind": "SICK", "reason": "x", "date_from": MON, "date_to": MON})["docno"]
    act(api, A1, sick, "approve")
    assert ok(api.get(f"{BASE}/leave", W2))["used"] == 0
    for d in (half["docno"], pm):
        act(api, A1, d, "reject", "정리")


# ── 8) 휴가 시간대 설정 검사 ─────────────────────────────────────────────
def test_08_leave_times(api):
    good = {"HALF_AM": [{"from": "09:00", "to": "13:00"}], "HALF_PM": [{"from": "14:00", "to": "18:00"}],
            "QUARTER": [{"from": "09:00", "to": "11:00"}, {"from": "11:00", "to": "13:00"}]}
    for bad in ({**good, "HALF_AM": []}, {**good, "HALF_AM": good["HALF_AM"] * 2},
                {**good, "HALF_PM": [{"from": "18:00", "to": "14:00"}]},
                {**good, "QUARTER": [{"from": "09:00", "to": "11:00"}, {"from": "10:00", "to": "12:00"}]},
                {**good, "QUARTER": [{"from": "9시", "to": "11:00"}]}):
        assert api.put(f"{BASE}/admin", ADMIN, json={"times": bad}).status_code == 400, bad
    data = ok(api.put(f"{BASE}/admin", ADMIN, json={"times": good}))
    assert data["leave_times"]["HALF_AM"] == [{"from": "09:00", "to": "13:00"}]
    assert api.put(f"{BASE}/admin", W1, json={"times": good}).status_code == 403


# ── 9) 출장 · 업무보고 입력 검사 ───────────────────────────────────────────
def test_09_trip_report_validation(api):
    lines(api, TRIP=[A1], REPORT=[A1])
    trip = {"title": "출장", "destination": "부산", "purpose": "미팅", "date_from": MON, "date_to": TUE}
    for value in ("abc", "NaN", "-5"):
        bad = api.post(f"{BASE}/docs/submit", W1, json={"formcode": "TRIP", "content": {**trip, "cost": value}})
        assert bad.status_code == 400, f"출장비 {value} → {bad.status_code} {bad.text[:200]}"
    # 임시저장에서도 같은 검사 (500 이 아니라 안내)
    assert api.post(f"{BASE}/docs/draft", W1, json={"formcode": "TRIP", "content": {"cost": "abc"}}).status_code == 400
    submit(api, W1, "TRIP", {**trip, "date_to": "2026-12-01"}, expect=400)
    no = submit(api, W1, "TRIP", {**trip, "cost": "1,200,000"})["docno"]
    assert doc(no)["content"]["cost"] == "1200000" and doc(no)["content"]["days"] == "2"
    submit(api, W1, "REPORT", report(report_type="YEARLY"), expect=400)
    submit(api, W1, "REPORT", report(done=""), expect=400)
    act(api, W1, no, "withdraw")
    ok(api.delete(f"{BASE}/docs/{no}", W1))


# ── 10) 양식관리: 추가 양식 만들기 · 고치기 · 사용 · 신청 · 지우기 · 분류 ────────
def test_10_custom_forms_and_categories(api):
    fields = [{"label": "품의 내용", "type": "textarea", "required": True}, {"label": "금액", "type": "money", "required": True},
              {"label": "구분", "type": "select", "options": ["구매", "수리"]}]
    assert api.post(f"{BASE}/admin/forms", W1, json={"formname": "품의서", "fields": fields}).status_code == 403
    assert api.post(f"{BASE}/admin/forms", FM, json={"formname": "품의서", "fields": []}).status_code == 400
    assert api.post(f"{BASE}/admin/forms", FM, json={"formname": "품의서", "fields": [{"label": "a{b}", "type": "text"}]}).status_code == 400
    assert api.post(f"{BASE}/admin/forms", FM, json={"formname": "품의서", "fields": [{"label": "x", "type": "nope"}]}).status_code == 400
    assert api.post(f"{BASE}/admin/forms", FM, json={"formname": "품의서", "fields": fields, "template": "<p>x</p>"}).status_code == 403   # HTML 서식은 모스코만
    created = ok(api.post(f"{BASE}/admin/forms", FM, json={"formname": "품의서", "fields": fields}))
    code = created["formcode"]
    assert code.startswith("C") and one("SELECT useyn FROM eappr_form01t WHERE companyid = %s AND formcode = %s", (C, code))["useyn"] == "N"
    assert api.post(f"{BASE}/admin/forms", FM, json={"formname": "품의서", "fields": fields}).status_code == 400   # 같은 이름
    assert api.put(f"{BASE}/admin/forms/REPORT", FM, json={"formname": "x", "fields": fields}).status_code == 400   # 기본 양식 X
    assert api.delete(f"{BASE}/admin/forms/REPORT", FM).status_code == 400
    # 사용 켜기 전 신청 X → 결재선 · 사용 → 신청 (필수칸 · 보기 · 금액 검사)
    key = {f["label"]: f["key"] for f in one("SELECT fields FROM eappr_form01t WHERE companyid = %s AND formcode = %s", (C, code))["fields"]}
    values = {key["품의 내용"]: "노트북 구매", key["금액"]: "1,500,000", key["구분"]: "구매"}
    submit(api, W1, code, {"values": values}, expect=400)
    lines(api, **{code: [A1]})
    submit(api, W1, code, {"values": {**values, key["금액"]: ""}}, expect=400)
    submit(api, W1, code, {"values": {**values, key["구분"]: "기타"}}, expect=400)
    submit(api, W1, code, {"values": {**values, key["금액"]: "-5"}}, expect=400)
    no = submit(api, W1, code, {"values": values})["docno"]
    assert doc(no)["content"]["_form"]["name"] == "품의서", "신청 때 양식을 문서에 같이 담음"
    # 양식을 고쳐도 신청된 문서의 양식은 그대로
    ok(api.put(f"{BASE}/admin/forms/{code}", FM, json={"formname": "품의서(개정)", "fields": fields[:2]}))
    assert doc(no)["content"]["_form"]["name"] == "품의서"
    # 문서가 있는 양식은 못 지움 · 문서 없는 양식은 지움
    assert api.delete(f"{BASE}/admin/forms/{code}", FM).status_code == 400
    spare = ok(api.post(f"{BASE}/admin/forms", FM, json={"formname": "빈양식", "fields": fields[:1]}))["formcode"]
    ok(api.delete(f"{BASE}/admin/forms/{spare}", FM))
    assert api.delete(f"{BASE}/admin/forms/{spare}", FM).status_code == 404
    # 분류: 쓰는 분류는 못 지움, 이름 중복 X, 0개 X
    cats = ok(api.get(f"{BASE}/admin", FM))["categories"]
    ok(api.put(f"{BASE}/admin/forms/{code}/category", FM, json={"category": "FIN"}))
    assert api.put(f"{BASE}/admin/forms/{code}/category", FM, json={"category": "NOPE"}).status_code == 400
    assert api.put(f"{BASE}/admin/categories", FM, json={"items": [c for c in cats if c["code"] != "FIN"]}).status_code == 400
    assert api.put(f"{BASE}/admin/categories", FM, json={"items": cats + [{"name": cats[0]["name"]}]}).status_code == 400
    assert api.put(f"{BASE}/admin/categories", FM, json={"items": []}).status_code == 400
    new = ok(api.put(f"{BASE}/admin/categories", FM, json={"items": cats + [{"name": "구매"}]}))["categories"]
    assert [c["name"] for c in new][-1] == "구매"
    act(api, A1, no, "approve")
    assert doc(no)["status"] == "APPROVED"


# ── 11) 회사 간 격리 · 동시 결재 ───────────────────────────────────────────
def test_11_isolation_and_concurrency(api):
    from test_60_concurrency_rounding import run_parallel

    lines(api, REPORT=[A1, A2])
    no = submit(api, W1)["docno"]
    for method, path, body in (("GET", f"{BASE}/docs/{no}", None), ("POST", f"{BASE}/docs/{no}/approve", {"comment": ""}),
                               ("POST", f"{BASE}/docs/{no}/reject", {"comment": "x"}), ("POST", f"{BASE}/docs/{no}/withdraw", None),
                               ("POST", f"{BASE}/admin/docs/{no}/approver", {"step": 1, "approver": T02_MASTER}),
                               ("POST", f"{BASE}/admin/docs/{no}/reject", {"comment": "x"})):
        assert api.call(method, path, T02_MASTER, json=body).status_code == 404, path
    assert no not in [d["docno"] for d in ok(api.get(f"{BASE}/admin/pending", T02_MASTER))["docs"]]
    assert doc(no)["status"] == "PENDING"
    # 같은 단계 동시 승인 → 한 번만
    codes = [getattr(r, "status_code", r) for r in run_parallel([lambda: api.post(f"{BASE}/docs/{no}/approve", A1, json={"comment": ""}) for _ in range(4)])]
    assert codes.count(200) == 1 and all(c in (200, 403) for c in codes), codes
    assert doc(no)["current_step"] == 2
    # 승인 · 회수 동시 → 둘 중 하나만
    no2 = submit(api, W1)["docno"]
    results = run_parallel([lambda: api.post(f"{BASE}/docs/{no2}/approve", A1, json={"comment": ""}),
                            lambda: api.post(f"{BASE}/docs/{no2}/withdraw", W1)])
    codes = sorted(getattr(r, "status_code", r) for r in results)
    assert codes.count(200) == 1, codes
    assert doc(no2)["status"] in ("PENDING", "DRAFT")
    assert scalar("SELECT COUNT(*) FROM eappr_step01t WHERE companyid = %s AND docno = %s AND status = 'APPROVED'", (C, no2)) == \
        (1 if doc(no2)["status"] == "PENDING" else 0)


# ── 12) 결재선에 전자결재 권한이 없는 직원 (확인용) ─────────────────────────
def test_12_line_member_without_eapproval_menu(api):
    """결재대기함 권한이 없는 직원은 결재선에 넣을 수 없다 (12/12). 넣은 뒤 권한을 잃으면 신청이 막힌다 (문서가 멈추기 전에)."""
    assert "결재대기함 권한" in lines(api, REPORT=[FM], expect=400)["detail"]
    assert "결재대기함 권한" in lines(api, REPORT=[A1, NOE], expect=400)["detail"]
    lines(api, REPORT=[A1])
    set_menu(A1, "EAPPROVAL_INBOX", False)
    try:
        assert "결재대기함 권한" in submit(api, W1, expect=400)["detail"]
        # 그대로 둔 결재선은 다른 양식 설정 저장을 막지 않는다
        lines(api, REPORT=[A1], TRIP=None)
        # 본인 단계는 신청 때 빠지므로 본인 권한은 보지 않는다
        set_menu(A1, "EAPPROVAL_INBOX", True)
        lines(api, REPORT=[W1, A1])
        set_menu(W1, "EAPPROVAL_INBOX", False)
        no = submit(api, W1)["docno"]
        assert steps(no) == [(1, A1, "WAIT")]
        ok(api.post(f"{BASE}/admin/docs/{no}/reject", ADMIN, json={"comment": "정리"}))
    finally:
        set_menu(A1, "EAPPROVAL_INBOX", True)
        set_menu(W1, "EAPPROVAL_INBOX", True)


# ── 13) 본인이 신청한 문서의 결재자는 본인이 못 바꿈 (양식 관리자라도) ───────────
def test_13_cannot_reassign_own_doc(api):
    lines(api, REPORT=[A1, A2])
    no = submit(api, ADMIN)["docno"]   # ADMIN 은 전자결재 + 양식 관리 권한
    response = api.post(f"{BASE}/admin/docs/{no}/approver", ADMIN, json={"step": 1, "approver": W2})
    assert response.status_code == 403 and "본인이 신청한" in response.json()["detail"], response.text
    assert steps(no)[0] == (1, A1, "WAIT")
    # 본인 문서는 관리자 반려도 X
    response = api.post(f"{BASE}/admin/docs/{no}/reject", ADMIN, json={"comment": "본인"})
    assert response.status_code == 403 and "본인이 신청한" in response.json()["detail"], response.text
    # 관리자 본인을 남의 문서 결재자로 X
    other = submit(api, W1)["docno"]
    response = api.post(f"{BASE}/admin/docs/{other}/approver", ADMIN, json={"step": 1, "approver": ADMIN})
    assert response.status_code == 400 and "본인을 결재자로" in response.json()["detail"], response.text
    act(api, W1, other, "withdraw")
    ok(api.post(f"{BASE}/admin/docs/{no}/approver", FM, json={"step": 1, "approver": W2}))   # 다른 관리자는 가능
    ok(api.post(f"{BASE}/admin/docs/{no}/reject", FM, json={"comment": "정리"}))


# ── 14) 임시저장함: 모든 양식 · 종류별 임시저장 → 수정 → 신청 → 결재 ─────────────
def _draft(api, user, formcode, content, docno=None, expect=200):
    response = api.post(f"{BASE}/docs/draft", user, json={"formcode": formcode, "content": content, "docno": docno})
    assert response.status_code == expect, response.text[:300]
    return response.json().get("docno") if response.status_code == 200 else response.json()


def test_14_drafts_every_form(api):
    from test_60_concurrency_rounding import run_parallel

    fields = [{"label": "내용", "type": "textarea", "required": True}, {"label": "금액", "type": "money", "required": True},
              {"label": "기간", "type": "period"}, {"label": "품목", "type": "table", "columns": [{"label": "품명", "type": "text"}, {"label": "수량", "type": "number"}]}]
    custom = ok(api.post(f"{BASE}/admin/forms", FM, json={"formname": "지출결의", "fields": fields}))["formcode"]
    stored = one("SELECT fields FROM eappr_form01t WHERE companyid = %s AND formcode = %s", (C, custom))["fields"]
    key = {f["label"]: f["key"] for f in stored}
    col = {c["label"]: c["key"] for c in next(f for f in stored if f["label"] == "품목")["columns"]}
    lines(api, LEAVE=[A1], TRIP=[A1, A2], REPORT=[A1], **{custom: [A1]})
    ok(api.put(f"{BASE}/admin", ADMIN, json={"year": 2026, "leaves": [{"email": W2, "granted": 15}]}))
    cases = [
        ("LEAVE", {"kind": "ANNUAL"}, {"kind": "ANNUAL", "reason": "연차", "date_from": "2026-12-14", "date_to": "2026-12-15"}),
        ("LEAVE", {"kind": "HALF_AM", "date_from": "2026-12-16"}, {"kind": "HALF_AM", "reason": "오전", "date_from": "2026-12-16"}),
        ("LEAVE", {"kind": "QUARTER"}, {"kind": "QUARTER", "reason": "반반", "date_from": "2026-12-17", "time_from": "09:00", "time_to": "11:00"}),
        ("LEAVE", {"kind": "SICK"}, {"kind": "SICK", "reason": "병가", "date_from": "2026-12-18", "date_to": "2026-12-18"}),
        ("TRIP", {"destination": "대구"}, {"title": "대구 출장", "destination": "대구", "purpose": "점검", "date_from": "2026-12-21", "date_to": "2026-12-22", "cost": "300,000"}),
        ("REPORT", {"report_type": "MONTHLY"}, report("월간 보고", report_type="MONTHLY")),
        (custom, {"values": {key["내용"]: "초안"}}, {"values": {key["내용"]: "비품 구매", key["금액"]: "250000", key["기간"]: {"from": "2026-12-01", "to": "2026-12-31"},
                                                          key["품목"]: [{col["품명"]: "의자", col["수량"]: "2"}]}}),
    ]
    for formcode, partial, full in cases:
        no = _draft(api, W2, formcode, partial)                       # 빈칸 있는 임시저장
        assert doc(no)["status"] == "DRAFT" and no in box(api, W2, "drafts"), formcode
        submit(api, W2, formcode, partial, docno=no, expect=400)       # 필수칸 없이 신청 X
        assert _draft(api, W2, formcode, full, docno=no) == no         # 고쳐서 다시 임시저장 (같은 번호)
        assert doc(no)["status"] == "DRAFT"
        body = submit(api, W2, formcode, full, docno=no)               # 임시저장함에서 신청
        assert body["docno"] == no and body["status"] == "PENDING", (formcode, body)
        assert no not in box(api, W2, "drafts") and doc(no)["submitted_at"] is not None
        for approver in [s[1] for s in steps(no)]:
            act(api, approver, no, "approve")
        assert doc(no)["status"] == "APPROVED", formcode
    # 휴가 사용 일수: 연차 2 + 오전반차 0.5 + 반반차 0.25 (병가는 차감 안 함)
    assert ok(api.get(f"{BASE}/leave", W2))["used"] == 2.75

    # 임시저장 중 양식 바꾸기 (업무보고 → 출장)
    no = _draft(api, W2, "REPORT", {"title": "바꿀 문서"})
    _draft(api, W2, "TRIP", {"title": "출장으로", "destination": "부산"}, docno=no)
    assert doc(no)["formcode"] == "TRIP"
    # 임시저장도 날짜 순서 · 형식은 검사 (500 이 아니라 안내)
    _draft(api, W2, "LEAVE", {"kind": "ANNUAL", "date_from": "2026-12-15", "date_to": "2026-12-14"}, docno=no, expect=400)
    _draft(api, W2, "LEAVE", {"kind": "NOPE"}, docno=no, expect=400)
    assert doc(no)["formcode"] == "TRIP", "실패한 저장은 그대로"
    # 임시저장 뒤 양식을 끄면 신청 X → 다시 켜면 신청
    trip = {"title": "출장", "destination": "부산", "purpose": "미팅", "date_from": "2026-12-23", "date_to": "2026-12-23"}
    _draft(api, W2, "TRIP", trip, docno=no)
    lines(api, TRIP=None)
    assert "사용하지 않는" in submit(api, W2, "TRIP", trip, docno=no, expect=400)["detail"]
    assert doc(no)["status"] == "DRAFT"
    lines(api, TRIP=[A2])   # 결재선도 바뀜 → 신청 때의 결재선으로 복사
    submit(api, W2, "TRIP", trip, docno=no)
    assert steps(no) == [(1, A2, "WAIT")]
    # 회수 → 임시저장함으로 → 고쳐서 다시 신청 (결재선은 그때 것)
    act(api, W2, no, "withdraw")
    assert doc(no)["status"] == "DRAFT" and no in box(api, W2, "drafts")
    lines(api, TRIP=[A1])
    submit(api, W2, "TRIP", {**trip, "purpose": "재협의"}, docno=no)
    assert steps(no) == [(1, A1, "WAIT")] and doc(no)["content"]["purpose"] == "재협의"
    # 반려 → 다시 작성 (화면은 같은 내용으로 새 문서) → 새 번호로 신청
    act(api, A1, no, "reject", "기간 확인")
    again = submit(api, W2, "TRIP", {**trip, "date_from": "2026-12-28", "date_to": "2026-12-28"})["docno"]
    assert again != no and doc(no)["status"] == "REJECTED"
    act(api, W2, again, "withdraw")
    # 추가 양식: 임시저장 뒤 필수칸이 늘면 신청 때 새 기준으로 검사
    cno = _draft(api, W2, custom, {"values": {key["내용"]: "추가양식 초안", key["금액"]: "1000"}})
    ok(api.put(f"{BASE}/admin/forms/{custom}", FM, json={"formname": "지출결의", "fields": stored + [{"label": "거래처", "type": "text", "required": True}]}))   # 화면처럼 기존 칸 key 를 함께 보냄
    new_key = {f["label"]: f["key"] for f in one("SELECT fields FROM eappr_form01t WHERE companyid = %s AND formcode = %s", (C, custom))["fields"]}
    submit(api, W2, custom, {"values": {key["내용"]: "추가양식 초안", key["금액"]: "1000"}}, docno=cno, expect=400)
    submit(api, W2, custom, {"values": {key["내용"]: "추가양식", key["금액"]: "1000", new_key["거래처"]: "A상사"}}, docno=cno)
    assert doc(cno)["content"]["_form"]["fields"][-1]["label"] == "거래처"
    act(api, A1, cno, "approve")
    # 같은 임시저장을 동시에 두 번 신청 → 한 번만
    dno = _draft(api, W2, "REPORT", report("동시 신청"))
    results = run_parallel([lambda: api.post(f"{BASE}/docs/submit", W2, json={"formcode": "REPORT", "content": report("동시 신청"), "docno": dno}) for _ in range(3)])
    codes = [getattr(r, "status_code", r) for r in results]
    assert codes.count(200) == 1 and all(c in (200, 400) for c in codes), codes
    assert len(steps(dno)) == 1 and doc(dno)["status"] == "PENDING"
    act(api, W2, dno, "withdraw")
    # 임시저장 삭제 · 지운 뒤 다시 지우기 · 남의 임시저장 X
    ok(api.delete(f"{BASE}/docs/{dno}", W2))
    assert api.delete(f"{BASE}/docs/{dno}", W2).status_code == 404
    assert api.get(f"{BASE}/docs/{no}", W1).status_code == 403


# ── 15) 알림: 최근 반려된 내 문서가 목록으로 온다 ─────────────────────────────
def test_15_bell_rejected_docs(api):
    lines(api, REPORT=[A1])
    no = submit(api, W2, content=report("반려될 보고"))["docno"]
    act(api, A1, no, "reject", "다시")
    s = ok(api.get(f"{BASE}/summary", W2))
    assert s["my_rejected"] >= 1 and no in [d["docno"] for d in s["rejected_items"]]
    assert no not in [d["docno"] for d in ok(api.get(f"{BASE}/summary", W1))["rejected_items"]]
    # 최종 승인된 내 문서는 approved_items 로 (숫자에는 넣지 않음), 진행 중인 내 문서는 알림에 없다
    passed = submit(api, W2, content=report("승인될 보고"))["docno"]
    waiting = submit(api, W2, content=report("진행 중 보고"))["docno"]
    act(api, A1, passed, "approve")
    s2 = ok(api.get(f"{BASE}/summary", W2))
    assert passed in [d["docno"] for d in s2["approved_items"]] and s2["my_rejected"] == s["my_rejected"]
    assert waiting not in [d["docno"] for d in s2["approved_items"] + s2["rejected_items"] + s2["items"]]
    act(api, W2, waiting, "withdraw")


# ── 16) 결재자 변경: 이미 승인한 사람을 다른 단계에 넣어 혼자 두 번 승인 X (12/05 재검증 C-1, 승인 통제 C7 과 같은 규칙) ──
def test_16_cannot_reassign_to_who_already_approved(api):
    lines(api, REPORT=[A1, A2])
    no = submit(api, W1, content=report("두 번 승인 막기"))["docno"]
    act(api, A1, no, "approve")
    response = api.post(f"{BASE}/admin/docs/{no}/approver", FM, json={"step": 2, "approver": A1})
    assert response.status_code == 400 and "이미 승인해" in response.json()["detail"], response.text
    assert steps(no) == [(1, A1, "APPROVED"), (2, A2, "WAIT")] and doc(no)["status"] == "PENDING"
    act(api, A1, no, "approve", expect=403)   # A1 은 2차 결재를 할 수 없다
    # 승인하지 않은 다른 직원으로는 바꿀 수 있다
    ok(api.post(f"{BASE}/admin/docs/{no}/approver", FM, json={"step": 2, "approver": W2}))
    act(api, W2, no, "approve")
    assert doc(no)["status"] == "APPROVED"
