"""승인 통제 (설정: 결재 › 결재설정 › 결재 · 통제 › 승인 통제 · 결재: 결재함 › 통제 승인).

담당자가 거래처 · 매입 · 매출 · 수금/지급을 등록 · 수정 · 삭제할 때, 그 대상 · 동작이 통제로 켜져 있고 금액 기준을 넘으면
바로 저장하지 않고 승인요청(approval_request01t)으로 보관한다. 승인자가 승인하면 보관한 입력 내용을
기존 저장 로직(executors)에 그대로 넘겨 전표 · 거래처를 만든다. 재고 · 원장 · 매출이익 같은 조회는 바꾸지 않는다.

  - 무엇을 승인받을지: control_policy01t (대상 × 등록 · 수정 · 삭제, 금액 기준)
  - 메뉴권한 '통제관리'(CONTROL_MANAGEMENT): 통제관리 화면에 들어와 설정 · 결재선을 바꾸고, 진행 중인 요청의
    결재자 변경 · 관리자 반려를 하는 권한 (승인은 못 함 — 결재선에 있어야 함)
  - 결재선 (전자결재와 같은 방식): control_line01t = 대상별 1차 → 2차 … 결재자 (등록 · 수정 · 삭제 공통, 여신 초과는 매출 결재선)
      · 요청 때 결재선을 요청(steps)에 복사한다 → 결재선을 나중에 바꿔도 진행 중인 요청은 그대로
      · 요청자 본인 단계는 빠진다. 빼고 나서 남는 단계가 없으면(본인만 있는 결재선) 바로 저장
      · 결재선에 사용중지된 결재자가 있으면 저장을 막는다 (전자결재와 같음 · 건너뛰지 않음). 결재선이 아예 없으면 통제 없이 바로 저장
      · 지금 단계 결재자만 승인 · 반려. 중간 단계 승인은 다음 단계로 넘기고, 마지막 단계 승인 때 실제 저장
      · 어느 단계든 반려하면 끝. 요청 취소는 아무도 결재하기 전에만 (전자결재 회수와 같음)
  - 매출 요청의 재고: 요청 한 건의 reservations 에 예약 → 재고 선택 창에서 다른 사람이 못 고름 (대기 중일 때만)
  - 매입 수정 · 삭제 요청: 그 매입에서 생긴 재고를 통째로 예약 (승인 전에 팔리거나 옮겨져 승인이 실패하지 않게)
  - 처리 기록: 요청 한 줄에 요청자 · 시각, 처리자 · 시각, 반려 사유, 마지막 승인 실패 사유가 남는다
  - 요청번호: CA-년도-00001 (회사 · 년도(KST)별 일련번호, 전자결재 EA-년도-00001 과 같은 모양)
  - 빈틈 막기
      · 저장할 수 없는 내용은 요청도 만들지 않는다: 등록 · 수정 · 삭제 모두 승인 때 할 저장을 시험 실행하고 되돌린다 (_trial_run)
      · 같은 새 전표가 두 번 전송되면(request_key) 요청은 하나만 · 대기 중인 요청끼리 같은 어음번호 · 같은 보유증권을 쓰지 못한다
      · 대기 중인 요청이 걸린 전표 · 거래처는 승인 · 반려 · 취소 전까지 누구도(승인자 포함) 다시 수정 · 삭제할 수 없다
      · 예약 재고: 재고 선택 창에서 못 고르고, 매출 저장은 서버에서 다시 막고, 그 밖의 재고 감소(재고이동 · 가공 · 매입
        수정/삭제 등)는 DB 트리거(fn_check_stock_reservation)가 커밋 때 막는다
      · 승인 = 요청 상태 변경 + 실제 저장을 한 트랜잭션으로 (db.shared_transaction) → 반쯤 처리된 상태가 남지 않는다
  - 여신 통제 (control_policy01t target='CREDIT', on_create 칸을 켜기로 씀)
      · 매출 등록 · 수정 · 단가 수정 때, 거래처 여신한도(customer01t.creditlimit)가 있으면
        (금액은 모두 부가세 포함: 수금이 부가세 포함 금액이라 공급가로 보면 미수가 부가세만큼 덜 잡힌다, 2026-12-05 C6)
        미수 잔액(거래처원장과 같은 계산) + 대기 중인 그 거래처 매출요청 + 이번 매출 > 한도 → 승인요청
      · 매출반품 삭제 · 수금/지급 삭제 · 수정(수금 감액 · 상계 감액 · 거래처 변경)도 미수가 늘어나므로 같은 확인.
        늘어나는 만큼(원장에서 그 전표를 뺀 잔액 − 지금 잔액 − 새 내용의 차감액)만 더해 본다. 미수가 줄거나 그대로면 통과.
        (어음 부도 처리는 실제로 일어난 일을 기록하는 것이라 승인 대상이 아님)
      · 한도가 없는 거래처는 통과. 같은 거래처를 동시에 저장하면 순서대로 (거래처 잠금 + 확인과 저장을 한 트랜잭션)
"""
import json
from collections import defaultdict, deque
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

import db as _db
import idempotency
from services.closing import MonthClose as month_close_module
from services.control import reservation as reservation_module
from services.masterdata import PriceUnit as price_unit_module
from services.taxinvoice import guard as tax_invoice_guard
from validation_messages import josa

KST = ZoneInfo("Asia/Seoul")
MENU_ID = "CONTROL_MANAGEMENT"
TARGETS = [
    ("CUSTOMER", "거래처등록"),
    ("INBOUND", "매입등록"),
    ("INBOUND_RETURN", "매입반품"),
    ("OUTBOUND", "매출등록"),
    ("OUTBOUND_RETURN", "매출반품"),
    ("RECEIPT_PAYMENT", "수금/지급등록"),
]
AMOUNT_TARGETS = {"INBOUND", "OUTBOUND", "RECEIPT_PAYMENT", "INBOUND_RETURN", "OUTBOUND_RETURN"}   # 금액 기준을 쓸 수 있는 대상
# 반품: 등록 · 삭제만 (저장 후 수정 없음). 칸 이름이 매입 · 매출과 같아 표마다 테이블 이름만 다르다
RETURN_TARGETS = {"INBOUND_RETURN": ("inboundreturn01t", "inboundreturn02t", "inbound"),
                  "OUTBOUND_RETURN": ("outboundreturn01t", "outboundreturn02t", "outbound")}
# 요청 · 알림에 쓰는 짧은 이름 ("매출 등록", "거래처 삭제")
TARGET_LABEL = {"CUSTOMER": "거래처", "INBOUND": "매입", "OUTBOUND": "매출", "RECEIPT_PAYMENT": "수금/지급",
                "INBOUND_RETURN": "매입반품", "OUTBOUND_RETURN": "매출반품"}
ACTION_LABEL = {"CREATE": "등록", "UPDATE": "수정", "DELETE": "삭제"}
# 수정 중에서도 무엇을 바꾸는지 (목록 구분 칸: 매출 단가 수정 · 매입 담당자 수정)
OP_LABEL = {"manager": "담당자 수정", "sales_fields": "단가 수정"}
# 상태 이름은 결재함 · 보낸문서함 · 전자결재와 같게 (요청 취소 = 회수)
STATUS_LABEL = {"PENDING": "진행중", "PROCESSING": "진행중", "APPROVED": "완료", "REJECTED": "반려", "CANCELED": "회수"}
ZERO = Decimal("0")


def _won_text(value) -> str:
    """1,000,000 → '100만원', 120,000,000 → '1억 2,000만원', 35,000 → '3만 5,000원', 9,000 → '9,000원'."""
    amount = int(_num(value).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if amount < 10000:
        return f"{amount:,}원"
    eok, man, rest = amount // 100000000, (amount % 100000000) // 10000, amount % 10000
    parts = ([f"{eok:,}억"] if eok else []) + ([f"{man:,}만"] if man else []) + ([f"{rest:,}"] if rest and not eok else [])
    return " ".join(parts) + "원"


def _rows(cursor):
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _num(value) -> Decimal:
    try:
        return Decimal(str(value if value not in (None, "") else 0))
    except Exception:
        return ZERO


def can_manage(user: dict) -> bool:
    """통제 설정 · 승인: 통제관리 메뉴 권한이 있는 직원 (플랫폼 관리자 포함)."""
    return (user.get("companyid") == "001" and str(user.get("authority") or "").upper() == "MASTER") \
        or MENU_ID in (user.get("menuids") or ())


def _require_manager(user: dict, what: str = "이 작업"):
    if not can_manage(user):
        raise PermissionError(f"{josa(what, '은는')} 결재설정(승인 통제) 권한이 있는 직원만 할 수 있습니다.")


MAX_STEPS = 10
STEP_LABEL = {"WAIT": "대기", "APPROVED": "승인", "REJECTED": "반려"}


def _is_approver(cursor, companyid: str, email: str | None) -> bool:
    """결재선에 있거나, 진행 중인 요청의 남은 단계 결재자인 직원 (결재함 › 통제 승인을 여는 기준)."""
    cursor.execute(
        """SELECT EXISTS (SELECT 1 FROM control_line01t l
                            JOIN user01t u ON u.companyid = l.companyid AND u.email = l.approver AND UPPER(COALESCE(u.useyn, 'N')) = 'Y'
                           WHERE l.companyid = %s AND l.approver = %s)
               OR EXISTS (SELECT 1 FROM approval_request01t q
                           WHERE q.companyid = %s AND q.steps @> %s::jsonb)""",
        (companyid, email, companyid, json.dumps([{"approver": email}])),   # 지난 결재 기록이 있어도 결재함(결재 완료)을 본다
    )
    return bool(cursor.fetchone()[0])


def _line(cursor, companyid: str, target: str) -> list[str]:
    cursor.execute("SELECT approver FROM control_line01t WHERE companyid = %s AND target = %s ORDER BY step", (companyid, target))
    return [row[0] for row in cursor.fetchall()]


def _active_users(cursor, companyid: str, emails) -> set:
    cursor.execute("SELECT email FROM user01t WHERE companyid = %s AND UPPER(COALESCE(useyn, 'N')) = 'Y' AND email = ANY(%s)",
                   (companyid, list(emails)))
    return {row[0] for row in cursor.fetchall()}


# 결재자 = 대기결재함(EAPPROVAL_INBOX) 권한이 있는 직원 (12/05 결정 — 전자결재와 같은 기준, 12/12 승인 통제에도 적용).
# 권한을 회수하면 결재선에 넣을 수 없고, 진행 중인 요청도 승인 · 반려할 수 없다 (결재설정 › 진행 문서에 '결재 멈춤'으로 보임).
APPROVER_MENU = "EAPPROVAL_INBOX"
_INBOX_SQL = """((u.companyid = '001' AND UPPER(COALESCE(u.authority, '')) = 'MASTER')
    OR EXISTS (SELECT 1 FROM usermenupermission01t p WHERE p.companyid = u.companyid AND LOWER(p.useremail) = LOWER(u.email)
                  AND p.menuid = 'EAPPROVAL_INBOX' AND UPPER(COALESCE(p.useyn, 'N')) = 'Y'))"""   # u = user01t 별칭
NO_INBOX = "결재대기함 권한 없음"


def can_approve(user: dict) -> bool:
    return (user.get("companyid") == "001" and str(user.get("authority") or "").upper() == "MASTER") \
        or APPROVER_MENU in (user.get("menuids") or ())


def _approver_status(cursor, companyid: str, emails) -> dict:
    """email → 결재할 수 없는 이유 ('' = 결재 가능, '사용중지', '결재대기함 권한 없음'). 같은 회사에 없는 계정은 빠진다."""
    cursor.execute(f"""SELECT u.email, UPPER(COALESCE(u.useyn, 'N')) = 'Y', {_INBOX_SQL} FROM user01t u
                       WHERE u.companyid = %s AND u.email = ANY(%s)""", (companyid, list(emails)))
    return {email: ("" if active and inbox else ("사용중지" if not active else NO_INBOX)) for email, active, inbox in cursor.fetchall()}


def _request_steps(cursor, companyid: str, target: str, reasons: list, requester: str | None) -> list[dict] | None:
    """요청에 복사할 결재선. 대상 결재선(비었으면 여신 초과는 매출 결재선)에서 요청자 본인 단계를 뺀다.
    None = 바로 저장: 결재선이 아예 없거나(통제 없이 저장), 본인만 있는 결재선.
    결재선에 사용중지된 결재자가 있으면 건너뛰지 않고 저장을 막는다 (전자결재 신청과 같은 규칙 — 결재선을 고칠 때까지)."""
    line = _line(cursor, companyid, target)
    if not line and "CREDIT" in reasons and target != "OUTBOUND":
        line = _line(cursor, companyid, "OUTBOUND")
    if not line:
        return None
    status = _approver_status(cursor, companyid, line)
    inactive = [email for email in line if status.get(email, "사용중지") == "사용중지"]
    no_inbox = [email for email in line if status.get(email) == NO_INBOX]
    if inactive or no_inbox:
        cursor.execute("SELECT email, username FROM user01t WHERE companyid = %s AND email = ANY(%s)", (companyid, inactive + no_inbox))
        names = dict(cursor.fetchall())
        who = ", ".join(names.get(e) or e for e in (inactive or no_inbox))
        what = "사용할 수 없는 계정입니다" if inactive else "결재대기함 권한이 없습니다"
        raise ValueError(f"{TARGET_LABEL.get(target, target)} 결재선의 {josa(who, '은는')} {what}. 결재설정에서 결재선을 수정해 주세요.")
    line = [email for email in line if email != requester]
    if not line:
        return None
    return [{"step": index, "approver": email, "status": "WAIT", "acted_at": None, "acted_by": None, "comment": None}
            for index, email in enumerate(line, start=1)]


def _steps_of(value) -> list[dict]:
    steps = value if isinstance(value, list) else json.loads(value or "[]")
    return sorted(steps, key=lambda s: int(s.get("step") or 0))


def _current(steps: list[dict], current_step) -> dict | None:
    return next((s for s in steps if current_step is not None and int(s.get("step") or 0) == int(current_step)), None)


def _now_text() -> str:
    return datetime.now(KST).isoformat()


# ── 금액 ─────────────────────────────────────────────────────────
def _line_amount(line: dict, units: dict) -> Decimal:
    """매입 · 매출 한 줄 공급가: 직접 넣은 공급가가 있으면 그 값, 없으면 저장 때와 같은 계산
    (units = PriceUnit.load — 단가단위의 '계산 기준')."""
    if _num(line.get("supplyamt")) != 0:
        return _num(line.get("supplyamt"))
    basis = price_unit_module.basis_of(units, line.get("unit"))
    return price_unit_module.supply_amount(basis, _num(line.get("weight")), _num(line.get("qty")),
                                           _num(line.get("length")), _num(line.get("unitprice")))


def _with_lot_length(cursor, companyid: str, lines: list) -> list:
    """매출 입력 줄에는 길이가 없다 (매출 저장은 재고 로트의 길이로 계산) → 길이 기준 단가 금액이 0 이 되지 않게
    로트 길이를 채운다. 지금 재고에 없으면(다 나간 재고) 그 재고를 쓴 매출상세의 길이."""
    keys = sorted({(str(l.get("stocksourcetype") or "").strip().upper(), str(l.get("stocksourceno") or "").strip(),
                    int(l.get("stocksourceline") or 0)) for l in lines if l.get("length") in (None, "") and l.get("stocksourceno")})
    if not keys:
        return lines
    cursor.execute(
        """SELECT k.t, k.n, k.l, COALESCE(s.length, o.length)
           FROM unnest(%s::varchar[], %s::varchar[], %s::integer[]) AS k(t, n, l)
           LEFT JOIN currentstock01t s ON s.companyid = %s AND UPPER(s.sourcetype) = k.t AND s.sourceno = k.n AND s.sourceline = k.l
           LEFT JOIN LATERAL (SELECT length FROM outbound02t d
                              WHERE d.companyid = %s AND UPPER(d.stocksourcetype) = k.t AND d.stocksourceno = k.n AND d.stocksourceline = k.l
                              LIMIT 1) o ON TRUE""",
        ([k[0] for k in keys], [k[1] for k in keys], [k[2] for k in keys], companyid, companyid),
    )
    lengths = {(t, n, int(l)): length for t, n, l, length in cursor.fetchall()}
    return [{**line, "length": lengths.get((str(line.get("stocksourcetype") or "").strip().upper(), str(line.get("stocksourceno") or "").strip(),
                                            int(line.get("stocksourceline") or 0)))}
            if line.get("length") in (None, "") and line.get("stocksourceno") else line for line in lines]


def _payload_amounts(cursor, companyid: str, target: str, item: dict) -> tuple[Decimal, Decimal]:
    """(물품 공급가, 기타비용 공급가). 매입 · 매출은 둘을 더한 금액으로 통제한다. 수금/지급은 (결제액, 0)."""
    if target == "RECEIPT_PAYMENT":
        keys = ("cashamt", "instrumentamt", "bankamt", "cardamt", "offsetamt")
        return sum((sum((_num(row.get(k)) for k in keys), ZERO) for row in item.get("items") or []), ZERO), ZERO
    if target in RETURN_TARGETS:
        return _return_amount(cursor, companyid, target, item), ZERO
    units = price_unit_module.load(cursor, companyid)
    lines = item.get("items") or []
    if target == "OUTBOUND":
        lines = _with_lot_length(cursor, companyid, lines)
    goods = sum((_line_amount(line, units) for line in lines), ZERO)
    expenses = sum((_num(row.get("supplyamt")) for row in item.get("expenses") or []), ZERO)
    return goods, expenses


def _return_lines(cursor, companyid: str, target: str, item: dict) -> list[dict]:
    """반품 요청 줄 + 원 줄 (품명 · 규격 · 단가 · 금액 · 로트). 원 줄이 없으면 빠진다."""
    org_table = RETURN_TARGETS[target][2] + "02t"
    lines = item.get("items") or []
    linenos = [int(line.get("orglineno") or 0) for line in lines]
    lot = ("stocksourcetype, stocksourceno, stocksourceline" if target == "OUTBOUND_RETURN"
           else "'INBOUND'::varchar, receiptno, lineno")
    cursor.execute(
        f"""SELECT lineno, itemname, thickness, width, length, qty, weight, unit, unitprice, supplyamt, {lot}
            FROM {org_table} WHERE companyid = %s AND receiptno = %s AND lineno = ANY(%s)""",
        (companyid, str(item.get("orgreceiptno") or "").strip(), linenos),
    )
    org = {int(r[0]): r for r in cursor.fetchall()}
    units = price_unit_module.load(cursor, companyid)
    result = []
    for line in lines:
        row = org.get(int(line.get("orglineno") or 0))
        if not row:
            continue
        _n, name, th, wd, ln, qty, weight, unit, price, supply, st, sn, sl = row
        by_qty = price_unit_module.share_basis(price_unit_module.basis_of(units, unit)) == "QTY"
        base, this = (_num(qty), _num(line.get("qty"))) if by_qty else (_num(weight), _num(line.get("weight")))
        amount = (_num(supply) * this / base).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if base > 0 else ZERO
        result.append({"orglineno": int(line.get("orglineno") or 0), "itemname": name, "thickness": th, "width": wd,
                       "length": ln, "qty": line.get("qty"), "weight": line.get("weight"), "unitprice": price,
                       "supply": amount, "key": (str(st).upper(), sn, int(sl))})
    return result


def _return_amount(cursor, companyid: str, target: str, item: dict) -> Decimal:
    """반품 요청의 공급가 (원 줄 금액 × 반품 비율, 저장 때와 같은 기준량)."""
    return sum((line["supply"] for line in _return_lines(cursor, companyid, target, item)), ZERO)


def _stored_amounts(cursor, companyid: str, target: str, receiptno: str) -> tuple[Decimal, Decimal]:
    """수정(담당자 · 단가) · 삭제 요청: 저장된 전표의 (물품 공급가, 기타비용 공급가)."""
    if target in RETURN_TARGETS:
        cursor.execute(f"SELECT COALESCE(SUM(supplyamt), 0) FROM {RETURN_TARGETS[target][1]} WHERE companyid = %s AND receiptno = %s",
                       (companyid, receiptno))
        return _num(cursor.fetchone()[0]), ZERO
    if target in ("INBOUND", "OUTBOUND"):
        table = "inbound" if target == "INBOUND" else "outbound"
        cursor.execute(
            f"""SELECT (SELECT COALESCE(SUM(supplyamt), 0) FROM {table}02t WHERE companyid = %s AND receiptno = %s),
                       (SELECT COALESCE(SUM(supplyamt), 0) FROM {table}03t WHERE companyid = %s AND receiptno = %s)""",
            (companyid, receiptno, companyid, receiptno),
        )
        goods, expenses = cursor.fetchone()
        return _num(goods), _num(expenses)
    if target == "RECEIPT_PAYMENT":
        cursor.execute(
            """SELECT COALESCE(SUM(COALESCE(cashamt, 0) + COALESCE(instrumentamt, 0) + COALESCE(bankamt, 0)
                                   + COALESCE(cardamt, 0) + COALESCE(offsetamt, 0)), 0)
               FROM receiptpayment02t WHERE companyid = %s AND receiptno = %s""",
            (companyid, receiptno),
        )
        return _num(cursor.fetchone()[0]), ZERO
    return ZERO, ZERO


def _rp_adjustment(cursor, companyid: str, receiptno: str | None, item: dict | None) -> Decimal:
    """수금/지급의 잡손실 + 잡이익 합계 (입력 내용 또는 저장된 전표)."""
    if item is not None:
        return sum((_num(row.get("lossamt")) + _num(row.get("chargeamt")) for row in item.get("items") or []), ZERO)
    if not receiptno:
        return ZERO
    cursor.execute("""SELECT COALESCE(SUM(COALESCE(lossamt, 0) + COALESCE(chargeamt, 0)), 0) FROM receiptpayment02t
                      WHERE companyid = %s AND receiptno = %s""", (companyid, receiptno))
    return _num(cursor.fetchone()[0])


# ── 통제 여부 · 요청 ─────────────────────────────────────────────
ACTION_COLUMNS = {"CREATE": ("on_create", "create_min"), "UPDATE": ("on_update", "update_min"), "DELETE": ("on_delete", "delete_min")}


def _policy(cursor, companyid: str, target: str, action: str):
    """(켜짐, 금액 조건). 금액 조건이 있으면 '켜짐 AND 금액 이상'일 때만 승인 대상."""
    on_column, min_column = ACTION_COLUMNS[action]
    cursor.execute(f"SELECT {on_column} = 'Y', {min_column} FROM control_policy01t WHERE companyid = %s AND target = %s", (companyid, target))
    row = cursor.fetchone()
    return (bool(row and row[0]), _num(row[1]) if row and row[1] else ZERO)


REQUEST_PREFIX = "CA"   # 통제 승인 (전자결재 문서는 EA) — 결재함 · 보낸문서함에서 같은 모양: 종류-년도-일련번호


def _next_requestno(cursor, companyid: str) -> str:
    """CA-년도-00001 (회사 · 년도(KST)별 일련번호, 전자결재 EA-년도-00001 과 같은 모양). 년도가 바뀌면 00001 부터."""
    cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"approval-request:{companyid}",))
    prefix = f"{REQUEST_PREFIX}-{datetime.now(KST):%Y}-"
    cursor.execute(
        """SELECT COALESCE(MAX(CAST(SUBSTRING(requestno FROM %s) AS integer)), 0)
           FROM approval_request01t
           WHERE companyid = %s AND createdat >= make_timestamptz(%s, 1, 1, 0, 0, 0, 'Asia/Seoul') - INTERVAL '1 day'
             AND LEFT(requestno, %s) = %s AND SUBSTRING(requestno FROM %s) ~ '^[0-9]+$'""",
        (len(prefix) + 1, companyid, datetime.now(KST).year, len(prefix), prefix, len(prefix) + 1),
    )
    return f"{prefix}{cursor.fetchone()[0] + 1:05d}"


