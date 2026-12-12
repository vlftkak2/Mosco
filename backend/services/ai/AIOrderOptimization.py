"""가공 최적화 (메뉴: AI_OPTIMIZATION).

흐름: 주문서 관리에서 보낸 품목(aiorder02t.optimize_status = WAITING) → 이 화면에서
  ① 발주·원자재 확인  발주량 − 선가공재고(연결 재고 중 주문 규격과 같은 것) = 필요량
  ② 원자재 후보       연결 원자재 → 같은 품명·두께의 현재고 → 과거 매입 규격(신규) → 직접 입력
  ③ 원자재·가공방식   폭·중량·두께·기본 로스(4mm), 원샷/등분/일부가공 (시트: 원판 규격·매수·절단방향)
  ④ 추천조합          단독 / 혼합(같은 소재의 다른 대기 품목·추가 폭)  → A·B·C안
  창고: 한 계획은 한 창고에서만. 주문 품목의 창고 = 재고매칭으로 연결한 재고의 창고.
        연결 재고가 여러 창고에 걸치면 함께 계산하지 않고, 원자재 후보도 그 창고 현재고만 쓴다.
  → 임시저장(DRAFT) / 계획 확정(CONFIRMED: 품목 PLANNED, 원자재 현재고 예약) / 계획 취소 / 주문서 관리로 돌려보내기

코일 = 주문 길이 없음(폭으로 슬리팅, kg 기준), 시트 = 길이 있음(원판에서 절단, 매 기준).
계산식은 시안(스틸119 가공최적화 v10 · 이력 연동 · 주문충족 검증)과 같다.
  코일 칼 1개 중량 = 투입중량 × 제품폭 ÷ 원코일폭,  생산 = Σ칼,  로스 = 투입 − 생산,  수율 = 생산 ÷ 투입
  코일 추천 정렬 = 미생산 폭 수 → 주문충족(±0.5%, 칼 중량 200~3,000kg) → (부족·초과량 + 로스) → 수율
  코일 '나머지'·'전량' 주문 = 목표 중량 없이 남는 만큼 생산 (잔여 생산)
  시트 = 시안(시트가공 v5) 2단 기요틴 열 배치 (sheet_engine.py): 투입 = 원판 단중 × 매수, 생산 = Σ제품 단중 × 생산수량,
        로스 = 투입 − 생산, 수율 = 생산 ÷ 투입. 중량 = 폭 × 길이 × 두께 × 7.85e-6
"""
from __future__ import annotations

from services.control import reservation as reservation_module
import json
import re
import threading
from contextlib import contextmanager
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from math import ceil, floor
from zoneinfo import ZoneInfo

from psycopg2.extras import RealDictCursor

import db as _shared_db
from services.ai.numbering import next_number
from services.ai.stock_links import (allocate_coil_run, kg_step, link_label, linked_orders_sql, other_order_links_sql,
                                     plan_outstanding_sql, stock_shares)
from services.ai import sheet_engine as SE
from services.ai import sheet_alloc as SA
from validation_messages import josa

TRIM_LOSS_DEFAULT = 4.0            # 기본 로스(mm) - 회사 기본값
STEEL_DENSITY = 7.85e-6            # kg / mm³
MAX_MIX_WIDTHS = 6                 # 혼합에 쓰는 서로 다른 폭 수
MAX_CUTS = 60                      # 코일 1개에서 낼 수 있는 칼 수 상한
MAX_SHEETS = 500
MAX_COMBOS = 3000                  # 혼합 조합 탐색 상한 (칼 수 많은 조합부터)
MAX_COMBO_NODES = 300_000          # 혼합 조합 탐색 방문 노드 상한 (안전장치)
MAX_EXTRA_SIZES = 6                # 가공 후보 폭(코일) · 길이(시트) 입력 개수 상한
MIN_EXTRA_WIDTH = 10.0             # 가공 후보 폭 최소값(mm) - 이보다 작은 값은 무시
MIN_EXTRA_LENGTH = 50.0            # 가공 후보 길이 최소값(mm) - 이보다 작은 값은 무시
COIL_RULES = {"tol_pct": 0.5}   # 주문중량 허용오차(%). 소코일 무게 범위 검사(200~3,000kg)는 사용하지 않음
REMAINDER_WORDS = ("나머지", "전량", "잔량", "잔여", "전부")
PLAN_STATUSES = ("DRAFT", "CONFIRMED", "DONE", "CANCELLED")


@contextmanager
def _connection():
    conn = _shared_db.open_connection()
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------- 공통 숫자 처리
_NUMBER_RE = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?|[-+]?\.\d+")


