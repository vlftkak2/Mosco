from services.control import reservation as reservation_module
from psycopg2.extras import execute_values
from services.ai.stock_links import ensure_not_linked, linked_orders_sql
from services.closing import MonthClose as month_close_module
import logging
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from psycopg2 import IntegrityError
import idempotency
import report_cache
import db as _shared_db
from pydantic import BaseModel, Field, field_validator, model_validator

from services.inventory import CurrentStock as current_stock_module
from services.masterdata import PriceUnit as price_unit_module
from services.outbound import OutboundReturn as outbound_return_module
from services.taxinvoice import guard as tax_invoice_guard
from validation_messages import josa

logger = logging.getLogger(__name__)

# Connections come from the single shared pool (backend/db.py).
_connect = _shared_db.connect


class OutboundDetailInput(BaseModel):
    stocksourcetype: str = Field(min_length=1, max_length=20)
    stocksourceno: str = Field(min_length=1, max_length=100)
    stocksourceline: int = Field(gt=0)
    receptdate: date | None = None
    customcode: str = Field(default="", max_length=50)
    customname: str = Field(default="", max_length=100)
    warehousecode: str = Field(default="", max_length=50)
    warehousecodename: str = Field(default="", max_length=50)
    qty: Decimal = Field(gt=0, max_digits=15, decimal_places=3)
    # weight = 총중량 (현재고·수불장에서 빠지는 중량, 매출금액 기준). adjweight = 조정(Kg, +/-).
    # 조정 전 중량 = weight - adjweight
    weight: Decimal = Field(gt=0, max_digits=15, decimal_places=3)
    adjweight: Decimal = Field(default=Decimal("0"), max_digits=15, decimal_places=3)
    unit: str = Field(min_length=1, max_length=20)
    unitprice: Decimal = Field(ge=0, max_digits=15, decimal_places=2)
    # 직접 입력한 공급가 (없으면 기준량 × 단가). 매입등록과 같은 규칙: 부가세는 공급가의 10%
    supplyamt: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=2)
    description: str = Field(default="", max_length=500)

    @field_validator("supplyamt", mode="before")
    @classmethod
    def blank_amount_to_none(cls, value):
        return None if value is None or not str(value).strip() else value

    @field_validator("stocksourcetype", "stocksourceno", "customcode", "customname", "warehousecode", "warehousecodename", "unit", "description")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def require_source_fields(self):
        if self.stocksourcetype not in {"OPENING", "INBOUND", "PROCESS"} or not self.stocksourceno:
            raise ValueError("매출할 재고를 다시 선택해 주세요.")
        if self.weight - self.adjweight <= 0:
            raise ValueError("조정 전 중량(총중량 - 조정)은 0보다 커야 합니다.")
        return self


class OutboundExpenseInput(BaseModel):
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


class OutboundSaveRequest(BaseModel):
    receiptno: str = Field(default="", max_length=100)
    receptdate: date
    customcode: str = Field(default="", max_length=50)
    customname: str = Field(default="", max_length=100)
    manager: str = Field(default="", max_length=100)
    destination: str = Field(default="", max_length=500)   # 착지 (송장 받는 곳 주소)
    description: str = Field(default="", max_length=500)
    is_new: bool = False
    items: list[OutboundDetailInput] = Field(min_length=1, max_length=10000)
    expenses: list[OutboundExpenseInput] = Field(default_factory=list, max_length=1000)
    request_key: str | None = Field(default=None, max_length=64)   # 중복 저장 방지 (화면이 새 전표마다 만드는 UUID)
    expected_updated_at: str | None = Field(default=None, max_length=40)   # 동시 수정 감지 (전표를 열 때의 수정시각)

    @field_validator("receiptno", "customcode", "customname", "manager", "destination", "description")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def require_header_fields(self):
        if not self.is_new and not self.receiptno:
            raise ValueError("수정할 매출전표번호가 없습니다.")
        # 비용여부 '예' = 다른 거래처(운송사 등)에 지급하는 비용 → 매출처를 거래처로 쓸 수 없음.
        # 매출처 부담이면 '아니오'를 선택한다(이때 거래처는 매출처로 저장된다).
        header_code = self.customcode.lower()
        header_name = self.customname.lower()
        for index, expense in enumerate(self.expenses, start=1):
            if expense.purchaseyn != "Y":
                continue
            if not expense.customcode and not expense.customname:
                raise ValueError(f"기타비용 {index}행: 비용여부가 '예'이면 거래처를 입력해 주세요.")
            same_code = bool(header_code) and expense.customcode.lower() == header_code
            same_name = not expense.customcode and bool(header_name) and expense.customname.lower() == header_name
            if same_code or same_name:
                raise ValueError(f"기타비용 {index}행: 비용여부가 '예'이면 매출처가 아닌 다른 거래처를 입력해 주세요. "
                                 "매출처 부담이면 '아니오'로 선택해 주세요.")
        return self


class OutboundManagerUpdateRequest(BaseModel):
    manager: str = Field(default="", max_length=100)

    @field_validator("manager")
    @classmethod
    def strip_manager(cls, value: str) -> str:
        return value.strip()


class OutboundPriceUpdate(BaseModel):
    lineno: int = Field(ge=1)
    unitprice: Decimal = Field(ge=0, max_digits=15, decimal_places=2)
    # 직접 입력한 공급가 (없으면 단가로 다시 계산). 매입등록과 같은 규칙: 부가세는 공급가의 10%
    supplyamt: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=2)

    @field_validator("supplyamt", mode="before")
    @classmethod
    def blank_amount_to_none(cls, value):
        return None if value is None or not str(value).strip() else value


class OutboundSalesFieldsUpdateRequest(BaseModel):
    """저장된 매출전표에서 재고·원가와 무관한 칸만 고친다. 보낸 칸만 바꾼다 (None = 그대로)."""
    manager: str | None = Field(default=None, max_length=100)
    destination: str | None = Field(default=None, max_length=500)
    prices: list[OutboundPriceUpdate] = Field(default_factory=list, max_length=5000)

    @field_validator("manager", "destination")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None

    @model_validator(mode="after")
    def validate_payload(self):
        if self.manager is None and self.destination is None and not self.prices:
            raise ValueError("수정할 내용이 없습니다.")
        linenos = [price.lineno for price in self.prices]
        if len(linenos) != len(set(linenos)):
            raise ValueError("같은 상세 행의 단가가 중복되었습니다.")
        return self


def _row_dict(cursor, row):
    return dict(zip((column[0] for column in cursor.description), row))


def _load_quantity_unit_maps(cursor, companyid: str) -> tuple[dict[str, str], dict[str, str]]:
    cursor.execute(
        """SELECT code, code_name FROM CodeMaster01t
           WHERE companyid = %s AND groupcode = 'QTY'""",
        (companyid,),
    )
    by_code = {}
    by_name = {}
    names_by_code = {}
    for code, name in cursor.fetchall():
        normalized_code = str(code or "").strip()
        normalized_name = str(name or "").strip()
        if normalized_code:
            by_code[normalized_code] = normalized_code
            names_by_code[normalized_code] = normalized_name or normalized_code
        if normalized_name:
            by_name.setdefault(normalized_name, normalized_code)
    return {**by_name, **by_code}, names_by_code


def _calculate_unit_amount(
    weight: Decimal, unitprice: Decimal, basis: str,
    qty: Decimal = Decimal("0"), length: Decimal = Decimal("0"),
) -> Decimal:
    """공급가 = 기준량 × 단가. 계산 기준(basis)은 단가단위의 '계산 기준' (PriceUnit.basis_of)."""
    return price_unit_module.supply_amount(basis, weight, qty, length, unitprice)


def _manual_supply(item) -> Decimal | None:
    """직접 입력한 공급가 (0 · 빈 값 = 자동 계산). 매입등록과 같은 규칙."""
    value = item.get("supplyamt")
    if value in (None, ""):
        return None
    value = Decimal(str(value))
    return value if value != 0 else None


def _ensure_base_quantities(items, price_bases, length_of, unit_names=None, row_label=None,
                            advice="공급가를 직접 입력하거나 다른 재고를 골라 주세요."):
    # 매출 화면의 단가단위 칸은 잠겨 있다(재고의 매입 단가단위를 그대로 씀) → '다른 단가단위'가 아니라 공급가 직접 입력을 안내
    """계산 기준(길이 · 수량 · 중량)의 값이 비어 0원으로 저장되는 줄을 막는다 (12/05 결정).
    매출 길이는 입력하지 않고 재고 로트의 길이를 쓰므로 length_of(item) 로 받는다."""
    for index, item in enumerate(items, start=1):
        if _manual_supply(item) is not None:
            continue   # 공급가를 직접 넣은 줄은 기준량이 비어도 0원이 되지 않는다 (매입등록과 같음)
        unit = str(item.get("unit") or "").strip()
        field = price_unit_module.missing_base_field(
            price_unit_module.basis_of(price_bases, unit), item.get("weight"), item.get("qty"), length_of(item),
            item.get("unitprice"))
        if field:
            label = row_label(index, item) if row_label else f"{index}행"
            raise ValueError(price_unit_module.missing_base_message(
                label, field, (unit_names or {}).get(unit, unit), stock_word="재고" if field == "길이" else "",
                advice=advice))


