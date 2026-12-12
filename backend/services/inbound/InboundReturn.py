"""매입반품 (메뉴: INBOUND_RETURN)

원 매입전표의 줄을 골라 반품 수량 · 중량만 입력한다. 품목 · 규격 · 단가 · 창고는 원 줄 그대로.
  - 반품할 수 있는 줄: 그 줄의 재고(로트)가 한 번도 매출 · 가공 · 재고이동에 쓰이지 않았을 때만 (지금 남은 양이 아니라 사용 기록으로 판단)
    + 주문서 관리 주문 연결 · 확정 가공계획 · 다른 승인요청 예약이 없을 때
  - 나눠서 반품할 수 있다 (남은 재고 안에서). 한 번이라도 남은 재고를 쓰면 그 뒤로는 반품 불가
  - 금액 = 원 줄 금액 × (반품 기준량 ÷ 남은 기준량) — 단가기준이 수량 · 길이면 수량, 톤 · 중량이면 중량. 마지막 반품은 남은 금액 전부
  - 재고 원가는 매출과 같은 규칙으로 빠진다 (남은 원가 × 반품 중량 ÷ 남은 중량) → 매입 기타비용 몫도 함께 빠진다 (매출이익에 '매입반품' 줄로 표시)
  - 저장 후 수정 없음 (삭제 후 다시 등록). 삭제하면 로트에 수불장에 적힌 양 · 원가를 그대로 되돌린다
"""
import logging
from datetime import date
from decimal import Decimal

import db as _shared_db
import idempotency
import report_cache
from psycopg2.extras import execute_values
from pydantic import BaseModel, Field, field_validator, model_validator

from services.ai.stock_links import ensure_not_linked, link_label, linked_orders_sql
from services.closing import MonthClose as month_close_module
from services.control import reservation as reservation_module
from services.inventory import return_stock as rs
from services.masterdata import PriceUnit as price_unit_module
from services.inventory import stock_cost as stock_cost_module

logger = logging.getLogger(__name__)
_connect = _shared_db.connect
ZERO = Decimal("0")


class ReturnLineInput(BaseModel):
    orglineno: int = Field(gt=0)
    qty: Decimal = Field(gt=0, max_digits=15, decimal_places=3)
    weight: Decimal = Field(gt=0, max_digits=15, decimal_places=3)
    description: str = Field(default="", max_length=500)

    @field_validator("description")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()


class InboundReturnSaveRequest(BaseModel):
    receptdate: date
    orgreceiptno: str = Field(min_length=1, max_length=100)
    manager: str = Field(default="", max_length=100)
    description: str = Field(default="", max_length=500)   # 반품 사유
    items: list[ReturnLineInput] = Field(min_length=1, max_length=1000)
    request_key: str | None = Field(default=None, max_length=64)

    @field_validator("orgreceiptno", "manager", "description")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def unique_lines(self):
        linenos = [item.orglineno for item in self.items]
        if len(linenos) != len(set(linenos)):
            raise ValueError("같은 원전표 줄을 두 번 넣을 수 없습니다.")
        return self


def _row_dict(cursor, row):
    return dict(zip((column[0] for column in cursor.description), row))


# 원 매입 줄의 재고(로트)를 쓴 기록 — 하나라도 있으면 반품 불가 (사유 문구)
_USAGE_SQL = """SELECT
    EXISTS (SELECT 1 FROM Outbound02t o WHERE o.companyid = s.companyid AND o.stocksourcetype = s.sourcetype
            AND o.stocksourceno = s.sourceno AND o.stocksourceline = s.sourceline) AS sold,
    EXISTS (SELECT 1 FROM Process02t p WHERE p.companyid = s.companyid AND p.linetype = 'SOURCE' AND p.stocksourcetype = s.sourcetype
            AND p.stocksourceno = s.sourceno AND p.stocksourceline = s.sourceline) AS processed,
    EXISTS (SELECT 1 FROM inoutmove02t m WHERE m.companyid = s.companyid AND m.stocksourcetype = s.sourcetype
            AND m.stocksourceno = s.sourceno AND m.stocksourceline = s.sourceline) AS moved"""


def _block_reason(row: dict) -> str | None:
    if row.get("lot_missing"):
        return "재고 없음"
    if row.get("stockkind") and row["stockkind"] != "INBOUND":
        return "재고구분 불일치"
    for key, text in (("sold", "매출 사용"), ("processed", "가공 사용"), ("moved", "재고이동 사용")):
        if row.get(key):
            return text
    if row.get("linked_orders"):
        return link_label(row["linked_orders"])          # 계획확정 PL… / 주문연결 AI…
    if row.get("reserved_requests"):
        return f"승인대기 {str(row['reserved_requests']).split(' · ')[0]}"
    if rs.dec(row.get("lot_qty")) <= 0 and rs.dec(row.get("lot_weight")) <= 0:
        return "반품 완료"
    return None