def _outbound_reservations(cursor, companyid: str, item: dict) -> list[dict]:
    """매출 요청의 예약 재고. 다른 대기 요청의 예약을 뺀 남은 재고보다 많이 고르면 거절.
    수정 요청이면 이 전표가 이미 쓰고 있는 양은 빼고, 더 쓰는 만큼만 예약한다."""
    need = defaultdict(lambda: [ZERO, ZERO])
    for line in item.get("items") or []:
        key = (str(line.get("stocksourcetype") or "").strip().upper(), str(line.get("stocksourceno") or "").strip(),
               int(line.get("stocksourceline") or 0))
        need[key][0] += _num(line.get("qty"))
        need[key][1] += _num(line.get("weight"))
    if not need:
        return []
    keys = list(need)
    arrays = ([k[0] for k in keys], [k[1] for k in keys], [k[2] for k in keys])
    own = {}
    receiptno = "" if item.get("is_new") else str(item.get("receiptno") or "").strip()
    if receiptno:
        cursor.execute(
            """SELECT UPPER(stocksourcetype), stocksourceno, stocksourceline, SUM(qty), SUM(weight)
               FROM outbound02t WHERE companyid = %s AND receiptno = %s
               GROUP BY 1, 2, 3""",
            (companyid, receiptno),
        )
        own = {(r[0], r[1], int(r[2])): (_num(r[3]), _num(r[4])) for r in cursor.fetchall()}
    # 재고 행을 잠근다: 같은 재고를 동시에 저장 · 요청하는 일이 순서대로 처리된다
    cursor.execute(
        """SELECT UPPER(s.sourcetype), s.sourceno, s.sourceline, COALESCE(s.qty, 0), COALESCE(s.weight, 0)
           FROM currentstock01t s
           JOIN unnest(%s::varchar[], %s::varchar[], %s::integer[]) AS k(t, n, l)
             ON UPPER(s.sourcetype) = k.t AND s.sourceno = k.n AND s.sourceline = k.l
           WHERE s.companyid = %s
           ORDER BY 1, 2, 3
           FOR UPDATE OF s""",
        (*arrays, companyid),
    )
    stock = {(r[0], r[1], int(r[2])): (_num(r[3]), _num(r[4])) for r in cursor.fetchall()}
    taken = reservation_module.reserved_by_others(cursor, companyid, keys)
    tolerance = Decimal("0.0005")
    result = []
    for key, (qty, weight) in need.items():
        own_qty, own_weight = own.get(key, (ZERO, ZERO))
        stock_qty, stock_weight = stock.get(key, (ZERO, ZERO))
        # 다른 요청이 예약한 재고는 새로 쓸 수 없다 (전표가 원래 쓰던 양까지는 그대로 둘 수 있음)
        if key in taken and (qty > own_qty + tolerance or weight > own_weight + tolerance):
            raise ValueError(f"재고 {key[1]} / 순번 {josa(key[2], '은는')} 승인 대기 중인 요청({taken[key]})에 예약되어 있어 선택할 수 없습니다.")
        free_weight, free_qty = stock_weight + own_weight, stock_qty + own_qty
        if weight > free_weight + tolerance or (qty > free_qty + tolerance and free_qty > 0):
            raise ValueError(f"재고 {key[1]} 순번 {key[2]}의 남은 재고가 부족합니다 (선택할 수 있는 중량 {max(free_weight, ZERO):,.3f}kg).")
        extra_qty, extra_weight = max(qty - own_qty, ZERO), max(weight - own_weight, ZERO)
        if extra_qty > 0 or extra_weight > 0:
            result.append({"sourcetype": key[0], "sourceno": key[1], "sourceline": key[2],
                           "qty": str(extra_qty), "weight": str(extra_weight)})
    return result


def _credit_on(cursor, companyid: str) -> bool:
    cursor.execute("SELECT on_create = 'Y' FROM control_policy01t WHERE companyid = %s AND target = 'CREDIT'", (companyid,))
    row = cursor.fetchone()
    return bool(row and row[0])


def _line_vat(supply: Decimal) -> Decimal:
    """매출 한 줄 부가세 (매출 저장 · 단가 수정과 같은 계산: 공급가의 10%, 소수 둘째 자리 반올림)."""
    return (supply * Decimal("0.10")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _price_changes(item: dict) -> dict:
    """단가 수정 요청의 줄별 (새 단가, 직접 입력한 공급가 또는 None)."""
    result = {}
    for p in item.get("prices") or []:
        if p.get("lineno") is None:
            continue
        supply = p.get("supplyamt")
        supply = _num(supply) if supply not in (None, "") and _num(supply) != 0 else None
        result[int(p.get("lineno"))] = (p.get("unitprice"), supply)
    return result


def _sales_credit_amount(cursor, companyid: str, receiptno: str, price_changes: dict | None = None, with_vat: bool = False) -> Decimal:
    """저장된 매출전표 금액 (물품 + 매출처 부담 기타비용). price_changes={순번: (새 단가, 직접 공급가|None)} 면 바뀐 값으로 다시 계산.
    with_vat=True: 부가세 포함 (여신 통제), False: 공급가 (요청 상세의 '금액 합계')."""
    from services.outbound import OutboundRegister as outbound_module   # 순환 참조 방지

    cursor.execute(
        "SELECT lineno, qty, weight, length, unit, unitprice, supplyamt, vat FROM outbound02t WHERE companyid = %s AND receiptno = %s",
        (companyid, receiptno),
    )
    lines = cursor.fetchall()
    bases = price_unit_module.load(cursor, companyid) if price_changes else {}
    goods = ZERO
    for lineno, qty, weight, length, unit, old_price, supply, vat in lines:
        new_price, entered = (price_changes or {}).get(int(lineno), (None, None))
        if entered is not None:   # 공급가 직접 입력 (매출등록 · 매입등록과 같은 규칙)
            goods += entered + (_line_vat(entered) if with_vat else ZERO)
            continue
        if new_price is None or (old_price is not None and _num(old_price) == _num(new_price)):
            goods += _num(supply) + (_num(vat) if with_vat else ZERO)
            continue
        supply = outbound_module._calculate_unit_amount(
            _num(weight), _num(new_price), price_unit_module.basis_of(bases, unit), qty=_num(qty), length=_num(length))
        goods += supply + (_line_vat(supply) if with_vat else ZERO)
    cursor.execute(
        f"""SELECT COALESCE(SUM(supplyamt{' + COALESCE(vat, 0)' if with_vat else ''}), 0) FROM outbound03t
           WHERE companyid = %s AND receiptno = %s AND UPPER(COALESCE(purchaseyn, 'N')) <> 'Y'""",
        (companyid, receiptno),
    )
    return goods + _num(cursor.fetchone()[0])


def _credit_customer(cursor, companyid: str, op: str, data: dict, ref_no: str | None) -> str:
    """여신을 볼 거래처 코드 (매출 저장: 입력한 거래처, 단가 수정: 그 매출전표, 매출반품 삭제: 그 반품전표)."""
    item = data.get("item") or {}
    code = ""
    if op == "save":
        code = str(item.get("customcode") or "").strip()
        if not code and str(item.get("customname") or "").strip():
            cursor.execute(
                """SELECT customercode FROM customer01t WHERE companyid = %s AND LOWER(BTRIM(customername)) = LOWER(BTRIM(%s))
                   AND UPPER(BTRIM(COALESCE(useyn, 'N'))) = 'Y' LIMIT 2""",
                (companyid, item.get("customname")),
            )
            rows = cursor.fetchall()
            code = rows[0][0] if len(rows) == 1 else ""
    elif ref_no:
        table = "outboundreturn01t" if op == "delete" else "outbound01t"   # 매출반품 삭제 = 미수금이 다시 늘어남
        cursor.execute(f"SELECT customcode FROM {table} WHERE companyid = %s AND receiptno = %s", (companyid, ref_no))
        row = cursor.fetchone()
        code = str((row and row[0]) or "").strip()
    return code


def _lock_credit(cursor, companyid: str, code: str) -> None:
    """거래처 여신 잠금 (트랜잭션 끝까지). 여신 확인(intercept)과 승인 실행이 같은 키를 잡는다."""
    cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"credit:{companyid}:{code}",))


def _rp_stored_customer(cursor, companyid: str, ref_no: str | None) -> str:
    if not ref_no:
        return ""
    cursor.execute("SELECT customcode FROM receiptpayment01t WHERE companyid = %s AND receiptno = %s", (companyid, ref_no))
    row = cursor.fetchone()
    return str((row and row[0]) or "").strip()


def _rp_credit_codes(cursor, companyid: str, op: str, data: dict, ref_no: str | None) -> list[str]:
    """수금/지급 저장 · 삭제로 미수가 바뀔 수 있는 거래처 (지금 전표의 거래처 + 수정 후 거래처). 잠금 순서를 위해 정렬."""
    codes = {_rp_stored_customer(cursor, companyid, ref_no)}
    if op == "save":
        codes.add(str((data.get("item") or {}).get("customcode") or "").strip())
    return sorted(codes - {""})


def _rp_reduction(cursor, companyid: str, item: dict) -> Decimal:
    """수금/지급 입력 내용이 미수를 줄이는 금액 (거래처원장과 같은 식: 상계 + 수금이면 현금 · 어음 · 통장 · 카드 + 잡손실 − 잡이익).
    원장 시작일 전 일자의 전표는 잔액에 들어가지 않으므로 0."""
    cursor.execute("SELECT ledgerstartdate FROM company01t WHERE companyid = %s", (companyid,))
    row = cursor.fetchone()
    start, day = (row[0] if row else None), str(item.get("receiptdate") or "")[:10]
    if start and day and day < start.isoformat():
        return ZERO
    receipt = str(item.get("transactiontype") or "").strip().upper() == "RECEIPT"
    total = ZERO
    for line in item.get("items") or []:
        total += _num(line.get("offsetamt"))
        if receipt:
            total += sum((_num(line.get(k)) for k in ("cashamt", "instrumentamt", "bankamt", "cardamt", "lossamt")), ZERO) - _num(line.get("chargeamt"))
    return total


def _rp_credit_increase(cursor, companyid: str, op: str, data: dict, ref_no: str | None) -> tuple[str, Decimal]:
    """수금/지급 저장 · 삭제로 미수가 가장 많이 늘어나는 거래처와 그 금액. 늘어나는 곳이 없으면 ("", 0).
    지금 전표 몫 = 원장에서 그 전표를 뺀 잔액 − 지금 잔액 (원장 시작일 · 부도 등 원장 계산 그대로)."""
    from services.receiptpayment import CustomerLedger as ledger_module

    increase: dict[str, Decimal] = {}
    old_code = _rp_stored_customer(cursor, companyid, ref_no)
    if old_code:
        increase[old_code] = (ledger_module.receivable_balance(cursor, companyid, old_code, exclude_rp_docno=ref_no, with_vat=True)
                              - ledger_module.receivable_balance(cursor, companyid, old_code, with_vat=True))
    if op == "save":
        item = data.get("item") or {}
        new_code = str(item.get("customcode") or "").strip()
        if new_code:
            increase[new_code] = increase.get(new_code, ZERO) - _rp_reduction(cursor, companyid, item)
    code, delta = max(increase.items(), key=lambda kv: kv[1], default=("", ZERO))
    return (code, delta) if delta > 0 else ("", ZERO)


def _credit_check(cursor, companyid: str, op: str, data: dict, ref_no: str | None, target: str = "OUTBOUND") -> dict | None:
    """여신 한도 확인. 한도가 없는 거래처면 None. 결과: 한도 · 미수 잔액 · 대기 중 매출요청 · 이번 매출 · 합계 · 초과액 (모두 부가세 포함).
    수금/지급(target RECEIPT_PAYMENT): 미수가 늘어나지 않으면 None, 늘어나면 '이번' = 늘어나는 금액."""
    from services.receiptpayment import CustomerLedger as ledger_module

    item = data.get("item") or {}
    if target == "RECEIPT_PAYMENT":
        for rp_code in _rp_credit_codes(cursor, companyid, op, data, ref_no):   # 계산 전에 잠근다 (원장을 읽는 사이 다른 저장이 끼지 않게)
            _lock_credit(cursor, companyid, rp_code)
        code, rp_increase = _rp_credit_increase(cursor, companyid, op, data, ref_no)
    else:
        code = _credit_customer(cursor, companyid, op, data, ref_no)
    if not code:
        return None
    # 같은 거래처의 매출 저장 · 요청을 한 줄로 세운다 (확인과 저장이 같은 트랜잭션이라 동시에 한도를 넘지 못함)
    _lock_credit(cursor, companyid, code)
    cursor.execute("SELECT customername, creditlimit FROM customer01t WHERE companyid = %s AND customercode = %s", (companyid, code))
    row = cursor.fetchone()
    limit = _num(row[1]) if row and row[1] is not None else ZERO
    if limit <= 0:
        return None
    existing = (ref_no or None) if op != "delete" and target != "RECEIPT_PAYMENT" else None   # 매출 수정 · 단가 수정: 그 전표의 지금 금액은 빼고 새 금액으로 본다 (등록은 ref_no 없음)
    if target == "RECEIPT_PAYMENT":   # 수금 삭제 · 감액: 지금 잔액에 늘어나는 만큼만 더한다
        this = rp_increase
    elif op == "delete":   # 매출반품 삭제: 반품 금액(부가세 포함)만큼 미수가 다시 생긴다
        cursor.execute("SELECT COALESCE(SUM(COALESCE(supplyamt, 0) + COALESCE(vat, 0)), 0) FROM outboundreturn02t WHERE companyid = %s AND receiptno = %s",
                       (companyid, ref_no))
        this = _num(cursor.fetchone()[0])
    elif op == "save":
        units = price_unit_module.load(cursor, companyid)
        goods = [_line_amount(line, units) for line in _with_lot_length(cursor, companyid, item.get("items") or [])]
        this = sum((supply + _line_vat(supply) for supply in goods), ZERO) + sum(
            (_num(exp.get("supplyamt")) + _num(exp.get("vat")) for exp in item.get("expenses") or []
             if str(exp.get("purchaseyn") or "N").strip().upper() != "Y"), ZERO)
    else:   # 단가 수정
        this = _sales_credit_amount(cursor, companyid, ref_no, _price_changes(item), with_vat=True)
    old = _sales_credit_amount(cursor, companyid, existing, with_vat=True) if existing else ZERO
    balance = ledger_module.receivable_balance(cursor, companyid, code, exclude_docno=existing, with_vat=True)
    pending = _pending_credit(cursor, companyid, code)
    used = balance + pending + this
    q0 = lambda v: str(v.quantize(Decimal("1"), rounding=ROUND_HALF_UP))   # noqa: E731
    return {"customcode": code, "customname": (row and row[0]) or "", "limit": q0(limit), "balance": q0(balance),
            "pending": q0(pending), "this": q0(this), "delta": q0(this - old), "used": q0(used),
            "over": q0(max(used - limit, ZERO)), "is_over": used > limit}