def list_receipts(
    companyid: str,
    page: int,
    page_size: int,
    query: str = "",
    date_from: date | None = None,
    date_to: date | None = None,
    receiptno: str = "",
    customcode: str = "",
    customname: str = "",
    warehouse: str = "",
    focus_receiptno: str = "",
):
    """focus_receiptno 를 주면 그 전표가 들어 있는 쪽(page)을 돌려준다 (저장 직후 목록에서 바로 보이게)."""
    search = query.strip()
    where = "h.companyid = %s"
    params: list = [companyid]
    for column, value in (
        ("h.receiptno", receiptno),
    ):
        if value.strip():
            where += f" AND {column} ILIKE %s"
            params.append(f"%{value.strip()}%")
    for column, value in (("h.customcode", customcode), ("h.customname", customname)):
        if value.strip():
            where += f" AND {column} ILIKE %s"
            params.append(f"%{value.strip()}%")
    if date_from:
        where += " AND h.receptdate >= %s"
        params.append(date_from)
    if date_to:
        where += " AND h.receptdate <= %s"
        params.append(date_to)
    if warehouse.strip():
        where += " AND EXISTS (SELECT 1 FROM Outbound02t AS wd " \
                 "WHERE wd.companyid = h.companyid AND wd.receiptno = h.receiptno " \
                 "AND (wd.warehousecode ILIKE %s OR wd.warehousecodename ILIKE %s))"
        warehouse_pattern = f"%{warehouse.strip()}%"
        params.extend((warehouse_pattern, warehouse_pattern))
    if search:
        where += " AND (h.receiptno ILIKE %s OR h.customcode ILIKE %s OR h.customname ILIKE %s)"
        pattern = f"%{search}%"
        params.extend((pattern, pattern, pattern))

    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"SELECT COUNT(*) FROM Outbound01t AS h WHERE {where}", params)
        total = cursor.fetchone()[0]
        if focus_receiptno.strip():
            # 목록 정렬(매출일자, 전표번호)에서 그 전표 앞에 몇 건이 있는지 → 쪽 번호. 조건에 안 맞으면 요청한 쪽 그대로.
            cursor.execute(
                f"""SELECT COUNT(*) FILTER (WHERE (h.receptdate, h.receiptno) < (f.receptdate, f.receiptno)),
                           COALESCE(BOOL_OR(h.receiptno = f.receiptno), FALSE)
                    FROM Outbound01t AS h
                    CROSS JOIN (SELECT receptdate, receiptno FROM Outbound01t
                                WHERE companyid = %s AND receiptno = %s) AS f
                    WHERE {where}""",
                (companyid, focus_receiptno.strip(), *params),
            )
            before, found = cursor.fetchone()
            if found:
                page = before // page_size + 1
        # 헤더만 먼저 정렬·페이징한 뒤 그 전표들의 상세·기타비용만 집계한다 (전체 전표 집계 후 자르지 않음).
        cursor.execute(
            f"""
            WITH page AS (
                SELECT h.companyid, h.receiptno, h.receptdate, h.customcode, h.customname, h.manager, h.destination,
                       h.description, h.subulyn, h.created_at, h.created_by
                FROM Outbound01t AS h
                WHERE {where}
                ORDER BY h.receptdate ASC, h.receiptno ASC
                LIMIT %s OFFSET %s
            )
            SELECT p.receiptno, p.receptdate, p.customcode, p.customname, p.manager, p.destination,
                   p.description, p.subulyn, p.created_at,
                   COALESCE((SELECT u.username FROM user01t u WHERE u.email = p.created_by ORDER BY (u.companyid = p.companyid) DESC, u.companyid LIMIT 1), p.created_by) AS created_by,
                   d.line_count, d.warehousecode,
                   -- Same label as the detail header when a receipt spans several warehouses.
                   CASE WHEN d.warehouse_count > 1 THEN '복수 창고 (' || d.warehouse_count || ')'
                        ELSE d.warehousecodename END AS warehousecodename,
                   d.total_qty, d.qtyunit, d.total_weight, d.unit,
                   d.supply_amount, d.vat_amount, d.total_amount,
                   COALESCE(e.other_cost_amount, 0)::numeric(15, 2) AS other_cost_amount
            FROM page AS p
            CROSS JOIN LATERAL (
                SELECT COUNT(d.lineno)::integer AS line_count,
                       STRING_AGG(DISTINCT NULLIF(d.warehousecode, ''), ', ') AS warehousecode,
                       COUNT(DISTINCT NULLIF(d.warehousecode, '')) AS warehouse_count,
                       STRING_AGG(DISTINCT NULLIF(d.warehousecodename, ''), ', ') AS warehousecodename,
                       COALESCE(SUM(d.qty), 0)::numeric(15, 3) AS total_qty,
                       STRING_AGG(DISTINCT NULLIF(d.qtyunit, ''), ', ') AS qtyunit,
                       COALESCE(SUM(d.weight), 0)::numeric(15, 3) AS total_weight,
                       STRING_AGG(DISTINCT NULLIF(d.unit, ''), ', ') AS unit,
                       COALESCE(SUM(COALESCE(d.supplyamt, d.unitamt)), 0)::numeric(15, 2) AS supply_amount,
                       COALESCE(SUM(COALESCE(d.vat, ROUND(d.unitamt * 0.10, 2))), 0)::numeric(15, 2) AS vat_amount,
                       COALESCE(SUM(CASE WHEN d.supplyamt IS NULL THEN d.unitamt + ROUND(d.unitamt * 0.10, 2) ELSE d.unitamt END), 0)::numeric(15, 2) AS total_amount
                FROM Outbound02t AS d
                WHERE d.companyid = p.companyid AND d.receiptno = p.receiptno
            ) AS d
            LEFT JOIN LATERAL (
                SELECT SUM(e.totalamt) AS other_cost_amount
                FROM Outbound03t AS e
                WHERE e.companyid = p.companyid AND e.receiptno = p.receiptno
            ) AS e ON TRUE
            ORDER BY p.receptdate ASC, p.receiptno ASC
            """,
            (*params, page_size, (page - 1) * page_size),
        )
        receipts = [_row_dict(cursor, row) for row in cursor.fetchall()]
    return {"receipts": receipts, "total": total, "page": page, "page_size": page_size}


def get_print_document(companyid: str, receiptno: str):
    """거래명세서·송장 출력용 데이터. 출력할 때마다 DB 에서 저장된 전표를 다시 읽는다.

    공급자 = 로그인 회사(company01t), 공급받는자 = 전표 매출처(customer01t).
    기타비용(Outbound03t)과 매입단가는 출력하지 않는다.
    """
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT receiptno, receptdate, customcode, customname, manager, destination, description
               FROM Outbound01t WHERE companyid = %s AND receiptno = %s""",
            (companyid, receiptno),
        )
        header_row = cursor.fetchone()
        if not header_row:
            return None
        header = _row_dict(cursor, header_row)

        cursor.execute(
            """SELECT companyname, businessno, ceoname, phone, zipcode, businesstype, industry,
                      NULLIF(BTRIM(CONCAT_WS(' ', NULLIF(BTRIM(address1), ''), NULLIF(BTRIM(address2), ''))), '') AS address
               FROM company01t WHERE companyid = %s""",
            (companyid,),
        )
        supplier_row = cursor.fetchone()
        supplier = _row_dict(cursor, supplier_row) if supplier_row else {}
        # 업태 · 종목은 회사정보에서 입력한다.

        cursor.execute(
            """SELECT customername, businessno, ceoname, businesstype, industry,
                      zipcode, NULLIF(BTRIM(CONCAT_WS(' ', NULLIF(BTRIM(address), ''), NULLIF(BTRIM(address2), ''))), '') AS address,
                      phone, fax, manager
               FROM customer01t WHERE companyid = %s AND customercode = %s""",
            (companyid, header["customcode"]),
        )
        buyer_row = cursor.fetchone()
        buyer = _row_dict(cursor, buyer_row) if buyer_row else {}
        # 거래처가 삭제·변경돼도 전표에 저장된 매출처명은 항상 보이게 한다.
        buyer["customername"] = buyer.get("customername") or header["customname"]
        # 송장의 받는 곳 주소 = 착지 (매출등록에서 직접 입력) → 비어 있으면 거래처 주소.
        # 거래명세서는 사업자 주소(buyer.address) 그대로.
        destination = (header.get("destination") or "").strip()
        buyer["delivery_address"] = destination or buyer.get("address")

        _, unit_names = _load_quantity_unit_maps(cursor, companyid)
        cursor.execute(
            """SELECT lineno, itemcode, itemname, productname, materialname, surfacename,
                      thickness, width, length, qty, qtyunit, weight, unit,
                      unitprice, supplyamt, vat, unitamt, warehousecodename, description
               FROM Outbound02t WHERE companyid = %s AND receiptno = %s
               ORDER BY lineno""",
            (companyid, receiptno),
        )
        items = [_row_dict(cursor, row) for row in cursor.fetchall()]

    def _number(value):
        return Decimal(str(value)) if value is not None else Decimal("0")

    for item in items:
        qtyunit = str(item.get("qtyunit") or "").strip()
        unit = str(item.get("unit") or "").strip()
        item["qtyunitname"] = unit_names.get(qtyunit, qtyunit)
        item["unitname"] = unit_names.get(unit, unit)
        supply = _number(item.get("supplyamt"))
        vat = _number(item.get("vat"))
        item["totalamt"] = supply + vat

    totals = {
        "qty": sum((_number(item.get("qty")) for item in items), Decimal("0")),
        "weight": sum((_number(item.get("weight")) for item in items), Decimal("0")),
        "supplyamt": sum((_number(item.get("supplyamt")) for item in items), Decimal("0")),
        "vat": sum((_number(item.get("vat")) for item in items), Decimal("0")),
    }
    totals["totalamt"] = totals["supplyamt"] + totals["vat"]
    warehouses = []
    for item in items:
        name = str(item.get("warehousecodename") or "").strip()
        if name and name not in warehouses:
            warehouses.append(name)
    header["warehouses"] = warehouses
    return {"header": header, "supplier": supplier, "buyer": buyer, "items": items, "totals": totals}


def get_receipt(companyid: str, receiptno: str):
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT companyid, companyname, receiptno, receptdate, customcode, customname,
                      manager, destination, description, COALESCE(subulyn, 'N') AS subulyn,
                      created_at, updated_at,
                      COALESCE((SELECT u.username FROM user01t u WHERE u.email = Outbound01t.created_by ORDER BY (u.companyid = Outbound01t.companyid) DESC, u.companyid LIMIT 1), created_by) AS created_by
               FROM Outbound01t WHERE companyid = %s AND receiptno = %s""",
            (companyid, receiptno),
        )
        header_row = cursor.fetchone()
        if not header_row:
            return None
        header = _row_dict(cursor, header_row)
        cursor.execute(
            """SELECT d.companyid, d.companyname, d.receiptno, d.lineno,
                      d.stocksourcetype, d.stocksourceno, d.stocksourceline,
                      h.receptdate AS receptdate,
                      h.customcode AS customcode,
                      h.customname AS customname,
                      d.itemcode, d.itemname, d.productname, d.surfacecode, d.surfacename, d.materialcode, d.materialname,
                      d.myrtle, d.thickness, d.width, d.length, d.qty, d.qtyunit, d.warehousecode, d.warehousecodename,
                      d.weight, d.adjweight, d.unit, d.unitprice, d.supplyamt, d.vat, d.unitamt, d.description,
                      COALESCE(NULLIF(BTRIM(h.manager), ''), d.manager) AS manager,
                      stock.receiptdate, stock.customname AS sourcecustomname,
                      COALESCE(stock.qty, 0) + COALESCE(own.qty, 0) AS current_qty,
                      COALESCE(stock.weight, 0) + COALESCE(own.weight, 0) AS current_weight,
                      d.created_at, COALESCE(d.updated_at, h.updated_at) AS updated_at,
                      COALESCE((SELECT u.username FROM user01t u WHERE u.email = d.created_by ORDER BY (u.companyid = d.companyid) DESC, u.companyid LIMIT 1), d.created_by) AS created_by,
                      COALESCE((SELECT u.username FROM user01t u WHERE u.email = COALESCE(d.updated_by, h.updated_by) ORDER BY (u.companyid = h.companyid) DESC, u.companyid LIMIT 1),
                               COALESCE(d.updated_by, h.updated_by)) AS updated_by
               FROM Outbound02t AS d
               JOIN Outbound01t AS h ON h.companyid = d.companyid AND h.receiptno = d.receiptno
               LEFT JOIN CurrentStock01t AS stock
                 ON stock.companyid = d.companyid
                AND stock.sourcetype = d.stocksourcetype
                AND stock.sourceno = d.stocksourceno
                AND stock.sourceline = d.stocksourceline
               LEFT JOIN (
                   SELECT stocksourcetype, stocksourceno, stocksourceline,
                          SUM(qty) AS qty, SUM(weight) AS weight
                   FROM Outbound02t
                   WHERE companyid = %s AND receiptno = %s
                   GROUP BY stocksourcetype, stocksourceno, stocksourceline
               ) AS own
                 ON own.stocksourcetype = d.stocksourcetype
                AND own.stocksourceno = d.stocksourceno
                AND own.stocksourceline = d.stocksourceline
               WHERE d.companyid = %s AND d.receiptno = %s
               ORDER BY d.lineno""",
            (companyid, receiptno, companyid, receiptno),
        )
        header["items"] = [_row_dict(cursor, row) for row in cursor.fetchall()]
        cursor.execute(
            """SELECT companyid, companyname, receiptno, lineno, costcode, costname,
                      supplyamt, vat, totalamt, customcode, customname, purchaseyn, description,
                      created_at, updated_at
               FROM Outbound03t
               WHERE companyid = %s AND receiptno = %s
               ORDER BY lineno""",
            (companyid, receiptno),
        )
        header["expenses"] = [_row_dict(cursor, row) for row in cursor.fetchall()]
        header.update(_edit_state(cursor, companyid, receiptno, header))
    return header


