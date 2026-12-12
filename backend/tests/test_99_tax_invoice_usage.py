"""세금계산서 이용현황 (모스코 전용 메뉴 TAX_INVOICE_USAGE, 12/06)

1) 집계 (12/12 결정, 충전금 장부 기준 · TaxInvoice.usage · 충전금내역과 같은 기준): 돈이 빠진 날(장부 차감일)의 달
   - 뺀 건 +1 · +이용료, 실패로 되돌린 건 -1 · -이용료 (되돌린 달), 테스트 · 운영 구분 없음, 정발행 · 수정발행 구분
   - 결과 대기(접수 중 · 확인 필요)도 빠진 돈이라 들어가고 따로 센다 / 작성일자가 지난달이어도 이번 달에 빠졌으면 이번 달
   - 발행 실패 = 그달 되돌린 건 중 지금도 실패 (우리 쪽 문제인 NOT_RECEIVED · SERVICE_ERROR · MANUAL_FAILED 제외)
2) 대상: 고객사만 (모스코 · 모스코 사업장 제외) · 발행 준비(발급자 등록)한 고객사는 발행이 없어도 보인다
3) 상태: 이용 중 · 준비 완료 · 인증서 만료 · 미등록, 인증서 30일 안 만료 표시
4) 접근: 모스코 · 모스코 사업장 계정 + 메뉴 권한 (일반 사용자도 됨), 고객사 · 메뉴 없는 계정은 막힘 (실제 로그인 흐름)
5) 메뉴: 모스코 전용으로 등록되어 고객사 계정에는 줄 수 없다
"""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

import db
import security
from helpers import execute, rows
from services.auth.User import hash_password
from services.masterdata import TaxInvoiceUsage as usage

KST = ZoneInfo("Asia/Seoul")
PW = "Tu!23456789a"
HQ = "tiu.hq@mosco-test.local"        # 001 일반 사용자 (메뉴 받음) + T01 사업장 계정
PLAIN = "tiu.plain@mosco-test.local"  # 001 일반 사용자 (메뉴 없음)
CUST = "tiu.cust@mosco-test.local"    # T02 고객사 일반 사용자 (메뉴 행을 억지로 넣음)
EMAILS = (HQ, PLAIN, CUST)
MENU = "TAX_INVOICE_USAGE"
THIS = date.today().replace(day=1)
PREV = (THIS - timedelta(days=1)).replace(day=1)
_seq = [0]


def _kst(day: date, hour=12, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=KST)


def _invoice(companyid, issuedat, kind="ISSUE", status="ISSUED", env="live", fee=100, errorcode=None, writedate=None, charged=None, returned=None):
    """charged = 충전금에서 뺀 날 (기본: 보낸 날), returned = 실패로 되돌린 날 (기본: 실패면 뺀 날과 같은 날)."""
    _seq[0] += 1
    no = f"TU{_seq[0]:05d}"
    charged = charged or issuedat.date()
    if status == "FAILED" and returned is None:
        returned = charged
    for day, entrytype, qty in ((charged, "USE", -fee), (returned, "RETURN", fee)):
        if day:
            execute("""INSERT INTO prepaid_ledger01t (companyid, companyname, kind, entrytype, qty, balance, ledgerdate, refkey, refno, created_by)
                       VALUES (%s, %s, 'TAX', %s, %s, 0, %s, %s, %s, 'pytest-tiu')""",
                    (companyid, companyid, entrytype, qty, day, f"tiu-{companyid}-{no}", no))
    execute("""INSERT INTO taxinvoice01t (companyid, companyname, invoiceno, kind, orginvoiceno, writedate, purpose, taxtype,
                                          customcode, customname, supplied_bizno, supplied_email, supplyamt, vat, totalamt,
                                          status, env, clientref, issuedat, fee, cost, errorcode, createdat, created_by)
               VALUES (%s, %s, %s, %s, %s, %s, 'CLAIM', 'TAXABLE', 'C001', '거래처', '1234567890', 'a@b.c', 1000, 100, 1100,
                       %s, %s, %s, %s, %s, 90, %s, %s, 'pytest-tiu')""",
            (companyid, companyid, no, kind, "TU00000" if kind == "CANCEL" else None, writedate or issuedat.date(), status, env,
             f"tiu-{companyid}-{no}", issuedat if status == "ISSUED" else None, fee, errorcode, issuedat))


def _account(companyid, email, menus=(), home=None, code="TU01"):
    execute("""INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode, home_companyid)
               VALUES (%s, %s, '이용현황확인', %s, 'USER', 'Y', %s, %s)""",
            (companyid, email, None if home else hash_password(PW), code, home))
    for menu in ("HOME", *menus):
        execute("INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby) VALUES (%s, %s, %s, 'Y', 'pytest')",
                (companyid, email, menu))


def _reset():
    security._platform_cache["until"] = 0.0
    security.invalidate_all_access_cache()