def _lines_sql(where_sql: str) -> str:
    """원 매입 줄 + 반품 가능 판단에 쓰는 값. 파라미터: companyid(예약), 그 다음 where_sql 의 값.
    returnable_ok = _block_reason 이 None 인 줄과 같은 조건 (줄 선택 창의 '반품 가능만' 조회)."""
    return f"""WITH {reservation_module.reserved_cte()}
        SELECT h.receiptno, h.receptdate, h.customcode, h.customname,
               d.lineno, d.itemcode, d.itemname, d.productname, d.materialcode, d.materialname, d.surfacecode, d.surfacename,
               d.myrtle, d.thickness, d.width, d.length, d.qty, d.qtyunit, COALESCE(qty_code.code_name, d.qtyunit) AS qtyunit_name,
               d.weight, d.unit, COALESCE(price_code.code_name, d.unit) AS unit_name, d.unitprice, d.supplyamt, d.vat, d.unitamt,
               {price_unit_module.basis_sql("d.unit", "d.companyid")} AS price_basis,
               d.warehousecode, d.warehousecodename,
               s.sourceno IS NULL AS lot_missing, s.stockkind, s.qty AS lot_qty, s.weight AS lot_weight,
               u.sold, u.processed, u.moved,
               lk.orders AS linked_orders, rsv.requests AS reserved_requests,
               COALESCE(r.qty, 0) AS returned_qty, COALESCE(r.weight, 0) AS returned_weight,
               COALESCE(r.supplyamt, 0) AS returned_supply, COALESCE(r.vat, 0) AS returned_vat,
               (s.sourceno IS NOT NULL AND COALESCE(NULLIF(s.stockkind, ''), 'INBOUND') = 'INBOUND'
                AND NOT u.sold AND NOT u.processed AND NOT u.moved AND lk.orders IS NULL AND rsv.requests IS NULL
                AND (s.qty > 0 OR s.weight > 0)) AS returnable_ok
        FROM Inbound01t h
        JOIN Inbound02t d ON d.companyid = h.companyid AND d.receiptno = h.receiptno
        LEFT JOIN CurrentStock01t s ON s.companyid = d.companyid AND s.sourcetype = 'INBOUND'
                                   AND s.sourceno = d.receiptno AND s.sourceline = d.lineno
        LEFT JOIN LATERAL ({_USAGE_SQL}) u ON s.sourceno IS NOT NULL
        LEFT JOIN LATERAL (SELECT {linked_orders_sql("s")} AS orders) lk ON s.sourceno IS NOT NULL
        LEFT JOIN reserved rsv ON rsv.sourcetype = s.sourcetype AND rsv.sourceno = s.sourceno AND rsv.sourceline = s.sourceline
        LEFT JOIN LATERAL (SELECT SUM(x.qty) AS qty, SUM(x.weight) AS weight, SUM(x.supplyamt) AS supplyamt, SUM(x.vat) AS vat
                           FROM inboundreturn02t x
                           WHERE x.companyid = d.companyid AND x.orgreceiptno = d.receiptno AND x.orglineno = d.lineno) r ON TRUE
        LEFT JOIN CodeMaster01t qty_code ON qty_code.companyid = d.companyid AND qty_code.groupcode = 'QTY' AND qty_code.code = d.qtyunit
        LEFT JOIN CodeMaster01t price_code ON price_code.companyid = d.companyid AND price_code.groupcode = 'PRICE_UNIT' AND price_code.code = d.unit
        WHERE {where_sql}"""


def _finish_line(line: dict) -> dict:
    line["block_reason"] = _block_reason(line)
    ok = line["block_reason"] is None
    line["returnable_qty"] = line["lot_qty"] if ok else ZERO
    line["returnable_weight"] = line["lot_weight"] if ok else ZERO
    return line


def _org_lines(cursor, companyid: str, receiptno: str) -> list[dict]:
    """원 매입전표 줄 + 반품 가능 여부 · 가능 수량/중량 · 이미 반품한 양."""
    cursor.execute(_lines_sql("h.companyid = %s AND h.receiptno = %s") + " ORDER BY d.lineno", (companyid, companyid, receiptno))
    return [_finish_line(_row_dict(cursor, row)) for row in cursor.fetchall()]


