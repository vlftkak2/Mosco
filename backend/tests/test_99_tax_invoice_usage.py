"""세금계산서 이용현황 (12/06 · 12/12 사용량현황(AI_COST)의 [세금계산서] 탭으로 합침, 0060)

1) 집계 (12/12 결정, 충전금 장부 기준 · TaxInvoice.usage · 충전금현황과 같은 기준): 돈이 빠진 날(장부 차감일)의 달
   - 뺀 건 +1 · +이용료, 되돌린 건 -1 · -이용료 (되돌린 달), 테스트 · 운영 구분 없음, 정발행 · 수정발행 구분
   - 결과 대기(접수 중 · 확인 필요)도 빠진 돈이라 들어가고 따로 센다 / 작성일자가 지난달이어도 이번 달에 빠졌으면 이번 달
   - 12/12 결정: 볼타가 접수한 건(볼타 키 있음)은 국세청 발행에 실패해도 볼타 비용이 나가므로 차감 그대로 → '접수 후 실패'로 세고
     이용 건수 · 이용료에 들어간다. 볼타가 접수하지 않은 건(요청 단계 거절 · SERVICE_ERROR · NOT_RECEIVED)만 되돌리고 세지 않는다
2) 대상: 모든 회사 (12/12) — 모스코 · 모스코 사업장은 장부가 없어 발행 기록(요청한 날, KST 달)으로 세고 이용료 0원 ·
   발행 준비(발급자 등록)한 회사는 발행이 없어도 보인다
3) 상태: 이용 중 · 준비 완료 · 인증서 만료 · 미등록, 인증서 30일 안 만료 표시
4) 접근: 모스코 · 모스코 사업장 계정 + 사용량현황 메뉴(AI_COST) 권한, 고객사 · 메뉴 없는 계정 · 옛 메뉴만 있는 계정은 막힘 (실제 로그인 흐름)
5) 메뉴: 옛 메뉴 TAX_INVOICE_USAGE 는 꺼져 있고(줄 수 없음), 0060 은 옛 권한 → AI_COST 로 옮긴다 (다시 실행해도 같음)
6) 사용자별: 요청자(created_by)마다, 합계 = 회사별 합계 (기준월까지), 남은 건이 없는 사람은 빠짐, 직원 정보 없는 이메일도 줄로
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
MENU = "AI_COST"                 # 12/12 합친 뒤 이 화면을 여는 메뉴
OLD_MENU = "TAX_INVOICE_USAGE"   # 꺼진 옛 메뉴
GONE = "tiu.gone@mosco-test.local"   # 직원 정보가 없는(퇴사 · 삭제된) 요청자
THIS = date.today().replace(day=1)
PREV = (THIS - timedelta(days=1)).replace(day=1)
_seq = [0]


def _kst(day: date, hour=12, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=KST)


def _invoice(companyid, issuedat, kind="ISSUE", status="ISSUED", env="live", fee=100, errorcode=None, writedate=None, charged=None, returned=None,
             by=None, ledger=None, accepted=None):
    """charged = 충전금에서 뺀 날 (기본: 보낸 날), returned = 접수 안 된 실패를 되돌린 날 (기본: 뺀 날과 같은 날).
    accepted = 볼타가 접수했는지(볼타 키) — 기본: 전송 중 · 접수 안 됨(NOT_RECEIVED) · 우리 쪽 거절(SERVICE_ERROR) 말고 모두.
    접수한 건은 실패해도 되돌리지 않는다 (12/12, 실제 Prepaid.sync_invoice 와 같게).
    by = 요청자 이메일 (기본 CUST), ledger = 장부를 적을지 (기본: 고객사만 — 실제로도 모스코 쪽은 장부가 없다)."""
    _seq[0] += 1
    no = f"TU{_seq[0]:05d}"
    charged = charged or issuedat.date()
    if accepted is None:
        accepted = status != "SENDING" and errorcode not in ("NOT_RECEIVED", "SERVICE_ERROR")
    if status == "FAILED" and returned is None and not accepted:
        returned = charged
    if ledger is None:
        ledger = companyid not in ("001", "T01")
    for day, entrytype, qty in ((charged, "USE", -fee), (returned, "RETURN", fee)) if ledger else ():
        if day:
            execute("""INSERT INTO prepaid_ledger01t (companyid, companyname, kind, entrytype, qty, balance, ledgerdate, refkey, refno, created_by)
                       VALUES (%s, %s, 'TAX', %s, %s, 0, %s, %s, %s, 'pytest-tiu')""",
                    (companyid, companyid, entrytype, qty, day, f"tiu-{companyid}-{no}", no))
    execute("""INSERT INTO taxinvoice01t (companyid, companyname, invoiceno, kind, orginvoiceno, writedate, purpose, taxtype,
                                          customcode, customname, supplied_bizno, supplied_email, supplyamt, vat, totalamt,
                                          status, env, clientref, issuedat, fee, cost, errorcode, issuancekey, createdat, created_by)
               VALUES (%s, %s, %s, %s, %s, %s, 'CLAIM', 'TAXABLE', 'C001', '거래처', '1234567890', 'a@b.c', 1000, 100, 1100,
                       %s, %s, %s, %s, %s, 90, %s, %s, %s, %s)""",
            (companyid, companyid, no, kind, "TU00000" if kind == "CANCEL" else None, writedate or issuedat.date(), status, env,
             f"tiu-{companyid}-{no}", issuedat if status == "ISSUED" else None, fee, errorcode,
             f"KEY-tiu-{companyid}-{no}" if accepted else None, issuedat, by or CUST))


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
    execute("DELETE FROM taxinvoice01t WHERE clientref LIKE 'tiu-%%'")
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
    execute("DELETE FROM taxinvoice01t WHERE companyid IN ('001', 'T01')")   # 모스코 쪽은 발행 기록으로 세므로 다른 시험이 남긴 기록도 지운다 (시험 DB)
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
    #   접수 후 실패(차감 그대로, 셈): 국세청 입력값 오류 1 · 운영자 실패 처리 1
    #   접수 안 된 실패(되돌림, 안 셈): 접수 안 됨 · 우리 쪽 거절
    #   지난달 말에 보내 '전송 중'이다가 이번 달에 접수 안 됨으로 되돌린 1건 → 지난달 +1 · 이번 달 -1
    # T02 지난달: 정발행 1 + 위의 되돌린 건 1
    for _ in range(2):
        _invoice("T02", _kst(THIS, 10))
    _invoice("T02", _kst(THIS, 11), kind="CANCEL")
    _invoice("T02", _kst(PREV, 9))
    _invoice("T02", _kst(THIS, 12), env="test")                                     # 테스트 발행도 센다
    _invoice("T02", _kst(THIS, 13), status="FAILED", errorcode="INVALID_INPUT")     # 접수 후 국세청 실패 → 차감 그대로 · 접수 후 실패
    _invoice("T02", _kst(THIS, 12), status="FAILED", errorcode="NOT_RECEIVED")
    _invoice("T02", _kst(THIS, 12), status="FAILED", errorcode="SERVICE_ERROR")   # 볼타가 받지 않음(키 · 포인트) → 되돌림 · 안 셈
    _invoice("T02", _kst(THIS, 12), status="FAILED", errorcode="MANUAL_FAILED")   # 접수 뒤 결과가 안 와서 실패 처리 → 차감 그대로 · 셈
    _invoice("T02", _kst(THIS, 9), writedate=THIS - timedelta(days=1))           # 지난달 말일자를 이번 달에 발행 → 돈이 빠진 이번 달
    _invoice("T02", _kst(THIS, 12), status="REQUESTED")                            # 결과 대기도 빠진 돈이라 센다
    _invoice("T02", _kst(THIS, 12), status="SENDING")
    _invoice("T02", _kst(PREV, 20), status="FAILED", errorcode="NOT_RECEIVED", returned=THIS)
    # 달 경계: 이번 달 1일에 뺀 건 → 이번 달
    _invoice("T02", _kst(THIS, 0, 30))
    # T02 인증서 10일 뒤 만료 / T03: 지난달만 이용료 200 짜리 1장 · 인증서 만료 / TIU4: 준비 완료 · 발행 없음
    _invoice("T03", _kst(PREV, 15), fee=200)
    # 모스코 쪽(001 · T01): 장부 없이 발행 기록으로 센다 (이용료 0) — 이번 달 각 1건, 요청자 HQ
    _invoice("001", _kst(THIS, 10), by=HQ)
    _invoice("T01", _kst(THIS, 10), by=HQ)
    _account("001", HQ, (MENU,))
    _account("T01", HQ, (MENU,), home="001", code="TU02")
    _account("001", PLAIN, (OLD_MENU,), code="TU03")    # 옛 메뉴 행만 있는 계정 → 막혀야 한다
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
    # 이번 달: 정발행 6(되돌린 지난달 건 -1 포함) + 수정발행 1 + 접수 후 실패 2 = 9건 · 900원 (장부 USE 12 - RETURN 3)
    assert t02["counts"] == [2, 9] and t02["issued"] == [2, 6] and t02["canceled"] == [0, 1]
    assert t02["failed"] == [0, 2] and t02["pending"] == [0, 2] and t02["total_pending"] == 2
    assert t02["fees"] == [200, 900] and t02["total_fee"] == 1100 and t02["fee_now"] == 900
    assert by["T03"]["fees"] == [200, 0] and by["T03"]["total_fee"] == 200
    current = report["trend"][-1]
    # 이번 달 합계 = T02 9건 + 모스코 쪽 2건(001 · T01, 이용료 0)
    assert current["current"] and current["in_progress"] and current["count"] == 11 and current["failed"] == 2 and current["pending"] == 2
    assert current["fee"] == 900 and current["companies"] == 3
    assert report["summary"]["period_fee"] == 1300 and report["summary"]["count_now"] == 11
    # 화면 숫자 = 충전금 장부 (이번 달 T02 순차감)
    net = rows("""SELECT COALESCE(-SUM(qty), 0) AS n FROM prepaid_ledger01t
                  WHERE companyid = 'T02' AND kind = 'TAX' AND ledgerdate >= %s""", (THIS,))[0]["n"]
    assert net == 900
    assert report["companies"][0]["companyid"] == "T02"      # 이번 달 이용료 큰 순


def test_2_all_companies_and_statuses(tiu):
    report = usage.report(PREV, THIS)
    by = _rows(report)
    for cid in ("001", "T01"):     # 모스코 · 모스코 사업장도 줄로 (이용료 0, platform 표시)
        assert by[cid]["platform"] and by[cid]["counts"] == [0, 1] and by[cid]["fees"] == [0, 0] and by[cid]["total_fee"] == 0
    assert not any(by[c]["platform"] for c in ("T02", "T03", "TIU4"))
    assert by["T02"]["status"] == "이용 중" and by["T02"]["cert_soon"]
    assert by["T03"]["status"] == "인증서 만료" and not by["T03"]["cert_soon"]
    assert by["TIU4"]["status"] == "준비 완료" and by["TIU4"]["total_fee"] == 0     # 발행이 없어도 준비한 고객사는 보인다
    s = report["summary"]
    assert s["ready_count"] == 4 and s["cert_soon_count"] == 1 and s["expired_count"] == 1   # T02 · TIU4 + 모스코 쪽 001 · T01 (이용 중)
    site = usage.report(PREV, THIS, "T01")
    assert [r["companyid"] for r in site["companies"]] == ["T01"] and site["summary"]["count_now"] == 1 and site["summary"]["fee_now"] == 0
    assert [(u["companyid"], u["email"]) for u in site["users"]] == [("T01", HQ)]
    only = usage.report(PREV, THIS, "T03")
    assert [r["companyid"] for r in only["companies"]] == ["T03"] and only["summary"]["period_fee"] == 200
    found = {item["ckey"] for item in usage.search_companies("T0")}
    assert {"T01", "T02", "T03"} <= found      # 회사 조건도 모스코 쪽 포함 (사용량현황과 같게)


def _login(api, email, companyid=""):
    response = api.client.post("/api/login", json={"email": email, "password": PW, "companyid": companyid})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _get(api, token, path="/api/tax-invoice-usage", **params):
    params = params or {"date_from": PREV.isoformat(), "date_to": THIS.isoformat()}
    return api.client.get(path, headers={"Authorization": f"Bearer {token}"}, params=params)


def test_3_access_by_login(tiu):
    """사용량현황 권한(AI_COST)으로 연다. 옛 메뉴(TAX_INVOICE_USAGE) 행만 있는 PLAIN 은 막힌다."""
    for site in ("001", "T01"):   # 모스코 · 모스코 사업장 일반 사용자 (메뉴 받음) · 같은 계정은 한 세션만이라 차례로
        token = _login(tiu, HQ, site)
        response = _get(tiu, token)
        assert response.status_code == 200, response.text
        assert {"T02", "T03", "TIU4"} <= {r["companyid"] for r in response.json()["companies"]}
        assert _get(tiu, token, "/api/tax-invoice-usage/companies", keyword="T0").status_code == 200
    assert _get(tiu, _login(tiu, PLAIN)).status_code == 403          # 옛 메뉴 행만 있음 (꺼진 메뉴) → 막힘
    assert _get(tiu, _login(tiu, CUST)).status_code == 403           # 고객사 (메뉴 행이 있어도)
    bad = _get(tiu, _login(tiu, HQ, "001"), date_from=THIS.isoformat(), date_to=PREV.isoformat())
    assert bad.status_code == 422


def test_4_old_menu_off_and_ai_cost_platform_only(tiu):
    old = rows("SELECT access_scope, assignable, useyn FROM menucatalog01t WHERE menuid = %s", (OLD_MENU,))
    assert old and old[0]["useyn"] == "N" and not old[0]["assignable"]          # 옛 메뉴는 꺼짐 (0060)
    row = rows("SELECT access_scope, assignable, useyn FROM menucatalog01t WHERE menuid = %s", (MENU,))
    assert row and row[0]["access_scope"] == "PLATFORM" and row[0]["assignable"] and row[0]["useyn"] == "Y"
    assert MENU not in _get(tiu, _login(tiu, CUST), "/api/user-menu/mine", x="1").json()["menuids"]   # 고객사는 행이 있어도 못 받음
    assert OLD_MENU not in _get(tiu, _login(tiu, PLAIN), "/api/user-menu/mine", x="1").json()["menuids"]
    assert MENU in _get(tiu, _login(tiu, HQ, "T01"), "/api/user-menu/mine", x="1").json()["menuids"]


def test_5_migration_moves_old_permission(tiu):
    """0060: 옛 메뉴 권한이 켜진 계정에 사용량현황 권한을 켠다. 꺼진 옛 권한은 옮기지 않는다. 두 번 돌려도 같다."""
    from pathlib import Path
    sql = (Path(__file__).resolve().parents[1] / "sql" / "migrations" / "0060_merge_tax_invoice_usage_into_ai_cost.sql").read_text(encoding="utf-8")
    execute("UPDATE usermenupermission01t SET useyn = 'N' WHERE useremail = %s AND menuid = 'AI_COST'", (HQ,))   # HQ: 옛 권한 없음 → 그대로 꺼진 채
    for _ in range(2):
        with db.connect() as connection, connection.cursor() as cursor:
            cursor.execute(sql)
    perm = {(r["companyid"], r["useremail"]): r["useyn"]
            for r in rows("SELECT companyid, useremail, useyn FROM usermenupermission01t WHERE menuid = 'AI_COST' AND useremail = ANY(%s)", ([HQ, PLAIN],))}
    assert perm[("001", PLAIN)] == "Y"            # 옛 권한 → 사용량현황
    assert perm[("001", HQ)] == "N" and perm[("T01", HQ)] == "N"
    assert rows("SELECT COUNT(*) AS n FROM usermenupermission01t WHERE useremail = %s AND menuid = 'AI_COST'", (PLAIN,))[0]["n"] == 1
    _reset()
    assert _get(tiu, _login(tiu, PLAIN)).status_code == 200      # 옮긴 뒤에는 열린다


def _users(report):
    return {(u["companyid"], u["email"]): u for u in report["users"]}


def test_6_users_match_companies(tiu):
    # T02 에 직원 정보 없는 요청자(GONE) 1건 + 접수 안 돼 되돌려 남은 게 없는 요청자 1건(줄이 안 생겨야 함)
    _invoice("T02", _kst(THIS, 14), by=GONE)
    _invoice("T02", _kst(THIS, 14), status="FAILED", errorcode="NOT_RECEIVED", by="tiu.zero@mosco-test.local")
    report = usage.report(PREV, THIS)
    users = _users(report)
    cust = users[("T02", CUST)]
    assert (cust["issued"], cust["canceled"], cust["failed"], cust["pending"]) == (8, 1, 2, 2)
    assert (cust["count"], cust["fee"], cust["count_now"], cust["fee_now"]) == (11, 1100, 9, 900)
    assert cust["username"] == "이용현황확인" and cust["active"] and not cust["platform"]
    gone = users[("T02", GONE)]
    assert (gone["count"], gone["fee"], gone["username"], gone["active"]) == (1, 100, "", False)
    assert ("T02", "tiu.zero@mosco-test.local") not in users
    assert users[("T03", CUST)]["fee"] == 200 and not users[("T03", CUST)]["active"]      # T03 에는 그 직원 정보가 없다
    for cid in ("001", "T01"):
        hq = users[(cid, HQ)]
        assert hq["platform"] and (hq["count"], hq["fee"], hq["count_now"]) == (1, 0, 1) and hq["active"]
    # 사용자별 합계 = 회사별 합계 (건수 · 이용료 · 실패 · 대기)
    for key, ukey in (("total_count", "count"), ("total_fee", "fee"), ("total_failed", "failed"), ("total_pending", "pending")):
        assert sum(r[key] for r in report["companies"]) == sum(u[ukey] for u in report["users"]), key
    assert report["users"][0]["email"] == CUST                     # 이용료 큰 순
    # 지난달만 보면 기준월 = 지난달 → 사용자별도 지난달까지만
    prev = _users(usage.report(PREV, PREV))
    assert set(prev) == {("T02", CUST), ("T03", CUST)}
    assert (prev[("T02", CUST)]["count"], prev[("T02", CUST)]["fee"], prev[("T02", CUST)]["count_now"]) == (2, 200, 2)


def test_7_platform_counts_from_invoice_records(tiu):
    """모스코 쪽: 요청한 날(KST)의 달 · 발행완료 + 접수 후 실패 (결과 대기는 안 셈, 0) · 접수 안 된 실패는 안 셈 · 테스트 발행 · 수정발행.
    세금계산서 발행 화면의 이용료 탭(TaxInvoice.usage)과 같은 숫자."""
    _invoice("001", _kst(THIS, 11), kind="CANCEL", by=HQ)
    _invoice("001", _kst(THIS, 11), status="FAILED", errorcode="INVALID_INPUT", by=HQ)
    _invoice("001", _kst(THIS, 11), status="FAILED", errorcode="NOT_RECEIVED", by=HQ)
    _invoice("001", _kst(THIS, 11), status="FAILED", errorcode="INVALID_INPUT", by=HQ, accepted=False)   # 요청 단계 거절(키 없음) → 안 셈
    _invoice("001", _kst(THIS, 11), status="REQUESTED", by=HQ)
    _invoice("001", _kst(THIS, 11), env="test", by=HQ)
    _invoice("001", _kst(THIS, 0, 30), by=HQ)                                  # 1일 00:30 KST → 이번 달
    _invoice("001", _kst(THIS - timedelta(days=1), 23, 30), by=PLAIN)          # 지난달 말일 23:30 KST (UTC 로는 같은 날 14:30) → 지난달
    row = _rows(usage.report(PREV, THIS, "001"))["001"]
    assert row["issued"] == [1, 3] and row["canceled"] == [0, 1] and row["failed"] == [0, 1] and row["pending"] == [0, 0]
    assert row["counts"] == [1, 5] and row["fees"] == [0, 0] and row["status"] == "이용 중"
    users = _users(usage.report(PREV, THIS, "001"))
    assert users[("001", HQ)]["count"] == 5 and users[("001", PLAIN)]["count"] == 1 and users[("001", PLAIN)]["count_now"] == 0
    from services.taxinvoice import TaxInvoice   # 001 의 이용료 탭과 같은 숫자
    mine = TaxInvoice.usage({"companyid": "001", "email": HQ, "authority": "MASTER", "menuids": ("TAX_INVOICE",)}, THIS.strftime("%Y-%m"))
    assert (mine["issued"], mine["canceled"], mine["failed"], mine["pending"], mine["count"]) == (3, 1, 1, 0, 5)   # 이용료는 그 탭은 표시용 단가 합, 여기는 받는 돈 0