def _edit_state(cursor, companyid: str, receiptno: str, header: dict) -> dict:
    """화면이 저장된 매출전표의 칸(매출일자 · 단가 · 담당자 · 착지 · 재고 추가 · 삭제)을 열지 정하는 값.
    서버의 수정 · 삭제 검사와 같은 조건: 수불 확정 / 월마감 / 승인 대기 요청. (저장할 때 서버가 다시 검사한다)
      edit_lock      : 막는 사유 (없으면 None = 수정 가능)
      min_receptdate : 바꿀 수 있는 가장 이른 매출일자 = max(마감 다음날, 품목 재고 중 가장 늦은 입고일)"""
    lock = label = None   # label = 화면 배지에 쓰는 짧은 사유
    if str(header.get("subulyn") or "N").strip().upper() in {"Y", "YES", "확정"}:
        lock, label = "수불 확정된 전표입니다.", "수불 확정"
    through = month_close_module.closed_through(cursor, companyid)
    receptdate = header.get("receptdate")
    if not lock and through and receptdate and receptdate <= through:
        lock, label = f"{through:%Y}년 {through.month}월까지 마감되어 수정할 수 없습니다.", "월마감 · 수정 불가"
    if not lock:
        cursor.execute(
            """SELECT requestno FROM approval_request01t
               WHERE companyid = %s AND target = 'OUTBOUND' AND ref_no = %s AND status IN ('PENDING', 'PROCESSING')
               ORDER BY createdat LIMIT 1""",
            (companyid, receiptno),
        )
        row = cursor.fetchone()
        if row:
            lock, label = f"승인 대기 중인 요청({row[0]})이 있어 수정할 수 없습니다.", "승인 대기 · 수정 불가"
    if not lock:
        try:
            outbound_return_module.ensure_no_returns(cursor, companyid, receiptno, "수정 · 삭제")
        except ValueError as error:
            lock, label = str(error), "반품 등록 · 수정 불가"
    if not lock:
        try:
            tax_invoice_guard.ensure_not_invoiced(cursor, companyid, receiptno, "수정 · 삭제")
        except ValueError as error:
            lock, label = str(error), "세금계산서 발행 · 수정 불가"
    stock_dates = [item.get("receiptdate") for item in header.get("items") or [] if item.get("receiptdate")]
    floor = [d for d in (max(stock_dates) if stock_dates else None, (through + timedelta(days=1)) if through else None) if d]
    return {"edit_lock": lock, "edit_lock_label": label, "min_receptdate": max(floor).isoformat() if floor else None}


def _next_receiptno(cursor, companyid: str) -> str:
    today = datetime.now(ZoneInfo("Asia/Seoul")).date()
    prefix = f"OUT{today:%Y%m%d}"
    cursor.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"outbound-sequence:{companyid}:{prefix}",),
    )
    suffix_start = len(prefix) + 1
    cursor.execute(
        """SELECT COALESCE(MAX(substring(receiptno FROM %s)::bigint), 0)
           FROM Outbound01t
           WHERE companyid = %s
             AND receiptno LIKE %s   -- 접두어 검색: (companyid, receiptno varchar_pattern_ops) 인덱스로 그날 번호만 읽는다
             AND substring(receiptno FROM %s) ~ '^[0-9]{1,18}$'""",
        (suffix_start, companyid, prefix + "%", suffix_start),
    )
    next_sequence = cursor.fetchone()[0] + 1
    return f"{prefix}{next_sequence:05d}"


def _ensure_not_half_empty(source_key, demand: dict, stock: dict) -> None:
    """판매 뒤 로트에 수량만 0 이거나 중량만 0 인 잔량이 남으면 그 재고(와 원가)는 다시 팔 수 없게 된다 → 저장 전에 막는다.
    예) 10개 · 1000kg 에서 10개 · 990kg 판매 → 수량 0 · 중량 10kg 이 남음 → 조정중량으로 1000kg 을 맞추라고 안내."""
    left_qty = Decimal(str(stock["qty"])) - demand["qty"]
    left_weight = Decimal(str(stock["weight"])) - demand["weight"]
    if left_qty == 0 and left_weight > 0:
        raise ValueError(
            f"재고 {source_key[1]} {source_key[2]}행의 수량을 모두 매출하면 중량 {josa(f'{left_weight:,}', '이가')} 남아 다시 팔 수 없습니다. "
            f"중량을 잔량 전부({Decimal(str(stock['weight'])):,})로 맞추거나 조정중량으로 차이를 넣어 주세요."
        )
    if left_weight == 0 and left_qty > 0:
        raise ValueError(
            f"재고 {source_key[1]} {source_key[2]}행의 중량을 모두 매출하면 수량 {josa(f'{left_qty:,}', '이가')} 남아 다시 팔 수 없습니다. "
            f"수량을 잔량 전부({Decimal(str(stock['qty'])):,})로 맞춰 주세요."
        )


def _ensure_not_before_receipt(outbound_date, stock: dict):
    """출고일이 그 재고의 입고일(이동·가공 재고는 이동·가공일)보다 앞서면 수불장 날짜 순서가 깨진다."""
    receipt_date = stock.get("receiptdate")
    if isinstance(outbound_date, str):
        outbound_date = date.fromisoformat(outbound_date[:10])
    if outbound_date and receipt_date and outbound_date < receipt_date:
        name = stock.get("productname") or stock.get("itemname") or ""
        raise ValueError(f"{name} 재고의 입고일({receipt_date:%Y-%m-%d})보다 앞선 날짜로 매출할 수 없습니다.")


