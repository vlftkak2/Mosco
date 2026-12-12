"""Confirmed AI orders and read-only stock candidates.

주문 품목 진행상태 (aiorder02t.optimize_status) 는 가공 최적화가 관리한다.
  NONE(미전송) → WAITING(최적화 대기) → PLANNED(계획확정) → DONE(가공완료)
주문서 관리는 NONE ↔ WAITING (보내기 / 보내기 취소) 만 바꾸고, NONE 이 아닌 품목은 수정·재고매칭·삭제를 막는다.
연결 재고를 그대로 쓸지 잘라서 쓸지는 가공 최적화가 규격(폭·길이)으로 판단한다.
"""

from services.control import reservation as reservation_module
import re
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from psycopg2.extras import RealDictCursor

import db as _shared_db
from services.ai.numbering import next_number, reserve_numbers
from services.ai.stock_links import ensure_not_linked, linked_orders_sql, split_refs, stock_shares

OPTIMIZE_STATUSES = ("NONE", "WAITING", "PLANNED", "DONE")
LOCKED_MESSAGE = "가공 최적화로 보낸 품목은 수정할 수 없습니다. 가공 최적화에서 돌려받은 뒤 수정해 주세요."
ORDER_PROGRESS = ("NONE", "PARTIAL", "SENT", "DONE")
# 컬럼 길이 (information_schema): 로그인 회사명 · 사용자명이 길어도 500 이 나지 않게 잘라서 저장
HEADER_COMPANYNAME_MAX = 50   # aiorder01t.companyname varchar(50)
LINE_COMPANYNAME_MAX = 100    # aiorder02t.companyname varchar(100)
USERNAME_MAX = 100            # aiorder01t.username varchar(100)
# 화면 순서 (행 중간 삽입 유지): sortno 우선, 없으면(예전 데이터) lineno
LINE_ORDER_SQL = "COALESCE(sortno, lineno), lineno"
# 주문 진행: NONE 전부 미전송 / PARTIAL 일부 전송 / SENT 전부 전송 / DONE 전부 가공완료
_PROGRESS_SQL = """COALESCE((SELECT CASE
        WHEN COUNT(*) = 0 OR BOOL_AND(d.optimize_status = 'NONE') THEN 'NONE'
        WHEN BOOL_AND(d.optimize_status = 'DONE') THEN 'DONE'
        WHEN BOOL_OR(d.optimize_status = 'NONE') THEN 'PARTIAL'
        ELSE 'SENT' END
      FROM aiorder02t d WHERE d.companyid=h.companyid AND d.orderid=h.orderid), 'NONE')"""
CHANGED_MESSAGE = "다른 사용자가 이 주문의 상세 품목을 먼저 바꿨습니다. 다시 조회한 뒤 고쳐서 저장해 주세요."
# 주문 상세 버전 (12/12): 품목 행 전체(내용 · 진행상태 · 수정일시) + 재고 연결. 화면이 불러온 버전과 저장 때 버전이 다르면
# 그 사이 다른 사람(또는 가공 최적화 · 재고가공등록)이 바꾼 것 → 덮어쓰지 않고 다시 조회하게 한다. 주문 정보(헤더)는 포함하지 않는다.
_VERSION_SQL = """SELECT md5(
        COALESCE((SELECT string_agg(d::text, '|' ORDER BY d.lineno) FROM aiorder02t d WHERE d.companyid = %(c)s AND d.orderid = %(o)s), '')
        || '#' || COALESCE((SELECT string_agg(concat_ws(':', l.lineno, l.matchlineno, l.stocksourcetype, l.stocksourceno, l.stocksourceline), '|'
                                              ORDER BY l.lineno, l.matchlineno)
                              FROM aiorder03t l WHERE l.companyid = %(c)s AND l.orderid = %(o)s), '')) AS version"""


class OrderChangedError(ValueError):
    """화면이 불러온 뒤 주문 상세가 바뀌어 저장하지 않음 (409)."""


def order_version(cur, companyid, orderid) -> str:
    cur.execute(_VERSION_SQL, {"c": companyid, "o": orderid})
    row = cur.fetchone()
    return row["version"] if isinstance(row, dict) else row[0]


@contextmanager
def connection():
    # Borrowed from the shared pool; close() rolls back anything uncommitted and returns it.
    conn = _shared_db.open_connection()
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _name_key(name):
    """품명 비교 키: 대소문자 · 앞뒤/연속 공백 무시 (아래 SQL 의 LOWER(REGEXP_REPLACE(BTRIM(..))) 와 같은 규칙)."""
    return " ".join(str(name or "").split()).lower()


def _require_master_item_names(cur, companyid, rows, unchanged_positions=frozenset()):
    """품명은 품목 마스터(사용 중) 품목명과 같아야 저장한다. rows: [(행 번호, 품명)]
    unchanged_positions: 기존 행에서 품명을 바꾸지 않은 행 번호 → 그 품목이 지금 사용중지여도 저장을 막지 않는다.
    반환: {품명 비교 키: [마스터 표기]} → 저장할 때 마스터의 정확한 표기로 바꿔 넣는다 (예: 'gi  sheet' → 'GI SHEET')."""
    names = {_name_key(name) for _, name in rows if _name_key(name)}
    if not names:
        return {}
    cur.execute(
        r"""SELECT LOWER(REGEXP_REPLACE(BTRIM(itemname), '\s+', ' ', 'g')) AS name,
                  ARRAY_AGG(DISTINCT BTRIM(itemname) ORDER BY BTRIM(itemname)) AS spellings
           FROM ItemCode01t
           WHERE companyid = %s AND UPPER(BTRIM(use_yn)) = 'Y'
             AND LOWER(REGEXP_REPLACE(BTRIM(itemname), '\s+', ' ', 'g')) = ANY(%s)
           GROUP BY 1""",
        (companyid, list(names)),
    )
    spellings = {row["name"]: list(row["spellings"] or []) for row in cur.fetchall()}
    unknown = [f"{position}행 {str(name).strip()}" for position, name in rows
               if _name_key(name) and _name_key(name) not in spellings and position not in unchanged_positions]
    if unknown:
        more = f" 외 {len(unknown) - 5}건" if len(unknown) > 5 else ""
        raise ValueError("품목 마스터에 없는 품명입니다: " + " / ".join(unknown[:5]) + more
                         + ". 품목 마스터에 등록된 품명을 선택해 주세요.")
    return spellings


def _canonical_name(spellings, name):
    """마스터 표기로 바꾼 품명. 입력과 똑같은 표기가 마스터에 있으면 그대로, 아니면 마스터 표기(여럿이면 첫 번째)."""
    text = str(name or "").strip()
    options = spellings.get(_name_key(text)) if text else None
    if not options:
        return text or None
    return text if text in options else options[0]


def _check_dates(order_date, due_date):
    """납기일은 선택 · 둘 다 있으면 납기일이 주문일자보다 빠를 수 없다 (생성 · 수정 공통)."""
    if order_date and due_date and due_date < order_date:
        raise ValueError(f"납기일({due_date.isoformat()})이 주문일자({order_date.isoformat()})보다 빠를 수 없습니다.")


def as_dict(row):
    result = dict(row)
    for key, value in result.items():
        if isinstance(value, Decimal):
            result[key] = float(value)
    return result