def _pending_credit(cursor, companyid: str, code: str) -> Decimal:
    """대기 중인 같은 거래처 매출요청 (수정 요청은 늘어나는 만큼만) + 미수가 늘어나는 수금/지급 요청 (늘어나는 만큼).
    여신 내역이 없는 요청(여신 통제를 켜기 전 · 한도가 없던 때 만든 요청)은 요청 금액(공급가) × 1.1 로 본다."""
    cursor.execute(
        """SELECT COALESCE(SUM(COALESCE(NULLIF(q.payload#>>'{credit,delta}', '')::numeric, ROUND(q.amount * 1.1), 0)), 0)
           FROM approval_request01t q
           WHERE q.companyid = %s AND q.status IN ('PENDING', 'PROCESSING')
             AND ((q.target = 'OUTBOUND' AND q.op IN ('save', 'sales_fields')) OR (q.target = 'OUTBOUND_RETURN' AND q.op = 'delete')
                  OR (q.target = 'RECEIPT_PAYMENT' AND NULLIF(q.payload#>>'{credit,delta}', '') IS NOT NULL))
             AND COALESCE(q.payload#>>'{credit,customcode}', q.payload#>>'{data,item,customcode}') = %s
             AND q.requestno IS DISTINCT FROM NULLIF(current_setting('mosco.approval_request', true), '')""",
        (companyid, code),
    )
    return _num(cursor.fetchone()[0])


# ── AI 업무비서용 여신 조회 (여신 통제와 같은 계산 · 읽기만) ──────────────────
def credit_overview(companyid: str, query: str) -> dict:
    """거래처 하나의 여신: 한도 · 미수 잔액 · 승인 대기(미수 증가) · 남은 여신 (모두 부가세 포함, 원).
    이름이 여러 거래처에 맞으면 {"candidates": [...]} 만 돌려준다."""
    from services.receiptpayment import CustomerLedger as ledger_module   # 순환 참조 방지

    text = str(query or "").strip()
    like = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    with _db.connect() as connection, connection.cursor() as cursor:
        control_on = _credit_on(cursor, companyid)
        cursor.execute(
            """SELECT customercode, customername, creditlimit FROM customer01t
               WHERE companyid = %s AND (customercode = %s OR customername ILIKE %s)
               ORDER BY (customercode = %s OR LOWER(BTRIM(customername)) = LOWER(%s)) DESC, customername LIMIT 6""",
            (companyid, text, like, text, text),
        )
        found = cursor.fetchall()
        exact = [r for r in found if r[0] == text or str(r[1] or "").strip().lower() == text.lower()]
        if exact:
            found = exact[:1]
        if len(found) != 1:
            return {"control_on": control_on, "candidates": [r[1] for r in found]}
        code, name, limit = found[0]
        balance = ledger_module.receivable_balance(cursor, companyid, code, with_vat=True)
        pending = _pending_credit(cursor, companyid, code)
    limit = _num(limit) if limit is not None else ZERO
    return {"control_on": control_on, "customcode": code, "customname": name, "limit": limit if limit > 0 else None,
            "balance": balance, "pending": pending}


def credit_requests(companyid: str, email: str | None = None, customer: str = "", limit: int = 5) -> list[dict]:
    """여신 내역이 남은 최근 요청 (요청 상세의 '여신' 카드와 같은 숫자). email 을 주면 그 사람이 올린 요청만."""
    where, params = ["q.companyid = %s", "jsonb_typeof(q.payload->'credit') = 'object'"], [companyid]
    if email:
        where.append("q.created_by = %s")
        params.append(email)
    if customer:
        where.append("(q.payload#>>'{credit,customcode}' = %s OR q.payload#>>'{credit,customname}' ILIKE %s)")
        params += [customer, "%" + customer.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"]
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT q.requestno, q.target, q.action, q.op, q.status, q.summary, q.createdat, q.decided_at, q.reject_reason,
                       q.payload->'credit' AS credit, q.payload->'reasons' AS reasons
                FROM approval_request01t q WHERE {' AND '.join(where)} ORDER BY q.createdat DESC LIMIT %s""",
            (*params, limit),
        )
        return _rows(cursor)


def _lines_and_weight(cursor, companyid: str, target: str, op: str, data: dict, ref_no: str | None):
    """목록의 건수 · 중량. 입력 내용에서 세고, 번호만 오는 요청(삭제 · 담당자 변경 등)은 저장된 전표에서 센다."""
    item = data.get("item") or {}
    if target == "CUSTOMER":
        rows = data.get("items")
        return (len(rows) if rows else 1), None
    if op == "save":
        lines = item.get("items") or []
        weight = (sum((_num(line.get("weight")) for line in lines), ZERO)
                  if target in ("INBOUND", "OUTBOUND") or target in RETURN_TARGETS else None)
        return len(lines), weight
    table = {"INBOUND": "inbound02t", "OUTBOUND": "outbound02t", "RECEIPT_PAYMENT": "receiptpayment02t",
             "INBOUND_RETURN": "inboundreturn02t", "OUTBOUND_RETURN": "outboundreturn02t"}.get(target)
    if not table or not ref_no:
        return None, None
    weight_sql = "COALESCE(SUM(weight), 0)" if target != "RECEIPT_PAYMENT" else "NULL"
    cursor.execute(f"SELECT COUNT(*), {weight_sql} FROM {table} WHERE companyid = %s AND receiptno = %s", (companyid, ref_no))
    count, weight = cursor.fetchone()
    return int(count or 0), (_num(weight) if weight is not None else None)


_HEADER_TABLE = {"INBOUND": ("inbound01t", "receptdate"), "OUTBOUND": ("outbound01t", "receptdate"),
                 "RECEIPT_PAYMENT": ("receiptpayment01t", "receiptdate"),
                 "INBOUND_RETURN": ("inboundreturn01t", "receptdate"), "OUTBOUND_RETURN": ("outboundreturn01t", "receptdate")}

# ── 수정 요청: 무엇을 바꾸는지 (변경 전 → 변경 후) ─────────────────────────
_CUSTOMER_FIELDS = [
    ("customername", "거래처명"), ("tradetype", "거래구분"), ("ownertype", "사업자유형"), ("businessno", "사업자번호"),
    ("corporationno", "법인번호"), ("ceoname", "대표자"), ("businesstype", "업태"), ("industry", "업종"),
    ("manager", "업체 담당자"), ("phone", "전화"), ("fax", "팩스"), ("email", "이메일"), ("zipcode", "우편번호"),
    ("address", "주소"), ("address2", "상세주소"), ("bankcode", "은행"), ("accountno", "계좌번호"), ("useyn", "사용여부"),
    ("remark", "비고"), ("openingreceivable", "기초 미수금"), ("openingpayable", "기초 미지급금"), ("creditlimit", "여신한도"),
]
_MONEY_FIELDS = {"openingreceivable", "openingpayable", "creditlimit"}
_RP_KEYS = [("cashamt", "현금"), ("instrumentamt", "어음/수표"), ("bankamt", "은행"), ("cardamt", "카드"),
            ("offsetamt", "상계"), ("lossamt", "잡손실"), ("chargeamt", "잡이익")]


def _fmt_num(value, digits: int = 3) -> str:
    number = _num(value)
    text = f"{number:,.{digits}f}".rstrip("0").rstrip(".") if digits else f"{number:,.0f}"
    return text or "0"


def _same(before, after) -> bool:
    if isinstance(before, (int, float, Decimal)) or isinstance(after, (int, float, Decimal)):
        return _num(before) == _num(after)
    return str(before or "").strip() == str(after or "").strip()


def _change(label: str, before, after) -> dict:
    blank = lambda v: v if str(v if v is not None else "").strip() else "(없음)"   # noqa: E731
    return {"label": label, "before": blank(before), "after": blank(after)}


def _line_text(qty, weight, price) -> str:
    return f"{_fmt_num(qty)}개 · {_fmt_num(weight)}kg · 단가 {_fmt_num(price, 2)}원"   # 저장하는 자리까지 (작은 변경도 보이게)


def _spec_text(thickness, width, length) -> str:
    parts = [_fmt_num(v, 3 if i == 0 else 0) for i, v in enumerate((thickness, width, length)) if _num(v) > 0]
    return " × ".join(parts)


def _customer_changes(cursor, companyid: str, data: dict) -> list[dict]:
    item = data.get("item") or {}
    cursor.execute("SELECT * FROM customer01t WHERE companyid = %s AND customercode = %s", (companyid, item.get("customercode")))
    row = cursor.fetchone()
    if not row:
        return []
    old = dict(zip([d[0] for d in cursor.description], row))
    new = {**item, "useyn": "N" if str(item.get("useryn") or "").strip().upper() in {"N", "미사용", "사용중지"} else "Y"}
    banks = {}
    if not _same(old.get("bankcode"), new.get("bankcode")):
        cursor.execute("SELECT code, code_name FROM codemaster01t WHERE companyid = %s AND groupcode = 'BANK'", (companyid,))
        banks = {code: name for code, name in cursor.fetchall()}
    show = {
        "ownertype": lambda v: {"CORP": "법인사업자", "INDIV": "개인사업자"}.get(str(v or "").upper(), v),
        "useyn": lambda v: "사용중지" if str(v or "").upper() == "N" else "사용중",
        "bankcode": lambda v: banks.get(v, v),
    }
    changes = []
    for key, label in _CUSTOMER_FIELDS:
        before, after = old.get(key), new.get(key)
        if key in _MONEY_FIELDS:
            if _num(before) == _num(after):
                continue
            changes.append(_change(label, _fmt_num(before, 0) + "원" if _num(before) else "", _fmt_num(after, 0) + "원" if _num(after) else ""))
        elif not _same(before, after):
            fn = show.get(key, lambda v: v)
            changes.append(_change(label, fn(before), fn(after)))
    return changes


def _customer_names(cursor, companyid: str, codes) -> dict:
    codes = sorted({str(code or "").strip() for code in codes} - {""})
    if not codes:
        return {}
    cursor.execute("SELECT customercode, customername FROM customer01t WHERE companyid = %s AND customercode = ANY(%s)", (companyid, codes))
    return {code: (name or code) for code, name in cursor.fetchall()}


def _row_changes(old_rows: list[dict], new_rows: list[dict], pair_key: str, name, describe) -> list[dict]:
    """줄 목록 비교 (기타비용 · 어음). 줄 = {칸 이름: 화면에 보일 값}. 똑같은 줄은 지우고, 남은 줄은 pair_key 가 같은 것끼리 → 순서대로 짝지어
    바뀐 칸만 보여 준다. 짝이 없으면 추가 · 삭제. 순서만 바뀐 것은 변경이 아니다."""
    left = defaultdict(list)
    for row in old_rows:
        left[tuple(row.items())].append(row)
    added = []
    for row in new_rows:
        same = left.get(tuple(row.items()))
        if same:
            same.pop()
        else:
            added.append(row)
    kept = {id(row) for rows in left.values() for row in rows}
    removed = [row for row in old_rows if id(row) in kept]
    by_key = defaultdict(deque)
    for row in removed:
        by_key[row[pair_key]].append(row)
    partner, used = {}, set()
    for index, row in enumerate(added):
        if by_key[row[pair_key]]:
            partner[index] = by_key[row[pair_key]].popleft()
            used.add(id(partner[index]))
    rest = deque(row for row in removed if id(row) not in used)
    for index in range(len(added)):
        if index not in partner and rest:
            partner[index] = rest.popleft()
    changes = []
    for index, row in enumerate(added):
        old = partner.get(index)
        if old is None:
            changes.append(_change(name(row), "(없음)", describe(row)))
        else:
            changes += [_change(f"{name(old)} {field}", old[field], row[field]) for field in row if old[field] != row[field]]
    return changes + [_change(name(row), describe(row), "(삭제)") for row in rest]


def _expense_changes(cursor, companyid: str, ref_no: str, item: dict) -> list[dict]:
    """매출 기타비용: 구분 · 금액 · 부가세 · 누가 부담하는지(매출처 부담 / 어느 거래처에 지급) · 비고."""
    cols = ("costname", "supplyamt", "vat", "purchaseyn", "customcode", "description")
    cursor.execute(f"SELECT {', '.join(cols)} FROM outbound03t WHERE companyid = %s AND receiptno = %s ORDER BY lineno", (companyid, ref_no))
    old = [dict(zip(cols, row)) for row in cursor.fetchall()]
    new = item.get("expenses") or []
    paid = lambda row: str(row.get("purchaseyn") or "N").strip().upper() == "Y"   # noqa: E731
    names = _customer_names(cursor, companyid, [row.get("customcode") for row in [*old, *new] if paid(row)])

    def view(row):
        code = str(row.get("customcode") or "").strip()
        return {"구분": str(row.get("costname") or "").strip(), "금액": _fmt_num(row.get("supplyamt"), 2) + "원",
                "부가세": _fmt_num(row.get("vat"), 2) + "원",
                "부담": f"우리 부담 · {names.get(code, code) or '거래처 없음'} 지급" if paid(row) else "매출처 부담",
                "비고": str(row.get("description") or "").strip()}
    return _row_changes([view(r) for r in old], [view(r) for r in new], "구분", lambda r: r["구분"] or "기타비용",
                        lambda r: f"{r['금액']} · 부가세 {r['부가세']} · {r['부담']}")


def _rp_line_changes(cursor, companyid: str, ref_no: str, item: dict) -> list[dict]:
    """수금/지급 상세: 어음 · 수표는 줄마다 모든 칸, 현금 등은 줄 비고 (금액은 결제수단별 합계로 따로 보여 준다)."""
    from services.receiptpayment.ReceiptPayment import INSTRUMENT_OPTIONS   # 순환 참조 방지

    cols = ("instrumentamt", "instrumenttype", "instrumentno", "issuedate", "maturitydate", "issuercompany", "issuer", "issuekind",
            "instrumentstatus", "custodyaccount", "custodybank", "description", "source_receiptno", "source_lineno")
    cursor.execute(f"SELECT {', '.join(cols)} FROM receiptpayment02t WHERE companyid = %s AND receiptno = %s ORDER BY lineno", (companyid, ref_no))
    old = [dict(zip(cols, row)) for row in cursor.fetchall()]
    new = item.get("items") or []
    receipt = str(item.get("transactiontype") or "").strip().upper() == "RECEIPT"
    text = lambda row, key: str(row.get(key) or "").strip()   # noqa: E731

    def option(row, key):
        return INSTRUMENT_OPTIONS[key].get(text(row, key).upper(), text(row, key))

    def view(row, saved):
        status, kind = option(row, "instrumentstatus"), text(row, "issuekind").upper()
        if not saved and not status:   # 비워 두면 저장할 때 채우는 값 (ReceiptPayment.save_document 와 같은 규칙)
            status = ("보관" if kind != "OWN" else "") if receipt else ("배서" if kind == "OTHER" else "보관")
        source = f"{text(row, 'source_receiptno')} / {row.get('source_lineno')}" if text(row, "source_receiptno") else ""
        return {"번호": text(row, "instrumentno"), "종류": option(row, "instrumenttype"), "금액": _fmt_num(row.get("instrumentamt"), 2) + "원",
                "발행일": text(row, "issuedate")[:10], "만기일": text(row, "maturitydate")[:10], "발행회사": text(row, "issuercompany"),
                "발행자": text(row, "issuer"), "발행구분": option(row, "issuekind"), "처리상태": status,
                "보관계좌": text(row, "custodyaccount"), "보관은행": text(row, "custodybank"), "보유증권": source, "비고": text(row, "description")}

    note = lambda row: _num(row.get("instrumentamt")) > 0   # noqa: E731
    changes = _row_changes([view(r, True) for r in old if note(r)], [view(r, False) for r in new if note(r)], "번호",
                           lambda r: f"{r['종류'] or '어음/수표'} {r['번호']}".strip(),
                           lambda r: " · ".join(x for x in (r["금액"], r["만기일"] and f"만기 {r['만기일']}", r["발행회사"]) if x))
    old_memo, new_memo = (" / ".join(text(r, "description") for r in rows if not note(r) and text(r, "description")) for rows in (old, new))
    return changes + ([_change("상세 비고", old_memo, new_memo)] if old_memo != new_memo else [])


def _document_changes(cursor, companyid: str, target: str, data: dict, ref_no: str) -> list[dict]:
    """매입 · 매출 · 수금/지급 전표 수정: 머리 칸 + 품목 줄(추가 · 삭제 · 수량/중량/단가 …) + 기타비용 · 어음 + 합계.
    저장되는 칸은 모두 비교한다 — 빠진 칸이 있으면 결재자가 바뀐 줄 모르고 승인한다 (2026-12-08: 거래처 · 수금/지급 구분 · 비용 부담)."""
    item = data.get("item") or {}
    header = {"INBOUND": ("inbound01t", "receptdate", ["manager", "description"]),
              "OUTBOUND": ("outbound01t", "receptdate", ["manager", "destination", "description"]),
              "RECEIPT_PAYMENT": ("receiptpayment01t", "receiptdate", ["manager", "description"])}[target]
    table, date_col, cols = header
    cursor.execute(f"SELECT {date_col}, {', '.join(cols)} FROM {table} WHERE companyid = %s AND receiptno = %s", (companyid, ref_no))
    row = cursor.fetchone()
    if not row:
        return []
    labels = {"manager": "담당자", "destination": "착지", "description": "비고"}
    changes = []
    if target == "RECEIPT_PAYMENT":   # 돈의 방향 · 상대가 바뀌는 것을 맨 위에
        cursor.execute("SELECT transactiontype, customcode, customname FROM receiptpayment01t WHERE companyid = %s AND receiptno = %s",
                       (companyid, ref_no))
        old_type, old_code, old_name = (str(value or "").strip() for value in cursor.fetchone())
        new_type, new_code = str(item.get("transactiontype") or "").strip().upper(), str(item.get("customcode") or "").strip()
        if old_type.upper() != new_type:
            changes.append(_change("구분", RP_TYPE_LABEL.get(old_type.upper(), old_type), RP_TYPE_LABEL.get(new_type, new_type)))
        if old_code != new_code:
            new_name = _customer_names(cursor, companyid, [new_code]).get(new_code) or str(item.get("customname") or "")
            same_name = old_name == new_name   # 이름이 같은 다른 거래처면 코드까지
            changes.append(_change("거래처", f"{old_name} ({old_code})" if same_name else old_name,
                                   f"{new_name} ({new_code})" if same_name else new_name))
    old_date, new_date = str(row[0] or "")[:10], str(item.get(date_col) or "")[:10]
    if old_date != new_date:
        changes.append(_change("일자", old_date, new_date))
    for col, value in zip(cols, row[1:]):
        if col in item and not _same(value, item.get(col)):
            changes.append(_change(labels[col], value, item.get(col)))

    if target == "RECEIPT_PAYMENT":
        cursor.execute(
            f"SELECT {', '.join(f'COALESCE(SUM({k}), 0)' for k, _ in _RP_KEYS)} FROM receiptpayment02t WHERE companyid = %s AND receiptno = %s",
            (companyid, ref_no),
        )
        old_sums = cursor.fetchone()
        for (key, label), before in zip(_RP_KEYS, old_sums):
            after = sum((_num(line.get(key)) for line in item.get("items") or []), ZERO)
            if _num(before) != after:
                changes.append(_change(label, _fmt_num(before, 2) + "원", _fmt_num(after, 2) + "원"))
        return changes + _rp_line_changes(cursor, companyid, ref_no, item)

    detail = "inbound02t" if target == "INBOUND" else "outbound02t"
    src_cols = "stocksourcetype, stocksourceno, stocksourceline" if target == "OUTBOUND" else "NULL, NULL, NULL"
    cursor.execute(
        f"""SELECT lineno, itemname, thickness, width, length, qty, weight, unitprice, {src_cols},
                   {"unit, adjweight, supplyamt, description" if target == "OUTBOUND" else "NULL, NULL, NULL, NULL"}
            FROM {detail} WHERE companyid = %s AND receiptno = %s ORDER BY lineno""",
        (companyid, ref_no),
    )
    old_lines = cursor.fetchall()
    new_lines = item.get("items") or []
    if target == "OUTBOUND":
        # 매출: 원천 재고(전표번호 · 순번)로 줄을 맞춘다. 같은 재고를 두 줄로 나눠 넣을 수 있어 몇 번째 줄인지도 본다
        def keyed(rows, source):
            seen, result = defaultdict(int), {}
            for row in rows:
                kind, number, line = source(row)
                key = (str(kind or "").strip().upper(), str(number or "").strip(), int(line or 0))
                seen[key] += 1
                result[(*key, seen[key])] = row
            return result

        old_map = keyed(old_lines, lambda r: r[8:11])
        new_map = keyed(_with_lot_length(cursor, companyid, new_lines),
                        lambda l: (l.get("stocksourcetype"), l.get("stocksourceno"), l.get("stocksourceline")))
        missing = sorted({k[:3] for k in new_map if k not in old_map})
        names = {}
        if missing:
            cursor.execute(
                """SELECT UPPER(sourcetype), sourceno, sourceline, itemname, thickness, width, length FROM currentstock01t
                   WHERE companyid = %s AND (UPPER(sourcetype), sourceno, sourceline) IN
                         (SELECT * FROM unnest(%s::varchar[], %s::varchar[], %s::integer[]))""",
                (companyid, [k[0] for k in missing], [k[1] for k in missing], [k[2] for k in missing]),
            )
            names = {(t, n, int(l)): (name, th, wd, ln) for t, n, l, name, th, wd, ln in cursor.fetchall()}
        # 단가단위: 저장은 코드명, 입력은 코드 → 이름으로 맞춰 비교
        cursor.execute("SELECT code, code_name FROM codemaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT'", (companyid,))
        unit_names = {str(code or "").strip(): str(name or "").strip() for code, name in cursor.fetchall()}
        unit_text = lambda value: unit_names.get(str(value or "").strip()) or str(value or "").strip()   # noqa: E731
        units = price_unit_module.load(cursor, companyid)
        for key in list(old_map) + [k for k in new_map if k not in old_map]:
            old, new = old_map.get(key), new_map.get(key)
            name, th, wd, ln = old[1:5] if old else names.get(key[:3], ("", None, None, None))
            row_no = old[0] if old else list(new_map).index(key) + 1   # 규격이 같은 줄도 구분되게 (단가 수정과 같은 표시)
            label = " ".join(x for x in (f"{row_no}행", name or f"{key[1]} · {key[2]}", _spec_text(th, wd, ln)) if x)
            before = _line_text(old[5], old[6], old[7]) if old else "(없음)"
            after = _line_text(new.get("qty"), new.get("weight"), new.get("unitprice")) if new else "(삭제)"
            if not old or not new:
                changes.append(_change(label, before, after))
                continue
            for title, value, field, digits, tail in (("수량", old[5], "qty", 3, "개"), ("중량", old[6], "weight", 3, "kg"), ("단가", old[7], "unitprice", 2, "원")):
                was, now = _fmt_num(value, digits) + tail, _fmt_num(new.get(field), digits) + tail
                if was != now:
                    changes.append(_change(f"{label} {title}", was, now))
            old_unit, new_unit = unit_text(old[11]), unit_text(new.get("unit"))
            if old_unit != new_unit:
                changes.append(_change(label + " 단가단위", old_unit, new_unit))
            if _num(old[12]) != _num(new.get("adjweight")):
                changes.append(_change(label + " 조정중량", _fmt_num(old[12]) + "kg", _fmt_num(new.get("adjweight")) + "kg"))
            # 공급가: 직접 입력했거나, 수량 · 중량 · 단가는 그대로인데 금액만 달라질 때 (나머지는 위 줄과 합계로 보인다)
            new_supply = _line_amount(new, units)
            if _num(old[13]) != new_supply and (_num(new.get("supplyamt")) != 0 or before == after):
                changes.append(_change(label + " 공급가", _fmt_num(old[13], 2) + "원", _fmt_num(new_supply, 2) + "원"))
            if not _same(old[14], new.get("description")):
                changes.append(_change(label + " 비고", old[14], new.get("description")))
        changes += _expense_changes(cursor, companyid, ref_no, item)
    else:
        # 매입: 줄 순서대로 비교 (품목이 바뀌면 품목까지 보여 준다)
        for index in range(max(len(old_lines), len(new_lines))):
            old = old_lines[index] if index < len(old_lines) else None
            new = new_lines[index] if index < len(new_lines) else None
            describe = lambda name, th, wd, ln, q, w, pr: " ".join(x for x in (name or "", _spec_text(th, wd, ln)) if x) + " · " + _line_text(q, w, pr)   # noqa: E731
            before = describe(*old[1:8]) if old else "(없음)"
            after = describe(new.get("itemname"), new.get("thickness"), new.get("width"), new.get("length"),
                             new.get("qty"), new.get("weight"), new.get("unitprice")) if new else "(삭제)"
            if before != after:
                changes.append(_change(f"{index + 1}행", before, after))

    goods_before, exp_before = _stored_amounts(cursor, companyid, target, ref_no)
    goods_after, exp_after = _payload_amounts(cursor, companyid, target, item)
    if (goods_before + exp_before).quantize(Decimal("1")) != (goods_after + exp_after).quantize(Decimal("1")):
        changes.append(_change("금액 합계", _fmt_num(goods_before + exp_before, 0) + "원", _fmt_num(goods_after + exp_after, 0) + "원"))
    return changes


def _priced_lines(cursor, companyid: str, receiptno: str, item: dict) -> list[tuple]:
    """매출 단가 수정 뒤의 품목 [(단가, 공급가)] — 순번 순서. 바꾸지 않은 줄은 저장된 값 그대로 (저장 때와 같은 계산)."""
    prices = _price_changes(item)
    cursor.execute("""SELECT lineno, qty, weight, length, unit, unitprice, supplyamt FROM outbound02t
                      WHERE companyid = %s AND receiptno = %s ORDER BY lineno""", (companyid, receiptno))
    lines = cursor.fetchall()
    units = price_unit_module.load(cursor, companyid) if prices else {}
    result = []
    for lineno, qty, weight, length, unit, old_price, supply in lines:
        price, entered = prices.get(int(lineno), (None, None))
        if entered is not None:
            result.append((price, entered))
        elif price is None or (old_price is not None and _num(old_price) == _num(price)):
            result.append((old_price, _num(supply)))
        else:
            result.append((price, price_unit_module.supply_amount(price_unit_module.basis_of(units, unit), weight, qty, length, price)))
    return result


def _compute_changes(cursor, companyid: str, target: str, op: str, action: str, data: dict, ref_no: str | None) -> list[dict]:
    """수정 요청의 변경 내용. 등록 · 삭제는 비어 있다."""
    if action != "UPDATE" or not ref_no:
        return []
    if target == "CUSTOMER":
        return _customer_changes(cursor, companyid, data)
    if op == "save":
        return _document_changes(cursor, companyid, target, data, ref_no)
    if op in ("manager", "sales_fields"):
        table = {"INBOUND": "inbound01t", "OUTBOUND": "outbound01t"}.get(target)
        cols = "manager, destination" if target == "OUTBOUND" else "manager, NULL"
        cursor.execute(f"SELECT {cols} FROM {table} WHERE companyid = %s AND receiptno = %s", (companyid, ref_no))
        row = cursor.fetchone() or (None, None)
        item = data.get("item") or {}
        new_manager = data.get("manager") if op == "manager" else item.get("manager")
        changes = []
        if new_manager is not None and not _same(row[0], new_manager):
            changes.append(_change("담당자", row[0], new_manager))
        if op == "sales_fields":
            if item.get("destination") is not None and not _same(row[1], item.get("destination")):
                changes.append(_change("착지", row[1], item.get("destination")))
            prices = _price_changes(item)
            if prices:
                cursor.execute(
                    """SELECT lineno, itemname, thickness, width, length, unitprice, supplyamt FROM outbound02t
                       WHERE companyid = %s AND receiptno = %s AND lineno = ANY(%s) ORDER BY lineno""",
                    (companyid, ref_no, list(prices)),
                )
                for lineno, name, th, wd, ln, old_price, old_supply in cursor.fetchall():
                    new_price, entered = prices[int(lineno)]
                    head = " ".join(x for x in (f"{lineno}행 {name or ''}".strip(), _spec_text(th, wd, ln)) if x)
                    if _num(old_price) != _num(new_price):
                        changes.append(_change(head + " 단가", _fmt_num(old_price, 2) + "원", _fmt_num(new_price, 2) + "원"))
                    if entered is not None and _num(old_supply) != entered:
                        changes.append(_change(head + " 공급가", _fmt_num(old_supply, 2) + "원", _fmt_num(entered, 2) + "원"))
                goods, expenses = _stored_amounts(cursor, companyid, target, ref_no)   # 전표 수정 · 요청 금액과 같은 기준 (물품 + 기타비용 전체)
                before = goods + expenses
                after = sum((supply for _price, supply in _priced_lines(cursor, companyid, ref_no, item)), ZERO) + expenses
                if before.quantize(Decimal("1")) != after.quantize(Decimal("1")):
                    changes.append(_change("금액 합계", _fmt_num(before, 0) + "원", _fmt_num(after, 0) + "원"))
        return changes
    return []


def _party_and_date(cursor, companyid: str, target: str, op: str, data: dict, ref_no: str | None) -> tuple[str, str]:
    """목록에 보여 줄 (거래처, 전표일자). 입력 내용에서 읽고, 삭제 · 담당자 변경처럼 번호만 오면 저장된 전표에서 읽는다."""
    item = data.get("item") or {}
    if target == "CUSTOMER":
        rows = data.get("items") or []
        if rows:
            first = str(rows[0].get("customername") or "")
            return (f"{first} 외 {len(rows) - 1}곳" if len(rows) > 1 else first), ""
        return str(item.get("customername") or ""), ""
    if op == "save" and target in RETURN_TARGETS:   # 반품 등록: 거래처 = 원전표 거래처
        cursor.execute(f"SELECT customname FROM {RETURN_TARGETS[target][2]}01t WHERE companyid = %s AND receiptno = %s",
                       (companyid, str(item.get("orgreceiptno") or "").strip()))
        row = cursor.fetchone()
        return str((row and row[0]) or ""), str(item.get("receptdate") or "")[:10]
    if op == "save":
        lines = item.get("items") or []
        party = item.get("customname") or (lines[0].get("customname") if lines else "") or ""
        return str(party), str(item.get("receptdate") or item.get("receiptdate") or "")[:10]
    table = _HEADER_TABLE.get(target)
    if table and ref_no:
        cursor.execute(f"SELECT customname, {table[1]} FROM {table[0]} WHERE companyid = %s AND receiptno = %s", (companyid, ref_no))
        row = cursor.fetchone()
        if row:
            return str(row[0] or ""), str(row[1] or "")[:10]
    return "", ""


def _ensure_exists(cursor, companyid: str, target: str, ref_no: str):
    """수정 · 삭제 대상이 실제로 있는지 (없으면 승인요청을 만들지 않고 바로 알려 준다)."""
    if target == "CUSTOMER":
        cursor.execute("SELECT 1 FROM customer01t WHERE companyid = %s AND customercode = %s", (companyid, ref_no))
        missing = "거래처를 찾을 수 없습니다."
    else:
        table = _HEADER_TABLE.get(target, (None,))[0]
        if not table:
            return
        cursor.execute(f"SELECT 1 FROM {table} WHERE companyid = %s AND receiptno = %s", (companyid, ref_no))
        missing = f"전표 {josa(ref_no, '을를')} 찾을 수 없습니다. 목록을 새로고침해 주세요."
    if cursor.fetchone() is None:
        raise idempotency.TargetNotFoundError(missing)


def ensure_no_pending(cursor, companyid: str, target: str, ref_no: str):
    """이 전표 · 거래처에 대기 중인 승인요청이 있으면 막는다 (승인 실행 중인 그 요청 자신은 제외)."""
    cursor.execute(
        """SELECT requestno FROM approval_request01t
           WHERE companyid = %s AND target = %s AND ref_no = %s AND status IN ('PENDING', 'PROCESSING')
             AND requestno IS DISTINCT FROM NULLIF(current_setting('mosco.approval_request', true), '')
           ORDER BY createdat LIMIT 1""",
        (companyid, target, ref_no),
    )
    row = cursor.fetchone()
    if row:
        raise ValueError(f"{josa(ref_no, '은는')} 승인 대기 중인 요청({row[0]})이 있어 수정 · 삭제할 수 없습니다. 요청이 처리된 뒤 다시 시도해 주세요.")


def assert_no_pending(user: dict, target: str, ref_nos) -> None:
    """통제 화면 밖에서 같은 전표 · 거래처를 바꾸는 기능(증권 처리 · 기초잔액 반영 등)도 대기 중인 요청이 있으면 막는다."""
    codes = sorted({str(code or "").strip() for code in ([ref_nos] if isinstance(ref_nos, str) else ref_nos) if str(code or "").strip()})
    if not codes:
        return
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT ref_no, requestno FROM approval_request01t
               WHERE companyid = %s AND target = %s AND ref_no = ANY(%s) AND status IN ('PENDING', 'PROCESSING')
               ORDER BY createdat LIMIT 1""",
            (user["companyid"], target, codes),
        )
        row = cursor.fetchone()
    if row:
        raise ValueError(f"{josa(row[0], '은는')} 승인 대기 중인 요청({row[1]})이 있어 바꿀 수 없습니다. 요청이 처리된 뒤 다시 시도해 주세요.")