def to_number(value) -> float | None:
    """숫자 또는 글자('1,000매', '약 1000 kg')에서 첫 숫자를 읽는다. 없으면 None."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float, Decimal)):
        return float(value)
    match = _NUMBER_RE.search(str(value))
    if not match:
        return None
    try:
        return float(match.group(0).replace(",", ""))
    except ValueError:
        return None


def _f(value) -> float:
    return float(value) if value is not None else 0.0


def _round(value, digits=3):
    return round(float(value), digits) if value is not None else None


def _kg_text(value) -> str:
    """안내 문구용 kg: 천 단위 쉼표 · 소수 셋째 자리까지 (끝 0 생략)."""
    text = f"{float(value or 0):,.3f}".rstrip("0").rstrip(".")
    return text or "0"


def _dsum(values) -> float:
    """kg 합계: Decimal 로 더해 소수 셋째 자리까지 (float 끝수 없음)."""
    return float(sum((Decimal(str(v or 0)) for v in values), Decimal(0)).quantize(Decimal("0.001")))


def material_of(length) -> str:
    return "SHEET" if (to_number(length) or 0) > 0 else "COIL"


# ---------------------------------------------------------------- 대기 품목
def _is_remainder(text: str) -> bool:
    text = str(text or "").strip()
    return bool(text) and (text in ("-", "–", "—") or any(word in text for word in REMAINDER_WORDS))


def _line_row(row: dict) -> dict:
    """주문 품목 한 줄 → 계산에 쓰는 값 + 확인 필요 항목."""
    qty = to_number(row["quantity"]) if row["quantity"] is not None else to_number(row["quantity_raw"])
    weight = to_number(row["weight_kg"]) if row["weight_kg"] is not None else to_number(row["weight_raw"])
    material = material_of(row["length"])
    converted = []
    unit = str(row["quantity_unit"] or "").strip().upper()
    # 코일 수량 칸이 KG·TON 이면 그 값이 주문 중량
    if material == "COIL" and weight is None and qty is not None and unit in ("KG", "TON", "T", "톤"):
        weight = qty * (1000 if unit != "KG" else 1)
        converted.append(f"수량 {qty:g}{unit} → 중량 {weight:g}kg")
    raw_text = " ".join(str(v) for v in (row["quantity_raw"], row["weight_raw"]) if v)
    remainder = material == "COIL" and weight is None and _is_remainder(raw_text)
    missing = []
    if not str(row["itemname"] or "").strip():
        missing.append("품명")
    if not (to_number(row["thickness"]) or 0) > 0:
        missing.append("두께")
    if not (to_number(row["width"]) or 0) > 0:
        missing.append("폭")
    if material == "COIL" and not (weight or 0) > 0 and not remainder:
        missing.append("중량")
    if material == "SHEET" and not (qty or 0) > 0:
        missing.append("수량")
    if row["quantity"] is None and row["quantity_raw"] and qty is not None:
        converted.append(f"수량 '{row['quantity_raw']}' → {qty:g}")
    if row["weight_kg"] is None and row["weight_raw"] and weight is not None:
        converted.append(f"중량 '{row['weight_raw']}' → {weight:g}")
    return {
        "orderid": row["orderid"], "lineno": row["lineno"], "key": f"{row['orderid']}|{row['lineno']}",
        "buyer": row.get("buyer"), "orderdate": row.get("orderdate"), "duedate": row.get("duedate"),
        "itemname": row["itemname"], "steelgrade": row["steelgrade"], "surface": row["surface"],
        "thickness": _round(row["thickness"]), "width": _round(row["width"]), "length": _round(row["length"]),
        "quantity": qty, "quantity_unit": row["quantity_unit"], "weight": weight,
        "quantity_raw": row["quantity_raw"], "weight_raw": row["weight_raw"],
        "material": material, "missing": missing, "converted": converted, "remainder": remainder,
        "remainder_text": raw_text if remainder else None,
        "optimize_status": row["optimize_status"], "notes": row["notes"],
    }


QUEUE_DONE_LIMIT = 500    # 대기 목록 '전체' 에 함께 보여 줄 가공완료(DONE) 품목 수 (최근 수정 순)
QUEUE_MAX_ROWS = 2000     # 대기 목록 한 번 조회 상한 (안전장치)


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _load_lines(cur, companyid: str, keys=None, status=None, buyer: str = "", itemname: str = "",
                done_limit: int | None = None, max_rows: int | None = None) -> list[dict]:
    where = ["d.companyid = %s"]
    params: list = [companyid]
    if status:
        where.append("d.optimize_status = ANY(%s)")
        params.append(list(status))
    if buyer:
        where.append("h.buyer ILIKE %s ESCAPE '\\'")
        params.append(_like(buyer))
    if itemname:
        where.append("d.itemname ILIKE %s ESCAPE '\\'")
        params.append(_like(itemname))
    if done_limit is not None:
        # 가공완료는 계속 쌓이므로 최근 것만 (같은 조건 안에서)
        where.append(f"""(d.optimize_status <> 'DONE' OR (d.orderid, d.lineno) IN (
                            SELECT d.orderid, d.lineno FROM aiorder02t d
                            JOIN aiorder01t h ON h.companyid = d.companyid AND h.orderid = d.orderid
                            WHERE {' AND '.join(where)} AND d.optimize_status = 'DONE'
                            ORDER BY d.updated_at DESC NULLS LAST, d.orderid DESC, d.lineno DESC LIMIT %s))""")
        params.extend([*params, int(done_limit)])
    if keys is not None:
        if not keys:
            return []
        where.append("(d.orderid, d.lineno) IN (SELECT * FROM unnest(%s::varchar[], %s::integer[]))")
        params.extend([[k[0] for k in keys], [int(k[1]) for k in keys]])
    cur.execute(f"""
        SELECT d.orderid, d.lineno, d.itemname, d.steelgrade, d.surface, d.thickness, d.width, d.length,
               d.quantity, d.quantity_unit, d.weight_kg, d.quantity_raw, d.weight_raw, d.notes, d.optimize_status,
               h.buyer, h.orderdate, h.duedate
        FROM aiorder02t d
        JOIN aiorder01t h ON h.companyid = d.companyid AND h.orderid = d.orderid
        WHERE {' AND '.join(where)}
        ORDER BY h.duedate NULLS LAST, d.orderid, COALESCE(d.sortno, d.lineno), d.lineno
        {"LIMIT %s" if max_rows else ""}
    """, [*params, max_rows] if max_rows else params)
    return [_line_row(row) for row in cur.fetchall()]


def _linked_stock(cur, companyid: str, lines: list[dict]) -> dict:
    """주문 품목별 연결 재고 (주문서 관리 재고매칭)."""
    if not lines:
        return {}
    cur.execute("""
        SELECT l.orderid, l.lineno, l.stocksourcetype, l.stocksourceno, l.stocksourceline,
               s.itemname, s.thickness, s.width, s.length, s.qty, s.weight, s.warehousecode, s.warehousecodename
        FROM aiorder03t l
        JOIN currentstock01t s ON s.companyid = l.companyid AND s.sourcetype = l.stocksourcetype
                              AND s.sourceno = l.stocksourceno AND s.sourceline = l.stocksourceline
        WHERE l.companyid = %s
          AND (l.orderid, l.lineno) IN (SELECT * FROM unnest(%s::varchar[], %s::integer[]))
          AND (s.qty > 0 OR s.weight > 0)
        ORDER BY l.orderid, l.lineno, l.matchlineno
    """, (companyid, [x["orderid"] for x in lines], [x["lineno"] for x in lines]))
    rows = cur.fetchall()
    shares = stock_shares(cur, companyid, {(r["stocksourcetype"], r["stocksourceno"], int(r["stocksourceline"])) for r in rows})
    result: dict = {}
    for row in rows:
        share = shares.get((row["stocksourcetype"], row["stocksourceno"], int(row["stocksourceline"])))
        mine = (share or {}).get("lines", {}).get((row["orderid"], int(row["lineno"])))
        if share and share["count"] > 1 and mine:   # 여러 품목이 함께 쓰는 재고 → 이 품목 몫만
            row = {**row, "weight": mine["weight"], "qty": mine["qty"]}
        result.setdefault(f"{row['orderid']}|{row['lineno']}", []).append({
            "share_count": (share or {}).get("count", 1),
            "sourcetype": row["stocksourcetype"], "sourceno": row["stocksourceno"], "sourceline": row["stocksourceline"],
            "itemname": row["itemname"], "thickness": _round(row["thickness"]), "width": _round(row["width"]),
            "length": _round(row["length"]), "qty": _f(row["qty"]), "weight": _f(row["weight"]),
            "warehousecode": row["warehousecode"], "warehouse": row["warehousecodename"],
        })
    return result


def _same_size(a, b) -> bool:
    a, b = to_number(a) or 0, to_number(b) or 0
    return abs(a - b) < 1e-6


def _split_stock(line: dict, stocks: list[dict]) -> tuple[list[dict], list[dict]]:
    """연결 재고 → (선가공재고 = 주문과 같은 폭·길이, 원자재 = 그 밖)."""
    ready, raw = [], []
    for stock in stocks:
        same = _same_size(stock["width"], line["width"]) and _same_size(stock["length"], line["length"])
        (ready if same else raw).append(stock)
    return ready, raw


def _with_need(line: dict, stocks: list[dict]) -> dict:
    ready, raw = _split_stock(line, stocks)
    if line["material"] == "COIL":
        order_amount = line["weight"] or 0     # '나머지' 주문은 0 (목표 없이 잔여 생산)
        ready_amount = sum(s["weight"] for s in ready)
    else:
        order_amount = line["quantity"] or 0
        ready_amount = sum(s["qty"] for s in ready)
    warehouses = sorted({(s["warehousecode"], s["warehouse"]) for s in stocks if s.get("warehousecode")})
    return {**line, "ready": ready, "raw_links": raw, "order_amount": order_amount,
            "warehouses": [{"code": code, "name": name} for code, name in warehouses],
            "ready_amount": ready_amount, "need_amount": max(0.0, order_amount - ready_amount)}


def list_queue(companyid: str, status: str = "WAITING", buyer: str = "", itemname: str = "") -> dict:
    # ALL 에 가공완료(DONE)도 넣는다: 가공완료 계획을 열었을 때 최적화 대상 표가 비지 않게
    statuses = {"WAITING": ["WAITING"], "PLANNED": ["PLANNED"], "ALL": ["WAITING", "PLANNED", "DONE"]}.get(status, ["WAITING"])
    with _connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        # 검색어는 SQL 에서 거른다 (대소문자 무시 부분 일치). 가공완료는 최근 QUEUE_DONE_LIMIT 건만
        lines = _load_lines(cur, companyid, status=statuses, buyer=(buyer or "").strip(), itemname=(itemname or "").strip(),
                            done_limit=QUEUE_DONE_LIMIT if "DONE" in statuses else None, max_rows=QUEUE_MAX_ROWS)
        links = _linked_stock(cur, companyid, lines)
        plans = _plans_by_line(cur, companyid, lines)
    items = []
    for line in lines:
        row = _with_need(line, links.get(line["key"], []))
        row["plans"] = plans.get(line["key"], [])
        items.append(row)
    return {"items": items, "trim_loss_default": TRIM_LOSS_DEFAULT}


def _plans_by_line(cur, companyid: str, lines: list[dict]) -> dict:
    if not lines:
        return {}
    cur.execute("""
        SELECT p2.orderid, p2.orderlineno, p1.planno, p1.status
        FROM aiplan02t p2 JOIN aiplan01t p1 ON p1.companyid = p2.companyid AND p1.planno = p2.planno
        WHERE p2.companyid = %s AND p1.status IN ('DRAFT', 'CONFIRMED', 'DONE')
          AND (p2.orderid, p2.orderlineno) IN (SELECT * FROM unnest(%s::varchar[], %s::integer[]))
        ORDER BY p1.planno
    """, (companyid, [x["orderid"] for x in lines], [x["lineno"] for x in lines]))
    result: dict = {}
    for row in cur.fetchall():
        result.setdefault(f"{row['orderid']}|{row['orderlineno']}", []).append({"planno": row["planno"], "status": row["status"]})
    return result


def update_line(companyid: str, orderid: str, lineno: int, values: dict, actor=None) -> bool:
    """최적화 대기 품목의 값 보완 (두께·폭·길이·수량·중량). 숫자 칸만 바꾸고 AI 원문은 그대로 둔다
    (계산은 숫자 칸이 있으면 숫자 칸만 본다 · 원문은 AI가 읽은 값 기록, 12/12)."""
    fields = {k: values[k] for k in ("thickness", "width", "length", "quantity", "weight_kg") if k in values}
    with _connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT optimize_status FROM aiorder02t WHERE companyid=%s AND orderid=%s AND lineno=%s FOR UPDATE",
                    (companyid, orderid, lineno))
        row = cur.fetchone()
        if not row:
            return False
        if row[0] != "WAITING":
            raise ValueError("최적화 대기 상태인 품목만 수정할 수 있습니다.")
        sets, params = [], []
        for key, value in fields.items():
            sets.append(f"{key} = %s")
            params.append(value)
        if sets:
            cur.execute(f"""UPDATE aiorder02t SET {', '.join(sets)}, updated_at = CURRENT_TIMESTAMP,
                            updated_by = COALESCE(%s, updated_by)
                            WHERE companyid = %s AND orderid = %s AND lineno = %s""",
                        (*params, actor or None, companyid, orderid, lineno))
        conn.commit()
    return True


def return_lines(companyid: str, keys: list, actor=None) -> dict:
    """주문서 관리로 돌려보내기: 최적화 대기 → 미전송. 진행 중인 계획에 들어 있으면 거절."""
    keys = sorted({(str(o), int(n)) for o, n in keys})
    if not keys:
        raise ValueError("돌려보낼 품목을 선택해 주세요.")
    with _connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        # 계획 저장과 같은 회사 잠금 → 돌려보내는 사이에 같은 품목이 계획에 들어가는 경합을 막는다 (잠금 순서: 회사 → 행)
        cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"ai-plan:{companyid}",))
        lines = _load_lines(cur, companyid, keys=keys)
        if len(lines) != len(keys):
            raise ValueError("선택한 품목을 찾을 수 없습니다. 다시 조회해 주세요.")
        planned = _plans_by_line(cur, companyid, lines)
        blocked = [f"{x['orderid']}-{x['lineno']}" for x in lines if x["optimize_status"] != "WAITING" or planned.get(x["key"])]
        if blocked:
            raise ValueError("계획(임시저장·확정)에 들어 있거나 최적화 대기가 아닌 품목은 돌려보낼 수 없습니다: " + ", ".join(blocked[:5]))
        cur.execute("""UPDATE aiorder02t SET optimize_status = 'NONE', updated_at = CURRENT_TIMESTAMP,
                       updated_by = COALESCE(%s, updated_by)
                       WHERE companyid = %s AND (orderid, lineno) IN (SELECT * FROM unnest(%s::varchar[], %s::integer[]))""",
                    (actor or None, companyid, [k[0] for k in keys], [k[1] for k in keys]))
        conn.commit()
    return {"returned": len(keys)}


# ---------------------------------------------------------------- 원자재 후보
def _reserved_sql(alias: str) -> str:
    """다른 주문에 연결됐거나 확정 계획에 잡힌 현재고 (선택 품목 제외)."""
    return f"""(EXISTS (SELECT 1 FROM aiorder03t lk JOIN aiorder02t ln
                          ON ln.companyid = lk.companyid AND ln.orderid = lk.orderid AND ln.lineno = lk.lineno
                        WHERE lk.companyid = {alias}.companyid AND lk.stocksourcetype = {alias}.sourcetype
                          AND lk.stocksourceno = {alias}.sourceno AND lk.stocksourceline = {alias}.sourceline
                          AND ln.optimize_status <> 'DONE'
                          AND (lk.orderid, lk.lineno) NOT IN (SELECT * FROM unnest(%(korders)s::varchar[], %(klines)s::integer[])))
             OR EXISTS (SELECT 1 FROM aiplan01t pl
                        WHERE pl.companyid = {alias}.companyid AND pl.status = 'CONFIRMED' AND pl.rawkind = 'STOCK'
                          AND pl.materialtype = 'SHEET' AND pl.planno <> %(planno)s
                          AND pl.stocksourcetype = {alias}.sourcetype AND pl.stocksourceno = {alias}.sourceno
                          AND pl.stocksourceline = {alias}.sourceline)
             -- 시트 계획이 여러 로트를 쓰면 pattern.lots 의 로트도 모두 잡힌 재고
             OR EXISTS (SELECT 1 FROM aiplan01t pl
                          CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(pl.pattern->'lots') = 'array' THEN pl.pattern->'lots' ELSE '[]'::jsonb END) lot
                        WHERE pl.companyid = {alias}.companyid AND pl.status = 'CONFIRMED' AND pl.rawkind = 'STOCK'
                          AND pl.materialtype = 'SHEET' AND pl.planno <> %(planno)s
                          AND lot->>'sourcetype' = {alias}.sourcetype AND lot->>'sourceno' = {alias}.sourceno
                          AND (lot->>'sourceline')::integer = {alias}.sourceline)
             -- 코일 계획은 가공중량만 잡는다 → 남는 중량이 없을 때만 숨긴다
             OR {alias}.weight - {plan_outstanding_sql(alias, "%(planno)s")} <= 0.001)"""


# 품명 일치 비교용 키: 형태 단어(SHEET·COIL·PLATE·시트·코일·판재)를 빼고 공백 정리 · 대문자
# 'GI SHEET' = 'GI COIL' = 'GI' 이지만 'EGI COIL' 은 다른 품명 (포함 검색 X)
_FORM_WORDS = r"\b(SHEET|COIL|PLATE)\b|시트|코일|판재"
_NAME_KEY_SQL = r"""UPPER(BTRIM(regexp_replace(regexp_replace(s.itemname, '\m(SHEET|COIL|PLATE)\M|시트|코일|판재', ' ', 'gi'), '\s+', ' ', 'g')))"""


def _name_key(name) -> str:
    return " ".join(re.sub(_FORM_WORDS, " ", str(name or ""), flags=re.I).split()).upper()


def _stock_candidates(cur, companyid, lines, material, min_width, min_length, linked_keys, planno="", warehouse=None, exact_name=False):
    base = lines[0]
    # exact_name: 시트 탭 → 발주 품명과 같은 품명만 (코일 탭은 기존 포함 검색 그대로)
    name_sql = f"{_NAME_KEY_SQL} = %(name_key)s" if exact_name else "s.itemname ILIKE %(name)s"
    params = {"companyid": companyid, "thick": base["thickness"], "name": f"%{str(base['itemname'] or '').strip()}%",
              "name_key": _name_key(base["itemname"]),
              "minw": min_width, "minl": min_length or 0, "planno": planno or "", "wh": warehouse,
              "korders": [x["orderid"] for x in lines], "klines": [x["lineno"] for x in lines],
              "lt": [k[0] for k in linked_keys], "ln": [k[1] for k in linked_keys], "ll": [int(k[2]) for k in linked_keys]}
    length_sql = "COALESCE(s.length, 0) = 0" if material == "COIL" else "COALESCE(s.length, 0) >= %(minl)s"
    cur.execute(f"""
        SELECT s.sourcetype, s.sourceno, s.sourceline, s.itemname, s.materialname, s.surfacename,
               s.thickness, s.width, s.length, s.qty, s.weight, s.warehousecode, s.warehousecodename, s.receiptdate,
               {_reserved_sql('s')} AS reserved,
               {plan_outstanding_sql('s', "%(planno)s")} AS plan_reserved
        FROM currentstock01t s
        WHERE s.companyid = %(companyid)s AND s.qty > 0 AND s.weight > 0
          AND {reservation_module.not_reserved_sql("s")}
          AND s.thickness = %(thick)s AND {name_sql}
          AND (s.width >= %(minw)s
               -- 주문서 관리에서 연결한 원자재는 폭이 모자라도 보여 준다 (② 표에 '배치 불가'로)
               OR (s.sourcetype, s.sourceno, s.sourceline) IN (SELECT * FROM unnest(%(lt)s::varchar[], %(ln)s::varchar[], %(ll)s::integer[])))
          AND {length_sql}
          AND (%(wh)s::varchar IS NULL OR s.warehousecode = %(wh)s)
        ORDER BY s.width, s.receiptdate LIMIT 60
    """, params)
    rows = []
    fetched = cur.fetchall()
    shares = stock_shares(cur, companyid, {(r["sourcetype"], r["sourceno"], int(r["sourceline"])) for r in fetched
                                            if (r["sourcetype"], r["sourceno"], int(r["sourceline"])) in linked_keys})
    selected = {(x["orderid"], x["lineno"]) for x in lines}
    for row in fetched:
        key = (row["sourcetype"], row["sourceno"], int(row["sourceline"]))
        if row["reserved"] and key not in linked_keys:
            continue
        share = shares.get(key)
        if share and share["count"] > 1:   # 다른 주문 품목과 함께 쓰는 재고 → 담은 품목 몫만 쓸 수 있음
            mine = [v for k, v in share["lines"].items() if k in selected]
            row = {**row, "weight": sum(v["weight"] for v in mine), "qty": sum(v["qty"] for v in mine)}
        elif material == "COIL" and float(row["plan_reserved"] or 0) > 0:
            # 다른 확정 계획이 가공중량만큼 잡아 둔 코일 → 남은 중량만 쓸 수 있음 (일부가공 · 등분 잔량)
            row = {**row, "weight": max(0.0, float(row["weight"]) - float(row["plan_reserved"]))}
        rows.append({"kind": "STOCK", "linked": key in linked_keys, "sourcetype": row["sourcetype"], "sourceno": row["sourceno"],
                     "sourceline": row["sourceline"], "itemname": row["itemname"], "steelgrade": row["materialname"],
                     "surface": row["surfacename"], "thickness": _round(row["thickness"]), "width": _round(row["width"]),
                     "length": _round(row["length"]), "qty": _f(row["qty"]), "weight": _f(row["weight"]),
                     "warehousecode": row["warehousecode"], "warehouse": row["warehousecodename"], "receiptdate": row["receiptdate"]})
    return rows


def _purchase_sizes(cur, companyid, base, material, min_width, min_length):
    """과거 매입(입고) 규격: 같은 품명·두께, 자주·최근 산 순."""
    length_sql = "COALESCE(d.length, 0) = 0" if material == "COIL" else "COALESCE(d.length, 0) >= %(minl)s"
    cur.execute(f"""
        SELECT d.width, COALESCE(d.length, 0) AS length, COUNT(*) AS cnt, MAX(h.receptdate) AS lastdate,
               AVG(NULLIF(d.weight, 0) / NULLIF(d.qty, 0)) AS unitweight
        FROM inbound02t d JOIN inbound01t h ON h.companyid = d.companyid AND h.receiptno = d.receiptno
        WHERE d.companyid = %(companyid)s AND d.thickness = %(thick)s AND d.itemname ILIKE %(name)s
          AND d.width >= %(minw)s AND {length_sql}
        GROUP BY d.width, COALESCE(d.length, 0)
        ORDER BY COUNT(*) DESC, MAX(h.receptdate) DESC LIMIT 8
    """, {"companyid": companyid, "thick": base["thickness"], "name": f"%{str(base['itemname'] or '').strip()}%",
          "minw": min_width, "minl": min_length or 0})
    return [{"width": _round(r["width"]), "length": _round(r["length"]) or None, "count": r["cnt"],
             "lastdate": r["lastdate"], "unitweight": _f(r["unitweight"]) or None} for r in cur.fetchall()]


# ---------------------------------------------------------------- 코일 계산 (시안 v10 coilEval / coilPlans)
def _w(value) -> float:
    """폭·길이 비교용 키 (소수 셋째 자리)."""
    return round(float(value), 3)


def _new_label(source) -> str:
    """신규 후보의 구분 표시 (계산에는 쓰지 않음): 직접 입력 / 신규 (매입이력) / 신규 (가공이력)."""
    text = str(source or "")
    return "직접 입력" if text == "직접 입력" else "신규 (가공이력)" if text.startswith("가공이력") else "신규 (매입이력)"


def _new_candidates(settings: dict, material: str) -> list[dict]:
    """직접 입력 · 매입이력에서 고른 신규 원자재 후보. 예전 형식(newwidths / newsizes)도 읽는다."""
    rows = []
    for item in settings.get("newcandidates") or []:
        if not isinstance(item, dict):
            continue
        width, length = to_number(item.get("width")), to_number(item.get("length"))
        if not (width or 0) > 0 or (material == "SHEET" and not (length or 0) > 0):
            continue
        rows.append({"width": _w(width), "length": _w(length) if material == "SHEET" else None,
                     "weight": to_number(item.get("weight")) if material == "COIL" else None,
                     "source": str(item.get("source") or "직접 입력")[:60]})
    if material == "COIL":
        rows += [{"width": _w(v), "length": None, "weight": None, "source": "직접 입력"}
                 for v in (to_number(x) for x in settings.get("newwidths") or []) if (v or 0) > 0]
    else:
        for item in settings.get("newsizes") or []:
            width, length = to_number((item or {}).get("width")), to_number((item or {}).get("length"))
            if (width or 0) > 0 and (length or 0) > 0:
                rows.append({"width": _w(width), "length": _w(length), "weight": None, "source": "직접 입력"})
    return rows


def _coil_demand(lines: list[dict]) -> list[dict]:
    """폭별 주문 수요. target = 필요중량(kg), None = '나머지'만 있는 폭 (잔여 생산).
    같은 폭에 중량 주문과 '나머지' 주문이 함께 있으면 target = 중량 주문 합계 + remainder=True
    → 중량 주문은 모자라면 '부족'으로 잡고, 넘치는 양은 '나머지' 주문 몫이라 '초과'로 보지 않는다."""
    demand: dict = {}
    for line in lines:
        item = demand.setdefault(_w(line["width"]), {"width": _w(line["width"]), "target": 0.0, "remainder": False, "weighted": False})
        if line.get("remainder"):
            item["remainder"] = True
        else:
            item["weighted"] = True
            item["target"] += line["need_amount"]
    return [{"width": d["width"], "target": d["target"] if d["weighted"] else None, "remainder": d["remainder"]}
            for d in demand.values()]


def _pass_label(mode: str, index: int) -> str:
    return f"{index + 1}차 가공" if mode == "SPLIT" else "일부가공" if mode == "PARTIAL" else "원샷"


def _cut_sig(cuts: dict) -> str:
    return ",".join(f"{w:g}x{n}" for w, n in sorted(cuts.items()) if n)


def _coil_eval(passes: list[dict], raw_width: float, demand: list[dict]) -> dict:
    """추천안 1개를 주문중량·소코일 중량으로 검증한다 (폭 수율만으로 판단하지 않음)."""
    prod, cnt, issues = {}, {}, []
    total_in = total_out = 0.0
    for run in passes:
        kg = run["kg"]
        if not kg > 0:
            continue
        total_in += kg
        for width, n in run["cuts"].items():
            per = kg * width / raw_width
            prod[width] = prod.get(width, 0.0) + per * n
            cnt[width] = cnt.get(width, 0) + n
            total_out += per * n
    items = []
    for d in demand:
        kg, n, target = prod.get(d["width"], 0.0), cnt.get(d["width"], 0), d["target"]
        state, delta = "ok", None
        if not n:
            state = "none"
        elif target is not None:
            tol = max(1.0, target * COIL_RULES["tol_pct"] / 100)
            delta = kg - target
            state = "short" if delta < -tol else "over" if delta > tol and not d.get("remainder") else "ok"
        items.append({"width": d["width"], "target": target, "kg": kg, "n": n, "state": state, "delta": delta,
                      "remainder": bool(d.get("remainder"))})
    demand_widths = {d["width"] for d in demand}
    extras = [{"width": w, "kg": prod[w], "n": cnt[w]} for w in prod if w not in demand_widths]
    bad = sum(1 for it in items if it["state"] == "none")
    miss = sum(-it["delta"] if it["state"] == "short" else it["delta"] if it["state"] == "over"
               else (it["target"] or 0) if it["state"] == "none" else 0 for it in items)
    ok_all = not bad and not issues and all(it["state"] == "ok" for it in items)
    return {"input": total_in, "out": total_out, "loss": total_in - total_out,
            "yield": total_out / total_in if total_in > 0 else 0.0, "items": items, "extras": extras,
            "issues": issues, "bad": bad, "miss": miss, "ok_all": ok_all, "knives": sum(cnt.values())}


_COMBO_CACHE: dict = {}
_COMBO_CACHE_LOCK = threading.Lock()


def _mixed_combos(usable: float, widths: list[float], required: int) -> list[dict]:
    """혼합 칼 조합 전부 (발주 폭은 1칼 이상, 가공 후보 폭은 0칼 이상). 칼 많은 조합부터, MAX_COMBOS 까지.

    결과(순서 포함)는 가지치기 없는 전체 탐색과 같다: 칼 수 합이 MAX_CUTS 를 넘거나 남은 발주 폭을
    1칼씩도 넣을 수 없는 가지는 조합이 하나도 나오지 않으므로 미리 자른다. 안전장치로 방문 노드 수도 제한한다.
    """
    key = (round(usable, 3), tuple(widths), required)
    with _COMBO_CACHE_LOCK:
        cached = _COMBO_CACHE.get(key)
    if cached is not None:
        return cached
    found, counts = [], [0] * len(widths)
    # 위치 i 이후(i 제외)에 반드시 1칼 이상 넣어야 하는 발주 폭의 폭 합 · 개수
    need_width = [sum(widths[j] for j in range(i + 1, len(widths)) if j < required) for i in range(len(widths))]
    need_cuts = [sum(1 for j in range(i + 1, len(widths)) if j < required) for i in range(len(widths))]
    visited = 0

    def walk(i, left, cuts):
        nonlocal visited
        visited += 1
        if len(found) >= MAX_COMBOS or visited > MAX_COMBO_NODES:
            return
        if i == len(widths):
            if cuts <= MAX_CUTS:
                found.append({widths[k]: counts[k] for k in range(len(widths)) if counts[k]})
            return
        low = 1 if i < required else 0
        top = int(floor((left + 1e-7) / widths[i]))
        # 칼 수 상한: 뒤의 발주 폭에 1칼씩 남겨도 MAX_CUTS 이내여야 리프에서 채택될 수 있다 (정수 비교라 정확)
        top = min(top, MAX_CUTS - cuts - need_cuts[i])
        for n in range(top, low - 1, -1):
            rest = left - n * widths[i]
            # 남은 폭에 뒤의 발주 폭을 1칼씩도 못 넣으면 그 아래 조합은 없다 (부동소수 경계는 여유 1e-6 두고 탐색)
            if rest + 1e-7 < need_width[i] - 1e-6:
                continue
            counts[i] = n
            walk(i + 1, rest, cuts + n)
            if len(found) >= MAX_COMBOS or visited > MAX_COMBO_NODES:
                break
        counts[i] = 0

    walk(0, usable, 0)
    with _COMBO_CACHE_LOCK:
        if len(_COMBO_CACHE) > 256:
            _COMBO_CACHE.clear()
        _COMBO_CACHE[key] = found
    return found


def _history_list(settings: dict) -> list[dict]:
    """④ 과거 가공이력 (여러 개). 예전 저장 형식(history_pattern 1개)도 읽는다."""
    items = settings.get("history_patterns")
    if not isinstance(items, list):
        one = settings.get("history_pattern")
        items = [one] if isinstance(one, dict) else []
    return [h for h in items if isinstance(h, dict) and h.get("pattern")]


TOP_CANDIDATES = 5   # ① 원자재 후보 추천은 상위 5개까지만 보여 준다


def _top_candidates(candidates: list[dict], chosen: dict | None) -> list[dict]:
    """상위 5개. 지금 고른 원자재와 사용자가 넣은 신규 후보(직접 입력 · 매입이력 · 가공이력)는
    5위 밖이어도 순위대로 붙여서 표에서 사라지지 않게 한다 (신규 후보는 표의 × 로 뺀다)."""
    top = candidates[:TOP_CANDIDATES]
    keep = [c for c in candidates[TOP_CANDIDATES:] if c is chosen or (c["kind"] == "NEW" and c.get("source"))]
    return top + keep


def _drop_excluded(candidates: list[dict], settings: dict) -> list[dict]:
    """② 사용자가 목록에서 뺀 원자재 후보를 제외하고 순위를 다시 매긴다."""
    excluded = {str(x) for x in settings.get("excluded_raw") or []}
    kept = [c for c in candidates if c["id"] not in excluded]
    for rank, c in enumerate(kept, start=1):
        c["rank"] = rank
    return kept


def _coil_plans(raw_width, trim, combo, mode, weights, demand, extras=(), hist=None, limit=2):
    """후보 조합 생성 → 검증 → 정렬 → 상위 안 (시안 coilPlans)."""
    usable = raw_width - trim
    widths = [d["width"] for d in demand]
    extra_ws = [e for e in dict.fromkeys(_w(x) for x in extras) if e not in widths]

    def make(cuts, **extra):
        return {"cuts": cuts, "passes": [{"cuts": cuts, "kg": kg, "label": _pass_label(mode, j)} for j, kg in enumerate(weights)], **extra}

    pool = []
    if usable > 0:
        if combo == "SINGLE":
            total = sum(weights)
            ns = [min(int(floor((usable + 1e-7) / d["width"])), MAX_CUTS) for d in demand]
            if mode == "SPLIT" and len(demand) >= 2 and len(weights) == len(demand) and all(n >= 1 for n in ns):
                # 단독 + 등분: 발주 폭마다 한 차수씩 (1차 = 첫 폭만, 2차 = 둘째 폭만 …), 주문중량에 맞는 차수 중량을 권장
                fixed = [int(ceil(d["target"] * raw_width / (ns[i] * d["width"]))) if d["target"] is not None else None
                         for i, d in enumerate(demand)]
                fixed_sum, rest, rec = sum(v or 0 for v in fixed), sum(1 for v in fixed if v is None), None
                if rest > 0 and total - fixed_sum >= rest:
                    left, r, rec = total - fixed_sum, rest, []
                    for v in fixed:
                        if v is not None:
                            rec.append(v)
                            continue
                        value = left if r == 1 else floor(left / r)
                        left -= value
                        r -= 1
                        rec.append(value)
                pool.append({"cuts": None, "item_pass": True, "rec": rec, "passes": [
                    {"cuts": {d["width"]: ns[i]}, "kg": weights[i], "label": f"{i + 1}차 가공 · {d['width']:g}mm"}
                    for i, d in enumerate(demand)]})
            else:
                for width, n in zip(widths, ns):
                    if n >= 1:
                        pool.append(make({width: n}))
        else:
            options = (widths + extra_ws)[:MAX_MIX_WIDTHS]
            if len(options) >= 2:
                pool += [make(cuts) for cuts in _mixed_combos(usable, options, min(len(widths), len(options)))]
    # 과거 가공이력: 현재 원자재 폭에 들어가면 같은 기준으로 검증해 후보에 넣는다
    hists = hist if isinstance(hist, list) else ([hist] if hist else [])
    hist_used = set()
    for one in hists:
        cuts = {}
        for width, n in one.get("pattern") or []:
            if (to_number(width) or 0) > 0 and int(to_number(n) or 0) > 0:
                cuts[_w(to_number(width))] = cuts.get(_w(to_number(width)), 0) + int(to_number(n))
        if cuts and sum(w * n for w, n in cuts.items()) <= usable + 1e-7:
            hist_used.add(one.get("source"))
            same = next((p for p in pool if p["cuts"] and _cut_sig(p["cuts"]) == _cut_sig(cuts)), None)
            if same:
                same["source"] = same.get("source") or one.get("source")
            else:
                pool.append(make(cuts, source=one.get("source")))
    for plan in pool:
        plan["ev"] = _coil_eval(plan["passes"], raw_width, demand)

    def rank(plan):
        ev = plan["ev"]
        return (ev["bad"], 0 if ev["ok_all"] else 1, round((0 if ev["ok_all"] else ev["miss"]) + ev["loss"]), -round(ev["yield"] * 1e4))

    pool.sort(key=rank)
    seen, uniq = set(), []
    for plan in pool:
        sig = "|".join(_cut_sig(run["cuts"]) for run in plan["passes"])
        if sig not in seen:
            seen.add(sig)
            uniq.append(plan)
    with_extra = next((p for p in uniq if p["cuts"] and any(w in extra_ws for w in p["cuts"])), None)
    from_hist = [p for p in uniq if p.get("source")]
    limit = min(3, max(limit, 1 + len(from_hist)))   # 가공이력 안은 모두 보이게 (A·B·C 최대 3개)
    picked = []
    for plan in [uniq[0] if uniq else None, with_extra, *from_hist, *uniq[1:]]:
        if plan is not None and all(plan is not p for p in picked):
            picked.append(plan)
        if len(picked) >= limit:
            break
    for plan in picked:
        plan["extra_widths"] = extra_ws
    return picked, hist_used


def _group_text(cuts: dict) -> str:
    return " + ".join(f"{w:g} × {n}칼" for w, n in cuts.items() if n)


def _coil_plan_out(plan, index, raw_width, combo, hist, trim=0.0) -> dict:
    ev = plan["ev"]
    runs = []
    for run in plan["passes"]:
        if not run["kg"] > 0:
            continue
        used = sum(w * n for w, n in run["cuts"].items())
        # 차수 투입중량은 받은 그대로 (현재고 중량 소수 셋째 자리까지 · 반올림하면 재고보다 커져 재고가공등록에서 막힌다)
        runs.append({"label": run["label"], "weight": _round(run["kg"], 3), "used_width": _round(used), "remain_width": _round(raw_width - used),
                     "spare_width": _round(raw_width - used - trim),   # 잔여폭 = 원코일 − 사용폭 − 기본 로스
                     "pieces": [{"width": w, "cuts": n, "per_cut": _round(run["kg"] * w / raw_width, 3)} for w, n in run["cuts"].items() if n],
                     "produced": [{"width": w, "weight": _round(run["kg"] * w * n / raw_width, 3)} for w, n in run["cuts"].items() if n]})
        # kg 배부 (재고가공등록 계획 불러오기와 같은 함수 · 같은 차수 투입중량 → 숫자가 항상 같음)
        runs[-1]["alloc"] = allocate_coil_run(runs[-1]["weight"], raw_width, [(w, n) for w, n in run["cuts"].items() if n])
    per_pass = {}
    for run in plan["passes"]:
        for w, n in run["cuts"].items():
            per_pass[w] = max(per_pass.get(w, 0), n)
    candidates = set(plan.get("extra_widths") or [])
    pieces = [{"width": it["width"], "cuts": per_pass.get(it["width"], 0), "knives": it["n"], "produced_weight": _round(it["kg"], 3),
               "need_weight": _round(it["target"], 3) if it["target"] is not None else None, "remainder": it["target"] is None,
               "with_remainder": it["target"] is not None and it.get("remainder", False),   # 같은 폭에 '나머지' 주문도 있음
               "state": it["state"], "delta": _round(it["delta"], 3) if it["delta"] is not None else None,
               "per_cut": _round(it["kg"] / it["n"], 3) if it["n"] else None, "extra": False} for it in ev["items"]]
    pieces += [{"width": x["width"], "cuts": per_pass.get(x["width"], 0), "knives": x["n"], "produced_weight": _round(x["kg"], 3),
                "need_weight": None, "remainder": False, "state": "extra", "delta": None, "per_cut": _round(x["kg"] / x["n"], 3),
                "extra": True, "candidate": x["width"] in candidates} for x in ev["extras"]]
    # 폭별 배부 합계 (차수 합) · 배부 기준 과부족. 합은 Decimal 로 더해 부동소수 끝수(0.1 + 0.2 …)가 생기지 않게
    for piece in pieces:
        groups = [g for r in runs for g in r["alloc"]["widths"] if g["width"] == piece["width"]]
        piece["int_produced"] = _dsum(g["weight"] for g in groups)
        piece["int_loss"] = _dsum(g["loss"] for g in groups)
        piece["int_delta"] = _dsum([piece["int_produced"], -piece["need_weight"]]) if piece.get("need_weight") is not None else None
    pattern = (" / ".join(_group_text(run["cuts"]) for run in plan["passes"]) if plan.get("item_pass")
               else _group_text(plan["cuts"]))
    first = runs[0] if runs else {"used_width": 0, "remain_width": raw_width}
    source = plan.get("source")
    return {
        "id": "ABC"[index], "combo": combo, "item_pass": bool(plan.get("item_pass")), "source": source,
        "actual_loss": next((h.get("actual_loss") for h in (hist or []) if source and h.get("source") == source), None),
        "pieces": pieces, "runs": runs, "pattern": pattern,
        "used_width": first["used_width"], "remain_width": first["remain_width"],
        "used_widths": sorted({r["used_width"] for r in runs}), "remain_widths": sorted({r["remain_width"] for r in runs}),
        "trim_width": _round(trim), "spare_widths": sorted({r["spare_width"] for r in runs}),
        "input_weight": _dsum(r["weight"] for r in runs), "production_weight": _round(ev["out"], 3), "loss_weight": _round(ev["loss"], 3),
        "int_production": _dsum(r["alloc"]["produced"] for r in runs), "int_loss": _dsum(r["alloc"]["loss"] for r in runs),
        "yield_rate": _round(ev["yield"] * 100, 2), "knives": ev["knives"], "ok_all": ev["ok_all"], "issues": ev["issues"],
        "candidate_widths": sorted({w for w in (plan["cuts"] or {}) if w in candidates}),
        "rec_weights": plan.get("rec") if plan.get("item_pass") and plan.get("rec") and not ev["ok_all"] else None,
    }


def _coil_candidate_metrics(raw_width, trim, combo, demand, extras, fixed_weight=None):
    """② 후보표 값 (시안 candidateFill). 중량을 알면 그 중량으로, 모르면 발주를 채우는 최소 투입중량을 계산."""
    if raw_width - trim <= 0:
        return None
    if fixed_weight:
        plans, _ = _coil_plans(raw_width, trim, combo, "ONE", [fixed_weight], demand, extras, limit=1)
        if not plans:
            return None
        input_kg, output_kg = fixed_weight, plans[0]["ev"]["out"]
    else:
        best = None
        plans, _ = _coil_plans(raw_width, trim, combo, "ONE", [1000.0], demand, extras, limit=2)
        for plan in plans:
            need, ok = 0.0, True
            for it in plan["ev"]["items"]:
                if it["target"] is None:
                    continue
                if not it["n"] or not it["kg"] > 0:
                    ok = False
                    break
                need = max(need, it["target"] / (it["kg"] / 1000))
            if not ok or not need > 0:
                continue
            out = plan["ev"]["out"] * need / 1000
            if best is None or need - out < best[0] - best[1]:
                best = (need, out)
        if not best:
            return None
        input_kg, output_kg = best
    # 결과 표 · 재고가공등록과 같은 단위(kg_step: 정수 투입 1kg / 소수 투입 0.01kg): 투입 = 받은 그대로, 생산 = 단위 반올림, 로스 = 투입 − 생산
    input_d = Decimal(str(input_kg)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    step = kg_step(input_d)
    produced_d = min(Decimal(str(output_kg)).quantize(step, rounding=ROUND_HALF_UP), input_d)
    return {"input_weight": float(input_d), "production_weight": float(produced_d),
            "loss_weight": float(input_d - produced_d), "yield_rate": _round(output_kg / input_kg * 100, 2) if input_kg else None}


def _coil_trim(settings: dict) -> float:
    value = settings.get("trimloss")
    if value is None or value == "":
        return float(TRIM_LOSS_DEFAULT)
    trim = to_number(value)
    if trim is None:
        raise ValueError("② 기본 로스(폭 여유)는 숫자로 입력해 주세요.")
    return float(trim)


def _extra_sizes(values, minimum: float) -> list[float]:
    """④ 가공 후보 폭·길이 (화면 입력). 중복 제거, 너무 작은 값은 무시, 최대 MAX_EXTRA_SIZES 개."""
    if not isinstance(values, (list, tuple)):
        return []
    sizes = (to_number(x) for x in values[:50])
    return list(dict.fromkeys(_w(v) for v in sizes if v is not None and v >= minimum))[:MAX_EXTRA_SIZES]


def _linked_keys(lines: list[dict]) -> set:
    return {(s["sourcetype"], s["sourceno"], int(s["sourceline"])) for x in lines for s in x["raw_links"]}


def _load_stocks(cur, companyid, lines, settings, planno, material) -> list[dict]:
    """계산 전에 원자재 후보(현재고)를 미리 읽는다 → 무거운 조합 계산은 DB 연결을 반납한 뒤에 한다."""
    if material == "COIL":
        # 원자재 후보 폭 기준 = 담은 품목 중 가장 넓은 폭 + 로스 (그보다 좁은 재고 · 신규 후보는 제외, 연결 원자재는 그대로 보여 줌)
        min_w = max(d["width"] for d in _coil_demand(lines))
        return _stock_candidates(cur, companyid, lines, "COIL", min_w + _coil_trim(settings), 0, _linked_keys(lines), planno,
                                 settings.get("_warehouse"))
    item_w = lines[0]["width"]
    if any(not _same_size(x["width"], item_w) for x in lines):
        return []
    # 90도 회전으로도 놓을 수 있으니 원판 폭·길이 중 짧은 변 기준으로 넓게 읽고, 배치 가능 여부는 계산에서 가린다 (불가는 '배치 불가')
    min_side = min([item_w] + [_w(x["length"]) for x in lines])
    # 후보 = 발주와 품명 · 두께가 같은 재고만 ('GI' 발주에 'EGI' 재고 X)
    sheets = _stock_candidates(cur, companyid, lines, "SHEET", min_side, min_side, _linked_keys(lines), planno, settings.get("_warehouse"),
                               exact_name=True)
    # 현재고 코일을 길이로 잘라 시트를 만드는 경우 (코일 길이 샤링): 제품 폭 이상인 같은 품명·두께 코일
    # 품명은 형태 단어(SHEET·COIL·시트·코일·판재)를 뺀 이름으로 비교한다: 'CCGI SHEET' 주문 → 'CCGI COIL' 코일
    coils = _stock_candidates(cur, companyid, lines, "COIL", item_w, 0, _linked_keys(lines), planno, settings.get("_warehouse"),
                              exact_name=True)
    settings["_purchase_sizes"] = _purchase_sheet_sizes(cur, companyid, lines[0], min_side)
    # 강종 비중 (코드관리 강종 '비중') → ② 비중 기본값 (시트 원판 · 코일 길이 샤링 모두)
    cur.execute("""SELECT code, code_name, property1 FROM codemaster01t
                    WHERE companyid = %s AND groupcode = 'MATERIAL' AND COALESCE(property1, '') <> ''""", (companyid,))
    settings["_sg_map"] = {str(k).strip().upper(): v for r in cur.fetchall() for k in (r["code"], r["code_name"])
                           for v in [to_number(r["property1"])] if v}
    return sheets + [{**c, "length": None} for c in coils]


def _purchase_sheet_sizes(cur, companyid, base, min_side) -> list[dict]:
    """시트 ① 자동 신규 후보: 발주와 품명 · 두께가 같은 과거 매입이력(입고 + 기초재고)의 원판 규격. 같은 규격은 1줄 (최근 전표)."""
    key_sql = lambda a: _NAME_KEY_SQL.replace("s.itemname", f"{a}.itemname")
    cur.execute(f"""
        SELECT width, length, MAX(no) AS no, MAX(day) AS lastdate, COUNT(*) AS cnt FROM (
            SELECT d.width, d.length, h.receiptno AS no, h.receptdate AS day
            FROM inbound02t d JOIN inbound01t h ON h.companyid = d.companyid AND h.receiptno = d.receiptno
            WHERE d.companyid = %(c)s AND d.thickness = %(t)s AND {key_sql('d')} = %(k)s AND COALESCE(d.length, 0) > 0
            UNION ALL
            SELECT d.width, d.length, '기초' AS no, d.standdate AS day
            FROM standstock01t d
            WHERE d.companyid = %(c)s AND d.thickness = %(t)s AND {key_sql('d')} = %(k)s AND COALESCE(d.length, 0) > 0
        ) x
        WHERE GREATEST(width, length) >= %(m)s
        GROUP BY width, length ORDER BY MAX(day) DESC LIMIT 30
    """, {"c": companyid, "t": base["thickness"], "k": _name_key(base["itemname"]), "m": min_side})
    return [{"width": _round(r["width"]), "length": _round(r["length"]), "count": r["cnt"], "no": r["no"], "lastdate": r["lastdate"]}
            for r in cur.fetchall()]


def _analyze_coil(stocks, lines, settings):
    trim = _coil_trim(settings)
    demand = _coil_demand(lines)
    min_w = max(d["width"] for d in demand)
    extras = _extra_sizes(settings.get("extrawidths"), MIN_EXTRA_WIDTH)
    hist = _history_list(settings)
    # 과거 매입 규격 자동 후보는 당분간 쓰지 않는다 (② 후보 = 연결 원자재 · 현재고 · 사용자가 추가한 후보만)
    sizes = []
    cand_combo = "MIXED" if len(demand) + len(set(extras) - {d["width"] for d in demand}) >= 2 else "SINGLE"

    candidates = []
    for s in stocks:
        m = _coil_candidate_metrics(s["width"], trim, cand_combo, demand, extras, s["weight"])
        candidates.append({**s, **(m or {}), "placeable": bool(m), "weight_tag": None,
                           "label": "연결 원자재" if s["linked"] else "현재고"})
    seen_new = set()
    base = lines[0]
    new_rows = [*_new_candidates(settings, "COIL"),
                *({"width": _w(z["width"]), "weight": None, "source": None, "count": z["count"], "lastdate": z["lastdate"]} for z in sizes)]
    for size in new_rows:
        if size["width"] in seen_new or size["width"] < min_w + trim:
            continue
        seen_new.add(size["width"])
        assumed = size.get("weight") or None
        m = _coil_candidate_metrics(size["width"], trim, cand_combo, demand, extras, assumed)
        label = _new_label(size.get("source"))
        candidates.append({"kind": "NEW", "linked": False, "width": size["width"], "length": None,
                           "itemname": base["itemname"], "steelgrade": base["steelgrade"], "surface": base["surface"],
                           "thickness": base["thickness"], "qty": None, "weight": None, "label": label,
                           "source": size.get("source"), "assumed_weight": assumed,
                           "purchase_count": size.get("count"), "lastdate": size.get("lastdate"),
                           **(m or {}), "placeable": bool(m), "weight_tag": ("가정" if assumed else "필요") if m else None})
    # 현재고(연결 원자재 포함) → 신규(매입이력 · 직접 입력), 같은 구분은 배치 가능 → 수율 높은 순
    candidates.sort(key=lambda c: (0 if c["kind"] == "STOCK" else 1, 0 if c["placeable"] else 1, -(c.get("yield_rate") or 0)))
    for rank, c in enumerate(candidates, start=1):
        c["rank"] = rank
        c["id"] = (f"STOCK|{c['sourcetype']}|{c['sourceno']}|{c['sourceline']}" if c["kind"] == "STOCK" else f"NEW|{c['width']:g}")
    candidates = _drop_excluded(candidates, settings)

    # ③ 선택 원자재 (없으면 계산되는 첫 후보)
    chosen = (next((c for c in candidates if c["id"] == settings.get("raw_id")), None)
              or next((c for c in candidates if c["placeable"]), None) or (candidates[0] if candidates else None))
    result = {"candidates": _top_candidates(candidates, chosen), "raw": None, "plans": [], "trimloss": trim, "demand": demand,
              "notes": [], "notes_warn": False, "warnings": []}
    if not chosen:
        result["message"] = f"가장 넓은 품목 폭 {min_w:g}mm + 기본 로스 {trim:g}mm 이상인 원자재 후보가 없습니다. 원자재 폭을 직접 입력해 주세요."
        return result
    # 현재고는 실물 값(폭 · 중량, 공유재고면 배분 중량)을 그대로 쓴다. 화면 입력값은 신규 후보에만 적용
    is_stock = chosen["kind"] == "STOCK"
    raw_width = float(chosen["width"] if is_stock else (to_number(settings.get("raw_width")) or chosen["width"]))
    default_weight = chosen["weight"] if is_stock else (chosen.get("assumed_weight") or chosen.get("input_weight"))
    raw_weight = float(default_weight or 0) if is_stock else float(to_number(settings.get("raw_weight")) or default_weight or 0)
    mode = settings.get("processmode") or "ONE"
    if mode == "SPLIT":
        runs = [to_number(v) or 0 for v in settings.get("splitweights") or []] or [raw_weight / 2, raw_weight - raw_weight / 2]
    elif mode == "PARTIAL":
        partial = to_number(settings.get("partialweight"))
        runs = [partial if partial is not None else raw_weight]
    else:
        runs = [raw_weight]
    process_weight = sum(runs)
    result["raw"] = {**chosen, "raw_width": raw_width, "raw_weight": raw_weight, "processmode": mode,
                     "runs": runs, "process_weight": process_weight, "storage_weight": max(0.0, raw_weight - process_weight)}
    if chosen["kind"] == "STOCK" and raw_weight > chosen["weight"] + 1e-6:
        result["warnings"].append(f"가공중량이 현재고 {_kg_text(chosen['weight'])}kg 보다 큽니다.")
    if raw_weight <= 0:
        result["message"] = "② 가공중량을 입력해 주세요. 발주 중량이 없는 '나머지' 품목만으로는 투입중량을 정할 수 없습니다."
        return result
    if mode in ("PARTIAL", "SPLIT") and any(r <= 0 for r in runs):
        result["message"] = ("② 일부가공 중량은 0보다 커야 합니다." if mode == "PARTIAL"
                             else "② 등분 차수 중량은 모두 0보다 커야 합니다. 쓰지 않는 차수는 빼 주세요.")
        return result
    if (raw_width <= 0 or trim < 0 or trim >= raw_width or any(r < 0 for r in runs)
            or (mode == "SPLIT" and abs(process_weight - raw_weight) > 0.1) or (mode == "PARTIAL" and runs[0] > raw_weight + 1e-6)):
        result["message"] = "② 가공중량을 확인해 주세요. 등분 합계는 원코일 중량과 같고, 일부가공 중량은 원코일 중량 이하여야 합니다."
        return result

    # ④ 조합
    combo = settings.get("combo") or "SINGLE"
    order_widths = sorted({d["width"] for d in demand})

    if combo == "SINGLE" and len(order_widths) >= 2 and mode != "SPLIT":
        # 단독 = 코일 한 번에 한 폭만 자른다 → 폭이 다른 품목을 원샷·일부가공으로 함께 만들 수 없다
        # 화면은 추천조합 자리에 안내로 보여 준다 (상단 경고 아님)
        result["no_combo"] = {"title": "추천 가능한 조합이 없습니다",
                              "desc": f"단독은 코일 한 번에 한 가지 폭만 자릅니다. 폭이 다른 품목({' · '.join(f'{w:g}' for w in order_widths)}mm)을 함께 만들려면 "
                                      f"혼합을 선택하거나 가공방식을 등분으로 바꿔 주세요."}
        return result
    plans, hist_used = _coil_plans(raw_width, trim, combo, mode, runs, demand, extras, hist)
    result["plans"] = [_coil_plan_out(p, i, raw_width, combo, hist, trim) for i, p in enumerate(plans)]
    for one in hist:
        if one.get("source") not in hist_used:
            result["warnings"].append(f"가공이력 {one.get('source') or ''}의 칼 배치가 현재 원자재 폭({raw_width:g}mm − 로스 {trim:g}mm)에 들어가지 않아 반영하지 못했습니다.")
    if not plans:
        need_more = combo == "MIXED" and len(demand) < 2 and not extras
        result["message"] = ("혼합조합은 폭이 2개 이상 필요합니다. 같은 소재의 대기 품목을 더 담거나 가공 후보 폭을 추가해 주세요."
                             if need_more else "현재 원자재 폭과 로스 값으로 선택 발주폭 조합을 만들 수 없습니다. 원자재 폭 또는 단독·혼합 선택을 변경해 주세요.")
        return result
    # ④ 하단 안내: 방식 기준 + 미충족 사유
    notes = [("단독" if combo == "SINGLE" else "혼합") + " · " + (f"등분 {len(runs)}차" if mode == "SPLIT" else "일부가공" if mode == "PARTIAL" else "원샷") + " 기준"]
    warn = False
    if not any(p["ev"]["ok_all"] for p in plans) and combo == "SINGLE" and len(demand) >= 2:
        warn = True
        widths_text = "·".join(f"{d['width']:g}" for d in demand)
        if mode != "SPLIT":
            notes.append(f"단독조합은 한 번에 한 폭만 가공하므로 {widths_text}mm를 동시에 생산할 수 없습니다. 등분(품목별 차수) 또는 혼합조합을 선택해 주세요.")
        elif len(runs) != len(demand):
            notes.append(f"등분 차수({len(runs)})와 발주 폭 수({len(demand)})가 달라 품목별 차수로 계산하지 못했습니다.")
        else:
            warn = False
    over = [it for it in plans[0]["ev"]["items"] if it["state"] == "over"]
    if over and mode == "ONE" and not plans[0]["ev"]["ok_all"]:
        # 화면에서 한 줄씩 보이게: 사실 → 해결 방법
        notes.append(" · ".join(f"{it['width']:g}mm {it['delta']:,.0f}kg" for it in over) + " 초과 생산됩니다.")
        notes.append("주문에 맞추려면 가공방식을 '일부가공'으로 바꿔 가공중량을 줄여 주세요."
                     + (" 또는 단독 + '등분'으로 권장 등분중량을 적용해 주세요." if len(demand) >= 2 else ""))
    if len(plans) < 2 and not plans[0].get("item_pass"):
        notes.append("추천 가능한 조합 1개")
    result["notes"], result["notes_warn"] = notes, warn
    return result


# ---------------------------------------------------------------- 시트 계산 (시안 STEEL119 시트가공 v5 · services/ai/sheet_engine.py)
SHEET_ORIENT_LABEL = {"NORMAL": "기본 방향", "ROTATED": "90도 회전"}


def _sheet_hist_counts(hist: dict | None, item_w: float, scope: list[dict], extras: list[dict], ncol: int) -> dict | None:
    """과거 절단 패턴(원판 1매 기준 [폭, 길이, 매]) → 열 1개 기준 {품목 id: 개수}. 이번 원판·품목에 맞지 않으면 None.
    가공 후보 길이와 같은 칸은 빼고(후보는 남는 길이에 자동으로 채움), 발주 품목 길이만 쓴다."""
    if not hist or not hist.get("pattern") or ncol < 1:
        return None
    counts = {}
    for row in hist["pattern"]:
        width, length, per_sheet = (to_number(v) for v in (list(row) + [None, None, None])[:3])
        if not (per_sheet or 0) > 0:
            continue
        if not _same_size(width, item_w):
            return None
        item = next((o for o in scope if _same_size(o["l"], length)), None)
        if item is None:
            if any(_same_size(e["l"], length) for e in extras):
                continue
            return None
        if int(per_sheet) % ncol:
            return None
        counts[item["id"]] = counts.get(item["id"], 0) + int(per_sheet) // ncol
    return {"counts": counts, "source": hist.get("source"), "actual_loss": hist.get("actual_loss")} if counts else None


def _turn_note(p: dict) -> str:
    """단독절단에서 제품을 돌려 놓은 열이 있으면: 전부 돌림 / 일부 열만 돌림."""
    if p.get("kind") != "single" or p.get("mode") == "A" or not p.get("y"):
        return ""
    return " · 일부 열은 제품 방향 전환" if p.get("x") else " · 제품을 90도 돌려 배치"


def _sheet_lb_text(p: dict) -> str:
    if p.get("kind") == "mixed" and p.get("variant") != "manual" and p.get("lb_sheets"):
        return f"이론 하한 {p['lb_sheets']}매 달성" if p["sheets"] == p["lb_sheets"] else f"이론 하한 {p['lb_sheets']}매"
    return ""


def _coat_default(itemname) -> float:
    """코일 길이 샤링 도금상수 기본값 = 0 (담당자가 ② 에서 직접 입력)."""
    return 0.0


SG_MAX = 25.0      # 비중 상한 (철 7.85 · 알루미늄 2.7 · 구리 8.9 … 이보다 크면 잘못 입력으로 보고 강종 기본값)
COAT_MAX = 100.0   # 도금상수 상한 (보통 0 ~ 1 안팎)


def _coil_shear_params(settings: dict, coil: dict, chosen: bool) -> dict:
    """② 코일 길이 샤링 입력값 (비중 · 도금상수 · 길이 여유 · 원샷/일부 · 가공중량). 비중 기본 = 강종 코드 비중 → 7.85."""
    sg_map = settings.get("_sg_map") or {}
    sg_default = sg_map.get(str(coil.get("steelgrade") or "").strip().upper()) or 7.85
    sg = to_number(settings.get("coil_sg"))
    coat = to_number(settings.get("coil_coat"))
    allow = to_number(settings.get("coil_len_allow"))
    one = settings.get("coil_mode") != "PART"   # 기본 = 원샷 (코일 재고 전량 · 남는 길이는 마지막 규격 ▲ 초과). '일부'를 고를 때만 가공중량 입력
    kg = to_number(settings.get("coil_process_kg"))
    return {"sg": sg if sg and 0 < sg <= SG_MAX else sg_default, "coat": coat if coat is not None and 0 <= coat <= COAT_MAX else _coat_default(coil.get("itemname")),
            "allow": max(0.0, allow or 0.0), "one_shot": one, "process_kg": kg if chosen and not one and kg and kg > 0 else None,
            "sg_default": sg_default, "coat_default": _coat_default(coil.get("itemname"))}


def _sheet_params(settings: dict, line: dict) -> dict:
    """② 시트 원판 입력값: 코일 길이 샤링과 같은 항목 · 같은 설정 키 (비중 · 도금상수 · 길이 여유).
    비중 기본 = 발주 강종의 코드 비중 → 7.85 · 도금상수 기본 = 0 (담당자가 입력)."""
    sg_map = settings.get("_sg_map") or {}
    sg_default = sg_map.get(str(line.get("steelgrade") or "").strip().upper()) or 7.85
    coat_default = _coat_default(line.get("itemname"))
    sg = to_number(settings.get("coil_sg"))
    coat = to_number(settings.get("coil_coat"))
    allow = to_number(settings.get("coil_len_allow"))
    return {"sg": sg if sg and 0 < sg <= SG_MAX else sg_default, "coat": coat if coat is not None and 0 <= coat <= COAT_MAX else coat_default,
            "allow": max(0.0, allow or 0.0), "sg_default": sg_default, "coat_default": coat_default}


def _order_basis(yield_pct, rows, extra_area=0.0) -> dict:
    """후보표 수율 = 발주 수량 기준 (초과 생산 · 가공 후보 생산은 제외). rows = [(제품 면적, 생산 매수, 발주 매수)].
    같은 원판 · 같은 두께라 중량 비율 = 면적 비율 → 수율 × (발주분 면적 ÷ 전체 생산 면적)."""
    total = sum(a * prod for a, prod, _ in rows) + (extra_area or 0.0)
    ordered = sum(a * min(prod, q) for a, prod, q in rows)
    return {"over_pcs": int(sum(max(0, prod - q) for _, prod, q in rows)),
            "yield_total": _round(yield_pct, 2), "yield_rate": _round(yield_pct * ordered / total, 2) if total else 0.0}


def _sheet_from_coil(result, chosen, r, lines, side):
    """코일 후보를 고른 경우: 최적화 없이 발주 순서대로 길이 절단 (④ '코일 길이 절단' 카드 하나)."""
    result["raw"] = {**chosen, "raw_width": float(chosen["width"]), "raw_length": None, "raw_sheets": None, "raw_weight": float(chosen["weight"] or 0)}
    if not r:
        result["message"] = "가공그룹 제품 폭이 코일 사용 폭보다 넓어 이 코일로 자를 수 없습니다."
        return result
    pieces, segments = [], []
    for row in r["rows"]:
        o, line = row["o"], lines[row["o"]["id"]]
        pieces.append({"key": o["id"], "width": o["w"], "length": o["l"], "need_qty": o["q"], "produced_qty": row["prod"],
                       "over_qty": row["over"], "short_qty": row["short"], "lanes": row["lanes"], "cuts": row["cuts"] + row["over_cuts"],
                       "per_sheet": row["lanes"], "used_mm": (row["len_m"] + row["over_m"]) * 1000, "extra": False,
                       "orderid": line["orderid"], "lineno": line["lineno"]})
        if row["len_m"] > 0:
            segments.append({"kind": "order", "key": o["id"], "label": f"{SE.fmt_num(o['w'])} × {SE.fmt_num(o['l'])}", "m": _round(row["len_m"], 1)})
    for row in r["ex_rows"]:
        e = row["e"]
        pieces.append({"key": e["id"], "width": e["w"], "length": e["l"], "need_qty": 0, "produced_qty": row["prod"], "over_qty": 0,
                       "short_qty": 0, "lanes": row["lanes"], "cuts": row["cuts"], "per_sheet": row["lanes"], "used_mm": row["len_m"] * 1000,
                       "extra": True, "candidate": True, "orderid": None, "lineno": None})
        segments.append({"kind": "extra", "key": e["id"], "label": f"후보 {SE.fmt_num(e['l'])}", "m": _round(row["len_m"], 1)})
    over_m = sum(row["over_m"] for row in r["rows"])
    if over_m > 0:
        segments.append({"kind": "over", "label": "주문 초과 가공", "m": _round(over_m, 1)})
    if r["tail_m"] > 0.05:
        segments.append({"kind": "tail", "label": "끝 자투리", "m": _round(r["tail_m"], 1)})
    if r["keep_m"] > 0.05:
        segments.append({"kind": "keep", "label": "보관 코일", "m": _round(r["keep_m"], 1)})
    short_text = ", ".join(f"{SE.fmt_num(p['width'])} × {SE.fmt_num(p['length'])} {p['short_qty']}매" for p in pieces if p.get("short_qty"))
    # kg 배부 (재고가공등록과 같은 sheet_alloc.int_split): 투입 = 가공중량(소수 셋째 자리), 남는 코일이 1kg 이하면 코일 전량
    coil_kg = Decimal(str(chosen["weight"] or 0))
    int_input = Decimal(str(_round(r["input_kg"], 3)))   # 계획에 저장되는 가공중량과 같은 값 (소수 셋째 자리 · 재고 원장 자릿수)
    if coil_kg - int_input <= 1:
        int_input = coil_kg
    made = [p for p in pieces if p["produced_qty"] > 0]
    prods, losses = SA.int_split(int_input, [Decimal(str(p["width"])) * Decimal(str(p["length"])) * Decimal(str(r["factor"])) / Decimal(1_000_000) * p["produced_qty"] for p in made])
    for p, w_, l_ in zip(made, prods, losses):
        p["int_produced"], p["int_loss"] = float(w_), float(l_)
    result["plans"] = [{
        "int_input": float(int_input), "int_production": float(sum(prods)), "int_loss": float(sum(losses)),
        "id": "A", "coil": True, "recommended": True, "combo": "COIL", "orientation": "NORMAL", "olabel": "코일 길이 절단", "tag": "",
        "source": None, "sheets": None, "short_sheets": 0, "side_trim": side,
        "input_weight": _round(r["input_kg"], 3), "production_weight": _round(r["produced_kg"], 3), "loss_weight": _round(r["scrap_kg"], 3),
        "excess_weight": 0, "yield_rate": _round(r["yield_pct"], 2),
        "coil_width": float(chosen["width"]), "coil_weight": float(chosen["weight"] or 0), "thickness": chosen.get("thickness"),
        "sg": r["sg"], "coat": r["coat"], "len_allow": r["allow"], "factor": r["factor"], "one_shot": r["one_shot"],
        "unit_kg_m": _round(r["per_m"], 4), "total_m": _round(r["total_m"], 1), "need_m": _round(r["need_m"], 1), "need_kg": _round(r["need_kg"], 1),
        "process_m": _round(r["process_m"], 1), "used_mm": _round(r["process_m"] * 1000, 1),
        "remain_mm": _round(r["keep_m"] * 1000, 1), "remain_kg": _round(r["keep_kg"], 2), "keep_m": _round(r["keep_m"], 1), "keep_kg": _round(r["keep_kg"], 2),
        "short_mm": _round(r["short_m"] * 1000, 1), "short_kg": _round(r["short_kg"], 2), "short_pcs": r["short_pcs"], "short_text": short_text,
        "segments": segments,
        "pattern": " / ".join(f"{SE.fmt_num(p['width'])} × {SE.fmt_num(p['length'])} : {p['produced_qty']}매 = {SE.fmt_num(p['used_mm'] / 1000)}m" for p in pieces),
        "pieces": pieces}]
    if r["short_pcs"]:
        result["warnings"].append(f"가공 길이로 {short_text} 부족 (약 {SE.fmt_num(r['short_kg'])}kg) → 가공중량을 늘리거나 시트 재고 · 신규 매입으로 보충")
    return result


def _analyze_sheet(stocks, lines, settings):
    item_w = lines[0]["width"]
    if any(not _same_size(x["width"], item_w) for x in lines):
        return {"candidates": [], "raw": None, "plans": [], "message": "시트 혼합은 폭이 같은 품목끼리만 할 수 있습니다. 같은 폭 품목을 선택해 주세요."}
    thick = lines[0]["thickness"]
    order_lengths = [_w(x["length"]) for x in lines]
    min_len = min(order_lengths)
    mode = settings.get("combo") or ("MIXED" if len(lines) > 1 else "SINGLE")
    cur_orient = "ROTATED" if settings.get("orientation") == "ROTATED" else "NORMAL"
    side = max(0.0, to_number(settings.get("sidetrim")) or 0.0)   # 폭 여유 (mm · 양쪽 합)
    orders = [{"id": i, "w": item_w, "l": order_lengths[i], "q": int(ceil(x["need_amount"]))} for i, x in enumerate(lines)]
    # 단독절단 = 기준 품목(첫 품목)만, 혼합절단 = 담은 품목 전부 + 가공 후보 길이
    scope = orders   # 단독절단도 담은 품목 전부 (품목마다 따로 계산해 합침 · sheet_engine.plan_single_multi)
    extra_lengths = [v for v in _extra_sizes(settings.get("extralengths"), MIN_EXTRA_LENGTH) if v not in order_lengths]
    extras = [{"id": f"x{k}", "w": item_w, "l": v, "q": 0} for k, v in enumerate(extra_lengths)] if mode == "MIXED" else []
    hists = _history_list(settings)
    cache: dict = {}   # 같은 원판 길이 · 품목이면 열 패턴 탐색 결과가 같다
    sp = _sheet_params(settings, lines[0])   # 비중 · 도금상수 · 길이 여유 (후보표 · 추천조합 모두 같은 값)

    def run(raw_w, raw_l, orientation, hist=None):
        env = SE.env_of(raw_w, raw_l, thick, orientation, side, sp["allow"], sp["sg"], sp["coat"])
        h = _sheet_hist_counts(hist, item_w, scope, extras, SE.cols_fit(item_w, env)) if hist else None
        return env, SE.plans_for(env, mode, scope, extras, h, cache)

    def best_of(raw_w, raw_l):
        """① 후보표: 두 절단방향 중 로스중량이 적은 대표안."""
        best = None
        for o in ("NORMAL", "ROTATED"):
            p = SE.orient_best(run(raw_w, raw_l, o)[1], mode)
            if p and (best is None or p["scrap_kg"] < best[0]["scrap_kg"] - 1e-6):
                best = (p, o)
        return best

    def metrics(p):
        return {"sheets": p["sheets"], "input_weight": _round(p["input_kg"], 2), "production_weight": _round(p["produced_kg"], 2),
                "loss_weight": _round(p["scrap_kg"], 2), "excess_weight": _round(p.get("excess_kg", 0), 2), "yield_rate": _round(p["yield_pct"], 2)}

    candidates = []

    factor = Decimal(str(SE.env_of(1000, 1000, thick, "NORMAL", side, sp["allow"], sp["sg"], sp["coat"])["f"]))

    def int_kg(p, lots=None):
        """시트 안 생산 kg 배부 (재고가공등록과 같은 sheet_alloc). 투입 = 원중량(현재고 로트 = 실제 재고 중량 · 신규 = 이론 투입, 소수 유지), 로스 = 투입 − 생산."""
        items = [{"key": x["id"], "width": x["w"], "length": x["l"]} for x in p.get("scope", [])] + \
                [{"key": e["id"], "width": e["w"], "length": e["l"]} for e in p.get("extra_list") or []]
        if lots:
            try:
                alloc = SA.plan_allocation(p["sheet_patterns"], items, lots, factor)
                return {"input": alloc["input"], "production": alloc["production"], "loss": alloc["loss"],
                        "by_item": alloc["by_item"], "parts": alloc["parts"]}
            except ValueError:
                pass   # 재고보다 많이 필요 (부족) → 이론 투입 기준
        made = [x for x in items if p["produced"].get(x["key"], 0) > 0]
        input_int = Decimal(str(p["input_kg"])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)   # 투입 = 원중량 (소수 유지) · 생산은 0.01kg
        prods, losses = SA.int_split(input_int, [Decimal(str(x["width"])) * Decimal(str(x["length"])) * factor / Decimal(1_000_000)
                                                 * p["produced"][x["key"]] for x in made])
        return {"input": input_int, "production": sum(prods, Decimal(0)), "loss": sum(losses, Decimal(0)),
                "by_item": {x["key"]: {"weight": w_, "loss": l_} for x, w_, l_ in zip(made, prods, losses)}, "parts": None}

    def add_candidate(base, raw_w, raw_l, stock_qty):
        found = best_of(raw_w, raw_l) if raw_w and raw_l else None
        if not found:
            candidates.append({**base, "placeable": False, "sheets": None, "input_weight": None, "production_weight": None,
                               "loss_weight": None, "yield_rate": None, "short_sheets": 0, "orientation": None})
            return
        p, o = found
        orders_in = [x for x in p.get("scope", []) if not str(x["id"]).startswith("x")]
        rows = [(x["w"] * x["l"], p["produced"].get(x["id"], 0), x["q"]) for x in orders_in]
        extra_area = sum(e["w"] * e["l"] * p["produced"].get(e["id"], 0) for e in p.get("extra_list") or [])
        if base.get("warehouses"):
            base = {**base, "warehouses": [w for w in base["warehouses"] if w["qty"] >= p["sheets"] or w["chosen"]]}
        kg = int_kg(p, base.get("lots"))
        yield_int = float(kg["production"] / kg["input"] * 100) if kg["input"] else 0.0
        candidates.append({**base, **metrics(p), "placeable": True, "orientation": o,
                           "input_weight": float(kg["input"]), "production_weight": float(kg["production"]), "loss_weight": float(kg["loss"]),
                           **_order_basis(yield_int, rows, extra_area),
                           "short_sheets": max(0, p["sheets"] - stock_qty) if stock_qty is not None else 0})

    extras_all = [{"id": f"x{k}", "w": item_w, "l": v, "q": 0} for k, v in enumerate(extra_lengths)]

    def shear_of(s, is_chosen=False):
        prm = _coil_shear_params(settings, s, is_chosen)
        return SE.coil_shear(float(s["width"]), float(s["weight"] or 0), thick, side, orders, extras_all,
                             sg=prm["sg"], coat=prm["coat"], allow=prm["allow"], one_shot=prm["one_shot"], process_kg=prm["process_kg"])

    # 현재고 원판: 같은 규격(폭 · 길이)은 창고가 달라도 한 줄 (재고 = 전체 합계, 창고 '외 N곳').
    # 계획은 창고 1곳에서만: 기본 = 재고가 가장 많은 창고 (② 펼친 창고 줄을 고르면 그 창고). 그 창고 로트를 입고 순으로 여러 개 쓸 수 있다.
    # 연결 원자재 · 코일은 그대로 한 줄씩
    groups, order = {}, []
    for s in stocks:
        if not s["length"] or s.get("linked"):
            order.append(("one", s))
            continue
        key = (_w(s["width"]), _w(s["length"]))
        if key not in groups:
            groups[key] = []
            order.append(("group", key))
        groups[key].append(s)
    lot_of = lambda x: {"sourcetype": x["sourcetype"], "sourceno": x["sourceno"], "sourceline": int(x["sourceline"]),
                        "qty": float(x["qty"] or 0), "weight": float(x["weight"] or 0), "receiptdate": str(x.get("receiptdate") or "")}
    stocks = []
    for kind, item in order:
        if kind == "one":
            stocks.append({**item, "lots": [lot_of(item)] if item["length"] else None, "wh_qty": float(item["qty"] or 0)})
            continue
        w, l = item
        group_id = f"SPEC|{w:g}x{l:g}"
        by_wh: dict = {}
        for s in groups[item]:
            by_wh.setdefault(s.get("warehousecode") or "", []).append(s)
        whs = []
        for code, lots in by_wh.items():
            lots.sort(key=lambda x: (str(x.get("receiptdate") or ""), x["sourceno"], int(x["sourceline"])))
            whs.append({"code": code, "name": lots[0].get("warehouse") or code, "qty": sum(float(x["qty"] or 0) for x in lots),
                        "lot_count": len(lots), "lots": lots})
        whs.sort(key=lambda g: (-g["qty"], g["name"]))
        pick = next((g for g in whs if settings.get("raw_id") == group_id and g["code"] == settings.get("raw_wh")), whs[0])
        first = pick["lots"][0]
        stocks.append({**first, "group_id": group_id, "qty": pick["qty"],
                       "weight": sum(float(x["weight"] or 0) for x in pick["lots"]),
                       "warehousecode": pick["code"], "warehouse": pick["name"],
                       "wh_qty": pick["qty"], "wh_name": pick["name"], "lot_count": pick["lot_count"],
                       "lots": [lot_of(x) for x in pick["lots"]],
                       "warehouses": [{"code": g["code"], "name": g["name"], "qty": g["qty"], "lot_count": g["lot_count"],
                                       "chosen": g is pick} for g in whs]})
    for s in stocks:
        if not s["length"]:
            is_chosen = settings.get("raw_id") == f"STOCK|{s['sourcetype']}|{s['sourceno']}|{s['sourceline']}"
            r = shear_of(s, is_chosen)
            if r:   # 가공그룹 제품 폭이 하나라도 코일 사용 폭보다 크면 후보에서 뺀다
                candidates.append({**s, "label": "연결 원자재" if s["linked"] else "현재고", "coil": True, "placeable": True,
                                   "orientation": "NORMAL", "sheets": None, "short_sheets": 0, "coil_length_m": _round(r["need_m"], 1), "keep_kg": _round(r["keep_kg"], 2),
                                   "short_pcs": r["short_pcs"], "input_weight": _round(r["input_kg"], 2), "production_weight": _round(r["produced_kg"], 2),
                                   "loss_weight": _round(r["scrap_kg"], 2), "yield_rate": _round(r["yield_pct"], 2),
                                   **_order_basis(r["yield_pct"], [(x["o"]["w"] * x["o"]["l"], x["prod"], x["o"]["q"]) for x in r["rows"]],
                                                  sum(x["e"]["w"] * x["e"]["l"] * x["prod"] for x in r["ex_rows"]))})
            continue
        add_candidate({**s, "label": "연결 원자재" if s["linked"] else "현재고"}, s["width"], s["length"], int(s.get("wh_qty") or s["qty"]))
    seen = set()
    for size in _new_candidates(settings, "SHEET"):
        if (size["width"], size["length"]) in seen:
            continue
        seen.add((size["width"], size["length"]))
        add_candidate({"kind": "NEW", "linked": False, "width": size["width"], "length": size["length"],
                       "itemname": lines[0]["itemname"], "steelgrade": lines[0]["steelgrade"], "surface": lines[0]["surface"],
                       "thickness": thick, "qty": None, "weight": None, "source": size.get("source"),
                       "label": _new_label(size.get("source"))}, size["width"], size["length"], None)
    stock_specs = {(_w(s["width"]), _w(s["length"])) for s in stocks if s["length"]}
    for size in settings.get("_purchase_sizes") or []:
        spec = (_w(size["width"]), _w(size["length"]))
        if (size["width"], size["length"]) in seen or spec in stock_specs:
            continue
        seen.add((size["width"], size["length"]))
        add_candidate({"kind": "NEW", "linked": False, "width": size["width"], "length": size["length"], "auto": True,
                       "itemname": lines[0]["itemname"], "steelgrade": lines[0]["steelgrade"], "surface": lines[0]["surface"],
                       "thickness": thick, "qty": None, "weight": None, "source": None,
                       "source_note": f"과거 매입이력 {size['count']}건 · 최근 {size['no']}", "label": "신규"}, size["width"], size["length"], None)
    # 배치 불가 후보는 목록에 넣지 않는다 (현재고 · 과거 매입이력 자동 후보). 연결 원자재 · 사용자가 직접 넣은 후보는 이유를 보이게 남긴다
    candidates = [c for c in candidates if c["placeable"] or c.get("linked") or (c["kind"] == "NEW" and c.get("source"))]
    # 정렬: 코일 후보(두께 × 폭) = 수율 높은 순 · 원판 후보(두께 × 폭 × 길이) = 로스중량 적은 순 (둘 다 있으면 코일 → 원판)
    # 같으면 연결 원자재 → 초과매수 적은 순 → 현재고 우선. 재고가 부족한 후보 · 배치 불가는 맨 뒤
    allow_over = 0
    for c in candidates:
        c["over_eff"] = int(c.get("over_pcs") or 0)
    short = lambda c: 1 if (c.get("short_sheets") or 0) > 0 or (c.get("short_pcs") or 0) > 0 else 0
    main = lambda c: -round(c.get("yield_rate") or 0, 2) if c.get("coil") else round(c["loss_weight"] or 0, 2)
    candidates.sort(key=lambda c: (0 if c["placeable"] else 1, short(c) if c["placeable"] else 0, 0 if c.get("coil") else 1,
                                   main(c) if c["placeable"] else 0, 0 if c["linked"] else 1,
                                   c["over_eff"] if c["placeable"] else 0, 0 if c["kind"] == "STOCK" else 1))
    for rank, c in enumerate(candidates, start=1):
        c["rank"] = rank
        c["id"] = (c.get("group_id") or f"STOCK|{c['sourcetype']}|{c['sourceno']}|{c['sourceline']}" if c["kind"] == "STOCK"
                   else f"NEW|{c['width']:g}x{c['length']:g}")
    candidates = _drop_excluded(candidates, settings)
    chosen = (next((c for c in candidates if c["id"] == settings.get("raw_id")), None)
              or next((c for c in candidates if c["placeable"]), None) or (candidates[0] if candidates else None))   # 정렬 1순위 (연결 원자재가 맨 위)
    result = {"candidates": _top_candidates(candidates, chosen), "raw": None, "plans": [], "orientation": cur_orient, "allow_over": allow_over,
              "side_trim": side, "sheet_params": sp, "bad": [], "warnings": [], "notes": [], "notes_warn": False}
    if not chosen:
        # 후보표 · ②③④ 모두 비움 (안내 문구는 ① 후보표 자리에 표시)
        result["empty_message"] = "과거 매입이력이 없습니다. 원자재 후보 기본규격을 추가해 주세요."
        return result
    if chosen.get("coil"):
        result["coil_params"] = _coil_shear_params(settings, chosen, True)
        if mode == "SINGLE" and len(lines) > 1:
            # 코일 길이 절단은 담은 품목을 묶어 한 번에 자른다 → 품목이 2개 이상이면 단독절단 안은 만들지 않는다 (③ 안내 · 계획 확정 불가)
            warnings = list(result["warnings"])
            result = _sheet_from_coil(result, chosen, shear_of(chosen, True), lines, side)
            result.update({"plans": [], "warnings": warnings, "coil_single_blocked": True})
            return result
        return _sheet_from_coil(result, chosen, shear_of(chosen, True), lines, side)
    # 현재고 원판은 실물 규격 고정, 신규 후보만 화면 입력값 적용
    is_stock = chosen["kind"] == "STOCK"
    entered_w, entered_l = to_number(settings.get("raw_width")), to_number(settings.get("raw_length"))
    if not is_stock and ((entered_w is not None and entered_w <= 0) or (entered_l is not None and entered_l <= 0)):
        result["message"] = "② 원판 폭 · 길이는 0보다 큰 숫자로 입력해 주세요."
        return result
    raw_w = float(chosen["width"] if is_stock else (entered_w or chosen["width"]))
    raw_l = float(chosen["length"] if is_stock else (entered_l or chosen["length"]))
    stock_sheets = int(chosen.get("wh_qty") or chosen["qty"]) if is_stock else None   # 계획 창고 재고 (같은 규격 로트 합계)
    result["raw"] = {**chosen, "raw_width": raw_w, "raw_length": raw_l, "raw_sheets": stock_sheets}

    def plan_out(p, cid, orientation, env):
        pats = p["sheet_patterns"]
        first = pats[0]
        # 원판 1장당: 혼합 = 첫 패턴 기준 / 단독 여러 품목 = 그 품목 패턴 기준
        per_first = lambda key: sum(1 for col in next((sp for sp in pats if any(x["id"] == key for c in sp["columns"] for x in c["pieces"])), first)["columns"]
                                    for x in col["pieces"] if x["id"] == key)
        sheets_of = lambda key: sum(sp["sheets"] for sp in pats if any(x["id"] == key for col in sp["columns"] for x in col["pieces"]))
        pieces = []
        for o in p["scope"]:
            line = lines[o["id"]]
            pieces.append({"key": o["id"], "width": o["w"], "length": o["l"], "need_qty": o["q"], "produced_qty": p["produced"][o["id"]],
                           "over_qty": p["delta"][o["id"]], "extra": False, "per_sheet": per_first(o["id"]), "sheets_used": sheets_of(o["id"]),
                           "orderid": line["orderid"], "lineno": line["lineno"]})
        for e in p.get("extra_list") or []:
            pieces.append({"key": e["id"], "width": e["w"], "length": e["l"], "need_qty": 0, "produced_qty": p["produced"][e["id"]],
                           "over_qty": 0, "extra": True, "candidate": True, "per_sheet": per_first(e["id"]), "sheets_used": sheets_of(e["id"]),
                           "orderid": None, "lineno": None})
        alloc = None
        if is_stock and chosen.get("lots"):
            try:
                alloc = SA.plan_allocation(pats, [{"key": x["key"], "width": x["width"], "length": x["length"]} for x in pieces],
                                           chosen["lots"], env["f"])
            except ValueError:
                alloc = None   # 재고보다 많이 필요 (부족) → 아래 이론 투입 기준 정수
        if not alloc:
            alloc = int_kg(p)   # 신규 원판 · 부족: 이론 투입(0.01kg) → 생산 0.01kg · 로스 = 투입 − 생산
        if alloc:
            for x in pieces:
                got = alloc["by_item"].get(x["key"])
                x["int_produced"] = float(got["weight"]) if got else 0.0
                x["int_loss"] = float(got["loss"]) if got else 0.0
        rotated = orientation == "ROTATED"
        odesc = (f"제품 폭 {SE.fmt_num(item_w)}mm를 원판 {'길이 ' + SE.fmt_num(raw_l) if rotated else '폭 ' + SE.fmt_num(raw_w)}mm 방향에 배치"
                 + ("(원판을 돌려 가공)" if rotated else "") + _turn_note(p))
        return {"id": cid, "combo": mode, "orientation": orientation, "olabel": SHEET_ORIENT_LABEL[orientation], "odesc": odesc,
                "tag": p.get("tag") or "", "source": p.get("source"), "actual_loss": None,
                "kind": p.get("kind"), "variant": p.get("variant") or p.get("mode"),
                **metrics(p), "lb_sheets": p.get("lb_sheets"), "lb_text": _sheet_lb_text(p),
                "short_sheets": max(0, p["sheets"] - stock_sheets) if stock_sheets is not None else 0,
                "single_multi": p.get("kind") == "single_multi", "mixed_sheets": p.get("mixed_sheets"),
                **({"int_input": float(alloc["input"]), "int_production": float(alloc["production"]), "int_loss": float(alloc["loss"]),
                    "lots_used": [{"sourcetype": part["lot"]["sourcetype"], "sourceno": part["lot"]["sourceno"], "sourceline": part["lot"]["sourceline"],
                                   "use": part["use"], "qty": part["lot"]["qty"], "receiptdate": part["lot"].get("receiptdate")} for part in alloc.get("parts") or []]}
                   if alloc else {}),
                "pattern_lengths": [next((x["len"] for c in sp["columns"] for x in c["pieces"]), None) for sp in pats] if p.get("kind") == "single_multi" else None,
                "ncol": p.get("ncol"), "pattern_count": len(pats), "sheet_w": env["W"], "sheet_l": env["L"], "side_trim": side,
                "thickness": thick, "sg": sp["sg"], "coat": sp["coat"], "factor": env["f"], "len_allow": sp["allow"],
                "pattern": " / ".join(SE.sp_desc(sp) for sp in pats) if p.get("kind") == "single_multi" else SE.sp_desc(first),
                "sheet_patterns": [{"sheets": sp["sheets"], "desc": SE.sp_desc(sp),
                                    "columns": [{"cw": col["cw"], "orient": col["orient"], "pieces": [[x["id"], x["len"]] for x in col["pieces"]]}
                                                for col in sp["columns"]]} for sp in pats],
                "pieces": pieces}

    # 추천조합: A안 = 기본 방향 대표안, B안 = 90도 회전 대표안, C안~ = 과거 가공이력 (지금 절단방향)
    first_hist = hists[0] if hists else None
    cards, used_sources = [], set()
    for o in ("NORMAL", "ROTATED"):
        env, r = run(raw_w, raw_l, o, first_hist)
        if r.get("error"):
            result["bad"].append({"orientation": o, "label": ("A안 · " if o == "NORMAL" else "B안 · ") + SHEET_ORIENT_LABEL[o], "why": r["error"]})
            continue
        best = SE.orient_best(r, mode)
        if best:
            cards.append(plan_out(best, "A" if o == "NORMAL" else "B", o, env))
        if o != cur_orient:
            continue
        hist_plans = [p for p in r["all"] if SE.is_hist(p)][:1]
        for one in hists[1:]:
            hist_plans += [p for p in run(raw_w, raw_l, o, one)[1].get("all", []) if SE.is_hist(p)][:1]
        for hp in hist_plans:
            if hp is best or hp.get("source") in used_sources:
                continue
            used_sources.add(hp.get("source"))
            card = plan_out(hp, "CDE"[len([c for c in cards if c["id"] not in ("A", "B")])], o, env)
            card["actual_loss"] = next((h.get("actual_loss") for h in hists if h.get("source") == hp.get("source")), None)
            cards.append(card)
            if len(cards) >= 5:
                break
    cards.sort(key=lambda c: c["id"])
    used_sources |= {c["source"] for c in cards if c.get("source")}   # A·B 대표안이 가공이력 안일 수도 있다
    if cards:
        ab = sorted((c for c in cards if c["id"] in ("A", "B")), key=lambda c: (c["loss_weight"], c["sheets"]))
        (ab[0] if ab else cards[0])["recommended"] = True
    result["plans"] = cards
    for one in hists:
        if one.get("source") not in used_sources:
            result["warnings"].append(f"가공이력 {one.get('source') or ''}의 절단 패턴이 현재 원판·품목·절단방향에 맞지 않아 반영하지 못했습니다.")
    rec = next((c for c in cards if c.get("recommended")), None)
    if rec and rec["short_sheets"] > 0:
        result["warnings"].append(f"필요 원판 {rec['sheets']}매 중 현재고는 {stock_sheets}매입니다. {rec['short_sheets']}매는 매입이 필요합니다.")
    if not cards:
        why = str(result["bad"][0]["why"] or "").strip() if result["bad"] else ""
        # 카드에 쓰는 짧은 사유(…보다 큼 / 김 / 없음)를 안내 문장으로 바꾼다
        for short, polite in (("큼", "큽니다."), ("김", "깁니다."), ("없음", "없습니다.")):
            if why.endswith(short):
                why = why[: -len(short)] + polite
                break
        else:
            why = f"{why}." if why and not why.endswith(".") else why
        result["message"] = f"{why or '배치할 수 있는 조합이 없습니다.'} 원판 규격을 바꾸거나 다른 후보 원판을 선택해 주세요."
    return result


# ---------------------------------------------------------------- 분석 (①~④)
def analyze(companyid: str, keys: list, settings: dict | None = None, planno: str = "") -> dict:
    settings = settings or {}
    keys = [(str(o), int(n)) for o, n in keys]
    if not keys:
        raise ValueError("최적화할 품목을 선택해 주세요.")
    with _connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        lines = _load_lines(cur, companyid, keys=keys)
        if len(lines) != len(set(keys)):
            raise ValueError("선택한 품목을 찾을 수 없습니다. 다시 조회해 주세요.")
        order_map = {(x["orderid"], x["lineno"]): x for x in lines}
        lines = [order_map[k] for k in dict.fromkeys(keys)]  # 선택한 순서 유지 (첫 품목 = 기준)
        links = _linked_stock(cur, companyid, lines)
        lines = [_with_need(x, links.get(x["key"], [])) for x in lines]
        problems = [f"{x['orderid']}-{x['lineno']}: {', '.join(x['missing'])}" for x in lines if x["missing"]]
        if problems:
            return {"lines": lines, "summary": None, "candidates": [], "plans": [], "raw": None,
                    "message": "값이 빠진 품목이 있어 계산할 수 없습니다. " + " / ".join(problems[:5])}
        materials = {x["material"] for x in lines}
        if len(materials) > 1:
            raise ValueError("코일(길이 없음)과 시트(길이 있음)를 함께 계산할 수 없습니다.")
        base = lines[0]
        if any(not _same_size(x["thickness"], base["thickness"]) or str(x["itemname"]).strip().lower() != str(base["itemname"]).strip().lower()
               for x in lines):
            raise ValueError("같은 품명·두께의 품목끼리만 함께 계산할 수 있습니다.")
        material = base["material"]
        # 한 계획 = 한 창고 (연결 재고의 창고). 여러 창고면 함께 계산하지 않는다.
        warehouses = {(w["code"], w["name"]) for x in lines for w in x["warehouses"]}
        if len(warehouses) > 1:
            raise ValueError("같은 창고에서만 가공 최적화를 할 수 있습니다. 연결 재고의 창고가 다릅니다: "
                             + ", ".join(sorted(name or code for code, name in warehouses)))
        warehouse = next(iter(warehouses), None)
        settings = {**settings, "_warehouse": warehouse[0] if warehouse else None}
        stocks = _load_stocks(cur, companyid, lines, settings, planno, material)
    # 조합 계산은 CPU 작업 → 풀 연결을 반납한 뒤에 한다
    result = (_analyze_coil if material == "COIL" else _analyze_sheet)(stocks, lines, settings)
    # 연결 재고가 없으면 고른 원자재(현재고)의 창고가 계획 창고
    raw = result.get("raw")
    if not warehouse and raw and raw.get("kind") == "STOCK":
        warehouse = (raw.get("warehousecode"), raw.get("warehouse"))
    result["warehouse"] = {"code": warehouse[0], "name": warehouse[1]} if warehouse else None
    # 저장 때 화면이 돌려보내는 서명 (화면이 본 결과와 서버가 다시 계산한 결과가 같은지 비교)
    if raw:
        for one in result.get("plans") or []:
            one["signature"] = plan_signature(one, raw)
    unit = "kg" if material == "COIL" else "매"
    result["lines"] = lines
    result["material"] = material
    result["summary"] = {
        "buyers": sorted({x["buyer"] for x in lines if x["buyer"]}),
        "unit": unit,
        "order_amount": sum(x["order_amount"] for x in lines),
        "ready_amount": sum(x["ready_amount"] for x in lines),
        "need_amount": sum(x["need_amount"] for x in lines),
        "remainder_count": sum(1 for x in lines if x.get("remainder")),
        "raw_stock_amount": sum((c["weight"] if material == "COIL" else c["qty"]) or 0 for c in result["candidates"] if c["kind"] == "STOCK"),
        "ready": [s for x in lines for s in x["ready"]],
        "raw_stock": [c for c in result["candidates"] if c["kind"] == "STOCK"][:10],
    }
    result.setdefault("warnings", [])
    return result


# ---------------------------------------------------------------- 계획 저장 / 확정 / 취소
def _next_planno(cur, companyid: str) -> str:
    """그날 계획번호. 한 번 쓴 번호는 계획을 지워도 다시 쓰지 않는다 (ainumber01t · 기존 최댓값 뒤부터 이어서)."""
    prefix = datetime.now(ZoneInfo("Asia/Seoul")).strftime("PL%Y%m%d")
    cur.execute("SELECT COALESCE(MAX(CAST(SUBSTRING(planno FROM %s) AS INTEGER)), 0) AS last FROM aiplan01t WHERE companyid = %s AND planno ~ %s",
                (len(prefix) + 1, companyid, f"^{prefix}[0-9]{{5}}$"))
    row = cur.fetchone()
    current = row["last"] if isinstance(row, dict) else row[0]
    number = next_number(cur, companyid, f"AIPLAN:{prefix}", current)
    if number > 99999:
        raise ValueError("오늘 만들 수 있는 계획번호를 모두 썼습니다. 관리자에게 문의해 주세요.")
    return f"{prefix}{number:05d}"


def _plan_kg(plan: dict, kind: str):
    """저장할 투입 · 생산 · 로스: 배부값(int_*)이 있으면 그 값 (화면 · 재고가공등록과 같은 숫자), 없으면 이론값."""
    value = plan.get(f"int_{kind}")
    if value is None:
        value = plan.get({"input": "input_weight", "production": "production_weight", "loss": "loss_weight"}[kind])
    return _round(value, 3)


def _plan_yield(plan: dict):
    inp, out = plan.get("int_input") or plan.get("input_weight"), plan.get("int_production")
    if out is not None and inp:
        return _round(float(out) / float(inp) * 100, 2)
    return plan.get("yield_rate")


def plan_signature(plan: dict, raw: dict) -> dict:
    """화면 · 서버가 같은 계획인지 비교하는 값 (원자재 · 안 · 칼 배치/패턴 · 투입중량 · 원판 매수).
    화면은 analyze 결과에 붙은 plan['signature'] 를 그대로 돌려보낸다."""
    if plan.get("runs") is not None and plan.get("knives") is not None:   # 코일 슬리팅
        layout = " / ".join(",".join(f"{_w(p['width']):g}x{int(p['cuts'])}" for p in run.get("pieces") or []) for run in plan["runs"])
        weight = plan.get("input_weight")
    else:   # 시트 (원판 · 코일 길이 절단)
        layout = "|".join(f"{_w(p['width']):g}x{_w(p['length']):g}:{int(p.get('produced_qty') or 0)}" for p in plan.get("pieces") or [])
        weight = plan.get("int_input") if plan.get("int_input") is not None else plan.get("input_weight")
    return {"raw_id": raw.get("id"), "plan_id": plan.get("id"), "layout": layout, "input_weight": _round(weight, 3),
            "sheets": plan.get("sheets")}


def _ensure_same_plan(plan: dict, raw: dict, expect) -> None:
    """expect = 화면이 보고 있던 계획의 서명. 다르면 저장하지 않는다 (숫자 입력 직후 저장 · 그 사이 재고 변동)."""
    if not isinstance(expect, dict):
        return
    now = plan_signature(plan, raw)
    changed = []
    if expect.get("raw_id") and expect["raw_id"] != now["raw_id"]:
        changed.append("원자재")
    if expect.get("layout") is not None and str(expect["layout"]) != now["layout"]:
        changed.append("칼 배치 · 절단 패턴")
    if expect.get("input_weight") is not None and now["input_weight"] is not None \
            and abs(float(to_number(expect["input_weight"]) or 0) - now["input_weight"]) > 0.0005:
        changed.append("투입중량")
    if expect.get("sheets") is not None and now["sheets"] is not None and int(to_number(expect["sheets"]) or 0) != int(now["sheets"]):
        changed.append("원판 매수")
    if changed:
        raise ValueError(f"계산 결과가 변경되었습니다 ({' · '.join(changed)}). 변경된 결과를 확인한 후 다시 저장해 주세요.")


def save_plan(companyid: str, companyname: str, payload: dict, actor=None) -> dict:
    """payload: {planno?, status: DRAFT|CONFIRMED, keys, settings, plan_id}. 서버에서 다시 계산해 저장한다."""
    status = payload.get("status") or "DRAFT"
    if status not in ("DRAFT", "CONFIRMED"):
        raise ValueError("저장 구분(임시저장 · 계획 확정)이 올바르지 않습니다. 다시 저장해 주세요.")
    keys = [(str(k[0]), int(k[1])) for k in payload.get("keys") or []]
    planno = str(payload.get("planno") or "").strip()
    settings = payload.get("settings") or {}
    result = analyze(companyid, keys, settings, planno)
    if result.get("message") and not result.get("plans"):
        raise ValueError(result["message"])
    plan_id = str(payload.get("plan_id") or "").strip()
    plan = next((p for p in result["plans"] if p["id"] == plan_id), None) if plan_id else (result["plans"][0] if result["plans"] else None)
    raw = result["raw"]
    if not plan or not raw:
        raise ValueError("화면에서 고른 추천조합(안)이 다시 계산한 결과에 없습니다. 다시 계산된 결과를 확인한 뒤 저장해 주세요.")
    # 화면에서 고른 원자재 · 안이 서버가 다시 계산한 결과와 같아야 저장한다 (그 사이 재고가 다른 계획에 잡히거나 값이 바뀌면 말없이 바꾸지 않음)
    wanted_raw = str(settings.get("raw_id") or "").strip()
    if wanted_raw and raw.get("id") != wanted_raw:
        raise ValueError("선택한 원자재의 재고가 바뀌었습니다. 다시 계산된 후보를 확인한 뒤 저장해 주세요.")
    if status == "CONFIRMED" and not isinstance(payload.get("expect"), dict):
        raise ValueError("화면의 계산 결과 정보가 없습니다. 화면을 새로 고친 뒤 다시 확정해 주세요.")
    _ensure_same_plan(plan, raw, payload.get("expect"))
    material = result["material"]
    # 확정은 담은 품목이 모두 이 계획에서 생산될 때만 (생산 안 되는 품목까지 '계획확정' 되지 않게)
    if material == "COIL":
        made = {p["width"] for p in plan["pieces"] if not p["extra"] and p["knives"] > 0}
        unmade = [f"{x['orderid']}-{x['lineno']}" for x in result["lines"] if _w(x["width"]) not in made]
    else:
        made = {(p["orderid"], p["lineno"]) for p in plan["pieces"] if not p.get("extra") and p["produced_qty"] > 0}
        unmade = [f"{x['orderid']}-{x['lineno']}" for x in result["lines"] if (x["orderid"], x["lineno"]) not in made]
    # 현재고 원판 계획: 계획 창고의 같은 규격 로트를 입고 순으로 쓴다 (재고 매수 안에서만 확정)
    sheet_lots = plan.get("lots_used") if material == "SHEET" and raw["kind"] == "STOCK" and not plan.get("coil") else None
    if (status == "CONFIRMED" and material == "SHEET" and raw["kind"] == "STOCK" and not plan.get("coil")
            and (not sheet_lots or int(plan.get("sheets") or 0) > int(raw.get("wh_qty") or raw.get("qty") or 0))):
        wh_label = raw.get('wh_name') or raw.get('warehouse') or ''
        raise ValueError(f"필요 원판 {int(plan.get('sheets') or 0)}매가 현재고 {int(raw.get('wh_qty') or raw.get('qty') or 0)}매"
                         f"{f'({wh_label})' if wh_label else ''}보다 많아 확정할 수 없습니다. "
                         "재고가 충분한 원판을 고르거나 신규 매입 후보로 계획해 주세요.")
    if status == "CONFIRMED" and unmade:
        raise ValueError("이 조합으로 생산되지 않는 품목이 있어 확정할 수 없습니다: " + ", ".join(unmade[:5])
                         + ". 조합(혼합·등분)을 바꾸거나 품목을 빼고 따로 계획해 주세요.")
    with _connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"ai-plan:{companyid}",))
        if status == "CONFIRMED" and raw["kind"] == "STOCK":
            # 재고 저장들(매출 · 매입 · 이동 · 가공 · 반품 · 기초재고)과 같은 회사 재고 잠금 (그쪽은 이 잠금을 잡은 뒤 '계획 연결'을 검사한다).
            # 이 잠금이 없으면 그쪽 검사를 통과한 직후 계획이 확정되고, 그쪽이 같은 재고를 써 버려 빈 재고에 계획이 남는다.
            # 잠금 순서: ai-plan → stand-stock → 재고 행 (재고 저장 쪽은 ai-plan 을 잡지 않으므로 교착 없음)
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"stand-stock:{companyid}",))
            # 확정이 쓰는 재고 줄을 먼저 잠그고(정렬 순서 · 재고 저장들과 같은 순서) 지금 남은 양을 다시 본다.
            # 잠그지 않으면 같은 순간의 매입반품 · 매출 · 가공이 '계획 연결 없음'으로 통과해, 반품되거나 비어 버린 재고에 계획이 확정될 수 있다.
            uses = {}
            for lot in (sheet_lots or [{"sourcetype": raw["sourcetype"], "sourceno": raw["sourceno"], "sourceline": raw["sourceline"], "use": None}]):
                key = (str(lot["sourcetype"]), str(lot["sourceno"]), int(lot["sourceline"]))
                uses[key] = uses.get(key, 0) + (float(lot["use"]) if lot.get("use") is not None else 0)
            ordered = sorted(uses)
            cur.execute("""SELECT sourcetype, sourceno, sourceline, qty, weight FROM currentstock01t
                           WHERE companyid = %s AND (sourcetype, sourceno, sourceline) IN (SELECT * FROM unnest(%s::varchar[], %s::varchar[], %s::integer[]))
                           ORDER BY sourcetype, sourceno, sourceline FOR UPDATE""",
                        (companyid, [k[0] for k in ordered], [k[1] for k in ordered], [k[2] for k in ordered]))
            now = {(r["sourcetype"], r["sourceno"], int(r["sourceline"])): r for r in cur.fetchall()}
            for key in ordered:
                lot_now = now.get(key)
                if not lot_now or (float(lot_now["qty"] or 0) <= 0 and float(lot_now["weight"] or 0) <= 0):
                    raise ValueError(f"선택한 원자재 재고({key[1]}-{key[2]})가 없습니다 (출고 · 반품 · 재고이동). 다시 계산한 후 저장해 주세요.")
                if sheet_lots and uses[key] > float(lot_now["qty"] or 0) + 1e-6:
                    raise ValueError(f"원판 재고({key[1]}-{key[2]})가 부족합니다 (현재 {int(float(lot_now['qty'] or 0))}매 · 필요 {int(uses[key])}매). "
                                     "다시 계산한 후 저장해 주세요.")
            if not sheet_lots:
                lot_now = now[ordered[0]]
                need = float(plan.get("int_input") if plan.get("coil") and plan.get("int_input") is not None else plan.get("input_weight") or 0)
                if need > float(lot_now["weight"] or 0) + 0.0005:
                    raise ValueError(f"선택한 원자재 재고가 부족합니다 (현재 {_kg_text(lot_now['weight'])}kg · 필요 {_kg_text(need)}kg). "
                                     "다시 계산한 후 저장해 주세요.")
            # 승인 통제: 매출 승인요청에 예약된 재고로는 계획을 확정할 수 없다 (재고 선택창과 같은 규칙)
            with conn.cursor() as plain:
                reservation_module.ensure_keys_not_reserved(plain, companyid, ordered, "확정")
            # 아직 계획되지 않은 다른 주문에 연결된 재고로는 확정하지 않는다 (확정해도 재고가공등록이 막힘).
            # 후보 계산(_reserved_sql)은 잠금 밖이라, 계산과 확정 사이에 연결된 경우를 여기서 다시 본다
            # (주문서 관리의 재고 연결도 같은 회사 잠금을 잡으므로 이 확인과 연결이 엇갈리지 않는다)
            own_orders, own_lines = [k[0] for k in keys], [k[1] for k in keys]
            cur.execute(f"""SELECT s.sourceno, s.sourceline, {other_order_links_sql('s', '%s', '%s')} AS other_orders
                              FROM currentstock01t s
                             WHERE s.companyid = %s
                               AND (s.sourcetype, s.sourceno, s.sourceline) IN (SELECT * FROM unnest(%s::varchar[], %s::varchar[], %s::integer[]))
                             ORDER BY s.sourcetype, s.sourceno, s.sourceline""",
                        (own_orders, own_lines, own_orders, own_lines, companyid,
                         [k[0] for k in ordered], [k[1] for k in ordered], [k[2] for k in ordered]))
            linked_elsewhere = [r for r in cur.fetchall() if r["other_orders"]]
            if linked_elsewhere:
                first_row = linked_elsewhere[0]
                raise ValueError(f"선택한 원자재({first_row['sourceno']}-{first_row['sourceline']})가 아직 계획되지 않은 다른 주문"
                                 f"({first_row['other_orders']})에 연결되어 있어 확정할 수 없습니다. "
                                 "주문서 관리에서 그 주문의 재고 연결을 해제하거나, 그 주문 품목도 함께 담아 계획해 주세요.")
        first = None   # 임시저장 수정: 처음 작성자 · 작성 시각은 그대로 둔다
        if planno:
            cur.execute("SELECT status, created_at, created_by FROM aiplan01t WHERE companyid = %s AND planno = %s FOR UPDATE", (companyid, planno))
            row = cur.fetchone()
            if not row:
                raise ValueError("계획을 찾을 수 없습니다. 다시 조회해 주세요.")
            if row["status"] != "DRAFT":
                raise ValueError("임시저장 상태의 계획만 수정할 수 있습니다.")
            first = row
        lines = _load_lines(cur, companyid, keys=keys)
        bad = [f"{x['orderid']}-{x['lineno']}" for x in lines if x["optimize_status"] != "WAITING"]
        if bad:
            raise ValueError("최적화 대기 상태가 아닌 품목이 있습니다: " + ", ".join(bad[:5]))
        cur.execute("""SELECT DISTINCT p2.orderid, p2.orderlineno, p1.planno FROM aiplan02t p2
                       JOIN aiplan01t p1 ON p1.companyid = p2.companyid AND p1.planno = p2.planno
                       WHERE p2.companyid = %s AND p1.status IN ('DRAFT', 'CONFIRMED') AND p1.planno <> %s
                         AND (p2.orderid, p2.orderlineno) IN (SELECT * FROM unnest(%s::varchar[], %s::integer[]))""",
                    (companyid, planno, [k[0] for k in keys], [k[1] for k in keys]))
        taken = cur.fetchall()
        if taken:
            raise ValueError("다른 계획에 이미 들어 있는 품목이 있습니다: " + ", ".join(f"{r['orderid']}-{r['orderlineno']}({r['planno']})" for r in taken[:5]))
        if raw["kind"] == "STOCK":
            if material == "COIL":
                # 코일: 다른 확정 계획이 아직 잡아 둔 가공중량 + 이번 가공중량 ≤ 현재고 중량이면 함께 쓸 수 있다
                cur.execute(f"""SELECT s.weight, {plan_outstanding_sql('s', '%s')} AS used,
                                       (SELECT string_agg(planno, ', ') FROM aiplan01t pl WHERE pl.companyid = s.companyid
                                           AND pl.status = 'CONFIRMED' AND pl.rawkind = 'STOCK' AND pl.planno <> %s
                                           AND pl.stocksourcetype = s.sourcetype AND pl.stocksourceno = s.sourceno
                                           AND pl.stocksourceline = s.sourceline) AS plans
                                  FROM currentstock01t s
                                 WHERE s.companyid = %s AND s.sourcetype = %s AND s.sourceno = %s AND s.sourceline = %s""",
                            (planno, planno, companyid, raw["sourcetype"], raw["sourceno"], raw["sourceline"]))
                found = cur.fetchone()
                if not found:
                    raise ValueError("선택한 원자재 재고를 찾을 수 없습니다.")
                if float(found["used"] or 0) + float(plan.get("input_weight") or 0) > float(found["weight"] or 0) + 0.0005:
                    raise ValueError(f"선택한 원자재 중 {_kg_text(found['used'])}kg이 다른 계획({found['plans']})에 배정되어 있습니다 "
                                     f"(잔여 {_kg_text(max(0.0, float(found['weight']) - float(found['used'])))}kg · 가공중량 부족). 다시 계산한 후 저장해 주세요.")
            elif plan.get("coil"):
                # 시트 '코일 길이 절단': 코일 슬리팅 확정 계획이 잡아 둔 중량 + 이번 가공중량 ≤ 코일 현재고
                cur.execute(f"""SELECT s.weight, {plan_outstanding_sql('s', '%s')} AS used
                                  FROM currentstock01t s
                                 WHERE s.companyid = %s AND s.sourcetype = %s AND s.sourceno = %s AND s.sourceline = %s""",
                            (planno, companyid, raw["sourcetype"], raw["sourceno"], raw["sourceline"]))
                found = cur.fetchone()
                if not found:
                    raise ValueError("선택한 원자재 재고를 찾을 수 없습니다.")
                need = float(plan.get("int_input") if plan.get("int_input") is not None else plan.get("input_weight") or 0)
                if float(found["used"] or 0) > 0 and float(found["used"]) + need > float(found["weight"] or 0) + 0.0005:
                    raise ValueError(f"선택한 코일 중 {_kg_text(found['used'])}kg이 다른 계획에 배정되어 있습니다 "
                                     f"(잔여 {_kg_text(max(0.0, float(found['weight']) - float(found['used'])))}kg · 가공중량 부족). 다시 계산한 후 저장해 주세요.")
            if sheet_lots:
                # 쓰는 로트가 다른 확정 계획(대표 로트 또는 로트 목록)에 잡혀 있으면 확정 불가
                cur.execute("""SELECT string_agg(DISTINCT pl.planno, ', ') AS plans
                                 FROM aiplan01t pl
                                 LEFT JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(pl.pattern->'lots') = 'array' THEN pl.pattern->'lots' ELSE '[]'::jsonb END) lot ON TRUE
                                WHERE pl.companyid = %s AND pl.status = 'CONFIRMED' AND pl.rawkind = 'STOCK' AND pl.planno <> %s
                                  AND ((pl.stocksourcetype, pl.stocksourceno, pl.stocksourceline) IN (SELECT * FROM unnest(%s::varchar[], %s::varchar[], %s::integer[]))
                                       OR (lot->>'sourcetype', lot->>'sourceno', (lot->>'sourceline')::integer) IN (SELECT * FROM unnest(%s::varchar[], %s::varchar[], %s::integer[])))""",
                            (companyid, planno, *([[x["sourcetype"] for x in sheet_lots], [x["sourceno"] for x in sheet_lots], [int(x["sourceline"]) for x in sheet_lots]] * 2)))
                busy = cur.fetchone()
                if busy and busy["plans"]:
                    raise ValueError(f"선택한 원판 로트가 다른 계획({busy['plans']})에 배정되어 있습니다. 다시 계산한 후 저장해 주세요.")
            cur.execute("""SELECT string_agg(planno, ', ') AS plans, COALESCE(SUM(rawweight), 0) AS used_weight, COALESCE(SUM(rawsheets), 0) AS used_sheets
                             FROM aiplan01t WHERE companyid = %s AND status = 'CONFIRMED' AND rawkind = 'STOCK' AND materialtype = 'SHEET'
                             AND stocksourcetype = %s AND stocksourceno = %s AND stocksourceline = %s AND planno <> %s""",
                        (companyid, raw["sourcetype"], raw["sourceno"], raw["sourceline"], planno))
            other = cur.fetchone()
            if other and other["plans"] and (material == "COIL" or plan.get("coil")):
                # 시트 계획이 잡은 원자재는 줄(로트 · 코일) 단위로 잠긴다 → 같은 줄로 다른 계획 확정 불가
                raise ValueError(f"선택한 원자재가 다른 계획({other['plans']})에 배정되어 있습니다. 해당 계획을 재고가공등록하거나 취소한 후 다시 계산해 주세요.")
            if material == "SHEET" and other and other["plans"]:
                # 공유 재고(여러 주문 품목에 연결)는 배분량만큼 여러 계획이 나눠 쓸 수 있다 · 그 밖에는 한 계획만
                cur.execute("SELECT weight, qty FROM currentstock01t WHERE companyid = %s AND sourcetype = %s AND sourceno = %s AND sourceline = %s",
                            (companyid, raw["sourcetype"], raw["sourceno"], raw["sourceline"]))
                stock = cur.fetchone() or {"weight": 0, "qty": 0}
                shared = stock_shares(cur, companyid, {(raw["sourcetype"], raw["sourceno"], int(raw["sourceline"]))})
                is_shared = any(v["count"] > 1 for v in shared.values())
                if material == "COIL":
                    over = float(other["used_weight"] or 0) + float(raw.get("raw_weight") or 0) > float(stock["weight"] or 0) + 0.05
                else:
                    over = float(other["used_sheets"] or 0) + float(plan.get("sheets") or 0) > float(stock["qty"] or 0) + 1e-6
                if not is_shared or over:
                    raise ValueError(f"선택한 원자재가 다른 계획({other['plans']})에 배정되어 있습니다."
                                     + (" 계획별 투입량 합계가 재고량을 초과합니다." if is_shared else " 다시 계산한 후 저장해 주세요."))
        if not planno:
            planno = _next_planno(cur, companyid)
        header = {
            "materialtype": material, "status": status, "rawkind": raw["kind"],
            # 원판 여러 로트 계획은 첫 로트가 대표 (나머지는 pattern.lots)
            "stocksourcetype": (sheet_lots[0]["sourcetype"] if sheet_lots else raw.get("sourcetype")) if raw["kind"] == "STOCK" else None,
            "stocksourceno": (sheet_lots[0]["sourceno"] if sheet_lots else raw.get("sourceno")) if raw["kind"] == "STOCK" else None,
            "stocksourceline": (sheet_lots[0]["sourceline"] if sheet_lots else raw.get("sourceline")) if raw["kind"] == "STOCK" else None,
            "itemname": raw.get("itemname"), "steelgrade": raw.get("steelgrade"), "surface": raw.get("surface"),
            "thickness": raw.get("thickness"),
            "width": raw.get("raw_width"), "length": raw.get("raw_length") if material == "SHEET" else None,
            "rawweight": raw.get("raw_weight") if material == "COIL" else _plan_kg(plan, "input"),
            "rawsheets": plan.get("sheets") if material == "SHEET" else None,
            "trimloss": result.get("trimloss") if material == "COIL" else result.get("side_trim"),   # 시트 = 폭 여유(mm)
            "processmode": raw.get("processmode") if material == "COIL" else None,
            "combo": plan.get("combo"), "orientation": plan.get("orientation") if material == "SHEET" else None,
            # 중량 = 화면(④ 결과 · 계산 보기)과 재고가공등록 초안이 쓰는 배부값 (코일: 차수 배부 합 · 시트 현재고: 실제 로트 중량)
            "inputweight": _plan_kg(plan, "input"), "productweight": _plan_kg(plan, "production"),
            "lossweight": _plan_kg(plan, "loss"), "yieldrate": _plan_yield(plan),
            "pattern": json.dumps({"plan": plan, "settings": settings, "keys": keys, "raw_id": raw.get("id"),
                                   **({"lots": sheet_lots} if sheet_lots else {})}, ensure_ascii=False, default=str),
            "description": payload.get("description") or None,
        }
        cur.execute("DELETE FROM aiplan01t WHERE companyid = %s AND planno = %s", (companyid, planno))
        if first:   # 수정: 처음 작성 정보 유지 + 수정자 · 수정 시각 기록
            header.update({"created_at": first["created_at"], "created_by": first["created_by"],
                           "updated_at": datetime.now(ZoneInfo("Asia/Seoul")), "updated_by": actor or None})
        else:
            header["created_by"] = actor or None
        cols = list(header)
        cur.execute(f"""INSERT INTO aiplan01t (companyid, companyname, planno, {', '.join(cols)})
                        VALUES (%s, %s, %s, {', '.join(['%s'] * len(cols))})""",
                    (companyid, companyname, planno, *[header[c] for c in cols]))
        lineno = 0
        line_by_key = {(x["orderid"], x["lineno"]): x for x in result["lines"]}
        if material == "COIL":
            # 폭별 생산중량을 주문 품목에 나눈다: 중량 주문 먼저 (필요중량까지), '나머지' 주문이 남은 중량 전부.
            remaining = {p["width"]: p.get("int_produced", p["produced_weight"]) for p in plan["pieces"]}   # 배부값 (화면 · 재고가공등록과 같음)
            given = {}
            for k in sorted(keys, key=lambda key: 1 if line_by_key[key].get("remainder") else 0):
                x = line_by_key[k]
                left = remaining.get(_w(x["width"]), 0)
                give = left if x.get("remainder") else min(left, x["need_amount"])
                remaining[_w(x["width"])] = left - give
                given[k] = give
            for k in keys:
                x = line_by_key[k]
                cuts = next((p["cuts"] for p in plan["pieces"] if p["width"] == _w(x["width"])), 0)
                lineno += 1
                cur.execute("""INSERT INTO aiplan02t (companyid, companyname, planno, lineno, linekind, orderid, orderlineno,
                               width, length, cuts, readyweight, plannedweight) VALUES (%s,%s,%s,%s,'ORDER',%s,%s,%s,%s,%s,%s,%s)""",
                            (companyid, companyname, planno, lineno, x["orderid"], x["lineno"], x["width"], None, cuts,
                             x["ready_amount"], _round(given[k], 3)))
            for p in plan["pieces"]:
                if (p["extra"] and p["knives"] > 0) or remaining.get(p["width"], 0) > 0.0005:
                    lineno += 1
                    cur.execute("""INSERT INTO aiplan02t (companyid, companyname, planno, lineno, linekind, width, cuts, plannedweight)
                                   VALUES (%s,%s,%s,%s,'EXTRA',%s,%s,%s)""",
                                (companyid, companyname, planno, lineno, p["width"], p["cuts"], _round(remaining.get(p["width"], p["produced_weight"]), 3)))
        else:
            pieces = {(p["orderid"], p["lineno"]): p for p in plan["pieces"] if not p.get("extra")}
            for k in keys:
                x = line_by_key[k]
                p = pieces.get(k)
                lineno += 1
                cur.execute("""INSERT INTO aiplan02t (companyid, companyname, planno, lineno, linekind, orderid, orderlineno,
                               width, length, cuts, readyweight, plannedqty) VALUES (%s,%s,%s,%s,'ORDER',%s,%s,%s,%s,%s,%s,%s)""",
                            (companyid, companyname, planno, lineno, x["orderid"], x["lineno"], x["width"], x["length"],
                             p["per_sheet"] if p else 0, x["ready_amount"], p["produced_qty"] if p else 0))
            for p in plan["pieces"]:
                if p.get("extra") and p["produced_qty"] > 0:
                    lineno += 1
                    cur.execute("""INSERT INTO aiplan02t (companyid, companyname, planno, lineno, linekind, width, length, cuts, plannedqty)
                                   VALUES (%s,%s,%s,%s,'EXTRA',%s,%s,%s,%s)""",
                                (companyid, companyname, planno, lineno, p["width"], p["length"], p["per_sheet"], p["produced_qty"]))
        if status == "CONFIRMED":
            cur.execute("""UPDATE aiorder02t SET optimize_status = 'PLANNED', updated_at = CURRENT_TIMESTAMP, updated_by = COALESCE(%s, updated_by)
                           WHERE companyid = %s AND (orderid, lineno) IN (SELECT * FROM unnest(%s::varchar[], %s::integer[]))""",
                        (actor or None, companyid, [k[0] for k in keys], [k[1] for k in keys]))
        conn.commit()
    return {"planno": planno, "status": status}


def list_plans(companyid: str, status: str = "OPEN") -> dict:
    # OPEN = 계획 불러오기 목록 (취소된 계획만 뺀다 · 가공완료도 조회용으로 보여 준다)
    statuses = {"OPEN": ["DRAFT", "CONFIRMED", "DONE"], "DRAFT": ["DRAFT"], "CONFIRMED": ["CONFIRMED"], "DONE": ["DONE"],
                "ALL": list(PLAN_STATUSES)}.get(status, ["DRAFT", "CONFIRMED", "DONE"])
    with _connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("""
            SELECT p.planno, p.materialtype, p.status, p.rawkind, p.itemname, p.thickness, p.width, p.length, p.rawweight, p.rawsheets,
                   p.combo, p.yieldrate, p.inputweight, p.lossweight, p.created_at, p.updated_at,
                   COALESCE((SELECT u.username FROM user01t u WHERE u.email = p.created_by ORDER BY (u.companyid = p.companyid) DESC, u.companyid LIMIT 1), p.created_by) AS created_by,
                   (SELECT string_agg(DISTINCT d.orderid || '-' || d.orderlineno, ', ') FROM aiplan02t d
                     WHERE d.companyid = p.companyid AND d.planno = p.planno AND d.linekind = 'ORDER') AS lines
            FROM aiplan01t p WHERE p.companyid = %s AND p.status = ANY(%s)
            ORDER BY p.created_at DESC LIMIT 200
        """, (companyid, statuses))
        rows = [{k: (float(v) if isinstance(v, Decimal) else v) for k, v in row.items()} for row in cur.fetchall()]
        issues = draft_stock_issues(cur, companyid, [r["planno"] for r in rows if r["status"] == "DRAFT" and r["rawkind"] == "STOCK"])
    for row in rows:
        row["stock_issue"] = issues.get(row["planno"])
    return {"items": rows}


def draft_stock_issues(cur, companyid: str, plannos: list[str]) -> dict:
    """임시저장(재고 원자재) 계획마다 저장한 뒤 원자재 재고가 변경되었는지 → {planno: '재고 없음' | '재고 부족' | '계획확정 PL…' | '재고 변경'}.
    임시저장은 재고를 잡지 않으므로 그 사이 출고 · 재고이동 · 가공 · 반품 · 다른 계획 확정이 생길 수 있다 → 목록 · 불러오기에서 알린다.
    (확정할 때는 서버가 다시 계산하고 재고를 잠가 확인하므로, 여기서는 알림용)"""
    if not plannos:
        return {}
    cur.execute("""SELECT planno, materialtype, stocksourcetype, stocksourceno, stocksourceline, rawweight, rawsheets, inputweight, pattern
                     FROM aiplan01t WHERE companyid = %s AND planno = ANY(%s) AND status = 'DRAFT' AND rawkind = 'STOCK'""",
                (companyid, list(plannos)))
    plans = cur.fetchall()
    wanted, per_plan = set(), {}
    for p in plans:
        pattern = p["pattern"] if isinstance(p["pattern"], dict) else json.loads(p["pattern"] or "{}")
        lots = pattern.get("lots") or []
        if lots:   # 원판 여러 로트: 저장 때 로트 매수(qty) · 쓰는 매수(use)
            uses = [((str(l["sourcetype"]), str(l["sourceno"]), int(l["sourceline"])), float(l.get("use") or 0), l.get("qty")) for l in lots]
        elif p["stocksourceno"]:
            uses = [((p["stocksourcetype"], p["stocksourceno"], int(p["stocksourceline"])), None, None)]
        else:
            continue
        per_plan[p["planno"]] = (p, uses)
        wanted.update(key for key, *_ in uses)
    if not wanted:
        return {}
    keys = sorted(wanted)
    cur.execute(f"""SELECT s.sourcetype, s.sourceno, s.sourceline, s.qty, s.weight, {linked_orders_sql('s')} AS linked
                      FROM currentstock01t s
                     WHERE s.companyid = %s AND (s.sourcetype, s.sourceno, s.sourceline) IN (SELECT * FROM unnest(%s::varchar[], %s::varchar[], %s::integer[]))""",
                (companyid, [k[0] for k in keys], [k[1] for k in keys], [k[2] for k in keys]))
    now = {(r["sourcetype"], r["sourceno"], int(r["sourceline"])): r for r in cur.fetchall()}
    issues = {}
    for planno, (p, uses) in per_plan.items():
        issue = None
        for key, use, saved_qty in uses:
            lot = now.get(key)
            if not lot or (float(lot["qty"] or 0) <= 0 and float(lot["weight"] or 0) <= 0):
                issue = "재고 없음"
                break
            if lot["linked"]:
                issue = link_label(lot["linked"])
                break
            if use is not None and use > float(lot["qty"] or 0) + 1e-6:
                issue = "재고 부족"
                break
            if use is not None and saved_qty is not None and abs(float(saved_qty) - float(lot["qty"] or 0)) > 1e-6:
                issue = issue or "재고 변경"
        if not issue and uses[0][1] is None:   # 코일 · 코일 길이 절단(로트 목록 없음): 중량으로 본다
            lot = now[uses[0][0]]
            need = float(p["inputweight"] or 0)
            if need > float(lot["weight"] or 0) + 0.0005:
                issue = "재고 부족"
            elif p["materialtype"] == "COIL" and p["rawweight"] is not None and abs(float(p["rawweight"]) - float(lot["weight"] or 0)) > 0.0005:
                issue = "재고 변경"
        if issue:
            issues[planno] = issue
    return issues


def get_plan(companyid: str, planno: str) -> dict | None:
    with _connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT * FROM aiplan01t WHERE companyid = %s AND planno = %s", (companyid, planno))
        head = cur.fetchone()
        if not head:
            return None
        cur.execute("SELECT * FROM aiplan02t WHERE companyid = %s AND planno = %s ORDER BY lineno", (companyid, planno))
        lines = cur.fetchall()
    clean = lambda row: {k: (float(v) if isinstance(v, Decimal) else v) for k, v in row.items()}
    head = clean(head)
    pattern = head.get("pattern")
    head["pattern"] = json.loads(pattern) if isinstance(pattern, str) else pattern
    if head.get("status") == "DRAFT" and head.get("rawkind") == "STOCK":
        with _connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            head["stock_issue"] = draft_stock_issues(cur, companyid, [planno]).get(planno)
    return {"header": head, "lines": [clean(x) for x in lines]}


def cancel_plan(companyid: str, planno: str, actor=None) -> bool:
    """임시저장 계획은 삭제, 확정 계획은 취소(품목은 최적화 대기로)."""
    with _connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT status FROM aiplan01t WHERE companyid = %s AND planno = %s FOR UPDATE", (companyid, planno))
        row = cur.fetchone()
        if not row:
            return False
        cur.execute("SELECT string_agg(processno, ', ' ORDER BY processno) AS nos, COUNT(*) AS cnt FROM process01t WHERE companyid = %s AND planno = %s",
                    (companyid, planno))
        registered = cur.fetchone() or {}
        nos = [x for x in str(registered.get("nos") or "").split(", ") if x]
        docs = f"{nos[0]}{f' 외 {len(nos) - 1}건' if len(nos) > 1 else ''}" if nos else ""
        if row["status"] == "CANCELLED":
            raise ValueError("이미 취소된 계획입니다.")
        if row["status"] == "DONE" or nos:
            # 짧게: 무엇 때문에 · 무엇을 하면 되는지
            reason = "가공완료된 계획이라" if row["status"] == "DONE" else "가공등록된 차수가 있어"
            raise ValueError(f"{reason} 취소할 수 없습니다."
                             + (f" 재고가공등록에서 {josa(docs, '을를')} 먼저 삭제해 주세요." if docs else ""))
        if row["status"] == "CONFIRMED":
            cur.execute("""UPDATE aiorder02t d SET optimize_status = 'WAITING', updated_at = CURRENT_TIMESTAMP, updated_by = COALESCE(%s, d.updated_by)
                           FROM aiplan02t p WHERE p.companyid = %s AND p.planno = %s AND p.linekind = 'ORDER'
                             AND d.companyid = p.companyid AND d.orderid = p.orderid AND d.lineno = p.orderlineno
                             AND d.optimize_status = 'PLANNED'""", (actor or None, companyid, planno))
            cur.execute("UPDATE aiplan01t SET status = 'CANCELLED', updated_at = CURRENT_TIMESTAMP, updated_by = %s WHERE companyid = %s AND planno = %s",
                        (actor or None, companyid, planno))
        else:
            cur.execute("DELETE FROM aiplan01t WHERE companyid = %s AND planno = %s", (companyid, planno))
        conn.commit()
    return True


# ---------------------------------------------------------------- 이력 (② 과거 매입이력 · ④ 과거 가공이력 · ④ 가공 후보 = 매출이력)
HISTORY_KINDS = ("purchase", "sales", "processing")


def _history_filter_sql(alias: str, warehouse_col: str, filters: dict, params: dict) -> str:
    """이력 창 조회조건 (재고매칭과 같은 항목). 입력한 것만 · 값은 모두 바인딩 파라미터.
    name_exact: 품명 일치(대소문자 · 앞뒤 공백 무시) · 제품명 · 강종 · 표면 · 창고는 포함 검색 · 두께는 범위 · 폭 · 길이는 일치."""
    parts = []
    text = lambda key: str(filters.get(key) or "").strip()
    if filters.get("name_exact") and str(filters.get("itemname") or "").strip():
        parts.append(f"UPPER(BTRIM({alias}.itemname)) = UPPER(%(exact_name)s)")
        params["exact_name"] = str(filters["itemname"]).strip()
    for key, sql in (("productname", f"COALESCE({alias}.productname, '') ILIKE %(f_productname)s"),
                     ("steelgrade", f"(COALESCE({alias}.materialname, '') ILIKE %(f_steelgrade)s OR COALESCE({alias}.materialcode, '') ILIKE %(f_steelgrade)s)"),
                     ("surface", f"(COALESCE({alias}.surfacename, '') ILIKE %(f_surface)s OR COALESCE({alias}.surfacecode, '') ILIKE %(f_surface)s)"),
                     ("warehouse", f"COALESCE({warehouse_col}, '') ILIKE %(f_warehouse)s")):
        if text(key):
            parts.append(sql)
            params[f"f_{key}"] = f"%{text(key)}%"
    for key, sql in (("thickness_from", f"{alias}.thickness >= %(f_thickness_from)s"), ("thickness_to", f"{alias}.thickness <= %(f_thickness_to)s"),
                     ("width", f"{alias}.width = %(f_width)s"), ("length", f"COALESCE({alias}.length, 0) = %(f_length)s")):
        if filters.get(key) is not None:
            parts.append(sql)
            params[f"f_{key}"] = filters[key]
    return "".join(f" AND {p}" for p in parts)


def history(companyid: str, kind: str, material: str, itemname: str = "", months: int = 0, q: str = "", limit: int = 200,
            filters: dict | None = None) -> dict:
    """같은 품명의 과거 기록. 적합 여부(두께·폭)는 화면이 현재 ③ 값으로 판단하고, 적용 후 서버가 다시 검증한다.

    purchase   : 입고(Inbound01t/02t) 한 줄 = 매입한 원자재 규격 → ② 신규 후보
    sales      : 출고(Outbound01t/02t) 한 줄 = 출고한 제품 규격 → ④ 가공 후보 폭(코일) / 길이(시트)
    processing : 가공등록(Process01t/02t) 원자재(SOURCE) 1줄 + 그 바로 아래 제품(PRODUCT) = 실제 칼 배치 → ④ 추천조합
    """
    if kind not in HISTORY_KINDS:
        raise ValueError("이력 종류를 확인해 주세요.")
    material = "SHEET" if material == "SHEET" else "COIL"
    params = {"companyid": companyid, "name": f"%{str(itemname or '').strip()}%", "months": max(0, int(months or 0)),
              "q": f"%{str(q or '').strip()}%", "limit": max(1, min(500, int(limit)))}
    has_q = bool(str(q or "").strip())
    filters = {**(filters or {}), "itemname": itemname}
    if filters.get("name_exact") and str(itemname or "").strip():
        params["name"] = "%"   # 품명 일치 검색은 아래 조건으로 (포함 검색 끔)
    length_sql = "COALESCE({a}.length, 0) = 0" if material == "COIL" else "COALESCE({a}.length, 0) > 0"
    with _connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        if kind in ("purchase", "sales"):
            head, body = ("inbound01t", "inbound02t") if kind == "purchase" else ("outbound01t", "outbound02t")
            # 반품한 양은 뺀다 (전량 반품된 줄은 이력에서 빠진다): 매입 = 매입반품, 출고 = 매출반품
            returns = "inboundreturn02t" if kind == "purchase" else "outboundreturn02t"
            inout_sql = f"""
                SELECT '{'입고' if kind == 'purchase' else '출고'}' AS origin, h.receiptno, d.lineno, h.receptdate, h.customname, d.itemname, d.materialname, d.surfacename,
                       d.thickness, d.width, COALESCE(d.length, 0) AS length, d.qty - COALESCE(rt.qty, 0) AS qty,
                       d.weight - COALESCE(rt.weight, 0) AS weight, d.unit, d.unitprice, d.warehousecodename
                FROM {body} d JOIN {head} h ON h.companyid = d.companyid AND h.receiptno = d.receiptno
                LEFT JOIN LATERAL (SELECT SUM(x.qty) AS qty, SUM(x.weight) AS weight FROM {returns} x
                                   WHERE x.companyid = d.companyid AND x.orgreceiptno = d.receiptno AND x.orglineno = d.lineno) rt ON TRUE
                WHERE d.companyid = %(companyid)s AND d.itemname ILIKE %(name)s AND {length_sql.format(a='d')}{_history_filter_sql('d', 'd.warehousecodename', filters, params)}
                  AND d.weight > COALESCE(rt.weight, 0)
                  AND (%(months)s = 0 OR h.receptdate >= (CURRENT_DATE - make_interval(months => %(months)s)))
                  {"AND (h.customname ILIKE %(q)s OR h.receiptno ILIKE %(q)s OR d.itemname ILIKE %(q)s OR d.materialname ILIKE %(q)s)" if has_q else ""}"""
            # 매입이력 = 입고 + 기초재고(StandStock01t · 현재고 원천 OPENING / 기초 전표 ST…). 기초 전표번호가 없으면 '기초'
            opening_sql = f"""
                UNION ALL
                SELECT '기초' AS origin, COALESCE(cs.sourceno, '기초') AS receiptno, d.lineno, d.standdate AS receptdate, d.customname, d.itemname,
                       d.materialname, d.surfacename, d.thickness, d.width, COALESCE(d.length, 0) AS length, d.qty, d.weight, d.unit, d.unitprice,
                       d.warehousecodename
                FROM standstock01t d
                LEFT JOIN currentstock01t cs ON cs.companyid = d.companyid AND cs.sourcetype = 'OPENING' AND cs.sourceline = d.lineno
                WHERE d.companyid = %(companyid)s AND d.itemname ILIKE %(name)s AND {length_sql.format(a='d')}{_history_filter_sql('d', 'd.warehousecodename', filters, params)}
                  AND (%(months)s = 0 OR d.standdate >= (CURRENT_DATE - make_interval(months => %(months)s)))
                  {"AND (d.customname ILIKE %(q)s OR COALESCE(cs.sourceno, '') ILIKE %(q)s OR d.itemname ILIKE %(q)s OR d.materialname ILIKE %(q)s)" if has_q else ""}""" if kind == "purchase" else ""
            cur.execute(f"""
                SELECT * FROM ({inout_sql}{opening_sql}) x
                ORDER BY x.receptdate DESC, x.receiptno DESC, x.lineno LIMIT %(limit)s
            """, params)
            rows = [{"id": f"{r['receiptno']}-{r['lineno']}", "no": r["receiptno"], "date": r["receptdate"], "customer": r["customname"],
                     "origin": r["origin"], "itemname": r["itemname"], "steelgrade": r["materialname"], "surface": r["surfacename"],
                     "thickness": _round(r["thickness"]), "width": _round(r["width"]), "length": _round(r["length"]) or None,
                     "qty": _f(r["qty"]), "weight": _f(r["weight"]), "unit": r["unit"], "unitprice": _f(r["unitprice"]),
                     "warehouse": r["warehousecodename"]} for r in cur.fetchall()]
            if kind == "purchase" and rows:
                # 그 매입 · 기초로 생긴 현재고가 주문에 연결됐거나(어느 주문이든) 확정 계획에 잡혀 있으면 표시 → 화면에서 선택 불가
                keys = [("OPENING" if x["origin"] == "기초" else "INBOUND", x["no"], int(x["id"].rsplit("-", 1)[1])) for x in rows]
                cur.execute("""WITH k(t, n, l) AS (SELECT * FROM unnest(%s::varchar[], %s::varchar[], %s::integer[]))
                               SELECT k.n || '-' || k.l AS id, string_agg(DISTINCT ref, ', ') AS refs FROM k JOIN (
                                   SELECT lk.stocksourcetype AS t, lk.stocksourceno AS n, lk.stocksourceline AS l, lk.orderid || '-' || lk.lineno AS ref
                                     FROM aiorder03t lk JOIN aiorder02t ln ON ln.companyid = lk.companyid AND ln.orderid = lk.orderid AND ln.lineno = lk.lineno
                                    WHERE lk.companyid = %s AND ln.optimize_status <> 'DONE'
                                   UNION ALL
                                   SELECT pl.stocksourcetype, pl.stocksourceno, pl.stocksourceline, pl.planno FROM aiplan01t pl
                                    WHERE pl.companyid = %s AND pl.status = 'CONFIRMED' AND pl.rawkind = 'STOCK'
                                   UNION ALL
                                   SELECT lot->>'sourcetype', lot->>'sourceno', (lot->>'sourceline')::integer, pl.planno FROM aiplan01t pl
                                     CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(pl.pattern->'lots') = 'array' THEN pl.pattern->'lots' ELSE '[]'::jsonb END) lot
                                    WHERE pl.companyid = %s AND pl.status = 'CONFIRMED' AND pl.rawkind = 'STOCK'
                               ) ref ON ref.t = k.t AND ref.n = k.n AND ref.l = k.l
                               GROUP BY 1""", ([k[0] for k in keys], [k[1] for k in keys], [k[2] for k in keys], companyid, companyid, companyid))
                taken = {r["id"]: r["refs"] for r in cur.fetchall()}
                for x in rows:
                    if x["id"] in taken:
                        x["linked_refs"] = taken[x["id"]]
                # 그 매입 · 기초분이 아직 현재고로 남아 있으면 표시 → ① 에 현재고로 이미 나오므로 신규로 또 추가하지 않게 (화면에서 선택 불가)
                cur.execute("""WITH k(t, n, l) AS (SELECT * FROM unnest(%s::varchar[], %s::varchar[], %s::integer[]))
                               SELECT cs.sourceno || '-' || cs.sourceline AS id, SUM(COALESCE(cs.weight, 0)) AS weight, SUM(COALESCE(cs.qty, 0)) AS qty,
                                      MAX(cs.warehousecodename) AS warehouse
                                 FROM currentstock01t cs JOIN k ON cs.sourcetype = k.t AND cs.sourceno = k.n AND cs.sourceline = k.l
                                WHERE cs.companyid = %s AND (COALESCE(cs.weight, 0) > 0 OR COALESCE(cs.qty, 0) > 0)
                                GROUP BY 1""", ([k[0] for k in keys], [k[1] for k in keys], [k[2] for k in keys], companyid))
                stock_left = {r["id"]: r for r in cur.fetchall()}
                for x in rows:
                    if x["id"] in stock_left:
                        s = stock_left[x["id"]]
                        x["in_stock"] = {"weight": _f(s["weight"]), "qty": _f(s["qty"]), "warehouse": s["warehouse"]}
            return {"kind": kind, "material": material, "items": rows}
        cur.execute(f"""
            SELECT h.processno, h.processdate, h.customname, s.lineno, s.itemname, s.materialname, s.surfacename, s.thickness, s.width,
                   COALESCE(s.length, 0) AS length, s.qty, s.weight,
                   json_agg(json_build_object('width', p.width, 'length', COALESCE(p.length, 0), 'qty', p.qty, 'weight', p.weight) ORDER BY p.lineno) AS products
            FROM process01t h
            JOIN process02t s ON s.companyid = h.companyid AND s.processno = h.processno AND s.linetype = 'SOURCE'
            JOIN process02t p ON p.companyid = s.companyid AND p.processno = s.processno AND p.linetype = 'PRODUCT' AND p.parentlineno = s.lineno
            WHERE h.companyid = %(companyid)s AND s.itemname ILIKE %(name)s AND {length_sql.format(a='s')}{_history_filter_sql('s', 's.sourcewarehousecodename', filters, params)}
              AND (%(months)s = 0 OR h.processdate >= (CURRENT_DATE - make_interval(months => %(months)s)))
              {"AND (h.customname ILIKE %(q)s OR h.processno ILIKE %(q)s OR s.itemname ILIKE %(q)s)" if has_q else ""}
            GROUP BY h.processno, h.processdate, h.customname, s.lineno, s.itemname, s.materialname, s.surfacename, s.thickness, s.width, s.length, s.qty, s.weight
            ORDER BY h.processdate DESC, h.processno DESC, s.lineno LIMIT %(limit)s
        """, params)
        rows = []
        for r in cur.fetchall():
            src_qty = _f(r["qty"]) or 1.0
            src_weight = _f(r["weight"])
            pattern, product_weight = {}, 0.0
            for p in r["products"] or []:
                width, length, qty = to_number(p.get("width")) or 0, to_number(p.get("length")) or 0, to_number(p.get("qty")) or 0
                product_weight += to_number(p.get("weight")) or 0
                if not width > 0 or not qty > 0:
                    continue
                if material == "COIL":
                    if length > 0:        # 코일을 판으로 자른 가공은 슬리팅 패턴이 아니다
                        continue
                    key = _w(width)
                    pattern[key] = pattern.get(key, 0) + max(1, int(round(qty / src_qty)))   # 원코일 1개당 칼 수
                else:
                    if not length > 0:
                        continue
                    key = (_w(width), _w(length))
                    pattern[key] = pattern.get(key, 0) + max(1, int(round(qty / src_qty)))   # 원판 1매당 매수
            if not pattern:
                continue
            row = {"id": f"{r['processno']}-{r['lineno']}", "no": r["processno"], "date": r["processdate"], "customer": r["customname"],
                   "itemname": r["itemname"], "steelgrade": r["materialname"], "surface": r["surfacename"], "thickness": _round(r["thickness"]),
                   "raw_width": _round(r["width"]), "raw_length": _round(r["length"]) or None,
                   "raw_qty": _f(r["qty"]), "raw_weight": src_weight}
            if material == "COIL":
                row["pattern"] = [[w, n] for w, n in pattern.items()]
                row["knives"] = sum(pattern.values())
                row["mode"] = "MIXED" if len(pattern) > 1 else "SINGLE"
                row["actual_loss"] = _round(max(0.0, src_weight - product_weight), 1) if src_weight else None
                row["actual_yield"] = _round(product_weight / src_weight * 100, 2) if src_weight else None
            else:
                row["pattern"] = [[w, l, n] for (w, l), n in pattern.items()]
            rows.append(row)
        return {"kind": kind, "material": material, "items": rows}
