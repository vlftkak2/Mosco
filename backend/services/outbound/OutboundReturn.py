"""매출반품 (메뉴: OUTBOUND_RETURN)

원 매출전표의 줄을 골라 반품 수량 · 중량만 입력한다. 품목 · 규격 · 단가 · 창고는 원 줄(원래 재고) 그대로.
  - 판 수량 · 중량 안에서 언제든 (수금 뒤에도) 반품할 수 있고, 여러 번 나눠 반품할 수 있다
  - 재고는 원래 로트(원 매출 줄이 쓴 재고)로 되돌린다 → 새 재고를 만들지 않는다
  - 되돌리는 원가 = 원 매출 때 수불장 출고 행에 적힌 원가 × (반품 중량 ÷ 아직 반품 안 한 판 중량). 마지막 반품은 남은 원가 전부
  - 금액 = 원 줄 금액 × (반품 기준량 ÷ 남은 기준량) — 단가기준이 수량 · 길이면 수량, 톤 · 중량이면 중량. 마지막 반품은 남은 금액 전부
  - 반품이 붙은 매출전표는 수정 · 삭제 · 단가 변경을 할 수 없다 (반품을 먼저 지운다)
  - 삭제: 되돌린 재고가 그대로 남아 있을 때만 (다시 팔렸으면 불가), 주문 연결 · 확정 계획 · 승인 예약이 없을 때
  - 저장 후 수정 없음 (삭제 후 다시 등록)
"""
import logging
from datetime import date
from decimal import Decimal

import db as _shared_db
import idempotency
import report_cache
from psycopg2.extras import execute_values
from pydantic import BaseModel, Field, field_validator, model_validator

from services.ai.stock_links import ensure_not_linked
from services.closing import MonthClose as month_close_module
from services.control import reservation as reservation_module
from services.inventory import return_stock as rs
from services.masterdata import PriceUnit as price_unit_module
from services.inventory import stock_cost as stock_cost_module
from services.taxinvoice import guard as tax_invoice_guard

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


class OutboundReturnSaveRequest(BaseModel):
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


def _user(column: str, company: str) -> str:
    # 같은 이메일 계정이 여러 법인에 있을 수 있어(0030) 그 행 법인의 계정 이름을 먼저, 없으면 다른 법인 계정
    # (예: 모스코 관리자가 고친 고객사 자료) 이름을 쓴다. 계정을 지웠으면 이메일 그대로.
    return f"COALESCE((SELECT u.username FROM user01t u WHERE u.email = {column} ORDER BY (u.companyid = {company}) DESC, u.companyid LIMIT 1), {column})"


def pending_return_request(cursor, companyid: str, orgreceiptno: str) -> str | None:
    """이 매출전표를 원전표로 하는 매출반품 승인 대기 요청 (있으면 원 매출을 고치거나 지울 수 없다)."""
    cursor.execute(
        """SELECT requestno FROM approval_request01t
           WHERE companyid = %s AND target = 'OUTBOUND_RETURN' AND status IN ('PENDING', 'PROCESSING')
             AND payload#>>'{data,item,orgreceiptno}' = %s
             AND requestno IS DISTINCT FROM NULLIF(current_setting('mosco.approval_request', true), '')
           ORDER BY createdat LIMIT 1""",
        (companyid, orgreceiptno),
    )
    row = cursor.fetchone()
    return row[0] if row else None


def ensure_no_returns(cursor, companyid: str, receiptno: str, action: str) -> None:
    """반품이 붙은(또는 반품 승인 대기 중인) 매출전표는 수정 · 삭제 · 단가 변경 불가."""
    cursor.execute(
        "SELECT receiptno FROM outboundreturn01t WHERE companyid = %s AND orgreceiptno = %s ORDER BY receiptno LIMIT 1",
        (companyid, receiptno),
    )
    row = cursor.fetchone()
    if row:
        raise ValueError(f"매출반품({row[0]})이 등록된 매출전표는 {action}할 수 없습니다. 매출반품을 먼저 삭제해 주세요.")
    requestno = pending_return_request(cursor, companyid, receiptno)
    if requestno:
        raise ValueError(f"이 매출전표의 매출반품 승인 대기 요청({requestno})이 있어 {action}할 수 없습니다.")