def _inbound_reservations(cursor, companyid: str, receiptno: str) -> list[dict]:
    """매입 수정 · 삭제 요청: 그 매입에서 생긴 재고를 남은 양 그대로 예약한다 (요청이 끝날 때까지 매출 · 이동 · 가공에서 못 씀).
    이미 다른 승인요청(매출 등)이 이 재고를 예약했으면 승인 때 실패하므로 요청을 받지 않는다."""
    cursor.execute(
        """SELECT UPPER(sourcetype), sourceno, sourceline, COALESCE(qty, 0), COALESCE(weight, 0)
           FROM currentstock01t
           WHERE companyid = %s AND UPPER(sourcetype) = 'INBOUND' AND sourceno = %s
           ORDER BY sourceline
           FOR UPDATE""",
        (companyid, receiptno),
    )
    rows = [r for r in cursor.fetchall() if _num(r[3]) > 0 or _num(r[4]) > 0]
    taken = reservation_module.reserved_by_others(cursor, companyid, [(r[0], r[1], r[2]) for r in rows])
    if taken:
        key, requests = next(iter(taken.items()))
        raise ValueError(f"이 매입의 재고({key[1]} / 순번 {key[2]})가 승인 대기 중인 요청({requests})에 예약되어 있어 수정 · 삭제를 요청할 수 없습니다.")
    return [{"sourcetype": t, "sourceno": n, "sourceline": int(l), "qty": str(q), "weight": str(w)} for t, n, l, q, w in rows]


def _return_reservations(cursor, companyid: str, target: str, op: str, data: dict, ref_no: str | None) -> list[dict]:
    """반품 요청이 승인될 때 재고에서 빠질 양을 예약한다 (그 사이 다른 곳에서 써서 승인이 실패하지 않게).
      매입반품 등록 = 반품할 로트의 반품 수량 · 중량, 매출반품 삭제 = 되돌렸던 로트의 그 수량 · 중량.
      매입반품 삭제 · 매출반품 등록은 재고가 늘어나는 쪽이라 예약하지 않는다."""
    if target == "INBOUND_RETURN" and op == "save":
        need = {}
        for line in _return_lines(cursor, companyid, target, data.get("item") or {}):
            qty, weight = need.get(line["key"], (ZERO, ZERO))
            need[line["key"]] = (qty + _num(line["qty"]), weight + _num(line["weight"]))
    elif target == "OUTBOUND_RETURN" and op == "delete" and ref_no:
        cursor.execute(
            """SELECT UPPER(stocksourcetype), stocksourceno, stocksourceline, SUM(qty), SUM(weight) FROM outboundreturn02t
               WHERE companyid = %s AND receiptno = %s GROUP BY 1, 2, 3""",
            (companyid, ref_no),
        )
        need = {(t, n, int(l)): (_num(q), _num(w)) for t, n, l, q, w in cursor.fetchall()}
    else:
        return []
    if not need:
        return []
    keys = sorted(need)
    cursor.execute(
        """SELECT UPPER(s.sourcetype), s.sourceno, s.sourceline, COALESCE(s.qty, 0), COALESCE(s.weight, 0)
           FROM currentstock01t s
           JOIN unnest(%s::varchar[], %s::varchar[], %s::integer[]) AS k(t, n, l)
             ON UPPER(s.sourcetype) = k.t AND s.sourceno = k.n AND s.sourceline = k.l
           WHERE s.companyid = %s ORDER BY 1, 2, 3 FOR UPDATE OF s""",
        ([k[0] for k in keys], [k[1] for k in keys], [k[2] for k in keys], companyid),
    )
    stock = {(t, n, int(l)): (_num(q), _num(w)) for t, n, l, q, w in cursor.fetchall()}
    taken = reservation_module.reserved_by_others(cursor, companyid, keys)
    if taken:
        key, requests = next(iter(taken.items()))
        raise ValueError(f"재고 {key[1]} / 순번 {josa(key[2], '은는')} 승인 대기 중인 요청({requests})에 예약되어 있어 요청할 수 없습니다.")
    for key, (qty, weight) in need.items():
        have_qty, have_weight = stock.get(key, (ZERO, ZERO))
        if qty > have_qty or weight > have_weight:
            raise ValueError(f"재고 {key[1]} 순번 {key[2]}의 남은 재고가 부족합니다 (수량 {have_qty:,} · 중량 {have_weight:,}kg).")
    return [{"sourcetype": k[0], "sourceno": k[1], "sourceline": k[2], "qty": str(need[k][0]), "weight": str(need[k][1])}
            for k in keys]


_FINGERPRINT_SQL = {
    "INBOUND_RETURN": [("inboundreturn01t", "receiptno"), ("inboundreturn02t", "receiptno")],
    "OUTBOUND_RETURN": [("outboundreturn01t", "receiptno"), ("outboundreturn02t", "receiptno")],
    "INBOUND": [("inbound01t", "receiptno"), ("inbound02t", "receiptno"), ("inbound03t", "receiptno")],
    "OUTBOUND": [("outbound01t", "receiptno"), ("outbound02t", "receiptno"), ("outbound03t", "receiptno")],
    "RECEIPT_PAYMENT": [("receiptpayment01t", "receiptno"), ("receiptpayment02t", "receiptno")],
    "CUSTOMER": [("customer01t", "customercode")],
}


def _doc_fingerprint(cursor, companyid: str, target: str, ref_no: str | None) -> str | None:
    """수정 · 삭제 대상의 지금 내용 지문 (머리 · 상세 · 기타비용 전부). 요청 때 저장해 두고 승인 때 다시 비교한다
    → 요청 뒤에 다른 곳에서 바뀌었으면 승인으로 덮어쓰지 않는다."""
    tables = _FINGERPRINT_SQL.get(target)
    if not tables or not ref_no:
        return None
    parts = []
    for table, key in tables:
        cursor.execute(
            f"""SELECT COALESCE(string_agg(row_to_json(t)::text, '|' ORDER BY row_to_json(t)::text), '')
                FROM {table} t WHERE t.companyid = %s AND t.{key} = %s""",
            (companyid, ref_no),
        )
        parts.append(cursor.fetchone()[0] or "")
    cursor.execute("SELECT md5(%s)", ("#".join(parts),))
    return cursor.fetchone()[0]


class _TrialRollback(Exception):
    """시험 실행을 되돌리기 위한 신호."""