def list_available_stock(
    companyid: str,
    page: int = 1,
    page_size: int = 50,
    item_search: str = "",
    warehouse_search: str = "",
    customname: str = "",
    date_from: date | None = None,
    date_to: date | None = None,
    sourcetype: str = "",
    receiptno: str = "",
    materialname: str = "",
    thickness: Decimal | None = None,
    width: Decimal | None = None,
    length: Decimal | None = None,
):
    where = ["stock.companyid = %s"]
    params: list = [companyid]
    if materialname.strip():
        where.append("stock.materialname ILIKE %s")
        params.append(f"%{materialname.strip()}%")
    for column, value in (("stock.thickness", thickness), ("stock.width", width), ("stock.length", length)):
        if value is not None:
            where.append(f"{column} = %s")
            params.append(value)
    if item_search.strip():
        pattern = f"%{item_search.strip()}%"
        where.append("(stock.itemcode ILIKE %s OR stock.itemname ILIKE %s OR stock.productname ILIKE %s)")
        params.extend((pattern, pattern, pattern))
    if warehouse_search.strip():
        pattern = f"%{warehouse_search.strip()}%"
        where.append("(stock.warehousecode ILIKE %s OR stock.warehousecodename ILIKE %s)")
        params.extend((pattern, pattern))
    if customname.strip():
        where.append("stock.customname ILIKE %s")
        params.append(f"%{customname.strip()}%")
    if date_from:
        where.append("stock.receiptdate >= %s")
        params.append(date_from)
    if date_to:
        where.append("stock.receiptdate <= %s")
        params.append(date_to)
    if sourcetype.strip():
        # 재고구분(기초/입고/가공/이동)으로 거른다. 가공·이동 재고도 sourcetype 은 INBOUND 라서 stockkind 를 본다.
        where.append("stock.stockkind = %s")
        params.append(sourcetype.strip().upper())
    where_sql = " AND ".join(where)
    own_receipt = receiptno.strip()

    with _connect() as connection, connection.cursor() as cursor:
        # 전체 건수는 쪽을 넘겨도 같으므로 캐시 (그 회사에서 저장 · 수정 · 삭제 · 승인요청이 있으면 즉시 무효 — report_cache.py)
        total = report_cache.count_rows(
            companyid,
            f"""WITH own_allocation AS (
                    SELECT stocksourcetype, stocksourceno, stocksourceline,
                           SUM(qty) AS qty, SUM(weight) AS weight
                    FROM Outbound02t
                    WHERE companyid = %s AND receiptno = %s
                    GROUP BY stocksourcetype, stocksourceno, stocksourceline
                ), {reservation_module.reserved_cte()}
                SELECT COUNT(*)
                FROM CurrentStock01t AS stock
                LEFT JOIN own_allocation AS own
                  ON own.stocksourcetype = stock.sourcetype
                 AND own.stocksourceno = stock.sourceno
                 AND own.stocksourceline = stock.sourceline
                LEFT JOIN reserved AS rsv
                  ON rsv.sourcetype = stock.sourcetype
                 AND rsv.sourceno = stock.sourceno
                 AND rsv.sourceline = stock.sourceline
                WHERE {where_sql}
                  AND (stock.qty + COALESCE(own.qty, 0) > 0
                       OR stock.weight + COALESCE(own.weight, 0) > 0)""",
            (companyid, own_receipt, companyid, *params),
        )
        cursor.execute(
            f"""WITH own_allocation AS (
                    SELECT stocksourcetype, stocksourceno, stocksourceline,
                           SUM(qty) AS qty, SUM(weight) AS weight
                    FROM Outbound02t
                    WHERE companyid = %s AND receiptno = %s
                    GROUP BY stocksourcetype, stocksourceno, stocksourceline
                ), {reservation_module.reserved_cte()}
                SELECT stock.sourcetype, stock.sourceno, stock.sourceline, stock.receiptdate,
                       stock.customcode, stock.customname, stock.itemcode, stock.itemname,
                       stock.productname, stock.materialcode, stock.materialname,
                       stock.surfacecode, stock.surfacename, stock.myrtle, stock.manager,
                       stock.thickness, stock.width, stock.length,
                       stock.qty AS current_qty,
                       GREATEST(stock.qty + COALESCE(own.qty, 0) - COALESCE(rsv.qty, 0), 0) AS available_qty,
                       stock.qtyunit, COALESCE(qty_code.code_name, stock.qtyunit) AS qtyunit_name,
                       stock.weight AS current_weight,
                       GREATEST(stock.weight + COALESCE(own.weight, 0) - COALESCE(rsv.weight, 0), 0) AS available_weight,
                       COALESCE(rsv.qty, 0) AS reserved_qty, COALESCE(rsv.weight, 0) AS reserved_weight,
                       rsv.requests AS reserved_requests,
                       stock.unit, stock.warehousecode, stock.warehousecodename,
                       stock.stockkind, CASE WHEN stock.weight > 0 THEN ROUND(stock.costamt / stock.weight, 2) END AS costprice,
                       {linked_orders_sql("stock")} AS linked_orders
                FROM CurrentStock01t AS stock
                LEFT JOIN own_allocation AS own
                  ON own.stocksourcetype = stock.sourcetype
                 AND own.stocksourceno = stock.sourceno
                 AND own.stocksourceline = stock.sourceline
                LEFT JOIN reserved AS rsv
                  ON rsv.sourcetype = stock.sourcetype
                 AND rsv.sourceno = stock.sourceno
                 AND rsv.sourceline = stock.sourceline
                LEFT JOIN CodeMaster01t AS qty_code
                  ON qty_code.companyid = stock.companyid
                 AND qty_code.groupcode = 'QTY'
                 AND qty_code.code = stock.qtyunit
                WHERE {where_sql}
                  AND (stock.qty + COALESCE(own.qty, 0) > 0
                       OR stock.weight + COALESCE(own.weight, 0) > 0)
                ORDER BY stock.receiptdate, stock.sourcetype, stock.sourceno, stock.sourceline
                LIMIT %s OFFSET %s""",
            (companyid, own_receipt, companyid, *params, page_size, (page - 1) * page_size),
        )
        items = [_row_dict(cursor, row) for row in cursor.fetchall()]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def _original_expense_values(cursor, companyid: str, receiptno: str) -> dict:
    """수정 전 전표의 기타비용 코드 · 거래처 (사용중지된 값이라도 원래 값 그대로면 수정 저장을 허용한다)"""
    cursor.execute(
        """SELECT BTRIM(COALESCE(costcode, '')), BTRIM(COALESCE(costname, '')), BTRIM(COALESCE(customcode, ''))
           FROM Outbound03t WHERE companyid = %s AND receiptno = %s""",
        (companyid, receiptno),
    )
    costcodes, uncoded_names, customcodes = set(), set(), set()
    for costcode, costname, customcode in cursor.fetchall():
        if costcode:
            costcodes.add(costcode)
        elif costname:
            uncoded_names.add(costname.casefold())   # 예전에 코드 없이 저장된 비용 구분
        if customcode:
            customcodes.add(customcode)
    return {"costcodes": costcodes, "uncoded_names": uncoded_names, "customcodes": customcodes}


def _insert_outbound_expenses(cursor, companyid: str, companyname: str, receiptno: str,
                              expenses: list[dict], created_by: str | None = None,
                              updated_by: str | None = None, original: dict | None = None,
                              sales_customcode: str = "", sales_customname: str = ""):
    """sales_customcode/name: 이 전표의 매출처. 비용여부 '아니오'(매출처 부담) 줄은 화면과 같이 거래처를 매출처로 저장한다 (12/06)."""
    if not expenses:
        return
    # 수정 저장: 원래 전표에 있던 코드 · 거래처는 사용중지됐어도 허용, 새로 바꾼 값은 사용 중이어야 한다
    original = original or {}
    original_costcodes = list(original.get("costcodes") or ())
    original_uncoded_names = original.get("uncoded_names") or set()
    original_customcodes = list(original.get("customcodes") or ())
    normalized = []
    for index, expense in enumerate(expenses, start=1):
        costcode = str(expense.get("costcode") or "").strip()
        costname = str(expense.get("costname") or "").strip()
        if not costname:
            raise ValueError(f"{index}행 기타비용 구분을 입력해 주세요.")
        if costcode:
            cursor.execute(
                """SELECT code_name FROM CodeMaster01t
                   WHERE companyid = %s AND groupcode = 'OTHER_COST' AND code = %s
                     AND (UPPER(BTRIM(COALESCE(use_yn, 'N'))) = 'Y' OR code = ANY(%s))
                   LIMIT 1""",
                (companyid, costcode, original_costcodes),
            )
            cost_option = cursor.fetchone()
            if not cost_option:
                raise ValueError(f"{index}행 비용 구분 코드가 사용 중이 아닙니다.")
            if costname.casefold() != str(cost_option[0] or "").strip().casefold():
                raise ValueError(f"{index}행 비용 구분 코드와 이름이 일치하지 않습니다.")
        elif costname.casefold() not in original_uncoded_names:
            # 이름만 온 경우 (API 직접 호출 등): 사용 중인 비용 구분 중 이름이 정확히 하나 맞아야 한다
            cursor.execute(
                """SELECT code, code_name FROM CodeMaster01t
                   WHERE companyid = %s AND groupcode = 'OTHER_COST'
                     AND UPPER(BTRIM(COALESCE(use_yn, 'N'))) = 'Y'
                     AND LOWER(BTRIM(code_name)) = LOWER(%s)
                   ORDER BY code LIMIT 2""",
                (companyid, costname),
            )
            cost_matches = cursor.fetchall()
            if not cost_matches:
                raise ValueError(f"{index}행 사용 중인 비용 구분을 찾을 수 없습니다: {costname}")
            if len(cost_matches) > 1:
                raise ValueError(f"{index}행 비용 구분 이름이 중복되어 코드를 결정할 수 없습니다: {costname}")
            costcode = str(cost_matches[0][0] or "").strip()
            costname = str(cost_matches[0][1] or "").strip() or costname
        customcode = str(expense.get("customcode") or "").strip()
        customname = str(expense.get("customname") or "").strip()
        purchaseyn = str(expense.get("purchaseyn") or "N").strip().upper()
        if purchaseyn != "Y" and (sales_customcode or sales_customname):
            # 매출처 부담 비용: 화면은 거래처 칸을 잠그고 매출처로 보낸다 → 서버도 같은 값으로 저장 (금액 반영은 원래도 매출처)
            customcode, customname = sales_customcode.strip(), sales_customname.strip()
        elif customcode:
            cursor.execute(
                """SELECT customername FROM customer01t
                   WHERE companyid = %s AND customercode = %s
                     AND (UPPER(BTRIM(COALESCE(useyn, 'N'))) = 'Y' OR customercode = ANY(%s))
                   LIMIT 1""",
                (companyid, customcode, original_customcodes),
            )
            customer = cursor.fetchone()
            if not customer:
                raise ValueError(f"{index}행 기타비용 거래처를 찾을 수 없습니다.")
            actual_name = str(customer[0] or "").strip()
            if customname and customname.casefold() != actual_name.casefold():
                raise ValueError(f"{index}행 기타비용 거래처 코드와 이름이 일치하지 않습니다.")
            customname = actual_name
        elif customname:
            raise ValueError(f"{index}행 기타비용 거래처를 목록에서 선택해 주세요.")
        supplyamt = Decimal(str(expense.get("supplyamt") or 0))
        vat = Decimal(str(expense.get("vat") or 0))
        normalized.append((
            companyid, companyname, receiptno, index,
            costcode or None, costname,
            supplyamt, vat, supplyamt + vat, customcode, customname,
            purchaseyn,
            str(expense.get("description") or "").strip() or None,
            created_by or None, updated_by or None,
        ))
    execute_values(
        cursor,
        """INSERT INTO Outbound03t
           (companyid, companyname, receiptno, lineno, costcode, costname,
            supplyamt, vat, totalamt, customcode, customname, purchaseyn, description,
            created_by, updated_by)
           VALUES %s""",
        normalized,
        page_size=1000,
    )



def _kept_sources(items: list[dict], existing_usage: dict) -> set:
    """매출 수정: 주문 · 계획 연결 검사에서 빼 줄 재고 = 원래 전표가 쓰던 재고 중 원래 쓰던 양(수량 · 중량) 안에서만 쓰는 것.
    원래 1매 쓰던 재고를 10매로 늘리면 늘어난 만큼은 새로 쓰는 것이라 연결 검사를 받는다 (승인 예약 검사와 같은 기준)."""
    tolerance = Decimal("0.0005")
    demand = {}
    for item in items:
        try:
            key = (str(item["stocksourcetype"]).strip().upper(), str(item["stocksourceno"]).strip(), int(item["stocksourceline"]))
            qty, weight = Decimal(str(item.get("qty") or 0)), Decimal(str(item.get("weight") or 0))
        except (KeyError, TypeError, ValueError, ArithmeticError):
            continue
        used = demand.get(key, (Decimal(0), Decimal(0)))
        demand[key] = (used[0] + qty, used[1] + weight)
    kept = set()
    for key, (old_qty, old_weight) in existing_usage.items():
        new_qty, new_weight = demand.get(key, (Decimal(0), Decimal(0)))
        if new_qty <= Decimal(str(old_qty or 0)) + tolerance and new_weight <= Decimal(str(old_weight or 0)) + tolerance:
            kept.add(key)
    return kept