def _clear_ledger(companies):
    with db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT set_config('mosco.skip_close_check', 'on', true)")   # 장부는 원래 지울 수 없다 (시험 정리만)
        cursor.execute("DELETE FROM prepaid_ledger01t WHERE kind = 'TAX' AND (created_by = 'pytest-tiu' OR companyid = ANY(%s))", (list(companies),))


def _cleanup(saved):
    _clear_ledger(())
    execute("DELETE FROM taxinvoice01t WHERE created_by = 'pytest-tiu'")
    for table, column in (("usermenupermission01t", "useremail"), ("usermenufavorite01t", "useremail")):
        execute(f"DELETE FROM {table} WHERE LOWER({column}) = ANY(%s)", ([e.lower() for e in EMAILS],))
    execute("DELETE FROM user01t WHERE LOWER(email) = ANY(%s)", ([e.lower() for e in EMAILS],))
    execute("DELETE FROM company01t WHERE companyid = 'TIU4'")
    for companyid, group, issuer, expires in saved:
        execute("UPDATE company01t SET company_group = %s, tax_issuerid = %s, tax_certexpires = %s WHERE companyid = %s",
                (group, issuer, expires, companyid))
    _reset()


@pytest.fixture
def tiu(api):
    saved = [(r["companyid"], r["company_group"], r["tax_issuerid"], r["tax_certexpires"])
             for r in rows("SELECT companyid, company_group, tax_issuerid, tax_certexpires FROM company01t WHERE companyid IN ('001', 'T01', 'T02', 'T03')")]
    _cleanup(saved)
    _clear_ledger(("T02", "T03"))   # 다른 시험이 남긴 계산서 차감은 지우고 이 시험 것만 센다
    # 001 + T01 = 모스코 그룹 (T01 = 모스코 사업장), T02 · T03 · TIU4(잠시 만든 고객사) = 고객사
    execute("""INSERT INTO company01t (companyid, companyname, company_status, licensed_seats, created_by)
               VALUES ('TIU4', '이용현황준비', 'ACTIVE', 1, 'pytest-tiu')""")
    execute("UPDATE company01t SET company_group = 'TIUG' WHERE companyid IN ('001', 'T01')")
    execute("UPDATE company01t SET company_group = NULL, tax_issuerid = NULL, tax_certexpires = NULL WHERE companyid IN ('T02', 'T03')")
    now = datetime.now(KST)
    execute("UPDATE company01t SET tax_issuerid = 'issuer-t02', tax_certexpires = %s WHERE companyid = 'T02'", (now + timedelta(days=10),))
    execute("UPDATE company01t SET tax_issuerid = 'issuer-t03', tax_certexpires = %s WHERE companyid = 'T03'", (now - timedelta(days=1),))
    execute("UPDATE company01t SET tax_issuerid = 'issuer-t04', tax_certexpires = %s WHERE companyid = 'TIU4'", (now + timedelta(days=365),))
    # T02 이번 달: 정발행 2 + 수정발행 1 + 테스트 발행 1 + 지난달 작성일자 1 + 달 경계 1 + 결과 대기 2 (접수 · 전송 중)
    #   실패(되돌림, 0원): 볼타 입력값 오류 1(셈) · 접수 안 됨 · 우리 쪽 거절 · 운영자 실패 처리(안 셈)
    #   지난달에 빼고 이번 달에 실패로 되돌린 1건 → 지난달 +1 · 이번 달 -1, 실패는 이번 달
    # T02 지난달: 정발행 1 + 위의 되돌린 건 1
    for _ in range(2):
        _invoice("T02", _kst(THIS, 10))
    _invoice("T02", _kst(THIS, 11), kind="CANCEL")
    _invoice("T02", _kst(PREV, 9))
    _invoice("T02", _kst(THIS, 12), env="test")                                     # 테스트 발행도 센다
    _invoice("T02", _kst(THIS, 13), status="FAILED", errorcode="INVALID_INPUT")     # 볼타 입력값 오류 → 되돌림 · 실패 건수만
    _invoice("T02", _kst(THIS, 12), status="FAILED", errorcode="NOT_RECEIVED")
    _invoice("T02", _kst(THIS, 12), status="FAILED", errorcode="SERVICE_ERROR")   # 볼타가 우리 쪽 사정으로 거절 → 실패로도 안 셈
    _invoice("T02", _kst(THIS, 12), status="FAILED", errorcode="MANUAL_FAILED")   # 결과가 안 와서 운영자가 실패 처리 → 실패로도 안 셈
    _invoice("T02", _kst(THIS, 9), writedate=THIS - timedelta(days=1))           # 지난달 말일자를 이번 달에 발행 → 돈이 빠진 이번 달
    _invoice("T02", _kst(THIS, 12), status="REQUESTED")                            # 결과 대기도 빠진 돈이라 센다
    _invoice("T02", _kst(THIS, 12), status="SENDING")
    _invoice("T02", _kst(PREV, 20), status="FAILED", errorcode="INVALID_INPUT", returned=THIS)
    # 달 경계: 이번 달 1일에 뺀 건 → 이번 달
    _invoice("T02", _kst(THIS, 0, 30))
    # T02 인증서 10일 뒤 만료 / T03: 지난달만 이용료 200 짜리 1장 · 인증서 만료 / TIU4: 준비 완료 · 발행 없음
    _invoice("T03", _kst(PREV, 15), fee=200)
    # 모스코 쪽(001 · T01)의 발행은 빠져야 한다
    _invoice("001", _kst(THIS, 10))
    _invoice("T01", _kst(THIS, 10))
    _account("001", HQ, (MENU,))
    _account("T01", HQ, (MENU,), home="001", code="TU02")
    _account("001", PLAIN, code="TU03")
    _account("T02", CUST, (MENU,), code="TU04")
    _reset()
    yield api
    _cleanup(saved)


