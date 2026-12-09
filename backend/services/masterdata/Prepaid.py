"""요금 단가 · 충전금 (0051).

화면: 어드민 › 서비스관리 › 충전금관리(모스코, PREPAID_BALANCE) · 설정 › 요금관리 › 충전금내역(고객사, PLAN_USAGE)
규칙:
  - 단가: billing_rate01t '*' 행이 기본값, 고객사 행의 빈 칸은 기본값. 계산서마다 발행할 때 단가(taxinvoice01t.fee)를 저장하므로 바꿔도 지난 건은 그대로.
  - 충전식(prepaid)인 고객사만 장부를 쓴다. 꺼져 있으면 후불(월말 청구). 발행할 때의 방식이 그 계산서에 끝까지 남는다.
  - 잔액 = 장부(prepaid_ledger01t) qty 합계. 장부는 추가만 한다 (DB 트리거가 수정 · 삭제를 막음). 금액은 모두 공급가, 입금액은 부가세 10%를 더한 값.
  - 계산서: 발행 요청 때 차감, 실패하면 전액 되돌림, 실패 뒤 발행완료로 바뀌면 다시 차감. 상태가 바뀔 때마다 sync_invoice 가
    '지금 빠져 있어야 할 금액'과 장부를 맞추므로 같은 웹훅이 여러 번 와도 한 번만 반영된다.
  - 잔액 부족: 정발행은 -overdraft 원까지, 수정발행은 막지 않는다.
  - AI: 성공했을 때만 뺀다. 그달 기본 제공(ai_free)을 먼저 쓰고 모자란 만큼 충전 횟수에서.
  - 잠금: 회사마다 하나(_lock). 전표 · 계산서 · 요청 행 잠금보다 나중에, 요금 설정 행보다 먼저 잡는다 → 서로 기다리다 멈추지 않는다.
"""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from psycopg2 import errors
from psycopg2.extras import Json, RealDictCursor

import db as _db
import idempotency
from security import CUSTOMER_SIDE_SQL

KST = ZoneInfo("Asia/Seoul")
KINDS = ("TAX", "AI")
DEFAULT = "*"
COMPANY_FIELDS = ("issue_fee", "amend_fee", "ai_free", "overdraft")                      # 고객사마다 다르게 정할 수 있는 값
NUMBER_FIELDS = COMPANY_FIELDS + ("low_balance", "ai_order_cost", "ai_chat_cost")        # 기본값에는 모두 있어야 한다
RATE_KEYS = ("prepaid",) + NUMBER_FIELDS + ("charge_amounts", "ai_packs", "bank_info")
USE_LABEL = {"ORDER": "AI 주문서인식", "CHAT": "AI 업무비서"}
NO_BALANCE = "충전금 잔액이 부족하여 발행할 수 없습니다. 충전금내역에서 충전해 주세요."


def _today() -> date:
    return datetime.now(KST).date()


def vat_of(supply: int) -> int:
    """부가세 10% (원 미만 반올림). 환불(음수)은 같은 크기의 음수."""
    return (int(supply) + 5) // 10 if supply >= 0 else -((-int(supply) + 5) // 10)


def _text(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


# ── 단가 ───────────────────────────────────────────────────────────
def rates(cursor, companyid: str) -> dict:
    """그 회사에 적용되는 값 (고객사 값 → 기본값)."""
    cursor.execute(
        """SELECT COALESCE(c.prepaid, FALSE), COALESCE(c.issue_fee, d.issue_fee), COALESCE(c.amend_fee, d.amend_fee),
                  COALESCE(c.ai_free, d.ai_free), COALESCE(c.overdraft, d.overdraft), d.low_balance, d.ai_order_cost, d.ai_chat_cost,
                  d.charge_amounts, d.ai_packs, COALESCE(d.bank_info, '')
             FROM billing_rate01t d LEFT JOIN billing_rate01t c ON c.companyid = %s AND c.companyid <> '*'
            WHERE d.companyid = '*'""",
        (companyid,),
    )
    row = cursor.fetchone()
    if not row:
        raise RuntimeError("billing_rate01t default row is missing (migration 0051)")
    return dict(zip(RATE_KEYS, row))


def _lock(cursor, companyid: str) -> None:
    cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"prepaid:{companyid}",))


