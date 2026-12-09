"""12/08 인사 수정: 2027년 요율 · 보육수당 자녀별 비과세 · 소액부징수 · 직접 입력한 공제 유지 · 승인된 휴가 취소."""
import secrets

import pytest

import security
from helpers import execute, rows
from services.payroll import Payroll as payroll

C, OTHER = "PM1", "PM2"
ADM, EMP, SOLO, OUT = (f"pm.{n}@mosco-test.local" for n in ("adm", "emp", "solo", "out"))
MENUS = {ADM: ["PAYROLL", "EAPPROVAL_LEAVE_LEDGER", "EAPPROVAL_FORM", "EAPPROVAL_LEAVE_SETTING", "EAPPROVAL", "EAPPROVAL_MINE", "EAPPROVAL_INBOX", "EAPPROVAL_DONE", "EAPPROVAL_LEAVE"],
         EMP: ["EAPPROVAL", "EAPPROVAL_MINE", "EAPPROVAL_LEAVE"],
         SOLO: ["EAPPROVAL_LEAVE_LEDGER", "EAPPROVAL", "EAPPROVAL_MINE", "EAPPROVAL_LEAVE", "EAPPROVAL_INBOX"], OUT: ["EAPPROVAL_LEAVE_LEDGER", "PAYROLL"]}


def _cleanup():
    for c in (C, OTHER):
        for table in ("eappr_step01t", "eappr_doc01t", "eappr_line01t", "eappr_form01t", "eappr_leave01t", "pay_slip01t", "usermenupermission01t", "user01t", "company01t"):
            execute(f"DELETE FROM {table} WHERE companyid = %s", (c,))