def orders_by_analysis(companyid, request_id):
    """이 분석(발주서 파일)으로 저장된 주문 목록. 같은 파일을 [새 주문으로 저장]한 주문(복사한 분석 기록)도 함께 찾는다."""
    with connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("""
                SELECT o.orderid, o.created_at
                FROM aiorder01t o
                JOIN aiorderanalysis01t a ON a.request_id = o.analysis_request_id
                WHERE o.companyid = %s
                  AND a.file_sha256 = (SELECT file_sha256 FROM aiorderanalysis01t WHERE companyid = %s AND request_id = %s)
                ORDER BY o.created_at DESC
            """, (companyid, companyid, request_id))
            return [{"orderid": row["orderid"], "created_at": row["created_at"].isoformat() if row["created_at"] else None} for row in cur.fetchall()]


def _copy_analysis(cur, companyid, request_id):
    """[새 주문으로 저장]: 주문 1건 = 분석 기록 1건(유니크)이라 같은 분석 결과를 새 번호로 복사한다.
    토큰 · 비용은 0 (실제 분석을 다시 하지 않았으므로), 원래 분석 완료 시각을 그대로 둬 캐시 조회 순서도 바뀌지 않는다."""
    cur.execute("""
        INSERT INTO aiorderanalysis01t
            (request_id, companyid, companyname, username, useremail, sourcefilename, file_sha256, model, status,
             input_tokens, output_tokens, reasoning_tokens, cached_input_tokens, reserved_cost_usd, estimated_cost_usd,
             extraction, error_type, completed_at)
        SELECT gen_random_uuid(), companyid, companyname, username, useremail, sourcefilename, file_sha256, model, status,
               0, 0, 0, 0, 0, 0, extraction, 'reorder_copy', completed_at
        FROM aiorderanalysis01t WHERE companyid = %s AND request_id = %s
        RETURNING request_id
    """, (companyid, request_id))
    row = cur.fetchone()
    if not row:
        raise ValueError("복사할 분석 결과를 찾을 수 없습니다.")
    return str(row["request_id"])


def confirm_order(companyid, companyname, username, email, payload):
    request_id = str(payload.analysis_request_id)
    force_new = bool(getattr(payload, "force_new", False))
    with connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            # The analysis record proves that this file was analyzed for this tenant and user.
            cur.execute("""
                SELECT request_id FROM aiorderanalysis01t
                WHERE companyid = %s AND lower(useremail) = lower(%s)
                  AND request_id = %s AND status = 'succeeded'
            """, (companyid, email, request_id))
            if not cur.fetchone():
                raise ValueError("분석 결과를 찾을 수 없습니다. 발주서를 다시 분석해 주세요.")
            cur.execute("""
                SELECT orderid FROM aiorder01t
                WHERE companyid = %s AND analysis_request_id = %s
            """, (companyid, request_id))
            existing = cur.fetchone()
            if existing and not force_new:
                # 저장하지 않고 알려 준다 → 화면에서 [기존 주문 열기] / [새 주문으로 저장] / [취소] 를 고른다
                return {"orderid": existing["orderid"], "already_confirmed": True}

            orderid = _insert_order(cur, companyid, companyname, username, email, request_id, payload.header, payload.items,
                                    payload.sourcefilename, check_existing=None if force_new else True)
            if isinstance(orderid, dict):
                return orderid
        conn.commit()
    return {"orderid": orderid, "already_confirmed": False}


def list_orders(companyid, start_date=None, end_date=None, buyer=None, orderid=None, page=1, page_size=30, progress=None, focus=None):
    """focus = 보여 줄 주문번호: 같은 조건 · 정렬에서 그 주문이 있는 쪽(page)을 돌려준다 (저장 직후 전체 목록에서 그 주문에 포커스)."""
    clauses = ["h.companyid = %s"]
    args = [companyid]
    for condition, value in (
        ("h.orderdate >= %s", start_date), ("h.orderdate <= %s", end_date),
        ("h.buyer ILIKE %s", f"%{buyer}%" if buyer else None),
        ("h.orderid ILIKE %s", f"%{orderid}%" if orderid else None),
    ):
        if value is not None:
            clauses.append(condition)
            args.append(value)
    # 진행상태별 건수 (화면 위 상태 카드): 진행상태 조건만 빼고 나머지 조건은 같게
    base_where, base_args = " AND ".join(clauses), list(args)
    if progress in ORDER_PROGRESS:
        clauses.append(f"{_PROGRESS_SQL} = %s")
        args.append(progress)
    where = " AND ".join(clauses)
    with connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(f"SELECT COUNT(*) AS total FROM aiorder01t h WHERE {where}", args)
        total = cur.fetchone()["total"]
        cur.execute(f"SELECT {_PROGRESS_SQL} AS progress, COUNT(*) AS n FROM aiorder01t h WHERE {base_where} GROUP BY 1", base_args)
        progress_counts = {key: 0 for key in ORDER_PROGRESS}
        for row in cur.fetchall():
            progress_counts[row["progress"]] = int(row["n"])
        if focus:
            cur.execute(f"""SELECT COUNT(*) AS before FROM aiorder01t h, aiorder01t f
                            WHERE {where} AND f.companyid = h.companyid AND f.orderid = %s
                              AND (COALESCE(h.orderdate, DATE '9999-12-31'), h.orderid) < (COALESCE(f.orderdate, DATE '9999-12-31'), f.orderid)""", args + [focus])
            before = cur.fetchone()
            cur.execute(f"SELECT 1 FROM aiorder01t h WHERE {where} AND h.orderid = %s", args + [focus])
            if cur.fetchone() and before:
                page = int(before["before"]) // page_size + 1
        cur.execute(f"""
            SELECT h.orderid, h.buyer, h.recipient, h.orderdate, h.duedate, h.deliverylocation, (h.analysis_request_id IS NULL) AS manual,
                   h.username, h.useremail, h.created_at, h.updated_at,
                   COALESCE((SELECT u.username FROM user01t u WHERE u.email = COALESCE(h.created_by, h.useremail) ORDER BY (u.companyid = h.companyid) DESC, u.companyid LIMIT 1),
                            COALESCE(h.created_by, h.useremail)) AS created_by,
                   COALESCE((SELECT u.username FROM user01t u WHERE u.email = h.updated_by ORDER BY (u.companyid = h.companyid) DESC, u.companyid LIMIT 1), h.updated_by) AS updated_by,
                   (SELECT COUNT(*) FROM aiorder02t d WHERE d.companyid=h.companyid AND d.orderid=h.orderid) AS item_count,
                   (SELECT COALESCE(SUM(d.weight_kg), 0) FROM aiorder02t d
                    WHERE d.companyid=h.companyid AND d.orderid=h.orderid) AS total_weight,
                   {_PROGRESS_SQL} AS progress
            FROM aiorder01t h WHERE {where}
            -- 주문일자 오름차순 (주문일자 없는 주문은 맨 뒤), 같은 날은 주문번호 순
            ORDER BY COALESCE(h.orderdate, DATE '9999-12-31') ASC, h.orderid ASC LIMIT %s OFFSET %s
        """, args + [page_size, (page - 1) * page_size])
        return {"total": total, "page": page, "progress_counts": progress_counts, "items": [as_dict(row) for row in cur.fetchall()]}


