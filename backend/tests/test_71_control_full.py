"""승인 통제 전체 점검 (T04 전용 회사): 통제 대상 · 동작마다 요청 → 권한 → 승인 / 반려 / 취소 → 데이터.

역할 (메뉴권한으로만 나눔 — 화면의 결재함 · 보낸문서함 통제 갈래와 같은 기준)
  ADMIN     : SUBMASTER, 모든 메뉴 (통제관리 · 전자결재 포함), 결재선에 없음 → 통제 설정 · 결재선 · 승인함 보기 ·
              결재자 변경 · 관리자 반려, 승인 불가
  APPROVER  : USER, 업무 메뉴 + 대기결재함 (통제관리 없음), 기본 결재선의 1차 → 승인 · 반려
  APPROVER2 : APPROVER 와 같은 메뉴, 다단계 시나리오의 2차 결재자
  REQ       : USER, 업무 메뉴만 → 요청 · 내 요청 · 본인 요청 취소만
  REQ2      : REQ 와 같은 다른 직원 → REQ 요청을 보거나 취소할 수 없음
"""
import secrets

import pytest

import db
import security
import fixtures_data
import helpers
from helpers import (D, T02_MASTER, execute, inbound_line, inbound_payload, lots_of, ok, one, outbound_line, outbound_payload,
                     rows, rp_payload, scalar, snapshot)
from integrity import assert_consistent
from test_30_receipt_payment import RP, cash

C = "T04"
NAME = "테스트철강4(통제전체)"
ADMIN = "t04.admin@mosco-test.local"
APPROVER = "t04.approver@mosco-test.local"
REQ = "t04.req@mosco-test.local"
REQ2 = "t04.req2@mosco-test.local"
APPROVER2 = "t04.approver2@mosco-test.local"
WORK_MENUS = ["HOME", "INBOUND_REGISTER", "INBOUND_SEARCH", "INBOUND_RETURN", "OUTBOUND_REGISTER", "OUTBOUND_SEARCH",
              "OUTBOUND_RETURN", "RECEIPT_PAYMENT", "RECEIPT_PAYMENT_SEARCH", "DATA_CUSTOMER", "STOCK_CURRENT",
              "EAPPROVAL_INBOX"]   # 결재자 = 대기결재함 권한 (12/05 결정, 12/12 승인 통제에도 적용 — test_94)
TARGETS = ["CUSTOMER", "INBOUND", "INBOUND_RETURN", "OUTBOUND", "OUTBOUND_RETURN", "RECEIPT_PAYMENT"]