def list_original_lines(companyid: str, page: int, page_size: int, filters: dict, only_returnable: bool = True) -> dict:
    """원전표 줄 선택 창 (매출 재고 선택처럼 줄을 펼쳐서): 매입 줄 + 반품 가능 양 · 불가 사유.
    ① 이 쪽의 줄 번호만 고르고(전체 건수는 캐시 — 그 회사 저장이 있으면 즉시 무효, report_cache.py) ② 그 줄만 _lines_sql 로 자세히 읽는다.
    '반품 가능만'은 재고 쪽에서 출발한다: 남은 양이 있고 최초 그대로인 로트(최초수량은 바뀌지 않으므로 줄었다면 이미 쓰인 것)
    + 매입반품이 있었던 로트만 후보로 잡고, 사용 기록 · 주문 연결 · 승인 예약은 그 후보에만 확인한다.
    조건은 _lines_sql 의 returnable_ok(= _block_reason 이 None)와 같다."""
    where, params = rs.line_filters(filters)
    where_sql = " AND ".join(["h.companyid = %s", *where])
    joins = """JOIN Inbound02t d ON d.companyid = s.companyid AND d.receiptno = s.sourceno AND d.lineno = s.sourceline
        JOIN Inbound01t h ON h.companyid = d.companyid AND h.receiptno = d.receiptno"""
    if only_returnable:
        lot_dates, date_params = [], []
        if filters.get("date_from"):
            lot_dates.append("s.receiptdate >= %s")
            date_params.append(filters["date_from"])
        if filters.get("date_to"):
            lot_dates.append("s.receiptdate <= %s")
            date_params.append(filters["date_to"])
        date_sql = "".join(f" AND {cond}" for cond in lot_dates)
        head = f"""WITH {reservation_module.reserved_cte()},
            cand AS (
                SELECT s.sourceno, s.sourceline FROM CurrentStock01t s
                WHERE s.companyid = %s AND s.sourcetype = 'INBOUND' AND s.qty = s.originalqty AND s.weight = s.originalweight
                  AND (s.qty > 0 OR s.weight > 0){date_sql}
                UNION
                SELECT x.orgreceiptno, x.orglineno FROM inboundreturn02t x WHERE x.companyid = %s
            ) """
        body = f"""FROM cand k
        JOIN CurrentStock01t s ON s.companyid = %s AND s.sourcetype = 'INBOUND' AND s.sourceno = k.sourceno AND s.sourceline = k.sourceline
        {joins}
        WHERE {where_sql}
          AND COALESCE(NULLIF(s.stockkind, ''), 'INBOUND') = 'INBOUND' AND (s.qty > 0 OR s.weight > 0)
          AND NOT EXISTS (SELECT 1 FROM Outbound02t o WHERE o.companyid = s.companyid AND o.stocksourcetype = s.sourcetype
                          AND o.stocksourceno = s.sourceno AND o.stocksourceline = s.sourceline)
          AND NOT EXISTS (SELECT 1 FROM Process02t p WHERE p.companyid = s.companyid AND p.linetype = 'SOURCE'
                          AND p.stocksourcetype = s.sourcetype AND p.stocksourceno = s.sourceno AND p.stocksourceline = s.sourceline)
          AND NOT EXISTS (SELECT 1 FROM inoutmove02t m WHERE m.companyid = s.companyid AND m.stocksourcetype = s.sourcetype
                          AND m.stocksourceno = s.sourceno AND m.stocksourceline = s.sourceline)
          AND {linked_orders_sql("s")} IS NULL
          AND NOT EXISTS (SELECT 1 FROM reserved rsv WHERE rsv.sourcetype = s.sourcetype AND rsv.sourceno = s.sourceno
                          AND rsv.sourceline = s.sourceline)"""
        # 예약 CTE · 재고 후보 · 매입반품 후보 · 재고 조인 · 머리(h.companyid) 순서
        key_params = (companyid, companyid, *date_params, companyid, companyid, companyid, *params)
    else:
        head = ""
        body = f"""FROM Inbound01t h
        JOIN Inbound02t d ON d.companyid = h.companyid AND d.receiptno = h.receiptno
        WHERE {where_sql}"""
        key_params = (companyid, *params)
    total = report_cache.count_rows(companyid, head + "SELECT COUNT(*) " + body, key_params)
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(head + "SELECT h.receiptno, d.lineno " + body
                       + " ORDER BY h.receptdate DESC, h.receiptno DESC, d.lineno LIMIT %s OFFSET %s",
                       (*key_params, page_size, (page - 1) * page_size))
        keys = [(row[0], int(row[1])) for row in cursor.fetchall()]
        items = []
        if keys:
            cursor.execute(
                _lines_sql("h.companyid = %s AND h.receiptno = ANY(%s::varchar[])"   # 전표번호로 먼저 좁혀야 이 쪽 줄만 읽는다
                           " AND (h.receiptno, d.lineno) IN (SELECT * FROM unnest(%s::varchar[], %s::integer[]))"),
                (companyid, companyid, [k[0] for k in keys], [k[0] for k in keys], [k[1] for k in keys]),
            )
            found = {(row["receiptno"], int(row["lineno"])): row for row in (_row_dict(cursor, r) for r in cursor.fetchall())}
            items = [_finish_line(found[key]) for key in keys if key in found]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def list_originals(companyid: str, page: int, page_size: int, q: str = "", date_from: date | None = None,
                   date_to: date | None = None) -> dict:
    """원전표 불러오기 창: 매입전표 목록 (반품 가능한 줄 수 · 반품한 금액)."""
    where = ["h.companyid = %s"]
    params: list = [companyid]
    if q.strip():
        pattern = f"%{q.strip()}%"
        where.append("(h.receiptno ILIKE %s OR h.customcode ILIKE %s OR h.customname ILIKE %s)")
        params.extend((pattern, pattern, pattern))
    if date_from:
        where.append("h.receptdate >= %s")
        params.append(date_from)
    if date_to:
        where.append("h.receptdate <= %s")
        params.append(date_to)
    where_sql = " AND ".join(where)
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"SELECT COUNT(*) FROM Inbound01t h WHERE {where_sql}", params)
        total = cursor.fetchone()[0]
        cursor.execute(
            f"""WITH page AS (
                    SELECT h.companyid, h.receiptno, h.receptdate, h.customcode, h.customname, h.manager
                    FROM Inbound01t h WHERE {where_sql}
                    ORDER BY h.receptdate DESC, h.receiptno DESC LIMIT %s OFFSET %s)
                SELECT p.receiptno, p.receptdate, p.customcode, p.customname, p.manager,
                       d.line_count, d.first_item, d.total_weight, d.supply_amount,
                       d.free_lines,
                       COALESCE(r.returned_supply, 0) AS returned_supply
                FROM page p
                CROSS JOIN LATERAL (
                    SELECT COUNT(*)::integer AS line_count, (ARRAY_AGG(x.itemname ORDER BY x.lineno))[1] AS first_item,
                           COALESCE(SUM(x.weight), 0) AS total_weight, COALESCE(SUM(x.supplyamt), 0) AS supply_amount,
                           COUNT(*) FILTER (WHERE s.weight > 0 AND s.stockkind = 'INBOUND' AND NOT u.sold AND NOT u.processed AND NOT u.moved)::integer AS free_lines
                    FROM Inbound02t x
                    LEFT JOIN CurrentStock01t s ON s.companyid = x.companyid AND s.sourcetype = 'INBOUND'
                                               AND s.sourceno = x.receiptno AND s.sourceline = x.lineno
                    LEFT JOIN LATERAL ({_USAGE_SQL}) u ON TRUE
                    WHERE x.companyid = p.companyid AND x.receiptno = p.receiptno) d
                LEFT JOIN LATERAL (SELECT SUM(y.supplyamt) AS returned_supply FROM inboundreturn02t y
                                   WHERE y.companyid = p.companyid AND y.orgreceiptno = p.receiptno) r ON TRUE
                ORDER BY p.receptdate DESC, p.receiptno DESC""",
            (*params, page_size, (page - 1) * page_size),
        )
        items = [_row_dict(cursor, row) for row in cursor.fetchall()]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def get_original(companyid: str, receiptno: str) -> dict | None:
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT receiptno, receptdate, customcode, customname, manager, description
               FROM Inbound01t WHERE companyid = %s AND receiptno = %s""",
            (companyid, receiptno),
        )
        row = cursor.fetchone()
        if not row:
            return None
        header = _row_dict(cursor, row)
        header["items"] = _org_lines(cursor, companyid, receiptno)
    return header


def list_returns(companyid: str, page: int, page_size: int, q: str = "", date_from: date | None = None,
                 date_to: date | None = None, focus_receiptno: str = "", receiptno: str = "", customer: str = "",
                 warehouse: str = "", orgreceiptno: str = "") -> dict:
    """조회조건은 등록 화면과 같게: 기간 · 거래처(코드 또는 이름) · 창고(상세 줄의 코드 또는 이름) · 반품전표번호 + 원전표번호.
    q(검색어: 반품번호 · 원전표 · 거래처 한 칸)는 AI 업무비서 등이 그대로 쓴다."""
    where = ["h.companyid = %s"]
    params: list = [companyid]
    for column, value in (("h.receiptno", receiptno), ("h.orgreceiptno", orgreceiptno)):
        if value.strip():
            where.append(f"{column} ILIKE %s")
            params.append(f"%{value.strip()}%")
    if customer.strip():
        pattern = f"%{customer.strip()}%"
        where.append("(h.customcode ILIKE %s OR h.customname ILIKE %s)")
        params.extend((pattern, pattern))
    if warehouse.strip():
        pattern = f"%{warehouse.strip()}%"
        where.append("EXISTS (SELECT 1 FROM inboundreturn02t AS wd WHERE wd.companyid = h.companyid AND wd.receiptno = h.receiptno "
                     "AND (wd.warehousecode ILIKE %s OR wd.warehousecodename ILIKE %s))")
        params.extend((pattern, pattern))
    if q.strip():
        pattern = f"%{q.strip()}%"
        where.append("(h.receiptno ILIKE %s OR h.orgreceiptno ILIKE %s OR h.customcode ILIKE %s OR h.customname ILIKE %s)")
        params.extend((pattern, pattern, pattern, pattern))
    if date_from:
        where.append("h.receptdate >= %s")
        params.append(date_from)
    if date_to:
        where.append("h.receptdate <= %s")
        params.append(date_to)
    where_sql = " AND ".join(where)
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"SELECT COUNT(*) FROM inboundreturn01t h WHERE {where_sql}", params)
        total = cursor.fetchone()[0]
        if focus_receiptno.strip():
            cursor.execute(
                f"""SELECT position FROM (SELECT h.receiptno, ROW_NUMBER() OVER (ORDER BY h.receptdate DESC, h.receiptno DESC) AS position
                                         FROM inboundreturn01t h WHERE {where_sql}) o WHERE receiptno = %s""",
                (*params, focus_receiptno.strip()),
            )
            found = cursor.fetchone()
            if found:
                page = (int(found[0]) - 1) // page_size + 1
        cursor.execute(
            f"""WITH page AS (
                    SELECT h.* FROM inboundreturn01t h WHERE {where_sql}
                    ORDER BY h.receptdate DESC, h.receiptno DESC LIMIT %s OFFSET %s)
                SELECT p.receiptno, p.receptdate, p.customcode, p.customname, p.orgreceiptno, p.manager, p.description,
                       p.created_at, {rs_user('p.created_by', 'p.companyid')} AS created_by,
                       d.line_count, d.first_item, d.total_qty, d.total_weight, d.supply_amount, d.vat_amount, d.total_amount,
                       -- 수량단위별 수량 합계 (목록 소계를 '10EA, 2B/D' 로 보이려고)
                       (SELECT COALESCE(jsonb_object_agg(u.unit, u.qty), '{{}}'::jsonb)
                          FROM (SELECT COALESCE(qc.code_name, NULLIF(y.qtyunit, ''), 'EA') AS unit, SUM(y.qty) AS qty
                                  FROM inboundreturn02t y
                                  LEFT JOIN CodeMaster01t qc ON qc.companyid = y.companyid AND qc.groupcode = 'QTY' AND qc.code = y.qtyunit
                                 WHERE y.companyid = p.companyid AND y.receiptno = p.receiptno GROUP BY 1) u) AS qty_by_unit
                FROM page p
                CROSS JOIN LATERAL (
                    SELECT COUNT(*)::integer AS line_count, (ARRAY_AGG(x.itemname ORDER BY x.lineno))[1] AS first_item,
                           COALESCE(SUM(x.qty), 0) AS total_qty, COALESCE(SUM(x.weight), 0) AS total_weight,
                           COALESCE(SUM(x.supplyamt), 0) AS supply_amount, COALESCE(SUM(x.vat), 0) AS vat_amount,
                           COALESCE(SUM(x.unitamt), 0) AS total_amount
                    FROM inboundreturn02t x WHERE x.companyid = p.companyid AND x.receiptno = p.receiptno) d
                ORDER BY p.receptdate DESC, p.receiptno DESC""",
            (*params, page_size, (page - 1) * page_size),
        )
        items = [_row_dict(cursor, row) for row in cursor.fetchall()]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def rs_user(column: str, company: str) -> str:
    # 같은 이메일 계정이 여러 법인에 있을 수 있어(0030) 그 행 법인의 계정 이름을 먼저, 없으면 다른 법인 계정
    # (예: 모스코 관리자가 고친 고객사 자료) 이름을 쓴다. 계정을 지웠으면 이메일 그대로.
    return f"COALESCE((SELECT u.username FROM user01t u WHERE u.email = {column} ORDER BY (u.companyid = {company}) DESC, u.companyid LIMIT 1), {column})"


def get_return(companyid: str, receiptno: str) -> dict | None:
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT h.receiptno, h.receptdate, h.customcode, h.customname, h.orgreceiptno, o.receptdate AS orgreceptdate,
                       h.manager, h.description, h.created_at, {rs_user('h.created_by', 'h.companyid')} AS created_by,
                       h.updated_at, {rs_user('h.updated_by', 'h.companyid')} AS updated_by
                FROM inboundreturn01t h
                LEFT JOIN Inbound01t o ON o.companyid = h.companyid AND o.receiptno = h.orgreceiptno
                WHERE h.companyid = %s AND h.receiptno = %s""",
            (companyid, receiptno),
        )
        row = cursor.fetchone()
        if not row:
            return None
        header = _row_dict(cursor, row)
        cursor.execute(
            """SELECT x.lineno, x.orglineno, x.itemcode, x.itemname, x.productname, x.materialname, x.surfacename, x.myrtle,
                      x.thickness, x.width, x.length, x.qty, COALESCE(qty_code.code_name, x.qtyunit) AS qtyunit, x.weight,
                      COALESCE(price_code.code_name, x.unit) AS unit, x.unitprice, x.supplyamt, x.vat, x.unitamt,
                      x.warehousecodename, x.description, i.costamt, i.expamt, i.feeamt
               FROM inboundreturn02t x
               LEFT JOIN Iniop01t i ON i.companyid = x.companyid AND i.iniotype = 'OUT' AND i.iniokind = 'PUR_RET'
                                   AND i.receiptno = x.receiptno AND i.lineno = x.lineno
               LEFT JOIN CodeMaster01t qty_code ON qty_code.companyid = x.companyid AND qty_code.groupcode = 'QTY' AND qty_code.code = x.qtyunit
               LEFT JOIN CodeMaster01t price_code ON price_code.companyid = x.companyid AND price_code.groupcode = 'PRICE_UNIT' AND price_code.code = x.unit
               WHERE x.companyid = %s AND x.receiptno = %s ORDER BY x.lineno""",
            (companyid, receiptno),
        )
        header["items"] = [_row_dict(cursor, row) for row in cursor.fetchall()]
        header.update(_edit_state(cursor, companyid, receiptno, header))
    return header