def get_order(companyid, orderid):
    with connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT * FROM aiorder01t WHERE companyid=%s AND orderid=%s", (companyid, orderid))
        header = cur.fetchone()
        if not header:
            return None
        header = dict(header)
        # 버전은 품목을 읽기 전에: 읽는 사이 바뀌면 화면이 더 새 내용 + 옛 버전 → 저장 때 다시 조회하게 될 뿐 덮어쓰지 않는다
        version = order_version(cur, companyid, orderid)
        # 같은 이메일 계정이 여러 법인에 있을 수 있어(0030) 이 법인 계정 이름을 먼저
        cur.execute("""SELECT COALESCE((SELECT username FROM user01t WHERE email = %(c)s ORDER BY (companyid = %(cid)s) DESC, companyid LIMIT 1), %(c)s) AS created_by_name,
                              COALESCE((SELECT username FROM user01t WHERE email = %(u)s ORDER BY (companyid = %(cid)s) DESC, companyid LIMIT 1), %(u)s) AS updated_by_name""",
                    {"c": header.get("created_by") or header.get("useremail"), "u": header.get("updated_by"), "cid": companyid})
        header.update(cur.fetchone())
        cur.execute(f"""
            SELECT lineno, itemname, steelgrade, surface, size, thickness, width, length,
                   quantity, quantity_unit, weight_kg, notes, quantity_raw, weight_raw,
                   optimize_status, sortno, created_at, updated_at,
                   COALESCE((SELECT u.username FROM user01t u WHERE u.email = aiorder02t.created_by ORDER BY (u.companyid = aiorder02t.companyid) DESC, u.companyid LIMIT 1), aiorder02t.created_by) AS created_by,
                   COALESCE((SELECT u.username FROM user01t u WHERE u.email = aiorder02t.updated_by ORDER BY (u.companyid = aiorder02t.companyid) DESC, u.companyid LIMIT 1), aiorder02t.updated_by) AS updated_by
            FROM aiorder02t WHERE companyid=%s AND orderid=%s ORDER BY {LINE_ORDER_SQL}
        """, (companyid, orderid))
        items = [as_dict(row) for row in cur.fetchall()]
        # 가공 최적화 계획(임시저장 · 계획확정)에 들어 있는 품목: [보내기 취소]를 막는 데 쓴다
        cur.execute("""SELECT DISTINCT ON (d.orderlineno) d.orderlineno, p.planno, p.status
                       FROM aiplan02t d JOIN aiplan01t p ON p.companyid = d.companyid AND p.planno = d.planno
                       WHERE d.companyid = %s AND d.orderid = %s AND p.status IN ('DRAFT', 'CONFIRMED')
                       ORDER BY d.orderlineno, p.planno DESC""", (companyid, orderid))
        plan_of = {row["orderlineno"]: {"planno": row["planno"], "status": row["status"]} for row in cur.fetchall()}
        for item in items:
            item["plan"] = plan_of.get(item["lineno"])
        matches = {}
        cur.execute("""
            SELECT l.lineno, l.matchlineno, l.stocksourcetype, l.stocksourceno, l.stocksourceline,
                   s.itemname AS stock_itemname, s.productname AS stock_productname,
                   s.thickness AS stock_thickness, s.width AS stock_width, s.length AS stock_length,
                   s.qty AS stock_qty, s.qtyunit AS stock_qtyunit, s.weight AS stock_weight,
                   s.warehousecode AS stock_warehousecode, s.warehousecodename AS stock_warehouse
            FROM aiorder03t l
            LEFT JOIN currentstock01t s
              ON s.companyid=l.companyid
             AND s.sourcetype=l.stocksourcetype
             AND s.sourceno=l.stocksourceno
             AND s.sourceline=l.stocksourceline
            WHERE l.companyid=%s AND l.orderid=%s
            ORDER BY l.lineno, l.matchlineno
        """, (companyid, orderid))
        for row in cur.fetchall():
            match = as_dict(row)
            matches.setdefault(match["lineno"], []).append({
                "matchlineno": match["matchlineno"],
                "sourcetype": match["stocksourcetype"],
                "sourceno": match["stocksourceno"],
                "sourceline": match["stocksourceline"],
                "itemname": match["stock_itemname"],
                "productname": match["stock_productname"],
                "thickness": match["stock_thickness"],
                "width": match["stock_width"],
                "length": match["stock_length"],
                "quantity": match["stock_qty"],
                "quantity_unit": match["stock_qtyunit"],
                "weight_kg": match["stock_weight"],
                "warehousecode": match["stock_warehousecode"],
                "warehouse": match["stock_warehouse"],
            })
        # 공유 재고: 연결된 품목들의 주문 중량 비율로 나눈 이 품목 몫
        shares = stock_shares(cur, companyid, {(m["sourcetype"], m["sourceno"], m["sourceline"]) for rows in matches.values() for m in rows})
        for lineno_key, rows in matches.items():
            for m in rows:
                share = shares.get((m["sourcetype"], m["sourceno"], int(m["sourceline"])))
                mine = (share or {}).get("lines", {}).get((orderid, lineno_key))
                m["share_count"] = (share or {}).get("count", 1)
                m["share_weight"] = mine["weight"] if mine else m["weight_kg"]
                m["share_qty"] = mine["qty"] if mine else m["quantity"]
                m["share_ratio"] = mine["ratio"] if mine else 1
        for item in items:
            item["stock_matches"] = matches.get(item["lineno"], [])
        return {"header": as_dict(header), "items": items, "version": version}