@pytest.fixture
def call(api):
    _cleanup()
    sids = {}
    for c in (C, OTHER):
        execute("INSERT INTO company01t (companyid, companyname, company_status, licensed_seats, created_by) VALUES (%s, %s, 'ACTIVE', 50, 'pytest')", (c, c))
    for i, (email, menus) in enumerate(MENUS.items()):
        c, sids[email] = OTHER if email == OUT else C, secrets.token_hex(16)
        execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode, session_id, empno, hiredate)
                   VALUES (%s, %s, %s, 'x', 'USER', 'Y', %s, %s, %s, '2020-01-01')""", (c, email, email.split("@")[0], f"P{i}", sids[email], f"{i}"))
        for menuid in menus:
            execute("INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby) VALUES (%s, %s, %s, 'Y', 'pytest')", (c, email, menuid))
    security.invalidate_all_access_cache()

    def _call(method, actor, path, **kwargs):
        c = OTHER if actor == OUT else C
        token = security.create_access_token({"user_email": actor, "user_company": c, "home_company": c, "session_id": sids[actor]})
        return api.client.request(method, path, headers={"Authorization": f"Bearer {token}"}, **kwargs)

    yield _call
    _cleanup()
    security.invalidate_all_access_cache()


def test_rates_and_tax_rules():
    calc = payroll.calc_deductions
    d26, d27 = (calc(ym, {"pay_base": 3_000_000}) for ym in ("2026-12", "2027-01"))
    assert (d26["ded_pension"], d26["ded_health"], d26["ded_care"]) == (142_500, 107_850, 14_170)
    assert (d27["ded_pension"], d27["ded_health"], d27["ded_care"], d27["ded_employ"]) == (150_000, 107_850, 14_990, 27_000)
    care = {"pay_base": 3_000_000, "pay_childcare": 500_000, "childcare_cnt": 2}
    assert [payroll.taxable_pay({**care, "payym": ym}) for ym in ("2025-12", "2026-01")] == [3_300_000, 3_100_000]
    assert payroll.taxable_pay({**care, "childcare_cnt": 1, "payym": "2026-12"}) == 3_300_000
    for slip in ({"pay_base": 1_060_000, "tax_rate": 80}, {"pay_base": 2_280_000, "family_cnt": 2, "child_cnt": 1}):   # 830원 · 690원
        got = calc("2026-12", slip)
        assert (got["ded_income"], got["ded_local"]) == (0, 0), got
    assert calc("2026-12", {"pay_base": 1_060_000})["ded_income"] >= 1_000


def test_manual_deductions_kept_and_carried(call):
    def save(ym, slip):
        slip = {"pay_base": 3_000_000, **slip}
        auto = call("POST", ADM, "/api/payroll/calc", json={"payym": ym, "slip": slip}).json()
        r = call("PUT", ADM, "/api/payroll/slips", json={"payym": ym, "useremail": EMP, "paydate": f"{ym}-25", "slip": {**slip, **{f: auto[f] for f in payroll.DED_FIELDS}}})
        assert r.status_code == 200, r.text
        return auto

    def generated(ym):
        assert call("POST", ADM, "/api/payroll/generate", json={"payym": ym, "paydate": f"{ym}-25"}).status_code == 200
        return rows("SELECT * FROM pay_slip01t WHERE companyid = %s AND payym = %s AND useremail = %s", (C, ym, EMP))[0]

    manual = ["ded_pension", "ded_health", "ded_employ", "ded_income", "ded_etc", "엉뚱한칸"]
    auto = save("2026-10", {"ded_manual": manual, "ded_pension": 0, "ded_health": 100_000, "ded_employ": 9_000, "ded_income": 50_000, "pay_overtime": 500_000})
    # 직접 입력은 그대로, 장기요양 · 지방소득세는 따라간다
    assert (auto["ded_pension"], auto["ded_health"], auto["ded_care"], auto["ded_employ"], auto["ded_income"], auto["ded_local"]) == (0, 100_000, 13_140, 9_000, 50_000, 5_000)
    nov = generated("2026-11")   # 같은 해: 연금 0 · 건강 금액은 이어지고 고용 금액 · 소득세는 새로 계산
    assert (nov["ded_pension"], nov["ded_health"], nov["ded_employ"], nov["ded_income"]) == (0, 100_000, 27_000, 74_350)
    assert nov["ded_manual"] == ["ded_pension", "ded_health"]
    jan = generated("2027-01")   # 새해: 0원만 이어진다
    assert (jan["ded_pension"], jan["ded_health"], jan["ded_manual"]) == (0, 107_850, ["ded_pension"])
    call("DELETE", ADM, "/api/payroll/slips", params={"payym": "2027-01", "useremail": EMP})
    save("2026-11", {"ded_manual": [], "childcare_cnt": 2})   # [자동]으로 되돌리면 다음 달도 자동
    dec = generated("2026-12")
    assert (dec["ded_pension"], dec["ded_manual"], dec["childcare_cnt"]) == (142_500, [], 2)


def test_cancel_approved_leave(call):
    def line(*approvers):
        assert call("PUT", ADM, "/api/eapproval/admin", json={"forms": [{"formcode": "LEAVE", "useyn": True, "line": list(approvers)}],
                                                              "year": 2026, "leaves": [{"email": EMP, "granted": 15}]}).status_code == 200

    def submit(who):
        r = call("POST", who, "/api/eapproval/docs/submit", json={"formcode": "LEAVE", "content": {"kind": "ANNUAL", "date_from": "2026-12-10", "date_to": "2026-12-11", "reason": "사유"}})
        assert r.status_code == 200, r.text
        return r.json()["docno"]

    def cancel(who, docno, comment="출근"):
        return call("POST", who, f"/api/eapproval/leave-ledger/docs/{docno}/cancel", json={"comment": comment})

    left = lambda: call("GET", EMP, "/api/eapproval/my-leave", params={"year": 2026}).json()["current"]["remain"]   # noqa: E731
    line(ADM)
    docno = submit(EMP)
    assert cancel(ADM, docno).status_code == 400          # 아직 결재중
    assert call("POST", ADM, f"/api/eapproval/docs/{docno}/approve", json={}).status_code == 200
    assert left() == 13
    listed = call("GET", ADM, "/api/eapproval/leave-ledger/docs", params={"email": EMP, "year": 2026}).json()["items"]
    assert [i["docno"] for i in listed] == [docno] and "reason" not in listed[0]
    assert cancel(EMP, docno).status_code == 403 and cancel(OUT, docno).status_code == 404 and cancel(ADM, docno, " ").status_code == 400
    assert call("GET", OUT, "/api/eapproval/leave-ledger/docs", params={"email": EMP, "year": 2026}).json()["items"] == []
    assert cancel(ADM, docno).status_code == 200
    assert left() == 15 and cancel(ADM, docno).status_code == 400
    doc = call("GET", EMP, f"/api/eapproval/docs/{docno}").json()
    assert doc["status"] == "REJECTED" and [s["status"] for s in doc["steps"]] == ["APPROVED", "REJECTED"]   # 승인 기록은 남는다
    assert doc["steps"][1]["comment"] == "[승인 취소 · pm.adm] 출근"
    assert [d["docno"] for d in call("GET", EMP, "/api/eapproval/summary").json()["rejected_items"]] == [docno]
    docno = submit(EMP)                                     # 같은 날짜로 다시 신청할 수 있다
    # 본인 휴가: 다른 사람이 승인했으면 직접 취소 불가, 결재선이 본인뿐이면 가능
    own = submit(SOLO)
    call("POST", ADM, f"/api/eapproval/docs/{own}/approve", json={})
    assert cancel(SOLO, own).status_code == 403 and cancel(ADM, own).status_code == 200
    line(SOLO)
    assert cancel(SOLO, submit(SOLO)).status_code == 200