def _trial_run(target: str, op: str, companyid: str, companyname: str, data: dict, actor: str | None) -> None:
    """등록 · 수정 · 삭제 요청: 승인 때 할 저장을 지금 한 번 실행해 보고 바로 되돌린다.
    수불 확정 · 사용된 재고 · 주문 연결 · 증권 처리 · 재고 부족 등 할 수 없으면 그 사유(ValueError)를 그대로 올린다
    → 승인할 수 없는 요청은 만들지 않는다. (재고 예약 트리거는 커밋 때 검사하므로 되돌리면 영향 없음)"""
    from services.control import executors   # 순환 참조 방지

    shared = _db._shared.get()
    if shared is not None:
        # 이미 한 트랜잭션 안(매출 저장 · 단가 수정 라우트): 저장 중간 지점까지만 되돌린다 (바깥 저장은 그대로)
        failed_before = shared.failed
        with shared.cursor() as cursor:
            cursor.execute("SAVEPOINT approval_trial")
        try:
            executors.run(target, op, companyid, companyname, data, actor)
        finally:
            with shared.cursor() as cursor:
                cursor.execute("ROLLBACK TO SAVEPOINT approval_trial")
                cursor.execute("RELEASE SAVEPOINT approval_trial")
            shared.failed = failed_before
        return
    try:
        with _db.shared_transaction():
            executors.run(target, op, companyid, companyname, data, actor)
            raise _TrialRollback()
    except _TrialRollback:
        return


def _customer_codes(data: dict) -> list[str]:
    """거래처 등록 · 엑셀 일괄 등록 요청의 거래처코드 (비우면 승인 때 자동 번호라 빼고 본다)."""
    items = [data.get("item")] if data.get("item") else list(data.get("items") or [])
    return sorted({str((row or {}).get("customercode") or "").strip().lower() for row in items} - {""})


def _ensure_customer_codes_free(cursor, companyid: str, data: dict):
    """같은 거래처코드의 등록 요청이 이미 대기 중이면 막는다 (승인 때 '이미 등록된 코드'로 실패하지 않게).
    통제가 꺼져 있거나 결재선 본인이 바로 저장할 때도 막는다 — 대기 요청이 승인될 코드를 먼저 차지하지 않게."""
    codes = _customer_codes(data)
    if not codes:
        return
    for code in codes:   # 같은 코드의 요청 · 저장을 한 줄로 세운다
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"customer-code:{companyid}:{code}",))
    cursor.execute(
        """SELECT q.requestno, LOWER(BTRIM(x->>'customercode'))
           FROM approval_request01t q
           CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN q.op = 'bulk_create' THEN COALESCE(q.payload#>'{data,items}', '[]'::jsonb)
                                                       ELSE jsonb_build_array(q.payload#>'{data,item}') END) x
           WHERE q.companyid = %s AND q.target = 'CUSTOMER' AND q.op IN ('create', 'bulk_create')
             AND q.status IN ('PENDING', 'PROCESSING') AND LOWER(BTRIM(x->>'customercode')) = ANY(%s)
           ORDER BY q.requestno""",
        (companyid, codes),
    )
    taken = cursor.fetchone()
    if taken:
        raise ValueError(f"거래처코드 {josa(taken[1].upper(), '은는')} 승인 대기 중인 등록 요청({taken[0]})에 이미 있습니다. "
                         "해당 요청이 처리된 뒤 다시 등록해 주세요.")


def _ensure_not_requested(cursor, companyid: str, item: dict):
    """같은 새 전표(request_key)의 승인요청이 이미 대기 중이면 막는다 (두 번 누름 · 응답이 끊겨 다시 저장).
    반려 · 회수한 뒤에는 같은 키로 다시 요청할 수 있고, 승인된 뒤에는 저장 때의 중복 검사(idempotency.claim)가 막는다."""
    key = str(item.get("request_key") or "").strip()
    if not key:
        return
    cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"approval-key:{companyid}:{key}",))
    cursor.execute(
        """SELECT requestno FROM approval_request01t
           WHERE companyid = %s AND status IN ('PENDING', 'PROCESSING') AND BTRIM(payload#>>'{data,item,request_key}') = %s LIMIT 1""",
        (companyid, key),
    )
    row = cursor.fetchone()
    if row:
        raise idempotency.DuplicateRequestError(f"이미 승인을 요청한 전표입니다 ({row[0]}). 보낸문서함에서 확인해 주세요.")


def _instrument_keys(item: dict) -> dict:
    """수금/지급 입력의 증권 {비교 키: 화면에 보일 이름}. 직접 입력 = 구분 + 어음번호 + 발행회사 (저장 때 중복 검사와 같은 기준), 보유증권 = 원래 수금 줄."""
    kind, keys = str(item.get("transactiontype") or "").strip().upper(), {}
    text = lambda value: str(value or "").strip()   # noqa: E731
    for row in item.get("items") or []:
        if text(row.get("source_receiptno")):
            keys[("SOURCE", text(row["source_receiptno"]), str(int(row.get("source_lineno") or 0)))] = (
                f"보유증권({text(row.get('instrumentno')) or text(row['source_receiptno'])})")
        elif _num(row.get("instrumentamt")) > 0 and text(row.get("instrumentno")):
            keys[(kind, text(row["instrumentno"]).upper(), text(row.get("issuercompany")).upper())] = (
                f"어음번호 {text(row['instrumentno'])} · 발행회사 {text(row.get('issuercompany')) or '(없음)'} 어음")
    return keys


def _ensure_instruments_free(cursor, companyid: str, item: dict):
    """같은 어음번호 · 같은 보유증권이 대기 중인 다른 수금/지급 요청에 있으면 막는다 (둘 다 요청되면 나중 것은 승인할 수 없다).
    통제가 꺼져 있거나 바로 저장할 때도 막는다 — 대기 요청이 쓸 증권을 먼저 차지하지 않게 (거래처코드와 같음)."""
    keys = _instrument_keys(item)
    if not keys:
        return
    for key in sorted(keys):   # 같은 증권의 요청 · 저장을 한 줄로 세운다
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"approval-instrument:{companyid}:" + "\t".join(key),))
    cursor.execute(
        """SELECT requestno, payload#>'{data,item}' FROM approval_request01t
           WHERE companyid = %s AND target = 'RECEIPT_PAYMENT' AND op = 'save' AND status IN ('PENDING', 'PROCESSING') ORDER BY requestno""",
        (companyid,),
    )
    from services.receiptpayment.ReceiptPayment import find_instrument_numbers   # 순환 참조 방지

    for requestno, waiting in cursor.fetchall():
        for key in _instrument_keys(waiting or {}):
            # 이미 저장된 전표에 있는 번호(그 전표의 수정 요청 등)는 기다려도 쓸 수 없다 → 저장 때의 '이미 … 전표에 있습니다' 안내로
            if key in keys and (key[0] == "SOURCE" or not find_instrument_numbers(companyid, [key[1:]], key[0], cursor=cursor)):
                raise ValueError(f"{keys[key]}은 승인 대기 중인 요청({requestno})에 이미 있습니다. 요청이 처리된 뒤 다시 저장해 주세요.")


def ensure_bulk_allowed(user: dict, target: str, action: str, what: str) -> None:
    """승인요청으로 만들 수 없는 일괄 작업(예: 기초잔액 일괄반영)을 통제 대상이면 막는다.
    판단은 intercept 와 같다: 통제가 켜져 있고, 결재선에서 사용중지 · 본인 단계를 빼고도 남는 결재자가 있으면
    이 사용자의 같은 작업은 승인이 필요하므로 일괄로는 할 수 없다. 결재자가 없거나 본인뿐이면 그대로 허용."""
    companyid = user["companyid"]
    with _db.connect() as connection, connection.cursor() as cursor:
        on, _min_amount = _policy(cursor, companyid, target, action)
        if not on:
            return
        if _request_steps(cursor, companyid, target, ["ACTION"], user.get("email")) is None:
            return
    raise ValueError(f"승인통제가 켜져 있어 {josa(what, '을를')} 할 수 없습니다. "
                     "거래처관리에서 거래처별로 수정해 승인을 요청하거나, 결재설정 관리자에게 문의해 주세요.")


def intercept(user: dict, target: str, action: str, op: str, data: dict, summary: str,
              ref_no: str | None = None, dates: list | None = None) -> dict | None:
    """통제가 켜져 있고 금액 기준을 넘으면 승인요청으로 보관하고 응답을 돌려준다. 아니면 None (그대로 저장)."""
    companyid = user["companyid"]
    with _db.connect() as connection, connection.cursor() as cursor:
        # 대기 중인 요청이 걸린 전표 · 거래처는 누구도 다시 고치거나 지울 수 없다 (통제가 꺼져 있어도, 승인자여도)
        if ref_no:
            # 같은 전표 · 거래처에 대한 요청 만들기를 한 줄로 세운다 (동시에 두 요청이 생기지 않게)
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"approval-ref:{companyid}:{target}:{ref_no}",))
            ensure_no_pending(cursor, companyid, target, ref_no)
        # 세금계산서가 발행된 매출은 수정 · 삭제 · 반품 요청도 만들지 않는다 (승인돼도 실행할 수 없으므로).
        #   전표 잠금은 잡지 않는다 — 요청을 만드는 중에 다른 연결이 같은 잠금을 기다리다 시간 초과가 난다.
        #   그 사이 발행이 끼어들어도 승인 실행 때 매출 · 반품 서비스가 다시 막고, 발행 쪽은 대기 요청이 있으면 발행하지 않는다.
        invoiced_no = ref_no if target == "OUTBOUND" and op != "manager" else (   # 담당자만 바꾸는 것은 계산서와 무관
            str(((data or {}).get("item") or {}).get("orgreceiptno") or "").strip() if target == "OUTBOUND_RETURN" and op == "save" else "")
        if invoiced_no:
            tax_invoice_guard.ensure_not_invoiced(cursor, companyid, invoiced_no, "반품 등록" if target == "OUTBOUND_RETURN" else "수정 · 삭제")
        if target == "CUSTOMER" and action == "CREATE":
            _ensure_customer_codes_free(cursor, companyid, data)
        if action == "CREATE" and op == "save":
            _ensure_not_requested(cursor, companyid, data.get("item") or {})
        if target == "RECEIPT_PAYMENT" and op == "save":
            _ensure_instruments_free(cursor, companyid, data.get("item") or {})
        on, min_amount = _policy(cursor, companyid, target, action)
        if ref_no and (on or target == "OUTBOUND"):
            _ensure_exists(cursor, companyid, target, ref_no)   # 없는 전표 · 거래처로는 요청을 만들지 않는다
        credit_on = (((target == "OUTBOUND" and op in ("save", "sales_fields") and action in ("CREATE", "UPDATE"))
                      or (target == "OUTBOUND_RETURN" and op == "delete")   # 매출반품 삭제 = 미수 증가
                      or (target == "RECEIPT_PAYMENT" and op in ("save", "delete")))   # 수금 삭제 · 감액 = 미수 증가 (늘 때만 확인)
                     and _credit_on(cursor, companyid))
        if not on and not credit_on:
            return None
        changes = _compute_changes(cursor, companyid, target, op, action, data, ref_no)
        # 바뀐 게 없으면 승인 없이 저장: 모든 칸을 비교하는 거래처 수정 · 담당자 변경 · 매출 단가 수정만
        # (전표 수정은 비교하지 않는 칸(창고 등)이 있어 그대로 승인)
        if action == "UPDATE" and (target == "CUSTOMER" or op in ("manager", "sales_fields")) and not changes:
            return None
        amount, breakdown = None, None
        if target in AMOUNT_TARGETS:
            item = data.get("item") or {}
            stored = _stored_amounts(cursor, companyid, target, ref_no) if ref_no else (ZERO, ZERO)
            goods, expenses = _payload_amounts(cursor, companyid, target, item) if op == "save" else stored
            if op == "sales_fields":   # 단가 수정: 바뀐 뒤 금액
                goods = sum((supply for _price, supply in _priced_lines(cursor, companyid, ref_no, item)), ZERO)
            amount = goods + expenses   # 매입 · 매출: 물품 + 기타비용 (공급가 기준)
            # 금액 조건은 바꾸기 전 · 후 중 큰 금액으로 본다 (한쪽만 보면 크게 올리거나, 작게 줄인 뒤 지워 승인을 피할 수 있다)
            check_amount = max(amount, sum(stored, ZERO))
            if target == "RECEIPT_PAYMENT":   # 잡손실 · 잡이익도 미수 · 미지급을 바꾸므로 조건 금액에 더한다 (현금 1원 + 잡손실 1억)
                check_amount = max(amount + _rp_adjustment(cursor, companyid, None, item) if op == "save" else ZERO,
                                   sum(stored, ZERO) + _rp_adjustment(cursor, companyid, ref_no, None))
            breakdown = {"goods": str(goods.quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
                         "expenses": str(expenses.quantize(Decimal("1"), rounding=ROUND_HALF_UP))}
        reasons = []
        if on and (target not in AMOUNT_TARGETS or min_amount <= 0 or check_amount >= min_amount):
            reasons.append("AMOUNT" if target in AMOUNT_TARGETS and min_amount > 0 else "ACTION")
        credit = _credit_check(cursor, companyid, op, data, ref_no, target) if credit_on else None
        if credit and credit.pop("is_over"):
            reasons.append("CREDIT")
        if not reasons:
            return None   # 금액 기준 미만 · 여신 한도 안: 바로 저장
        # 결재선: 사용중지 · 요청자 본인 단계는 빼고, 남는 단계가 없으면(결재자 없음 · 본인만 있는 결재선) 바로 저장
        steps = _request_steps(cursor, companyid, target, reasons, user.get("email"))
        if steps is None:
            return None
        # 저장할 수 없는 건(수불 확정 · 사용된 재고 · 재고 부족 · 어음번호 중복 · 없는 거래처/코드 …)은 요청을 만들지 않는다:
        #  승인 때 할 저장을 시험 실행하고 되돌린다 (이 연결이 잡은 잠금은 요청끼리만 쓰는 것이라 시험 실행과 서로 기다리지 않는다)
        _trial_run(target, op, companyid, user.get("companyname") or companyid, data, user.get("email"))
        actor = user.get("email")
        # 월마감: 승인해도 반영될 수 없는 요청은 만들지 않는다
        #  등록 · 수정 = 입력한 일자, 삭제 · 수정 · 담당자 변경 · 단가 수정 = 저장된 전표의 지금 일자도
        close_dates = list(dates or [])
        if ref_no and target in _HEADER_TABLE:
            stored = _stored_header(cursor, companyid, target, ref_no)
            if stored and stored.get("date"):
                close_dates.append(stored["date"])
        if close_dates:
            month_close_module.ensure_open(cursor, companyid, close_dates, ACTION_LABEL[action])
        requestno = _next_requestno(cursor, companyid)
        if target == "OUTBOUND" and op == "save":
            # 12/12: 시험 실행(연결 검사)이 끝난 뒤 이 요청이 커밋될 때까지, 같은 재고로 계획 확정 · 주문 연결이 끼어들지 못하게
            #  매출 저장과 같은 회사 재고 잠금(공유)을 잡고 새로 예약할 재고의 주문 · 계획 연결을 다시 본다.
            #  (시험 실행이 잡은 잠금은 되돌릴 때 풀리므로 여기서 기다려도 서로 멈추지 않는다 · 잠금 순서: 회사 → 재고 행)
            from services.ai.stock_links import ensure_not_linked   # 순환 참조 방지
            cursor.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", (f"stand-stock:{companyid}",))
            reservations = _outbound_reservations(cursor, companyid, data.get("item") or {})
            ensure_not_linked(cursor, companyid, {(r["sourcetype"], r["sourceno"], int(r["sourceline"])) for r in reservations}, set())
        elif target == "INBOUND" and op in ("save", "delete") and action in ("UPDATE", "DELETE") and ref_no:
            reservations = _inbound_reservations(cursor, companyid, ref_no)   # 매입 수정 · 삭제: 그 매입 재고를 잠근다
        elif target in RETURN_TARGETS:
            reservations = _return_reservations(cursor, companyid, target, op, data, ref_no)
        else:
            reservations = []
        party, doc_date = _party_and_date(cursor, companyid, target, op, data, ref_no)
        lines, weight = _lines_and_weight(cursor, companyid, target, op, data, ref_no)
        doc_lines = _stored_lines(cursor, companyid, target, ref_no) if op != "save" and ref_no else None
        if op == "sales_fields":   # 품목도 바뀐 단가 · 공급가로 (위의 금액과 맞게, 바뀌기 전 값은 '변경 내용'에)
            for line, (price, supply) in zip(doc_lines, _priced_lines(cursor, companyid, ref_no, data.get("item") or {})):
                line.update({"unitprice": str(price) if price is not None else None,
                             "supply": str(supply.quantize(Decimal("1"), rounding=ROUND_HALF_UP))})
        payload = {"companyname": user.get("companyname") or companyid, "data": data, "amounts": breakdown,
                   "party": party, "doc_date": doc_date, "lines": lines,
                   "weight": str(weight.quantize(Decimal("0.001"))) if weight is not None else None,
                   "reasons": reasons, "credit": credit, "changes": changes,
                   "doc_lines": doc_lines,
                   "doc_header": _stored_header(cursor, companyid, target, ref_no) if op != "save" and ref_no else None,
                   "doc_fingerprint": _doc_fingerprint(cursor, companyid, target, ref_no)}
        cursor.execute(
            """INSERT INTO approval_request01t (companyid, companyname, requestno, target, action, op, ref_no, summary, amount, payload, reservations,
                                               current_step, steps, created_by)
               VALUES (%s, (SELECT companyname FROM company01t WHERE companyid = %s), %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, 1, %s::jsonb, %s)""",
            (companyid, companyid, requestno, target, action, op, ref_no or None, (summary or "")[:500],
             amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP) if amount is not None else None,
             json.dumps(payload, ensure_ascii=False, default=str), json.dumps(reservations), json.dumps(steps), actor),
        )
    over_credit = "CREDIT" in reasons
    kind = TARGET_LABEL[target]
    if target == "RECEIPT_PAYMENT":
        kind = RP_TYPE_LABEL.get(str((data.get("item") or {}).get("transactiontype") or ((payload.get("doc_header") or {}).get("transactiontype")) or ""), kind)
    return {
        "success": True, "pending_approval": True, "requestno": requestno, "label": f"{kind} {ACTION_LABEL[action]}",
        "reason": "CREDIT" if over_credit else "AMOUNT",
        "reason_text": (f"여신한도를 {_won_text(credit['over'])} 초과했습니다." if over_credit else ""),
        "message": f"{TARGET_LABEL[target]} {ACTION_LABEL[action]} 승인을 요청했습니다 ({requestno}). 승인되면 자동으로 반영됩니다.",
    }


# ── 승인 · 반려 · 취소 ───────────────────────────────────────────
class _NotApprovable(ValueError):
    """승인할 수 없는 상태 (이미 처리됨 등) — 실패 사유로 남기지 않는다."""


def _lock_request(cursor, companyid: str, requestno: str):
    cursor.execute(
        """SELECT target, action, op, payload, status, created_by, current_step, steps FROM approval_request01t
           WHERE companyid = %s AND requestno = %s FOR UPDATE""",
        (companyid, requestno),
    )
    row = cursor.fetchone()
    if not row:
        raise LookupError("승인요청을 찾을 수 없습니다.")
    return row


def _require_turn(steps: list[dict], current_step, email: str | None, what: str) -> dict:
    step = _current(steps, current_step)
    if not step or step.get("approver") != email:
        raise PermissionError(f"현재 결재 차례가 아닙니다. 현재 단계의 결재자만 {what}할 수 있습니다.")
    return step