def _lines_sql(where_sql: str) -> str:
    """원 매출 줄 + 이미 반품한 양. 파라미터: where_sql 의 값.
    pending_request = 원 매출의 승인 대기 요청 (있으면 그 전표 줄 전부 반품 불가),
    returnable_ok = _finish_line 이 막지 않는 줄과 같은 조건 (줄 선택 창의 '반품 가능만' 조회)."""
    return f"""SELECT h.receiptno, h.receptdate, h.customcode, h.customname,
               d.lineno, d.stocksourcetype, d.stocksourceno, d.stocksourceline,
               d.itemcode, d.itemname, d.productname, d.materialname, d.surfacename, d.myrtle,
               d.thickness, d.width, d.length, d.qty, d.qtyunit, COALESCE((SELECT c.code_name FROM CodeMaster01t c WHERE c.companyid = d.companyid AND c.groupcode = 'QTY' AND c.code = d.qtyunit LIMIT 1), d.qtyunit) AS qtyunit_name,
               d.weight, d.adjweight, d.unit, d.unitprice,
               {price_unit_module.basis_sql("d.unit", "d.companyid")} AS price_basis,
               d.supplyamt, d.vat, d.unitamt, d.warehousecode, d.warehousecodename,
               s.sourceno IS NULL AS lot_missing,
               COALESCE(r.qty, 0) AS returned_qty, COALESCE(r.weight, 0) AS returned_weight,
               COALESCE(r.supplyamt, 0) AS returned_supply, COALESCE(r.vat, 0) AS returned_vat,
               pq.requestno AS pending_request,
               (s.sourceno IS NOT NULL AND pq.requestno IS NULL
                AND (d.qty - COALESCE(r.qty, 0) > 0 OR d.weight - COALESCE(r.weight, 0) > 0)) AS returnable_ok
        FROM Outbound01t h
        JOIN Outbound02t d ON d.companyid = h.companyid AND d.receiptno = h.receiptno
        LEFT JOIN CurrentStock01t s ON s.companyid = d.companyid AND s.sourcetype = d.stocksourcetype
                                   AND s.sourceno = d.stocksourceno AND s.sourceline = d.stocksourceline
        LEFT JOIN LATERAL (SELECT SUM(x.qty) AS qty, SUM(x.weight) AS weight, SUM(x.supplyamt) AS supplyamt, SUM(x.vat) AS vat
                           FROM outboundreturn02t x
                           WHERE x.companyid = d.companyid AND x.orgreceiptno = d.receiptno AND x.orglineno = d.lineno) r ON TRUE
        LEFT JOIN LATERAL (SELECT q.requestno FROM approval_request01t q
                           WHERE q.companyid = h.companyid AND q.target = 'OUTBOUND' AND q.ref_no = h.receiptno
                             AND q.status IN ('PENDING', 'PROCESSING') LIMIT 1) pq ON TRUE
        WHERE {where_sql}"""


def _finish_line(line: dict) -> dict:
    left_qty = rs.dec(line["qty"]) - rs.dec(line["returned_qty"])
    left_weight = rs.dec(line["weight"]) - rs.dec(line["returned_weight"])
    if line["lot_missing"]:
        line["block_reason"] = "원재고 없음"
    elif line.get("pending_request"):
        line["block_reason"] = f"승인대기 {line['pending_request']}"
    elif left_qty <= 0 and left_weight <= 0:
        line["block_reason"] = "반품 완료"
    else:
        line["block_reason"] = None
    ok = line["block_reason"] is None
    line["returnable_qty"] = left_qty if ok else ZERO
    line["returnable_weight"] = left_weight if ok else ZERO
    return line


def _org_lines(cursor, companyid: str, receiptno: str) -> list[dict]:
    """원 매출전표 줄 + 이미 반품한 양 · 반품 가능 수량/중량."""
    cursor.execute(_lines_sql("h.companyid = %s AND h.receiptno = %s") + " ORDER BY d.lineno", (companyid, receiptno))
    return [_finish_line(_row_dict(cursor, row)) for row in cursor.fetchall()]


