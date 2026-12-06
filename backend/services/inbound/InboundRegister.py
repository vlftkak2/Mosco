from psycopg2.extras import execute_values
import logging
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from psycopg2 import IntegrityError
import idempotency
import db as _shared_db
from pydantic import BaseModel, Field, field_validator, model_validator

from services.closing import MonthClose as month_close_module
from services.inventory import CurrentStock as current_stock_module
from services.inventory import stock_cost as stock_cost_module
from services.control import reservation as reservation_module
from services.masterdata import PriceUnit as price_unit_module
from validation_messages import josa

logger = logging.getLogger(__name__)

# Connections come from the single shared pool (backend/db.py).
_connect = _shared_db.connect


class InboundDetailInput(BaseModel):
    receptdate: date | None = None
    customcode: str = Field(default="", max_length=50)
    customname: str = Field(default="", max_length=100)
    itemcode: str = Field(min_length=1, max_length=100)
    itemname: str = Field(min_length=1, max_length=150)
    productname: str = Field(default="", max_length=100)
    materialcode: str = Field(default="", max_length=50)
    materialname: str = Field(default="", max_length=100)
    surfacecode: str = Field(default="", max_length=50)
    surfacename: str = Field(default="", max_length=100)
    myrtle: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=3)
    thickness: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=3)
    width: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=3)
    length: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=3)
    qtyunit: str = Field(min_length=1, max_length=20)
    qty: Decimal = Field(gt=0, max_digits=15, decimal_places=3)
    unitprice: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    supplyamt: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=2)
    vat: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=2)
    weight: Decimal = Field(gt=0, max_digits=15, decimal_places=3)
    warehousecode: str = Field(min_length=1, max_length=50)
    warehousecodename: str = Field(min_length=1, max_length=50)
    unit: str = Field(min_length=1, max_length=20)
    description: str = Field(default="", max_length=500)  # 상세 비고

    @field_validator("myrtle", "thickness", "width", "length", mode="before")
    @classmethod
    def blank_dimension_to_none(cls, value):
        return None if value is None or not str(value).strip() else value

    @field_validator("supplyamt", "vat", mode="before")
    @classmethod
    def blank_amount_to_none(cls, value):
        return None if value is None or not str(value).strip() else value

    @field_validator("customcode", "customname", "itemcode", "itemname", "productname", "materialcode", "materialname", "surfacecode", "surfacename", "qtyunit", "warehousecode", "warehousecodename", "unit", "description")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def require_item_fields(self):
        if not self.itemcode or not self.itemname or not self.unit or not self.qtyunit or not self.warehousecode:
            raise ValueError("품목 행의 품목코드, 품목명, 수량, 수량단위, 창고, 단가기준을 모두 입력해 주세요.")
        if not self.materialcode or not self.materialname:
            raise ValueError("품목 행의 강종을 입력해 주세요.")
        return self


class InboundExpenseInput(BaseModel):
    costcode: str = Field(default="", max_length=50)
    costname: str = Field(min_length=1, max_length=100)
    supplyamt: Decimal = Field(ge=0, max_digits=15, decimal_places=2)   # 금액은 소수 둘째 자리까지
    vat: Decimal = Field(ge=0, max_digits=15, decimal_places=2)
    customcode: str = Field(default="", max_length=100)
    customname: str = Field(default="", max_length=150)
    purchaseyn: str = Field(default="N", pattern="^[YN]$")
    description: str = Field(default="", max_length=500)

    @field_validator("costcode", "costname", "customcode", "customname", "purchaseyn", "description")
    @classmethod
    def strip_expense_text(cls, value: str) -> str:
        return value.strip()


class InboundSaveRequest(BaseModel):
    receiptno: str = Field(default="", max_length=100)
    receptdate: date
    customcode: str = Field(default="", max_length=50)
    customname: str = Field(default="", max_length=100)
    manager: str = Field(default="", max_length=100)
    description: str = Field(default="", max_length=500)
    is_new: bool = False
    items: list[InboundDetailInput] = Field(min_length=1, max_length=10000)
    expenses: list[InboundExpenseInput] = Field(default_factory=list, max_length=1000)
    request_key: str | None = Field(default=None, max_length=64)   # 중복 저장 방지 (화면이 새 전표마다 만드는 UUID)

    @field_validator("receiptno", "customcode", "customname", "manager", "description")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def require_header_fields(self):
        if not self.is_new and not self.receiptno:
            raise ValueError("수정할 입고전표번호가 없습니다.")
        return self


class InboundManagerUpdateRequest(BaseModel):
    manager: str = Field(default="", max_length=100)

    @field_validator("manager")
    @classmethod
    def strip_manager(cls, value: str) -> str:
        return value.strip()


def _row_dict(cursor, row):
    return dict(zip((column[0] for column in cursor.description), row))


def _calculate_unit_amount(
    weight: Decimal,
    qty: Decimal,
    length: Decimal | None,
    unitprice: Decimal,
    basis: str,
) -> Decimal:
    """공급가 = 기준량 × 단가. 계산 기준(basis)은 단가단위의 '계산 기준' (PriceUnit.basis_of)."""
    return price_unit_module.supply_amount(basis, weight, qty, length, unitprice)


