"""매입반품 화면 속도 테스트용 데이터 (넣기 · 지우기).

  넣기  : python scripts/perf_inbound_return.py insert [건수=50000]
  지우기: python scripts/perf_inbound_return.py delete
  확인  : python scripts/perf_inbound_return.py count

  · 회사 001, 반품일 2026-12-01 (매입반품 화면 기본 조회기간에 바로 보이게)
  · 반품번호 RX20261201 + 5자리 (실제 번호 RI… 와 겹치지 않음), created_by = 'perf-test' 로 표시
  · 원전표 IN2026112900001 1번 줄을 가리키는 1줄짜리 반품 (수량 1 · 중량 10 · 공급가 1,000 · 부가세 100)
  · 화면 속도만 보려는 데이터라 재고 · 수불장은 건드리지 않는다 (재고 · 수불 · 원가는 그대로).
    대신 넣어 둔 동안은 반품을 읽는 화면(채권채무 · 매입현황 · 대시보드 · 매출이익)에 이 반품이 보이므로 테스트가 끝나면 지운다.
  · 지울 때 감사 로그(audit_log01t)에 남은 테스트 행도 함께 지운다.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from psycopg2.extras import execute_values  # noqa: E402

import db  # noqa: E402

COMPANY = "001"
MARKER = "perf-test"
PREFIX = "RX20261201"
RECEPTDATE = "2026-12-01"
ORG_RECEIPT, ORG_LINE = "IN2026112900001", 1
BATCH = 2000


def _actor(cursor):
    # 감사 로그에 테스트 표시가 남게 (지울 때 이 값으로 함께 지운다)
    cursor.execute("SELECT set_config('mosco.actor', %s, true)", (MARKER,))


def insert(count: int) -> None:
    with db.connect() as connection, connection.cursor() as cursor:
        _actor(cursor)
        cursor.execute("SELECT COUNT(*) FROM inboundreturn01t WHERE companyid = %s AND created_by = %s", (COMPANY, MARKER))
        if cursor.fetchone()[0]:
            raise SystemExit("이미 테스트 데이터가 있습니다. 먼저 delete 를 실행하세요.")
        cursor.execute(
            """SELECT h.companyname, h.customcode, h.customname,
                      d.itemcode, d.itemname, d.productname, d.surfacecode, d.surfacename, d.materialcode, d.materialname,
                      d.myrtle, d.thickness, d.width, d.length, d.qtyunit, d.unit, d.warehousecode, d.warehousecodename
               FROM Inbound01t h JOIN Inbound02t d ON d.companyid = h.companyid AND d.receiptno = h.receiptno
               WHERE h.companyid = %s AND h.receiptno = %s AND d.lineno = %s""",
            (COMPANY, ORG_RECEIPT, ORG_LINE),
        )
        org = cursor.fetchone()
        if not org:
            raise SystemExit(f"원전표 {ORG_RECEIPT}-{ORG_LINE} 이 없습니다.")
        (companyname, customcode, customname, itemcode, itemname, productname, surfacecode, surfacename,
         materialcode, materialname, myrtle, thickness, width, length, qtyunit, unit, whcode, whname) = org
        for start in range(1, count + 1, BATCH):
            numbers = [f"{PREFIX}{n:05d}" for n in range(start, min(start + BATCH, count + 1))]
            execute_values(cursor, """INSERT INTO inboundreturn01t
                (companyid, companyname, receiptno, receptdate, customcode, customname, orgreceiptno, manager, description,
                 created_at, created_by) VALUES %s""",
                [(COMPANY, companyname, no, RECEPTDATE, customcode, customname, ORG_RECEIPT, "속도테스트", "속도 테스트 데이터",
                  MARKER) for no in numbers],
                template="(%s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP, %s)")
            execute_values(cursor, """INSERT INTO inboundreturn02t
                (companyid, companyname, receiptno, lineno, orgreceiptno, orglineno, stocksourcetype, stocksourceno, stocksourceline,
                 itemcode, itemname, productname, surfacecode, surfacename, materialcode, materialname, myrtle, thickness, width, length,
                 qty, qtyunit, weight, unit, unitprice, supplyamt, vat, unitamt, warehousecode, warehousecodename, description, manager,
                 created_at, created_by) VALUES %s""",
                [(COMPANY, companyname, no, 1, ORG_RECEIPT, ORG_LINE, "INBOUND", ORG_RECEIPT, ORG_LINE,
                  itemcode, itemname, productname, surfacecode, surfacename, materialcode, materialname, myrtle, thickness, width, length,
                  1, qtyunit, 10, unit, 100, 1000, 100, 1100, whcode, whname, None, "속도테스트", MARKER) for no in numbers],
                template="(" + ", ".join(["%s"] * 32) + ", CURRENT_TIMESTAMP, %s)")
            print(f"  {numbers[-1]} 까지 넣음")
    print(f"완료: 매입반품 {count:,}건 (회사 {COMPANY}, 반품일 {RECEPTDATE})")


def delete() -> None:
    with db.connect() as connection, connection.cursor() as cursor:
        _actor(cursor)
        cursor.execute("DELETE FROM inboundreturn01t WHERE companyid = %s AND created_by = %s AND receiptno LIKE %s",
                       (COMPANY, MARKER, PREFIX + "%"))   # 줄은 외래키 ON DELETE CASCADE 로 함께 지워진다
        removed = cursor.rowcount
        cursor.execute("DELETE FROM audit_log01t WHERE created_by = %s AND tablename IN ('inboundreturn01t', 'inboundreturn02t')",
                       (MARKER,))
        print(f"완료: 매입반품 {removed:,}건 삭제, 감사 로그 {cursor.rowcount:,}행 정리")


def count() -> None:
    with db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) FROM inboundreturn01t WHERE companyid = %s AND created_by = %s", (COMPANY, MARKER))
        print(f"테스트 매입반품: {cursor.fetchone()[0]:,}건")


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "count"
    if os.getenv("DB_NAME", "") not in ("", "Mosco"):
        print(f"DB_NAME={os.getenv('DB_NAME')} 에서 실행합니다.")
    if action == "insert":
        insert(int(sys.argv[2]) if len(sys.argv) > 2 else 50000)
    elif action == "delete":
        delete()
    else:
        count()