def _edit_state(cursor, companyid: str, receiptno: str, header: dict) -> dict:
    """삭제 버튼을 열지: 월마감 · 승인 대기 요청. edit_lock_label = 화면 배지에 쓰는 짧은 사유."""
    lock = label = None
    through = month_close_module.closed_through(cursor, companyid)
    if through and header.get("receptdate") and header["receptdate"] <= through:
        lock, label = f"{through:%Y}년 {through.month}월까지 마감되어 삭제할 수 없습니다.", "월마감 · 삭제 불가"
    if not lock:
        cursor.execute(
            """SELECT requestno FROM approval_request01t
               WHERE companyid = %s AND target = 'INBOUND_RETURN' AND ref_no = %s AND status IN ('PENDING', 'PROCESSING')
               ORDER BY createdat LIMIT 1""",
            (companyid, receiptno),
        )
        found = cursor.fetchone()
        if found:
            lock, label = f"승인 대기 중인 요청({found[0]})이 있어 삭제할 수 없습니다.", "삭제 승인 대기"
    return {"edit_lock": lock, "edit_lock_label": label}


def save_return(companyid: str, companyname: str, payload: dict, actor: str | None = None) -> dict:
    orgreceiptno = str(payload.get("orgreceiptno") or "").strip()
    receptdate = payload["receptdate"]
    if isinstance(receptdate, str):
        receptdate = date.fromisoformat(receptdate[:10])
    manager = str(payload.get("manager") or "").strip()
    description = str(payload.get("description") or "").strip()
    items = payload["items"]
    try:
        with _connect() as connection, connection.cursor() as cursor:
            idempotency.claim(cursor, companyid, payload, "INBOUND_RETURN", actor)
            # 매입 · 매출 저장과 같은 회사 재고 공유 잠금 (기초재고 · 이동 · 가공은 단독 잠금이라 겹치지 않는다)
            cursor.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", (f"stand-stock:{companyid}",))
            month_close_module.ensure_open(cursor, companyid, [receptdate], "등록")
            cursor.execute(
                """SELECT receptdate, customcode, customname FROM Inbound01t
                   WHERE companyid = %s AND receiptno = %s FOR UPDATE""",
                (companyid, orgreceiptno),
            )
            header = cursor.fetchone()
            if not header:
                raise ValueError(f"원 매입전표를 찾을 수 없습니다: {orgreceiptno}")
            org_date, customcode, customname = header
            if receptdate < org_date:
                raise ValueError(f"반품일은 원 매입일({org_date:%Y-%m-%d})보다 앞설 수 없습니다.")
            linenos = [int(item["orglineno"]) for item in items]
            cursor.execute(
                """SELECT * FROM Inbound02t WHERE companyid = %s AND receiptno = %s AND lineno = ANY(%s)
                   ORDER BY lineno FOR UPDATE""",
                (companyid, orgreceiptno, linenos),
            )
            org_lines = {int(row["lineno"]): row for row in (_row_dict(cursor, r) for r in cursor.fetchall())}
            missing = [str(n) for n in linenos if n not in org_lines]
            if missing:
                raise ValueError(f"원 매입전표에 없는 순번입니다: {', '.join(missing[:5])}")
            keys = [("INBOUND", orgreceiptno, n) for n in linenos]
            lots = rs.lock_lots(cursor, companyid, keys)
            # 사용 기록: 매출 · 가공 · 재고이동에 한 번이라도 쓰인 로트는 반품할 수 없다 (매출반품으로 수량이 돌아와도)
            cursor.execute(
                f"""SELECT s.sourceline, u.sold, u.processed, u.moved
                    FROM CurrentStock01t s CROSS JOIN LATERAL ({_USAGE_SQL}) u
                    WHERE s.companyid = %s AND s.sourcetype = 'INBOUND' AND s.sourceno = %s AND s.sourceline = ANY(%s)""",
                (companyid, orgreceiptno, linenos),
            )
            usage = {int(row[0]): row[1:] for row in cursor.fetchall()}
            for n in linenos:
                lot = lots.get(("INBOUND", orgreceiptno, n))
                if not lot:
                    raise ValueError(f"{n}행: 이 매입 줄의 재고를 찾을 수 없습니다.")
                if lot["stockkind"] != "INBOUND":
                    raise ValueError(f"{n}행: 매입으로 생긴 재고가 아니어서 반품할 수 없습니다.")
                sold, processed, moved = usage.get(n, (False, False, False))
                reason = "매출" if sold else "가공" if processed else "재고이동" if moved else None
                if reason:
                    raise ValueError(f"{n}행 {org_lines[n]['itemname']}: 재고가 {reason}에 사용되어 매입반품할 수 없습니다.")
            ensure_not_linked(cursor, companyid, set(keys), action="반품")
            demands = {}
            for item in items:
                key = ("INBOUND", orgreceiptno, int(item["orglineno"]))
                demands[key] = (rs.dec(item["qty"]), rs.dec(item["weight"]))
            reservation_module.ensure_not_reserved(cursor, companyid, demands)

            cursor.execute(
                """SELECT orglineno, COALESCE(SUM(qty), 0), COALESCE(SUM(weight), 0), COALESCE(SUM(supplyamt), 0), COALESCE(SUM(vat), 0)
                   FROM inboundreturn02t WHERE companyid = %s AND orgreceiptno = %s AND orglineno = ANY(%s) GROUP BY orglineno""",
                (companyid, orgreceiptno, linenos),
            )
            prior = {int(r[0]): [rs.dec(v) for v in r[1:]] for r in cursor.fetchall()}
            units = price_unit_module.load(cursor, companyid)

            receiptno = rs.next_receiptno(cursor, companyid, "inboundreturn01t", "RI")
            cursor.execute(
                """INSERT INTO inboundreturn01t (companyid, companyname, receiptno, receptdate, customcode, customname,
                                                 orgreceiptno, manager, description, subulyn, created_by)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'N', %s)""",
                (companyid, companyname, receiptno, receptdate, customcode, customname, orgreceiptno,
                 manager or None, description or None, actor or None),
            )
            lines = []
            for line_no, item in enumerate(items, start=1):
                n = int(item["orglineno"])
                org = org_lines[n]
                lot = lots[("INBOUND", orgreceiptno, n)]
                qty, weight = rs.dec(item["qty"]), rs.dec(item["weight"])
                label = f"{n}행 {org['itemname']}"
                if qty > rs.dec(lot["qty"]) or weight > rs.dec(lot["weight"]):
                    raise ValueError(f"{label}: 남은 재고(수량 {rs.dec(lot['qty']):,} · 중량 {rs.dec(lot['weight']):,}kg)보다 많이 반품할 수 없습니다.")
                rs.ensure_whole_or_part(label, qty, weight, lot["qty"], lot["weight"])
                rs.ensure_weight_within_share(label, qty, weight, lot["qty"], lot["weight"])
                done_qty, done_weight, done_supply, done_vat = prior.get(n, [ZERO, ZERO, ZERO, ZERO])
                basis = price_unit_module.share_basis(price_unit_module.basis_of(units, org["unit"]))
                left_basis = (rs.dec(org["qty"]) - done_qty) if basis == "QTY" else (rs.dec(org["weight"]) - done_weight)
                this_basis = qty if basis == "QTY" else weight
                supply = rs.share(rs.dec(org["supplyamt"]) - done_supply, left_basis, this_basis)
                vat = rs.share(rs.dec(org["vat"]) - done_vat, left_basis, this_basis)
                cost, exp, fee = stock_cost_module.consume_parts(lot["costamt"], lot["expamt"], lot["feeamt"], lot["weight"], weight)
                lines.append({
                    "lineno": line_no, "orglineno": n, "lot": lot,
                    "itemcode": org["itemcode"], "itemname": org["itemname"], "productname": org["productname"],
                    "surfacecode": org["surfacecode"], "surfacename": org["surfacename"], "materialcode": org["materialcode"] or "",
                    "materialname": org["materialname"] or "", "myrtle": org["myrtle"], "thickness": org["thickness"],
                    "width": org["width"], "length": org["length"], "qty": qty, "qtyunit": org["qtyunit"], "weight": weight,
                    "unit": org["unit"], "unitprice": org["unitprice"], "supplyamt": supply, "vat": vat, "unitamt": supply + vat,
                    "warehousecode": lot["warehousecode"], "warehousecodename": lot["warehousecodename"],
                    "description": item.get("description") or None, "costamt": cost, "expamt": exp, "feeamt": fee,
                })
            execute_values(
                cursor,
                """INSERT INTO inboundreturn02t
                   (companyid, companyname, receiptno, lineno, orgreceiptno, orglineno, stocksourcetype, stocksourceno, stocksourceline,
                    itemcode, itemname, productname, surfacecode, surfacename, materialcode, materialname, myrtle,
                    thickness, width, length, qty, qtyunit, weight, unit, unitprice, supplyamt, vat, unitamt,
                    warehousecode, warehousecodename, description, manager, created_by)
                   VALUES %s""",
                [(companyid, companyname, receiptno, line["lineno"], orgreceiptno, line["orglineno"], "INBOUND", orgreceiptno,
                  line["orglineno"], line["itemcode"], line["itemname"], line["productname"], line["surfacecode"], line["surfacename"],
                  line["materialcode"], line["materialname"], line["myrtle"], line["thickness"], line["width"], line["length"],
                  line["qty"], line["qtyunit"], line["weight"], line["unit"], line["unitprice"], line["supplyamt"], line["vat"],
                  line["unitamt"], line["warehousecode"], line["warehousecodename"], line["description"], manager or None,
                  actor or None) for line in lines],
            )
            rs.insert_ledger(cursor, companyid, companyname, receptdate, "OUT", "PUR_RET", receiptno, customcode, customname,
                             manager, lines, actor)
            rs.apply_lots(cursor, companyid, [("INBOUND", orgreceiptno, line["orglineno"]) for line in lines],
                          lines, restore=False, actor=actor)
        return {"receiptno": receiptno, "saved_count": len(lines),
                "supply_amount": sum((line["supplyamt"] for line in lines), ZERO)}
    except ValueError:
        raise
    except Exception:
        logger.exception("Failed to save inbound return")
        raise