def approve(user: dict, requestno: str, comment: str = "") -> dict:
    """지금 단계 결재자의 승인. 중간 단계면 다음 단계로 넘기고, 마지막 단계면
    요청 잠금 → 보관한 입력으로 실제 저장 → 승인 처리를 한 트랜잭션으로. 하나라도 실패하면 전부 취소되고 요청은 대기로 남는다."""
    from services.control import executors  # 저장 모듈들을 늦게 불러 순환 참조를 피한다

    if not can_approve(user):   # 권한을 회수한 결재자는 승인할 수 없다 (전자결재와 같음)
        raise PermissionError("결재대기함 권한이 없습니다.")
    companyid, email = user["companyid"], user.get("email")
    comment = (comment or "").strip()[:500] or None
    try:
        # 이 트랜잭션 안의 모든 저장이 같은 연결을 쓰고, 예약 검사에서 이 요청 자신의 예약은 빼고 본다
        with _db.shared_transaction({"mosco.approval_request": requestno}) as connection, connection.cursor() as cursor:
            target, action, op, payload, status, requester, current_step, steps = _lock_request(cursor, companyid, requestno)
            if status != "PENDING":
                raise _NotApprovable(f"이미 {STATUS_LABEL.get(status, status)} 처리된 요청입니다.")
            steps = _steps_of(steps)
            step = _require_turn(steps, current_step, email, "승인")
            step.update({"status": "APPROVED", "acted_at": _now_text(), "acted_by": email, "comment": comment})
            later = [s for s in steps if s.get("status") == "WAIT" and int(s["step"]) > int(current_step)]
            payload = payload if isinstance(payload, dict) else json.loads(payload)
            # 요청 뒤에 다른 곳에서 전표 · 거래처가 바뀌었으면 승인하지 않는다 (요청 때 내용으로 덮어쓰지 않게)
            saved_print = payload.get("doc_fingerprint")
            if saved_print:
                ref = (payload.get("data") or {}).get("receiptno") or ((payload.get("data") or {}).get("item") or {}).get("receiptno")                     or ((payload.get("data") or {}).get("item") or {}).get("customercode")
                cursor.execute("SELECT ref_no FROM approval_request01t WHERE companyid = %s AND requestno = %s", (companyid, requestno))
                ref = cursor.fetchone()[0] or ref
                if _doc_fingerprint(cursor, companyid, target, ref) != saved_print:
                    raise ValueError("요청 이후 원본 자료가 변경되어 승인할 수 없습니다. 반려한 뒤 다시 요청하도록 안내해 주세요.")
            if later:
                # 중간 단계: 다음 단계로 넘긴다 (저장은 마지막 단계 승인 때)
                next_step = min(int(s["step"]) for s in later)
                cursor.execute(
                    """UPDATE approval_request01t SET steps = %s::jsonb, current_step = %s, last_error = NULL,
                              updatedat = CURRENT_TIMESTAMP, updated_by = %s
                       WHERE companyid = %s AND requestno = %s""",
                    (json.dumps(steps), next_step, email, companyid, requestno),
                )
                return {"success": True, "requestno": requestno, "status": "PENDING", "next_step": next_step,
                        "next_approver": _current(steps, next_step)["approver"], "result_no": None, "self_approved": False}
            # 여신 잠금: 미수가 늘어나는 승인(매출 저장 · 단가 수정, 매출반품 삭제, 수금/지급 저장 · 삭제)은 같은 거래처의 여신 확인과 한 줄로 선다.
            # (확인이 잔액과 대기 합계를 읽는 사이에 이 승인이 커밋되면 같은 금액이 양쪽에서 빠져 한도를 넘을 수 있었다)
            if (target == "OUTBOUND" and op in ("save", "sales_fields")) or (target == "OUTBOUND_RETURN" and op == "delete"):
                cursor.execute("SELECT ref_no FROM approval_request01t WHERE companyid = %s AND requestno = %s", (companyid, requestno))
                ref_row = cursor.fetchone()
                credit_code = _credit_customer(cursor, companyid, op, payload.get("data") or {}, ref_row[0] if ref_row else None)
                if credit_code:
                    _lock_credit(cursor, companyid, credit_code)
            elif target == "RECEIPT_PAYMENT" and op in ("save", "delete"):   # 수금 삭제 · 감액도 미수가 늘어난다
                cursor.execute("SELECT ref_no FROM approval_request01t WHERE companyid = %s AND requestno = %s", (companyid, requestno))
                ref_row = cursor.fetchone()
                for credit_code in _rp_credit_codes(cursor, companyid, op, payload.get("data") or {}, ref_row[0] if ref_row else None):
                    _lock_credit(cursor, companyid, credit_code)
            result_no = executors.run(target, op, companyid, payload.get("companyname") or companyid, payload.get("data") or {}, requester)
            cursor.execute(
                """UPDATE approval_request01t
                   SET status = 'APPROVED', decided_by = %s, decided_at = CURRENT_TIMESTAMP, result_no = %s, reservations = '[]'::jsonb,
                       steps = %s::jsonb, current_step = NULL,
                       last_error = NULL, updatedat = CURRENT_TIMESTAMP, updated_by = %s
                   WHERE companyid = %s AND requestno = %s""",
                (email, result_no[:100] or None, json.dumps(steps), email, companyid, requestno),
            )
    except (PermissionError, LookupError, _NotApprovable):
        raise
    except Exception as error:
        message = str(error) if isinstance(error, ValueError) and str(error) else "저장 중 오류가 발생해 승인하지 못했습니다."
        # 실패 사유만 남긴다 (요청은 그대로 대기)
        with _db.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """UPDATE approval_request01t SET last_error = %s, updatedat = CURRENT_TIMESTAMP, updated_by = %s
                   WHERE companyid = %s AND requestno = %s AND status = 'PENDING'""",
                (message[:500], email, companyid, requestno),
            )
        raise ValueError(message) from error
    return {"success": True, "requestno": requestno, "status": "APPROVED", "result_no": result_no, "self_approved": requester == email}


def _finish_rejected(cursor, companyid: str, requestno: str, steps: list[dict], decider: str, reason: str):
    cursor.execute(
        """UPDATE approval_request01t
           SET status = 'REJECTED', decided_by = %s, decided_at = CURRENT_TIMESTAMP, reject_reason = %s, reservations = '[]'::jsonb,
               steps = %s::jsonb, current_step = NULL, updatedat = CURRENT_TIMESTAMP, updated_by = %s
           WHERE companyid = %s AND requestno = %s""",
        (decider, reason[:500], json.dumps(steps), decider, companyid, requestno),
    )


def reject(user: dict, requestno: str, reason: str) -> dict:
    """지금 단계 결재자의 반려 (사유 필수). 어느 단계든 반려하면 끝."""
    if not can_approve(user):
        raise PermissionError("결재대기함 권한이 없습니다.")
    companyid, email = user["companyid"], user.get("email")
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("반려 사유를 입력해 주세요.")
    with _db.connect() as connection, connection.cursor() as cursor:
        *_, status, _requester, current_step, steps = _lock_request(cursor, companyid, requestno)
        if status != "PENDING":
            raise ValueError("진행 중인 요청만 반려할 수 있습니다.")
        steps = _steps_of(steps)
        step = _require_turn(steps, current_step, email, "반려")
        step.update({"status": "REJECTED", "acted_at": _now_text(), "acted_by": email, "comment": reason[:500]})
        _finish_rejected(cursor, companyid, requestno, steps, email, reason)
    return {"success": True, "requestno": requestno}


def cancel(user: dict, requestno: str) -> dict:
    """요청 취소: 본인 요청, 대기 중, 아직 아무도 결재하지 않았을 때만 (전자결재 회수와 같음)."""
    companyid, email = user["companyid"], user.get("email")
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT status, created_by, steps FROM approval_request01t WHERE companyid = %s AND requestno = %s FOR UPDATE",
                       (companyid, requestno))
        row = cursor.fetchone()
        if not row or row[0] != "PENDING" or row[1] != email:
            raise ValueError("본인이 요청한 진행 중인 건만 회수할 수 있습니다.")
        if any(s.get("status") != "WAIT" for s in _steps_of(row[2])):
            raise ValueError("이미 결재가 진행된 요청은 회수할 수 없습니다. 결재자에게 반려를 요청해 주세요.")
        cursor.execute(
            """UPDATE approval_request01t
               SET status = 'CANCELED', decided_by = %s, decided_at = CURRENT_TIMESTAMP, reservations = '[]'::jsonb, current_step = NULL,
                   updatedat = CURRENT_TIMESTAMP, updated_by = %s
               WHERE companyid = %s AND requestno = %s""",
            (email, email, companyid, requestno),
        )
    return {"success": True, "requestno": requestno}


# ── 관리자: 진행 중인 요청의 결재자 변경 · 관리자 반려 (결재자가 퇴사 · 장기 부재일 때 막히지 않게) ──
def change_step_approver(user: dict, requestno: str, step_no: int, approver: str) -> dict:
    """아직 결재하지 않은 단계(지금 단계 포함)의 결재자를 바꾼다. 통제관리 권한자만."""
    _require_manager(user, "결재자 변경")
    companyid, email = user["companyid"], user.get("email")
    approver = str(approver or "").strip()
    with _db.connect() as connection, connection.cursor() as cursor:
        *_, status, requester, current_step, steps = _lock_request(cursor, companyid, requestno)
        if requester == email:   # 본인 요청의 결재자를 스스로 고르면 승인 통제가 의미 없어진다
            raise PermissionError("본인이 요청한 건의 결재자는 변경할 수 없습니다. 다른 승인 통제 권한자에게 요청해 주세요.")
        if status != "PENDING":
            raise ValueError("진행 중인 요청만 결재자를 변경할 수 있습니다.")
        steps = _steps_of(steps)
        step = next((s for s in steps if int(s["step"]) == int(step_no)), None)
        if not step or step.get("status") != "WAIT" or int(step_no) < int(current_step or 0):
            raise ValueError("아직 결재하지 않은 단계만 결재자를 변경할 수 있습니다.")
        problem = _approver_status(cursor, companyid, [approver]).get(approver, "사용중지")
        if problem == "사용중지":
            raise ValueError("사용 중인 같은 회사 직원만 결재자로 지정할 수 있습니다.")
        if problem:
            raise ValueError("결재대기함 권한이 있는 직원만 결재자로 지정할 수 있습니다.")
        if approver == requester:
            raise ValueError("요청자 본인은 결재자로 지정할 수 없습니다.")
        if approver == email:   # 결재선을 건너뛰고 본인이 직접 승인하는 길을 막는다
            raise ValueError("본인을 결재자로 지정할 수 없습니다. 다른 직원을 선택해 주세요.")
        if any(s is not step and s.get("approver") == approver and s.get("status") == "WAIT" for s in steps):
            raise ValueError("선택한 직원은 이미 이 요청의 다른 단계 결재자입니다.")
        # 이미 앞 단계를 승인한 사람을 다음 단계에 다시 넣으면 한 사람이 두 번 승인하게 된다 (2026-12-05 C7)
        if any(s.get("status") == "APPROVED" and approver in (s.get("approver"), s.get("acted_by")) for s in steps):
            raise ValueError("이미 이 요청을 승인한 직원은 다른 단계 결재자로 지정할 수 없습니다.")
        if step.get("approver") == approver:
            return {"success": True, "requestno": requestno}
        step.update({"approver": approver, "changed_by": email, "changed_at": _now_text()})
        cursor.execute(
            """UPDATE approval_request01t SET steps = %s::jsonb, updatedat = CURRENT_TIMESTAMP, updated_by = %s
               WHERE companyid = %s AND requestno = %s""",
            (json.dumps(steps), email, companyid, requestno),
        )
    return {"success": True, "requestno": requestno}


def force_reject(user: dict, requestno: str, reason: str) -> dict:
    """관리자 반려: 통제관리 권한자가 진행 중인 요청을 끝낸다 (사유 필수). 지금 단계에 '관리자 반려'로 남는다."""
    _require_manager(user, "관리자 반려")
    companyid, email = user["companyid"], user.get("email")
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("반려 사유를 입력해 주세요.")
    with _db.connect() as connection, connection.cursor() as cursor:
        *_, status, requester, current_step, steps = _lock_request(cursor, companyid, requestno)
        if requester == email:   # 본인 요청은 회수(아무도 결재 전) 또는 결재자 반려로 — 관리자 반려로 결재 진행 중인 건을 끝내지 못하게
            raise PermissionError("본인이 요청한 건은 관리자 권한으로 반려할 수 없습니다. 회수하거나 다른 승인 통제 권한자에게 요청해 주세요.")
        if status != "PENDING":
            raise ValueError("진행 중인 요청만 반려할 수 있습니다.")
        cursor.execute("SELECT COALESCE(username, email) FROM user01t WHERE companyid = %s AND email = %s", (companyid, email))
        row = cursor.fetchone()
        note = f"[관리자 반려 · {(row and row[0]) or email}] {reason}"[:500]   # 전자결재 관리자 반려와 같은 모양
        steps = _steps_of(steps)
        step = _current(steps, current_step)
        if step:
            step.update({"status": "REJECTED", "acted_at": _now_text(), "acted_by": email, "comment": note})
        _finish_rejected(cursor, companyid, requestno, steps, email, note)
    return {"success": True, "requestno": requestno}


def admin_pending(user: dict, q: str = "", target: str = "", date_from=None, date_to=None, page: int = 1, page_size: int = 30) -> dict:
    """결재설정 › 진행 문서 › [통제 승인]: 대기 중인 요청 (결재가 멈춘 요청이 위로). 통제관리 권한자만.
    전자결재 진행 문서(EApproval.admin_pending)와 같은 모양으로 돌려준다 → 화면이 같은 표 · 결재자 변경 · 관리자 반려 창을 쓴다.
      blocked = 지금 단계 결재자가 사용중지 · 대기결재함 권한 없음(결재가 진행되지 않음), warn = 뒤 단계 결재자가 그렇다(그 단계에서 멈출 예정)."""
    _require_manager(user, "진행 중인 통제 요청 조회")
    companyid = user["companyid"]
    where, params = ["q.companyid = %s", "q.status = 'PENDING'"], [companyid]
    if target:
        where.append("q.target = %s")
        params.append(target.upper())
    if date_from:
        where.append("q.createdat >= (%s::date)::timestamp AT TIME ZONE 'Asia/Seoul'")
        params.append(date_from)
    if date_to:
        where.append("q.createdat < (%s::date + 1)::timestamp AT TIME ZONE 'Asia/Seoul'")
        params.append(date_to)
    if q.strip():
        pattern = f"%{q.strip()}%"
        where.append(f"(q.requestno ILIKE %s OR q.summary ILIKE %s OR ru.username ILIKE %s OR q.created_by ILIKE %s OR {_PARTY_SQL} ILIKE %s)")
        params.extend([pattern] * 5)
    key_from = "approval_request01t q" + (_USER_JOINS if q.strip() else "")
    blocked_sql = """NOT EXISTS (SELECT 1 FROM jsonb_array_elements(q.steps) st
                                  JOIN user01t u ON u.companyid = q.companyid AND u.email = st->>'approver' AND UPPER(COALESCE(u.useyn, 'N')) = 'Y'
                                 WHERE (st->>'step')::int = q.current_step AND """ + _INBOX_SQL + ")"
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""WITH keys AS (SELECT q.requestno, q.createdat, {blocked_sql} AS blocked FROM {key_from} WHERE {' AND '.join(where)})
                SELECT requestno, COUNT(*) OVER () AS total, COUNT(*) FILTER (WHERE blocked) OVER () AS blocked_total
                  FROM keys ORDER BY blocked DESC, createdat DESC, requestno DESC LIMIT %s OFFSET %s""",
            (*params, page_size, (page - 1) * page_size),
        )
        keys = cursor.fetchall()
        numbers = [k[0] for k in keys]
        total = keys[0][1] if keys else 0
        blocked_total = keys[0][2] if keys else 0
        items = []
        if numbers:
            cursor.execute(f"SELECT {_REQUEST_COLUMNS} FROM {_REQUEST_FROM} WHERE q.companyid = %s AND q.requestno = ANY(%s)", (companyid, numbers))
            by_no = {row["requestno"]: row for row in _rows(cursor)}
            items = _attach_steps(cursor, companyid, [_decorate(by_no[n], user.get("email")) for n in numbers if n in by_no], user.get("email"))
        cursor.execute(f"""SELECT u.email, u.username, u.team, u.position FROM user01t u
                           WHERE u.companyid = %s AND UPPER(COALESCE(u.useyn, 'N')) = 'Y' AND {_INBOX_SQL} ORDER BY u.username, u.email""", (companyid,))
        approvers = [{"email": e, "name": n or e, "team": t or "", "position": p or ""} for e, n, t, p in cursor.fetchall()]
    docs = []
    for item in items:
        current = next((s for s in item["steps"] if s.get("is_current")), None)
        amount = f" · {int(item['amount']):,}원" if item.get("amount") is not None else ""
        docs.append({
            "docno": item["requestno"], "formcode": item["target"], "formname": f"{item['target_label']} {item['action_label']}",
            "title": f"{item.get('party') or item.get('summary') or ''}{amount}", "writer": item.get("requester_email"),
            "writer_name": item.get("requested_name"), "current_step": item.get("current_step"), "submitted_at": item.get("requested_at"),
            "steps": [{"step": s["step"], "approver": s.get("approver"), "status": s.get("status"), "acted_at": s.get("acted_at"),
                       "name": s.get("name"), "team": s.get("team"), "position": s.get("position"),
                       "problem": ("사용 중지 계정" if s.get("problem") == "사용중지" else s.get("problem")) or ""} for s in item["steps"]],
            "current_name": current["name"] if current else "",
            "blocked": bool(current and current.get("problem")), "warn": bool(item.get("stalled") or item.get("warn")),
        })
    return {"docs": docs, "total": total, "blocked_total": blocked_total, "page": page, "page_size": page_size, "approvers": approvers}


# ── 조회 ─────────────────────────────────────────────────────────
def summary(user: dict) -> dict:
    """헤더 알림 · 화면 탭: 통제 사용 중인지(켜진 대상이 있거나 요청이 있음), 관리 권한, 대기 건수."""
    companyid, email = user["companyid"], user.get("email")
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT EXISTS (SELECT 1 FROM control_policy01t WHERE companyid = %s AND 'Y' IN (on_create, on_update, on_delete)),
                      (SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s AND status = 'PENDING'),
                      (SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s AND status = 'PENDING' AND created_by = %s),
                      (SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s AND created_by = %s AND status = 'REJECTED'
                          AND decided_by IS DISTINCT FROM created_by
                          AND COALESCE(decided_at, createdat) >= CURRENT_TIMESTAMP - INTERVAL '14 days'),
                      EXISTS (SELECT 1 FROM approval_request01t WHERE companyid = %s AND created_by = %s)""",
            (companyid, companyid, companyid, email, companyid, email, companyid, email),
        )
        active, pending_all, my_pending, my_rejected, my_total = cursor.fetchone()
        approver = _is_approver(cursor, companyid, email)
        manager = can_manage(user)
        cursor.execute(f"SELECT COUNT(*) FROM approval_request01t q WHERE q.companyid = %s AND {_MY_TURN_SQL}", (companyid, email))
        my_turn = cursor.fetchone()[0]
        # 알림 창 목록 (최근 순 8건): 내 차례인 요청 + 내 요청의 결과 — 반려(최근 2주, 다시 요청할 일) · 최종 승인(최근 7일, 알림만)
        #  진행 중인 내 요청 · 내가 회수한 요청은 알리지 않는다 (보낸문서함에서 본다)
        #  (승인 통제 권한자의 회사 전체 대기 건은 알림이 아니라 결재설정 › 진행 문서 › [통제 승인] — pending_all)
        rows = []
        if approver:
            cursor.execute(f"""SELECT {_REQUEST_COLUMNS} FROM {_REQUEST_FROM}
                               WHERE q.companyid = %s AND {_MY_TURN_SQL} ORDER BY q.createdat DESC LIMIT 8""", (companyid, email))
            rows += _rows(cursor)
        if my_total:
            cursor.execute(f"""SELECT {_REQUEST_COLUMNS} FROM {_REQUEST_FROM}
                               WHERE q.companyid = %s AND q.created_by = %s
                                 AND q.decided_by IS DISTINCT FROM q.created_by   -- 본인이 처리한 결과는 알리지 않는다
                                 AND ((q.status = 'REJECTED' AND q.decided_at >= CURRENT_TIMESTAMP - INTERVAL '14 days')
                                   OR (q.status = 'APPROVED' AND q.decided_at >= CURRENT_TIMESTAMP - INTERVAL '7 days'))
                               ORDER BY q.decided_at DESC LIMIT 8""", (companyid, email))
            seen = {r["requestno"] for r in rows}
            rows += [r for r in _rows(cursor) if r["requestno"] not in seen]
        rows.sort(key=lambda r: r.get("decided_at") or r.get("requested_at") or datetime.min.replace(tzinfo=KST), reverse=True)
        items = _attach_steps(cursor, companyid, [_decorate(row, email) for row in rows[:8]], email)
        my_total = int(bool(my_total))
    return {
        "active": bool(active) or my_total > 0 or approver, "can_manage": manager, "is_approver": approver,
        # pending: 알림 숫자 = 내 차례 건수 (결재함에 보이는 것과 같게). pending_all: 통제관리 권한자에게 회사 전체 대기 건수
        "pending": my_turn, "my_turn": my_turn, "pending_all": pending_all if manager else 0,
        "my_pending": my_pending, "my_rejected": my_rejected,
        "items": items,
    }