def list_original_lines(companyid: str, page: int, page_size: int, filters: dict, only_returnable: bool = True) -> dict:
    """원전표 줄 선택 창 (매출 재고 선택처럼 줄을 펼쳐서): 매출 줄 + 반품 가능 양 · 불가 사유.
    ① 이 쪽의 줄 번호만 고르고(전체 건수는 캐시) ② 그 줄만 _lines_sql 로 자세히 읽는다.
    '반품 가능' 조건 = _lines_sql 의 returnable_ok = _finish_line 이 막지 않는 줄 (같은 규칙)."""
    where, params = rs.line_filters(filters)
    where_sql = " AND ".join(["h.companyid = %s", *where])
    # 빠르게: 반품한 적 없는 줄은 매출 줄 숫자를 읽지 않고 통과 (색인만으로 판단). 원래 재고가 없어진 줄(사실상 없음)은
    # 여기서 거르지 않고 화면에서 _finish_line 이 '원래 재고 없음'으로 막는다 — 저장도 서버가 다시 막는다.
    returnable = """(NOT EXISTS (SELECT 1 FROM approval_request01t q WHERE q.companyid = h.companyid AND q.target = 'OUTBOUND'
                            AND q.ref_no = h.receiptno AND q.status IN ('PENDING', 'PROCESSING'))
        AND (NOT EXISTS (SELECT 1 FROM outboundreturn02t x
                         WHERE x.companyid = d.companyid AND x.orgreceiptno = d.receiptno AND x.orglineno = d.lineno)
             OR EXISTS (SELECT 1 FROM (SELECT COALESCE(SUM(x.qty), 0) AS qty, COALESCE(SUM(x.weight), 0) AS weight
                                       FROM outboundreturn02t x
                                       WHERE x.companyid = d.companyid AND x.orgreceiptno = d.receiptno AND x.orglineno = d.lineno) r
                        WHERE d.qty - r.qty > 0 OR d.weight - r.weight > 0)))"""
    body = f"""FROM Outbound01t h
        JOIN Outbound02t d ON d.companyid = h.companyid AND d.receiptno = h.receiptno
        WHERE {where_sql} AND (%s = FALSE OR {returnable})"""
    key_params = (companyid, *params, bool(only_returnable))
    total = report_cache.count_rows(companyid, "SELECT COUNT(*) " + body, key_params)
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT h.receiptno, d.lineno " + body
                       + " ORDER BY h.receptdate DESC, h.receiptno DESC, d.lineno LIMIT %s OFFSET %s",
                       (*key_params, page_size, (page - 1) * page_size))
        keys = [(row[0], int(row[1])) for row in cursor.fetchall()]
        items = []
        if keys:
            cursor.execute(
                _lines_sql("h.companyid = %s AND h.receiptno = ANY(%s::varchar[])"   # 전표번호로 먼저 좁혀야 이 쪽 줄만 읽는다
                          " AND (h.receiptno, d.lineno) IN (SELECT * FROM unnest(%s::varchar[], %s::integer[]))"),
                (companyid, [k[0] for k in keys], [k[0] for k in keys], [k[1] for k in keys]),
            )
            found = {(row["receiptno"], int(row["lineno"])): row for row in (_row_dict(cursor, r) for r in cursor.fetchall())}
            items = [_finish_line(found[key]) for key in keys if key in found]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def list_originals(companyid: str, page: int, page_size: int, q: str = "", date_from: date | None = None,
                   date_to: date | None = None) -> dict:
    """원전표 불러오기 창: 매출전표 목록 (판 중량 · 반품한 중량 · 금액)."""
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
        cursor.execute(f"SELECT COUNT(*) FROM Outbound01t h WHERE {where_sql}", params)
        total = cursor.fetchone()[0]
        cursor.execute(
            f"""WITH page AS (
                    SELECT h.companyid, h.receiptno, h.receptdate, h.customcode, h.customname, h.manager
                    FROM Outbound01t h WHERE {where_sql}
                    ORDER BY h.receptdate DESC, h.receiptno DESC LIMIT %s OFFSET %s)
                SELECT p.receiptno, p.receptdate, p.customcode, p.customname, p.manager,
                       d.line_count, d.first_item, d.total_weight, d.supply_amount,
                       COALESCE(r.returned_weight, 0) AS returned_weight, COALESCE(r.returned_supply, 0) AS returned_supply
                FROM page p
                CROSS JOIN LATERAL (
                    SELECT COUNT(*)::integer AS line_count, (ARRAY_AGG(x.itemname ORDER BY x.lineno))[1] AS first_item,
                           COALESCE(SUM(x.weight), 0) AS total_weight, COALESCE(SUM(x.supplyamt), 0) AS supply_amount
                    FROM Outbound02t x WHERE x.companyid = p.companyid AND x.receiptno = p.receiptno) d
                LEFT JOIN LATERAL (SELECT SUM(y.weight) AS returned_weight, SUM(y.supplyamt) AS returned_supply
                                   FROM outboundreturn02t y
                                   WHERE y.companyid = p.companyid AND y.orgreceiptno = p.receiptno) r ON TRUE
                ORDER BY p.receptdate DESC, p.receiptno DESC""",
            (*params, page_size, (page - 1) * page_size),
        )
        items = [_row_dict(cursor, row) for row in cursor.fetchall()]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def get_original(companyid: str, receiptno: str) -> dict | None:
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT receiptno, receptdate, customcode, customname, manager, destination, description
               FROM Outbound01t WHERE companyid = %s AND receiptno = %s""",
            (companyid, receiptno),
        )
        row = cursor.fetchone()
        if not row:
            return None
        header = _row_dict(cursor, row)
        header["items"] = _org_lines(cursor, companyid, receiptno)
        cursor.execute(
            """SELECT requestno FROM approval_request01t
               WHERE companyid = %s AND target = 'OUTBOUND' AND ref_no = %s AND status IN ('PENDING', 'PROCESSING') LIMIT 1""",
            (companyid, receiptno),
        )
        found = cursor.fetchone()
        header["block_reason"] = f"원 매출의 승인 대기 요청({found[0]})이 있어 반품할 수 없습니다." if found else None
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
        where.append("EXISTS (SELECT 1 FROM outboundreturn02t AS wd WHERE wd.companyid = h.companyid AND wd.receiptno = h.receiptno "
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
        cursor.execute(f"SELECT COUNT(*) FROM outboundreturn01t h WHERE {where_sql}", params)
        total = cursor.fetchone()[0]
        if focus_receiptno.strip():
            cursor.execute(
                f"""SELECT position FROM (SELECT h.receiptno, ROW_NUMBER() OVER (ORDER BY h.receptdate DESC, h.receiptno DESC) AS position
                                         FROM outboundreturn01t h WHERE {where_sql}) o WHERE receiptno = %s""",
                (*params, focus_receiptno.strip()),
            )
            found = cursor.fetchone()
            if found:
                page = (int(found[0]) - 1) // page_size + 1
        cursor.execute(
            f"""WITH page AS (
                    SELECT h.* FROM outboundreturn01t h WHERE {where_sql}
                    ORDER BY h.receptdate DESC, h.receiptno DESC LIMIT %s OFFSET %s)
                SELECT p.receiptno, p.receptdate, p.customcode, p.customname, p.orgreceiptno, p.manager, p.description,
                       p.created_at, {_user('p.created_by', 'p.companyid')} AS created_by,
                       d.line_count, d.first_item, d.total_qty, d.total_weight, d.supply_amount, d.vat_amount, d.total_amount,
                       -- 수량단위별 수량 합계 (목록 소계를 '10EA, 2B/D' 로 보이려고)
                       (SELECT COALESCE(jsonb_object_agg(u.unit, u.qty), '{{}}'::jsonb)
                          FROM (SELECT COALESCE(qc.code_name, NULLIF(y.qtyunit, ''), 'EA') AS unit, SUM(y.qty) AS qty
                                  FROM outboundreturn02t y
                                  LEFT JOIN CodeMaster01t qc ON qc.companyid = y.companyid AND qc.groupcode = 'QTY' AND qc.code = y.qtyunit
                                 WHERE y.companyid = p.companyid AND y.receiptno = p.receiptno GROUP BY 1) u) AS qty_by_unit
                FROM page p
                CROSS JOIN LATERAL (
                    SELECT COUNT(*)::integer AS line_count, (ARRAY_AGG(x.itemname ORDER BY x.lineno))[1] AS first_item,
                           COALESCE(SUM(x.qty), 0) AS total_qty, COALESCE(SUM(x.weight), 0) AS total_weight,
                           COALESCE(SUM(x.supplyamt), 0) AS supply_amount, COALESCE(SUM(x.vat), 0) AS vat_amount,
                           COALESCE(SUM(x.unitamt), 0) AS total_amount
                    FROM outboundreturn02t x WHERE x.companyid = p.companyid AND x.receiptno = p.receiptno) d
                ORDER BY p.receptdate DESC, p.receiptno DESC""",
            (*params, page_size, (page - 1) * page_size),
        )
        items = [_row_dict(cursor, row) for row in cursor.fetchall()]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def get_return(companyid: str, receiptno: str) -> dict | None:
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT h.receiptno, h.receptdate, h.customcode, h.customname, h.orgreceiptno, o.receptdate AS orgreceptdate,
                       h.manager, h.description, h.created_at, {_user('h.created_by', 'h.companyid')} AS created_by,
                       h.updated_at, {_user('h.updated_by', 'h.companyid')} AS updated_by
                FROM outboundreturn01t h
                LEFT JOIN Outbound01t o ON o.companyid = h.companyid AND o.receiptno = h.orgreceiptno
                WHERE h.companyid = %s AND h.receiptno = %s""",
            (companyid, receiptno),
        )
        row = cursor.fetchone()
        if not row:
            return None
        header = _row_dict(cursor, row)
        cursor.execute(
            """SELECT x.lineno, x.orglineno, x.stocksourcetype, x.stocksourceno, x.stocksourceline, x.itemcode, x.itemname, x.productname,
                      x.materialname, x.surfacename, x.myrtle, x.thickness, x.width, x.length, x.qty, x.qtyunit, COALESCE((SELECT c.code_name FROM CodeMaster01t c WHERE c.companyid = x.companyid AND c.groupcode = 'QTY' AND c.code = x.qtyunit LIMIT 1), x.qtyunit) AS qtyunit_name, x.weight,
                      x.unit, x.unitprice, x.supplyamt, x.vat, x.unitamt, x.warehousecodename, x.description,
                      i.costamt, i.expamt, i.feeamt, s.qty AS lot_qty, s.weight AS lot_weight
               FROM outboundreturn02t x
               LEFT JOIN Iniop01t i ON i.companyid = x.companyid AND i.iniotype = 'IN' AND i.iniokind = 'SAL_RET'
                                   AND i.receiptno = x.receiptno AND i.lineno = x.lineno
               LEFT JOIN CurrentStock01t s ON s.companyid = x.companyid AND s.sourcetype = x.stocksourcetype
                                          AND s.sourceno = x.stocksourceno AND s.sourceline = x.stocksourceline
               WHERE x.companyid = %s AND x.receiptno = %s ORDER BY x.lineno""",
            (companyid, receiptno),
        )
        header["items"] = [_row_dict(cursor, row) for row in cursor.fetchall()]
        header.update(_edit_state(cursor, companyid, receiptno, header))
    return header


