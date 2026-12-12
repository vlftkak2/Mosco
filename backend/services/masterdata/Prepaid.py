"""요금 단가 · 충전금 (0051 · 0055).

화면: 어드민 › 서비스관리 › 충전금관리(모스코, PREPAID_BALANCE) · 설정 › 요금관리 › 충전금현황(고객사, PLAN_USAGE)
규칙:
  - 단가: billing_rate01t '*' 행이 기본값, 고객사 행의 빈 칸은 기본값. 계산서마다 발행할 때 단가(taxinvoice01t.fee)를 저장하므로 바꿔도 지난 건은 그대로.
  - 12/11: 후불은 없앴다. 고객사는 모두 충전식(장부 사용), 모스코 · 모스코 사업장(security.PLATFORM_SIDE_SQL)은 차감하지 않는다.
  - 잔액은 고객사마다 하나(원). 계산서와 AI 가 같이 쓴다 (12/09). 잔액 = 장부(prepaid_ledger01t) qty 합계.
    장부는 추가만 한다 (DB 트리거가 수정 · 삭제를 막음). 금액은 모두 공급가, 입금액은 부가세 10%를 더한 값.
  - 모스코가 하는 일은 입금 충전 · 환불 두 가지 (+ 잘못 넣은 충전 취소).
  - 계산서: 발행 요청 때 차감. 12/12 결정 "볼타 API 로 비용이 나갈 수 있는 건은 전부 차감": 볼타가 접수한 건(issuancekey 있음)은
    나중에 실패해도 되돌리지 않는다. 볼타가 접수하지 않은 실패(요청 단계 거절 · 접수 안 됨)만 전액 되돌림 (billable_invoice).
    실패 뒤 발행완료로 바뀌면 다시 차감. 상태가 바뀔 때마다 sync_invoice 가
    '지금 빠져 있어야 할 금액'과 장부를 맞추므로 같은 웹훅이 여러 번 와도 한 번만 반영된다.
  - 잔액 부족: 정발행은 -overdraft 원까지, 수정발행은 막지 않는다.
  - AI: 성공했을 때만 뺀다. 실제 원가(달러) × 환율(usd_krw) × 배수(ai_markup_pct %)를 원 단위로 올림.
    원가 · 배수는 모스코 화면에만 보인다 (장부 cost_krw). 잔액이 0원 이하면 새 AI 요청을 받지 않는다.
  - 잠금: 회사마다 하나(_lock). 전표 · 계산서 · 요청 행 잠금보다 나중에, 요금 설정 행보다 먼저 잡는다 → 서로 기다리다 멈추지 않는다.
"""
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from zoneinfo import ZoneInfo

from psycopg2 import errors
from psycopg2.extras import Json, RealDictCursor

import db as _db
import idempotency
from security import CUSTOMER_SIDE_SQL, PLATFORM_SIDE_SQL

KST = ZoneInfo("Asia/Seoul")
DEFAULT = "*"
COMPANY_FIELDS = ("issue_fee", "amend_fee", "overdraft")                                 # 고객사마다 다르게 정할 수 있는 값
NUMBER_FIELDS = COMPANY_FIELDS + ("low_balance", "ai_markup_pct", "usd_krw")             # 기본값에는 모두 있어야 한다
RATE_KEYS = NUMBER_FIELDS + ("charge_amounts", "bank_info")
USE_LABEL = {"ORDER": "AI 주문서인식", "CHAT": "AI 업무비서"}
NO_BALANCE = "충전금 잔액이 부족하여 발행할 수 없습니다. 충전금현황에서 충전해 주세요."
NO_AI_BALANCE = "충전금 잔액이 없어 AI를 사용할 수 없습니다. 충전금현황에서 충전해 주세요."


def _today() -> date:
    return datetime.now(KST).date()


def vat_of(supply: int) -> int:
    """부가세 10% (원 미만 반올림). 환불(음수)은 같은 크기의 음수."""
    return (int(supply) + 5) // 10 if supply >= 0 else -((-int(supply) + 5) // 10)


def _text(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


# ── 단가 ───────────────────────────────────────────────────────────
def rates(cursor, companyid: str) -> dict:
    """그 회사에 적용되는 값 (고객사 값 → 기본값). prepaid = 충전금을 쓰는 회사인지 = 고객사 (모스코 · 모스코 사업장은 False)."""
    cursor.execute(
        """SELECT NOT EXISTS (SELECT 1 FROM company01t c WHERE c.companyid = %s AND """ + PLATFORM_SIDE_SQL + """),
                  COALESCE(c.issue_fee, d.issue_fee), COALESCE(c.amend_fee, d.amend_fee),
                  COALESCE(c.overdraft, d.overdraft), d.low_balance, d.ai_markup_pct, d.usd_krw, d.charge_amounts, COALESCE(d.bank_info, '')
             FROM billing_rate01t d LEFT JOIN billing_rate01t c ON c.companyid = %s AND c.companyid <> '*'
            WHERE d.companyid = '*'""",
        (companyid, companyid),
    )
    row = cursor.fetchone()
    if not row:
        raise RuntimeError("billing_rate01t default row is missing (migration 0051)")
    return dict(zip(("prepaid",) + RATE_KEYS, row))


def _lock(cursor, companyid: str) -> None:
    cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"prepaid:{companyid}",))