# 이름은 user01t 를 한 번씩만 붙여 읽는다 (행마다 하위 조회를 돌리지 않게)
_PARTY_SQL = """COALESCE(NULLIF(q.payload->>'party', ''), NULLIF(q.payload#>>'{data,item,customname}', ''),
    NULLIF(q.payload#>>'{data,item,customername}', ''), NULLIF(q.payload#>>'{data,items,0,customername}', ''),
    (SELECT c.customername FROM customer01t c WHERE c.companyid = q.companyid AND c.customercode = q.payload#>>'{data,item,customcode}'),
    (SELECT h.customname FROM outbound01t h WHERE q.target = 'OUTBOUND' AND h.companyid = q.companyid AND h.receiptno = q.ref_no),
    (SELECT h.customname FROM inbound01t h WHERE q.target = 'INBOUND' AND h.companyid = q.companyid AND h.receiptno = q.ref_no),
    (SELECT h.customname FROM inboundreturn01t h WHERE q.target = 'INBOUND_RETURN' AND h.companyid = q.companyid AND h.receiptno = q.ref_no),
    (SELECT h.customname FROM outboundreturn01t h WHERE q.target = 'OUTBOUND_RETURN' AND h.companyid = q.companyid AND h.receiptno = q.ref_no),
    (SELECT h.customname FROM receiptpayment01t h WHERE q.target = 'RECEIPT_PAYMENT' AND h.companyid = q.companyid AND h.receiptno = q.ref_no),
    (SELECT c.customername FROM customer01t c WHERE q.target = 'CUSTOMER' AND c.companyid = q.companyid AND c.customercode = q.ref_no),
    '')"""
_ITEMS = "q.payload#>'{data,item,items}'"
_REQUEST_COLUMNS = """q.requestno, q.target, q.action, q.op, q.ref_no, q.summary, q.amount, q.status, q.reject_reason, q.last_error,
    q.current_step, q.steps,
    """ + _PARTY_SQL + """ AS party,
    COALESCE(NULLIF(q.payload->>'doc_date', ''), LEFT(COALESCE(q.payload#>>'{data,item,receptdate}', q.payload#>>'{data,item,receiptdate}'), 10), '') AS doc_date,
    q.payload->'amounts' AS amounts, q.payload->'credit' AS credit, q.payload->'reasons' AS reasons, q.payload->'changes' AS changes,
    q.payload#>>'{data,item,customercode}' AS item_code,
    CASE WHEN q.target = 'RECEIPT_PAYMENT' THEN COALESCE(NULLIF(q.payload#>>'{data,item,transactiontype}', ''), NULLIF(q.payload#>>'{doc_header,transactiontype}', ''),
         (SELECT h.transactiontype FROM receiptpayment01t h WHERE h.companyid = q.companyid AND h.receiptno = q.ref_no)) END AS rp_type,
    COALESCE(NULLIF(q.payload->>'lines', '')::integer,
             CASE WHEN jsonb_typeof(""" + _ITEMS + """) = 'array' THEN jsonb_array_length(""" + _ITEMS + """)
                  WHEN jsonb_typeof(q.payload#>'{data,items}') = 'array' THEN jsonb_array_length(q.payload#>'{data,items}')
                  WHEN q.target = 'CUSTOMER' THEN 1 END) AS lines,
    COALESCE(NULLIF(q.payload->>'weight', '')::numeric,
             CASE WHEN q.target IN ('INBOUND', 'OUTBOUND') AND jsonb_typeof(""" + _ITEMS + """) = 'array'
                  THEN (SELECT SUM(NULLIF(x->>'weight', '')::numeric) FROM jsonb_array_elements(""" + _ITEMS + """) x) END) AS weight,
    q.result_no, q.createdat AS requested_at, q.created_by AS requested_email, COALESCE(ru.username, q.created_by) AS requested_name,
    q.decided_at, q.decided_by AS decided_email, COALESCE(du.username, q.decided_by) AS decided_name"""
# 내 차례: 대기 중이고 지금 단계 결재자가 나 (q = approval_request01t, 자리표시자 하나 = 내 이메일)
_MY_TURN_SQL = ("q.status = 'PENDING' AND q.steps @> jsonb_build_array(jsonb_build_object('step', q.current_step, "
                "'approver', %s::text, 'status', 'WAIT'))")
_USER_JOINS = """
    LEFT JOIN user01t ru ON ru.companyid = q.companyid AND ru.email = q.created_by
    LEFT JOIN user01t du ON du.companyid = q.companyid AND du.email = q.decided_by"""
_REQUEST_FROM = "approval_request01t q" + _USER_JOINS


def _note(row: dict) -> str:
    """목록 '내용' 칸: 무엇을 바꾸는지 짧게 (수정 · 삭제 대상 번호, 바꾼 칸, 새 거래처 코드 …)."""
    op, action, ref = row.get("op"), row.get("action"), row.get("ref_no") or ""
    changes = row.get("changes") or []
    if action == "UPDATE" and changes:
        labels = [c.get("label") for c in changes]
        text = " · ".join(labels[:2]) + (f" 외 {len(labels) - 2}" if len(labels) > 2 else "") + " 변경"
        return text + (" · 여신 초과" if "CREDIT" in (row.get("reasons") or []) else "")
    reasons = row.get("reasons") or []
    tail = " · 여신 초과" if "CREDIT" in reasons else ""
    if row.get("target") == "CUSTOMER":
        if op == "bulk_create":
            return "엑셀 일괄 등록" + tail
        if action == "UPDATE":
            return f"{ref} 수정"
        return (row.get("item_code") or "코드 자동") + tail
    if op == "delete":
        return f"{ref} 삭제"
    if op in ("manager", "sales_fields"):
        text = str(row.get("summary") or "")
        return (text[len(ref):].strip() if ref and text.startswith(ref) else text) + tail
    if action == "UPDATE":
        return f"{ref} 수정{tail}"
    return "신규" + tail


RP_TYPE_LABEL = {"RECEIPT": "수금", "PAYMENT": "지급"}


def _decorate(row: dict, email: str) -> dict:
    row["target_label"] = RP_TYPE_LABEL.get(row.pop("rp_type", None) or "", TARGET_LABEL.get(row["target"], row["target"]))
    row["action_label"] = OP_LABEL.get(row.get("op")) or ACTION_LABEL.get(row["action"], row["action"])
    row["status_label"] = STATUS_LABEL.get(row["status"], row["status"])
    requester = row.pop("requested_email", None)
    row["requester_email"] = requester
    decider = row.pop("decided_email", None)
    row["mine"] = requester == email
    row["note"] = _note(row)
    row.pop("item_code", None)
    row["self_approved"] = row["status"] == "APPROVED" and bool(decider) and decider == requester
    return row


def list_requests(user: dict, scope: str = "inbox", status: str = "", target: str = "", q: str = "",
                  page: int = 1, page_size: int = 30, date_from=None, date_to=None) -> dict:
    companyid, email = user["companyid"], user.get("email")
    where, params = ["q.companyid = %s"], [companyid]
    if scope == "mine":
        where.append("q.created_by = %s")
        params.append(email)
    else:
        # 결재함: 내가 결재선에 있는 요청만 (지난 처리 기록 포함) — 승인 통제 권한자도 같다
        #  (회사 전체 관리는 admin_pending = 결재설정 › 진행 문서 › [통제 승인])
        if not can_manage(user):
            with _db.connect() as connection, connection.cursor() as cursor:
                if not _is_approver(cursor, companyid, email):
                    raise PermissionError("결재함의 통제 요청은 결재선에 지정된 직원만 볼 수 있습니다.")
        where.append("q.steps @> %s::jsonb")
        params.append(json.dumps([{"approver": email}]))
    if status:
        where.append("q.status = %s")
        params.append(status.upper())
    if target:
        where.append("q.target = %s")
        params.append(target.upper())
    # 기간: 요청일 (한국시간)
    if date_from:
        where.append("q.createdat >= (%s::date)::timestamp AT TIME ZONE 'Asia/Seoul'")
        params.append(date_from)
    if date_to:
        where.append("q.createdat < (%s::date + 1)::timestamp AT TIME ZONE 'Asia/Seoul'")
        params.append(date_to)
    if q.strip():
        pattern = f"%{q.strip()}%"
        where.append(f"(q.requestno ILIKE %s OR q.summary ILIKE %s OR q.ref_no ILIKE %s OR q.result_no ILIKE %s OR ru.username ILIKE %s OR {_PARTY_SQL} ILIKE %s)")
        params.extend([pattern] * 6)
    where_sql = " AND ".join(where)
    key_from = "approval_request01t q" + (_USER_JOINS if q.strip() else "")
    with _db.connect() as connection, connection.cursor() as cursor:
        # 1) 키만으로 조건 · 정렬 · 페이지 + 전체 건수  2) 고른 30건만 거래처명 · 이름 · 건수 등을 붙인다
        # 정렬: 내 차례 → 대기 → 최근 요청 순
        cursor.execute(
            f"""WITH page AS (
                    SELECT q.requestno, ({_MY_TURN_SQL}) AS my_turn_first, (q.status = 'PENDING') AS pending_first,
                           q.createdat AS sort_at, COUNT(*) OVER () AS total_count
                      FROM {key_from} WHERE {where_sql}
                     ORDER BY 2 DESC, 3 DESC, q.createdat DESC, q.requestno DESC LIMIT %s OFFSET %s)
                SELECT {_REQUEST_COLUMNS}, page.total_count
                  FROM page JOIN approval_request01t q ON q.companyid = %s AND q.requestno = page.requestno{_USER_JOINS}
                 ORDER BY page.my_turn_first DESC, page.pending_first DESC, page.sort_at DESC, page.requestno DESC""",
            (email, *params, page_size, (page - 1) * page_size, companyid),
        )
        rows = _rows(cursor)
        total = rows[0]["total_count"] if rows else 0
        if not rows and page > 1:
            cursor.execute(f"SELECT COUNT(*) FROM {key_from} WHERE {where_sql}", params)
            total = cursor.fetchone()[0]
        items = _attach_steps(cursor, companyid, [_decorate({k: v for k, v in row.items() if k != "total_count"}, email) for row in rows], email)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def get_request(user: dict, requestno: str) -> dict:
    companyid, email = user["companyid"], user.get("email")
    with _db.connect() as connection, connection.cursor() as cursor:
        manager = can_manage(user)
        cursor.execute(f"SELECT {_REQUEST_COLUMNS}, q.payload, q.reservations FROM {_REQUEST_FROM} WHERE q.companyid = %s AND q.requestno = %s",
                       (companyid, requestno))
        rows = _rows(cursor)
        if not rows:
            raise LookupError("승인요청을 찾을 수 없습니다.")
        item = _attach_steps(cursor, companyid, [_decorate(rows[0], email)], email)[0]
        in_line = any(s.get("approver") == email or s.get("acted_by") == email for s in item["steps"])
        # 보기: 요청자 · 이 요청의 결재선 결재자 · 통제관리 권한자
        if not (item["mine"] or in_line or manager):
            raise PermissionError("이 요청을 볼 권한이 없습니다.")
        payload = item.pop("payload")
        payload = payload if isinstance(payload, dict) else json.loads(payload)
        item["data"] = payload.get("data") or {}
        item["doc_lines"] = payload.get("doc_lines")
        item["doc_header"] = payload.get("doc_header")
        reservations = item.pop("reservations")
        reservations = reservations if isinstance(reservations, list) else json.loads(reservations or "[]")
        if reservations:
            cursor.execute(
                """SELECT r.sourcetype, r.sourceno, r.sourceline, r.qty, r.weight, s.itemname, s.thickness, s.width, s.length
                   FROM jsonb_to_recordset(%s::jsonb) AS r(sourcetype varchar, sourceno varchar, sourceline integer, qty numeric, weight numeric)
                   LEFT JOIN currentstock01t s ON s.companyid = %s AND s.sourcetype = r.sourcetype
                    AND s.sourceno = r.sourceno AND s.sourceline = r.sourceline
                   ORDER BY r.sourceno, r.sourceline""",
                (json.dumps(reservations), companyid),
            )
            item["reservations"] = _rows(cursor)
        else:
            item["reservations"] = []
        item["lines"] = _detail_lines(cursor, companyid, item)
        if item.get("target") == "CUSTOMER":   # 거래처 상세: 은행은 이름으로
            cursor.execute("SELECT code, code_name FROM codemaster01t WHERE companyid = %s AND groupcode = 'BANK'", (companyid,))
            item["bank_names"] = {code: name for code, name in cursor.fetchall()}
        if item.get("op") != "save" and not item.get("doc_header"):   # 예전 요청: 지금 전표에서
            item["doc_header"] = _stored_header(cursor, companyid, item["target"], item.get("ref_no") or "")
        item.pop("doc_lines", None)
    pending = item["status"] == "PENDING"
    item["can_approve"] = pending and item["my_turn"]
    item["can_reject"] = pending and item["my_turn"]
    item["can_cancel"] = pending and item["mine"] and all(s.get("status") == "WAIT" for s in item["steps"])
    return item


def _attach_steps(cursor, companyid: str, items: list[dict], email: str | None) -> list[dict]:
    """결재 진행: 단계별 결재자 이름 · 결과, 지금 결재자, 내 차례 여부, n/m 진행. 결재자가 사용중지면 '결재 멈춤' 표시."""
    emails = {s.get(k) for item in items for s in _steps_of(item.get("steps")) for k in ("approver", "acted_by", "changed_by") if s.get(k)}
    people = {}
    if emails:
        cursor.execute(f"""SELECT u.email, u.username, u.team, u.position, UPPER(COALESCE(u.useyn, 'N')) = 'Y', {_INBOX_SQL}
                           FROM user01t u WHERE u.companyid = %s AND u.email = ANY(%s)""", (companyid, list(emails)))
        people = {row[0]: {"name": row[1] or row[0], "team": row[2] or "", "position": row[3] or "", "active": row[4], "inbox": row[5]}
                  for row in cursor.fetchall()}
    for item in items:
        steps = _steps_of(item.get("steps"))
        current_step = item.get("current_step")
        for s in steps:
            info = people.get(s.get("approver"), {"name": s.get("approver"), "team": "", "position": "", "active": False, "inbox": False})
            s.update({"name": info["name"], "team": info["team"], "position": info["position"],
                      "status_label": STEP_LABEL.get(s.get("status"), s.get("status")),
                      "acted_name": people.get(s.get("acted_by"), {}).get("name") if s.get("acted_by") else None,
                      "is_current": item.get("status") == "PENDING" and current_step is not None and int(s["step"]) == int(current_step),
                      # 대기 중인 단계의 결재자가 사용중지 · 대기결재함 권한 없음 → 관리자가 결재자를 바꿔야 진행된다
                      "problem": (("사용중지" if not info["active"] else NO_INBOX if not info["inbox"] else None)
                                  if s.get("status") == "WAIT" and item.get("status") == "PENDING" else None)})
        current = next((s for s in steps if s["is_current"]), None)
        item["steps"] = steps
        item["step_total"] = len(steps)
        item["step_done"] = sum(1 for s in steps if s.get("status") == "APPROVED")
        item["current_approver_name"] = current["name"] if current else ""
        item["my_turn"] = bool(current and current.get("approver") == email)
        mine_wait = next((s for s in steps if s.get("approver") == email and s.get("status") == "WAIT"), None) if item.get("status") == "PENDING" else None
        item["my_step"] = mine_wait["step"] if mine_wait else None
        item["stalled"] = bool(current and current.get("problem"))                 # 지금 단계 결재자 사용중지 → 진행 안 됨
        item["warn"] = not item["stalled"] and any(s.get("problem") for s in steps)   # 뒤 단계에서 멈출 예정
    return items


_INSTRUMENT_NAMES = {"RECEIVABLE": "외상매출채권", "ELECTRONIC": "전자어음", "PROMISSORY": "약속어음", "CURRENT_CHECK": "당좌수표",
                     "HOUSEHOLD_CHECK": "가계수표", "CASHIER_CHECK": "자기앞수표", "OTHER": "기타"}