def _reused_by(cursor, companyid: str, lot_keys, since, exclude: str, limit: int = 3) -> list[str]:
    """반품으로 되돌린 재고를 그 뒤(반품일 이후)에 다시 쓴 전표번호 (매출 · 가공 · 재고이동) — 삭제 불가 안내에 보여 준다."""
    keys = sorted({(str(k[0]), str(k[1]), int(k[2])) for k in lot_keys})
    if not keys:
        return []
    cursor.execute(
        """WITH k(t, n, l) AS (SELECT * FROM unnest(%s::varchar[], %s::varchar[], %s::integer[]))
           SELECT docno FROM (
               SELECT h.receiptno AS docno, h.receptdate AS d FROM k
               JOIN Outbound02t d ON d.companyid = %s AND d.stocksourcetype = k.t AND d.stocksourceno = k.n AND d.stocksourceline = k.l
               JOIN Outbound01t h ON h.companyid = d.companyid AND h.receiptno = d.receiptno
               WHERE h.receptdate >= %s AND h.receiptno <> %s
               UNION
               SELECT p.processno, p.processdate FROM k
               JOIN Process02t d ON d.companyid = %s AND d.linetype = 'SOURCE' AND d.stocksourcetype = k.t
                                AND d.stocksourceno = k.n AND d.stocksourceline = k.l
               JOIN Process01t p ON p.companyid = d.companyid AND p.processno = d.processno
               WHERE p.processdate >= %s
               UNION
               SELECT h.receiptno, h.receptdate FROM k
               JOIN inoutmove02t d ON d.companyid = %s AND d.stocksourcetype = k.t AND d.stocksourceno = k.n AND d.stocksourceline = k.l
               JOIN inoutmove01t h ON h.companyid = d.companyid AND h.receiptno = d.receiptno
               WHERE h.receptdate >= %s
           ) used ORDER BY d DESC, docno DESC LIMIT %s""",
        ([k[0] for k in keys], [k[1] for k in keys], [k[2] for k in keys],
         companyid, since, exclude, companyid, since, companyid, since, limit),
    )
    return [row[0] for row in cursor.fetchall()]