def balance_of(cursor, companyid: str) -> int:
    """충전금 잔액 (원 · 계산서와 AI 공용) = 마지막 줄에 적힌 잔액.
    줄마다 회사 잠금(_lock) 안에서 '앞 잔액 + 금액'으로 적으므로 다시 더하지 않는다 (장부가 커져도 한 줄만 읽음, 0056 인덱스)."""
    cursor.execute("SELECT balance FROM prepaid_ledger01t WHERE companyid = %s ORDER BY ledgerid DESC LIMIT 1", (companyid,))
    row = cursor.fetchone()
    return int(row[0]) if row else 0


def _add(cursor, companyid: str, kind: str, entrytype: str, qty: int, actor: str | None, *, cost_krw=0, supplyamt=0,
         ledgerdate: date | None = None, refkey=None, refno=None, requestid=None, cancelof=None, depositor=None, memo=None) -> int:
    """장부에 한 줄 (부르기 전에 _lock). 기록 뒤 잔액을 돌려준다."""
    balance = balance_of(cursor, companyid) + qty
    cursor.execute(
        """INSERT INTO prepaid_ledger01t (companyid, companyname, kind, entrytype, qty, cost_krw, balance, supplyamt, vat, ledgerdate,
                                          refkey, refno, requestid, cancelof, depositor, memo, created_by)
           VALUES (%s, (SELECT companyname FROM company01t WHERE companyid = %s), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (companyid, companyid, kind, entrytype, qty, cost_krw, balance, supplyamt, vat_of(supplyamt), ledgerdate or _today(), refkey, refno,
         requestid, cancelof, depositor or None, memo or None, actor),
    )
    return balance


# ── 세금계산서 차감 · 되돌림 ────────────────────────────────────────
def billable_invoice(status: str, issuancekey) -> bool:
    """이용료를 받아야 하는 계산서인가 (12/12 결정): 실패가 아니거나, 실패여도 볼타가 접수했던 건(볼타 비용이 나갈 수 있음).
    볼타가 접수하지 않은 실패(요청 단계 거절 · 접수 안 됨 · 볼타 키 · 포인트 문제로 거절)만 받지 않는다.
    같은 기준의 SQL: BILLABLE_SQL (이용현황 · 이용료 탭 집계)."""
    return status != "FAILED" or bool(issuancekey)


BILLABLE_SQL = "(t.status <> 'FAILED' OR t.issuancekey IS NOT NULL)"            # 별칭 t = taxinvoice01t
CHARGED_FAIL_SQL = "(t.status = 'FAILED' AND t.issuancekey IS NOT NULL)"        # 이용료를 받는 실패 (볼타 접수 뒤 실패)


def sync_invoice(cursor, companyid: str, invoiceno: str, actor: str | None, *, first: bool = False) -> None:
    """계산서 상태에 맞게 장부를 맞춘다. 계산서를 저장 · 변경한 같은 트랜잭션의 맨 끝에서 부른다.
    first = 발행 요청을 만들 때 (고객사만 차감 시작, 정발행은 잔액 검사). 모스코 쪽 계산서는 장부에 들어오지 않는다."""
    rate = rates(cursor, companyid) if first else None
    if first and not rate["prepaid"]:
        return
    _lock(cursor, companyid)
    cursor.execute("SELECT status, fee, kind, clientref, issuancekey FROM taxinvoice01t WHERE companyid = %s AND invoiceno = %s",
                   (companyid, invoiceno))
    row = cursor.fetchone()
    if not row:
        return
    status, fee, kind, clientref, issuancekey = row
    cursor.execute("SELECT COUNT(*), COALESCE(SUM(qty), 0) FROM prepaid_ledger01t WHERE companyid = %s AND refkey = %s AND kind = 'TAX'",
                   (companyid, clientref))
    count, net = cursor.fetchone()
    if not first and not count:
        return
    diff = (-int(fee) if billable_invoice(status, issuancekey) else 0) - int(net)
    if not diff:
        return
    if first and kind == "ISSUE" and balance_of(cursor, companyid) + diff < -rate["overdraft"]:
        raise ValueError(NO_BALANCE)
    _add(cursor, companyid, "TAX", "USE" if diff < 0 else "RETURN", diff, actor, refkey=clientref, refno=invoiceno)


# ── AI 이용료 ──────────────────────────────────────────────────────
def ai_price(rate: dict, cost_usd) -> tuple[int, int]:
    """(차감액, 원가) 원 단위 올림. 원가 = 달러 × 환율, 차감액 = 원가 × 배수."""
    cost = Decimal(str(cost_usd or 0)) * int(rate["usd_krw"] or 0)
    price = cost * int(rate["ai_markup_pct"] or 0) / 100
    return int(price.to_integral_value(ROUND_CEILING)), int(cost.to_integral_value(ROUND_CEILING))


def ai_check(cursor, companyid: str, feature: str) -> str | None:   # noqa: ARG001 (기능마다 기준이 같다)
    """AI 요청을 받기 전: 고객사는 잔액이 남아 있어야 한다. 안 되면 안내 문구, 되거나 모스코 쪽이면 None.
    12/12: 같은 회사의 동시 요청이 모두 같은 잔액을 보고 통과해 충전금이 크게 마이너스가 되던 것을 막는다 →
      회사 잠금 안에서 '처리 중인 AI 요청의 예약 금액(reserved_usd × 환율 × 배수)'을 잔액에서 빼고 본다.
      부르는 쪽은 같은 트랜잭션에서 처리 중 행(예약)을 넣으므로, 다음 요청은 앞 요청의 예약을 보고 판단한다.
      멈춘 요청이 예약을 계속 잡지 않게 최근 것만 센다 (업무비서 10분 · 주문서인식 30분)."""
    rate = rates(cursor, companyid)
    if not rate["prepaid"]:
        return None
    _lock(cursor, companyid)
    cursor.execute(
        """SELECT COALESCE((SELECT SUM(reserved_usd) FROM aichatusage01t
                             WHERE companyid = %s AND status = 'processing' AND createdat > now() - interval '10 minutes'), 0)
                + COALESCE((SELECT SUM(reserved_usd) FROM aiorderusage01t
                             WHERE companyid = %s AND status IN ('queued', 'processing') AND created_at > now() - interval '30 minutes'), 0)""",
        (companyid, companyid),
    )
    held, _cost = ai_price(rate, cursor.fetchone()[0])
    return NO_AI_BALANCE if balance_of(cursor, companyid) - held <= 0 else None


def ai_use(cursor, companyid: str, feature: str, request_id: str, actor: str | None, cost_usd) -> None:
    """AI 가 성공했을 때 같은 트랜잭션에서. 같은 요청은 한 번만."""
    rate = rates(cursor, companyid)
    if not rate["prepaid"]:
        return
    price, cost = ai_price(rate, cost_usd)
    if not price:
        return
    _lock(cursor, companyid)
    cursor.execute("SELECT 1 FROM prepaid_ledger01t WHERE companyid = %s AND refkey = %s AND kind = 'AI'", (companyid, request_id))
    if cursor.fetchone():
        return
    _add(cursor, companyid, "AI", "USE", -price, actor, cost_krw=cost, refkey=request_id, refno=USE_LABEL[feature])


# ── 모스코: 입금 충전 · 환불 · 충전 취소 · 요청 반려 ─────────────────
def _customer(cursor, companyid: str) -> None:
    cursor.execute("SELECT 1 FROM company01t c WHERE c.companyid = %s AND " + CUSTOMER_SIDE_SQL, (companyid,))
    if not cursor.fetchone():
        raise LookupError("고객사를 찾을 수 없습니다.")


def _take_request(cursor, companyid: str, requestid: int, actor: str) -> tuple[int, str]:
    """입금을 확인한 요청을 완료로 바꾸고 (금액, 입금자명)을 돌려준다."""
    cursor.execute("SELECT qty, status, depositor FROM prepaid_request01t WHERE requestid = %s AND companyid = %s FOR UPDATE",
                   (requestid, companyid))
    row = cursor.fetchone()
    if not row:
        raise LookupError("충전 요청을 찾을 수 없습니다.")
    if row[1] != "PENDING":
        raise ValueError("이미 처리되었거나 취소된 충전 요청입니다.")
    cursor.execute("UPDATE prepaid_request01t SET status = 'DONE', updatedat = now(), updated_by = %s WHERE requestid = %s", (actor, requestid))
    return row[0], row[2]


def add_entry(actor: str, data: dict) -> dict:
    """entrytype CHARGE(입금 확인) · PAYBACK(잔액 환불). 금액은 공급가(원).
    requestid 가 있으면 고객사가 요청한 금액 그대로 충전하고 요청을 완료로 바꾼다."""
    companyid, entrytype, qty = data["companyid"], data["entrytype"], int(data["qty"])
    memo, depositor, day = _text(data.get("memo"), 200), _text(data.get("depositor"), 50), data.get("ledgerdate") or _today()
    requestid = data.get("requestid") if entrytype == "CHARGE" else None
    if day > _today():
        raise ValueError("처리일은 오늘 이후로 할 수 없습니다.")
    if entrytype == "PAYBACK" and not memo:
        raise ValueError("환불 사유를 입력해 주세요.")
    with _db.connect() as connection, connection.cursor() as cursor:
        _customer(cursor, companyid)
        idempotency.claim(cursor, companyid, data, "PREPAID", actor)
        if requestid:
            asked, asked_name = _take_request(cursor, companyid, requestid, actor)
            if asked != qty:
                raise ValueError("요청한 충전 금액과 다릅니다. 화면을 새로 고친 뒤 다시 확인해 주세요.")
            depositor = depositor or asked_name
        _lock(cursor, companyid)
        if entrytype == "PAYBACK" and qty > balance_of(cursor, companyid):
            raise ValueError("남은 잔액보다 많이 환불할 수 없습니다.")
        sign = -1 if entrytype == "PAYBACK" else 1
        balance = _add(cursor, companyid, "TAX", entrytype, sign * qty, actor, supplyamt=sign * qty,
                       ledgerdate=day, requestid=requestid, depositor=depositor, memo=memo)
    return {"balance": balance}


def cancel_entry(actor: str, ledgerid: int, memo: str) -> dict:
    """잘못 넣은 충전 · 무상 지급을 반대 기록으로 되돌린다 (이미 쓴 만큼은 잔액이 음수가 될 수 있다)."""
    memo = _text(memo, 200)
    if not memo:
        raise ValueError("취소 사유를 입력해 주세요.")
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT companyid, kind, entrytype, qty, supplyamt FROM prepaid_ledger01t WHERE ledgerid = %s", (ledgerid,))   # GIFT: 0055 전 무상 지급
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
        changes = [{"key": k, "old": old.get(k), "new": new.get(k)} for k in RATE_KEYS if old.get(k) != new.get(k)]   # 12/11 전 '결제 방식' 변경은 뺀다
        if 0 <= (old.get("ai_markup_pct") or 100) < 100:   # 0055 가 예전 AI 횟수 값을 배수 · 환율로 바꾼 기록 (사람이 바꾼 것이 아니다)
            continue
        if changes and (old or companyid != DEFAULT):   # 처음 설치할 때 들어간 기본값은 변경이 아니다
            history_rows.append({"at": log["createdat"].astimezone(KST).strftime("%Y-%m-%d %H:%M"), "who": log["who"], "changes": changes})
    own = found.get(companyid) or {}
    return {"default": {k: found[DEFAULT][k] for k in RATE_KEYS}, "value": {k: own.get(k) for k in RATE_KEYS}, "history": history_rows}


def save_default(actor: str, data: dict) -> None:
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            "UPDATE billing_rate01t SET " + ", ".join(f"{k} = %({k})s" for k in NUMBER_FIELDS)
            + ", charge_amounts = %(amounts)s, bank_info = %(bank)s, updatedat = now(), updated_by = %(actor)s WHERE companyid = '*'",
            {**{k: int(data[k]) for k in NUMBER_FIELDS}, "amounts": Json(sorted({int(v) for v in data["charge_amounts"]})),
             "bank": _text(data.get("bank_info"), 200), "actor": actor},
        )


def save_company(actor: str, companyid: str, data: dict) -> None:
    """고객사 예외 단가 (비우면 기본값)."""
    with _db.connect() as connection, connection.cursor() as cursor:
        _customer(cursor, companyid)
        cursor.execute(
            """INSERT INTO billing_rate01t (companyid, issue_fee, amend_fee, overdraft, created_by) VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (companyid) DO UPDATE SET issue_fee = EXCLUDED.issue_fee, amend_fee = EXCLUDED.amend_fee,
                   overdraft = EXCLUDED.overdraft, updatedat = now(), updated_by = EXCLUDED.created_by""",
            (companyid, *(data.get(k) for k in COMPANY_FIELDS), actor),
        )


# ── 조회 ───────────────────────────────────────────────────────────
def _request(row: dict) -> dict:
    return {**{k: row[k] for k in ("requestid", "companyid", "qty", "supplyamt", "vat", "depositor", "status", "memo")},
            "at": row["createdat"].astimezone(KST).strftime("%Y-%m-%d %H:%M")}


# 충전 필요 = ① 부족 알림 기준 밑 ② 0원 이하(AI 멈춤) ③ 다음 정발행이 마이너스 허용을 넘음(발행 막힘) 중 하나
NEED_SQL = "(x.balance < x.low_balance OR x.balance <= 0 OR x.balance - x.issue_fee < -x.overdraft)"
LIST_FILTERS = {"low": NEED_SQL}


def need_level(prepaid: bool, balance: int, issue_fee: int, overdraft: int, low_balance: int) -> str | None:
    """충전 알림 단계 (심한 것부터): limit = 정발행이 막힘 · empty = 0원 이하(AI 멈춤) · low = 부족 알림 기준 밑. 아니면 None.
    prepaid = 충전금을 쓰는 회사(고객사)인지 — 모스코 쪽은 알림이 없다."""
    if not prepaid:
        return None
    if balance - int(issue_fee or 0) < -int(overdraft or 0):
        return "limit"
    if balance <= 0:
        return "empty"
    return "low" if balance < int(low_balance or 0) else None


def admin_list(q: str = "", status: str = "", page: int = 1, size: int = 15) -> dict:
    """고객사별 충전금 (검색 · 상태 · 쪽 나누기는 서버에서) + 위쪽 합계 + 처리할 충전 요청.
    잔액은 회사마다 마지막 장부 줄 하나, 이번 달 사용 · 마지막 충전은 이 쪽의 고객사만 계산한다."""
    month = _today().replace(day=1)
    base = """WITH x AS (
                SELECT c.companyid, c.companyname,
                       COALESCE(r.issue_fee, d.issue_fee) AS issue_fee, COALESCE(r.amend_fee, d.amend_fee) AS amend_fee,
                       COALESCE(r.overdraft, d.overdraft) AS overdraft, COALESCE(b.balance, 0)::bigint AS balance, d.low_balance
                  FROM company01t c
                  JOIN billing_rate01t d ON d.companyid = '*'
                  LEFT JOIN billing_rate01t r ON r.companyid = c.companyid
                  LEFT JOIN LATERAL (SELECT balance FROM prepaid_ledger01t p WHERE p.companyid = c.companyid ORDER BY p.ledgerid DESC LIMIT 1) b ON TRUE
                 WHERE """ + CUSTOMER_SIDE_SQL + ")"
    where, params = ["TRUE"], {"m": month, "size": size, "skip": (page - 1) * size}
    if q.strip():
        where.append("(x.companyname ILIKE %(q)s OR x.companyid ILIKE %(q)s)")
        params["q"] = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    if status in LIST_FILTERS:
        where.append(LIST_FILTERS[status])
    with _db.connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        # 합계와 검색 건수를 한 번에 (고객사마다 잔액 한 줄씩 읽는 x 를 두 번 만들지 않는다)
        cursor.execute(base + """SELECT COUNT(*) AS customers,
                                        COALESCE(SUM(balance), 0)::bigint AS balance,
                                        COUNT(*) FILTER (WHERE """ + NEED_SQL + """) AS low, MAX(x.low_balance) AS low_balance,
                                        COUNT(*) FILTER (WHERE """ + " AND ".join(where) + """) AS n FROM x""", params)
        summary = dict(cursor.fetchone())
        total = summary.pop("n")
        # 이 쪽 고객사만: 이번 달 사용 = 이번 달 줄만 (companyid, ledgerdate) · 마지막 충전 = 같은 인덱스를 뒤에서 한 줄
        cursor.execute(base + """SELECT x.*, m.tax_month, m.ai_month, lc.last_charge FROM x
                 LEFT JOIN LATERAL (SELECT COALESCE(-SUM(p.qty) FILTER (WHERE p.kind = 'TAX' AND p.entrytype IN ('USE', 'RETURN')), 0)::bigint AS tax_month,
                                           COALESCE(-SUM(p.qty) FILTER (WHERE p.kind = 'AI'), 0)::bigint AS ai_month
                                      FROM prepaid_ledger01t p WHERE p.companyid = x.companyid AND p.ledgerdate >= %(m)s) m ON TRUE
                 LEFT JOIN LATERAL (SELECT p.ledgerdate AS last_charge FROM prepaid_ledger01t p
                                     WHERE p.companyid = x.companyid AND p.entrytype = 'CHARGE'
                                       AND NOT EXISTS (SELECT 1 FROM prepaid_ledger01t z WHERE z.cancelof = p.ledgerid)
                                     ORDER BY p.ledgerdate DESC, p.ledgerid DESC LIMIT 1) lc ON TRUE
                WHERE """ + " AND ".join(where) + " ORDER BY x.companyname, x.companyid LIMIT %(size)s OFFSET %(skip)s", params)
        items = [dict(row) for row in cursor.fetchall()]
        # 대기 중인 요청: 요청한 고객사의 잔액만 (전체 고객사 x 를 다시 만들지 않는다)
        cursor.execute("""SELECT r.*, c.companyname, COALESCE(b.balance, 0)::bigint AS balance
                            FROM prepaid_request01t r JOIN company01t c ON c.companyid = r.companyid
                            LEFT JOIN LATERAL (SELECT balance FROM prepaid_ledger01t p WHERE p.companyid = r.companyid ORDER BY p.ledgerid DESC LIMIT 1) b ON TRUE
                           WHERE r.status = 'PENDING' AND """ + CUSTOMER_SIDE_SQL + " ORDER BY r.requestid")
        requests = [{**_request(row), "companyid": row["companyid"], "companyname": row["companyname"] or row["companyid"], "balance": int(row["balance"])}
                    for row in cursor.fetchall()]
        cursor.execute(
            """SELECT COALESCE(SUM(supplyamt), 0)::bigint AS paid,
                      COALESCE(-SUM(qty) FILTER (WHERE entrytype IN ('USE', 'RETURN')), 0)::bigint AS used
                 FROM prepaid_ledger01t WHERE ledgerdate >= %s""",
            (month,),
        )
        paid = cursor.fetchone()
    for item in items:
        item["last_charge"] = item["last_charge"].isoformat() if item["last_charge"] else None
        item["low"] = bool(need_level(True, item["balance"], item["issue_fee"], item.pop("overdraft"), item.pop("low_balance")))   # 충전 필요
        item["requests"] = [r for r in requests if r["companyid"] == item["companyid"]]
    return {"items": items, "total": total, "requests": requests, "summary": {
        "month": month.strftime("%Y-%m"), "requests": len(requests), "customers": summary["customers"],
        "balance": summary["balance"], "paid": paid["paid"], "used": paid["used"], "low": summary["low"], "low_balance": summary["low_balance"]}}


def alerts_admin() -> dict:
    """모스코 헤더 알림: 충전 필요 고객사 · 처리할 충전 요청 (단계가 심한 순, 최대 20곳)."""
    with _db.connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute("""WITH x AS (
                SELECT c.companyid, c.companyname, COALESCE(r.issue_fee, d.issue_fee) AS issue_fee,
                       COALESCE(r.overdraft, d.overdraft) AS overdraft, COALESCE(b.balance, 0)::bigint AS balance, d.low_balance,
                       b.createdat AS at
                  FROM company01t c
                  JOIN billing_rate01t d ON d.companyid = '*'
                  LEFT JOIN billing_rate01t r ON r.companyid = c.companyid
                  LEFT JOIN LATERAL (SELECT balance, createdat FROM prepaid_ledger01t p WHERE p.companyid = c.companyid ORDER BY p.ledgerid DESC LIMIT 1) b ON TRUE
                 WHERE """ + CUSTOMER_SIDE_SQL + """)
            SELECT * FROM x WHERE """ + NEED_SQL + " ORDER BY x.balance, x.companyname")
        rows = cursor.fetchall()
        cursor.execute("""SELECT r.requestid, r.companyid, c.companyname, r.qty, r.createdat FROM prepaid_request01t r
                            JOIN company01t c ON c.companyid = r.companyid WHERE r.status = 'PENDING' ORDER BY r.requestid""")
        requests = cursor.fetchall()
    order = {"limit": 0, "empty": 1, "low": 2}
    companies = sorted(({"companyid": r["companyid"], "companyname": r["companyname"], "balance": int(r["balance"]),
                         "level": need_level(True, int(r["balance"]), r["issue_fee"], r["overdraft"], r["low_balance"]),
                         "at": r["at"].isoformat() if r["at"] else None} for r in rows), key=lambda c: order[c["level"]])
    return {"count": len(companies), "companies": companies[:20],
            "requests": [{"requestid": r["requestid"], "companyid": r["companyid"], "companyname": r["companyname"], "qty": int(r["qty"]),
                          "at": r["createdat"].isoformat()} for r in requests]}


def alert_mine(companyid: str) -> dict:
    """고객사 헤더 알림: 충전식이고 충전이 필요할 때만 단계(level)가 있다. 처리 중인 충전 요청이 있으면 함께 알린다."""
    with _db.connect() as connection, connection.cursor() as cursor:
        rate = rates(cursor, companyid)
        cursor.execute("SELECT balance, createdat FROM prepaid_ledger01t WHERE companyid = %s ORDER BY ledgerid DESC LIMIT 1", (companyid,))
        last = cursor.fetchone()
        balance = int(last[0]) if last else 0
        cursor.execute("SELECT COUNT(*) FROM prepaid_request01t WHERE companyid = %s AND status = 'PENDING'", (companyid,))
        pending = cursor.fetchone()[0]
    level = need_level(rate["prepaid"], balance, rate["issue_fee"], rate["overdraft"], rate["low_balance"])
    return {"level": level, "balance": balance, "overdraft": int(rate["overdraft"] or 0), "low_balance": int(rate["low_balance"] or 0),
            "pending": int(pending), "at": last[1].isoformat() if last and level else None}


def history(companyid: str, date_from: date, date_to: date, page: int = 1, size: int = 15, q: str = "", admin: bool = False) -> dict:
    """충전 · 차감 내역 (계산서 · AI 함께 · 기록한 날 기준 · 최근 것부터). 합계는 조회한 기간 전체. AI 원가는 모스코(admin)에만."""
    # 건수 · 합계는 장부만 (0056 인덱스: 회사 + 기록 시각), 이름 · 계산서는 이 쪽의 줄에만 붙인다
    where = """FROM prepaid_ledger01t p
              WHERE p.companyid = %(companyid)s
                AND p.createdat >= (%(first)s::date::timestamp AT TIME ZONE 'Asia/Seoul')
                AND p.createdat < ((%(last)s::date + 1)::timestamp AT TIME ZONE 'Asia/Seoul')"""
    params = {"companyid": companyid, "first": date_from, "last": date_to, "size": size, "skip": (page - 1) * size}
    if q.strip():   # 사용자 이름. 모스코가 처리한 기록은 고객사 화면에 '운영사'로만 보이므로 이름으로 찾지 않는다
        where += """ AND EXISTS (SELECT 1 FROM user01t u WHERE LOWER(u.email) = LOWER(p.created_by) AND u.username ILIKE %(q)s)""" + (
            "" if admin else " AND p.entrytype IN ('USE', 'RETURN')")
        params["q"] = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    with _db.connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute("SELECT COUNT(*) AS count, COALESCE(SUM(p.qty) FILTER (WHERE p.entrytype NOT IN ('USE', 'RETURN')), 0)::bigint AS charged, "
                       "COALESCE(-SUM(p.qty) FILTER (WHERE p.entrytype IN ('USE', 'RETURN')), 0)::bigint AS used " + where, params)
        total = dict(cursor.fetchone())
        cursor.execute("""SELECT p.*, u.username, t.customname, t.kind AS invoicekind, """ + CHARGED_FAIL_SQL + """ AS chargedfail,
                                 EXISTS (SELECT 1 FROM prepaid_ledger01t x WHERE x.cancelof = p.ledgerid) AS canceled
                            FROM (SELECT p.* """ + where + """ ORDER BY p.ledgerid DESC LIMIT %(size)s OFFSET %(skip)s) p
                            LEFT JOIN LATERAL (SELECT username FROM user01t u WHERE LOWER(u.email) = LOWER(p.created_by)
                                                ORDER BY (u.companyid = p.companyid) DESC LIMIT 1) u ON TRUE
                            LEFT JOIN taxinvoice01t t ON t.companyid = p.companyid AND t.clientref = p.refkey
                           ORDER BY p.ledgerid DESC""", params)
        rows = cursor.fetchall()
    keys = ("ledgerid", "kind", "entrytype", "qty", "balance", "supplyamt", "vat", "refno", "depositor", "memo", "customname", "invoicekind",
            "chargedfail", "canceled")   # chargedfail: 볼타가 접수한 뒤 실패한 계산서 → 차감 줄에 '접수 후 발행 실패' (12/12 이용료 받음)
                                         # 접수되지 않은 실패는 차감 줄 + 되돌림 줄이 같이 있으므로 표시 없음
    return {"total": total, "items": [{
        **{k: row[k] for k in keys}, "ledgerdate": row["ledgerdate"].isoformat(), "at": row["createdat"].astimezone(KST).strftime("%Y-%m-%d %H:%M"),
        "who": (row["username"] or "자동") if admin or row["entrytype"] in ("USE", "RETURN") else "운영사",
        **({"cost_krw": row["cost_krw"]} if admin else {})} for row in rows]}


def _months(date_from: date, date_to: date) -> list[str]:
    first, last = date_from.year * 12 + date_from.month - 1, date_to.year * 12 + date_to.month - 1
    if date_to < date_from:
        raise ValueError("시작일은 종료일보다 늦을 수 없습니다.")
    if last - first >= 24:
        raise ValueError("조회 기간은 24개월까지 선택할 수 있습니다.")
    return [f"{m // 12:04d}-{m % 12 + 1:02d}" for m in range(first, last + 1)]


def _next_month(month: str) -> str:
    """'YYYY-MM' 다음 달 1일 'YYYY-MM-DD'."""
    y, m = int(month[:4]), int(month[5:7])
    return f"{y + m // 12:04d}-{m % 12 + 1:02d}-01"


def my(companyid: str, date_from: date, date_to: date) -> dict:
    """고객사 충전금현황: 요금제 · 잔액 · 월별 요약 · 충전 요청."""
    months = _months(date_from, date_to)
    this = _today().strftime("%Y-%m")
    with _db.connect() as connection, connection.cursor() as cursor:
        rate = rates(cursor, companyid)
        balance = balance_of(cursor, companyid)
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
        # 조회한 달만 읽는다 (장부 인덱스 companyid, ledgerdate). 달 = 차감일(ledgerdate) — 충전금관리 · 세금계산서 이용 탭 · 이용현황과 같은 기준 (12/12)
        span = {"c": companyid, "d1": f"{months[0]}-01", "d2": _next_month(months[-1])}
        # 계산서 이용료: 충전금에서 뺀 달 (볼타가 접수하지 않아 되돌린 건은 되돌린 달에서 빠짐)
        cursor.execute(
            """SELECT to_char(ledgerdate, 'YYYY-MM') AS m, SUM(-qty), SUM(CASE entrytype WHEN 'USE' THEN 1 ELSE -1 END)
                 FROM prepaid_ledger01t WHERE companyid = %(c)s AND kind = 'TAX' AND entrytype IN ('USE', 'RETURN')
                  AND ledgerdate >= %(d1)s::date AND ledgerdate < %(d2)s::date
                GROUP BY 1""",
            span,
        )
        tax_of = {m: (int(a), int(n)) for m, a, n in cursor.fetchall()}
        cursor.execute(
            """SELECT to_char(ledgerdate, 'YYYY-MM'), -SUM(qty), COUNT(*) FROM prepaid_ledger01t
                WHERE companyid = %(c)s AND kind = 'AI' AND entrytype = 'USE'
                  AND ledgerdate >= %(d1)s::date AND ledgerdate < %(d2)s::date
                GROUP BY 1""",
            span,
        )
        ai_of = {m: (int(a), int(n)) for m, a, n in cursor.fetchall()}
        with connection.cursor(cursor_factory=RealDictCursor) as rows:
            # 처리할 것만: 가장 최근 요청 하나가 입금 확인 중이거나, 7일 안에 반려된 것(사유 확인)일 때.
            # 충전 완료는 사용 내역에 충전 줄로 나오고, 취소는 본인이 한 일이라 남기지 않는다
            rows.execute("""SELECT * FROM prepaid_request01t WHERE companyid = %s ORDER BY requestid DESC LIMIT 1""", (companyid,))
            requests = [_request(row) for row in rows.fetchall()
                        if row["status"] == "PENDING" or (row["status"] == "REJECTED" and (row["updatedat"] or row["createdat"]) >= datetime.now(KST) - timedelta(days=7))]
    none = (0, 0)
    return {
        "plan": {"code": plan, "seats": seats, "unit_price": int(price), "amount": int(seats * price) if active else 0,
                 "start": start.isoformat() if start else None, "end": end.isoformat() if end else None},
        "prepaid": rate["prepaid"],   # 충전금을 쓰는 회사(고객사)인지 — 모스코 · 모스코 사업장은 False
        "balance": balance, **{k: rate[k] for k in ("issue_fee", "amend_fee", "overdraft", "low_balance", "charge_amounts", "bank_info")},
        "months": [{"month": m, "current": m == this, "license": license_of.get(m, 0), "tax": tax_of.get(m, none)[0], "tax_count": tax_of.get(m, none)[1],
                    "ai": ai_of.get(m, none)[0], "ai_count": ai_of.get(m, none)[1]} for m in months],
        "requests": requests,
    }


def create_request(user: dict, qty: int, depositor: str) -> dict:
    """고객사 충전 요청. 금액은 모스코가 정한 충전 금액 중에서."""
    companyid, depositor = user["companyid"], _text(depositor, 50)
    if not depositor:
        raise ValueError("입금자명을 입력해 주세요.")
    try:
        with _db.connect() as connection, connection.cursor() as cursor:
            rate = rates(cursor, companyid)
            if not rate["prepaid"]:
                raise ValueError("고객사만 충전을 요청할 수 있습니다.")
            if qty not in (rate["charge_amounts"] or []):
                raise ValueError("충전 금액을 다시 선택해 주세요.")
            cursor.execute(
                """INSERT INTO prepaid_request01t (companyid, companyname, kind, qty, supplyamt, vat, depositor, created_by)
                   VALUES (%s, %s, 'TAX', %s, %s, %s, %s, %s) RETURNING requestid""",
                (companyid, user.get("companyname"), qty, qty, vat_of(qty), depositor, user.get("email")),
            )
            return {"requestid": cursor.fetchone()[0], "supplyamt": qty, "vat": vat_of(qty)}
    except errors.UniqueViolation as error:
        raise ValueError("이미 보낸 충전 요청이 있습니다. 처리된 뒤 다시 요청해 주세요.") from error
