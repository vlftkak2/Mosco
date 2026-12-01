"""매입반품 · 매출반품 공용 (재고 로트 · 수불장 · 금액 나누기).

  매입반품 = 원 매입 줄의 로트에서 반품 수량 · 중량을 뺀다 (수불장 OUT / PUR_RET). 원가는 매출과 같은 규칙으로 빠진다.
  매출반품 = 원 매출 줄이 쓴 로트로 되돌린다 (수불장 IN / SAL_RET). 원가는 그 매출 때 빠진 원가를 비율로 되돌린다.

금액 · 원가를 나눌 때는 남은 것 × (이번 양 ÷ 남은 양)을 반올림하고, 남은 양을 다 반품하면 남은 금액 전부를 가져간다
→ 몇 번에 나눠 반품해도 반품 합계 = 원 줄 금액 · 원가 (끝전까지 일치).
"""
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from psycopg2.extras import execute_values

from services.inventory import CurrentStock as current_stock_module

ZERO = Decimal("0")
CENT = Decimal("0.01")
KIND_NAMES = {"PUR_RET": "매입반품", "SAL_RET": "매출반품"}


def dec(value) -> Decimal:
    return Decimal(str(value if value not in (None, "") else 0))


def line_filters(filters: dict) -> tuple[list[str], list]:
    """원전표 줄 선택 창의 조회조건 (h = 원 전표 머리, d = 원 전표 줄). 매출 재고 선택과 같은 항목 · 같은 규칙."""
    where: list[str] = []
    params: list = []
    text = lambda key: str(filters.get(key) or "").strip()   # noqa: E731
    if filters.get("date_from"):
        where.append("h.receptdate >= %s")
        params.append(filters["date_from"])
    if filters.get("date_to"):
        where.append("h.receptdate <= %s")
        params.append(filters["date_to"])
    if text("receiptno"):
        where.append("h.receiptno ILIKE %s")
        params.append(f"%{text('receiptno')}%")
    if text("customname"):
        where.append("(h.customcode ILIKE %s OR h.customname ILIKE %s)")
        params.extend((f"%{text('customname')}%",) * 2)
    if text("item_search"):
        where.append("(d.itemcode ILIKE %s OR d.itemname ILIKE %s OR d.productname ILIKE %s)")
        params.extend((f"%{text('item_search')}%",) * 3)
    if text("materialname"):
        where.append("d.materialname ILIKE %s")
        params.append(f"%{text('materialname')}%")
    if text("warehouse_search"):
        where.append("(d.warehousecode ILIKE %s OR d.warehousecodename ILIKE %s)")
        params.extend((f"%{text('warehouse_search')}%",) * 2)
    for column in ("thickness", "width", "length"):
        if filters.get(column) is not None:
            where.append(f"d.{column} = %s")
            params.append(filters[column])
    return where, params


def share(total, remaining_basis, basis, places: Decimal = CENT) -> Decimal:
    """total(남은 금액)에서 basis 만큼의 몫. 남은 기준량을 다 쓰면 남은 금액 전부."""
    total, remaining_basis, basis = dec(total), dec(remaining_basis), dec(basis)
    if remaining_basis <= 0 or basis >= remaining_basis:
        return total
    return min(total, (total * basis / remaining_basis).quantize(places, rounding=ROUND_HALF_UP))


def price_basis(unit_code: str, unit_name: str = "") -> str:
    """단가기준이 수량 · 길이면 'QTY' (길이 기준은 한 줄 길이가 같으므로 수량 비율), 톤 · 중량이면 'WEIGHT'.
    매입 · 매출 금액 계산(_calculate_unit_amount)과 같은 판별 순서."""
    token = f"{unit_code or ''} {unit_name or ''}".strip().upper()
    if "수량" in token or "QTY" in token or token in {"EA", "PCS", "COUNT"} or "COUNT" in token:
        return "QTY"
    if "길이" in token or "LENGTH" in token or token in {"M", "METER"}:
        return "QTY"
    return "WEIGHT"