def _reused_text(docs: list[str]) -> str:
    return f" (다시 쓴 전표: {', '.join(docs)})" if docs else ""


def _edit_state(cursor, companyid: str, receiptno: str, header: dict) -> dict:
    """삭제 버튼을 열지: 월마감 · 승인 대기 요청 · 되돌린 재고가 다시 쓰였는지. edit_lock_label = 화면 배지에 쓰는 짧은 사유."""
    lock = label = None
    through = month_close_module.closed_through(cursor, companyid)
    if through and header.get("receptdate") and header["receptdate"] <= through:
        lock, label = f"{through:%Y}년 {through.month}월까지 마감되어 삭제할 수 없습니다.", "월마감 · 삭제 불가"
    if not lock:
        cursor.execute(
            """SELECT requestno FROM approval_request01t
               WHERE companyid = %s AND target = 'OUTBOUND_RETURN' AND ref_no = %s AND status IN ('PENDING', 'PROCESSING')
               ORDER BY createdat LIMIT 1""",
            (companyid, receiptno),
        )
        found = cursor.fetchone()
        if found:
            lock, label = f"승인 대기 중인 요청({found[0]})이 있어 삭제할 수 없습니다.", "삭제 승인 대기"
    if not lock:
        need: dict = {}
        for line in header.get("items") or []:
            key = (line["stocksourceno"], line["stocksourceline"])
            qty, weight, lot_qty, lot_weight = need.get(key, (ZERO, ZERO, rs.dec(line["lot_qty"]), rs.dec(line["lot_weight"])))
            need[key] = (qty + rs.dec(line["qty"]), weight + rs.dec(line["weight"]), lot_qty, lot_weight)
        if any(qty > lot_qty or weight > lot_weight for qty, weight, lot_qty, lot_weight in need.values()):
            lot_keys = [(line.get("stocksourcetype") or "INBOUND", line["stocksourceno"], line["stocksourceline"])
                        for line in header.get("items") or []]
            docs = _reused_by(cursor, companyid, lot_keys, header.get("receptdate"), header.get("orgreceiptno") or "")
            lock = "되돌린 재고가 다시 매출 · 가공 · 이동되어 삭제할 수 없습니다." + _reused_text(docs)
            label = "재고 재사용 · 삭제 불가"
    return {"edit_lock": lock, "edit_lock_label": label}