def balance_of(cursor, companyid: str, kind: str) -> int:
    cursor.execute("SELECT COALESCE(SUM(qty), 0) FROM prepaid_ledger01t WHERE companyid = %s AND kind = %s", (companyid, kind))
    return int(cursor.fetchone()[0])


def _add(cursor, companyid: str, kind: str, entrytype: str, qty: int, actor: str | None, *, freeqty=0, supplyamt=0,
         ledgerdate: date | None = None, refkey=None, refno=None, requestid=None, cancelof=None, depositor=None, memo=None) -> int:
    """장부에 한 줄 (부르기 전에 _lock). 기록 뒤 잔액을 돌려준다."""
    balance = balance_of(cursor, companyid, kind) + qty
    cursor.execute(
        """INSERT INTO prepaid_ledger01t (companyid, companyname, kind, entrytype, qty, freeqty, balance, supplyamt, vat, ledgerdate,
                                          refkey, refno, requestid, cancelof, depositor, memo, created_by)
           VALUES (%s, (SELECT companyname FROM company01t WHERE companyid = %s), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (companyid, companyid, kind, entrytype, qty, freeqty, balance, supplyamt, vat_of(supplyamt), ledgerdate or _today(), refkey, refno,
         requestid, cancelof, depositor or None, memo or None, actor),
    )
    return balance


# ── 세금계산서 차감 · 되돌림 ────────────────────────────────────────
def sync_invoice(cursor, companyid: str, invoiceno: str, actor: str | None, *, first: bool = False) -> None:
    """계산서 상태에 맞게 장부를 맞춘다. 계산서를 저장 · 변경한 같은 트랜잭션의 맨 끝에서 부른다.
    first = 발행 요청을 만들 때 (충전식 고객사만 차감 시작, 정발행은 잔액 검사). 후불로 나간 계산서는 나중에도 장부에 들어오지 않는다."""
    rate = rates(cursor, companyid) if first else None
    if first and not rate["prepaid"]:
        return
    _lock(cursor, companyid)
    cursor.execute("SELECT status, fee, kind, clientref FROM taxinvoice01t WHERE companyid = %s AND invoiceno = %s", (companyid, invoiceno))
    row = cursor.fetchone()
    if not row:
        return
    status, fee, kind, clientref = row
    cursor.execute("SELECT COUNT(*), COALESCE(SUM(qty), 0) FROM prepaid_ledger01t WHERE companyid = %s AND refkey = %s AND kind = 'TAX'",
                   (companyid, clientref))
    count, net = cursor.fetchone()
    if not first and not count:
        return
    diff = (0 if status == "FAILED" else -int(fee)) - int(net)
    if not diff:
        return
    if first and kind == "ISSUE" and balance_of(cursor, companyid, "TAX") + diff < -rate["overdraft"]:
        raise ValueError(NO_BALANCE)
    _add(cursor, companyid, "TAX", "USE" if diff < 0 else "RETURN", diff, actor, refkey=clientref, refno=invoiceno)


# ── AI 횟수 ────────────────────────────────────────────────────────
def ai_state(cursor, companyid: str, rate: dict | None = None) -> dict:
    rate = rate or rates(cursor, companyid)
    cursor.execute(
        """SELECT COALESCE(SUM(qty), 0), COALESCE(SUM(freeqty) FILTER (WHERE ledgerdate >= %s), 0)
             FROM prepaid_ledger01t WHERE companyid = %s AND kind = 'AI'""",
        (_today().replace(day=1), companyid),
    )
    balance, used = (int(v) for v in cursor.fetchone())
    return {"free": rate["ai_free"], "free_used": used, "free_left": max(0, rate["ai_free"] - used), "balance": balance}


def ai_check(cursor, companyid: str, feature: str) -> str | None:
    """AI 요청을 받기 전: 남은 횟수로 이번 요청까지 (지금 처리 중인 요청 포함) 되는지. 안 되면 안내 문구, 되거나 후불이면 None."""
    rate = rates(cursor, companyid)
    cost = {"ORDER": rate["ai_order_cost"], "CHAT": rate["ai_chat_cost"]}
    if not rate["prepaid"] or not cost[feature]:
        return None
    _lock(cursor, companyid)
    cursor.execute(
        """SELECT (SELECT COUNT(*) FROM aiorderusage01t WHERE companyid = %s AND status IN ('queued', 'processing') AND created_at > now() - interval '1 hour'),
                  (SELECT COUNT(*) FROM aichatusage01t WHERE companyid = %s AND status = 'processing' AND createdat > now() - interval '1 hour')""",
        (companyid, companyid),
    )
    orders, chats = cursor.fetchone()
    need = cost[feature] + orders * cost["ORDER"] + chats * cost["CHAT"]
    state = ai_state(cursor, companyid, rate)
    if state["free_left"] + max(0, state["balance"]) < need:
        return "AI 남은 횟수가 부족합니다. 충전금내역에서 충전해 주세요."
    return None


def ai_use(cursor, companyid: str, feature: str, request_id: str, actor: str | None) -> None:
    """AI 가 성공했을 때 같은 트랜잭션에서. 같은 요청은 한 번만."""
    rate = rates(cursor, companyid)
    cost = rate["ai_order_cost"] if feature == "ORDER" else rate["ai_chat_cost"]
    if not rate["prepaid"] or not cost:
        return
    _lock(cursor, companyid)
    cursor.execute("SELECT 1 FROM prepaid_ledger01t WHERE companyid = %s AND refkey = %s AND kind = 'AI'", (companyid, request_id))
    if cursor.fetchone():
        return
    free = min(cost, ai_state(cursor, companyid, rate)["free_left"])
    _add(cursor, companyid, "AI", "USE", free - cost, actor, freeqty=free, refkey=request_id, refno=USE_LABEL[feature])


# ── 모스코: 충전 · 무상 지급 · 환불 · 충전 취소 · 요청 반려 ─────────
def _customer(cursor, companyid: str) -> None:
    cursor.execute("SELECT 1 FROM company01t c WHERE c.companyid = %s AND " + CUSTOMER_SIDE_SQL, (companyid,))
    if not cursor.fetchone():
        raise LookupError("고객사를 찾을 수 없습니다.")


def _pack_price(rate: dict, count: int) -> int:
    for pack in rate["ai_packs"] or []:
        if int(pack["count"]) == count:
            return int(pack["price"])
    raise ValueError("AI 충전 묶음을 다시 선택해 주세요.")


def _take_request(cursor, companyid: str, kind: str, requestid: int, actor: str) -> tuple[int, int, str]:
    """입금을 확인한 요청을 완료로 바꾸고 (횟수 · 금액, 안내한 공급가, 입금자명)을 돌려준다."""
    cursor.execute("SELECT kind, qty, supplyamt, status, depositor FROM prepaid_request01t WHERE requestid = %s AND companyid = %s FOR UPDATE",
                   (requestid, companyid))
    row = cursor.fetchone()
    if not row or row[0] != kind:
        raise LookupError("충전 요청을 찾을 수 없습니다.")
    if row[3] != "PENDING":
        raise ValueError("이미 처리되었거나 취소된 충전 요청입니다.")
    cursor.execute("UPDATE prepaid_request01t SET status = 'DONE', updatedat = now(), updated_by = %s WHERE requestid = %s", (actor, requestid))
    return row[1], row[2], row[4]


def add_entry(actor: str, data: dict) -> dict:
    """entrytype CHARGE(입금 확인) · GIFT(무상) · PAYBACK(잔액 환불). 충전 · 무상 지급을 하면 그 고객사는 충전식으로 바뀐다."""
    companyid, kind, entrytype, qty = data["companyid"], data["kind"], data["entrytype"], int(data["qty"])
    memo, depositor, day = _text(data.get("memo"), 200), _text(data.get("depositor"), 50), data.get("ledgerdate") or _today()
    requestid = data.get("requestid") if entrytype == "CHARGE" else None
    if day > _today():
        raise ValueError("처리일은 오늘 이후로 할 수 없습니다.")
    if entrytype != "CHARGE" and not memo:
        raise ValueError("사유를 입력해 주세요.")
    with _db.connect() as connection, connection.cursor() as cursor:
        _customer(cursor, companyid)
        idempotency.claim(cursor, companyid, data, "PREPAID", actor)
        supply = 0
        if entrytype == "CHARGE":
            asked, asked_supply, asked_name = _take_request(cursor, companyid, kind, requestid, actor) if requestid else (None, 0, "")
            depositor = depositor or asked_name
            if kind == "TAX":
                supply = qty
            else:   # 요청한 묶음이면 요청할 때 안내한 가격 그대로 (그사이 가격을 바꿨어도)
                supply = asked_supply if asked == qty else _pack_price(rates(cursor, companyid), qty)
        elif entrytype == "PAYBACK":
            supply = -(qty if kind == "TAX" else int(data.get("supplyamt") or 0))
        _lock(cursor, companyid)
        if entrytype == "PAYBACK":
            if qty > balance_of(cursor, companyid, kind):
                raise ValueError("남은 잔액보다 많이 환불할 수 없습니다.")
        else:
            cursor.execute(
                """INSERT INTO billing_rate01t (companyid, prepaid, created_by) VALUES (%s, TRUE, %s)
                   ON CONFLICT (companyid) DO UPDATE SET prepaid = TRUE, updatedat = now(), updated_by = EXCLUDED.created_by
                   WHERE NOT billing_rate01t.prepaid""",
                (companyid, actor),
            )
        balance = _add(cursor, companyid, kind, entrytype, -qty if entrytype == "PAYBACK" else qty, actor, supplyamt=supply,
                       ledgerdate=day, requestid=requestid, depositor=depositor, memo=memo)
    return {"balance": balance}


def cancel_entry(actor: str, ledgerid: int, memo: str) -> dict:
    """잘못 넣은 충전 · 무상 지급을 반대 기록으로 되돌린다 (이미 쓴 만큼은 잔액이 음수가 될 수 있다)."""
    memo = _text(memo, 200)
    if not memo:
        raise ValueError("취소 사유를 입력해 주세요.")
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT companyid, kind, entrytype, qty, supplyamt FROM prepaid_ledger01t WHERE ledgerid = %s", (ledgerid,))
        row = cursor.fetchone()
        if not row or row[2] not in ("CHARGE", "GIFT"):
            raise LookupError("취소할 충전 기록을 찾을 수 없습니다.")
        companyid, kind, _, qty, supply = row
        _lock(cursor, companyid)
        cursor.execute("SELECT 1 FROM prepaid_ledger01t WHERE cancelof = %s", (ledgerid,))
        if cursor.fetchone():
            raise ValueError("이미 취소한 충전입니다.")
        return {"balance": _add(cursor, companyid, kind, "CANCEL", -qty, actor, supplyamt=-supply, cancelof=ledgerid, memo=memo)}


def close_request(actor: str, requestid: int, status: str, companyid: str | None = None, memo: str = "") -> None:
    """대기 중인 요청을 끝낸다: 모스코 = 반려(REJECTED · 사유 필수), 고객사 = 자기 요청 취소(CANCELED · companyid 필수)."""
    memo = _text(memo, 200)
    if status == "REJECTED" and not memo:
        raise ValueError("반려 사유를 입력해 주세요.")
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """UPDATE prepaid_request01t SET status = %s, memo = %s, updatedat = now(), updated_by = %s
                WHERE requestid = %s AND status = 'PENDING' AND (%s::varchar IS NULL OR companyid = %s)""",
            (status, memo or None, actor, requestid, companyid, companyid),
        )
        if cursor.rowcount != 1:
            raise ValueError("이미 처리되었거나 취소된 충전 요청입니다.")


# ── 모스코: 요금 설정 ──────────────────────────────────────────────
def get_rates(companyid: str = DEFAULT) -> dict:
    """화면 입력값 (고객사 행은 비어 있으면 None = 기본값) + 변경 이력."""
    with _db.connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute("SELECT * FROM billing_rate01t WHERE companyid = ANY(%s)", ([DEFAULT, companyid],))
        found = {row["companyid"]: row for row in cursor.fetchall()}
        cursor.execute(
            """SELECT a.createdat, COALESCE(u.username, a.created_by, '') AS who, a.old_data, a.new_data
                 FROM audit_log01t a
                 LEFT JOIN LATERAL (SELECT username FROM user01t WHERE LOWER(email) = LOWER(a.created_by) ORDER BY (companyid = '001') DESC LIMIT 1) u ON TRUE
                WHERE a.tablename = 'billing_rate01t' AND a.companyid = %s ORDER BY a.auditid DESC LIMIT 50""",
            (companyid,),
        )
        logs = cursor.fetchall()
    history_rows = []
    for log in logs:
        old, new = log["old_data"] or {}, log["new_data"] or {}
        changes = [{"key": k, "old": old.get(k), "new": new.get(k)} for k in RATE_KEYS if (old.get(k) or None if k == "prepaid" else old.get(k))
                   != (new.get(k) or None if k == "prepaid" else new.get(k))]
        if changes and (old or companyid != DEFAULT):   # 처음 설치할 때 들어간 기본값은 변경이 아니다
            history_rows.append({"at": log["createdat"].astimezone(KST).strftime("%Y-%m-%d %H:%M"), "who": log["who"], "changes": changes})
    own = found.get(companyid) or {}
    return {"default": {k: found[DEFAULT][k] for k in RATE_KEYS}, "value": {k: own.get(k) for k in RATE_KEYS}, "history": history_rows}


def save_default(actor: str, data: dict) -> None:
    packs = sorted(({"count": int(p["count"]), "price": int(p["price"])} for p in data["ai_packs"]), key=lambda p: p["count"])
    if len({p["count"] for p in packs}) != len(packs):
        raise ValueError("AI 충전 묶음의 횟수가 겹칩니다.")
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            "UPDATE billing_rate01t SET " + ", ".join(f"{k} = %({k})s" for k in NUMBER_FIELDS)
            + ", charge_amounts = %(amounts)s, ai_packs = %(packs)s, bank_info = %(bank)s, updatedat = now(), updated_by = %(actor)s WHERE companyid = '*'",
            {**{k: int(data[k]) for k in NUMBER_FIELDS}, "amounts": Json(sorted({int(v) for v in data["charge_amounts"]})), "packs": Json(packs),
             "bank": _text(data.get("bank_info"), 200), "actor": actor},
        )


def save_company(actor: str, companyid: str, data: dict) -> None:
    """고객사 예외 단가 · 충전식 여부. 충전해 둔 잔액이 있으면 후불로 되돌릴 수 없다."""
    with _db.connect() as connection, connection.cursor() as cursor:
        _customer(cursor, companyid)
        _lock(cursor, companyid)
        if not data["prepaid"] and any(balance_of(cursor, companyid, kind) for kind in KINDS):
            raise ValueError("충전금 잔액이 남아 있거나 부족분이 있어 후불로 바꿀 수 없습니다. 잔액을 먼저 0으로 정리해 주세요.")
        cursor.execute(
            """INSERT INTO billing_rate01t (companyid, prepaid, issue_fee, amend_fee, ai_free, overdraft, created_by) VALUES (%s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (companyid) DO UPDATE SET prepaid = EXCLUDED.prepaid, issue_fee = EXCLUDED.issue_fee, amend_fee = EXCLUDED.amend_fee,
                   ai_free = EXCLUDED.ai_free, overdraft = EXCLUDED.overdraft, updatedat = now(), updated_by = EXCLUDED.created_by""",
            (companyid, bool(data["prepaid"]), *(data.get(k) for k in COMPANY_FIELDS), actor),
        )


# ── 조회 ───────────────────────────────────────────────────────────
def _request(row: dict) -> dict:
    return {**{k: row[k] for k in ("requestid", "companyid", "kind", "qty", "supplyamt", "vat", "depositor", "status", "memo")},
            "at": row["createdat"].astimezone(KST).strftime("%Y-%m-%d %H:%M")}


def admin_list() -> dict:
    """고객사별 충전금 + 위쪽 합계."""
    month = _today().replace(day=1)
    with _db.connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """SELECT c.companyid, c.companyname, c.company_status, COALESCE(r.prepaid, FALSE) AS prepaid,
                      COALESCE(r.issue_fee, d.issue_fee) AS issue_fee, COALESCE(r.amend_fee, d.amend_fee) AS amend_fee,
                      COALESCE(l.tax, 0)::bigint AS balance, COALESCE(l.ai, 0)::bigint AS ai_balance,
                      GREATEST(0, COALESCE(r.ai_free, d.ai_free) - COALESCE(l.free_used, 0))::int AS ai_free_left,
                      l.last_charge, d.low_balance
                 FROM company01t c
                 JOIN billing_rate01t d ON d.companyid = '*'
                 LEFT JOIN billing_rate01t r ON r.companyid = c.companyid
                 LEFT JOIN (SELECT p.companyid, SUM(p.qty) FILTER (WHERE p.kind = 'TAX') AS tax, SUM(p.qty) FILTER (WHERE p.kind = 'AI') AS ai,
                                   SUM(p.freeqty) FILTER (WHERE p.ledgerdate >= %s) AS free_used,
                                   MAX(p.ledgerdate) FILTER (WHERE p.entrytype = 'CHARGE' AND x.ledgerid IS NULL) AS last_charge
                              FROM prepaid_ledger01t p LEFT JOIN prepaid_ledger01t x ON x.cancelof = p.ledgerid
                             GROUP BY p.companyid) l ON l.companyid = c.companyid
                WHERE """ + CUSTOMER_SIDE_SQL + " ORDER BY c.companyname, c.companyid",
            (month,),
        )
        items = [dict(row) for row in cursor.fetchall()]
        cursor.execute("SELECT * FROM prepaid_request01t WHERE status = 'PENDING' ORDER BY requestid")
        requests = [_request(row) for row in cursor.fetchall()]
        cursor.execute(
            """SELECT COALESCE(SUM(supplyamt) FILTER (WHERE kind = 'TAX'), 0)::bigint AS tax, COALESCE(SUM(supplyamt) FILTER (WHERE kind = 'AI'), 0)::bigint AS ai
                 FROM prepaid_ledger01t WHERE ledgerdate >= %s""",
            (month,),
        )
        paid = cursor.fetchone()
    for item in items:
        low = item.pop("low_balance")
        item["last_charge"] = item["last_charge"].isoformat() if item["last_charge"] else None
        item["requests"] = [r for r in requests if r["companyid"] == item["companyid"]]
        item["status"] = "후불" if not item["prepaid"] else "소진" if item["balance"] <= 0 else "부족" if item["balance"] < low else "정상"
    return {"items": items, "summary": {
        "month": month.strftime("%Y-%m"), "requests": sum(len(i["requests"]) for i in items), "prepaid": sum(1 for i in items if i["prepaid"]),
        "balance": sum(i["balance"] for i in items), "paid_tax": paid["tax"], "paid_ai": paid["ai"],
        "low": sum(1 for i in items if i["status"] == "부족"), "empty": sum(1 for i in items if i["status"] == "소진")}}


def history(companyid: str, kind: str, date_from: date, date_to: date, page: int = 1, size: int = 15, q: str = "", admin: bool = False) -> dict:
    """충전 · 차감 내역 (기록한 날 기준 · 최근 것부터). 합계는 조회한 기간 전체."""
    where = """FROM prepaid_ledger01t p
               LEFT JOIN LATERAL (SELECT username FROM user01t u WHERE LOWER(u.email) = LOWER(p.created_by) ORDER BY (u.companyid = p.companyid) DESC LIMIT 1) u ON TRUE
               LEFT JOIN taxinvoice01t t ON t.companyid = p.companyid AND t.clientref = p.refkey
              WHERE p.companyid = %(companyid)s AND p.kind = %(kind)s
                AND p.createdat >= (%(first)s::date::timestamp AT TIME ZONE 'Asia/Seoul')
                AND p.createdat < ((%(last)s::date + 1)::timestamp AT TIME ZONE 'Asia/Seoul')"""
    params = {"companyid": companyid, "kind": kind, "first": date_from, "last": date_to, "size": size, "skip": (page - 1) * size}
    if q.strip():   # 사용자 이름. 모스코가 처리한 기록은 고객사 화면에 '운영사'로만 보이므로 이름으로 찾지 않는다
        where += " AND u.username ILIKE %(q)s" + ("" if admin else " AND p.entrytype IN ('USE', 'RETURN')")
        params["q"] = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    with _db.connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute("SELECT COUNT(*) AS count, COALESCE(SUM(p.qty) FILTER (WHERE p.entrytype NOT IN ('USE', 'RETURN')), 0)::bigint AS charged, "
                       "COALESCE(-SUM(p.qty) FILTER (WHERE p.entrytype IN ('USE', 'RETURN')), 0)::bigint AS used, COALESCE(SUM(p.freeqty), 0)::bigint AS free " + where, params)
        total = dict(cursor.fetchone())
        cursor.execute("""SELECT p.*, u.username, t.customname, t.kind AS invoicekind,
                                 EXISTS (SELECT 1 FROM prepaid_ledger01t x WHERE x.cancelof = p.ledgerid) AS canceled """
                       + where + " ORDER BY p.ledgerid DESC LIMIT %(size)s OFFSET %(skip)s", params)
        rows = cursor.fetchall()
    keys = ("ledgerid", "entrytype", "qty", "freeqty", "balance", "supplyamt", "vat", "refno", "depositor", "memo", "customname", "invoicekind", "canceled")
    return {"total": total, "items": [{
        **{k: row[k] for k in keys}, "ledgerdate": row["ledgerdate"].isoformat(), "at": row["createdat"].astimezone(KST).strftime("%Y-%m-%d %H:%M"),
        "who": (row["username"] or "자동") if admin or row["entrytype"] in ("USE", "RETURN") else "운영사"} for row in rows]}


def _months(date_from: date, date_to: date) -> list[str]:
    first, last = date_from.year * 12 + date_from.month - 1, date_to.year * 12 + date_to.month - 1
    if date_to < date_from:
        raise ValueError("시작일은 종료일보다 늦을 수 없습니다.")
    if last - first >= 24:
        raise ValueError("조회 기간은 24개월까지 선택할 수 있습니다.")
    return [f"{m // 12:04d}-{m % 12 + 1:02d}" for m in range(first, last + 1)]


def my(companyid: str, date_from: date, date_to: date) -> dict:
    """고객사 충전금내역: 요금제 · 잔액 · 월별 요약 · 충전 요청."""
    months = _months(date_from, date_to)
    this = _today().strftime("%Y-%m")
    with _db.connect() as connection, connection.cursor() as cursor:
        rate = rates(cursor, companyid)
        ai = ai_state(cursor, companyid, rate)
        balance = balance_of(cursor, companyid, "TAX")
        cursor.execute(
            """SELECT COALESCE(c.plan_code, 'BASIC'), COALESCE(c.licensed_seats, 0), COALESCE(l.unit_price, 0), c.license_start, c.license_end,
                      (c.license_start IS NOT NULL AND date_trunc('month', c.license_start) <= %(m)s::date
                       AND (c.license_end IS NULL OR date_trunc('month', c.license_end) >= %(m)s::date))
                 FROM company01t c LEFT JOIN company_license01t l ON l.companyid = c.companyid WHERE c.companyid = %(c)s""",
            {"m": f"{this}-01", "c": companyid},
        )
        plan, seats, price, start, end, active = cursor.fetchone()
        cursor.execute("SELECT to_char(charge_month, 'YYYY-MM'), amount FROM company_license_charge01t WHERE companyid = %s", (companyid,))
        license_of = {m: int(a) for m, a in cursor.fetchall()}
        if active:
            license_of.setdefault(this, int(seats * price))
        # 계산서 이용료: 충전식 = 차감한 달, 후불 = 작성일자의 달. 한 장은 한쪽에만 들어간다
        cursor.execute(
            """SELECT m, SUM(amount), SUM(cnt) FROM (
                   SELECT to_char(createdat AT TIME ZONE 'Asia/Seoul', 'YYYY-MM') AS m, -qty AS amount, CASE entrytype WHEN 'USE' THEN 1 ELSE -1 END AS cnt
                     FROM prepaid_ledger01t WHERE companyid = %(c)s AND kind = 'TAX' AND entrytype IN ('USE', 'RETURN')
                   UNION ALL
                   SELECT to_char(t.writedate, 'YYYY-MM'), t.fee, 1 FROM taxinvoice01t t
                    WHERE t.companyid = %(c)s AND t.status = 'ISSUED'
                      AND NOT EXISTS (SELECT 1 FROM prepaid_ledger01t p WHERE p.companyid = t.companyid AND p.refkey = t.clientref)) x GROUP BY m""",
            {"c": companyid},
        )
        tax_of = {m: (int(a), int(n)) for m, a, n in cursor.fetchall()}
        cursor.execute(
            """SELECT to_char(ledgerdate, 'YYYY-MM'), SUM(supplyamt), SUM(qty) FROM prepaid_ledger01t
                WHERE companyid = %s AND kind = 'AI' AND supplyamt <> 0 GROUP BY 1""",
            (companyid,),
        )
        ai_of = {m: (int(a), int(n)) for m, a, n in cursor.fetchall()}
        with connection.cursor(cursor_factory=RealDictCursor) as rows:
            rows.execute("SELECT * FROM prepaid_request01t WHERE companyid = %s ORDER BY requestid DESC LIMIT 10", (companyid,))
            requests = [_request(row) for row in rows.fetchall()]
    none = (0, 0)
    return {
        "prepaid": rate["prepaid"],
        "plan": {"code": plan, "seats": seats, "unit_price": int(price), "amount": int(seats * price) if active else 0,
                 "start": start.isoformat() if start else None, "end": end.isoformat() if end else None},
        "tax": {"balance": balance, **{k: rate[k] for k in ("issue_fee", "amend_fee", "overdraft", "low_balance")}},
        "ai": {**ai, "order_cost": rate["ai_order_cost"], "chat_cost": rate["ai_chat_cost"]},
        "options": {k: rate[k] for k in ("charge_amounts", "ai_packs", "bank_info")},
        "months": [{"month": m, "current": m == this, "license": license_of.get(m, 0), "tax": tax_of.get(m, none)[0], "tax_count": tax_of.get(m, none)[1],
                    "ai": ai_of.get(m, none)[0], "ai_count": ai_of.get(m, none)[1]} for m in months],
        "requests": requests,
    }


def create_request(user: dict, kind: str, qty: int, depositor: str) -> dict:
    """고객사 충전 요청 (충전식 고객사만). 금액 · 가격은 서버의 요금 설정으로 정한다."""
    companyid, depositor = user["companyid"], _text(depositor, 50)
    if not depositor:
        raise ValueError("입금자명을 입력해 주세요.")
    try:
        with _db.connect() as connection, connection.cursor() as cursor:
            rate = rates(cursor, companyid)
            if not rate["prepaid"]:
                raise ValueError("충전식으로 이용 중인 고객사만 충전을 요청할 수 있습니다. 관리자에게 문의해 주세요.")
            if kind == "TAX" and qty not in (rate["charge_amounts"] or []):
                raise ValueError("충전 금액을 다시 선택해 주세요.")
            supply = qty if kind == "TAX" else _pack_price(rate, qty)
            cursor.execute(
                """INSERT INTO prepaid_request01t (companyid, companyname, kind, qty, supplyamt, vat, depositor, created_by)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING requestid""",
                (companyid, user.get("companyname"), kind, qty, supply, vat_of(supply), depositor, user.get("email")),
            )
            return {"requestid": cursor.fetchone()[0], "supplyamt": supply, "vat": vat_of(supply)}
    except errors.UniqueViolation as error:
        raise ValueError("이미 보낸 충전 요청이 있습니다. 처리된 뒤 다시 요청해 주세요.") from error