def list_receipts(
    companyid: str,
    page: int,
    page_size: int,
    query: str = "",
    date_from: date | None = None,
    date_to: date | None = None,
    receiptno: str = "",
    customer: str = "",
    customcode: str = "",
    customname: str = "",
    warehouse: str = "",
    focus_receiptno: str = "",
):
    where = ["h.companyid = %s"]
    params: list = [companyid]
    if receiptno.strip():
        where.append("h.receiptno ILIKE %s")
        params.append(f"%{receiptno.strip()}%")
    for column, value in (("h.customcode", customcode), ("h.customname", customname)):
        if value.strip():
            where.append(f"{column} ILIKE %s")
            params.append(f"%{value.strip()}%")
    if customer.strip():
        pattern = f"%{customer.strip()}%"
        where.append("(h.customcode ILIKE %s OR h.customname ILIKE %s)")
        params.extend((pattern, pattern))
    if date_from:
        where.append("h.receptdate >= %s")
        params.append(date_from)
    if date_to:
        where.append("h.receptdate <= %s")
        params.append(date_to)
    if warehouse.strip():
        where.append("EXISTS (SELECT 1 FROM Inbound02t AS wd WHERE wd.companyid = h.companyid AND wd.receiptno = h.receiptno AND (wd.warehousecode ILIKE %s OR wd.warehousecodename ILIKE %s))")
        pattern = f"%{warehouse.strip()}%"
        params.extend((pattern, pattern))
    search = query.strip()
    if search:
        pattern = f"%{search}%"
        where.append("(h.receiptno ILIKE %s OR h.customcode ILIKE %s OR h.customname ILIKE %s)")
        params.extend((pattern, pattern, pattern))
    where_sql = " AND ".join(where)

    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"SELECT COUNT(*) FROM Inbound01t AS h WHERE {where_sql}", params)
        total = cursor.fetchone()[0]
        if focus_receiptno.strip():
            # 저장한 전표가 들어 있는 쪽: 목록과 같은 정렬(매입일자, 매입처명, 전표번호)에서 몇 번째인지. 조건에 안 맞으면 요청한 쪽 그대로
            cursor.execute(
                f"""SELECT position FROM (
                        SELECT h.receiptno, ROW_NUMBER() OVER (ORDER BY h.receptdate ASC, h.customname ASC, h.receiptno ASC) AS position
                        FROM Inbound01t AS h WHERE {where_sql}) AS ordered
                    WHERE receiptno = %s""",
                (*params, focus_receiptno.strip()),
            )
            found = cursor.fetchone()
            if found:
                page = (int(found[0]) - 1) // page_size + 1
        # 헤더만 먼저 정렬·페이징한 뒤 그 전표들의 상세·기타비용만 집계한다 (전체 전표 집계 후 자르지 않음).
        cursor.execute(
            f"""
            WITH page AS (
                SELECT h.companyid, h.receiptno, h.receptdate, h.customcode, h.customname, h.manager,
                       h.description, h.subulyn, h.created_at, h.created_by
                FROM Inbound01t AS h
                WHERE {where_sql}
                ORDER BY h.receptdate ASC, h.customname ASC, h.receiptno ASC
                LIMIT %s OFFSET %s
            )
            SELECT p.receiptno, p.receptdate, p.customcode, p.customname, p.manager,
                   p.description,
                   p.subulyn, p.created_at,
                   COALESCE((SELECT u.username FROM user01t u WHERE u.email = p.created_by ORDER BY (u.companyid = p.companyid) DESC, u.companyid LIMIT 1), p.created_by) AS created_by,
                   d.line_count, d.warehousecode, d.warehousecodename, d.total_qty, d.qtyunit,
                   d.total_weight, d.unit, d.supply_amount, d.vat_amount,
                   (d.supply_amount + d.vat_amount)::numeric(15, 2) AS total_amount,
                   COALESCE(e.other_cost_amount, 0)::numeric(15, 2) AS other_cost_amount
            FROM page AS p
            CROSS JOIN LATERAL (
                SELECT COUNT(d.lineno)::integer AS line_count,
                       STRING_AGG(DISTINCT NULLIF(d.warehousecode, ''), ', ') AS warehousecode,
                       STRING_AGG(DISTINCT NULLIF(d.warehousecodename, ''), ', ') AS warehousecodename,
                       COALESCE(SUM(d.qty), 0)::numeric(15, 3) AS total_qty,
                       STRING_AGG(DISTINCT NULLIF(d.qtyunit, ''), ', ') AS qtyunit,
                       COALESCE(SUM(d.weight), 0)::numeric(15, 3) AS total_weight,
                       STRING_AGG(DISTINCT NULLIF(d.unit, ''), ', ') AS unit,
                       COALESCE(SUM(COALESCE(d.supplyamt, d.unitamt)), 0)::numeric(15, 2) AS supply_amount,
                       COALESCE(SUM(COALESCE(d.vat, ROUND(COALESCE(d.supplyamt, d.unitamt, 0) * 0.1, 2))), 0)::numeric(15, 2) AS vat_amount
                FROM Inbound02t AS d
                WHERE d.companyid = p.companyid AND d.receiptno = p.receiptno
            ) AS d
            LEFT JOIN LATERAL (
                SELECT SUM(e.totalamt) AS other_cost_amount
                FROM Inbound03t AS e
                WHERE e.companyid = p.companyid AND e.receiptno = p.receiptno
            ) AS e ON TRUE
            ORDER BY p.receptdate ASC, p.customname ASC, p.receiptno ASC
            """,
            (*params, page_size, (page - 1) * page_size),
        )
        receipts = [_row_dict(cursor, row) for row in cursor.fetchall()]
    return {"receipts": receipts, "total": total, "page": page, "page_size": page_size}