def update_order(companyid, orderid, buyer, recipient, order_date, due_date, delivery_location, actor=None):
    """Update editable confirmed-order header fields within the tenant."""
    _check_dates(order_date, due_date)
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE aiorder01t
                SET buyer = %s, recipient = %s, orderdate = %s,
                    duedate = %s, deliverylocation = %s,
                    updated_at = CURRENT_TIMESTAMP, updated_by = COALESCE(%s, updated_by)
                WHERE companyid = %s AND orderid = %s
            """, (buyer, recipient, order_date, due_date, delivery_location, actor or None, companyid, orderid))
            updated = cur.rowcount > 0
        conn.commit()
    return updated


def _check_item_values(rows) -> None:
    """품목 정합성 (막는 검사): 두께 · 폭 필수, 두께 · 폭 · 수량 · 중량은 0보다 커야 한다 (수량 · 중량은 숫자로 들어온 경우).
    rows = [(행 번호, item)] · 가공 최적화가 두께 · 폭 없이는 계산할 수 없어 저장 단계에서 막는다."""
    bad = []
    for position, item in rows:
        problems = []
        for label, value, required in (("두께", item.thickness, True), ("폭", item.width, True),
                                       ("수량", item.quantity, False), ("중량", item.weight_kg, False)):
            if value is None:
                if required:
                    problems.append(f"{label} 없음")
            elif value <= 0:
                problems.append(f"{label} 0")
        if item.length is not None and item.length < 0:
            problems.append("길이 음수")
        if problems:
            bad.append(f"{position}행 {', '.join(problems)}")
    if bad:
        raise ValueError("입력값을 확인해 주세요: " + " / ".join(bad[:5]) + ". 두께 · 폭은 필수이고, 수량 · 중량 · 두께 · 폭은 0보다 커야 합니다.")


# 순수한 숫자 원문: 600 · 600.5 · 1,200 · 1,200.25 (쉼표는 세 자리마다만, 소수 셋째 자리까지 · DB numeric(15,3) 범위)
_PLAIN_NUMBER = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,3})?|[0-9]{1,3}(?:,[0-9]{3}){1,3}(?:\.[0-9]{1,3})?")


def _fill_numbers_from_raw(items) -> None:
    """수량 · 중량: 숫자 칸이 비었는데 원문이 순수한 숫자면 숫자 칸을 채운다 (원문은 AI가 읽은 그대로 둔다).
    '전량' · '나머지' · 흐려서 일부만 읽힌 값처럼 숫자가 아닌 원문은 손대지 않는다 (가공 최적화가 원문으로 판단).
    계산(목록 총중량 · 재고 배분 · 0 검사)은 숫자 칸만 보므로, 숫자인 값이 원문 칸에만 남지 않게 한다 (12/12)."""
    for item in items:
        for number_key, raw_key in (("quantity", "quantity_raw"), ("weight_kg", "weight_raw")):
            if getattr(item, number_key) is not None:
                continue
            text = str(getattr(item, raw_key) or "").strip(" \t\r\n")
            if _PLAIN_NUMBER.fullmatch(text):
                setattr(item, number_key, Decimal(text.replace(",", "")))


def _insert_order(cur, companyid, companyname, username, email, request_id, header, items, sourcefilename, check_existing=None):
    """주문 1건 저장 (AI 주문서 확정 · 수기 주문 공통): 필수값 · 품명 마스터 검사 → 오늘 날짜 주문번호 → 01t/02t INSERT.
    request_id 가 없으면 수기 주문 (analysis_request_id NULL)."""
    _fill_numbers_from_raw(items)
    missing_rows = []
    for position, item in enumerate(items, start=1):
        missing = [label for label, present in (
            ("품명", str(item.source_product_name or "").strip()),
            ("강종", str(item.steel_grade or "").strip()),
            ("수량", item.quantity is not None or str(item.quantity_raw or "").strip()),
            ("중량", item.weight_kg is not None or str(item.weight_raw or "").strip()),
        ) if not present]
        if missing:
            missing_rows.append(f"{position}행 {', '.join(missing)}")
    if missing_rows:
        raise ValueError("필수값을 입력해 주세요: " + " / ".join(missing_rows[:5]))
    _check_dates(header.order_date, header.due_date)
    spellings = _require_master_item_names(cur, companyid, [(position, item.source_product_name) for position, item in enumerate(items, start=1)])
    _check_item_values(list(enumerate(items, start=1)))
    companyname = str(companyname or "")[:HEADER_COMPANYNAME_MAX]
    username = str(username or "")[:USERNAME_MAX]

    prefix = datetime.now(ZoneInfo("Asia/Seoul")).strftime("AI%Y%m%d")
    # Advisory transaction lock serializes numbering only within this company.
    cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"ai-order-sequence:{companyid}",))
    if request_id is not None:
        # Another request may have confirmed the same analysis while this one waited.
        cur.execute("SELECT orderid FROM aiorder01t WHERE companyid = %s AND analysis_request_id = %s", (companyid, request_id))
        existing = cur.fetchone()
        if existing and check_existing:
            return {"orderid": existing["orderid"], "already_confirmed": True}
        if existing:
            request_id = _copy_analysis(cur, companyid, request_id)
    cur.execute("""
        SELECT COALESCE(MAX(substring(orderid from %s)::integer), 0) AS last_number
        FROM aiorder01t WHERE companyid = %s AND orderid ~ %s
    """, (r"[0-9]{5}$", companyid, f"^{prefix}[0-9]{{5}}$"))
    # 번호 카운터(ainumber01t): 삭제된 주문의 번호도 다시 쓰지 않는다 · 예전 데이터의 MAX 뒤부터 이어서
    number = next_number(cur, companyid, f"AIORDER:{prefix}", cur.fetchone()["last_number"])
    if number > 99999:
        raise ValueError("오늘 만들 수 있는 주문번호를 모두 썼습니다. 관리자에게 문의해 주세요.")
    orderid = f"{prefix}{number:05d}"
    cur.execute("""
        INSERT INTO aiorder01t
            (companyid, companyname, orderid, analysis_request_id, username, useremail,
             buyer, recipient, orderdate, duedate, deliverylocation, sourcefilename, created_by)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """, (companyid, companyname, orderid, request_id, username, email,
          header.buyer, header.recipient, header.order_date, header.due_date, header.delivery_location,
          sourcefilename, email or None))
    # 상세 행 번호도 카운터로 받는다 (새 주문이라 1..n) · sortno = 화면 순서
    linenos = reserve_numbers(cur, companyid, f"AILINE:{orderid}", len(items), 0)
    for position, (lineno, item) in enumerate(zip(linenos, items), start=1):
        cur.execute("""
            INSERT INTO aiorder02t
                (companyid, companyname, orderid, lineno, sortno, itemname, steelgrade, surface, size,
                 thickness, width, length, quantity, quantity_unit, weight_kg, notes,
                 quantity_raw, weight_raw, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (companyid, companyname, orderid, lineno, position, _canonical_name(spellings, item.source_product_name),
              item.steel_grade, item.surface, item.spec_raw, item.thickness, item.width, item.length,
              item.quantity, item.quantity_unit, item.weight_kg, item.notes,
              item.quantity_raw, item.weight_raw, email or None))
    return orderid


def create_manual_order(companyid, companyname, username, email, payload):
    """AI 주문서 인식 없이 수기로 입력한 주문 저장 (analysis_request_id 없음 · 이후 흐름은 AI 주문과 같다)."""
    with connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            orderid = _insert_order(cur, companyid, companyname, username, email, None, payload.header, payload.items, None)
        conn.commit()
    return {"orderid": orderid, "already_confirmed": False}