def ensure_whole_or_part(label: str, qty, weight, left_qty, left_weight) -> None:
    """반품 뒤 수량만 남거나 중량만 남으면 다시 팔거나 반품할 수 없는 자투리가 된다 → 둘 다 남기거나 둘 다 비워야 한다."""
    left_qty, left_weight = dec(left_qty) - dec(qty), dec(left_weight) - dec(weight)
    if left_qty == 0 and left_weight > 0:
        raise ValueError(f"{label}: 수량을 모두 반품하면 중량 {left_weight:,}kg이 남습니다. 중량도 남은 양 전부로 맞춰 주세요.")
    if left_weight == 0 and left_qty > 0:
        raise ValueError(f"{label}: 중량을 모두 반품하면 수량 {left_qty:,}이(가) 남습니다. 수량도 남은 양 전부로 맞춰 주세요.")


def weight_share(qty, left_qty, left_weight) -> Decimal:
    """반품 수량에 해당하는 중량 한도 = 남은 중량 × (반품 수량 ÷ 남은 수량), 소수 3자리. 수량을 전부 반품하면 남은 중량 전부."""
    qty, left_qty, left_weight = dec(qty), dec(left_qty), dec(left_weight)
    if left_qty <= 0 or qty >= left_qty:
        return left_weight
    return (left_weight * qty / left_qty).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def ensure_weight_within_share(label: str, qty, weight, left_qty, left_weight) -> None:
    """반품 중량은 반품 수량 몫의 중량을 넘을 수 없다 (적게는 넣을 수 있다).
    예) 50개 · 175kg 에서 25개 반품 → 중량은 87.5kg 까지. 남은 25개가 몫보다 가벼운 자투리가 되지 않게."""
    cap = weight_share(qty, left_qty, left_weight)
    if dec(weight) > cap:
        raise ValueError(f"{label}: 반품 수량 {dec(qty):,}에 해당하는 중량은 {cap:,}kg 까지입니다. 중량을 그 이하로 넣어 주세요.")


def next_receiptno(cursor, companyid: str, table: str, letters: str) -> str:
    """RI(매입반품) / RO(매출반품) + 오늘(KST) + 5자리. (PR 은 가공 · RP 는 수금지급 번호라 피한다) 같은 날 번호는 회사별 잠금 후 MAX + 1 (매입 · 매출 번호와 같은 방식)."""
    today = datetime.now(ZoneInfo("Asia/Seoul")).date()
    prefix = f"{letters}{today:%Y%m%d}"
    cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{table}-sequence:{companyid}:{prefix}",))
    start = len(prefix) + 1
    cursor.execute(
        f"""SELECT COALESCE(MAX(substring(receiptno FROM %s)::bigint), 0) FROM {table}
            WHERE companyid = %s AND receiptno LIKE %s AND substring(receiptno FROM %s) ~ '^[0-9]{{1,18}}$'""",
        (start, companyid, prefix + "%", start),
    )
    return f"{prefix}{cursor.fetchone()[0] + 1:05d}"


def lock_lots(cursor, companyid: str, keys) -> dict:
    """로트를 정렬 순서로 잠그고 {키: 로트} (재고 저장과 같은 잠금 순서 → 교착 없음)."""
    keys = sorted(set(keys))
    if not keys:
        return {}
    cursor.execute(
        """SELECT sourcetype, sourceno, sourceline, stockkind, receiptdate, qty, originalqty, weight, originalweight,
                  costamt, expamt, feeamt, warehousecode, warehousecodename, itemcode, itemname, qtyunit, unit
           FROM CurrentStock01t
           WHERE companyid = %s
             AND (sourcetype, sourceno, sourceline) IN (SELECT * FROM unnest(%s::varchar[], %s::varchar[], %s::integer[]))
           ORDER BY sourcetype, sourceno, sourceline
           FOR UPDATE""",
        (companyid, [k[0] for k in keys], [k[1] for k in keys], [k[2] for k in keys]),
    )
    columns = [column[0] for column in cursor.description]
    lots = {}
    for row in cursor.fetchall():
        record = dict(zip(columns, row))
        lots[(record["sourcetype"], record["sourceno"], int(record["sourceline"]))] = record
    return lots