class ReturnManagerUpdateRequest(BaseModel):
    manager: str = Field(default="", max_length=100)


def update_return_manager(companyid: str, receiptno: str, manager: str, actor: str | None = None) -> int:
    """저장된 매입반품의 담당자만 바꾼다 (매입등록 담당자 수정과 같은 범위: 머리 · 줄 · 재고수불 행).
    수량 · 금액 · 재고는 건드리지 않는다. 마감된 달의 반품은 바꿀 수 없다."""
    normalized = (manager or "").strip() or None
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT receptdate FROM inboundreturn01t WHERE companyid = %s AND receiptno = %s", (companyid, receiptno))
        row = cursor.fetchone()
        if not row:
            raise ValueError("수정할 매입반품을 찾을 수 없습니다.")
        month_close_module.ensure_open(cursor, companyid, [row[0]], "수정")
        cursor.execute(
            """UPDATE inboundreturn01t SET manager = %s, updated_at = CURRENT_TIMESTAMP, updated_by = %s
               WHERE companyid = %s AND receiptno = %s""",
            (normalized, actor, companyid, receiptno),
        )
        cursor.execute(
            """UPDATE inboundreturn02t SET manager = %s, updated_at = CURRENT_TIMESTAMP, updated_by = %s
               WHERE companyid = %s AND receiptno = %s""",
            (normalized, actor, companyid, receiptno),
        )
        updated = cursor.rowcount
        cursor.execute(
            """UPDATE Iniop01t SET manager = %s, updated_at = CURRENT_TIMESTAMP, updated_by = COALESCE(%s, updated_by)
               WHERE companyid = %s AND iniotype = 'OUT' AND iniokind = 'PUR_RET' AND receiptno = %s""",
            (normalized, actor, companyid, receiptno),
        )
    return updated