def _rp_line(row: dict) -> dict:
    """수금/지급 한 줄: 결제수단별 금액 · 합계(현금+어음/수표+은행+카드+상계) · 어음 정보 · 비고."""
    methods = [{"label": label, "amount": str(_num(row.get(key)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))}
               for key, label in _RP_KEYS if _num(row.get(key)) != 0]
    total = sum((_num(row.get(k)) for k in ("cashamt", "instrumentamt", "bankamt", "cardamt", "offsetamt")), ZERO)
    instrument = str(row.get("instrumenttype") or "").strip().upper()
    return {"kind": "RP", "methods": methods, "supply": str(total.quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
            "instrumenttype": _INSTRUMENT_NAMES.get(instrument, instrument) if _num(row.get("instrumentamt")) else "",
            "instrumentno": row.get("instrumentno") or "", "maturitydate": str(row.get("maturitydate") or "")[:10],
            "issuer": row.get("issuercompany") or row.get("issuer") or "", "description": row.get("description") or ""}


def _stored_lines(cursor, companyid: str, target: str, receiptno: str) -> list[dict]:
    """저장된 매입 · 매출 전표의 품목 (삭제 · 담당자 변경 · 단가 수정 요청). 승인 뒤 전표가 지워져도 보이게 요청에 같이 보관한다."""
    if target == "RECEIPT_PAYMENT" and receiptno:
        cursor.execute(
            """SELECT cashamt, instrumentamt, bankamt, cardamt, offsetamt, lossamt, chargeamt, instrumenttype, instrumentno,
                      maturitydate, issuercompany, issuer, description
               FROM receiptpayment02t WHERE companyid = %s AND receiptno = %s ORDER BY lineno""",
            (companyid, receiptno),
        )
        cols = [d[0] for d in cursor.description]
        return [_rp_line(dict(zip(cols, row))) for row in cursor.fetchall()]
    if target not in ("INBOUND", "OUTBOUND") and target not in RETURN_TARGETS or not receiptno:
        return []
    src = "stocksourceno, stocksourceline" if target in ("OUTBOUND", "INBOUND_RETURN", "OUTBOUND_RETURN") else "NULL, NULL"
    table = RETURN_TARGETS[target][1] if target in RETURN_TARGETS else f"{target.lower()}02t"
    cursor.execute(
        f"""SELECT itemname, thickness, width, length, qty, weight, unitprice, supplyamt, {src}
            FROM {table} WHERE companyid = %s AND receiptno = %s ORDER BY lineno""",
        (companyid, receiptno),
    )
    q0 = lambda v: str(v) if v is not None else None   # noqa: E731
    return [{"itemname": name or "", "thickness": q0(th), "width": q0(wd), "length": q0(ln), "qty": q0(qty), "weight": q0(wt),
             "unitprice": q0(price), "supply": str(_num(supply).quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
             "sourceno": srcno or "", "sourceline": srcline or "", "source": f"{srcno} / {srcline}" if srcno else ""}
            for name, th, wd, ln, qty, wt, price, supply, srcno, srcline in cursor.fetchall()]


def _stored_header(cursor, companyid: str, target: str, receiptno: str) -> dict | None:
    """저장된 전표 머리: 전표일자 · 거래처 · 담당자 · 착지 · 비고 · 구분 (번호만 오는 요청의 공용 양식용, 요청에 같이 보관)."""
    cols = {"INBOUND": ("inbound01t", "receptdate", "NULL", "NULL"),
            "INBOUND_RETURN": ("inboundreturn01t", "receptdate", "NULL", "orgreceiptno"),
            "OUTBOUND_RETURN": ("outboundreturn01t", "receptdate", "NULL", "orgreceiptno"),
            "OUTBOUND": ("outbound01t", "receptdate", "destination", "NULL"),
            "RECEIPT_PAYMENT": ("receiptpayment01t", "receiptdate", "NULL", "transactiontype")}.get(target)
    if not cols or not receiptno:
        return None
    table, date_col, dest_col, type_col = cols
    cursor.execute(
        f"""SELECT {date_col}, customname, manager, {dest_col}, description, {type_col}
            FROM {table} WHERE companyid = %s AND receiptno = %s""",
        (companyid, receiptno),
    )
    row = cursor.fetchone()
    if not row:
        return None
    if target in RETURN_TARGETS:   # 반품: 마지막 칸 = 원전표 번호
        return {"date": str(row[0] or "")[:10], "party": row[1] or "", "manager": row[2] or "", "destination": "",
                "description": row[4] or "", "transactiontype": "", "orgreceiptno": row[5] or ""}
    return {"date": str(row[0] or "")[:10], "party": row[1] or "", "manager": row[2] or "", "destination": row[3] or "",
            "description": row[4] or "", "transactiontype": row[5] or ""}


def _detail_lines(cursor, companyid: str, item: dict) -> list[dict]:
    """매입 · 매출 요청의 품목 줄: 품명 · 규격 · 수량 · 중량 · 단가 · 공급가 (원천 재고는 툴팁용)."""
    if item.get("target") not in ("INBOUND", "OUTBOUND", "RECEIPT_PAYMENT") and item.get("target") not in RETURN_TARGETS:
        return []
    if item.get("target") in RETURN_TARGETS and item.get("op") == "save":   # 반품 등록: 원 줄 품명 · 규격 · 단가 + 반품 양
        return [{"itemname": line["itemname"] or "", "thickness": line["thickness"], "width": line["width"], "length": line["length"],
                 "qty": line["qty"], "weight": line["weight"], "unitprice": line["unitprice"],
                 "supply": str(line["supply"].quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
                 "source": f"{line['key'][1]} / {line['key'][2]}", "sourceno": line["key"][1], "sourceline": line["key"][2],
                 "orglineno": line["orglineno"]}
                for line in _return_lines(cursor, companyid, item["target"], (item.get("data") or {}).get("item") or {})]
    if item.get("target") == "RECEIPT_PAYMENT" and item.get("op") == "save":
        return [_rp_line(line) for line in ((item.get("data") or {}).get("item") or {}).get("items") or []]
    if item.get("op") != "save":   # 삭제 · 담당자 변경 · 단가 수정: 요청 때 보관한 품목 (없으면 지금 전표)
        return item.get("doc_lines") or _stored_lines(cursor, companyid, item["target"], item.get("ref_no") or "")
    lines = ((item.get("data") or {}).get("item") or {}).get("items") or []
    units = price_unit_module.load(cursor, companyid)
    names = {}
    if item["target"] == "OUTBOUND" and lines:
        keys = sorted({(str(l.get("stocksourcetype") or "").strip().upper(), str(l.get("stocksourceno") or "").strip(),
                        int(l.get("stocksourceline") or 0)) for l in lines})
        arrays = ([k[0] for k in keys], [k[1] for k in keys], [k[2] for k in keys])
        # 지금 재고 → 없으면(승인 뒤 다 나간 재고) 그 재고를 쓴 매출상세에서
        cursor.execute(
            """SELECT k.t, k.n, k.l,
                      COALESCE(s.itemname, o.itemname), COALESCE(s.thickness, o.thickness), COALESCE(s.width, o.width), COALESCE(s.length, o.length)
               FROM unnest(%s::varchar[], %s::varchar[], %s::integer[]) AS k(t, n, l)
               LEFT JOIN currentstock01t s ON s.companyid = %s AND UPPER(s.sourcetype) = k.t AND s.sourceno = k.n AND s.sourceline = k.l
               LEFT JOIN LATERAL (SELECT itemname, thickness, width, length FROM outbound02t d
                                  WHERE d.companyid = %s AND UPPER(d.stocksourcetype) = k.t AND d.stocksourceno = k.n AND d.stocksourceline = k.l
                                  LIMIT 1) o ON TRUE""",
            (*arrays, companyid, companyid),
        )
        names = {(t, n, int(l)): (name, th, wd, ln) for t, n, l, name, th, wd, ln in cursor.fetchall()}
    result = []
    for line in lines:
        if item["target"] == "OUTBOUND":
            key = (str(line.get("stocksourcetype") or "").strip().upper(), str(line.get("stocksourceno") or "").strip(),
                   int(line.get("stocksourceline") or 0))
            name, thickness, width, length = names.get(key, (None, None, None, None))
            source = f"{key[1]} / {key[2]}"
        else:
            name, thickness, width, length = line.get("itemname"), line.get("thickness"), line.get("width"), line.get("length")
            source = ""
        result.append({
            "itemname": name or "", "thickness": thickness, "width": width, "length": length,
            "qty": line.get("qty"), "weight": line.get("weight"), "unitprice": line.get("unitprice"),
            "supply": str(_line_amount({**line, "length": line.get("length") or length}, units).quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
            "source": source,
            "sourceno": line.get("stocksourceno") or "", "sourceline": line.get("stocksourceline") or "",
        })
    return result


# ── 통제 설정 ────────────────────────────────────────────────────
def get_settings(user: dict) -> dict:
    _require_manager(user, "통제 설정 조회")
    companyid = user["companyid"]
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT p.target, p.on_create, p.create_min, p.on_update, p.update_min, p.on_delete, p.delete_min,
                      COALESCE(p.updatedat, p.createdat) AS changed_at,
                      COALESCE(u.username, p.updated_by, p.created_by) AS changed_by
               FROM control_policy01t p
               LEFT JOIN user01t u ON u.companyid = p.companyid AND u.email = COALESCE(p.updated_by, p.created_by)
               WHERE p.companyid = %s""",
            (companyid,),
        )
        saved = {row["target"]: row for row in _rows(cursor)}
        policies = []
        for key, label in TARGETS:
            row = saved.get(key) or {}
            policies.append({
                "target": key, "label": label, "amount_enabled": key in AMOUNT_TARGETS,
                "on_create": row.get("on_create") == "Y", "on_update": row.get("on_update") == "Y", "on_delete": row.get("on_delete") == "Y",
                "create_min": int(row["create_min"]) if row.get("create_min") else None,
                "update_min": int(row["update_min"]) if row.get("update_min") else None,
                "delete_min": int(row["delete_min"]) if row.get("delete_min") else None,
                "changed_at": row.get("changed_at"), "changed_by": row.get("changed_by"),
            })
        # 결재선: 대상별 1차 → 2차 … (사용중지 · 대기결재함 권한 없는 결재자는 active=false + problem 으로 보여 빼게 한다)
        cursor.execute(
            f"""SELECT l.target, l.approver, COALESCE(u.username, l.approver), COALESCE(u.team, ''), COALESCE(u.position, ''),
                       UPPER(COALESCE(u.useyn, 'N')) = 'Y', COALESCE({_INBOX_SQL}, FALSE)
                FROM control_line01t l LEFT JOIN user01t u ON u.companyid = l.companyid AND u.email = l.approver
                WHERE l.companyid = %s ORDER BY l.target, l.step""",
            (companyid,),
        )
        lines = defaultdict(list)
        for target, email, name, team, position, active, inbox in cursor.fetchall():
            lines[target].append({"email": email, "name": name, "team": team, "position": position, "active": bool(active and inbox),
                                  "problem": "" if active and inbox else ("사용중지" if not active else NO_INBOX)})
        for policy in policies:
            policy["line"] = lines.get(policy["target"], [])
        # 결재자로 고를 수 있는 직원: 사용 중인 같은 회사 직원 중 대기결재함 권한이 있는 직원
        cursor.execute(
            f"""SELECT u.email, u.username, u.team, u.position, u.authority FROM user01t u
                WHERE u.companyid = %s AND UPPER(COALESCE(u.useyn, 'N')) = 'Y' AND {_INBOX_SQL} ORDER BY u.username, u.email""",
            (companyid,),
        )
        users = _rows(cursor)
        credit_on = _credit_on(cursor, companyid)
    return {"policies": policies, "users": users, "credit": {"on": credit_on}, "max_steps": MAX_STEPS}


def settings_history(user: dict, page: int = 1, page_size: int = 5) -> dict:
    """통제 설정 변경 이력 (audit_log01t, 0050 부터): 한 번 저장한 것(같은 시각 · 사람)끼리 묶어 바뀐 항목만, 최근 것부터.
    저장 한 번이 한 건이라 묶은 뒤에 쪽을 나눈다 (설정 변경은 드물어 전체를 읽어도 적다)."""
    _require_manager(user, "통제 설정 이력 조회")
    companyid = user["companyid"]
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT a.createdat, a.created_by, a.tablename, a.old_data, a.new_data FROM audit_log01t a
               WHERE a.tablename IN ('control_policy01t', 'control_line01t') AND a.companyid = %s
               ORDER BY a.createdat DESC, a.auditid""",
            (companyid,),
        )
        rows = cursor.fetchall()
        cursor.execute("SELECT email, COALESCE(NULLIF(username, ''), email) FROM user01t WHERE companyid = %s", (companyid,))
        names = dict(cursor.fetchall())
    saves = {}
    for at, actor, table, old, new in rows:
        saves.setdefault((at, actor), []).append((table, old or {}, new or {}))
    labels = {**TARGET_LABEL, "CREDIT": "여신 통제"}
    order = {target: index for index, target in enumerate([*TARGET_LABEL, "CREDIT"])}

    def rule(target, row, on_column, min_column):   # 설정 화면과 같은 말로
        on, amount = row.get(on_column) == "Y", _num(row.get(min_column))
        if target == "CREDIT":
            return "한도 초과 시 승인" if on else "사용 안 함"
        if not on:
            return "승인 없이 저장"
        if amount <= 0:
            return "모든 금액 승인" if target in AMOUNT_TARGETS else "모두 승인"
        return f"{_fmt_num(amount, 0) + '원' if amount % 10000 else _won_text(amount)} 이상 승인"   # 만원 아래까지 있으면 그대로 (작은 변경도 보이게)

    items = []
    for (at, actor), logs in saves.items():
        changes, lines = [], defaultdict(lambda: ([], []))
        for table, old, new in logs:
            target = (new or old).get("target")
            if table == "control_line01t":
                for side, row in enumerate((old, new)):
                    if row:
                        lines[target][side].append((int(row["step"]), names.get(row["approver"], row["approver"])))
                continue
            for action, columns in ACTION_COLUMNS.items():
                before, after = rule(target, old, *columns), rule(target, new, *columns)
                if before != after:
                    title = labels.get(target, target) + ("" if target == "CREDIT" else f" {ACTION_LABEL[action]}")
                    changes.append((order.get(target, 99), _change(title, before, after)))
        for target, (before, after) in lines.items():
            before, after = (", ".join(f"{step}차 {name}" for step, name in sorted(side)) for side in (before, after))
            if before != after:
                changes.append((order.get(target, 99), _change(f"{labels.get(target, target)} 결재선", before, after)))
        if changes:
            items.append({"changed_at": at, "changed_by": names.get(actor, actor or ""),
                          "changes": [change for _order, change in sorted(changes, key=lambda c: c[0])]})
    start = (page - 1) * page_size
    return {"items": items[start:start + page_size], "total": len(items), "page": page, "page_size": page_size}


def _save_lines(cursor, companyid: str, lines: dict, actor: str | None):
    """대상별 결재선 저장 (바뀐 대상만 다시 씀). 같은 사람 두 번 · 사용중지 · 다른 회사 직원 X."""
    for target, emails in (lines or {}).items():
        target = str(target or "").upper()
        if target not in TARGET_LABEL:
            raise ValueError("통제 대상을 다시 선택해 주세요.")
        emails = [str(e or "").strip() for e in (emails or []) if str(e or "").strip()]
        label = TARGET_LABEL[target]
        if len(emails) > MAX_STEPS:
            raise ValueError(f"{label} 결재선은 {MAX_STEPS}단계까지 지정할 수 있습니다.")
        if len(set(emails)) != len(emails):
            raise ValueError(f"{label} 결재선에 같은 직원이 두 번 들어 있습니다.")
        status = _approver_status(cursor, companyid, emails)
        inactive = [e for e in emails if status.get(e, "사용중지") == "사용중지"]
        if inactive:
            raise ValueError(f"{label} 결재선에 사용중지된 직원({', '.join(inactive)})이 있습니다. 결재선에서 제외해 주세요.")
        no_inbox = [e for e in emails if status.get(e) == NO_INBOX]
        if no_inbox:
            cursor.execute("SELECT email, username FROM user01t WHERE companyid = %s AND email = ANY(%s)", (companyid, no_inbox))
            names = dict(cursor.fetchall())
            raise ValueError(f"{label} 결재선의 {josa(', '.join(names.get(e) or e for e in no_inbox), '은는')} 결재대기함 권한이 없습니다. "
                             "메뉴권한관리에서 권한을 주거나 결재선에서 제외해 주세요.")
        if _line(cursor, companyid, target) == emails:
            continue
        cursor.execute("DELETE FROM control_line01t WHERE companyid = %s AND target = %s", (companyid, target))
        for step, email in enumerate(emails, start=1):
            cursor.execute(
                """INSERT INTO control_line01t (companyid, companyname, target, step, approver, created_by)
                   VALUES (%s, (SELECT companyname FROM company01t WHERE companyid = %s), %s, %s, %s, %s)""",
                (companyid, companyid, target, step, email, actor),
            )


def save_settings(user: dict, policies: list[dict], lines: dict | None = None, credit_on: bool | None = None) -> dict:
    _require_manager(user, "통제 설정 변경")
    companyid, actor = user["companyid"], user.get("email")
    with _db.connect() as connection, connection.cursor() as cursor:
        if lines is not None:
            _save_lines(cursor, companyid, lines, actor)
        if credit_on is not None:   # 여신 통제: target 'CREDIT' 한 줄 (on_create = 켜기)
            cursor.execute(
                """INSERT INTO control_policy01t (companyid, companyname, target, on_create, on_update, on_delete, created_by)
                   VALUES (%s, (SELECT companyname FROM company01t WHERE companyid = %s), 'CREDIT', %s, 'N', 'N', %s)
                   ON CONFLICT (companyid, target) DO UPDATE SET on_create = EXCLUDED.on_create, updatedat = CURRENT_TIMESTAMP, updated_by = %s
                   WHERE control_policy01t.on_create IS DISTINCT FROM EXCLUDED.on_create""",
                (companyid, companyid, "Y" if credit_on else "N", actor, actor),
            )
        for policy in policies:
            target = str(policy.get("target") or "").upper()
            if target not in TARGET_LABEL:
                continue
            def amount(key):   # 금액 조건: 금액이 있는 대상만, 0 · 빈칸은 조건 없음
                value = policy.get(key) if target in AMOUNT_TARGETS else None
                return int(value) if value not in (None, "") and int(value) > 0 else None
            row = ("Y" if policy.get("on_create") else "N", amount("create_min"),
                   "Y" if policy.get("on_update") and target not in RETURN_TARGETS else "N", amount("update_min"),   # 반품은 수정 기능 없음
                   "Y" if policy.get("on_delete") and target != "CUSTOMER" else "N", amount("delete_min"))   # 거래처는 삭제 기능 없음
            cursor.execute(
                """INSERT INTO control_policy01t (companyid, companyname, target, on_create, create_min, on_update, update_min,
                                                  on_delete, delete_min, created_by)
                   VALUES (%s, (SELECT companyname FROM company01t WHERE companyid = %s), %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (companyid, target) DO UPDATE
                   SET on_create = EXCLUDED.on_create, create_min = EXCLUDED.create_min,
                       on_update = EXCLUDED.on_update, update_min = EXCLUDED.update_min,
                       on_delete = EXCLUDED.on_delete, delete_min = EXCLUDED.delete_min,
                       updatedat = CURRENT_TIMESTAMP, updated_by = %s
                   WHERE (control_policy01t.on_create, control_policy01t.create_min, control_policy01t.on_update, control_policy01t.update_min,
                          control_policy01t.on_delete, control_policy01t.delete_min)
                         IS DISTINCT FROM (EXCLUDED.on_create, EXCLUDED.create_min, EXCLUDED.on_update, EXCLUDED.update_min,
                                           EXCLUDED.on_delete, EXCLUDED.delete_min)""",
                (companyid, companyid, target, *row, actor, actor),
            )
        # 켜진 대상은 결재선(사용 중인 결재자 1명 이상)이 있어야 한다. 여신 통제는 매출 결재선을 쓴다.
        #  (결재선 없이 켜면 저장이 모두 막히거나 통제가 사라진다 → 설정 단계에서 막는다)
        cursor.execute(
            """SELECT p.target FROM control_policy01t p
               WHERE p.companyid = %s AND 'Y' IN (p.on_create, p.on_update, p.on_delete)
                 AND NOT EXISTS (SELECT 1 FROM control_line01t l
                                   JOIN user01t u ON u.companyid = l.companyid AND u.email = l.approver AND UPPER(COALESCE(u.useyn, 'N')) = 'Y'
                                  WHERE l.companyid = p.companyid AND l.target = CASE WHEN p.target = 'CREDIT' THEN 'OUTBOUND' ELSE p.target END)""",
            (companyid,),
        )
        missing = [row[0] for row in cursor.fetchall()]
        if missing:
            names = ", ".join("여신 통제(매출등록 결재선)" if t == "CREDIT" else dict(TARGETS).get(t, t) for t in missing)
            raise ValueError(f"결재선이 없는 통제 대상({names})이 있습니다. 결재선을 지정해 주세요.")
    return get_settings(user)