def _rows(report):
    return {row["companyid"]: row for row in report["companies"]}


def test_1_counts_fees_and_month_boundary(tiu):
    report = usage.report(PREV, THIS)
    by = _rows(report)
    t02 = by["T02"]
    assert t02["counts"] == [2, 7] and t02["issued"] == [2, 6] and t02["canceled"] == [0, 1]
    assert t02["failed"] == [0, 2] and t02["pending"] == [0, 2] and t02["total_pending"] == 2
    assert t02["fees"] == [200, 700] and t02["total_fee"] == 900 and t02["fee_now"] == 700
    assert by["T03"]["fees"] == [200, 0] and by["T03"]["total_fee"] == 200
    current = report["trend"][-1]
    assert current["current"] and current["in_progress"] and current["count"] == 7 and current["failed"] == 2 and current["pending"] == 2
    assert current["fee"] == 700 and current["companies"] == 1
    assert report["summary"]["period_fee"] == 1100 and report["summary"]["count_now"] == 7
    assert report["companies"][0]["companyid"] == "T02"      # 이번 달 이용료 큰 순


def test_2_customers_only_and_statuses(tiu):
    report = usage.report(PREV, THIS)
    by = _rows(report)
    assert not {"001", "T01"} & set(by)
    assert by["T02"]["status"] == "이용 중" and by["T02"]["cert_soon"]
    assert by["T03"]["status"] == "인증서 만료" and not by["T03"]["cert_soon"]
    assert by["TIU4"]["status"] == "준비 완료" and by["TIU4"]["total_fee"] == 0     # 발행이 없어도 준비한 고객사는 보인다
    s = report["summary"]
    assert s["ready_count"] == 2 and s["cert_soon_count"] == 1 and s["expired_count"] == 1
    assert usage.report(PREV, THIS, "T01")["companies"] == []
    only = usage.report(PREV, THIS, "T03")
    assert [r["companyid"] for r in only["companies"]] == ["T03"] and only["summary"]["period_fee"] == 200
    found = {item["ckey"] for item in usage.search_companies("T0")}
    assert {"T02", "T03"} <= found and "T01" not in found


def _login(api, email, companyid=""):
    response = api.client.post("/api/login", json={"email": email, "password": PW, "companyid": companyid})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _get(api, token, path="/api/tax-invoice-usage", **params):
    params = params or {"date_from": PREV.isoformat(), "date_to": THIS.isoformat()}
    return api.client.get(path, headers={"Authorization": f"Bearer {token}"}, params=params)


def test_3_access_by_login(tiu):
    for site in ("001", "T01"):   # 모스코 · 모스코 사업장 일반 사용자 (메뉴 받음) · 같은 계정은 한 세션만이라 차례로
        token = _login(tiu, HQ, site)
        response = _get(tiu, token)
        assert response.status_code == 200, response.text
        assert {"T02", "T03", "TIU4"} <= {r["companyid"] for r in response.json()["companies"]}
        assert _get(tiu, token, "/api/tax-invoice-usage/companies", keyword="T0").status_code == 200
    assert _get(tiu, _login(tiu, PLAIN)).status_code == 403          # 메뉴 없음
    assert _get(tiu, _login(tiu, CUST)).status_code == 403           # 고객사 (메뉴 행이 있어도)
    bad = _get(tiu, _login(tiu, HQ, "001"), date_from=THIS.isoformat(), date_to=PREV.isoformat())
    assert bad.status_code == 422


def test_4_menu_is_platform_only(tiu):
    row = rows("SELECT access_scope, assignable, useyn FROM menucatalog01t WHERE menuid = %s", (MENU,))
    assert row and row[0]["access_scope"] == "PLATFORM" and row[0]["assignable"] and row[0]["useyn"] == "Y"
    token = _login(tiu, CUST)
    assert MENU not in _get(tiu, token, "/api/user-menu/mine", x="1").json()["menuids"]
    assert MENU in _get(tiu, _login(tiu, HQ, "T01"), "/api/user-menu/mine", x="1").json()["menuids"]