def _prefetch_source_rows(cursor, companyid: str, items: list[dict], allowed_keys=frozenset()) -> dict:
    """Lock and load every referenced stock source row with one query (sorted lock order).

    Keys with an invalid source type are skipped so the per-line validation that follows
    still reports exactly the same error, for the same line, as before.
    """
    keys = set()
    for item in items:
        try:
            key = (str(item["stocksourcetype"]).strip().upper(), str(item["stocksourceno"]).strip(),
                   int(item["stocksourceline"]))
        except (KeyError, TypeError, ValueError):
            continue
        if key[0] in {"OPENING", "INBOUND", "PROCESS"}:
            keys.add(key)
    if not keys:
        return {}
    # 주문서 관리에서 주문에 연결된 재고는 출고할 수 없다 (수정 중인 전표에 원래 있던 재고는 허용)
    ensure_not_linked(cursor, companyid, keys, allowed_keys)
    keys = sorted(keys)
    cursor.execute(
        """SELECT sourcetype, sourceno, sourceline, receiptdate, customcode, customname,
                  itemcode, itemname, productname, materialcode, materialname,
                  surfacecode, surfacename, myrtle, manager, thickness, width, length,
                  qty, qtyunit, weight, unit, warehousecode, warehousecodename
           FROM CurrentStock01t
           WHERE companyid = %s
             AND (sourcetype, sourceno, sourceline) IN (
                 SELECT * FROM unnest(%s::varchar[], %s::varchar[], %s::integer[])
             )
           ORDER BY sourcetype, sourceno, sourceline
           FOR UPDATE""",
        (companyid, [key[0] for key in keys], [key[1] for key in keys], [key[2] for key in keys]),
    )
    rows = {}
    for row in cursor.fetchall():
        record = _row_dict(cursor, row)
        rows[(record["sourcetype"], record["sourceno"], record["sourceline"])] = record
    return rows