def get_receipt(companyid: str, receiptno: str):
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT h.companyid, h.companyname, h.receiptno, h.receptdate, h.customcode, h.customname, h.manager,
                      h.description,
                      COALESCE(h.subulyn, 'N') AS subulyn,
                      h.created_at, h.updated_at
               FROM Inbound01t AS h WHERE h.companyid = %s AND h.receiptno = %s""",
            (companyid, receiptno),
        )
        header_row = cursor.fetchone()
        if not header_row:
            return None
        header = _row_dict(cursor, header_row)
        cursor.execute(
            """SELECT d.companyid, d.companyname, d.receiptno, d.lineno, d.itemcode, d.itemname, d.productname,
                      h.receptdate AS receptdate,
                      h.customcode AS customcode,
                      h.customname AS customname,
                      d.thickness, d.width, d.length, d.qty, d.qtyunit,
                      d.weight, d.unit, d.unitprice, d.supplyamt, d.vat, d.unitamt,
                      d.warehousecode, d.warehousecodename, d.materialcode, d.materialname,
                      d.surfacecode, d.surfacename, d.myrtle, h.manager AS manager, d.description,
                      d.created_at, COALESCE(d.updated_at, h.updated_at) AS updated_at,
                      COALESCE((SELECT u.username FROM user01t u WHERE u.email = d.created_by ORDER BY (u.companyid = d.companyid) DESC, u.companyid LIMIT 1), d.created_by) AS created_by,
                      COALESCE((SELECT u.username FROM user01t u WHERE u.email = COALESCE(d.updated_by, h.updated_by) ORDER BY (u.companyid = h.companyid) DESC, u.companyid LIMIT 1),
                               COALESCE(d.updated_by, h.updated_by)) AS updated_by
               FROM Inbound02t AS d
               JOIN Inbound01t AS h ON h.companyid = d.companyid AND h.receiptno = d.receiptno
               WHERE d.companyid = %s AND d.receiptno = %s
               ORDER BY d.lineno""",
            (companyid, receiptno),
        )
        header["items"] = [_row_dict(cursor, row) for row in cursor.fetchall()]
        cursor.execute(
            """SELECT companyid, companyname, receiptno, lineno, costcode, costname,
                      supplyamt, vat, totalamt, customcode, customname, purchaseyn, description,
                      created_at, updated_at
               FROM Inbound03t WHERE companyid = %s AND receiptno = %s ORDER BY lineno""",
            (companyid, receiptno),
        )
        header["expenses"] = [_row_dict(cursor, row) for row in cursor.fetchall()]
        header["delete_lock_label"], header["delete_lock"], header["delete_lock_docs"] = _delete_lock(
            cursor, companyid, receiptno, header.get("receptdate"))
        # 담당자 칸을 잠그는 사유 (월마감 · 이 전표의 승인 대기 요청) — 서버의 담당자 수정 검사와 같은 조건. 수불 확정은 화면이 따로 잠근다
        header["edit_lock"] = (_edit_lock(cursor, companyid, receiptno, header.get("receptdate")) or (None, None))[1]
    return header


def _edit_lock(cursor, companyid: str, receiptno: str, receptdate) -> tuple[str, str] | None:
    """담당자 수정 · 삭제를 모두 막는 사유 (배지 문구, 안내 문구): 월마감 / 이 전표에 대기 중인 승인요청.
    서버 검사와 같은 조건 — 담당자 수정 = month_close.ensure_open + Approval.ensure_no_pending, 삭제 = 같은 둘."""
    through = month_close_module.closed_through(cursor, companyid)
    day = month_close_module._to_date(receptdate)
    if through and day and day <= through:
        return "월마감 · 수정 불가", (f"{through:%Y}년 {through.month}월까지 마감되어 {day:%Y-%m-%d} 일자 전표는 수정 · 삭제할 수 없습니다. "
                                    "월마감 관리에서 마감을 취소한 뒤 다시 시도해 주세요.")
    cursor.execute(
        """SELECT requestno FROM approval_request01t
           WHERE companyid = %s AND target = 'INBOUND' AND ref_no = %s AND status IN ('PENDING', 'PROCESSING')
           ORDER BY createdat LIMIT 1""",
        (companyid, receiptno),
    )
    pending = cursor.fetchone()
    if pending:
        return ("승인 대기 · 수정 불가",
                f"승인 대기 중인 요청({pending[0]})이 있어 수정 · 삭제할 수 없습니다. 요청이 처리된 뒤 다시 시도해 주세요.")
    return None


def _delete_lock(cursor, companyid: str, receiptno: str, receptdate) -> tuple[str | None, str | None, list[dict]]:
    """삭제를 막는 사유 (배지 문구, 삭제 창 문구, 막는 전표 목록) — delete_receipt 와 같은 조건. 수불 확정은 화면이 따로 표시한다.
    막는 전표 목록 = [{"kind": "매출", "nos": [...최대 20건], "count": 전체 건수}, ...] (화면이 배지를 누르면 보여 준다)"""
    locked = _edit_lock(cursor, companyid, receiptno, receptdate)
    if locked:
        return locked[0], locked[1], []

    def docs(kind: str, sql: str) -> dict | None:
        cursor.execute(f"SELECT no, COUNT(*) OVER () FROM ({sql}) AS t ORDER BY no LIMIT 20", (companyid, receiptno))
        rows = cursor.fetchall()
        return {"kind": kind, "nos": [row[0] for row in rows], "count": int(rows[0][1])} if rows else None

    returned = docs("매입반품", "SELECT DISTINCT receiptno AS no FROM inboundreturn01t WHERE companyid = %s AND orgreceiptno = %s")
    if returned:
        more = f" 외 {returned['count'] - 1}건" if returned["count"] > 1 else ""
        return ("반품 등록 · 삭제 불가",
                f"매입반품({returned['nos'][0]}{more})이 등록된 입고전표는 삭제할 수 없습니다. 매입반품을 먼저 삭제해 주세요.", [returned])
    used = [found for found in (
        docs("매출", """SELECT DISTINCT receiptno AS no FROM Outbound02t
                         WHERE companyid = %s AND stocksourcetype = 'INBOUND' AND stocksourceno = %s"""),
        docs("가공", """SELECT DISTINCT processno AS no FROM Process02t
                         WHERE companyid = %s AND linetype = 'SOURCE' AND stocksourcetype = 'INBOUND' AND stocksourceno = %s"""),
        docs("재고이동", """SELECT DISTINCT receiptno AS no FROM inoutmove02t
                           WHERE companyid = %s AND stocksourcetype = 'INBOUND' AND stocksourceno = %s"""),
    ) if found]
    if used:
        names = "·".join(found["kind"] for found in used)
        return (f"{names} 사용 · 삭제 불가",
                f"입고 재고가 {names}에 사용되어 입고전표를 삭제할 수 없습니다. {names} 전표를 먼저 삭제해 주세요.", used)
    # 다른 승인요청(매입반품 등록 · 매출 등)이 이 입고 재고를 예약했으면 삭제를 막는다 (delete_receipt 와 같은 조건)
    reserved = _reserving_requests(cursor, companyid, receiptno)
    if reserved:
        return ("승인 대기 · 삭제 불가",
                f"이 입고 재고가 승인 대기 중인 요청({', '.join(reserved[:3])}{' 외' if len(reserved) > 3 else ''})에 예약되어 "
                "입고전표를 삭제할 수 없습니다. 요청이 처리된 뒤 다시 시도해 주세요.",
                [{"kind": "승인요청", "nos": reserved[:20], "count": len(reserved)}])
    return None, None, []


def _reserving_requests(cursor, companyid: str, receiptno: str) -> list[str]:
    """이 입고의 재고(LOT)를 예약한 대기 중 승인요청 번호 (승인 실행 중인 요청 자신은 제외)."""
    cursor.execute(
        "SELECT lineno FROM Inbound02t WHERE companyid = %s AND receiptno = %s",
        (companyid, receiptno),
    )
    keys = [("INBOUND", receiptno, int(row[0] or 0)) for row in cursor.fetchall()]
    taken = reservation_module.reserved_by_others(cursor, companyid, keys)
    return sorted({no.strip() for requests in taken.values() for no in requests.split(",") if no.strip()})


def _next_receiptno(cursor, companyid: str) -> str:
    today = datetime.now(ZoneInfo("Asia/Seoul")).date()
    prefix = f"IN{today:%Y%m%d}"
    cursor.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"inbound-sequence:{companyid}:{prefix}",),
    )
    suffix_start = len(prefix) + 1
    cursor.execute(
        """SELECT COALESCE(MAX(substring(receiptno FROM %s)::bigint), 0)
           FROM Inbound01t
           WHERE companyid = %s
             AND receiptno LIKE %s   -- 접두어 검색: (companyid, receiptno varchar_pattern_ops) 인덱스로 그날 번호만 읽는다
             AND substring(receiptno FROM %s) ~ '^[0-9]{1,18}$'""",
        (suffix_start, companyid, prefix + "%", suffix_start),
    )
    next_sequence = cursor.fetchone()[0] + 1
    return f"{prefix}{next_sequence:05d}"


def _insert_inbound_expenses(cursor, companyid: str, companyname: str, receiptno: str,
                             expenses: list[dict], actor: str | None = None):
    if not expenses:
        return
    values = []
    for index, expense in enumerate(expenses, start=1):
        costcode = str(expense.get("costcode") or "").strip()
        costname = str(expense.get("costname") or "").strip()
        if not costname:
            raise ValueError(f"{index}행 기타비용 구분을 입력해 주세요.")
        if costcode:
            cursor.execute(
                """SELECT code_name FROM CodeMaster01t
                   WHERE companyid = %s AND groupcode = 'OTHER_COST' AND code = %s
                     AND UPPER(BTRIM(use_yn)) = 'Y' LIMIT 1""",
                (companyid, costcode),
            )
            option = cursor.fetchone()
            if not option:
                raise ValueError(f"{index}행 비용 구분이 사용 중인 일반코드가 아닙니다.")
            if costname.casefold() != str(option[0] or "").strip().casefold():
                raise ValueError(f"{index}행 비용 구분 코드와 이름이 일치하지 않습니다.")
        else:
            # 이름만 온 경우(API 등): 사용 중인 기타비용 코드 중 이름이 같은 것이 정확히 하나일 때만 그 코드로 저장
            cursor.execute(
                """SELECT code, code_name FROM CodeMaster01t
                   WHERE companyid = %s AND groupcode = 'OTHER_COST'
                     AND UPPER(BTRIM(use_yn)) = 'Y'
                     AND LOWER(BTRIM(COALESCE(code_name, ''))) = LOWER(%s)
                   LIMIT 2""",
                (companyid, costname),
            )
            matches = cursor.fetchall()
            if len(matches) != 1:
                raise ValueError(
                    f"{index}행 기타비용 구분 "
                    + (josa(f"'{costname}'", "이가") + " 사용 중인 일반코드에 여러 개 있습니다." if matches
                       else josa(f"'{costname}'", "은는") + " 사용 중인 일반코드가 아닙니다.")
                    + " 목록에서 선택해 주세요."
                )
            costcode = str(matches[0][0]).strip()
            costname = str(matches[0][1] or costname).strip()

        customcode = str(expense.get("customcode") or "").strip()
        customname = str(expense.get("customname") or "").strip()
        if customcode:
            cursor.execute(
                """SELECT customername FROM customer01t
                   WHERE companyid = %s AND customercode = %s AND UPPER(BTRIM(useyn)) = 'Y' LIMIT 1""",
                (companyid, customcode),
            )
            customer = cursor.fetchone()
            if not customer:
                raise ValueError(f"{index}행 기타비용 거래처를 찾을 수 없습니다.")
            actual_name = str(customer[0] or "").strip()
            if customname and customname.casefold() != actual_name.casefold():
                raise ValueError(f"{index}행 기타비용 거래처 코드와 이름이 일치하지 않습니다.")
            customname = actual_name
        elif customname:
            raise ValueError(f"{index}행 기타비용 거래처는 자동완성 목록에서 선택해 주세요.")
        else:
            # 화면과 같은 규칙: 매입 기타비용은 거래처가 필수 (매입처 부담이면 매입처를 선택, 12/06)
            raise ValueError(f"기타비용 {index}행의 거래처를 입력해 주세요.")

        supplyamt = Decimal(str(expense.get("supplyamt") or 0))
        vat = Decimal(str(expense.get("vat") or 0))
        values.append((
            companyid, companyname, receiptno, index, costcode or None, costname,
            supplyamt, vat, supplyamt + vat, customcode, customname,
            str(expense.get("purchaseyn") or "N").strip().upper(),
            str(expense.get("description") or "").strip() or None,
            actor or None,
        ))
    execute_values(
        cursor,
        """INSERT INTO Inbound03t
           (companyid, companyname, receiptno, lineno, costcode, costname,
            supplyamt, vat, totalamt, customcode, customname, purchaseyn, description, created_by)
           VALUES %s""",
        values,
        page_size=1000,
    )


def save_receipt(companyid: str, companyname: str, payload: dict, actor: str | None = None):
    if not payload.get("is_new"):
        raise ValueError("저장된 입고전표는 수정할 수 없습니다. 신규 전표로 등록해 주세요.")
    receiptno = (payload.get("receiptno") or "").strip()
    items = payload["items"]
    default_customcode = (payload.get("customcode") or "").strip()
    default_receptdate = payload.get("receptdate")
    default_manager = (payload.get("manager") or "").strip()
    for item in items:
        item["customcode"] = (item.get("customcode") or default_customcode).strip()
        item["customname"] = (item.get("customname") or "").strip()
        item["receptdate"] = item.get("receptdate") or default_receptdate
    missing_rows = [str(index) for index, item in enumerate(items, start=1)
                    if (not item["customcode"] and not item["customname"]) or not item["receptdate"]]
    if missing_rows:
        raise ValueError(f"{', '.join(missing_rows[:5])}행: 입고일자와 거래처를 입력해 주세요.")
    if not default_receptdate and not items[0].get("receptdate"):
        raise ValueError("입고일자를 입력해 주세요.")
    try:
        with _connect() as connection, connection.cursor() as cursor:
            # Shared company stock lock: inbound/outbound saves run concurrently with each other
            # (stock rows are row-locked), while opening stock / transfer / processing still take
            # the exclusive lock and therefore never overlap with them (same as before).
            idempotency.claim(cursor, companyid, payload, "INBOUND", actor)
            cursor.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", (f"stand-stock:{companyid}",))
            month_close_module.ensure_open(cursor, companyid, [item["receptdate"] for item in items], "등록")
            customer_codes = list(dict.fromkeys(item["customcode"] for item in items if item["customcode"]))
            customer_tokens = list(dict.fromkeys(
                item["customname"].strip().lower() for item in items if not item["customcode"] and item["customname"].strip()
            ))
            cursor.execute(
                """SELECT customercode, customername FROM customer01t
                   WHERE companyid = %s AND UPPER(BTRIM(useyn)) = 'Y'
                     AND (customercode = ANY(%s) OR LOWER(BTRIM(customername)) = ANY(%s)
                          OR LOWER(BTRIM(customercode)) = ANY(%s))""",
                (companyid, customer_codes, customer_tokens, customer_tokens),
            )
            customer_names = {code: name or "" for code, name in cursor.fetchall()}
            customer_tokens_by_value = {}
            for code, name in customer_names.items():
                for token in (str(code).strip().lower(), str(name).strip().lower()):
                    if token:
                        customer_tokens_by_value.setdefault(token, set()).add(code)
            for index, item in enumerate(items, start=1):
                if not item["customcode"]:
                    matches = customer_tokens_by_value.get(item["customname"].strip().lower(), set())
                    if len(matches) != 1:
                        raise ValueError(f"{index}행 거래처를 찾을 수 없습니다. 거래처 자동완성에서 등록된 거래처를 선택해 주세요.")
                    item["customcode"] = next(iter(matches))
                customer_name = customer_names.get(item["customcode"])
                if customer_name is None:
                    raise ValueError(f"{index}행 거래처코드({item['customcode']})를 사용할 수 없습니다. 거래처관리에서 등록 · 사용 여부를 확인해 주세요.")
                if item["customname"] and item["customname"].strip().lower() not in {
                    customer_name.strip().lower(), item["customcode"].strip().lower()
                }:
                    raise ValueError(f"{index}행 거래처명과 거래처코드가 서로 다른 거래처를 가리킵니다. 거래처 자동완성에서 다시 선택해 주세요: {item['customcode']} / {customer_name}")
                item["customname"] = customer_name
            grouped_items = {}
            for item in items:
                warehousecode = (item.get("warehousecode") or "").strip()
                group_key = (item["receptdate"], item["customcode"], warehousecode)
                grouped_items.setdefault(group_key, []).append(item)

            expenses = payload.get("expenses") or []
            if expenses and len(grouped_items) != 1:
                raise ValueError("기타비용은 하나의 입고전표에 연결해야 합니다. 매입처·창고·입고일자를 하나로 맞춘 뒤 저장해 주세요.")

            item_codes = list(dict.fromkeys(item["itemcode"].strip() for item in items))
            cursor.execute(
                """SELECT groupcode, code, code_name FROM CodeMaster01t
                   WHERE companyid = %s AND groupcode = ANY(%s)
                     AND UPPER(BTRIM(use_yn)) = 'Y'""",
                (companyid, ["PRICE_UNIT", "QTY", "WAREHOUSE", "MATERIAL", "SURFACE"]),
            )
            active_units = {groupcode: set() for groupcode in ("PRICE_UNIT", "QTY", "WAREHOUSE", "MATERIAL", "SURFACE")}
            price_unit_names = {}
            active_price_unit_values = set()
            active_quantity_unit_values = set()
            warehouse_names = {}
            general_code_names = {"MATERIAL": {}, "SURFACE": {}}
            for groupcode, code, code_name in cursor.fetchall():
                active_units[groupcode].add(code)
                if groupcode == "PRICE_UNIT":
                    price_unit_names[code] = code_name or ""
                    active_price_unit_values.add(code)
                    if code_name:
                        active_price_unit_values.add(code_name)
                elif groupcode == "QTY":
                    active_quantity_unit_values.add(code)
                    active_quantity_unit_values.add(code_name or code)
                elif groupcode == "WAREHOUSE":
                    warehouse_names[code] = code_name or ""
                elif groupcode in general_code_names:
                    general_code_names[groupcode][code] = code_name or code
            price_bases = price_unit_module.load(cursor, companyid)
            unit_errors = []
            for index, item in enumerate(items, start=1):
                price_unit = item["unit"].strip()
                quantity_unit = item["qtyunit"].strip()
                if price_unit not in active_price_unit_values:
                    unit_errors.append(f"{index}행 단가기준({price_unit})이 없거나 사용중지 상태입니다")
                if quantity_unit not in active_quantity_unit_values:
                    unit_errors.append(f"{index}행 수량단위({quantity_unit})가 없거나 사용중지 상태입니다")
                warehouse_code = (item.get("warehousecode") or "").strip()
                if warehouse_code and warehouse_code not in active_units["WAREHOUSE"]:
                    unit_errors.append(f"{index}행 창고({warehouse_code})를 사용할 수 없습니다. 기초코드 관리에서 등록 · 사용 여부를 확인해 주세요.")
                elif warehouse_code and len(warehouse_names.get(warehouse_code, "")) > 50:
                    unit_errors.append(f"{index}행 창고명이 저장 가능 길이(50자)를 초과합니다. ({warehouse_code})")
                for groupcode, code_field, name_field, label in (
                    ("MATERIAL", "materialcode", "materialname", "강판"),
                    ("SURFACE", "surfacecode", "surfacename", "표면"),
                ):
                    submitted_code = (item.get(code_field) or "").strip()
                    submitted_name = (item.get(name_field) or "").strip()
                    if not submitted_code and not submitted_name:
                        continue
                    options = general_code_names[groupcode]
                    def find_option(value):
                        normalized = value.casefold()
                        return next(((code, name) for code, name in options.items()
                                     if normalized in {code.casefold(), name.casefold()}), None) if normalized else None

                    code_match = find_option(submitted_code)
                    name_match = find_option(submitted_name)
                    match = code_match or name_match
                    if not match or (code_match and name_match and code_match[0] != name_match[0]):
                        unit_errors.append(f"{index}행 {label}({submitted_name or submitted_code}){josa(label, '을를')[-1]} 사용할 수 없습니다. 기초코드 관리에 등록된 사용 중인 항목을 선택해 주세요.")
                    else:
                        item[code_field], item[name_field] = match
            if unit_errors:
                raise ValueError("기초코드 항목을 확인해 주세요: " + " / ".join(unit_errors[:5]))

            cursor.execute(
                "SELECT itemcode, itemname FROM ItemCode01t WHERE companyid = %s AND UPPER(BTRIM(use_yn)) = 'Y' AND itemcode = ANY(%s)",
                (companyid, item_codes),
            )
            master_items = {code: name for code, name in cursor.fetchall()}
            item_errors = []
            for index, item in enumerate(items, start=1):
                code = item["itemcode"].strip()
                name = item["itemname"].strip()
                master_name = master_items.get(code)
                if master_name is None:
                    item_errors.append(f"{index}행 품목코드({code})가 없거나 사용중지 상태입니다")
                elif master_name != name:
                    item_errors.append(f"{index}행 품목명이 품목코드와 다릅니다({code}: {master_name})")
            if item_errors:
                raise ValueError("품목코드와 품목명을 확인해 주세요: " + " / ".join(item_errors[:5]))
            # 계산 기준(길이 · 수량 · 중량)의 값이 비면 0원으로 저장되던 것을 막는다 (공급가를 직접 넣은 줄은 그대로)
            for index, item in enumerate(items, start=1):
                if item.get("supplyamt") not in (None, "") and Decimal(str(item["supplyamt"])) != 0:
                    continue
                field = price_unit_module.missing_base_field(
                    price_unit_module.basis_of(price_bases, item["unit"]),
                    item.get("weight"), item.get("qty"), item.get("length"), item.get("unitprice"))
                if field:
                    raise ValueError(price_unit_module.missing_base_message(f"{index}행", field))

            created_receipts = []
            for (header_receptdate, customcode, warehousecode), group_items in grouped_items.items():
                receiptno = _next_receiptno(cursor, companyid)
                customer_name = customer_names[customcode]
                cursor.execute(
                    """INSERT INTO Inbound01t
                       (companyid, companyname, receiptno, receptdate, customcode,
                        customname, manager, description, subulyn, created_by)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'N', %s)""",
                    (companyid, companyname, receiptno, header_receptdate, customcode,
                     customer_name, default_manager or None, (payload.get("description") or "").strip() or None,
                     actor or None),
                )

                detail_values = []
                calculated_amounts = []
                for line_no, item in enumerate(group_items, start=1):
                    weight = Decimal(str(item["weight"]))
                    unitprice = Decimal(str(item["unitprice"]))
                    qty = Decimal(str(item["qty"])) if item.get("qty") is not None else None
                    calculated_supply = _calculate_unit_amount(
                        weight, qty or Decimal("0"),
                        Decimal(str(item.get("length") or 0)), unitprice,
                        price_unit_module.basis_of(price_bases, item["unit"]),
                    )
                    supplyamt = item.get("supplyamt")
                    if supplyamt is None:
                        supplyamt = calculated_supply
                    vat = item.get("vat")
                    if vat is None:
                        vat = (supplyamt * Decimal("0.1")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    unitamt = (supplyamt + vat).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    calculated_amounts.append((supplyamt, vat, unitamt))
                    detail_values.append((
                        companyid, companyname, receiptno, line_no,
                        item["itemcode"].strip(), item["itemname"].strip(),
                        (item.get("productname") or "").strip() or None,
                        item.get("thickness"), item.get("width"), item.get("length"),
                        # Existing Inbound02t installations may define these as NOT NULL;
                        # keep optional, unselected master fields as empty strings.
                        (item.get("materialcode") or "").strip(),
                        (item.get("materialname") or "").strip(),
                        (item.get("surfacecode") or "").strip() or None,
                        (item.get("surfacename") or "").strip() or None,
                        item.get("myrtle"),
                        qty, item["qtyunit"].strip(),
                        weight, item["unit"].strip(), unitprice, supplyamt, vat, unitamt,
                        (item.get("warehousecode") or "").strip() or None,
                        warehouse_names.get((item.get("warehousecode") or "").strip()) or None,
                        (item.get("description") or "").strip() or None,
                        actor or None,
                    ))
                execute_values(
                    cursor,
                    """INSERT INTO Inbound02t
                       (companyid, companyname, receiptno, lineno, itemcode, itemname, productname,
                        thickness, width, length, materialcode, materialname, surfacecode,
                        surfacename, myrtle, qty, qtyunit, weight, unit, unitprice,
                        supplyamt, vat, unitamt, warehousecode, warehousecodename, description, created_by)
                       VALUES %s""",
                    detail_values,
                    page_size=1000,
                )
                stock_lines = [{
                    **item,
                    "lineno": line_no,
                    "itemname": master_items[item["itemcode"].strip()],
                    "unit": item["unit"].strip(),
                    "unitprice": item["unitprice"],
                    "supplyamt": amounts[0],
                    "vat": amounts[1],
                    "unitamt": amounts[2],
                    "thickness": item.get("thickness"),
                    "width": item.get("width"),
                    "length": item.get("length"),
                    "warehousecode": item["warehousecode"].strip(),
                    "warehousecodename": warehouse_names[item["warehousecode"].strip()],
                    "manager": default_manager,
                } for line_no, (item, amounts) in enumerate(zip(group_items, calculated_amounts), start=1)]
                # 재고 원가금액 = 공급가 + 기타비용 배부액. 기타비용(운반비 등, 공급가 합계)은 중량 비율로 원 단위 배부, 끝전은 마지막 라인.
                expense_total = sum((Decimal(str(expense.get("supplyamt") or 0)) for expense in expenses), Decimal("0"))
                for line, (costamt, expamt) in zip(stock_lines, stock_cost_module.inbound_cost_parts(stock_lines, expense_total)):
                    line["costamt"], line["expamt"] = costamt, expamt
                current_stock_module.record_document(
                    cursor, companyid, companyname, header_receptdate, "IN", receiptno, stock_lines,
                    customcode=customcode, customname=customer_name, created_by=actor,
                )
                if expenses:
                    _insert_inbound_expenses(cursor, companyid, companyname, receiptno, expenses, actor)
                created_receipts.append({
                    "receiptno": receiptno,
                    "receptdate": header_receptdate.isoformat(),
                    "customcode": customcode,
                    "customname": customer_name,
                    "warehousecode": warehousecode,
                    "warehousecodename": warehouse_names.get(warehousecode, ""),
                    "manager": default_manager,
                    "description": (payload.get("description") or "").strip(),
                    "saved_count": len(group_items),
                })
        return {
            "receiptno": created_receipts[0]["receiptno"],
            "receipt_numbers": [receipt["receiptno"] for receipt in created_receipts],
            "receipts": created_receipts,
            "group_count": len(created_receipts),
            "saved_count": len(items),
        }
    except ValueError:
        raise
    except IntegrityError as error:
        message = str(error).lower()
        if "inbound01t_pkey" in message or "duplicate key" in message:
            raise ValueError(f"이미 등록된 입고전표번호입니다: {receiptno}") from error
        raise
    except Exception:
        logger.exception("Failed to save inbound receipt")
        raise


def update_receipt_manager(companyid: str, receiptno: str, manager: str, actor: str | None = None):
    normalized_manager = (manager or "").strip()
    with _connect() as connection, connection.cursor() as cursor:
        # Shared company stock lock: inbound/outbound saves run concurrently with each other
        # (stock rows are row-locked), while opening stock / transfer / processing still take
        # the exclusive lock and therefore never overlap with them (same as before).
        cursor.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", (f"stand-stock:{companyid}",))
        # 잠금 순서는 매입반품 저장과 같게: 월마감 확인 → 입고 머리 행 (입고일은 바뀌지 않으므로 먼저 읽어도 같다)
        cursor.execute("SELECT receptdate FROM Inbound01t WHERE companyid = %s AND receiptno = %s", (companyid, receiptno))
        dated = cursor.fetchone()
        if not dated:
            raise ValueError("수정할 입고전표를 찾을 수 없습니다.")
        month_close_module.ensure_open(cursor, companyid, [dated[0]], "수정")
        cursor.execute(
            """SELECT COALESCE(subulyn, 'N'), receptdate
               FROM Inbound01t
               WHERE companyid = %s AND receiptno = %s
               FOR UPDATE""",
            (companyid, receiptno),
        )
        receipt = cursor.fetchone()
        if not receipt:
            raise ValueError("수정할 입고전표를 찾을 수 없습니다.")
        if str(receipt[0] or "N").strip().upper() in {"Y", "YES", "확정"}:
            raise ValueError("수불 확정된 입고전표의 담당자는 수정할 수 없습니다.")

        cursor.execute(
            """UPDATE Inbound01t
               SET manager = %s, updated_at = CURRENT_TIMESTAMP, updated_by = %s
               WHERE companyid = %s AND receiptno = %s""",
            (normalized_manager or None, actor or None, companyid, receiptno),
        )
        cursor.execute(
            "SELECT COUNT(*) FROM Inbound02t WHERE companyid = %s AND receiptno = %s",
            (companyid, receiptno),
        )
        updated_count = cursor.fetchone()[0]
        if not updated_count:
            raise ValueError("담당자를 수정할 입고상세가 없습니다.")
        # Lock this receipt's stock rows in a fixed order (same order every save uses).
        cursor.execute(
            """SELECT 1 FROM CurrentStock01t
               WHERE companyid = %s AND sourcetype = 'INBOUND' AND sourceno = %s
               ORDER BY sourceline FOR UPDATE""",
            (companyid, receiptno),
        )
        cursor.execute(
            """UPDATE CurrentStock01t
               SET manager = %s, updated_at = CURRENT_TIMESTAMP, updated_by = COALESCE(%s, updated_by)
               WHERE companyid = %s AND sourcetype = 'INBOUND' AND sourceno = %s""",
            (normalized_manager or None, actor or None, companyid, receiptno),
        )
        if cursor.rowcount != updated_count:
            raise ValueError("담당자를 바꾸지 못했습니다. 목록을 새로고침한 뒤 다시 시도해 주세요.")
        cursor.execute(
            """UPDATE Iniop01t
               SET manager = %s, updated_at = CURRENT_TIMESTAMP, updated_by = COALESCE(%s, updated_by)
               WHERE companyid = %s AND iniotype = 'IN' AND receiptno = %s""",
            (normalized_manager or None, actor or None, companyid, receiptno),
        )
        if cursor.rowcount != updated_count:
            raise ValueError("담당자를 바꾸지 못했습니다. 목록을 새로고침한 뒤 다시 시도해 주세요.")

    return updated_count


def delete_receipt(companyid: str, receiptno: str):
    with _connect() as connection, connection.cursor() as cursor:
        # Shared company stock lock: inbound/outbound saves run concurrently with each other
        # (stock rows are row-locked), while opening stock / transfer / processing still take
        # the exclusive lock and therefore never overlap with them (same as before).
        cursor.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", (f"stand-stock:{companyid}",))
        # 잠금 순서는 매입반품 저장과 같게: 월마감 확인 → 입고 머리 행 (입고일은 바뀌지 않으므로 먼저 읽어도 같다)
        cursor.execute("SELECT receptdate FROM Inbound01t WHERE companyid = %s AND receiptno = %s", (companyid, receiptno))
        dated = cursor.fetchone()
        if not dated:
            return 0
        month_close_module.ensure_open(cursor, companyid, [dated[0]], "삭제")
        cursor.execute(
            "SELECT COALESCE(subulyn, 'N'), receptdate FROM Inbound01t WHERE companyid = %s AND receiptno = %s FOR UPDATE",
            (companyid, receiptno),
        )
        row = cursor.fetchone()
        if not row:
            return 0
        if str(row[0] or "N").strip().upper() in {"Y", "YES", "확정"}:
            raise ValueError("수불 확정된 입고전표는 삭제할 수 없습니다.")
        # 매입반품이 붙은 매입은 지울 수 없다 (반품 줄이 원 매입 줄 · 재고를 가리킨다 — DB 외래키도 거부)
        cursor.execute(
            "SELECT receiptno FROM inboundreturn01t WHERE companyid = %s AND orgreceiptno = %s ORDER BY receiptno LIMIT 1",
            (companyid, receiptno),
        )
        returned = cursor.fetchone()
        if returned:
            raise ValueError(f"매입반품({returned[0]})이 등록된 입고전표는 삭제할 수 없습니다. 매입반품을 먼저 삭제해 주세요.")
        cursor.execute(
            """SELECT
                   EXISTS (
                       SELECT 1 FROM Outbound02t
                       WHERE companyid = %s AND stocksourcetype = 'INBOUND' AND stocksourceno = %s
                   )
                   OR EXISTS (
                       SELECT 1 FROM Process02t
                       WHERE companyid = %s AND linetype = 'SOURCE'
                         AND stocksourcetype = 'INBOUND' AND stocksourceno = %s
                   )
                   OR EXISTS (
                       SELECT 1 FROM inoutmove02t
                       WHERE companyid = %s AND stocksourcetype = 'INBOUND' AND stocksourceno = %s
                   )""",
            (companyid, receiptno, companyid, receiptno, companyid, receiptno),
        )
        if cursor.fetchone()[0]:
            raise ValueError("입고 재고가 출고·가공·재고이동에 사용되어 입고전표를 삭제할 수 없습니다.")
        reserved = _reserving_requests(cursor, companyid, receiptno)
        if reserved:
            raise ValueError(f"이 입고 재고가 승인 대기 중인 요청({', '.join(reserved[:3])}{' 외' if len(reserved) > 3 else ''})에 "
                             "예약되어 입고전표를 삭제할 수 없습니다. 요청이 처리된 뒤 다시 시도해 주세요.")
        current_stock_module.reverse_document(cursor, companyid, "IN", receiptno)
        cursor.execute("DELETE FROM Inbound02t WHERE companyid = %s AND receiptno = %s", (companyid, receiptno))
        cursor.execute("DELETE FROM Inbound01t WHERE companyid = %s AND receiptno = %s", (companyid, receiptno))
        return 1