def update_order_items(companyid, orderid, items, actor=None, base_version=None):
    """Save editable order rows, retaining existing line IDs and appending new IDs.
    새 행 번호는 카운터(ainumber01t 'AILINE:<주문번호>')로 받아 지운 행 번호를 다시 쓰지 않는다 (aiplan02t · aiorder03t 가 lineno 를 참조).
    화면 순서는 sortno(1..n)에 저장한다 (기존 lineno 는 절대 바꾸지 않는다).
    base_version = 화면이 불러온 주문 상세 버전(get_order 의 version). 그 사이 바뀌었으면 OrderChangedError (덮어쓰지 않음).
    폭 · 길이를 바꾼 품목은 연결 재고를 다시 확인해, 이제 제품이 들어가지 않는 재고 연결은 지운다 (12/12).
    돌려주는 값: None = 주문 없음, 아니면 {"unlinked": 지운 연결 수, "version": 저장 뒤 버전}."""
    if not items:
        raise ValueError("품목을 1건 이상 입력해 주세요. 주문 전체를 지우려면 [주문 삭제]를 눌러 주세요.")
    with connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT orderid, companyname FROM aiorder01t WHERE companyid=%s AND orderid=%s FOR UPDATE",
                (companyid, orderid),
            )
            header = cur.fetchone()
            if header is None:
                return None

            cur.execute(
                "SELECT lineno, optimize_status, itemname, width, length FROM aiorder02t WHERE companyid=%s AND orderid=%s ORDER BY lineno FOR UPDATE",
                (companyid, orderid),
            )
            fetched_lines = cur.fetchall()
            # 행을 잠근 뒤 버전 비교 (재고 연결 저장 · 보내기 · 계획 확정도 이 행들을 잠그고 바꾼다)
            if base_version is not None and order_version(cur, companyid, orderid) != base_version:
                raise OrderChangedError(CHANGED_MESSAGE)
            original_size = {row["lineno"]: (row["width"], row["length"]) for row in fetched_lines}
            resized_lines = []
            line_status = {row["lineno"]: row["optimize_status"] for row in fetched_lines}
            original_names = {row["lineno"]: _name_key(row["itemname"]) for row in fetched_lines}
            existing_lines = list(line_status)
            locked_lines = {lineno for lineno, status in line_status.items() if status != "NONE"}
            submitted_lines = [item.lineno for item in items if item.lineno is not None]
            if len(set(submitted_lines)) != len(submitted_lines) or not set(submitted_lines).issubset(existing_lines):
                raise ValueError("주문에 포함되지 않은 상세 행이 있습니다. 다시 조회한 뒤 저장해 주세요.")

            removed_lines = set(existing_lines) - set(submitted_lines)
            if removed_lines & locked_lines:
                raise ValueError(LOCKED_MESSAGE)
            if removed_lines:
                cur.execute(
                    "DELETE FROM aiorder02t WHERE companyid=%s AND orderid=%s AND lineno = ANY(%s)",
                    (companyid, orderid, list(removed_lines)),
                )

            # 필수값: 품명 · 강종 · 수량 · 중량 (숫자 또는 AI 원문 값). 보낸 품목은 잠겨 있어 검사하지 않는다
            _fill_numbers_from_raw([item for item in items if item.lineno not in locked_lines])
            missing_rows = []
            for position, item in enumerate(items, start=1):
                if item.lineno in locked_lines:
                    continue
                missing = [label for label, present in (
                    ("품명", str(item.itemname or "").strip()),
                    ("강종", str(item.steelgrade or "").strip()),
                    ("수량", item.quantity is not None or str(item.quantity_raw or "").strip()),
                    ("중량", item.weight_kg is not None or str(item.weight_raw or "").strip()),
                ) if not present]
                if missing:
                    missing_rows.append(f"{position}행 {', '.join(missing)}")
            if missing_rows:
                raise ValueError("필수값을 입력해 주세요: " + " / ".join(missing_rows[:5]))
            # 기존 행의 품명이 그대로면 그 품목이 사용중지되었어도 저장 가능 (바뀐 품명 · 새 행은 사용 중 품목이어야 함)
            spellings = _require_master_item_names(cur, companyid, [
                (position, item.itemname) for position, item in enumerate(items, start=1)
                if item.lineno not in locked_lines
            ], {position for position, item in enumerate(items, start=1)
                if item.lineno is not None and original_names.get(item.lineno)
                and original_names[item.lineno] == _name_key(item.itemname)})
            _check_item_values([(position, item) for position, item in enumerate(items, start=1) if item.lineno not in locked_lines])

            new_count = sum(1 for item in items if item.lineno is None)
            new_linenos = iter(reserve_numbers(cur, companyid, f"AILINE:{orderid}", new_count, max(existing_lines, default=0)))
            line_companyname = str(header["companyname"] or "")[:LINE_COMPANYNAME_MAX]

            for position, item in enumerate(items, start=1):
                if item.lineno in locked_lines:
                    # 보낸 품목은 내용을 그대로 두고 화면 순서(sortno)만 맞춘다 (바뀐 경우만 · 수정일시는 그대로)
                    cur.execute("UPDATE aiorder02t SET sortno=%s WHERE companyid=%s AND orderid=%s AND lineno=%s AND sortno IS DISTINCT FROM %s",
                                (position, companyid, orderid, item.lineno, position))
                    continue
                text = lambda value: (str(value).strip() or None) if value is not None else None  # 빈칸은 NULL 로
                values = (
                    _canonical_name(spellings, item.itemname), text(item.steelgrade), text(item.surface), text(item.size), item.thickness, item.width,
                    item.length, item.quantity, text(item.quantity_unit), item.weight_kg,
                    text(item.notes), text(item.quantity_raw), text(item.weight_raw),
                )
                if item.lineno is None:
                    cur.execute("""
                        INSERT INTO aiorder02t
                            (companyid, companyname, orderid, lineno, sortno, itemname, steelgrade, surface, size,
                             thickness, width, length, quantity, quantity_unit, weight_kg, notes,
                             quantity_raw, weight_raw, created_by)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """, (companyid, line_companyname, orderid, next(new_linenos), position, *values, actor or None))
                else:
                    cur.execute("""
                        UPDATE aiorder02t
                        SET sortno=%s, itemname=%s, steelgrade=%s, surface=%s, size=%s, thickness=%s, width=%s,
                            length=%s, quantity=%s, quantity_unit=%s, weight_kg=%s,
                            notes=%s, quantity_raw=%s, weight_raw=%s,
                            updated_at=CURRENT_TIMESTAMP, updated_by=COALESCE(%s, updated_by)
                        WHERE companyid=%s AND orderid=%s AND lineno=%s
                    """, (position, *values, actor or None, companyid, orderid, item.lineno))
                    if cur.rowcount != 1:
                        raise ValueError("주문 상세 행을 찾을 수 없습니다. 다시 조회한 뒤 저장해 주세요.")
                    if original_size.get(item.lineno) != (item.width, item.length):
                        resized_lines.append((item.lineno, item.width, item.length))
            unlinked = _drop_unfit_links(cur, companyid, orderid, resized_lines)
            cur.execute(
                "UPDATE aiorder01t SET updated_at=CURRENT_TIMESTAMP, updated_by=COALESCE(%s, updated_by) WHERE companyid=%s AND orderid=%s",
                (actor or None, companyid, orderid),
            )
            version = order_version(cur, companyid, orderid)
        conn.commit()
    return {"unlinked": unlinked, "version": version}


def _drop_unfit_links(cur, companyid, orderid, resized_lines) -> int:
    """폭 · 길이가 바뀐 품목의 재고 연결 중 이제 제품이 들어가지 않는 것(stock_fit_problem)을 지운다. 지운 수.
    연결할 때와 같은 검사 · 재고가 이미 없어진 연결(현재고 0)은 손대지 않는다 (가공 최적화가 따로 걸러 냄)."""
    removed = 0
    for lineno, width, length in resized_lines:
        cur.execute("""SELECT l.matchlineno, s.width, s.length
                         FROM aiorder03t l
                         JOIN currentstock01t s ON s.companyid = l.companyid AND s.sourcetype = l.stocksourcetype
                                               AND s.sourceno = l.stocksourceno AND s.sourceline = l.stocksourceline
                        WHERE l.companyid = %s AND l.orderid = %s AND l.lineno = %s""", (companyid, orderid, lineno))
        unfit = [row["matchlineno"] for row in cur.fetchall() if stock_fit_problem(width, length, row["width"], row["length"])]
        if unfit:
            cur.execute("DELETE FROM aiorder03t WHERE companyid = %s AND orderid = %s AND lineno = %s AND matchlineno = ANY(%s)",
                        (companyid, orderid, lineno, unfit))
            removed += cur.rowcount
    return removed