@pytest.fixture(scope="module", autouse=True)
def t04():
    fixtures_data.purge((C,))
    with db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("""INSERT INTO company01t (companyid, companyname, company_status, licensed_seats, created_by)
                          VALUES (%s, %s, 'ACTIVE', 10, 'pytest')""", (C, NAME))
        cursor.execute("""INSERT INTO codemaster01t (companyid, companyname, groupcode, groupname, code, code_name, use_yn)
                          SELECT %s, %s, groupcode, groupname, code, code_name, use_yn FROM codemaster01t WHERE companyid = 'T01'""", (C, NAME))
        cursor.execute("""INSERT INTO customer01t (companyid, companyname, customercode, customername, useyn, openingreceivable, openingpayable)
                          SELECT %s, %s, customercode, customername, useyn, openingreceivable, openingpayable
                          FROM customer01t WHERE companyid = 'T01' AND customercode IN ('C001','C002','V001','P001','X001')""", (C, NAME))
        cursor.execute("""INSERT INTO itemcode01t (companyid, companyname, itemcode, itemname, itemtypecode, itemtypecodenm, use_yn)
                          SELECT %s, %s, itemcode, itemname, itemtypecode, itemtypecodenm, use_yn FROM itemcode01t WHERE companyid = 'T01'""", (C, NAME))
        # 품목 가공규칙도 T01 과 같게 (수기가공 서버 검사가 규칙에 없는 규격 변경을 막는다)
        cursor.execute("""INSERT INTO itemprocessrule01t (companyid, companyname, itemcode, itemname, itemtypecode, itemtypecodenm,
                                                          processid, processnm, thicknessyn, widthyn, lengthyn, created_by)
                          SELECT %s, %s, itemcode, itemname, itemtypecode, itemtypecodenm, processid, processnm, thicknessyn, widthyn, lengthyn, 'pytest'
                          FROM itemprocessrule01t WHERE companyid = 'T01'""", (C, NAME))
        cursor.execute("SELECT menuid FROM menucatalog01t WHERE access_scope = 'COMPANY' AND assignable AND useyn = 'Y'")
        all_menus = [r[0] for r in cursor.fetchall()]
        for index, (email, authority, menus) in enumerate(((ADMIN, "SUBMASTER", all_menus), (APPROVER, "USER", WORK_MENUS),
                                        (REQ, "USER", WORK_MENUS), (REQ2, "USER", WORK_MENUS), (APPROVER2, "USER", WORK_MENUS))):
            sid = fixtures_data.SESSIONS.get(email) or secrets.token_hex(16)   # 다시 만들 때도 같은 접속 번호 (세션 전체 api 가 토큰을 기억함)
            fixtures_data.SESSIONS[email] = sid
            helpers._COMPANY_OF[email] = C
            cursor.execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode, session_id)
                              VALUES (%s, %s, %s, 'x', %s, 'Y', %s, %s)""",
                           (C, email, email.split("@")[0][:20], authority, f"T4U{index}", sid))
            for menuid in menus:
                cursor.execute("""INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
                                  VALUES (%s, %s, %s, 'Y', 'pytest')""", (C, email, menuid))
    fixtures_data.COMPANIES[C] = NAME
    yield
    fixtures_data.purge((C,))
    fixtures_data.COMPANIES.pop(C, None)


# ── 도우미 ────────────────────────────────────────────────────────────
def settings(api, policies=None, lines=None, credit_on=False, user=ADMIN, expect=200):
    """기본: 모든 대상 · 동작 켜기, 결재선 = 모든 대상 1단계 APPROVER. lines 는 바꿀 대상만 {대상: [1차, 2차 …]}."""
    policies = policies if policies is not None else [
        {"target": t, "on_create": True, "on_update": t not in ("INBOUND_RETURN", "OUTBOUND_RETURN"),
         "on_delete": t != "CUSTOMER"} for t in TARGETS]
    lines = lines if lines is not None else {t: [APPROVER] for t in TARGETS}
    response = api.put("/api/control/settings", user, json={"policies": policies, "lines": lines, "credit_on": credit_on})
    assert response.status_code == expect, response.text[:500]
    return response.json()


def biz():
    """업무 데이터만 (승인요청 테이블 제외)."""
    return {k: v for k, v in snapshot(C).items() if k != "approval_request01t"}


def req_row(requestno):
    return one("SELECT * FROM approval_request01t WHERE companyid = %s AND requestno = %s", (C, requestno))


def pending(body):
    assert body.get("pending_approval") is True, body
    return body["requestno"]


def check_request_permissions(api, requestno, requester=REQ):
    """요청 한 건: 누가 보고 · 승인하고 · 취소할 수 있는지."""
    other = REQ2 if requester == REQ else REQ
    # 보기: 본인 · 승인자 · 통제관리 권한자 O / 다른 직원 X / 다른 회사 X(없는 요청)
    for user in (requester, APPROVER, ADMIN):
        assert api.get(f"/api/control/requests/{requestno}", user).status_code == 200, user
    assert api.get(f"/api/control/requests/{requestno}", other).status_code == 403
    assert api.get(f"/api/control/requests/{requestno}", T02_MASTER).status_code == 404
    # 승인 · 반려: 승인자만 (요청자 · 통제관리 권한자 · 다른 직원 · 다른 회사 X)
    for user in (requester, other, ADMIN):
        assert api.post(f"/api/control/requests/{requestno}/approve", user).status_code == 403, user
        assert api.post(f"/api/control/requests/{requestno}/reject", user, json={"reason": "x"}).status_code == 403, user
    assert api.post(f"/api/control/requests/{requestno}/approve", T02_MASTER).status_code in (403, 404)
    # 취소: 본인만
    for user in (other, APPROVER, ADMIN):
        assert api.post(f"/api/control/requests/{requestno}/cancel", user).status_code == 400, user
    # 목록: 승인함에 보이고(승인자 · 관리자), 요청자의 내 요청에 보이고, 다른 직원의 내 요청에는 없음
    inbox = ok(api.get("/api/control/requests", APPROVER, params={"scope": "inbox", "status": "PENDING"}))["items"]
    assert requestno in [r["requestno"] for r in inbox]
    # 결재선 밖 승인 통제 권한자: 결재함엔 없고(본인 결재선만), 진행 문서(admin_pending)에서 본다
    inbox_admin = ok(api.get("/api/control/requests", ADMIN, params={"scope": "inbox", "status": "PENDING"}))["items"]
    assert requestno not in [r["requestno"] for r in inbox_admin]
    assert requestno in [d["docno"] for d in ok(api.get("/api/control/admin/pending", ADMIN, params={"page_size": 200}))["docs"]]
    mine = ok(api.get("/api/control/requests", requester, params={"scope": "mine"}))["items"]
    assert requestno in [r["requestno"] for r in mine]
    others = ok(api.get("/api/control/requests", other, params={"scope": "mine"}))["items"]
    assert requestno not in [r["requestno"] for r in others]
    assert api.get("/api/control/requests", requester, params={"scope": "inbox"}).status_code == 403
    # 대기 중엔 상세에서 버튼: 승인자만 승인 · 반려, 요청자만 취소
    detail = ok(api.get(f"/api/control/requests/{requestno}", APPROVER))
    assert detail["can_approve"] and detail["can_reject"] and not detail["can_cancel"]
    detail = ok(api.get(f"/api/control/requests/{requestno}", requester))
    assert detail["can_cancel"] and not detail["can_approve"]


def approve(api, requestno):
    body = ok(api.post(f"/api/control/requests/{requestno}/approve", APPROVER))
    row = req_row(requestno)
    assert row["status"] == "APPROVED" and row["decided_by"] == APPROVER and row["reservations"] == [], row
    assert api.post(f"/api/control/requests/{requestno}/approve", APPROVER).status_code == 400   # 두 번 승인 X
    assert api.post(f"/api/control/requests/{requestno}/cancel", REQ).status_code == 400          # 처리 뒤 취소 X
    return body.get("result_no")


def reject(api, requestno, reason="테스트 반려"):
    assert api.post(f"/api/control/requests/{requestno}/reject", APPROVER, json={"reason": ""}).status_code == 422   # 사유 필수
    ok(api.post(f"/api/control/requests/{requestno}/reject", APPROVER, json={"reason": reason}))
    row = req_row(requestno)
    assert row["status"] == "REJECTED" and row["reject_reason"] == reason and row["reservations"] == []
    assert api.post(f"/api/control/requests/{requestno}/approve", APPROVER).status_code == 400


def cancel(api, requestno, user=REQ):
    ok(api.post(f"/api/control/requests/{requestno}/cancel", user))
    row = req_row(requestno)
    assert row["status"] == "CANCELED" and row["reservations"] == []
    assert api.post(f"/api/control/requests/{requestno}/approve", APPROVER).status_code == 400


def stock_inbound(api, date="2026-11-02", qty="10", weight="1000"):
    """통제를 거치지 않는 재고 (승인자 본인 저장 = 바로 저장)."""
    body = ok(api.put("/api/inbound-register/receipts", APPROVER, json=inbound_payload(date, lines=[inbound_line(qty=qty, weight=weight)])))
    assert not body.get("pending_approval"), body
    return body["receiptno"], lots_of(C, body["receiptno"])[0]


def customer_body(code, name, **kw):
    body = {"companyid": "", "companyname": "", "customercode": code, "customername": name, "tradetype": "매출처",
            "ownertype": "CORP", "useryn": "Y"}
    body.update(kw)
    return body


# ── 1) 권한 · 설정 ─────────────────────────────────────────────────────
def test_01_permissions_and_settings(api):
    # 통제 설정: 통제관리 권한자만 (승인자 · 일반 직원 X)
    for user in (REQ, APPROVER):
        assert api.get("/api/control/settings", user).status_code == 403
        settings(api, user=user, expect=403)
    # 켜진 대상에 결재선이 없으면 저장 불가 (저장 전체가 취소됨)
    body = settings(api, lines={t: [] for t in TARGETS}, expect=400)
    assert "결재선을 지정해 주세요" in body["detail"], body
    assert scalar("SELECT COUNT(*) FROM control_line01t WHERE companyid = %s", (C,)) == 0
    assert scalar("SELECT COUNT(*) FROM control_policy01t WHERE companyid = %s", (C,)) == 0, "실패한 저장은 정책도 남지 않음"
    # 여신 통제만 켜도 매출 결재선 필요
    assert "여신" in settings(api, policies=[{"target": t} for t in TARGETS], lines={}, credit_on=True, expect=400)["detail"]
    # 결재선 입력 검증: 같은 사람 두 번 · 다른 회사 직원 · 사용중지 · 없는 대상 · 10단계 초과
    settings(api, lines={"OUTBOUND": [APPROVER, APPROVER]}, expect=400)
    settings(api, lines={"OUTBOUND": [T02_MASTER]}, expect=400)
    settings(api, lines={"NOPE": [APPROVER]}, expect=400)
    settings(api, lines={"OUTBOUND": [APPROVER] * 11}, expect=400)
    data = settings(api)
    assert all([x["email"] for x in p["line"]] == [APPROVER] for p in data["policies"]), data["policies"]
    assert scalar("SELECT COUNT(*) FROM control_policy01t WHERE companyid = %s AND on_create = 'Y'", (C,)) == len(TARGETS)
    # 다른 회사 결재선에 영향 없음
    assert scalar("SELECT COUNT(*) FROM control_line01t WHERE approver = %s AND companyid <> %s", (APPROVER, C)) == 0

    # 요약 (메뉴 · 결재함 / 보낸문서함 통제 갈래가 쓰는 값)
    s = ok(api.get("/api/control/summary", REQ))
    assert (s["active"], s["can_manage"], s["is_approver"]) == (True, False, False), s
    s = ok(api.get("/api/control/summary", APPROVER))
    assert (s["active"], s["can_manage"], s["is_approver"]) == (True, False, True), s
    s = ok(api.get("/api/control/summary", ADMIN))
    assert (s["active"], s["can_manage"], s["is_approver"]) == (True, True, False), s
    # 승인함 목록: 승인자 · 관리자 O, 일반 직원 X / 내 요청: 모두 O
    assert api.get("/api/control/requests", APPROVER, params={"scope": "inbox"}).status_code == 200
    assert api.get("/api/control/requests", ADMIN, params={"scope": "inbox"}).status_code == 200
    assert api.get("/api/control/requests", REQ, params={"scope": "inbox"}).status_code == 403
    for user in (REQ, REQ2, APPROVER, ADMIN):
        assert api.get("/api/control/requests", user, params={"scope": "mine"}).status_code == 200
    # 전자결재 권한이 없는 직원: 전자결재 API 는 막힘 (결재함은 통제 갈래만 열림) — 이 확인 동안만 REQ 의 대기결재함 권한을 끈다
    execute("UPDATE usermenupermission01t SET useyn = 'N' WHERE companyid = %s AND useremail = %s AND menuid = 'EAPPROVAL_INBOX'", (C, REQ))
    security.invalidate_all_access_cache()
    try:
        assert api.get("/api/eapproval/docs", REQ, params={"box": "todo"}).status_code == 403
    finally:
        execute("UPDATE usermenupermission01t SET useyn = 'Y' WHERE companyid = %s AND useremail = %s AND menuid = 'EAPPROVAL_INBOX'", (C, REQ))
        security.invalidate_all_access_cache()
    assert api.get("/api/eapproval/docs", ADMIN, params={"box": "todo"}).status_code == 200


# ── 2) 거래처: 등록 · 수정 ──────────────────────────────────────────────
def test_02_customer_create_update(api):
    before = biz()
    rq = pending(ok(api.post("/api/create", REQ, json=customer_body("N001", "신규거래처"))))
    assert biz() == before and not rows("SELECT 1 FROM customer01t WHERE companyid = %s AND customercode = 'N001'", (C,))
    check_request_permissions(api, rq)
    approve(api, rq)
    assert one("SELECT customername FROM customer01t WHERE companyid = %s AND customercode = 'N001'", (C,))["customername"] == "신규거래처"

    # 수정 → 반려하면 그대로, 다시 요청 → 승인하면 반영
    rq = pending(ok(api.post("/api/update", REQ, json=customer_body("N001", "신규거래처", ceoname="홍길동"))))
    # 대기 중엔 누구도 그 거래처를 다시 고칠 수 없음 (승인자 포함)
    assert api.post("/api/update", APPROVER, json=customer_body("N001", "신규거래처", ceoname="다른값")).status_code in (400, 409)
    reject(api, rq)
    assert (one("SELECT ceoname FROM customer01t WHERE companyid = %s AND customercode = 'N001'", (C,))["ceoname"] or "") == ""
    rq = pending(ok(api.post("/api/update", REQ, json=customer_body("N001", "신규거래처", ceoname="홍길동"))))
    approve(api, rq)
    assert one("SELECT ceoname FROM customer01t WHERE companyid = %s AND customercode = 'N001'", (C,))["ceoname"] == "홍길동"
    # 바뀐 게 없는 수정은 승인 없이 저장
    body = ok(api.post("/api/update", REQ, json=customer_body("N001", "신규거래처", ceoname="홍길동")))
    assert not body.get("pending_approval"), body
    # 등록 → 취소
    rq = pending(ok(api.post("/api/create", REQ, json=customer_body("N002", "취소거래처"))))
    cancel(api, rq)
    assert not rows("SELECT 1 FROM customer01t WHERE companyid = %s AND customercode = 'N002'", (C,))


# ── 3) 매입: 등록 · 수정 · 담당자 · 삭제 ─────────────────────────────────
def test_03_inbound_create_update_delete(api):
    before = biz()
    rq = pending(ok(api.put("/api/inbound-register/receipts", REQ, json=inbound_payload("2026-11-03", lines=[inbound_line(qty="5", weight="500")]))))
    assert biz() == before, "요청만, 매입 · 재고는 승인 후"
    check_request_permissions(api, rq)
    inno = approve(api, rq)
    assert one("SELECT created_by FROM inbound01t WHERE companyid = %s AND receiptno = %s", (C, inno))["created_by"] == REQ
    assert lots_of(C, inno), "승인하면 재고 생김"
    assert_consistent(C, "inbound create approved")

    # 저장된 매입은 다시 저장(수정) 불가 (통제와 무관한 업무 규칙) → 요청도 생기지 않음
    count = scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s", (C,))
    response = api.put("/api/inbound-register/receipts", REQ,
                       json={**inbound_payload("2026-11-03", lines=[inbound_line(qty="5", weight="600")]), "is_new": False, "receiptno": inno})
    assert response.status_code == 400 and scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s", (C,)) == count

    # 매입 수정 = 담당자 변경 → 반려하면 그대로, 다시 요청 → 승인하면 반영
    rq = pending(ok(api.patch(f"/api/inbound-register/receipts/{inno}/manager", REQ, json={"manager": "새담당"})))
    check_request_permissions(api, rq)
    doc = ok(api.get(f"/api/inbound-register/receipts/{inno}", REQ))["receipt"]
    assert doc["delete_lock_label"] == "승인 대기 · 수정 불가" and rq in (doc["edit_lock"] or ""), doc   # 화면: 담당자 칸 잠금
    # 대기 중엔 누구도(승인자도) 담당자를 바꾸거나 새 요청을 만들 수 없다
    count = scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s", (C,))
    response = api.patch(f"/api/inbound-register/receipts/{inno}/manager", APPROVER, json={"manager": "끼어들기"})
    assert response.status_code == 400 and rq in response.text
    assert scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s", (C,)) == count
    assert (one("SELECT manager FROM inbound01t WHERE companyid = %s AND receiptno = %s", (C, inno))["manager"] or "") != "끼어들기"
    reject(api, rq)
    assert ok(api.get(f"/api/inbound-register/receipts/{inno}", REQ))["receipt"]["edit_lock"] is None   # 반려되면 다시 열림
    assert (one("SELECT manager FROM inbound01t WHERE companyid = %s AND receiptno = %s", (C, inno))["manager"] or "") != "새담당"
    approve(api, pending(ok(api.patch(f"/api/inbound-register/receipts/{inno}/manager", REQ, json={"manager": "새담당"}))))
    assert one("SELECT manager FROM inbound01t WHERE companyid = %s AND receiptno = %s", (C, inno))["manager"] == "새담당"

    # 삭제 → 대기 중엔 그 매입 재고를 못 씀 → 승인하면 삭제
    rq = pending(ok(api.delete(f"/api/inbound-register/receipts/{inno}", REQ)))
    check_request_permissions(api, rq)
    lot_key = lots_of(C, inno)[0]
    assert api.post("/api/outbound-register/receipts", APPROVER, json=outbound_payload("2026-11-05", [outbound_line(lot_key, 1, 100)])).status_code == 400
    approve(api, rq)
    assert not rows("SELECT 1 FROM inbound01t WHERE companyid = %s AND receiptno = %s", (C, inno))
    assert_consistent(C, "inbound delete approved")


# ── 4) 매출: 등록 · 수정 · 단가수정 · 삭제 (재고 예약) ─────────────────────
def test_04_outbound_create_update_price_delete(api):
    inno, key = stock_inbound(api)
    rq = pending(ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 6, 600)]))))
    assert req_row(rq)["reservations"], "매출 요청은 재고를 예약"
    # 예약분은 다른 사람이 못 씀 (남은 4 초과 X)
    assert api.post("/api/outbound-register/receipts", APPROVER, json=outbound_payload("2026-11-05", [outbound_line(key, 5, 500)])).status_code == 400
    check_request_permissions(api, rq)
    outno = approve(api, rq)
    assert scalar("SELECT SUM(qty) FROM outbound02t WHERE companyid = %s AND receiptno = %s", (C, outno)) == D(6)
    assert_consistent(C, "outbound create approved")

    # 수정 (6 → 7)
    rq = pending(ok(api.put("/api/outbound-register/receipts", REQ,
                            json=outbound_payload("2026-11-05", [outbound_line(key, 7, 700)], receiptno=outno, is_new=False))))
    check_request_permissions(api, rq)
    approve(api, rq)
    assert scalar("SELECT SUM(qty) FROM outbound02t WHERE companyid = %s AND receiptno = %s", (C, outno)) == D(7)
    assert_consistent(C, "outbound update approved")

    # 단가 수정 → 승인
    rq = pending(ok(api.patch(f"/api/outbound-register/receipts/{outno}/sales-fields", REQ, json={"prices": [{"lineno": 1, "unitprice": "1700"}]})))
    check_request_permissions(api, rq)
    approve(api, rq)
    assert one("SELECT unitprice FROM outbound02t WHERE companyid = %s AND receiptno = %s", (C, outno))["unitprice"] == D(1700)
    assert_consistent(C, "outbound price approved")

    # 삭제 → 반려 → 다시 → 승인
    rq = pending(ok(api.delete(f"/api/outbound-register/receipts/{outno}", REQ)))
    check_request_permissions(api, rq)
    reject(api, rq)
    assert rows("SELECT 1 FROM outbound01t WHERE companyid = %s AND receiptno = %s", (C, outno))
    approve(api, pending(ok(api.delete(f"/api/outbound-register/receipts/{outno}", REQ))))
    assert not rows("SELECT 1 FROM outbound01t WHERE companyid = %s AND receiptno = %s", (C, outno))
    # 등록 → 취소 → 예약 풀려 10개 모두 사용 가능
    cancel(api, pending(ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-06", [outbound_line(key, 10, 1000)])))))
    out2 = ok(api.post("/api/outbound-register/receipts", APPROVER, json=outbound_payload("2026-11-06", [outbound_line(key, 10, 1000)])))["receiptno"]
    ok(api.delete(f"/api/outbound-register/receipts/{out2}", APPROVER))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}", APPROVER))
    assert_consistent(C, "outbound cleanup")


# ── 5) 반품: 매입반품 · 매출반품 등록 · 삭제 ─────────────────────────────
def _return(api, kind, orgno, user, qty, weight, date):
    return api.post(f"/api/{kind}/receipts", user, json={"receptdate": date, "orgreceiptno": orgno, "description": "", "manager": "",
                                                       "items": [{"orglineno": 1, "qty": str(qty), "weight": str(weight)}]})


def test_05_returns(api):
    inno, key = stock_inbound(api)
    # 매입반품 등록 → 승인 → 삭제 요청 → 승인
    rq = pending(ok(_return(api, "inbound-return", inno, REQ, 2, 200, "2026-11-04")))
    assert not rows("SELECT 1 FROM inboundreturn01t WHERE companyid = %s", (C,))
    check_request_permissions(api, rq)
    prno = approve(api, rq)
    assert rows("SELECT 1 FROM inboundreturn01t WHERE companyid = %s AND receiptno = %s", (C, prno))
    assert_consistent(C, "purchase return approved")
    rq = pending(ok(api.delete(f"/api/inbound-return/receipts/{prno}", REQ)))
    check_request_permissions(api, rq)
    approve(api, rq)
    assert not rows("SELECT 1 FROM inboundreturn01t WHERE companyid = %s AND receiptno = %s", (C, prno))
    # 매입반품 등록 → 반려
    reject(api, pending(ok(_return(api, "inbound-return", inno, REQ, 1, 100, "2026-11-04"))))
    # 매입반품 등록 요청이 대기 중이면 원 매입에 '승인 대기' 배지 · 승인자가 바로 지워도 거부 (예약 재고가 사라지지 않게)
    rq = pending(ok(_return(api, "inbound-return", inno, REQ, 1, 100, "2026-11-04")))
    doc = ok(api.get(f"/api/inbound-register/receipts/{inno}", APPROVER))["receipt"]
    assert doc["delete_lock_label"] == "승인 대기 · 삭제 불가" and doc["delete_lock_docs"][0]["nos"] == [rq], doc
    assert doc["edit_lock"] is None, "다른 전표 요청이 재고만 예약한 경우: 삭제만 막고 담당자는 바꿀 수 있다"
    response = api.delete(f"/api/inbound-register/receipts/{inno}", APPROVER)
    assert response.status_code == 409 and rq in response.text
    assert rows("SELECT 1 FROM inbound01t WHERE companyid = %s AND receiptno = %s", (C, inno))
    cancel(api, rq)
    assert not ok(api.get(f"/api/inbound-register/receipts/{inno}", APPROVER))["receipt"]["delete_lock_label"]

    # 매출반품: 원 매출은 승인자가 바로 저장
    outno = ok(api.post("/api/outbound-register/receipts", APPROVER, json=outbound_payload("2026-11-05", [outbound_line(key, 4, 400)])))["receiptno"]
    rq = pending(ok(_return(api, "outbound-return", outno, REQ, 1, 100, "2026-11-06")))
    check_request_permissions(api, rq)
    srno = approve(api, rq)
    assert rows("SELECT 1 FROM outboundreturn01t WHERE companyid = %s AND receiptno = %s", (C, srno))
    assert_consistent(C, "sales return approved")
    rq = pending(ok(api.delete(f"/api/outbound-return/receipts/{srno}", REQ)))
    check_request_permissions(api, rq)
    approve(api, rq)
    assert not rows("SELECT 1 FROM outboundreturn01t WHERE companyid = %s AND receiptno = %s", (C, srno))
    cancel(api, pending(ok(_return(api, "outbound-return", outno, REQ, 1, 100, "2026-11-06"))))
    ok(api.delete(f"/api/outbound-register/receipts/{outno}", APPROVER))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}", APPROVER))
    assert_consistent(C, "returns cleanup")


# ── 6) 수금/지급: 등록 · 수정 · 삭제 ────────────────────────────────────
def test_06_receipt_payment(api):
    rq = pending(ok(api.put(RP, REQ, json=rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", [cash(50000)]))))
    assert scalar("SELECT COUNT(*) FROM receiptpayment01t WHERE companyid = %s", (C,)) == 0
    check_request_permissions(api, rq)
    rpno = approve(api, rq)
    assert one("SELECT created_by FROM receiptpayment01t WHERE companyid = %s AND receiptno = %s", (C, rpno))["created_by"] == REQ
    rq = pending(ok(api.put(RP, REQ, json=rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", [cash(70000)], receiptno=rpno))))
    check_request_permissions(api, rq)
    approve(api, rq)
    assert scalar("SELECT SUM(cashamt) FROM receiptpayment02t WHERE companyid = %s AND receiptno = %s", (C, rpno)) == D(70000)
    rq = pending(ok(api.delete(f"{RP}/{rpno}", REQ)))
    check_request_permissions(api, rq)
    approve(api, rq)
    assert scalar("SELECT COUNT(*) FROM receiptpayment01t WHERE companyid = %s", (C,)) == 0
    reject(api, pending(ok(api.put(RP, REQ, json=rp_payload("2026-11-11", "PAYMENT", "V001", "매입처A", [cash(10000)])))))
    assert_consistent(C, "receipt/payment")


# ── 7) 금액 기준 · 승인자 본인 · 여신 통제 ───────────────────────────────
def test_07_amount_threshold_approver_and_credit(api):
    inno, key = stock_inbound(api)
    # 매출 등록: 100만원 이상만 승인 (그 밖 대상은 끔)
    settings(api, policies=[{"target": "OUTBOUND", "on_create": True, "create_min": 1_000_000}])
    small = ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 1, 100, unitprice="1000")])))
    assert not small.get("pending_approval"), "10만원 → 바로 저장"
    rq = pending(ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 2, 200, unitprice="10000")]))))
    assert req_row(rq)["amount"] == D(2_000_000)
    reject(api, rq)
    # 승인자 본인이 저장하면 통제 없이 바로 저장
    own = ok(api.post("/api/outbound-register/receipts", APPROVER, json=outbound_payload("2026-11-05", [outbound_line(key, 2, 200, unitprice="10000")])))
    assert not own.get("pending_approval")

    # 여신 통제: 매출 정책은 끄고 여신만 켬, 한도 30만원
    settings(api, policies=[{"target": t} for t in TARGETS], credit_on=True)
    execute("UPDATE customer01t SET creditlimit = 300000 WHERE companyid = %s AND customercode = 'C001'", (C,))
    body = ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-06", [outbound_line(key, 1, 100, unitprice="10000")])))
    assert body.get("pending_approval") and body["reason"] == "CREDIT", body
    check_request_permissions(api, body["requestno"])
    detail = ok(api.get(f"/api/control/requests/{body['requestno']}", APPROVER))
    assert detail["credit"] and "CREDIT" in (detail["reasons"] or [])
    approve(api, body["requestno"])
    # 한도 없는 거래처(C002)는 통과
    body = ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-06", [outbound_line(key, 1, 100, unitprice="10000")], customcode="C002")))
    assert not body.get("pending_approval"), body
    execute("UPDATE customer01t SET creditlimit = NULL WHERE companyid = %s", (C,))
    settings(api)   # 원래대로 (모두 켬)
    for r in rows("SELECT receiptno FROM outbound01t WHERE companyid = %s ORDER BY receiptno DESC", (C,)):
        ok(api.delete(f"/api/outbound-register/receipts/{r['receiptno']}", APPROVER))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}", APPROVER))
    assert_consistent(C, "threshold/credit cleanup")


# ── 8) 승인자를 모두 빼면 통제 없이 저장 · 회사 간 격리 ─────────────────
def test_08_no_line_and_isolation(api):
    # 정책은 켜 둔 채 결재선만 비우는 저장은 서버가 막는다 → 직접 지워 '결재선 없음' 상태를 만든다
    #  결재자가 없으면 통제 없이 바로 저장 (예전 '승인자 없음'과 같음)
    execute("DELETE FROM control_line01t WHERE companyid = %s AND target = 'CUSTOMER'", (C,))
    try:
        body = ok(api.post("/api/create", REQ, json=customer_body("N009", "결재선없음")))
        assert not body.get("pending_approval"), body
        assert rows("SELECT 1 FROM customer01t WHERE companyid = %s AND customercode = 'N009'", (C,))
        assert not rows("SELECT 1 FROM approval_request01t WHERE companyid = %s AND summary LIKE %s", (C, "%N009%"))
    finally:
        settings(api)
    # 다른 회사(T02) 관리자는 T04 요청 목록에 아무것도 안 보임
    rq = pending(ok(api.post("/api/create", REQ, json=customer_body("N010", "격리확인"))))
    for scope in ("inbox", "mine"):
        items = ok(api.get("/api/control/requests", T02_MASTER, params={"scope": scope}))["items"]
        assert rq not in [r["requestno"] for r in items]
    assert api.post(f"/api/control/requests/{rq}/cancel", T02_MASTER).status_code == 400
    cancel(api, rq)


# ── 9) 메뉴별 권한: 고객사 관리자는 자기 권한 · 자기 회사 직원 권한만 ────────
def test_09_menu_permission_scope(api):
    mine = [m["menuid"] for m in ok(api.get("/api/user-menu/permissions", ADMIN, params={"companyid": C, "useremail": ADMIN}))["items"] if m["granted"]]
    # 고객사 관리자(SUBMASTER) 자기 권한 변경 O (통제관리를 뺐다가 다시 넣음)
    ok(api.put("/api/user-menu/permissions", ADMIN, json={"companyid": C, "useremail": ADMIN, "menuids": [m for m in mine if m != "CONTROL_MANAGEMENT"]}))
    assert not rows("SELECT 1 FROM usermenupermission01t WHERE companyid = %s AND useremail = %s AND menuid = 'CONTROL_MANAGEMENT' AND useyn = 'Y'", (C, ADMIN))
    ok(api.put("/api/user-menu/permissions", ADMIN, json={"companyid": C, "useremail": ADMIN, "menuids": mine}))
    # 자기 회사 직원에게 통제관리 부여 → 그 직원이 통제 설정을 열 수 있음 → 다시 회수
    ok(api.put("/api/user-menu/permissions", ADMIN, json={"companyid": C, "useremail": REQ2, "menuids": WORK_MENUS + ["CONTROL_MANAGEMENT"]}))
    assert api.get("/api/control/settings", REQ2).status_code == 200
    ok(api.put("/api/user-menu/permissions", ADMIN, json={"companyid": C, "useremail": REQ2, "menuids": WORK_MENUS}))
    assert api.get("/api/control/settings", REQ2).status_code == 403
    # 다른 회사 직원 X, 모스코 전용 메뉴 X, 메뉴권한관리 없는 직원 X
    assert api.put("/api/user-menu/permissions", ADMIN, json={"companyid": "T02", "useremail": T02_MASTER, "menuids": ["HOME"]}).status_code == 403
    assert api.get("/api/user-menu/companies", ADMIN).json()["items"] == [{"companyid": C, "companyname": NAME, "company_status": "ACTIVE"}]
    assert api.put("/api/user-menu/permissions", ADMIN, json={"companyid": C, "useremail": REQ2, "menuids": ["COMPANY_REGISTRATION"]}).status_code == 409
    assert api.put("/api/user-menu/permissions", REQ, json={"companyid": C, "useremail": REQ, "menuids": ["HOME"]}).status_code == 403
    # 관리 메뉴(계정관리 · 메뉴권한관리)는 고객사 관리자에게 항상 켜져 있어, 자기 메뉴를 다 빼도 잠기지 않는다
    ok(api.put("/api/user-menu/permissions", ADMIN, json={"companyid": C, "useremail": ADMIN, "menuids": ["HOME"]}))
    assert {"USER_MENU_PERMISSION", "COMPANY_USER_MANAGEMENT"} <= set(ok(api.get("/api/user-menu/mine", ADMIN))["menuids"])
    ok(api.put("/api/user-menu/permissions", ADMIN, json={"companyid": C, "useremail": ADMIN, "menuids": mine}))


# ══ 다단계 결재선 (전자결재처럼 1차 → 2차 순서대로) ══════════════════════════
def steps_of(requestno):
    return [(s["step"], s["approver"], s["status"]) for s in sorted(req_row(requestno)["steps"], key=lambda s: s["step"])]


def my_turn(api, user):
    return ok(api.get("/api/control/summary", user))["my_turn"]


def approve_all(api, requestno):
    """남은 단계를 차례대로 모두 승인 (정리용)."""
    while req_row(requestno)["status"] == "PENDING":
        row = req_row(requestno)
        who = next(s["approver"] for s in row["steps"] if s["step"] == row["current_step"])
        ok(api.post(f"/api/control/requests/{requestno}/approve", who))
    return req_row(requestno)["result_no"]


@pytest.fixture
def two_step(api):
    """매출 · 거래처 결재선 = APPROVER → APPROVER2 (나머지는 APPROVER 1단계)."""
    settings(api, lines={**{t: [APPROVER] for t in TARGETS}, "OUTBOUND": [APPROVER, APPROVER2], "CUSTOMER": [APPROVER, APPROVER2]})
    yield
    settings(api)


# ── 10) 2단계 승인: 차례 · 권한 · 중간 상태 · 마지막 단계에서만 저장 ─────────
def test_10_two_step_approve_in_order(api, two_step):
    inno, key = stock_inbound(api)
    rq = pending(ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 3, 300)]))))
    assert steps_of(rq) == [(1, APPROVER, "WAIT"), (2, APPROVER2, "WAIT")] and req_row(rq)["current_step"] == 1
    # 2차는 1차 전에 승인 · 반려 불가 (차례 아님), 관리자 · 다른 직원도 불가
    for user in (APPROVER2, ADMIN, REQ, REQ2):
        assert api.post(f"/api/control/requests/{rq}/approve", user).status_code == 403, user
        assert api.post(f"/api/control/requests/{rq}/reject", user, json={"reason": "x"}).status_code == 403, user
    # 2차도 상세 · 승인함에서 볼 수 있음 (결재선에 있음), 버튼은 아직 없음
    d2 = ok(api.get(f"/api/control/requests/{rq}", APPROVER2))
    assert not d2["can_approve"] and d2["my_step"] == 2 and d2["step_total"] == 2 and d2["step_done"] == 0
    assert rq in [r["requestno"] for r in ok(api.get("/api/control/requests", APPROVER2, params={"scope": "inbox"}))["items"]]
    assert api.get(f"/api/control/requests/{rq}", REQ2).status_code == 403
    # 알림 숫자: 지금 차례인 사람만
    assert my_turn(api, APPROVER) == 1 and my_turn(api, APPROVER2) == 0

    # 1차 승인 (의견) → 아직 대기, 저장 없음, 예약 유지, 2차 차례
    body = ok(api.post(f"/api/control/requests/{rq}/approve", APPROVER, json={"comment": "1차 확인"}))
    assert body["status"] == "PENDING" and body["next_step"] == 2 and body["result_no"] is None
    row = req_row(rq)
    assert row["status"] == "PENDING" and row["current_step"] == 2 and row["reservations"]
    assert row["steps"][0]["comment"] == "1차 확인" and row["steps"][0]["acted_by"] == APPROVER
    assert scalar("SELECT COUNT(*) FROM outbound01t WHERE companyid = %s", (C,)) == 0, "중간 단계 승인으로는 저장 안 됨"
    assert my_turn(api, APPROVER) == 0 and my_turn(api, APPROVER2) == 1
    # 1차는 다시 승인 불가, 요청자는 이제 취소 불가 (결재 진행됨)
    assert api.post(f"/api/control/requests/{rq}/approve", APPROVER).status_code == 403
    response = api.post(f"/api/control/requests/{rq}/cancel", REQ)
    assert response.status_code == 400 and "결재가 진행" in response.json()["detail"]
    assert not ok(api.get(f"/api/control/requests/{rq}", REQ))["can_cancel"]
    # 대기 중엔 예약분을 다른 곳에서 못 씀 (10 중 3 예약 → 8 은 불가). APPROVER2 는 결재선 2차 → 본인 빼면 1차 남아 요청이 되므로
    # 재고 부족 검사는 요청 전에 걸리는지 확인 (400)
    assert api.post("/api/outbound-register/receipts", APPROVER2, json=outbound_payload("2026-11-05", [outbound_line(key, 8, 800)])).status_code == 400
    # 월마감 불가 (대기 요청)
    assert api.post("/api/month-close/close", ADMIN, json={"month": "2026-11"}).status_code == 409

    # 2차 승인 → 저장 (작성자는 요청자), 결재 진행 완료
    body = ok(api.post(f"/api/control/requests/{rq}/approve", APPROVER2))
    assert body["status"] == "APPROVED" and body["result_no"]
    row = req_row(rq)
    assert row["status"] == "APPROVED" and row["current_step"] is None and row["decided_by"] == APPROVER2 and row["reservations"] == []
    assert steps_of(rq) == [(1, APPROVER, "APPROVED"), (2, APPROVER2, "APPROVED")]
    assert one("SELECT created_by FROM outbound01t WHERE companyid = %s AND receiptno = %s", (C, body["result_no"]))["created_by"] == REQ
    d = ok(api.get(f"/api/control/requests/{rq}", REQ))
    assert d["step_done"] == 2 and not d["can_cancel"] and not d["can_approve"]
    assert_consistent(C, "two-step approved")
    approve_all(api, pending(ok(api.delete(f"/api/outbound-register/receipts/{body['result_no']}", REQ))))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}", APPROVER))
    assert_consistent(C, "two-step cleanup")


# ── 11) 2단계 반려: 1차 반려 · 2차 반려 → 저장 없음, 예약 해제 ────────────────
def test_11_two_step_reject_at_each_step(api, two_step):
    inno, key = stock_inbound(api)
    # 1차 반려 → 끝 (2차는 대기로 남음, 더 결재 불가)
    rq = pending(ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 3, 300)]))))
    ok(api.post(f"/api/control/requests/{rq}/reject", APPROVER, json={"reason": "1차 반려"}))
    assert steps_of(rq) == [(1, APPROVER, "REJECTED"), (2, APPROVER2, "WAIT")]
    assert req_row(rq)["status"] == "REJECTED" and req_row(rq)["reservations"] == [] and req_row(rq)["current_step"] is None
    assert api.post(f"/api/control/requests/{rq}/approve", APPROVER2).status_code == 400
    # 1차 승인 → 2차 반려 → 끝, 저장 없음
    rq = pending(ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 3, 300)]))))
    ok(api.post(f"/api/control/requests/{rq}/approve", APPROVER))
    ok(api.post(f"/api/control/requests/{rq}/reject", APPROVER2, json={"reason": "2차 반려"}))
    row = req_row(rq)
    assert row["status"] == "REJECTED" and row["reject_reason"] == "2차 반려" and row["decided_by"] == APPROVER2 and row["reservations"] == []
    assert steps_of(rq) == [(1, APPROVER, "APPROVED"), (2, APPROVER2, "REJECTED")]
    assert scalar("SELECT COUNT(*) FROM outbound01t WHERE companyid = %s", (C,)) == 0
    # 예약이 풀려 10 모두 요청 가능. APPROVER 는 매출 결재선 1차 → 본인 단계를 빼면 2차(APPROVER2)가 남아 승인요청
    out = ok(api.post("/api/outbound-register/receipts", APPROVER, json=outbound_payload("2026-11-06", [outbound_line(key, 10, 1000)])))
    assert out.get("pending_approval") and steps_of(out["requestno"]) == [(1, APPROVER2, "WAIT")]
    cancel(api, out["requestno"], user=APPROVER)
    ok(api.delete(f"/api/inbound-register/receipts/{inno}", APPROVER))
    assert_consistent(C, "two-step rejected")


# ── 12) 요청자가 결재선에 있으면 자기 단계만 빠짐 · 본인만 있으면 바로 저장 ──────
def test_12_requester_in_line(api, two_step):
    # 2차(APPROVER2)가 요청 → 1차(APPROVER)만 남음
    rq = pending(ok(api.post("/api/create", APPROVER2, json=customer_body("L001", "2차요청"))))
    assert steps_of(rq) == [(1, APPROVER, "WAIT")]
    approve(api, rq)
    # 1차(APPROVER)가 요청 → 2차(APPROVER2)가 1단계로
    rq = pending(ok(api.post("/api/create", APPROVER, json=customer_body("L002", "1차요청"))))
    assert steps_of(rq) == [(1, APPROVER2, "WAIT")]
    ok(api.post(f"/api/control/requests/{rq}/approve", APPROVER2))
    assert rows("SELECT 1 FROM customer01t WHERE companyid = %s AND customercode = 'L002'", (C,))
    # 결재선이 본인뿐인 대상(수금: APPROVER 1단계) → 본인 저장은 바로 저장
    body = ok(api.put(RP, APPROVER, json=rp_payload("2026-11-10", "RECEIPT", "C001", "매출처A", [cash(1000)])))
    assert not body.get("pending_approval"), body
    ok(api.delete(f"{RP}/{body['receiptno']}", APPROVER))
    # 요청자를 결재선 중간에 둔 3단계: REQ 가 요청하면 REQ 단계가 빠지고 번호가 1, 2 로 다시 붙음
    settings(api, lines={**{t: [APPROVER] for t in TARGETS}, "CUSTOMER": [APPROVER, REQ, APPROVER2]})
    rq = pending(ok(api.post("/api/create", REQ, json=customer_body("L003", "중간요청자"))))
    assert steps_of(rq) == [(1, APPROVER, "WAIT"), (2, APPROVER2, "WAIT")]
    cancel(api, rq)
    # 3단계에서 REQ2 가 요청하면 REQ 가 2차 결재자 (결재선의 일반 직원도 결재 가능)
    rq = pending(ok(api.post("/api/create", REQ2, json=customer_body("L004", "3단계"))))
    assert steps_of(rq) == [(1, APPROVER, "WAIT"), (2, REQ, "WAIT"), (3, APPROVER2, "WAIT")]
    ok(api.post(f"/api/control/requests/{rq}/approve", APPROVER))
    ok(api.post(f"/api/control/requests/{rq}/approve", REQ))
    assert req_row(rq)["status"] == "PENDING" and req_row(rq)["current_step"] == 3
    ok(api.post(f"/api/control/requests/{rq}/approve", APPROVER2))
    assert req_row(rq)["status"] == "APPROVED" and rows("SELECT 1 FROM customer01t WHERE companyid = %s AND customercode = 'L004'", (C,))


# ── 13) 결재선을 바꿔도 진행 중인 요청은 그대로 (요청 때 복사) ───────────────
def test_13_line_snapshot(api, two_step):
    rq = pending(ok(api.post("/api/create", REQ, json=customer_body("S001", "스냅샷"))))
    settings(api, lines={**{t: [APPROVER] for t in TARGETS}, "CUSTOMER": [APPROVER2]})
    assert steps_of(rq) == [(1, APPROVER, "WAIT"), (2, APPROVER2, "WAIT")]
    ok(api.post(f"/api/control/requests/{rq}/approve", APPROVER))   # 새 결재선에서 빠졌어도 요청의 1차는 그대로 결재
    ok(api.post(f"/api/control/requests/{rq}/approve", APPROVER2))
    assert req_row(rq)["status"] == "APPROVED"
    # 새 요청은 새 결재선
    rq = pending(ok(api.post("/api/create", REQ, json=customer_body("S002", "새결재선"))))
    assert steps_of(rq) == [(1, APPROVER2, "WAIT")]
    cancel(api, rq)


# ── 14) 결재자 사용중지 · 관리자 결재자 변경 · 관리자 반려 ────────────────────
def test_14_inactive_approver_and_admin_actions(api, two_step):
    rq = pending(ok(api.post("/api/create", REQ, json=customer_body("A001", "멈춤"))))
    ok(api.post(f"/api/control/requests/{rq}/approve", APPROVER))
    execute("UPDATE user01t SET useyn = 'N' WHERE companyid = %s AND email = %s", (C, APPROVER2))
    try:
        # 대기 단계 결재자 사용중지 → 상세에 '결재 멈춤', 관리자만 결재자 변경 가능
        d = ok(api.get(f"/api/control/requests/{rq}", ADMIN))
        assert d["stalled"] and [s["problem"] for s in d["steps"]] == [None, "사용중지"]
        assert "can_admin" not in d, "관리 버튼 정보는 상세에 없음 (진행 문서에서만)"

        def change(user, step, who):
            return api.post(f"/api/control/requests/{rq}/change-approver", user, json={"step": step, "approver": who})
        assert change(REQ, 2, REQ2).status_code == 403            # 통제관리 권한 없음
        assert change(APPROVER, 2, REQ2).status_code == 403       # 결재자라도 관리자 아님
        assert change(ADMIN, 1, REQ2).status_code == 400          # 이미 결재한 단계
        assert change(ADMIN, 2, REQ).status_code == 400           # 요청자 본인
        assert change(ADMIN, 2, T02_MASTER).status_code == 400    # 다른 회사 직원
        assert change(ADMIN, 2, APPROVER2).status_code == 400     # 사용중지 직원
        assert change(ADMIN, 3, REQ2).status_code == 400          # 없는 단계
        ok(change(ADMIN, 2, REQ2))
        row = req_row(rq)
        assert row["steps"][1]["approver"] == REQ2 and row["steps"][1]["changed_by"] == ADMIN
        assert api.post(f"/api/control/requests/{rq}/approve", APPROVER2).status_code == 403
        ok(api.post(f"/api/control/requests/{rq}/approve", REQ2))
        assert req_row(rq)["status"] == "APPROVED"
        # 사용중지 직원은 결재선에 넣을 수 없음
        settings(api, lines={"CUSTOMER": [APPROVER2]}, expect=400)
        # 결재선 결재자가 사용중지 → 건너뛰지 않고 저장을 막음 (전자결재와 같은 규칙), 요청도 데이터도 안 생김
        settings(api, lines={**{t: [APPROVER] for t in TARGETS}, "CUSTOMER": [APPROVER]})
        execute("UPDATE user01t SET useyn = 'N' WHERE companyid = %s AND email = %s", (C, APPROVER))
        count = scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s", (C,))
        response = api.post("/api/create", REQ, json=customer_body("A002", "결재자없음"))
        assert response.status_code == 400 and "사용할 수 없는 계정" in response.json()["detail"], response.text
        assert not rows("SELECT 1 FROM customer01t WHERE companyid = %s AND customercode = 'A002'", (C,))
        assert scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s", (C,)) == count
    finally:
        execute("UPDATE user01t SET useyn = 'Y' WHERE companyid = %s AND email IN (%s, %s)", (C, APPROVER, APPROVER2))
    # 관리자 반려: 관리자만, 사유 필수, 지금 단계에 '관리자 반려'로 남음
    settings(api, lines={**{t: [APPROVER] for t in TARGETS}, "CUSTOMER": [APPROVER, APPROVER2]})
    rq = pending(ok(api.post("/api/create", REQ, json=customer_body("A003", "관리자반려"))))
    assert api.post(f"/api/control/requests/{rq}/force-reject", APPROVER, json={"reason": "x"}).status_code == 403
    assert api.post(f"/api/control/requests/{rq}/force-reject", ADMIN, json={"reason": ""}).status_code == 422
    ok(api.post(f"/api/control/requests/{rq}/force-reject", ADMIN, json={"reason": "중복 요청"}))
    row = req_row(rq)
    assert row["status"] == "REJECTED" and row["decided_by"] == ADMIN and row["reject_reason"] == "[관리자 반려 · t04.admin] 중복 요청"
    assert row["steps"][0]["status"] == "REJECTED" and row["steps"][0]["acted_by"] == ADMIN
    assert api.post(f"/api/control/requests/{rq}/force-reject", ADMIN, json={"reason": "again"}).status_code == 400


# ── 15) 중간 단계 뒤 내용 변경 · 같은 단계 동시 승인 ─────────────────────────
def test_15_fingerprint_and_concurrency(api, two_step):
    from test_60_concurrency_rounding import run_parallel

    inno, key = stock_inbound(api)   # 매입 결재선이 APPROVER 1단계일 때 바로 저장
    settings(api, lines={**{t: [APPROVER] for t in TARGETS}, "INBOUND": [APPROVER, APPROVER2], "OUTBOUND": [APPROVER, APPROVER2]})
    rq = pending(ok(api.delete(f"/api/inbound-register/receipts/{inno}", REQ)))
    ok(api.post(f"/api/control/requests/{rq}/approve", APPROVER))
    # 1차 승인 뒤 다른 경로로 전표가 바뀌면 2차 승인 거부 (대기로 남고 실패 사유, 단계도 그대로)
    execute("UPDATE inbound01t SET description = 'changed' WHERE companyid = %s AND receiptno = %s", (C, inno))
    response = api.post(f"/api/control/requests/{rq}/approve", APPROVER2)
    assert response.status_code == 400 and req_row(rq)["status"] == "PENDING" and req_row(rq)["last_error"]
    assert req_row(rq)["current_step"] == 2 and req_row(rq)["steps"][1]["status"] == "WAIT"
    ok(api.post(f"/api/control/requests/{rq}/reject", APPROVER2, json={"reason": "변경됨"}))
    # 같은 단계 동시 승인 → 한 번만
    rq = pending(ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-05", [outbound_line(key, 2, 200)]))))
    codes = [getattr(r, "status_code", r) for r in run_parallel([lambda: api.post(f"/api/control/requests/{rq}/approve", APPROVER) for _ in range(3)])]
    assert codes.count(200) == 1 and all(c in (200, 403) for c in codes), codes
    assert req_row(rq)["current_step"] == 2
    codes = [getattr(r, "status_code", r) for r in run_parallel([lambda: api.post(f"/api/control/requests/{rq}/approve", APPROVER2) for _ in range(3)])]
    assert codes.count(200) == 1 and all(c in (200, 400, 403) for c in codes), codes
    assert scalar("SELECT COUNT(*) FROM outbound01t WHERE companyid = %s", (C,)) == 1
    assert_consistent(C, "concurrent two-step")
    approve_all(api, pending(ok(api.delete(f"/api/outbound-register/receipts/{req_row(rq)['result_no']}", REQ))))
    approve_all(api, pending(ok(api.delete(f"/api/inbound-register/receipts/{inno}", REQ))))
    assert_consistent(C, "fingerprint cleanup")


# ── 16) 여신 초과: 대상 결재선이 없으면 매출 결재선 · 승인함 정렬 · 알림 ─────────
def test_16_credit_line_and_inbox(api, two_step):
    inno, key = stock_inbound(api)
    # 여신만 켜고(매출 · 반품 정책 끔) 매출 결재선 2단계
    settings(api, policies=[{"target": t} for t in TARGETS], lines={"OUTBOUND": [APPROVER, APPROVER2]}, credit_on=True)
    execute("UPDATE customer01t SET creditlimit = 100000 WHERE companyid = %s AND customercode = 'C001'", (C,))
    srno = outno = None
    try:
        body = ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-06", [outbound_line(key, 1, 100, unitprice="10000")])))
        assert body.get("pending_approval") and body["reason"] == "CREDIT"
        assert steps_of(body["requestno"]) == [(1, APPROVER, "WAIT"), (2, APPROVER2, "WAIT")]
        ok(api.post(f"/api/control/requests/{body['requestno']}/reject", APPROVER, json={"reason": "예약 해제"}))   # 같은 재고를 아래에서 씀
        # 매출반품 삭제(미수 증가)도 여신 검사 — 매출반품 결재선이 비어 있으면 매출 결재선
        execute("UPDATE customer01t SET creditlimit = NULL WHERE companyid = %s", (C,))
        outno = ok(api.post("/api/outbound-register/receipts", REQ, json=outbound_payload("2026-11-06", [outbound_line(key, 2, 200, unitprice="1000")])))["receiptno"]
        srno = ok(api.post("/api/outbound-return/receipts", REQ, json={"receptdate": "2026-11-07", "orgreceiptno": outno, "description": "", "manager": "",
                                                                     "items": [{"orglineno": 1, "qty": "1", "weight": "100"}]}))["receiptno"]
        execute("DELETE FROM control_line01t WHERE companyid = %s AND target = 'OUTBOUND_RETURN'", (C,))
        execute("UPDATE customer01t SET creditlimit = 1 WHERE companyid = %s AND customercode = 'C001'", (C,))
        body = ok(api.delete(f"/api/outbound-return/receipts/{srno}", REQ))
        assert body.get("pending_approval") and body["reason"] == "CREDIT", body
        assert steps_of(body["requestno"]) == [(1, APPROVER, "WAIT"), (2, APPROVER2, "WAIT")]
        # 승인함: APPROVER 는 내 차례가 위로
        items = ok(api.get("/api/control/requests", APPROVER, params={"scope": "inbox"}))["items"]
        assert items[0]["my_turn"] and items[0]["requestno"] == body["requestno"] and not any(i["my_turn"] for i in items[1:])
        s = ok(api.get("/api/control/summary", APPROVER))
        assert s["my_turn"] == 1 and s["pending"] == 1 and sum(1 for i in s["items"] if i["my_turn"]) == 1   # 알림엔 본인 요청 결과도 함께
        s2 = ok(api.get("/api/control/summary", APPROVER2))
        assert s2["is_approver"] and s2["my_turn"] == 0 and s2["pending"] == 0
        sa = ok(api.get("/api/control/summary", ADMIN))   # 결재선 밖 관리자: 대기 전체
        assert not sa["is_approver"] and sa["pending"] == 0 and sa["pending_all"] >= 1, sa   # 결재선 밖 관리자: 알림 숫자 없음, 전체 건수만 (진행 문서용)
        for r in rows("SELECT requestno FROM approval_request01t WHERE companyid = %s AND status = 'PENDING'", (C,)):
            ok(api.post(f"/api/control/requests/{r['requestno']}/reject", APPROVER, json={"reason": "정리"}))
    finally:
        execute("UPDATE customer01t SET creditlimit = NULL WHERE companyid = %s", (C,))
        settings(api, policies=[{"target": t} for t in TARGETS], lines={t: [APPROVER] for t in TARGETS}, credit_on=False)
    if srno:
        ok(api.delete(f"/api/outbound-return/receipts/{srno}", REQ))
    if outno:
        ok(api.delete(f"/api/outbound-register/receipts/{outno}", REQ))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}", REQ))
    assert_consistent(C, "credit line cleanup")


# ── 17) 결재자 사용중지 경고 (계정관리) · 예전 승인자 테이블 삭제 ─────────────
def _account(api, email, useyn, confirm=False, user=ADMIN):
    body = {"companyid": C, "companyname": "", "original_email": email, "email": email,
            "username": email.split("@")[0][:20], "authority": "USER", "useyn": useyn, "password": ""}
    if confirm:
        body["confirm_approver_deactivate"] = True
    return api.put("/api/company-users", user, json=body)


def _useyn(email):
    return one("SELECT useyn FROM user01t WHERE companyid = %s AND email = %s", (C, email))["useyn"]


def _reactivate(api, email):
    """사용중지하면 접속(session_id)이 끊긴다 → 새 접속 번호로 되살리고 테스트 토큰도 새로 받게 한다
    (api 는 세션 전체에서 토큰을 기억하므로, 다른 테스트 파일의 같은 사용자도 새 토큰을 쓴다)."""
    import security
    sid = secrets.token_hex(16)
    fixtures_data.SESSIONS[email] = sid
    execute("UPDATE user01t SET useyn = 'Y', session_id = %s WHERE companyid = %s AND email = %s", (sid, C, email))
    security.invalidate_user_access_cache(C, email)
    api._tokens.pop(email, None)


def test_17_approver_deactivation_warning(api):
    # 결재선: 모든 대상에 APPROVER (통제 켜짐) → 사용중지하면 그 대상들 저장이 막힘 (건너뛰지 않음)
    settings(api, lines={**{t: [APPROVER] for t in TARGETS}, "OUTBOUND": [APPROVER, APPROVER2]})
    rq = pending(ok(api.post("/api/create", REQ, json=customer_body("W001", "경고대기"))))   # APPROVER 차례로 대기
    try:
        response = _account(api, APPROVER, "N")
        assert response.status_code == 409, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "APPROVER_DEACTIVATE" and "거래처등록" in detail["blocking"] and "매출등록" in detail["blocking"]
        text = " ".join(detail["items"])
        assert "저장이 막힙니다" in text and "통제 요청 1건" in text, detail["items"]
        assert _useyn(APPROVER) == "Y", "경고만 하고 바꾸지 않음"
        # 확인하면 사용중지
        ok(_account(api, APPROVER, "N", confirm=True))
        assert _useyn(APPROVER) == "N"
        # 실제로: 그 대상 저장이 막히고, 대기 요청은 '결재 멈춤'
        response = api.post("/api/create", REQ, json=customer_body("W002", "막힘"))
        assert response.status_code == 400 and "사용할 수 없는 계정" in response.json()["detail"], response.text
        assert ok(api.get(f"/api/control/requests/{rq}", ADMIN))["stalled"]
        # 다시 사용(경고 없음)
        ok(_account(api, APPROVER, "Y"))
    finally:
        _reactivate(api, APPROVER)
    # 결재자가 아닌 직원 사용중지는 경고 없이 바로
    ok(_account(api, REQ2, "N"))
    assert _useyn(REQ2) == "N"
    ok(_account(api, REQ2, "Y"))
    _reactivate(api, REQ2)
    # 통제가 켜진 결재선에 있으면 다른 결재자가 있어도 저장이 막힘 (blocking) — 건너뛰지 않으므로
    response = _account(api, APPROVER2, "N")
    assert response.status_code == 409 and response.json()["detail"]["blocking"] == ["매출등록"]
    # 통제가 꺼진 대상의 결재선에만 있으면 blocking 없이 안내만
    settings(api, policies=[{"target": t} for t in TARGETS], lines={**{t: [APPROVER] for t in TARGETS}, "OUTBOUND": [APPROVER, APPROVER2]})
    response = _account(api, APPROVER2, "N")
    assert response.status_code == 409 and response.json()["detail"]["blocking"] == []
    assert "꺼져 있는 통제" in " ".join(response.json()["detail"]["items"])
    assert _useyn(APPROVER2) == "Y"
    # 결재자에게도 계정관리 권한이 없으면 403 (경고보다 권한 먼저)
    assert _account(api, APPROVER2, "N", user=REQ).status_code == 403
    cancel(api, rq)
    settings(api)
    # 예전 승인자 테이블은 없음
    assert scalar("SELECT COUNT(*) FROM information_schema.tables WHERE table_name = 'control_approver01t'") == 0
    assert one("SELECT menuname FROM menucatalog01t WHERE menuid = 'CONTROL_MANAGEMENT'")["menuname"] == "결재설정(승인 통제)"


# ── 18) 결재설정 › 진행 문서 › [통제 승인]: 멈춘 요청이 위로, 결재자 변경 · 관리자 반려 ──
def test_18_admin_pending_list(api):
    import security
    settings(api, lines={**{t: [APPROVER] for t in TARGETS}, "CUSTOMER": [APPROVER, APPROVER2]})
    normal = pending(ok(api.post("/api/create", REQ, json=customer_body("Q001", "정상"))))
    stuck = pending(ok(api.post("/api/create", REQ, json=customer_body("Q002", "멈춤"))))
    later = pending(ok(api.post("/api/create", REQ2, json=customer_body("Q003", "멈춤예정"))))
    # 진행 문서는 통제관리 권한자만
    for user in (REQ, APPROVER, APPROVER2):
        assert api.get("/api/control/admin/pending", user).status_code == 403, user
    # stuck: 1차 승인 → 2차(APPROVER2) 차례, later: 1차(APPROVER) 차례. APPROVER2 사용중지 → stuck 은 멈춤, later 는 멈춤 예정
    ok(api.post(f"/api/control/requests/{stuck}/approve", APPROVER))
    execute("UPDATE user01t SET useyn = 'N' WHERE companyid = %s AND email = %s", (C, APPROVER2))
    security.invalidate_user_access_cache(C, APPROVER2)
    try:
        data = ok(api.get("/api/control/admin/pending", ADMIN))
        by_no = {d["docno"]: d for d in data["docs"]}
        assert data["docs"][0]["docno"] == stuck and data["blocked_total"] == 1, [d["docno"] for d in data["docs"]]
        assert by_no[stuck]["blocked"] and by_no[stuck]["current_name"] and by_no[stuck]["writer"] == REQ
        assert not by_no[later]["blocked"] and by_no[later]["warn"]
        assert not by_no[normal]["blocked"] and by_no[normal]["warn"], "2단계 결재선 모두 APPROVER2 를 포함"
        assert [s["problem"] for s in by_no[stuck]["steps"]] == ["", "사용 중지 계정"]
        assert APPROVER2 not in [a["email"] for a in data["approvers"]]
        assert by_no[stuck]["formname"] == "거래처 등록" and "멈춤" in by_no[stuck]["title"]
        # 조건: 구분 · 검색
        assert {d["docno"] for d in ok(api.get("/api/control/admin/pending", ADMIN, params={"target": "OUTBOUND"}))["docs"]} == set()
        assert [d["docno"] for d in ok(api.get("/api/control/admin/pending", ADMIN, params={"q": "멈춤예정"}))["docs"]] == [later]
        # 결재자 변경으로 풀기 → 진행 → 승인
        ok(api.post(f"/api/control/requests/{stuck}/change-approver", ADMIN, json={"step": 2, "approver": REQ2}))
        assert not next(d for d in ok(api.get("/api/control/admin/pending", ADMIN))["docs"] if d["docno"] == stuck)["blocked"]
        ok(api.post(f"/api/control/requests/{stuck}/approve", REQ2))
        assert req_row(stuck)["status"] == "APPROVED"
        # 관리자 반려 → 목록에서 빠짐
        ok(api.post(f"/api/control/requests/{later}/force-reject", ADMIN, json={"reason": "결재자 퇴사"}))
        assert later not in [d["docno"] for d in ok(api.get("/api/control/admin/pending", ADMIN))["docs"]]
    finally:
        execute("UPDATE user01t SET useyn = 'Y' WHERE companyid = %s AND email = %s", (C, APPROVER2))
        security.invalidate_user_access_cache(C, APPROVER2)
    ok(api.post(f"/api/control/requests/{normal}/reject", APPROVER, json={"reason": "정리"}))
    assert ok(api.get("/api/control/admin/pending", ADMIN))["total"] == 0
    settings(api)


# ── 19) 결재함 · 보낸문서함 한 목록 (결재 문서 + 통제 요청) ─────────────────
DOC_MENUS = ("EAPPROVAL", "EAPPROVAL_DRAFTS", "EAPPROVAL_MINE", "EAPPROVAL_INBOX", "EAPPROVAL_DONE", "EAPPROVAL_LEAVE")   # 결재 문서 화면 권한 (0028 부터 화면마다)


def _grant(email, menuid, on=True):
    import security
    execute("""INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby) VALUES (%s, %s, %s, %s, 'pytest')
               ON CONFLICT (companyid, useremail, menuid) DO UPDATE SET useyn = EXCLUDED.useyn""", (C, email, menuid, "Y" if on else "N"))
    security.invalidate_user_access_cache(C, email)


def _box(api, user, box, **params):
    return ok(api.get("/api/eapproval/box", user, params={"box": box, **params}))


def _keys(data):
    return [(row["kind"], row["no"]) for row in data["items"]]


def test_19_unified_box(api):
    # 앞 테스트가 남긴 대기 요청 정리 (관리자 반려) — 결재함 목록을 정확히 비교하려고
    for r in rows("SELECT requestno FROM approval_request01t WHERE companyid = %s AND status = 'PENDING'", (C,)):
        ok(api.post(f"/api/control/requests/{r['requestno']}/force-reject", ADMIN, json={"reason": "테스트 정리"}))
    for email in (APPROVER, APPROVER2, REQ):
        for menuid in DOC_MENUS:
            _grant(email, menuid)
    try:
        ok(api.put("/api/eapproval/admin", ADMIN, json={"forms": [{"formcode": "REPORT", "useyn": True, "line": [APPROVER]}]}))
        settings(api, lines={**{t: [APPROVER] for t in TARGETS}, "CUSTOMER": [APPROVER, APPROVER2]})
        report = {"title": "박스보고", "report_type": "WEEKLY", "done": "실적", "date_from": "2026-12-07", "date_to": "2026-12-08"}
        doc = ok(api.post("/api/eapproval/docs/submit", REQ, json={"formcode": "REPORT", "content": report}))["docno"]
        ctl = pending(ok(api.post("/api/create", REQ, json=customer_body("B001", "박스거래처"))))

        # 결재함 › 결재할: 결재선에 있는 것만, 두 종류가 한 목록에 (내 차례가 위로)
        data = _box(api, APPROVER, "todo")
        assert set(_keys(data)) == {("doc", doc), ("control", ctl)} and all(r["my_turn"] for r in data["items"]), data["items"]
        row = next(r for r in data["items"] if r["kind"] == "control")
        assert row["category"] == "승인통제 · 거래처 등록" and row["no"].startswith("CA-2026-") and "박스거래처" in row["title"] and row["step_total"] == 2 and row["status_label"] == "진행중"
        assert row["item"]["requestno"] == ctl, "상세용 원래 행"
        drow = next(r for r in data["items"] if r["kind"] == "doc")
        assert drow["category"] == "전자결재 · 업무보고서" and drow["no"].startswith("EA-2026-") and drow["title"] == "박스보고" and drow["item"]["docno"] == doc
        a2 = _box(api, APPROVER2, "todo")
        assert _keys(a2) == [("control", ctl)] and not a2["items"][0]["my_turn"] and a2["items"][0]["my_step"] == 2
        # 결재선 밖 통제관리 권한자: 결재함엔 없음 (회사 전체는 진행 문서), 알림 숫자도 없음
        assert _box(api, ADMIN, "todo")["total"] == 0
        s = ok(api.get("/api/control/summary", ADMIN))
        assert s["pending"] == 0 and s["pending_all"] >= 1 and not s["is_approver"]
        assert ctl in [d["docno"] for d in ok(api.get("/api/control/admin/pending", ADMIN))["docs"]]
        # 보낸문서함: 내가 올린 것만
        #  (앞 테스트의 처리 끝난 기록도 있으므로 진행중으로 좁혀 비교)
        assert set(_keys(_box(api, REQ, "mine", status="PENDING"))) == {("doc", doc), ("control", ctl)}
        assert _box(api, REQ2, "mine", status="PENDING")["total"] == 0 and _box(api, APPROVER, "mine", status="PENDING")["total"] == 0
        # 구분 거르기 · 검색 · 기간 · 페이지
        assert _keys(_box(api, APPROVER, "todo", category="DOC")) == [("doc", doc)]
        assert _keys(_box(api, APPROVER, "todo", category="DOC:REPORT")) == [("doc", doc)]
        assert _keys(_box(api, APPROVER, "todo", category="DOC:LEAVE")) == []
        assert _keys(_box(api, APPROVER, "todo", category="CONTROL")) == [("control", ctl)]
        assert _keys(_box(api, APPROVER, "todo", category="CONTROL:CUSTOMER")) == [("control", ctl)]
        assert _keys(_box(api, APPROVER, "todo", category="CONTROL:OUTBOUND")) == []
        assert api.get("/api/eapproval/box", APPROVER, params={"box": "todo", "category": "NOPE"}).status_code == 400
        assert api.get("/api/eapproval/box", APPROVER, params={"box": "nope"}).status_code == 422
        assert api.get("/api/eapproval/box", REQ, params={"box": "mine", "status": "NOPE"}).status_code == 400
        assert api.get("/api/eapproval/box", REQ, params={"box": "mine", "date_from": "2026-12-31", "date_to": "2026-12-01"}).status_code == 422
        assert _keys(_box(api, APPROVER, "todo", q="박스거래처")) == [("control", ctl)]
        assert _keys(_box(api, APPROVER, "todo", q="박스보고")) == [("doc", doc)]
        assert _keys(_box(api, APPROVER, "todo", q=ctl)) == [("control", ctl)]
        assert _box(api, REQ, "mine", date_from="2099-01-01")["total"] == 0
        p1, p2 = _box(api, REQ, "mine", status="PENDING", page_size=1), _box(api, REQ, "mine", status="PENDING", page_size=1, page=2)
        assert p1["total"] == 2 and len(p1["items"]) == 1 and len(p2["items"]) == 1 and p1["items"][0]["no"] != p2["items"][0]["no"]
        assert _box(api, REQ, "mine", status="PENDING", page_size=1, page=9)["total"] == 2
        # 보낸문서함 권한이 없으면 문서는 빠지고 통제만 (403 이 아님)
        _grant(REQ, "EAPPROVAL_MINE", False)
        assert _keys(_box(api, REQ, "mine", status="PENDING")) == [("control", ctl)]
        _grant(REQ, "EAPPROVAL_MINE", True)
        # 다른 회사: 아무것도 안 보임
        assert _box(api, T02_MASTER, "todo")["total"] == 0 and ctl not in [r["no"] for r in _box(api, T02_MASTER, "mine")["items"]]

        # 결재 → 결재한으로, 다음 결재자에게 차례
        ok(api.post(f"/api/eapproval/docs/{doc}/approve", APPROVER, json={"comment": ""}))
        ok(api.post(f"/api/control/requests/{ctl}/approve", APPROVER))
        assert _box(api, APPROVER, "todo")["total"] == 0
        assert {("doc", doc), ("control", ctl)} <= set(_keys(_box(api, APPROVER, "done", page_size=200)))
        assert _keys(_box(api, APPROVER, "done", q="박스")) and set(_keys(_box(api, APPROVER, "done", q="박스"))) == {("doc", doc), ("control", ctl)}
        assert _box(api, APPROVER2, "todo")["items"][0]["my_turn"]
        assert _box(api, APPROVER2, "done", q="박스거래처")["total"] == 0
        # 상태 거르기 (보낸문서함): 문서 완료 · 통제 진행중
        assert _keys(_box(api, REQ, "mine", status="APPROVED", category="DOC")) == [("doc", doc)]
        assert _keys(_box(api, REQ, "mine", status="PENDING")) == [("control", ctl)]
        mine_ctl = next(r for r in _box(api, REQ, "mine", status="PENDING")["items"] if r["kind"] == "control")
        assert mine_ctl["step_done"] == 1 and "approver2" in mine_ctl["current_approver_name"]
        # 관리자 반려는 결재자의 '결재한'에 들어가지 않음 (본인이 처리한 단계만)
        ok(api.post(f"/api/control/requests/{ctl}/force-reject", ADMIN, json={"reason": "정리"}))
        assert _box(api, APPROVER2, "done", q="박스거래처")["total"] == 0 and _box(api, APPROVER2, "todo")["total"] == 0
        assert _keys(_box(api, REQ, "mine", status="REJECTED", q="박스거래처")) == [("control", ctl)]
        # 취소한 요청은 '취소'로
        c2 = pending(ok(api.post("/api/create", REQ, json=customer_body("B002", "취소건"))))
        cancel(api, c2)
        assert _keys(_box(api, REQ, "mine", status="CANCELED", q="취소건")) == [("control", c2)]
        assert _box(api, REQ, "mine", status="CANCELED", category="DOC")["total"] == 0, "문서에는 취소가 없다"
    finally:
        for email in (APPROVER, APPROVER2, REQ):
            for menuid in DOC_MENUS:
                _grant(email, menuid, menuid in WORK_MENUS)   # 처음부터 있던 권한(대기결재함)은 남긴다
        settings(api)


# ── 20) 본인이 올린 요청의 결재자는 본인이 못 바꿈 (통제관리 권한자라도) ─────────
def test_20_cannot_reassign_own_request(api):
    settings(api, lines={**{t: [APPROVER] for t in TARGETS}})
    own = pending(ok(api.post("/api/create", ADMIN, json=customer_body("S901", "본인요청"))))   # ADMIN 은 결재선 밖 → 요청
    response = api.post(f"/api/control/requests/{own}/change-approver", ADMIN, json={"step": 1, "approver": REQ2})
    assert response.status_code == 403 and "본인이 요청한" in response.json()["detail"], response.text
    assert steps_of(own) == [(1, APPROVER, "WAIT")]
    # 본인 건은 관리자 반려도 X (결재가 진행된 건을 스스로 끝내지 못하게) → 아무도 결재 전이면 회수
    response = api.post(f"/api/control/requests/{own}/force-reject", ADMIN, json={"reason": "본인 정리"})
    assert response.status_code == 403 and "본인이 요청한" in response.json()["detail"], response.text
    # 관리자 본인을 남의 건 결재자로 넣기 X
    other = pending(ok(api.post("/api/create", REQ, json=customer_body("S902", "남의요청"))))
    response = api.post(f"/api/control/requests/{other}/change-approver", ADMIN, json={"step": 1, "approver": ADMIN})
    assert response.status_code == 400 and "본인을 결재자로" in response.json()["detail"], response.text
    cancel(api, other)
    cancel(api, own, user=ADMIN)
    settings(api)


# ── 21) 알림: 결재자여도 본인 요청의 결과(반려 등)를 받는다 ───────────────────
def test_21_bell_shows_own_results_for_approvers(api):
    settings(api, lines={**{t: [APPROVER] for t in TARGETS}, "CUSTOMER": [APPROVER2]})
    own = pending(ok(api.post("/api/create", APPROVER, json=customer_body("N701", "결재자본인요청"))))
    turn = pending(ok(api.post("/api/create", REQ, json=customer_body("N702", "내차례"))))
    ok(api.post(f"/api/control/requests/{own}/reject", APPROVER2, json={"reason": "반려"}))
    s = ok(api.get("/api/control/summary", APPROVER2))
    assert s["is_approver"] and turn in [i["requestno"] for i in s["items"] if i["my_turn"]]
    s = ok(api.get("/api/control/summary", APPROVER))
    mine = next(i for i in s["items"] if i["requestno"] == own)
    assert s["is_approver"] and mine["mine"] and mine["status"] == "REJECTED" and s["my_rejected"] >= 1
    ok(api.post(f"/api/control/requests/{turn}/reject", APPROVER2, json={"reason": "정리"}))
    settings(api)


def test_21b_bell_only_turns_and_results(api):
    # 알림: 내 차례 · 내 건의 반려 · 최종 승인만. 진행 중인 내 건 · 내가 회수한 건은 알리지 않는다
    settings(api, lines={**{t: [APPROVER] for t in TARGETS}})
    waiting = pending(ok(api.post("/api/create", REQ, json=customer_body("N711", "알림진행중"))))
    withdrawn = pending(ok(api.post("/api/create", REQ, json=customer_body("N712", "알림회수"))))
    done = pending(ok(api.post("/api/create", REQ, json=customer_body("N713", "알림승인"))))
    cancel(api, withdrawn)
    approve(api, done)
    items = {i["requestno"]: i for i in ok(api.get("/api/control/summary", REQ))["items"]}
    assert waiting not in items and withdrawn not in items, items.keys()
    assert items[done]["status"] == "APPROVED" and items[done]["mine"]
    # 결재자에게는 진행 중인 건이 내 차례로 보인다
    assert waiting in [i["requestno"] for i in ok(api.get("/api/control/summary", APPROVER))["items"] if i["my_turn"]]
    cancel(api, waiting)
    settings(api)


# ── 22) 거래처 다음 코드: 승인 대기 중인 등록 요청의 코드는 건너뛴다 ──────────────
def test_22_next_code_skips_pending_request_codes(api):
    settings(api, lines={**{t: [APPROVER] for t in TARGETS}})
    code = ok(api.get("/api/next-code", REQ))["customercode"]
    rq = pending(ok(api.post("/api/create", REQ, json=customer_body(code, "대기코드"))))
    following = ok(api.get("/api/next-code", REQ))["customercode"]
    assert following != code and int(following[5:]) == int(code[5:]) + 1, (code, following)
    # 다음 코드로는 바로 등록 · 요청이 된다 (대기 요청과 부딪히지 않음)
    ok(api.post("/api/create", APPROVER, json=customer_body(following, "다음코드")))
    cancel(api, rq)
    settings(api)