def apply_lots(cursor, companyid: str, keys: list, movements: list[dict], restore: bool, actor: str | None) -> None:
    """로트에서 빼거나(restore=False) 되돌린다(True). 원가 · 기타비용 · 가공금액은 movements 에 적힌 값 그대로.
    빼기는 남은 양 이상이어야, 되돌리기는 최초 양 이하여야 한다 (현재고 저장과 같은 한 문장 검사)."""
    current_stock_module._apply_source_stock_changes(cursor, companyid, keys, movements, reverse=restore, actor=actor)


def insert_ledger(cursor, companyid: str, companyname: str, iniodate, iniotype: str, iniokind: str, receiptno: str,
                  customcode: str, customname: str, manager: str | None, lines: list[dict], actor: str | None) -> None:
    """반품 수불 행. lines = 반품 줄 (칸 이름은 반품 테이블과 같음) + lot(로트) + costamt/expamt/feeamt."""
    qty_names = current_stock_module._load_master_names(cursor, companyid, "QTY", [line.get("qtyunit") for line in lines])
    unit_names = current_stock_module._load_master_names(cursor, companyid, "PRICE_UNIT", [line.get("unit") for line in lines])
    rows = []
    for line in lines:
        lot = line["lot"]
        qtyunit = str(line.get("qtyunit") or "").strip()
        unit = str(line.get("unit") or "").strip()
        rows.append((
            companyid, companyname, iniodate, iniotype, receiptno, int(line["lineno"]), customcode, customname or None,
            line["itemcode"], line["itemname"], (line.get("productname") or "").strip() or None,
            line.get("materialcode") or "", line.get("materialname") or "",
            (line.get("surfacecode") or "").strip() or None, (line.get("surfacename") or "").strip() or None,
            line.get("myrtle"), manager or None,
            line.get("thickness") or 0, line.get("width") or 0, line.get("length") or 0, line["qty"], qty_names.get(qtyunit, qtyunit),
            line["weight"], lot["warehousecode"], lot["warehousecodename"], unit_names.get(unit, unit) or None,
            line.get("unitprice"), line["supplyamt"], line["vat"], line["unitamt"],
            actor or None, None, iniokind, line["costamt"], line["expamt"], line["feeamt"],
        ))
    execute_values(
        cursor,
        """INSERT INTO Iniop01t
               (companyid, companyname, iniodate, iniotype, receiptno, lineno, customcode, customname,
                itemcode, itemname, productname, materialcode, materialname, surfacecode, surfacename,
                myrtle, manager, thickness, width, length, qty, qtyunit, weight,
                warehousecode, warehousecodename, unit, unitprice, supplyamt, vat, unitamt,
                created_by, updated_by, iniokind, costamt, expamt, feeamt)
           VALUES %s""",
        rows,
        page_size=1000,
    )


def ledger_rows(cursor, companyid: str, iniotype: str, iniokind: str, receiptno: str) -> list[dict]:
    """반품 수불 행 (삭제 때 로트에 되돌릴 양 · 원가)."""
    cursor.execute(
        """SELECT lineno, qty, weight, costamt, expamt, feeamt FROM Iniop01t
           WHERE companyid = %s AND iniotype = %s AND iniokind = %s AND receiptno = %s
           ORDER BY lineno FOR UPDATE""",
        (companyid, iniotype, iniokind, receiptno),
    )
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def delete_ledger(cursor, companyid: str, iniotype: str, iniokind: str, receiptno: str, expected: int) -> None:
    cursor.execute(
        "DELETE FROM Iniop01t WHERE companyid = %s AND iniotype = %s AND iniokind = %s AND receiptno = %s",
        (companyid, iniotype, iniokind, receiptno),
    )
    if cursor.rowcount != expected:
        raise ValueError("반품 수불 내역이 반품 줄과 맞지 않아 삭제하지 못했습니다. 관리자에게 문의해 주세요.")