def save_return(companyid: str, companyname: str, payload: dict, actor: str | None = None) -> dict:
    from services.control import Approval as approval_module   # 순환 참조 방지

    orgreceiptno = str(payload.get("orgreceiptno") or "").strip()
    receptdate = payload["receptdate"]
    if isinstance(receptdate, str):
        receptdate = date.fromisoformat(receptdate[:10])
    manager = str(payload.get("manager") or "").strip()
    description = str(payload.get("description") or "").strip()
    items = payload["items"]
    try:
        with _connect() as connection, connection.cursor() as cursor:
            idempotency.claim(cursor, companyid, payload, "OUTBOUND_RETURN", actor)
            cursor.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", (f"stand-stock:{companyid}",))
            # 원 매출 수정 · 삭제와 같은 전표 잠금 → 반품 저장 중에 원 매출이 바뀌지 않는다
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"outbound:{companyid}:{orgreceiptno}",))
            month_close_module.ensure_open(cursor, companyid, [receptdate], "등록")
            cursor.execute(
                """SELECT receptdate, customcode, customname, destination FROM Outbound01t
                   WHERE companyid = %s AND receiptno = %s FOR UPDATE""",
                (companyid, orgreceiptno),
            )
            header = cursor.fetchone()
            if not header:
                raise ValueError(f"원 매출전표를 찾을 수 없습니다: {orgreceiptno}")
            org_date, customcode, customname, _destination = header
            # 세금계산서가 나간 매출의 반품은 금액이 달라진다 → 먼저 수정발행 (수정세금계산서)
            tax_invoice_guard.ensure_not_invoiced(cursor, companyid, orgreceiptno, "반품 등록")
            if receptdate < org_date:
                raise ValueError(f"반품일은 원 매출일({org_date:%Y-%m-%d})보다 앞설 수 없습니다.")
            # 원 매출에 승인 대기 요청(수정 · 삭제 · 단가)이 있으면 반품하지 않는다
            approval_module.ensure_no_pending(cursor, companyid, "OUTBOUND", orgreceiptno)
            linenos = [int(item["orglineno"]) for item in items]
            cursor.execute(
                """SELECT * FROM Outbound02t WHERE companyid = %s AND receiptno = %s AND lineno = ANY(%s)
                   ORDER BY lineno FOR UPDATE""",
                (companyid, orgreceiptno, linenos),
            )
            org_lines = {int(row["lineno"]): row for row in (_row_dict(cursor, r) for r in cursor.fetchall())}
            missing = [str(n) for n in linenos if n not in org_lines]
            if missing:
                raise ValueError(f"원 매출전표에 없는 순번입니다: {', '.join(missing[:5])}")
            # 원 매출 때 빠진 원가 (수불장 출고 행)
            cursor.execute(
                """SELECT lineno, weight, costamt, expamt, feeamt FROM Iniop01t
                   WHERE companyid = %s AND iniotype = 'OUT' AND iniokind = 'OUT' AND receiptno = %s AND lineno = ANY(%s)""",
                (companyid, orgreceiptno, linenos),
            )
            sold_cost = {int(r[0]): [rs.dec(v) for v in r[1:]] for r in cursor.fetchall()}
            # 이미 반품한 양 · 금액 · 원가 (나눠 반품: 남은 것 기준으로 나누고 마지막은 남은 전부)
            cursor.execute(
                """SELECT x.orglineno, COALESCE(SUM(x.qty), 0), COALESCE(SUM(x.weight), 0), COALESCE(SUM(x.supplyamt), 0),
                          COALESCE(SUM(x.vat), 0), COALESCE(SUM(i.costamt), 0), COALESCE(SUM(i.expamt), 0), COALESCE(SUM(i.feeamt), 0)
                   FROM outboundreturn02t x
                   LEFT JOIN Iniop01t i ON i.companyid = x.companyid AND i.iniotype = 'IN' AND i.iniokind = 'SAL_RET'
                                       AND i.receiptno = x.receiptno AND i.lineno = x.lineno
                   WHERE x.companyid = %s AND x.orgreceiptno = %s AND x.orglineno = ANY(%s)
                   GROUP BY x.orglineno""",
                (companyid, orgreceiptno, linenos),
            )
            prior = {int(r[0]): [rs.dec(v) for v in r[1:]] for r in cursor.fetchall()}
            keys = {n: (org_lines[n]["stocksourcetype"], org_lines[n]["stocksourceno"], int(org_lines[n]["stocksourceline"]))
                    for n in linenos}
            lots = rs.lock_lots(cursor, companyid, keys.values())
            units = price_unit_module.load(cursor, companyid)

            receiptno = rs.next_receiptno(cursor, companyid, "outboundreturn01t", "RO")
            cursor.execute(
                """INSERT INTO outboundreturn01t (companyid, companyname, receiptno, receptdate, customcode, customname,
                                                  orgreceiptno, manager, description, subulyn, created_by)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'N', %s)""",
                (companyid, companyname, receiptno, receptdate, customcode, customname, orgreceiptno,
                 manager or None, description or None, actor or None),
            )
            lines = []
            for line_no, item in enumerate(items, start=1):
                n = int(item["orglineno"])
                org = org_lines[n]
                lot = lots.get(keys[n])
                label = f"{n}행 {org['itemname']}"
                if not lot:
                    raise ValueError(f"{label}: 원래 재고를 찾을 수 없어 반품할 수 없습니다.")
                if n not in sold_cost:
                    raise ValueError(f"{label}: 원 매출의 수불 내역을 찾을 수 없습니다. 관리자에게 문의해 주세요.")
                qty, weight = rs.dec(item["qty"]), rs.dec(item["weight"])
                done_qty, done_weight, done_supply, done_vat, done_cost, done_exp, done_fee = prior.get(n, [ZERO] * 7)
                left_qty, left_weight = rs.dec(org["qty"]) - done_qty, rs.dec(org["weight"]) - done_weight
                if qty > left_qty or weight > left_weight:
                    raise ValueError(f"{label}: 반품할 수 있는 양(수량 {max(left_qty, ZERO):,} · 중량 {max(left_weight, ZERO):,}kg)을 넘었습니다.")
                rs.ensure_whole_or_part(label, qty, weight, left_qty, left_weight)
                rs.ensure_weight_within_share(label, qty, weight, left_qty, left_weight)
                basis = price_unit_module.share_basis(price_unit_module.basis_of(units, org["unit"]))
                left_basis, this_basis = (left_qty, qty) if basis == "QTY" else (left_weight, weight)
                supply = rs.share(rs.dec(org["supplyamt"]) - done_supply, left_basis, this_basis)
                vat = rs.share(rs.dec(org["vat"]) - done_vat, left_basis, this_basis)
                _sold_weight, sold_c, sold_e, sold_f = sold_cost[n]
                cost, exp, fee = stock_cost_module.consume_parts(sold_c - done_cost, sold_e - done_exp, sold_f - done_fee,
                                                                 left_weight, weight)
                lines.append({
                    "lineno": line_no, "orglineno": n, "lot": lot, "key": keys[n],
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
                """INSERT INTO outboundreturn02t
                   (companyid, companyname, receiptno, lineno, orgreceiptno, orglineno, stocksourcetype, stocksourceno, stocksourceline,
                    itemcode, itemname, productname, surfacecode, surfacename, materialcode, materialname, myrtle,
                    thickness, width, length, qty, qtyunit, weight, adjweight, unit, unitprice, supplyamt, vat, unitamt,
                    warehousecode, warehousecodename, description, manager, created_by)
                   VALUES %s""",
                [(companyid, companyname, receiptno, line["lineno"], orgreceiptno, line["orglineno"], *line["key"],
                  line["itemcode"], line["itemname"], line["productname"], line["surfacecode"], line["surfacename"],
                  line["materialcode"], line["materialname"], line["myrtle"], line["thickness"], line["width"], line["length"],
                  line["qty"], line["qtyunit"], line["weight"], 0, line["unit"], line["unitprice"], line["supplyamt"], line["vat"],
                  line["unitamt"], line["warehousecode"], line["warehousecodename"], line["description"], manager or None,
                  actor or None) for line in lines],
            )
            rs.insert_ledger(cursor, companyid, companyname, receptdate, "IN", "SAL_RET", receiptno, customcode, customname,
                             manager, lines, actor)
            rs.apply_lots(cursor, companyid, [line["key"] for line in lines], lines, restore=True, actor=actor)
        return {"receiptno": receiptno, "saved_count": len(lines),
                "supply_amount": sum((line["supplyamt"] for line in lines), ZERO)}
    except ValueError:
        raise
    except Exception:
        logger.exception("Failed to save outbound return")
        raise


def return_amount(cursor, companyid: str, receiptno: str) -> Decimal:
    """매출반품 공급가 합계 (삭제 요청의 여신 확인 · 승인 금액)."""
    cursor.execute("SELECT COALESCE(SUM(supplyamt), 0) FROM outboundreturn02t WHERE companyid = %s AND receiptno = %s",
                   (companyid, receiptno))
    return rs.dec(cursor.fetchone()[0])


class ReturnManagerUpdateRequest(BaseModel):
    manager: str = Field(default="", max_length=100)


def update_return_manager(companyid: str, receiptno: str, manager: str, actor: str | None = None) -> int:
    """저장된 매출반품의 담당자만 바꾼다 (머리 · 줄 · 재고수불 행). 수량 · 금액 · 재고는 그대로. 마감된 달은 막는다."""
    normalized = (manager or "").strip() or None
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT receptdate FROM outboundreturn01t WHERE companyid = %s AND receiptno = %s", (companyid, receiptno))
        row = cursor.fetchone()
        if not row:
            raise ValueError("수정할 매출반품을 찾을 수 없습니다.")
        month_close_module.ensure_open(cursor, companyid, [row[0]], "수정")
        cursor.execute(
            """UPDATE outboundreturn01t SET manager = %s, updated_at = CURRENT_TIMESTAMP, updated_by = %s
               WHERE companyid = %s AND receiptno = %s""",
            (normalized, actor, companyid, receiptno),
        )
        cursor.execute(
            """UPDATE outboundreturn02t SET manager = %s, updated_at = CURRENT_TIMESTAMP, updated_by = %s
               WHERE companyid = %s AND receiptno = %s""",
            (normalized, actor, companyid, receiptno),
        )
        updated = cursor.rowcount
        cursor.execute(
            """UPDATE Iniop01t SET manager = %s, updated_at = CURRENT_TIMESTAMP, updated_by = COALESCE(%s, updated_by)
               WHERE companyid = %s AND iniotype = 'IN' AND iniokind = 'SAL_RET' AND receiptno = %s""",
            (normalized, actor, companyid, receiptno),
        )
    return updated


def delete_return(companyid: str, receiptno: str, actor: str | None = None) -> int:
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", (f"stand-stock:{companyid}",))
        # 잠금 순서는 저장과 같게: 원 매출 전표 잠금 → 월마감 확인 → 반품 머리 행 (순서가 엇갈리면 월마감 대기와 겹칠 때 교착)
        cursor.execute("SELECT orgreceiptno FROM outboundreturn01t WHERE companyid = %s AND receiptno = %s", (companyid, receiptno))
        found = cursor.fetchone()
        if not found:
            return 0
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"outbound:{companyid}:{found[0]}",))
        cursor.execute("SELECT receptdate, orgreceiptno FROM outboundreturn01t WHERE companyid = %s AND receiptno = %s",
                       (companyid, receiptno))
        row = cursor.fetchone()
        if not row:
            return 0
        month_close_module.ensure_open(cursor, companyid, [row[0]], "삭제")
        cursor.execute("SELECT 1 FROM outboundreturn01t WHERE companyid = %s AND receiptno = %s FOR UPDATE", (companyid, receiptno))
        if not cursor.fetchone():
            return 0
        tax_invoice_guard.ensure_not_invoiced(cursor, companyid, row[1], "반품 삭제")
        cursor.execute(
            """SELECT lineno, stocksourcetype, stocksourceno, stocksourceline FROM outboundreturn02t
               WHERE companyid = %s AND receiptno = %s ORDER BY lineno""",
            (companyid, receiptno),
        )
        keys = {int(r[0]): (r[1], r[2], int(r[3])) for r in cursor.fetchall()}
        movements = rs.ledger_rows(cursor, companyid, "IN", "SAL_RET", receiptno)
        if len(movements) != len(keys) or any(int(m["lineno"]) not in keys for m in movements):
            raise ValueError("반품 수불 내역이 반품 줄과 맞지 않아 삭제하지 못했습니다. 관리자에게 문의해 주세요.")
        lot_keys = [keys[int(m["lineno"])] for m in movements]
        lots = rs.lock_lots(cursor, companyid, lot_keys)
        # 되돌린 재고를 다시 빼는 것: 그 사이 다시 팔렸거나(남은 양 부족) 주문 연결 · 확정 계획 · 승인 예약에 잡혔으면 불가
        need: dict = {}
        for key, movement in zip(lot_keys, movements):
            total = need.setdefault(key, [ZERO, ZERO, ZERO, ZERO, ZERO])
            for index, field in enumerate(("qty", "weight", "costamt", "expamt", "feeamt")):
                total[index] += rs.dec(movement[field])
        for key, (qty, weight, cost, exp, fee) in need.items():
            lot = lots.get(key)
            if not lot or qty > rs.dec(lot["qty"]) or weight > rs.dec(lot["weight"]):
                docs = _reused_by(cursor, companyid, [key], row[0], row[1])
                raise ValueError(f"되돌린 재고({key[1]} / {key[2]})가 다시 매출 · 가공 · 이동되어 매출반품을 삭제할 수 없습니다."
                                 + _reused_text(docs))
            rs.ensure_whole_or_part(f"재고 {key[1]} / {key[2]}", qty, weight, lot["qty"], lot["weight"])
            if weight == rs.dec(lot["weight"]) and (cost != rs.dec(lot["costamt"]) or exp != rs.dec(lot["expamt"])
                                                    or fee != rs.dec(lot["feeamt"])):
                raise ValueError(f"재고 {key[1]} / {key[2]}의 원가가 반품 때와 달라져 매출반품을 삭제할 수 없습니다. 관리자에게 문의해 주세요.")
        ensure_not_linked(cursor, companyid, set(need), action="반품 삭제")
        reservation_module.ensure_not_reserved(cursor, companyid, {key: (v[0], v[1]) for key, v in need.items()})
        rs.apply_lots(cursor, companyid, lot_keys, movements, restore=False, actor=actor)
        rs.delete_ledger(cursor, companyid, "IN", "SAL_RET", receiptno, len(movements))
        cursor.execute("DELETE FROM outboundreturn01t WHERE companyid = %s AND receiptno = %s", (companyid, receiptno))
        return 1