def _save_new_receipt_groups(companyid: str, companyname: str, payload: dict, actor: str | None = None):
    items = payload["items"]
    default_date = payload.get("receptdate")
    default_code = (payload.get("customcode") or "").strip()
    default_name = (payload.get("customname") or "").strip()
    manager = (payload.get("manager") or "").strip()
    for index, item in enumerate(items, start=1):
        item["receptdate"] = default_date
        item["customcode"] = default_code
        item["customname"] = default_name
        if not item["receptdate"] or (not item["customcode"] and not item["customname"]):
            raise ValueError(f"{index}행의 매출일자와 거래처를 확인해 주세요.")

    try:
        with _connect() as connection, connection.cursor() as cursor:
            idempotency.claim(cursor, companyid, payload, "OUTBOUND", actor)
            # Shared company stock lock: inbound/outbound saves run concurrently with each other
            # (stock rows are row-locked), while opening stock / transfer / processing still take
            # the exclusive lock and therefore never overlap with them (same as before).
            cursor.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", (f"stand-stock:{companyid}",))
            month_close_module.ensure_open(cursor, companyid, [item["receptdate"] for item in items], "등록")
            customer_codes = list(dict.fromkeys(item["customcode"] for item in items if item["customcode"]))
            customer_names_input = list(dict.fromkeys(
                item["customname"].strip().lower() for item in items
                if not item["customcode"] and item["customname"].strip()
            ))
            cursor.execute(
                """SELECT customercode, customername FROM customer01t
                   WHERE companyid = %s AND UPPER(BTRIM(COALESCE(useyn, 'N'))) = 'Y'
                     AND (customercode = ANY(%s) OR LOWER(BTRIM(customername)) = ANY(%s)
                          OR LOWER(BTRIM(customercode)) = ANY(%s))""",
                (companyid, customer_codes, customer_names_input, customer_names_input),
            )
            customers = {code: (name or "").strip() for code, name in cursor.fetchall()}
            customer_tokens = {}
            for code, name in customers.items():
                for token in (str(code).strip().lower(), name.lower()):
                    if token:
                        customer_tokens.setdefault(token, set()).add(code)
            for index, item in enumerate(items, start=1):
                if not item["customcode"]:
                    matches = customer_tokens.get(item["customname"].strip().lower(), set())
                    if len(matches) != 1:
                        raise ValueError(f"{index}행 거래처를 찾을 수 없습니다. 등록된 거래처를 선택해 주세요.")
                    item["customcode"] = next(iter(matches))
                customer_name = customers.get(item["customcode"])
                if customer_name is None:
                    raise ValueError(f"{index}행 거래처코드({item['customcode']})를 사용할 수 없습니다. 거래처관리에서 등록 · 사용 여부를 확인해 주세요.")
                supplied_name = item["customname"].strip().lower()
                if supplied_name and supplied_name not in {customer_name.lower(), item["customcode"].strip().lower()}:
                    raise ValueError(f"{index}행 거래처코드와 거래처명이 서로 다른 거래처를 가리킵니다.")
                item["customname"] = customer_name

            cursor.execute(
                """SELECT code, code_name FROM CodeMaster01t
                   WHERE companyid = %s AND groupcode = 'PRICE_UNIT'
                     AND UPPER(BTRIM(use_yn)) = 'Y'""",
                (companyid,),
            )
            price_unit_names = {code: code_name or "" for code, code_name in cursor.fetchall()}
            price_bases = price_unit_module.load(cursor, companyid)
            invalid_units = [
                f"{index}행 단가기준({item['unit'].strip()})"
                for index, item in enumerate(items, start=1)
                if item["unit"].strip() not in price_unit_names
            ]
            if invalid_units:
                raise ValueError("등록되어 사용 중인 단가기준을 확인해 주세요: " + ", ".join(invalid_units[:5]))

            quantity_unit_codes, quantity_unit_names = _load_quantity_unit_maps(cursor, companyid)
            source_cache = {}
            demands = {}
            prefetched_sources = _prefetch_source_rows(cursor, companyid, items)
            for index, item in enumerate(items, start=1):
                source_key = (item["stocksourcetype"].strip().upper(), item["stocksourceno"].strip(), int(item["stocksourceline"]))
                if source_key[0] not in {"OPENING", "INBOUND", "PROCESS"}:
                    raise ValueError(f"{index}행 재고를 다시 선택해 주세요.")
                if source_key not in source_cache:
                    source_row = prefetched_sources.get(source_key)
                    if not source_row:
                        raise ValueError(f"{index}행에서 선택한 재고를 찾을 수 없습니다. 현재고를 다시 조회해 주세요.")
                    source_data = dict(source_row)
                    source_qtyunit = str(source_data.get("qtyunit") or "").strip()
                    source_data["qtyunit"] = quantity_unit_codes.get(source_qtyunit, source_qtyunit)
                    source_cache[source_key] = source_data
                stock = source_cache[source_key]
                _ensure_not_before_receipt(item.get("receptdate") or payload.get("receptdate"), stock)
                demand = demands.setdefault(source_key, {"qty": Decimal("0"), "weight": Decimal("0"), "stock": stock})
                demand["qty"] += Decimal(str(item["qty"]))
                demand["weight"] += Decimal(str(item["weight"]))
                item["_source_key"] = source_key
                item["_warehousecode"] = (stock.get("warehousecode") or "").strip()

            # 승인 통제: 다른 승인요청에 예약된 재고는 쓸 수 없다
            reservation_module.ensure_not_reserved(
                cursor, companyid, {key: (d["qty"], d["weight"]) for key, d in demands.items()})
            for source_key, demand in demands.items():
                stock = demand["stock"]
                if demand["qty"] > Decimal(str(stock["qty"])) or demand["weight"] > Decimal(str(stock["weight"])):
                    raise ValueError(f"재고 {source_key[1]} {source_key[2]}행의 남은 양보다 많이 매출할 수 없습니다.")
                _ensure_not_half_empty(source_key, demand, stock)
            _ensure_base_quantities(items, price_bases, lambda item: source_cache[item["_source_key"]].get("length"),
                                    price_unit_names)

            # One save creates one sales receipt keyed by the header (출고일자 / 매출처).
            # Detail lines keep their own source-stock warehouse, so a receipt may span warehouses.
            grouped_items = {}
            for item in items:
                group_key = (item["receptdate"], item["customcode"], "")
                grouped_items.setdefault(group_key, []).append(item)
            if payload.get("expenses") and len(grouped_items) != 1:
                raise ValueError("기타비용은 하나의 매출전표에 연결해야 합니다. 품목을 한 전표로 저장한 뒤 등록해 주세요.")

            created_receipts = []
            for (receptdate, customcode, warehousecode), group_items in grouped_items.items():
                receiptno = _next_receiptno(cursor, companyid)
                customer_name = customers[customcode]
                cursor.execute(
                    """INSERT INTO Outbound01t
                       (companyid, companyname, receiptno, receptdate, customcode, customname, manager, destination, description, subulyn,
                        created_by)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'N', %s)""",
                    (companyid, companyname, receiptno, receptdate, customcode, customer_name,
                     manager or None, (payload.get("destination") or "").strip() or None,
                     payload.get("description") or None, actor or None),
                )
                detail_values = []
                stock_lines = []
                for line_no, item in enumerate(group_items, start=1):
                    source_key = item["_source_key"]
                    stock = source_cache[source_key]
                    unit = item["unit"].strip()
                    qty = Decimal(str(item["qty"]))
                    weight = Decimal(str(item["weight"]))
                    unitprice = Decimal(str(item["unitprice"]))
                    supplyamt = _manual_supply(item)
                    if supplyamt is None:
                        supplyamt = _calculate_unit_amount(
                            weight, unitprice, price_unit_module.basis_of(price_bases, unit), qty=qty,
                            length=Decimal(str(stock["length"] or 0)),
                        )
                    vat = (supplyamt * Decimal("0.10")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    unitamt = supplyamt + vat
                    detail_values.append((
                        companyid, companyname, receiptno, line_no, *source_key,
                        stock["itemcode"], stock["itemname"], stock["productname"],
                        stock["surfacecode"], stock["surfacename"], stock["materialcode"] or "",
                        stock["materialname"] or "", stock["myrtle"], stock["thickness"], stock["width"], stock["length"],
                        qty, quantity_unit_names.get(stock["qtyunit"], stock["qtyunit"]), weight,
                        Decimal(str(item.get("adjweight") or 0)),
                        price_unit_names.get(unit) or unit, unitprice, supplyamt, vat, unitamt,
                        stock["warehousecode"], stock["warehousecodename"], item.get("description", "").strip() or None,
                        manager or None, actor or None, None,
                    ))
                    stock_lines.append({
                        "stocksourcetype": source_key[0], "stocksourceno": source_key[1], "stocksourceline": source_key[2],
                        "receptdate": receptdate, "customcode": customcode, "customname": customer_name,
                        "lineno": line_no, "itemcode": stock["itemcode"], "itemname": stock["itemname"],
                        "thickness": stock["thickness"], "width": stock["width"], "length": stock["length"],
                        "qty": qty, "qtyunit": stock["qtyunit"], "weight": weight,
                        "unit": unit, "unitprice": unitprice, "supplyamt": supplyamt, "vat": vat, "unitamt": unitamt,
                        "warehousecode": stock["warehousecode"], "warehousecodename": stock["warehousecodename"],
                        "manager": manager or None,
                    })
                execute_values(
                    cursor,
                    """INSERT INTO Outbound02t
                       (companyid, companyname, receiptno, lineno, stocksourcetype, stocksourceno, stocksourceline,
                        itemcode, itemname, productname, surfacecode, surfacename, materialcode, materialname, myrtle,
                        thickness, width, length, qty, qtyunit, weight, adjweight, unit, unitprice, supplyamt, vat, unitamt,
                        warehousecode, warehousecodename, description, manager, created_by, updated_by)
                       VALUES %s""",
                    detail_values,
                    page_size=1000,
                )
                current_stock_module.record_document(
                    cursor, companyid, companyname, receptdate, "OUT", receiptno, stock_lines,
                    customcode=customcode, customname=customer_name, created_by=actor,
                )
                _insert_outbound_expenses(
                    cursor, companyid, companyname, receiptno,
                    payload.get("expenses") or [], created_by=actor,
                    sales_customcode=customcode, sales_customname=customer_name,
                )
                created_receipts.append({
                    "receiptno": receiptno, "receptdate": receptdate.isoformat(),
                    "customcode": customcode, "customname": customer_name,
                    "warehousecode": warehousecode, "saved_count": len(group_items),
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
        if "outbound01t_pkey" in message or "duplicate key" in message:
            raise ValueError("매출전표 번호가 중복되었습니다. 다시 저장해 주세요.") from error
        raise
    except Exception:
        logger.exception("Failed to save grouped outbound receipts")
        raise


def save_receipt(companyid: str, companyname: str, payload: dict, actor: str | None = None):
    if payload.get("is_new"):
        return _save_new_receipt_groups(companyid, companyname, payload, actor)
    receiptno = (payload.get("receiptno") or "").strip()
    items = payload["items"]
    try:
        with _connect() as connection, connection.cursor() as cursor:
            # Shared company stock lock: inbound/outbound saves run concurrently with each other
            # (stock rows are row-locked), while opening stock / transfer / processing still take
            # the exclusive lock and therefore never overlap with them (same as before).
            cursor.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", (f"stand-stock:{companyid}",))
            customcode = (payload.get("customcode") or "").strip()
            supplied_customer_name = (payload.get("customname") or "").strip()
            manager = (payload.get("manager") or "").strip()
            # 수정: 원래 전표 값 (매출처 · 단가기준 · 기타비용) — 원래 값 그대로면 사용중지됐어도 허용한다
            original_customcode = None
            original_units: set[str] = set()
            original_expenses = None
            if not payload.get("is_new") and receiptno:
                cursor.execute(
                    "SELECT BTRIM(COALESCE(customcode, '')) FROM Outbound01t WHERE companyid = %s AND receiptno = %s",
                    (companyid, receiptno),
                )
                original_header = cursor.fetchone()
                original_customcode = (original_header[0] or None) if original_header else None
                cursor.execute(
                    """SELECT DISTINCT BTRIM(unit) FROM Outbound02t
                       WHERE companyid = %s AND receiptno = %s AND COALESCE(BTRIM(unit), '') <> ''""",
                    (companyid, receiptno),
                )
                original_units = {str(row[0]) for row in cursor.fetchall()}
                original_expenses = _original_expense_values(cursor, companyid, receiptno)
            if customcode:
                cursor.execute(
                    """SELECT customername FROM customer01t
                       WHERE companyid = %s AND customercode = %s
                         AND (UPPER(BTRIM(COALESCE(useyn, 'N'))) = 'Y' OR customercode = %s)
                       LIMIT 1""",
                    (companyid, customcode, original_customcode),
                )
                customer_row = cursor.fetchone()
                if not customer_row:
                    raise ValueError(f"사용할 수 없는 거래처 코드입니다: {customcode}")
                customer_name = (customer_row[0] or "").strip()
                if supplied_customer_name and supplied_customer_name.casefold() != customer_name.casefold():
                    raise ValueError("거래처 코드와 거래처명이 일치하지 않습니다.")
            else:
                if not supplied_customer_name:
                    raise ValueError("거래처를 선택해 주세요.")
                cursor.execute(
                    """SELECT customercode, customername FROM customer01t
                       WHERE companyid = %s AND UPPER(BTRIM(COALESCE(useyn, 'N'))) = 'Y'
                         AND LOWER(BTRIM(customername)) = LOWER(%s)
                       ORDER BY customercode LIMIT 2""",
                    (companyid, supplied_customer_name),
                )
                matching_customers = cursor.fetchall()
                if not matching_customers:
                    raise ValueError(f"사용 중인 거래처를 찾을 수 없습니다: {supplied_customer_name}")
                if len(matching_customers) > 1:
                    raise ValueError(f"거래처명이 중복되어 코드를 결정할 수 없습니다: {supplied_customer_name}")
                customcode, customer_name = matching_customers[0]
                customer_name = (customer_name or "").strip()
            if payload.get("is_new"):
                receiptno = _next_receiptno(cursor, companyid)
            else:
                cursor.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (f"outbound:{companyid}:{receiptno}",),
                )
                idempotency.ensure_unchanged(cursor, "OUTBOUND", companyid, receiptno, payload)

            cursor.execute(
                """SELECT code, code_name, UPPER(BTRIM(COALESCE(use_yn, 'N'))) = 'Y' FROM CodeMaster01t
                   WHERE companyid = %s AND groupcode = 'PRICE_UNIT'""",
                (companyid,),
            )
            price_unit_names = {}
            for code, code_name, active in cursor.fetchall():
                if active:
                    price_unit_names[code] = code_name or ""
                elif original_units and (code in original_units or (code_name or "").strip() in original_units):
                    # 사용중지된 단가기준이라도 원래 전표 행의 값이면 허용 (상세에는 코드명으로 저장돼 화면이 코드명을 보낸다)
                    price_unit_names.setdefault(code, code_name or "")
                    if (code_name or "").strip():
                        price_unit_names.setdefault(code_name.strip(), code_name.strip())
            price_bases = price_unit_module.load(cursor, companyid)
            unit_errors = [
                f"{index}행 판매 단가기준({item['unit'].strip()})이 없거나 사용중지 상태입니다"
                for index, item in enumerate(items, start=1)
                if item["unit"].strip() not in price_unit_names
            ]
            if unit_errors:
                raise ValueError("단가 기준을 확인해 주세요: " + " / ".join(unit_errors[:5]))

            cursor.execute(
                """SELECT COALESCE(subulyn, 'N'), customcode, description, created_by, receptdate
                   FROM Outbound01t WHERE companyid = %s AND receiptno = %s FOR UPDATE""",
                (companyid, receiptno),
            )
            existing = cursor.fetchone()
            # 수정이면 원래 일자와 바뀐 일자 둘 다 마감 전이어야 한다
            month_close_module.ensure_open(
                cursor, companyid, [payload["receptdate"], existing[4] if existing else None],
                "수정" if existing else "등록",
            )
            if existing and str(existing[0] or "N").strip().upper() in {"Y", "YES", "확정"}:
                raise ValueError("수불 확정된 매출전표는 수정할 수 없습니다.")
            if existing and (
                str(existing[1] or "").strip() != customcode
                or str(existing[2] or "").strip() != str(payload.get("description") or "").strip()
            ):
                raise ValueError("저장된 매출전표의 매출처와 비고는 수정할 수 없습니다.")
            if payload.get("is_new") and existing:
                raise ValueError(f"이미 등록된 매출전표번호입니다: {receiptno}")
            if not payload.get("is_new") and not existing:
                raise ValueError("수정할 매출전표가 없습니다. 목록을 새로고침해 주세요.")
            if existing:
                outbound_return_module.ensure_no_returns(cursor, companyid, receiptno, "수정")
                tax_invoice_guard.ensure_not_invoiced(cursor, companyid, receiptno, "수정")

            # 원래 전표에 있던 원천 재고 (주문 연결 검사에서 제외) — 상세를 지우기 전에 읽는다
            existing_sources = set()
            existing_usage = {}   # 원래 전표가 쓰던 재고량 (예약 재고라도 이만큼은 그대로 둘 수 있다)
            if existing:
                cursor.execute(
                    """SELECT UPPER(stocksourcetype), stocksourceno, stocksourceline, SUM(qty), SUM(weight)
                       FROM Outbound02t WHERE companyid = %s AND receiptno = %s
                       GROUP BY 1, 2, 3""",
                    (companyid, receiptno),
                )
                existing_usage = {(t, n, int(l)): (q or 0, w or 0) for t, n, l, q, w in cursor.fetchall()}
                existing_sources = set(existing_usage)

            if existing:
                # 원래 재고 + 새로 고른 재고를 한 번에(정렬 순서로) 먼저 잠근다. 원래 재고를 되돌릴 때와 새 재고를 읽을 때
                # 두 번에 나눠 잠그면, 같은 재고를 엇갈려 쓰는 매출반품 · 다른 매출 수정과 서로 기다리다 교착될 수 있다.
                new_sources = {
                    (str(item.get("stocksourcetype") or "").strip().upper(), str(item.get("stocksourceno") or "").strip(),
                     int(item["stocksourceline"]))
                    for item in items if str(item.get("stocksourceno") or "").strip() and item.get("stocksourceline") is not None
                }
                current_stock_module._lock_rows_sorted(cursor, companyid, list(existing_sources | new_sources))
                current_stock_module.reverse_document(cursor, companyid, "OUT", receiptno, actor=actor)
                cursor.execute(
                    """UPDATE Outbound01t
                       SET receptdate = %s, customcode = %s, customname = %s,
                           manager = %s, destination = %s, description = %s, updated_at = CURRENT_TIMESTAMP,
                           updated_by = %s
                       WHERE companyid = %s AND receiptno = %s""",
                    (payload["receptdate"], customcode, customer_name,
                     manager or None, (payload.get("destination") or "").strip() or None,
                     payload.get("description") or None, actor or None, companyid, receiptno),
                )
                cursor.execute(
                    "DELETE FROM Outbound02t WHERE companyid = %s AND receiptno = %s",
                    (companyid, receiptno),
                )
                cursor.execute(
                    "DELETE FROM Outbound03t WHERE companyid = %s AND receiptno = %s",
                    (companyid, receiptno),
                )
            else:
                cursor.execute(
                    """INSERT INTO Outbound01t
                       (companyid, companyname, receiptno, receptdate, customcode,
                        customname, manager, destination, description, subulyn, created_by)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'N', %s)""",
                    (companyid, companyname, receiptno, payload["receptdate"], customcode,
                     customer_name, manager or None, (payload.get("destination") or "").strip() or None,
                     payload.get("description") or None, actor or None),
                )
            # Detail/expense rows are re-inserted on edit: keep the original creator and
            # record the editor as the modifier.
            detail_created_by = (existing[3] if existing else actor) or None
            detail_updated_by = (actor or None) if existing else None
            quantity_unit_codes, quantity_unit_names = _load_quantity_unit_maps(cursor, companyid)
            source_cache = {}
            demands = {}
            prefetched_sources = _prefetch_source_rows(cursor, companyid, items, _kept_sources(items, existing_usage))
            for index, item in enumerate(items, start=1):
                source_key = (
                    item["stocksourcetype"].strip().upper(),
                    item["stocksourceno"].strip(),
                    int(item["stocksourceline"]),
                )
                if source_key[0] not in {"OPENING", "INBOUND", "PROCESS"}:
                    raise ValueError(f"{index}행 재고를 다시 선택해 주세요.")
                if source_key not in source_cache:
                    source_row = prefetched_sources.get(source_key)
                    if not source_row:
                        raise ValueError(f"{index}행에서 선택한 재고를 찾을 수 없습니다. 현재고를 다시 조회해 주세요.")
                    source_data = dict(source_row)
                    source_qtyunit = str(source_data.get("qtyunit") or "").strip()
                    source_data["qtyunit"] = quantity_unit_codes.get(source_qtyunit, source_qtyunit)
                    source_cache[source_key] = source_data
                stock = source_cache[source_key]
                _ensure_not_before_receipt(payload.get("receptdate"), stock)
                demand = demands.setdefault(source_key, {"qty": Decimal("0"), "weight": Decimal("0"), "stock": stock})
                demand["qty"] += Decimal(str(item["qty"]))
                demand["weight"] += Decimal(str(item["weight"]))

            reservation_module.ensure_not_reserved(
                cursor, companyid, {key: (d["qty"], d["weight"]) for key, d in demands.items()}, existing_usage)
            for source_key, demand in demands.items():
                stock = demand["stock"]
                if demand["qty"] > Decimal(str(stock["qty"])) or demand["weight"] > Decimal(str(stock["weight"])):
                    raise ValueError(
                        f"재고 {source_key[1]} {source_key[2]}행의 남은 양을 넘었습니다. "
                        f"수량 {stock['qty']}, 중량 {stock['weight']} 이하로 입력해 주세요."
                    )
                _ensure_not_half_empty(source_key, demand, stock)
            _ensure_base_quantities(
                items, price_bases,
                lambda item: source_cache[(item["stocksourcetype"].strip().upper(), item["stocksourceno"].strip(),
                                           int(item["stocksourceline"]))].get("length"),
                price_unit_names)

            detail_values = []
            stock_lines = []
            for line_no, item in enumerate(items, start=1):
                source_key = (item["stocksourcetype"].strip().upper(), item["stocksourceno"].strip(), int(item["stocksourceline"]))
                stock = source_cache[source_key]
                unit = item["unit"].strip()
                qty = Decimal(str(item["qty"]))
                weight = Decimal(str(item["weight"]))
                unitprice = Decimal(str(item["unitprice"]))
                supplyamt = _manual_supply(item)
                if supplyamt is None:
                    supplyamt = _calculate_unit_amount(
                        weight, unitprice, price_unit_module.basis_of(price_bases, unit), qty=qty,
                        length=Decimal(str(stock["length"] or 0)),
                    )
                vat = (supplyamt * Decimal("0.10")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                unitamt = supplyamt + vat
                detail_values.append((
                    companyid, companyname, receiptno, line_no, *source_key,
                    stock["itemcode"], stock["itemname"], stock["productname"],
                    stock["surfacecode"], stock["surfacename"], stock["materialcode"] or "",
                    stock["materialname"] or "", stock["myrtle"], stock["thickness"], stock["width"], stock["length"],
                    qty, quantity_unit_names.get(stock["qtyunit"], stock["qtyunit"]), weight,
                    Decimal(str(item.get("adjweight") or 0)),
                    price_unit_names.get(unit) or unit, unitprice, supplyamt, vat, unitamt,
                    stock["warehousecode"], stock["warehousecodename"], item.get("description", "").strip() or None,
                    manager or None, detail_created_by, detail_updated_by,
                ))
                stock_lines.append({
                    "stocksourcetype": source_key[0], "stocksourceno": source_key[1], "stocksourceline": source_key[2],
                    "receptdate": payload["receptdate"],
                    "customcode": customcode, "customname": customer_name,
                    "lineno": line_no, "itemcode": stock["itemcode"], "itemname": stock["itemname"],
                    "thickness": stock["thickness"], "width": stock["width"], "length": stock["length"],
                    "qty": qty, "qtyunit": stock["qtyunit"], "weight": weight,
                    "unit": unit, "unitprice": unitprice, "supplyamt": supplyamt, "vat": vat, "unitamt": unitamt,
                    "warehousecode": stock["warehousecode"], "warehousecodename": stock["warehousecodename"],
                    "manager": manager or None,
                })
            execute_values(
                cursor,
                """INSERT INTO Outbound02t
                   (companyid, companyname, receiptno, lineno, stocksourcetype, stocksourceno, stocksourceline,
                    itemcode, itemname, productname, surfacecode, surfacename, materialcode, materialname, myrtle,
                    thickness, width, length, qty, qtyunit, weight, adjweight, unit, unitprice, supplyamt, vat, unitamt,
                    warehousecode, warehousecodename, description, manager, created_by, updated_by)
                   VALUES %s""",
                detail_values,
                page_size=1000,
            )
            current_stock_module.record_document(
                cursor, companyid, companyname, payload["receptdate"], "OUT", receiptno, stock_lines,
                customcode=customcode, customname=customer_name,
                created_by=detail_created_by, updated_by=detail_updated_by,
            )
            _insert_outbound_expenses(
                cursor, companyid, companyname, receiptno,
                payload.get("expenses") or [],
                created_by=detail_created_by, updated_by=detail_updated_by,
                original=original_expenses,
                sales_customcode=customcode, sales_customname=customer_name,
            )
        return {"receiptno": receiptno, "saved_count": len(items)}
    except ValueError:
        raise
    except IntegrityError as error:
        message = str(error).lower()
        if "outbound01t_pkey" in message or "duplicate key" in message:
            raise ValueError(f"이미 등록된 매출전표번호입니다: {receiptno}") from error
        raise
    except Exception:
        logger.exception("Failed to save outbound receipt")
        raise


def update_receipt_sales_fields(companyid: str, receiptno: str, data: OutboundSalesFieldsUpdateRequest,
                                actor: str | None = None) -> dict:
    """저장된 매출전표의 담당자 · 착지 · 판매단가만 고친다. 재고(CurrentStock01t)와 원가(costamt)는 건드리지 않는다.

    판매단가를 바꾸면 그 행의 공급가 · 부가세 · 합계를 저장 때와 같은 규칙(_calculate_unit_amount)으로 다시 계산해
    매출상세(Outbound02t)와 수불장 출고 행(Iniop01t OUT)에 함께 반영한다. 매출이익 · 거래처원장 · 매출조회는
    매출상세를 조회 때 읽으므로 따로 맞출 것이 없다. 마감된 달 · 수불 확정 전표는 수정할 수 없다.
    """
    actor = actor or None
    with _connect() as connection, connection.cursor() as cursor:
        # 기초재고 재계산처럼 수불장을 다시 쓰는 작업과 겹치지 않게 담당자 수정과 같은 공유 잠금을 잡는다.
        cursor.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", (f"stand-stock:{companyid}",))
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"outbound:{companyid}:{receiptno}",))
        cursor.execute(
            """SELECT COALESCE(subulyn, 'N'), receptdate FROM Outbound01t
               WHERE companyid = %s AND receiptno = %s FOR UPDATE""",
            (companyid, receiptno),
        )
        receipt = cursor.fetchone()
        if not receipt:
            raise ValueError("매출전표를 찾을 수 없습니다.")
        month_close_module.ensure_open(cursor, companyid, [receipt[1]], "수정")
        if str(receipt[0] or "N").strip().upper() in {"Y", "YES", "\uD655\uC815"}:
            raise ValueError("수불 확정된 매출전표는 수정할 수 없습니다.")

        header_sets, header_params = [], []
        if data.manager is not None:
            header_sets.append("manager = %s")
            header_params.append(data.manager or None)
        if data.destination is not None:
            header_sets.append("destination = %s")
            header_params.append(data.destination or None)
        header_sets.append("updated_at = CURRENT_TIMESTAMP")
        header_sets.append("updated_by = %s")
        cursor.execute(
            f"UPDATE Outbound01t SET {', '.join(header_sets)} WHERE companyid = %s AND receiptno = %s",
            (*header_params, actor, companyid, receiptno),
        )

        if data.manager is not None:
            cursor.execute(
                """UPDATE Outbound02t SET manager = %s, updated_at = CURRENT_TIMESTAMP, updated_by = %s
                   WHERE companyid = %s AND receiptno = %s""",
                (data.manager or None, actor, companyid, receiptno),
            )
            detail_count = cursor.rowcount
            cursor.execute(
                """UPDATE Iniop01t SET manager = %s, updated_at = CURRENT_TIMESTAMP, updated_by = COALESCE(%s, updated_by)
                   WHERE companyid = %s AND iniotype = 'OUT' AND receiptno = %s""",
                (data.manager or None, actor, companyid, receiptno),
            )
            if cursor.rowcount != detail_count:
                raise ValueError("수불장 담당자 반영 건수가 맞지 않습니다.")

        changes = []
        if data.prices:
            requested = {price.lineno: price.unitprice for price in data.prices}
            manual = {price.lineno: _manual_supply({"supplyamt": price.supplyamt}) for price in data.prices}
            # 반품이 붙은 매출의 단가 · 공급가를 바꾸면 반품 금액 기준이 달라진다 → 실제로 바뀌는 줄이 있으면 막는다
            cursor.execute(
                """SELECT d.lineno, d.unitprice, d.supplyamt FROM Outbound02t d
                   WHERE d.companyid = %s AND d.receiptno = %s AND d.lineno = ANY(%s)""",
                (companyid, receiptno, list(requested)),
            )
            if any(old is None or Decimal(str(old)) != requested[int(no)]
                   or (manual[int(no)] is not None and Decimal(str(old_supply or 0)) != manual[int(no)])
                   for no, old, old_supply in cursor.fetchall()):
                outbound_return_module.ensure_no_returns(cursor, companyid, receiptno, "단가 수정")
                tax_invoice_guard.ensure_not_invoiced(cursor, companyid, receiptno, "단가 수정")
            cursor.execute(
                """SELECT lineno, qty, weight, length, unit, unitprice, supplyamt FROM Outbound02t
                   WHERE companyid = %s AND receiptno = %s AND lineno = ANY(%s)
                   FOR UPDATE""",
                (companyid, receiptno, list(requested)),
            )
            lines = cursor.fetchall()
            missing = sorted(set(requested) - {int(line[0]) for line in lines})
            if missing:
                raise ValueError(f"매출상세 행을 찾을 수 없습니다 (순번 {', '.join(map(str, missing[:5]))}). 목록을 새로고침해 주세요.")
            # 매출상세의 단가기준은 코드명으로 저장된다 → 코드를 찾아 저장 때와 같은 계산 토큰(코드 + 코드명)을 만든다.
            cursor.execute(
                "SELECT code, code_name FROM CodeMaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT'",
                (companyid,),
            )
            unit_codes: dict[str, str] = {}
            for code, code_name in cursor.fetchall():
                code, code_name = str(code or "").strip(), str(code_name or "").strip()
                if code_name:
                    unit_codes.setdefault(code_name, code)
                if code:
                    unit_codes.setdefault(code, code)
            price_bases = price_unit_module.load(cursor, companyid)
            for lineno, qty, weight, length, unit, old_price, old_supply in lines:
                unitprice = requested[int(lineno)]
                entered = manual[int(lineno)]
                if old_price is not None and Decimal(str(old_price)) == unitprice and (
                        entered is None or Decimal(str(old_supply or 0)) == entered):
                    continue  # 단가 · 공급가가 그대로면 금액도 그대로
                unit_name = str(unit or "").strip()
                if entered is not None:   # 공급가를 직접 넣은 줄: 그 값으로 (부가세는 10%)
                    vat = (entered * Decimal("0.10")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    changes.append((int(lineno), unitprice, entered, vat, entered + vat))
                    continue
                _ensure_base_quantities(
                    [{"unit": unit_name, "weight": weight, "qty": qty, "unitprice": unitprice}], price_bases,
                    lambda _item: length, row_label=lambda _index, _item: f"순번 {lineno}",
                    advice="공급가를 직접 입력하거나, 매출을 삭제한 뒤 다른 단가단위로 다시 등록해 주세요.")
                # weight = 저장된 총중량 (조정 포함), length = 원천 재고 길이 — 저장 때 계산과 같은 값
                supplyamt = _calculate_unit_amount(
                    Decimal(str(weight or 0)), unitprice, price_unit_module.basis_of(price_bases, unit_name),
                    qty=Decimal(str(qty or 0)), length=Decimal(str(length or 0)),
                )
                vat = (supplyamt * Decimal("0.10")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                changes.append((int(lineno), unitprice, supplyamt, vat, supplyamt + vat))

        if changes:
            # 행마다 왕복하지 않도록 배열(unnest)로 한 번에 바꾼다 (매출상세 · 수불장 출고 행 각 1문장).
            columns = [list(column) for column in zip(*changes)]
            cursor.execute(
                """UPDATE Outbound02t AS d
                   SET unitprice = v.unitprice, supplyamt = v.supplyamt, vat = v.vat, unitamt = v.unitamt,
                       updated_at = CURRENT_TIMESTAMP, updated_by = %s
                   FROM unnest(%s::integer[], %s::numeric[], %s::numeric[], %s::numeric[], %s::numeric[])
                        AS v(lineno, unitprice, supplyamt, vat, unitamt)
                   WHERE d.companyid = %s AND d.receiptno = %s AND d.lineno = v.lineno""",
                (actor, *columns, companyid, receiptno),
            )
            if cursor.rowcount != len(changes):
                raise ValueError("매출상세 단가 반영 건수가 맞지 않습니다.")
            cursor.execute(
                """UPDATE Iniop01t AS i
                   SET unitprice = v.unitprice, supplyamt = v.supplyamt, vat = v.vat, unitamt = v.unitamt,
                       updated_at = CURRENT_TIMESTAMP, updated_by = COALESCE(%s, i.updated_by)
                   FROM unnest(%s::integer[], %s::numeric[], %s::numeric[], %s::numeric[], %s::numeric[])
                        AS v(lineno, unitprice, supplyamt, vat, unitamt)
                   WHERE i.companyid = %s AND i.iniotype = 'OUT' AND i.receiptno = %s AND i.lineno = v.lineno""",
                (actor, *columns, companyid, receiptno),
            )
            if cursor.rowcount != len(changes):
                raise ValueError("수불장 출고 행이 매출상세와 맞지 않아 단가를 반영하지 못했습니다.")
    return {"price_count": len(changes)}


def update_receipt_manager(companyid: str, receiptno: str, manager: str, actor: str | None = None):
    normalized_manager = (manager or "").strip()
    with _connect() as connection, connection.cursor() as cursor:
        # Shared company stock lock: inbound/outbound saves run concurrently with each other
        # (stock rows are row-locked), while opening stock / transfer / processing still take
        # the exclusive lock and therefore never overlap with them (same as before).
        cursor.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", (f"stand-stock:{companyid}",))
        # 잠금 순서는 매출 수정 · 삭제 · 매출반품과 같게: 매출 전표 잠금 → 월마감 확인 → 머리 행
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"outbound:{companyid}:{receiptno}",))
        cursor.execute("SELECT receptdate FROM Outbound01t WHERE companyid = %s AND receiptno = %s", (companyid, receiptno))
        dated = cursor.fetchone()
        if not dated:
            raise ValueError("매출전표를 찾을 수 없습니다.")
        month_close_module.ensure_open(cursor, companyid, [dated[0]], "수정")
        cursor.execute(
            """SELECT COALESCE(subulyn, 'N'), receptdate
               FROM Outbound01t
               WHERE companyid = %s AND receiptno = %s
               FOR UPDATE""",
            (companyid, receiptno),
        )
        receipt = cursor.fetchone()
        if not receipt:
            raise ValueError("매출전표를 찾을 수 없습니다.")
        if str(receipt[0] or "N").strip().upper() in {"Y", "YES", "\uD655\uC815"}:
            raise ValueError("수불 확정된 매출전표는 수정할 수 없습니다.")

        cursor.execute(
            """UPDATE Outbound01t
               SET manager = %s, updated_at = CURRENT_TIMESTAMP, updated_by = %s
               WHERE companyid = %s AND receiptno = %s""",
            (normalized_manager or None, actor or None, companyid, receiptno),
        )
        cursor.execute(
            "SELECT COUNT(*) FROM Outbound02t WHERE companyid = %s AND receiptno = %s",
            (companyid, receiptno),
        )
        updated_count = cursor.fetchone()[0]
        if not updated_count:
            raise ValueError("매출전표에 상세 행이 없습니다.")
        cursor.execute(
            """UPDATE Outbound02t
               SET manager = %s, updated_at = CURRENT_TIMESTAMP, updated_by = %s
               WHERE companyid = %s AND receiptno = %s""",
            (normalized_manager or None, actor or None, companyid, receiptno),
        )
        if cursor.rowcount != updated_count:
            raise ValueError("매출상세 담당자 반영 건수가 맞지 않습니다.")
        cursor.execute(
            """UPDATE Iniop01t
               SET manager = %s, updated_at = CURRENT_TIMESTAMP, updated_by = COALESCE(%s, updated_by)
               WHERE companyid = %s AND iniotype = 'OUT' AND receiptno = %s""",
            (normalized_manager or None, actor or None, companyid, receiptno),
        )
        if cursor.rowcount != updated_count:
            raise ValueError("수불장 담당자 반영 건수가 맞지 않습니다.")
    return updated_count


def delete_receipt(companyid: str, receiptno: str, actor: str | None = None):
    with _connect() as connection, connection.cursor() as cursor:
        # Shared company stock lock: inbound/outbound saves run concurrently with each other
        # (stock rows are row-locked), while opening stock / transfer / processing still take
        # the exclusive lock and therefore never overlap with them (same as before).
        cursor.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", (f"stand-stock:{companyid}",))
        # 매출 수정 · 매출반품 저장과 같은 전표 잠금 (행 잠금보다 먼저 → 서로 기다리다 멈추지 않는다)
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"outbound:{companyid}:{receiptno}",))
        cursor.execute(
            "SELECT COALESCE(subulyn, 'N'), receptdate FROM Outbound01t WHERE companyid = %s AND receiptno = %s FOR UPDATE",
            (companyid, receiptno),
        )
        row = cursor.fetchone()
        if not row:
            return 0
        month_close_module.ensure_open(cursor, companyid, [row[1]], "삭제")
        if str(row[0] or "N").strip().upper() in {"Y", "YES", "확정"}:
            raise ValueError("수불 확정된 매출전표는 삭제할 수 없습니다.")
        outbound_return_module.ensure_no_returns(cursor, companyid, receiptno, "삭제")
        tax_invoice_guard.ensure_not_invoiced(cursor, companyid, receiptno, "삭제")
        current_stock_module.reverse_document(cursor, companyid, "OUT", receiptno, actor=actor)
        cursor.execute("DELETE FROM Outbound02t WHERE companyid = %s AND receiptno = %s", (companyid, receiptno))
        cursor.execute("DELETE FROM Outbound01t WHERE companyid = %s AND receiptno = %s", (companyid, receiptno))
        return 1
