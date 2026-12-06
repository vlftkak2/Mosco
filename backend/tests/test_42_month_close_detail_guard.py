"""월마감 DB 강제를 상세 줄까지 (migration 0043, 12/06 검증 L6).

마감된 달 전표의 상세 줄(품목 · 기타비용 · 이동 · 가공 · 수금지급 줄)을 SQL 로 직접 등록 · 수정 · 삭제하면 DB 가 거부한다.
수금지급 상세의 증권 처리 칸(상태 · 처리일 · 할인료 · 처리메모)만 바꾸는 수정은 지금 업무 흐름대로 허용한다.
"""
import pytest

from helpers import execute, ok, one, scalar
from test_40_month_close import CLOSED, C, docs  # noqa: F401  (fixture)

DETAIL_TABLES = ("inbound02t", "inbound03t", "outbound02t", "outbound03t", "receiptpayment02t", "inoutmove02t",
                 "process02t", "inboundreturn02t", "outboundreturn02t")


def _installed():
    return scalar("SELECT COUNT(*) FROM pg_trigger WHERE tgname = 'trg_outbound02t_month_close'")


def test_detail_guard_installed_on_every_detail_table():
    if not _installed():
        pytest.fail("마이그레이션 0043 이 테스트 DB에 적용되지 않았습니다: scripts/migrate.py --db-name Mosco_test")
    for table in DETAIL_TABLES:
        assert scalar("SELECT COUNT(*) FROM pg_trigger WHERE tgname = %s", (f"trg_{table}_month_close",)) == 1, table


def test_closed_month_detail_rows_blocked_and_instrument_processing_allowed(api, docs):  # noqa: F811
    if not _installed():
        pytest.fail("마이그레이션 0043 이 테스트 DB에 적용되지 않았습니다")
    ok(api.post("/api/month-close/close", json={"month": CLOSED}))
    try:
        blocked = [
            ("입고 품목 수정", "UPDATE inbound02t SET qty = qty + 1 WHERE companyid = %s AND receiptno = %s", (C, docs["in_oct"])),
            ("입고 품목 삭제", "DELETE FROM inbound02t WHERE companyid = %s AND receiptno = %s", (C, docs["in_oct_unused"])),
            ("입고 기타비용 추가",
             "INSERT INTO inbound03t (companyid, companyname, receiptno, lineno, costname, supplyamt, vat, totalamt) "
             "SELECT companyid, companyname, receiptno, 99, '운반비', 1000, 100, 1100 FROM inbound01t WHERE companyid = %s AND receiptno = %s",
             (C, docs["in_oct"])),
            ("출고 품목 단가 수정", "UPDATE outbound02t SET unitprice = unitprice + 1 WHERE companyid = %s AND receiptno = %s", (C, docs["out_oct"])),
            ("출고 품목 삭제", "DELETE FROM outbound02t WHERE companyid = %s AND receiptno = %s", (C, docs["out_oct"])),
            ("이동 줄 수정", "UPDATE inoutmove02t SET qty = qty WHERE companyid = %s AND receiptno = %s", (C, docs["mv_oct"])),
            ("가공 줄 수정", "UPDATE process02t SET weight = weight WHERE companyid = %s AND processno = %s", (C, docs["pr_oct"])),
            ("수금 줄 금액 수정", "UPDATE receiptpayment02t SET totalamt = totalamt + 1 WHERE companyid = %s AND receiptno = %s", (C, docs["rp_oct"])),
            ("수금 줄 금액 + 증권 칸 함께 수정",
             "UPDATE receiptpayment02t SET totalamt = totalamt + 1, processmemo = 'x' WHERE companyid = %s AND receiptno = %s AND lineno = 1",
             (C, docs["rp_note_oct"])),
        ]
        for label, sql, params in blocked:
            with pytest.raises(Exception):
                execute(sql, params)
            print("막힘:", label)

        # 증권 처리 칸만 바꾸는 수정은 허용 (마감된 달에 받은 어음을 뒤 달에 결제 · 배서 처리)
        before = one("SELECT instrumentstatus, processdate, discountfee, processmemo FROM receiptpayment02t "
                     "WHERE companyid = %s AND receiptno = %s AND lineno = 1", (C, docs["rp_note_oct"]))
        assert execute("UPDATE receiptpayment02t SET processmemo = '배서 확인', instrumentstatus = instrumentstatus "
                       "WHERE companyid = %s AND receiptno = %s AND lineno = 1", (C, docs["rp_note_oct"])) == 1
        assert execute("UPDATE receiptpayment02t SET processmemo = %s WHERE companyid = %s AND receiptno = %s AND lineno = 1",
                       (before["processmemo"], C, docs["rp_note_oct"])) == 1

        # 마감 안 된 달의 상세 줄은 그대로 수정 가능
        assert execute("UPDATE outbound02t SET description = description WHERE companyid = %s AND receiptno = %s",
                       (C, docs["out_nov"])) >= 1

        # 관리 스크립트용 예외: 그 트랜잭션에서만 건너뛰기
        import db
        with db.connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT set_config('mosco.skip_close_check', 'on', true)")
            cursor.execute("UPDATE inbound02t SET description = description WHERE companyid = %s AND receiptno = %s", (C, docs["in_oct"]))
            assert cursor.rowcount >= 1
    finally:
        ok(api.post("/api/month-close/reopen", json={"month": CLOSED}))


def test_instrument_processing_after_close_still_works_in_app(api, docs):  # noqa: F811
    """마감된 달(10월)에 받은 어음을 11월에 결제 처리 · 취소하는 지금 흐름이 그대로 되는지."""
    ok(api.post("/api/month-close/close", json={"month": CLOSED}))
    try:
        rp = "/api/receipt-payment/documents"
        response = api.post(f"{rp}/{docs['rp_note_oct']}/instrument-process",
                            json={"action": "SETTLE", "processdate": "2026-11-20", "processmemo": "", "lines": [{"lineno": 1}]})
        print("마감 뒤 결제 처리:", response.status_code, response.text[:200])
        if response.status_code == 200:
            ok(api.post(f"{rp}/{docs['rp_note_oct']}/instrument-process", json={"action": "CANCEL", "processmemo": "", "lines": [{"lineno": 1}]}))
        else:
            # 앱 규칙으로 막히는 경우라면 DB 트리거가 아니라 앱 안내여야 한다 (트리거 문구가 아님)
            assert "마감을 취소한 뒤" not in response.text, response.text
    finally:
        ok(api.post("/api/month-close/reopen", json={"month": CLOSED}))