def delete_return(companyid: str, receiptno: str, actor: str | None = None) -> int:
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", (f"stand-stock:{companyid}",))
        # 잠금 순서는 저장과 같게: 월마감 확인 → 반품 머리 행 (반품일은 바뀌지 않으므로 먼저 읽어도 같다)
        cursor.execute("SELECT receptdate, orgreceiptno FROM inboundreturn01t WHERE companyid = %s AND receiptno = %s",
                       (companyid, receiptno))
        row = cursor.fetchone()
        if not row:
            return 0
        month_close_module.ensure_open(cursor, companyid, [row[0]], "삭제")
        cursor.execute("SELECT 1 FROM inboundreturn01t WHERE companyid = %s AND receiptno = %s FOR UPDATE", (companyid, receiptno))
        if not cursor.fetchone():
            return 0
        cursor.execute(
            """SELECT lineno, stocksourcetype, stocksourceno, stocksourceline FROM inboundreturn02t
               WHERE companyid = %s AND receiptno = %s ORDER BY lineno""",
            (companyid, receiptno),
        )
        keys = {int(r[0]): (r[1], r[2], int(r[3])) for r in cursor.fetchall()}
        movements = rs.ledger_rows(cursor, companyid, "OUT", "PUR_RET", receiptno)
        if len(movements) != len(keys) or any(int(m["lineno"]) not in keys for m in movements):
            raise ValueError("반품 수불 내역이 반품 줄과 맞지 않아 삭제하지 못했습니다. 관리자에게 문의해 주세요.")
        rs.apply_lots(cursor, companyid, [keys[int(m["lineno"])] for m in movements], movements, restore=True, actor=actor)
        rs.delete_ledger(cursor, companyid, "OUT", "PUR_RET", receiptno, len(movements))
        cursor.execute("DELETE FROM inboundreturn01t WHERE companyid = %s AND receiptno = %s", (companyid, receiptno))
        return 1