def cancel_order(companyid, orderid):
    """Cancel a confirmation, leaving its original AI analysis available for review."""
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT orderid FROM aiorder01t WHERE companyid=%s AND orderid=%s FOR UPDATE",
                (companyid, orderid),
            )
            if cur.fetchone() is None:
                return False
            cur.execute("SELECT 1 FROM aiorder02t WHERE companyid=%s AND orderid=%s AND optimize_status <> 'NONE' LIMIT 1",
                        (companyid, orderid))
            if cur.fetchone():
                raise ValueError("가공 최적화로 보낸 품목이 있어 주문을 삭제할 수 없습니다.")
            cur.execute("DELETE FROM aiorder02t WHERE companyid=%s AND orderid=%s", (companyid, orderid))
            cur.execute("DELETE FROM aiorder01t WHERE companyid=%s AND orderid=%s", (companyid, orderid))
            # 주문번호는 다시 쓰지 않으므로(AIORDER 카운터) 이 주문의 행 번호 카운터는 더 쓸 일이 없다
            cur.execute("DELETE FROM ainumber01t WHERE companyid=%s AND numkey=%s", (companyid, f"AILINE:{orderid}"))
        conn.commit()
    return True


def _fmt_mm(value) -> str:
    return f"{float(value):,.1f}".rstrip("0").rstrip(".")


def stock_fit_problem(item_width, item_length, stock_width, stock_length) -> str | None:
    """시트 주문 품목에 이 재고(폭 × 길이)를 가공할 수 없으면 이유, 가능하면 None.
    기본: 제품 폭 ≤ 재고 폭 · 제품 길이 ≤ 재고 길이 / 90도 회전: 제품 폭 ≤ 재고 길이 · 제품 길이 ≤ 재고 폭.
    코일 주문(길이 없음)은 검사하지 않고, 코일 재고(길이 없음)는 폭만 본다 (길이로 잘라 씀)."""
    iw, il = float(item_width or 0), float(item_length or 0)
    sw, sl = float(stock_width or 0), float(stock_length or 0)
    eps = 1e-6
    if iw <= 0 or il <= 0:
        return None
    if sl <= 0:
        return None if sw + eps >= iw else f"재고 폭 {_fmt_mm(sw)}mm가 제품 폭 {_fmt_mm(iw)}mm보다 좁아 가공할 수 없습니다"
    if (iw <= sw + eps and il <= sl + eps) or (iw <= sl + eps and il <= sw + eps):
        return None
    parts = []
    if iw > sw + eps:
        parts.append(f"재고 폭 {_fmt_mm(sw)}mm가 제품 폭 {_fmt_mm(iw)}mm보다 좁아")
    if il > sl + eps:
        parts.append(f"재고 길이 {_fmt_mm(sl)}mm가 제품 길이 {_fmt_mm(il)}mm보다 짧아")
    return (" · ".join(parts) or "90도 회전해도 제품이 들어가지 않아") + " 가공할 수 없습니다"


def save_stock_matches(companyid, orderid, lineno, sources, actor=None):
    """Replace the stock links for one tenant-owned order line. Empty = 연결 초기화."""
    normalized = []
    for source in sources:
        source_type = str(source.sourcetype or "").strip().upper()
        source_no = str(source.sourceno or "").strip()
        source_line = int(source.sourceline)
        if source_type not in {"OPENING", "INBOUND", "PROCESS"} or not source_no or source_line <= 0:
            raise ValueError("선택한 재고 정보가 올바르지 않습니다. 현재고를 다시 조회해 주세요.")
        normalized.append((source_type, source_no, source_line))
    if len(normalized) != len(set(normalized)):
        raise ValueError("같은 현재고를 중복 선택할 수 없습니다.")

    with connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        # 가공 최적화 계획 확정(save_plan)과 같은 회사 잠금 → 연결하는 사이에 같은 재고로 계획이 확정되는 경합을 막는다 (잠금 순서: 회사 → 행)
        cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"ai-plan:{companyid}",))
        cur.execute("""
            SELECT companyname, optimize_status, width, length FROM aiorder02t
            WHERE companyid=%s AND orderid=%s AND lineno=%s FOR UPDATE
        """, (companyid, orderid, lineno))
        line = cur.fetchone()
        if not line:
            return False
        if line["optimize_status"] != "NONE":
            raise ValueError(LOCKED_MESSAGE)
        cur.execute("""SELECT stocksourcetype, stocksourceno, stocksourceline FROM aiorder03t
                        WHERE companyid=%s AND orderid=%s AND lineno=%s""", (companyid, orderid, lineno))
        already = {(r["stocksourcetype"], r["stocksourceno"], int(r["stocksourceline"])) for r in cur.fetchall()}

        if normalized:
            # 재고 저장들과 같은 회사 재고 잠금: 매출 · 이동 · 가공이 '주문 연결 없음'을 확인한 직후 연결돼 빈 재고에 연결이 남지 않게
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"stand-stock:{companyid}",))
            tuples_sql = ",".join(["(%s,%s,%s)"] * len(normalized))
            params = [companyid]
            for source in normalized:
                params.extend(source)
            cur.execute(f"""
                SELECT sourcetype, sourceno, sourceline, warehousecode, warehousecodename, width, length
                FROM currentstock01t
                WHERE companyid=%s AND (qty > 0 OR weight > 0)
                  AND (sourcetype, sourceno, sourceline) IN ({tuples_sql})
                ORDER BY sourcetype, sourceno, sourceline
                FOR UPDATE
            """, params)
            stock_rows = cur.fetchall()
            available = {(row["sourcetype"], row["sourceno"], int(row["sourceline"])) for row in stock_rows}
            if set(normalized) - available:
                raise ValueError("현재고가 변경되었거나 사용할 수 없는 재고가 있습니다. 현재고를 다시 조회해 주세요.")
            # 승인 통제: 매출 승인요청에 예약된 재고는 주문에 연결할 수 없다 (재고 선택창과 같은 규칙)
            with conn.cursor() as plain:
                reservation_module.ensure_keys_not_reserved(plain, companyid, normalized, "연결")
                # 확정 가공계획이 잡은 재고는 새로 연결할 수 없다 (연결하면 그 계획의 재고가공등록이 막힘).
                # 이미 이 품목에 연결돼 있던 재고(공유 재고)는 그대로 둘 수 있다
                ensure_not_linked(plain, companyid, normalized, already, "연결", orders=False)
            # 한 품목의 연결 재고는 한 창고에서만 (가공 최적화는 계획 하나 = 창고 하나)
            warehouses = {(row["warehousecode"] or "", row["warehousecodename"] or "") for row in stock_rows}
            if len(warehouses) > 1:
                raise ValueError("한 품목에는 같은 창고의 재고만 연결할 수 있습니다. 선택한 창고: "
                                 + ", ".join(sorted(name or code or "창고 없음" for code, name in warehouses)))
            # 제품이 들어가지 않는 재고는 연결하지 않는다 (기본 · 90도 회전 둘 다 불가)
            for row in stock_rows:
                problem = stock_fit_problem(line["width"], line["length"], row["width"], row["length"])
                if problem:
                    raise ValueError(f"{row['sourceno']}-{row['sourceline']}: {problem}.")
            # 다른 주문 품목과 같은 현재고를 함께 연결할 수 있다 (재고량은 주문 중량 비율로 배분: stock_links.stock_shares)

        cur.execute("DELETE FROM aiorder03t WHERE companyid=%s AND orderid=%s AND lineno=%s", (companyid, orderid, lineno))
        for matchlineno, key in enumerate(normalized, start=1):
            cur.execute("""
                INSERT INTO aiorder03t
                    (companyid, companyname, orderid, lineno, matchlineno,
                     stocksourcetype, stocksourceno, stocksourceline, created_by)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, (companyid, line["companyname"], orderid, lineno, matchlineno, *key, actor or None))
        cur.execute("""
            UPDATE aiorder02t SET updated_at=CURRENT_TIMESTAMP, updated_by=COALESCE(%s, updated_by)
            WHERE companyid=%s AND orderid=%s AND lineno=%s
        """, (actor or None, companyid, orderid, lineno))
        version = order_version(cur, companyid, orderid)   # 화면이 고치던 상세를 이어서 저장할 수 있게 새 버전을 돌려준다
        conn.commit()
    return {"version": version}


def set_optimize_status(companyid, orderid, linenos, send, actor=None):
    """주문서 관리의 '가공 최적화로 보내기'(NONE → WAITING) / '보내기 취소'(WAITING → NONE).

    계획확정·가공완료 상태는 여기서 바꾸지 않는다 (가공 최적화 담당).
    Returns (changed linenos, skipped linenos) or None if the order does not exist.
    """
    linenos = sorted({int(n) for n in linenos})
    if not linenos:
        raise ValueError("품목을 선택해 주세요.")
    source, target = ("NONE", "WAITING") if send else ("WAITING", "NONE")
    with connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        if not send:
            # 보내기 취소는 가공 최적화의 계획 저장(save_plan)과 같은 회사 단위 잠금을 먼저 잡는다.
            # 계획 저장은 품목 행을 잠그지 않고 상태만 읽으므로, 잠금 없이 동시에 실행되면
            # '계획에 없음' 확인 뒤 계획에 들어간 품목이 미전송으로 돌아갈 수 있다. (잠금 순서: 회사 잠금 → 행 잠금, 계획 저장과 같음)
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"ai-plan:{companyid}",))
        cur.execute("SELECT 1 FROM aiorder01t WHERE companyid=%s AND orderid=%s FOR UPDATE", (companyid, orderid))
        if cur.fetchone() is None:
            return None
        cur.execute("""
            SELECT lineno, optimize_status FROM aiorder02t
            WHERE companyid=%s AND orderid=%s AND lineno = ANY(%s) ORDER BY lineno FOR UPDATE
        """, (companyid, orderid, linenos))
        rows = cur.fetchall()
        if len(rows) != len(linenos):
            raise ValueError("주문에 포함되지 않은 품목이 있습니다. 다시 조회해 주세요.")
        changed = [row["lineno"] for row in rows if row["optimize_status"] == source]
        skipped = [row["lineno"] for row in rows if row["optimize_status"] != source]
        if not send and changed:
            # 가공 최적화에서 임시저장·확정한 계획에 들어 있는 품목은 되돌리지 않는다 (계획이 고아가 되지 않게)
            cur.execute("""SELECT DISTINCT d.orderlineno, p.planno FROM aiplan02t d
                           JOIN aiplan01t p ON p.companyid = d.companyid AND p.planno = d.planno
                           WHERE d.companyid = %s AND d.orderid = %s AND d.orderlineno = ANY(%s)
                             AND p.status IN ('DRAFT', 'CONFIRMED')""", (companyid, orderid, changed))
            planned = cur.fetchall()
            if planned:
                raise ValueError("가공 최적화의 계획에 들어 있는 품목은 되돌릴 수 없습니다: "
                                 + ", ".join(f"{r['orderlineno']}행({r['planno']})" for r in planned[:5])
                                 + ". 가공 최적화에서 계획을 삭제·취소한 뒤 되돌려 주세요.")
        if changed:
            cur.execute("""
                UPDATE aiorder02t SET optimize_status=%s, updated_at=CURRENT_TIMESTAMP, updated_by=COALESCE(%s, updated_by)
                WHERE companyid=%s AND orderid=%s AND lineno = ANY(%s)
            """, (target, actor or None, companyid, orderid, changed))
            cur.execute(
                "UPDATE aiorder01t SET updated_at=CURRENT_TIMESTAMP, updated_by=COALESCE(%s, updated_by) WHERE companyid=%s AND orderid=%s",
                (actor or None, companyid, orderid),
            )
        conn.commit()
    return changed, skipped


def dimensions(size):
    text = str(size or "").replace(",", "")
    match = re.search(r"(?<![\d.])(\d+(?:\.\d+)?)\s*[xX×*]\s*(\d+(?:\.\d+)?)(?:\s*[xX×*]\s*(\d+(?:\.\d+)?))?", text)
    return tuple(Decimal(part) if part else None for part in match.groups()) if match else (None, None, None)


def form_of(value):
    text = str(value or "").upper()
    for form in ("COIL", "SKELP", "SHEET"):
        if re.search(rf"\b{form}\b", text):
            return form
    return None


def _like_pattern(text):
    """LIKE %text% pattern with the user's text matched literally (\\, %, _ escaped)."""
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def stock_candidates(companyid, orderid, lineno, thickness_from=None, thickness_to=None, page=1, page_size=50,
                     itemname=None, surface=None, width=None, length=None, warehouse=None, productname=None, steelgrade=None,
                     name_exact=False):
    """Current stock list for the matching modal; the person in charge chooses the rows.

    Optional filters entered in the modal: item name (LIKE %품명%; defaults to the order item
    name when not sent, empty = no name filter) and thickness from/to (each only when entered).
    """
    order = get_order(companyid, orderid)
    if not order:
        return None
    item = next((row for row in order["items"] if row["lineno"] == lineno), None)
    if not item:
        return None
    order_name = str(item["itemname"] or "").strip()
    search_name = order_name if itemname is None else str(itemname).strip()
    order_thick = Decimal(str(item["thickness"])) if item["thickness"] is not None else dimensions(item["size"])[0]
    order_width = Decimal(str(item["width"])) if item["width"] is not None else dimensions(item["size"])[1]
    order_length = Decimal(str(item["length"])) if item["length"] is not None else dimensions(item["size"])[2]
    page = max(1, int(page or 1))
    page_size = max(1, min(200, int(page_size or 50)))
    base = {"orderid": orderid, "lineno": lineno, "page": page, "page_size": page_size,
            "itemname": search_name,
            "thickness_from": float(thickness_from) if thickness_from is not None else None,
            "thickness_to": float(thickness_to) if thickness_to is not None else None}
    # Only fixed SQL fragments are added here; every value stays a bound parameter.
    filters = ["s.companyid=%(companyid)s", "(s.qty>0 OR s.weight>0)", reservation_module.not_reserved_sql("s")]  # 예약 재고 제외
    params = {"companyid": companyid}
    if search_name and name_exact:
        # 품명 일치 (대소문자 · 앞뒤 공백 무시): 'GI SHEET' 는 'EGI SHEET' 를 찾지 않는다
        filters.append("(UPPER(BTRIM(s.itemname)) = UPPER(%(exact_name)s) OR UPPER(BTRIM(m.itemname)) = UPPER(%(exact_name)s))")
        params["exact_name"] = search_name
    elif search_name:
        filters.append("(s.itemname ILIKE %(pattern)s ESCAPE '\\' OR m.itemname ILIKE %(pattern)s ESCAPE '\\')")
        params["pattern"] = "%" + search_name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    if thickness_from is not None:
        filters.append("s.thickness >= %(t_from)s")
        params["t_from"] = thickness_from
    if thickness_to is not None:
        filters.append("s.thickness <= %(t_to)s")
        params["t_to"] = thickness_to
    surface_text = str(surface or "").strip()
    if surface_text:
        filters.append("(s.surfacename ILIKE %(surface)s ESCAPE '\\' OR s.surfacecode ILIKE %(surface)s ESCAPE '\\')")
        params["surface"] = _like_pattern(surface_text)
    # 제품명 · 강종 (입력한 경우만, 포함 검색)
    product_text = str(productname or "").strip()
    if product_text:
        filters.append("COALESCE(s.productname, '') ILIKE %(productname)s ESCAPE '\\'")
        params["productname"] = _like_pattern(product_text)
    grade_text = str(steelgrade or "").strip()
    if grade_text:
        filters.append("(s.materialname ILIKE %(steelgrade)s ESCAPE '\\' OR s.materialcode ILIKE %(steelgrade)s ESCAPE '\\')")
        params["steelgrade"] = _like_pattern(grade_text)
    if width is not None:
        filters.append("s.width = %(width)s")
        params["width"] = width
    if length is not None:
        filters.append("COALESCE(s.length, 0) = %(length)s")
        params["length"] = length
    warehouse_text = str(warehouse or "").strip()
    if warehouse_text:
        filters.append("(s.warehousecodename ILIKE %(warehouse)s ESCAPE '\\' OR s.warehousecode ILIKE %(warehouse)s ESCAPE '\\')")
        params["warehouse"] = _like_pattern(warehouse_text)
    where_sql = " AND ".join(filters)
    with connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        # Filtered, ordered and paged in the database (tenant scoped on both sides of the join).
        # Order: same size first, then same thickness, then nearest thickness, then larger quantity.
        cur.execute(f"""
            SELECT s.sourcetype AS stocksourcetype, s.sourceno AS stocksourceno,
                   s.sourceline AS stocksourceline,
                   s.itemcode, s.itemname, s.productname, s.materialcode, s.materialname,
                   s.surfacecode, s.surfacename, s.receiptdate,
                   s.thickness, s.width, s.length, s.qty, s.qtyunit, s.weight,
                   s.warehousecode, s.warehousecodename, m.itemname AS master_itemname,
                   m.itemtypecode,
                   EXISTS (
                     SELECT 1 FROM aiorder03t linked
                     WHERE linked.companyid=s.companyid
                       AND linked.stocksourcetype=s.sourcetype
                       AND linked.stocksourceno=s.sourceno
                       AND linked.stocksourceline=s.sourceline
                       AND NOT (linked.orderid=%(orderid)s AND linked.lineno=%(lineno)s)
                   ) AS matched_elsewhere,
                   {linked_orders_sql('s')} AS linked_refs,
                   COUNT(*) OVER () AS total_count
            FROM currentstock01t s LEFT JOIN itemcode01t m
              ON m.companyid=s.companyid AND m.itemcode=s.itemcode
            WHERE {where_sql}
            ORDER BY
              -- 가공 가능한 재고 먼저 (stock_fit_problem 과 같은 규칙: 기본 또는 90도 회전으로 제품이 들어감 · 코일 재고는 폭만 · 코일 주문은 검사 없음)
              CASE WHEN %(ow)s::numeric IS NULL OR COALESCE(%(ol)s::numeric, 0) <= 0 THEN 0
                   WHEN COALESCE(s.length, 0) <= 0 THEN CASE WHEN s.width >= %(ow)s::numeric THEN 0 ELSE 1 END
                   WHEN (%(ow)s::numeric <= s.width AND %(ol)s::numeric <= s.length)
                     OR (%(ow)s::numeric <= s.length AND %(ol)s::numeric <= s.width) THEN 0
                   ELSE 1 END,
              CASE WHEN %(ot)s::numeric IS NOT NULL AND s.thickness = %(ot)s::numeric
                         AND (%(ow)s::numeric IS NULL OR s.width IS NULL OR s.width = %(ow)s::numeric)
                         AND (%(ol)s::numeric IS NULL OR s.length IS NULL OR s.length = %(ol)s::numeric) THEN 1
                   WHEN %(ot)s::numeric IS NOT NULL AND s.thickness = %(ot)s::numeric THEN 2
                   ELSE 3 END,
              ABS(s.thickness - COALESCE(%(ot)s::numeric, 0)),
              s.receiptdate ASC NULLS LAST, s.qty DESC, s.width, s.itemcode, s.warehousecode, s.sourcetype, s.sourceno, s.sourceline
            LIMIT %(limit)s OFFSET %(offset)s
        """, {**params, "orderid": orderid, "lineno": lineno,
              "ot": order_thick, "ow": order_width, "ol": order_length,
              "limit": page_size, "offset": (page - 1) * page_size})
        rows = cur.fetchall()
        total = rows[0]["total_count"] if rows else 0
        if not rows and page > 1:
            # Requested page is past the end (e.g. after narrowing the filters): report the real total.
            cur.execute(f"""
                SELECT COUNT(*) AS total_count
                FROM currentstock01t s LEFT JOIN itemcode01t m
                  ON m.companyid=s.companyid AND m.itemcode=s.itemcode
                WHERE {where_sql}
            """, params)
            total = cur.fetchone()["total_count"]
    candidates = []
    for row in rows:
        row.pop("total_count", None)
        # 확정 가공계획이 잡은 재고 → 선택 창에서 회색 '계획확정' (연결 불가, 이 품목에 이미 연결된 공유 재고는 그대로 둘 수 있음)
        row["planned_by"] = ", ".join(split_refs(row.pop("linked_refs", None))[0]) or None
        thick, width, length = row["thickness"], row["width"], row["length"]
        row["size"] = " × ".join(format(value.normalize(), "f") for value in (thick, width, length) if value is not None)
        same_size = order_thick is not None and thick == order_thick and all(
            a is None or b is None or a == b for a, b in ((order_width, width), (order_length, length)))
        if same_size:
            category, reason, priority = "동일 규격", "주문 두께와 확인 가능한 치수가 일치", 1
        elif order_thick is not None and thick is not None and thick == order_thick:
            category, reason, priority = "두께 일치", "주문 두께 일치 · 폭/길이 확인 필요", 2
        else:
            category, priority = "현재고", 3
            reason = (f"주문 두께와 {format((thick - order_thick).normalize(), '+f')}mm 차이"
                      if order_thick is not None and thick is not None else "")
        candidates.append({**as_dict(row), "category": category, "reason": reason, "priority": priority,
                           "source_form": form_of(row["itemtypecode"]) or form_of(row["master_itemname"] or row["itemname"])})
    return {**base, "candidates": candidates, "total_candidates": int(total)}
