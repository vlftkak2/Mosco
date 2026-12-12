"""전자세금계산서 발행 (메뉴: 매출 › 계산서관리 › 전자세금계산서 TAX_INVOICE) — 볼타 API 대리 정발행.

구조: 모스코가 볼타 API 키 1개로 연동하고, 고객사마다 볼타 '발급자'로 등록한다.
  고객사 담당자가 볼타 화면에서 자기 공동인증서를 직접 등록하면, 모스코가 고객사 명의로 정발행한다.
  볼타 포인트는 모스코 계정에서만 차감되고, 고객사 이용료는 충전금관리의 단가(발행할 때 fee 에 저장)로 받는다.
  고객사는 발행 요청 때 충전금에서 빼고 실패하면 되돌린다 (12/11 후불 없앰 · services/masterdata/Prepaid.py). 모스코 쪽은 빼지 않는다.

테이블: taxinvoice01t (한 행 = 볼타로 보낸 세금계산서 1장) + company01t.tax_* (발급자 ID · 인증서 만료일 · 담당자 이메일)

흐름
  0) 발행 준비 : 공급자(회사) 정보 확인 → [인증서 등록] = 발급자 등록(처음 한 번) + 볼타 인증서 등록 화면(5분 유효)
                 → 등록 창이 닫히면 /cert/check 가 30초 안에 결과(0000 = 성공)와 만료일을 가져온다.
  1) 발행     : 매출전표를 고르면 거래처마다 1장 (같은 달 전표만). 전표 1장이고 줄이 16개 이하면 품목별,
                 아니면 전표별 1줄 (전표가 16장을 넘으면 'n월 매출 합계' 1줄). 반품은 원 매출에서 뺀다.
                 ① DB에 SENDING 으로 먼저 남기고(번호 · 요청자 관리번호 확정) ② 볼타 호출 ③ 결과 저장.
                 응답을 못 받으면 SENDING 으로 두고, [상태 확인]이 요청자 관리번호로 접수 여부를 조회한다 (같은 요청을 다시 보내지 않는다).
  2) 결과     : 볼타 웹훅(발행 성공 · 실패) 또는 [상태 확인] → ISSUED(국세청 승인번호) / FAILED(사유)
  3) 수정발행 : 발행완료된 장을 '계약의 해제' 수정세금계산서로 상계한다. 취소가 발행완료되면 원 매출전표를 다시 고칠 수 있다.

매출 보호: 살아 있는 세금계산서에 들어간 매출전표는 수정 · 삭제 · 단가 변경 · 매출반품 등록 · 삭제가 막힌다 (guard.py).
회사 분리: 모든 조회 · 저장은 로그인한 사용자의 companyid 로만 한다. 이용료 집계만 모스코 MASTER 가 전체 회사를 본다.
"""
import json
import logging
import re
import secrets
import threading
import time
from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from zoneinfo import ZoneInfo

from psycopg2.extras import Json

import db as _db
from services.masterdata import Prepaid, TaxInvoiceUsage
from services.masterdata.Workplace import valid_businessno
from services.taxinvoice import bolta
from validation_messages import josa
from services.taxinvoice.guard import ALIVE_CONDITION

logger = logging.getLogger(__name__)

KST = ZoneInfo("Asia/Seoul")
MENU = "TAX_INVOICE"
BOLTA_COST = 90           # 볼타 정발행 · 수정발행 단가 (1장당, 원, 부가세 별도) — 참고용으로 행에 남긴다
MAX_ITEMS = 16            # 볼타 품목 최대 줄 수
LIST_LIMIT = 2000         # 발행 내역 한 번에 보여 주는 최대 건수 (넘으면 화면이 안내)
MAX_RECEIPTS = 500        # 한 장에 묶을 수 있는 매출전표 수 (화면 실수 방지)
# 이용료 (12/12 결정 "볼타 API 로 비용이 나갈 수 있는 건은 전부 차감", Prepaid.billable_invoice):
#   볼타가 접수한 건(issuancekey 있음)은 나중에 실패해도(국세청 거절 · 실패 처리) 이용료를 받는다.
#   볼타가 접수하지 않은 실패(요청 단계 거절 · 아래 SERVICE_ERROR · 접수 안 됨 NOT_RECEIVED)만 받지 않는다 (볼타 문서: 테스트 키는 차감 없음).
# 볼타가 우리 쪽 사정(키 · 포인트 · 요청 과다)으로 받지 않은 건 (접수 전 거절)
SERVICE_ERROR = "SERVICE_ERROR"
SERVICE_ERROR_STATUS = (401, 402, 403, 429)
MANUAL_FAILED = "MANUAL_FAILED"   # 결과가 오지 않아 [실패 처리]한 건 (볼타가 접수했으면 이용료 받음, 접수 안 됐으면 NOT_RECEIVED)
SENDING_GRACE = timedelta(minutes=2)   # 이 시간이 지나도 볼타에 없으면 '접수 안 됨'으로 본다
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
EMAIL_MAX = 100           # 볼타 이메일 최대 길이
STATUS_LABELS = {"SENDING": "확인 필요", "REQUESTED": "접수", "ISSUED": "성공", "FAILED": "실패"}   # 12/06: 상태는 성공 · 실패 (결과 전이면 접수 · 확인 필요)
# 자동 확인 (12/06): 웹훅 없이도 결과를 반영하도록 서버가 10분마다 접수 · 확인 필요 건만 볼타에 묻는다.
#   발행 1분 뒤부터 하루 동안만 묻고, 하루가 지나도 결과가 없으면 멈추고 '확인 필요'로 보여 준다 (담당자가 직접 확인).
#   볼타 조회로는 성공만 알 수 있다 — 국세청 실패는 웹훅으로만 오므로 운영에는 웹훅이 꼭 있어야 한다.
AUTO_CHECK_EVERY = 600                    # 초 — 운영 키는 결과까지 약 10분 (볼타 문서)
AUTO_CHECK_AFTER = timedelta(minutes=1)
AUTO_CHECK_FOR = timedelta(days=1)
AUTO_CHECK_BATCH = 200
# [실패 처리](결과 미확인)한 뒤에도 볼타 키가 있는 건은 7일 더 묻는다 → 뒤늦게 발행됐으면 발행완료로 바꾸고 이용료를 다시 뺀다 (12/11)
LATE_WATCH_FOR = timedelta(days=8)        # 발행 요청 뒤 8일 (실패 처리는 하루 뒤부터라 그 뒤 7일)
AUTO_ACTOR = "auto-check"
_auto_started = False
_auto_lock = threading.Lock()


def _status_label(status: str, createdat) -> str:
    """접수인데 하루가 지나도 결과가 없으면 자동 확인을 멈추므로 '확인 필요'로 보여 준다."""
    if status == "REQUESTED" and createdat and _now() - createdat > AUTO_CHECK_FOR:
        return STATUS_LABELS["SENDING"]
    return STATUS_LABELS.get(status, status)


def _now() -> datetime:
    return datetime.now(KST)


def _today() -> date:
    return _now().date()


def _require(user: dict) -> None:
    if not ((user.get("companyid") == "001" and user.get("authority") == "MASTER") or MENU in (user.get("menuids") or ())):
        raise PermissionError("전자세금계산서 권한이 없습니다.")


def _digits(value) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _email_ok(value) -> bool:
    email = str(value or "").strip()
    return bool(EMAIL_RE.match(email)) and len(email) <= EMAIL_MAX


def _buyer_number_ok(value) -> bool:
    """공급받는자 번호: 사업자등록번호 10자리(검증번호까지 확인) 또는 주민등록번호 13자리. 틀린 번호는 볼타가 거절하므로 보내기 전에 막는다."""
    digits = _digits(value)
    return len(digits) == 13 or valid_businessno(digits)


def _won(value) -> int:
    """금액(원, 소수 2자리까지 저장)을 정수 원으로. 12/06 결정: 원 미만은 버린다 (반품의 음수도 0 쪽으로 → -1000.40 은 -1000)."""
    return int(Decimal(str(value or 0)).quantize(Decimal("1"), rounding=ROUND_DOWN))


def _cut(text, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:limit]


def _parse_date(value, what: str) -> date:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError as error:
        raise ValueError(f"{what}를 확인해 주세요 (예: 2026-11-30).") from error


def _parse_dt(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


# ── 공급자(회사) · 발급자 ──────────────────────────────────────────
COMPANY_SQL = """SELECT companyname, businessno, ceoname, address1, address2, businesstype, industry,
                        tax_issuerid, tax_issuerenv, tax_certexpires, tax_manageremail
                   FROM company01t WHERE companyid = %s"""


def _company(cursor, companyid: str, lock: bool = False) -> dict:
    cursor.execute(COMPANY_SQL + (" FOR UPDATE" if lock else ""), (companyid,))
    row = cursor.fetchone()
    if not row:
        raise LookupError("회사 정보를 찾을 수 없습니다.")
    keys = ("companyname", "businessno", "ceoname", "address1", "address2", "businesstype", "industry",
            "issuerid", "issuerenv", "certexpires", "manageremail")
    return dict(zip(keys, row))


def _supplier_missing(company: dict) -> list[str]:
    missing = []
    if len(_digits(company["businessno"])) != 10:
        missing.append("사업자등록번호(10자리)")
    if not str(company["companyname"] or "").strip():
        missing.append("상호")
    if not str(company["ceoname"] or "").strip():
        missing.append("대표자명")
    return missing


def _issuer_state(company: dict) -> dict:
    """발급자 · 인증서 상태. 키 환경(test · live)이 바뀌면 그 환경으로 다시 등록해야 한다."""
    registered = bool(company["issuerid"]) and company["issuerenv"] == bolta.env()
    expires = company["certexpires"] if registered else None
    days_left = (expires.astimezone(KST).date() - _today()).days if expires else None
    return {
        "registered": registered,
        "certexpires": expires.isoformat() if expires else None,
        "days_left": days_left,
        "cert_ok": bool(expires) and expires > _now(),
    }


def get_setup(user: dict) -> dict:
    _require(user)
    with _db.connect() as connection, connection.cursor() as cursor:
        company = _company(cursor, user["companyid"])
        rate = Prepaid.rates(cursor, user["companyid"])
        billing = {k: rate[k] for k in ("prepaid", "issue_fee", "amend_fee", "overdraft", "low_balance")}
        billing["balance"] = Prepaid.balance_of(cursor, user["companyid"]) if rate["prepaid"] else None
    return {
        "configured": bolta.configured(),
        "env": bolta.env(),
        "supplier": {
            "companyname": company["companyname"] or "",
            "businessno": _digits(company["businessno"]),
            "ceoname": company["ceoname"] or "",
            "address": " ".join(x for x in (company["address1"], company["address2"]) if x),
            "businesstype": company["businesstype"] or "",
            "industry": company["industry"] or "",
        },
        "missing": _supplier_missing(company),
        "issuer": _issuer_state(company),
        "manageremail": company["manageremail"] or user.get("email") or "",   # 회사에 저장한 값 (없으면 로그인한 계정 이메일)
        "manageremail_saved": bool(company["manageremail"]),
        "billing": billing,       # 단가 · 충전식이면 잔액 (이번 달 이용료는 [이용료] 탭)
    }


def save_setup(user: dict, manageremail: str) -> dict:
    _require(user)
    email = str(manageremail or "").strip()
    if not _email_ok(email):
        raise ValueError("담당자 이메일을 확인해 주세요.")
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("UPDATE company01t SET tax_manageremail = %s WHERE companyid = %s", (email, user["companyid"]))
    return get_setup(user)


def _find_issuer(bizno: str) -> str | None:
    """볼타에 이미 등록된 같은 사업자번호 발급자 (등록 응답을 못 받았을 때 등)."""
    for issuer in bolta.list_issuers():
        if _digits(issuer.get("identificationNumber")) == bizno and not issuer.get("taxRegistrationId"):
            return str(issuer.get("issuerId") or "") or None
    return None


def certificate_url(user: dict) -> dict:
    """발급자가 없으면 등록하고, 공동인증서 등록 화면 주소(5분 유효)를 준다.
    12/06: 같은 회사에서 버튼을 동시에 눌러도 발급자는 한 번만 등록한다 (회사별 잠금 안에서 다시 읽고 등록 · 저장)."""
    _require(user)
    companyid = user["companyid"]
    try:
        with _db.connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"taxinvoice:issuer:{companyid}",))
            company = _company(cursor, companyid)   # 잠금 뒤에 읽는다 → 먼저 누른 쪽이 저장한 발급자를 그대로 쓴다
            missing = _supplier_missing(company)
            if missing:
                raise ValueError("회사 정보에 " + josa(" · ".join(missing), "이가") + " 없습니다. 회사정보에서 먼저 입력해 주세요.")
            issuer_id = company["issuerid"] if company["issuerenv"] == bolta.env() else None
            if not issuer_id:
                bizno = _digits(company["businessno"])
                try:
                    issuer_id = str(bolta.register_issuer(bizno, _cut(company["companyname"], 70), _cut(company["ceoname"], 30)).get("issuerId") or "")
                except bolta.BoltaError as error:
                    issuer_id = _find_issuer(bizno) if error.status in (400, 409) or error.unknown_outcome else None
                    if not issuer_id:
                        raise
                # 볼타 계정은 모든 고객사가 함께 쓰므로, 같은 발급자가 이미 다른 회사에 연결돼 있으면 쓰지 않는다
                # (다른 회사 명의 · 인증서로 발행되는 것을 막음).
                cursor.execute("SELECT companyid FROM company01t WHERE tax_issuerid = %s AND companyid <> %s LIMIT 1",
                               (issuer_id, companyid))
                if cursor.fetchone():
                    raise ValueError("이 사업자번호의 세금계산서 발급자가 이미 다른 회사에 연결되어 있습니다. "
                                     "사업자번호를 확인하거나 관리자에게 문의해 주세요.")
                cursor.execute(
                    """UPDATE company01t SET tax_issuerid = %s, tax_issuerenv = %s, tax_certexpires = NULL
                        WHERE companyid = %s AND regexp_replace(COALESCE(businessno, ''), '[^0-9]', '', 'g') = %s""",
                    (issuer_id, bolta.env(), companyid, bizno),
                )
                if cursor.rowcount != 1:   # 등록하는 사이 회사의 사업자번호가 바뀌었으면 옛 번호의 발급자를 연결하지 않는다
                    raise ValueError("사업자등록번호가 방금 변경되었습니다. 회사정보를 확인하신 뒤 다시 눌러 주세요.")
        url = bolta.certificate_url(issuer_id)
    except bolta.BoltaError as error:
        logger.warning("bolta certificate url failed company=%s status=%s code=%s", companyid, error.status, error.code)
        raise ValueError("인증서 등록을 시작하지 못했습니다. 잠시 뒤 다시 눌러 주세요.") from error
    if not url:
        raise ValueError("인증서 등록 화면을 열지 못했습니다. 잠시 후 다시 시도해 주세요.")
    return {"url": url}


def check_certificate(user: dict) -> dict:
    """인증서 등록 창이 닫힌 직후 부른다: 최근 등록 결과(30초 안에만 조회됨) + 발급자의 인증서 만료일."""
    _require(user)
    companyid = user["companyid"]
    with _db.connect() as connection, connection.cursor() as cursor:
        company = _company(cursor, companyid)
    if not company["issuerid"] or company["issuerenv"] != bolta.env():
        raise ValueError("먼저 [인증서 등록]을 눌러 주세요.")
    result = {"code": None, "message": ""}
    try:
        history = bolta.certificate_latest_history(company["issuerid"])
        if history:
            result = {"code": str(history.get("code") or ""), "message": str(history.get("message") or "")}
        issuer = bolta.get_issuer(company["issuerid"])
    except bolta.BoltaError as error:
        logger.warning("bolta certificate check failed company=%s status=%s code=%s", companyid, error.status, error.code)
        raise ValueError("인증서 상태를 확인하지 못했습니다. 잠시 뒤 다시 확인해 주세요.") from error
    cert = issuer.get("certificate") or {}
    expires = _parse_dt(cert.get("expiresAt"))
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("UPDATE company01t SET tax_certexpires = %s WHERE companyid = %s", (expires, companyid))
    return {**result, "ok": result["code"] in (None, "0000") and bool(expires), "setup": get_setup(user)}


# ── 발행할 매출 ────────────────────────────────────────────────────
# 전표 금액 = 매출상세(공급가 · 부가세) + 기타비용 중 매출처 청구분(비용여부 N) − 매출반품
TARGETS_SQL = f"""
SELECT h.receiptno, h.receptdate, h.customcode, COALESCE(c.customername, h.customname) AS customname,
       COALESCE(i.cnt, 0) AS linecnt, i.firstname,
       COALESCE(i.s, 0) + COALESCE(x.s, 0) - COALESCE(r.s, 0) AS supplyamt,
       COALESCE(i.v, 0) + COALESCE(x.v, 0) - COALESCE(r.v, 0) AS vat,
       COALESCE(r.cnt, 0) AS returncnt,
       c.businessno, c.ceoname, c.email, c.customercode IS NOT NULL AS hascustomer,
       t.invoiceno, t.status, t.createdat AS invoicecreatedat, p.requestno AS pendingno
  FROM Outbound01t h
  -- 금액은 세금계산서와 같은 방식: 줄마다 원 미만 버림(TRUNC) 뒤 합계 (소수점 합계를 한 번에 처리하면 몇 원 달라진다)
  LEFT JOIN LATERAL (SELECT COUNT(*) AS cnt, SUM(TRUNC(d.supplyamt)) AS s, SUM(TRUNC(d.vat)) AS v,
                            (ARRAY_AGG(d.itemname ORDER BY d.lineno))[1] AS firstname
                       FROM Outbound02t d WHERE d.companyid = h.companyid AND d.receiptno = h.receiptno) i ON TRUE
  LEFT JOIN LATERAL (SELECT SUM(TRUNC(e.supplyamt)) AS s, SUM(TRUNC(e.vat)) AS v FROM Outbound03t e
                      WHERE e.companyid = h.companyid AND e.receiptno = h.receiptno
                        AND UPPER(COALESCE(e.purchaseyn, 'N')) <> 'Y') x ON TRUE
  LEFT JOIN LATERAL (SELECT COUNT(*) AS cnt, SUM(TRUNC(rd.supplyamt)) AS s, SUM(TRUNC(rd.vat)) AS v FROM outboundreturn02t rd
                      WHERE rd.companyid = h.companyid AND rd.orgreceiptno = h.receiptno) r ON TRUE
  LEFT JOIN customer01t c ON c.companyid = h.companyid AND btrim(c.customercode) = btrim(h.customcode)
  -- 전표마다 세금계산서 표를 찾지 않고 한 번에 모아 붙인다 (12/06 부하 시험: 전표 3만 건 43초 → 수정 후 측정값은 테스트 참고).
  -- 한 장은 작성일자와 같은 달의 전표만 묶으므로, 조회 기간이 걸친 달의 세금계산서만 보면 된다.
  LEFT JOIN (SELECT DISTINCT ON (r.no) r.no, t.invoiceno, t.status, t.createdat
               FROM taxinvoice01t t, unnest(t.receiptnos) AS r(no)
              WHERE t.companyid = %(companyid)s AND t.env = %(taxenv)s
                AND t.writedate >= date_trunc('month', %(date_from)s::date)
                AND t.writedate < date_trunc('month', %(date_to)s::date) + interval '1 month'
                AND {ALIVE_CONDITION}
              ORDER BY r.no, t.invoiceno) t ON t.no = h.receiptno
  LEFT JOIN LATERAL (SELECT a.requestno FROM approval_request01t a   -- 단가 수정 등 승인 대기 중인 요청
                      WHERE a.companyid = h.companyid AND a.target = 'OUTBOUND' AND a.ref_no = h.receiptno
                        AND a.status IN ('PENDING', 'PROCESSING')
                      ORDER BY a.createdat LIMIT 1) p ON TRUE
 WHERE h.companyid = %(companyid)s
"""


def _customer_missing(row: dict) -> list[str]:
    missing = []
    if not row.get("hascustomer"):
        return ["거래처 등록"]
    if not _buyer_number_ok(row.get("businessno")):
        missing.append("사업자등록번호")
    if not str(row.get("ceoname") or "").strip():
        missing.append("대표자명")
    if not _email_ok(row.get("email")):
        missing.append("이메일")
    return missing


def _target_row(row: dict) -> dict:
    return {
        "receiptno": row["receiptno"],
        "receptdate": row["receptdate"].isoformat(),
        "customcode": str(row["customcode"] or "").strip(),
        "customname": row["customname"] or "",
        "itemtext": (row["firstname"] or "") + (f" 외 {row['linecnt'] - 1}건" if row["linecnt"] > 1 else ""),
        "supplyamt": _won(row["supplyamt"]),
        "vat": _won(row["vat"]),
        "totalamt": _won(row["supplyamt"]) + _won(row["vat"]),
        "returncnt": int(row["returncnt"]),
        "businessno": _digits(row["businessno"]),
        "ceoname": row["ceoname"] or "",
        "email": str(row["email"] or "").strip(),
        "missing": _customer_missing(row),
        "invoiceno": row["invoiceno"],
        "invoicestatus": row["status"],
        "invoicestatuslabel": _status_label(row["status"], row["invoicecreatedat"]) if row["invoiceno"] else "",
        "pending": row["pendingno"],   # 승인 대기 중인 요청 번호 (있으면 발행 불가)
    }


def list_targets(user: dict, date_from: date, date_to: date, q: str = "") -> dict:
    _require(user)
    if date_from > date_to:
        raise ValueError("시작일은 종료일보다 늦을 수 없습니다.")
    if (date_to - date_from).days > 92:
        raise ValueError("조회 기간은 3개월 이내로 해 주세요.")
    params = {"companyid": user["companyid"], "date_from": date_from, "date_to": date_to, "taxenv": bolta.env()}
    sql = TARGETS_SQL + " AND h.receptdate BETWEEN %(date_from)s AND %(date_to)s"
    keyword = str(q or "").strip()
    if keyword:
        sql += " AND (h.receiptno ILIKE %(q)s OR h.customname ILIKE %(q)s OR h.customcode ILIKE %(q)s)"
        params["q"] = f"%{keyword}%"
    sql += " ORDER BY h.receptdate, h.receiptno"
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(sql, params)
        names = [d[0] for d in cursor.description]
        rows = [_target_row(dict(zip(names, r))) for r in cursor.fetchall()]
    return {"items": rows}


# ── 품목 만들기 (DB 없이 계산 → 테스트하기 쉽게) ───────────────────
def _spec(line: dict) -> str:
    """규격 = '두께 × 폭 × 길이'. 12/06 결정: 길이가 0이면(코일 등) 길이를 빼고 '두께 × 폭'만. 두께 · 폭은 0이어도 그대로 적는다.
    치수가 하나도 없으면 빈 값. 화면은 이 문자열을 ' × ' 로 나눠 두께 · 폭 · 길이 칸에 보여 준다."""
    dims = [Decimal(str(v)) if v not in (None, "") else Decimal(0) for v in (line.get("thickness"), line.get("width"), line.get("length"))]
    if not any(dims):
        return ""
    if not dims[2]:
        dims = dims[:2]
    return _cut(" × ".join(f"{d.normalize():f}" for d in dims), 60)


def build_items(receipts: list[dict], write_date: date, taxtype: str) -> list[dict]:
    """receipts: [{receiptno, receptdate, lines:[{name, spec?, qty?, supplyamt, vat}], expenses:[…], returns:[…]}]
    → 볼타 items. 금액은 정수 원 (줄마다 원 미만 버림, 합계는 줄의 합).
    음수 줄이 있는 세금계산서는 볼타에서 '계약의 해제' 수정발행이 안 된다 (12/08) → 반품은 원래 품목 줄에서 빼고,
    그래도 음수 줄이 남으면 품목별 → 전표별 1줄 → 월 합계 1줄 순서로 더 묶는다. 합계 금액은 어느 방식이든 같다."""
    def item(day: date, name: str, supply, tax, spec: str = "", qty=None, description: str = "") -> dict:
        out = {"date": day.isoformat(), "name": _cut(name, 100) or "매출", "supplyCost": _won(supply), "tax": _won(tax)}
        if spec:
            out["specification"] = spec
        if qty is not None and Decimal(str(qty)) > 0:
            out["quantity"] = float(Decimal(str(qty)))
        if description:
            out["description"] = _cut(description, 100)
        return out

    def receipt_lines(receipt: dict) -> list[dict]:
        day = receipt["receptdate"]
        returned = {}
        for r in receipt.get("returns") or ():
            returned.setdefault(r["orglineno"], []).append(r)
        lines = []
        for l in receipt["lines"]:
            back = returned.pop(l.get("lineno"), ())
            qty = Decimal(str(l.get("qty") or 0)) - sum(Decimal(str(r.get("qty") or 0)) for r in back)
            lines.append(item(day, l["name"], _won(l["supplyamt"]) - sum(_won(r["supplyamt"]) for r in back),
                              _won(l["vat"]) - sum(_won(r["vat"]) for r in back), l.get("spec") or "", qty))
        lines += [item(day, e["name"], e["supplyamt"], e["vat"]) for e in receipt.get("expenses") or ()]
        lines += [item(day, f"반품 {r['name']}", -_won(r["supplyamt"]), -_won(r["vat"]), r.get("spec") or "")
                  for back in returned.values() for r in back]   # 원래 품목 줄을 못 찾은 반품 (정상 자료에는 없음) → 금액은 빠뜨리지 않는다
        return [line for line in lines if line["supplyCost"] or line["tax"]]

    def no_minus(lines: list[dict]) -> bool:
        return all(line["supplyCost"] >= 0 and line["tax"] >= 0 for line in lines)

    def totals(receipt: dict) -> tuple[int, int]:
        lines = receipt_lines(receipt)
        return sum(l["supplyCost"] for l in lines), sum(l["tax"] for l in lines)

    if len(receipts) == 1:
        lines = receipt_lines(receipts[0])
        if len(lines) <= MAX_ITEMS and no_minus(lines):
            return lines
    if len(receipts) <= MAX_ITEMS:
        result = []
        for receipt in receipts:
            supply, tax = totals(receipt)
            if not supply and not tax:
                continue
            names = [l["name"] for l in receipt["lines"]] or [e["name"] for e in receipt.get("expenses") or ()]
            name = (names[0] if names else "매출") + (f" 외 {len(names) - 1}건" if len(names) > 1 else "")
            result.append({"date": receipt["receptdate"].isoformat(), "name": _cut(name, 100), "supplyCost": supply,
                           "tax": tax, "description": _cut(f"전표 {receipt['receiptno']}", 100)})
        if len(receipts) == 1 or no_minus(result):
            return result
    supply = tax = 0
    for receipt in receipts:
        s, t = totals(receipt)
        supply, tax = supply + s, tax + t
    return [{"date": write_date.isoformat(), "name": f"{write_date.month}월 매출 합계 (전표 {len(receipts)}건)",
             "supplyCost": supply, "tax": tax}]


def check_amounts(items: list[dict], taxtype: str) -> tuple[int, int]:
    supply = sum(i["supplyCost"] for i in items)
    tax = sum(i["tax"] for i in items)
    if not items:
        raise ValueError("발행할 금액이 없습니다.")
    if supply <= 0:
        raise ValueError("공급가액 합계가 0원 이하입니다 (반품을 뺀 금액을 확인해 주세요).")
    if taxtype == "ZERO_RATE" and tax:
        raise ValueError("영세율 세금계산서는 세액이 0원이어야 합니다.")
    if tax < 0:
        raise ValueError("세액 합계가 0원보다 작습니다.")
    return supply, tax


def _load_receipts(cursor, companyid: str, receiptnos: list[str], lock: bool = True) -> list[dict]:
    cursor.execute(
        """SELECT receiptno, receptdate, btrim(customcode) FROM Outbound01t
            WHERE companyid = %s AND receiptno = ANY(%s) ORDER BY receiptno""" + (" FOR UPDATE" if lock else ""),
        (companyid, receiptnos),
    )
    receipts = {r[0]: {"receiptno": r[0], "receptdate": r[1], "customcode": r[2], "lines": [], "expenses": [], "returns": []}
                for r in cursor.fetchall()}
    receipts = dict(sorted(receipts.items(), key=lambda kv: (kv[1]["receptdate"], kv[0])))   # 품목 순서 = 매출일자 순
    missing = [no for no in receiptnos if no not in receipts]
    if missing:
        raise ValueError(f"매출전표를 찾을 수 없습니다: {', '.join(missing[:5])} (목록을 새로고침해 주세요)")
    cursor.execute(
        """SELECT receiptno, lineno, itemname, thickness, width, length, qty, supplyamt, vat FROM Outbound02t
            WHERE companyid = %s AND receiptno = ANY(%s) ORDER BY receiptno, lineno""",
        (companyid, receiptnos),
    )
    for no, lineno, name, thickness, width, length, qty, supply, vat in cursor.fetchall():
        line = {"lineno": lineno, "name": name, "thickness": thickness, "width": width, "length": length, "qty": qty, "supplyamt": supply or 0, "vat": vat or 0}
        line["spec"] = _spec(line)
        receipts[no]["lines"].append(line)
    cursor.execute(
        """SELECT receiptno, costname, supplyamt, vat FROM Outbound03t
            WHERE companyid = %s AND receiptno = ANY(%s) AND UPPER(COALESCE(purchaseyn, 'N')) <> 'Y'
            ORDER BY receiptno, lineno""",
        (companyid, receiptnos),
    )
    for no, name, supply, vat in cursor.fetchall():
        receipts[no]["expenses"].append({"name": name, "supplyamt": supply or 0, "vat": vat or 0})
    cursor.execute(
        """SELECT orgreceiptno, orglineno, itemname, thickness, width, length, qty, supplyamt, vat FROM outboundreturn02t
            WHERE companyid = %s AND orgreceiptno = ANY(%s) ORDER BY orgreceiptno, receiptno, lineno""",
        (companyid, receiptnos),
    )
    for no, orglineno, name, thickness, width, length, qty, supply, vat in cursor.fetchall():
        line = {"orglineno": orglineno, "name": name, "thickness": thickness, "width": width, "length": length, "qty": qty, "supplyamt": supply or 0, "vat": vat or 0}
        line["spec"] = _spec(line)
        receipts[no]["returns"].append(line)
    return list(receipts.values())


def preview(user: dict, payload: dict) -> dict:
    """발행 전 미리보기: 거래처마다 볼타로 보낼 품목 줄 (발행과 같은 build_items). 잠그거나 저장하지 않는다."""
    _require(user)
    write_date = _parse_date(payload.get("writedate"), "작성일자")
    taxtype = str(payload.get("taxtype") or "TAXABLE").upper()
    groups = payload.get("groups") or []
    if len(groups) > 100:
        raise ValueError("한 번에 거래처 100곳까지 미리볼 수 있습니다.")
    out = []
    with _db.connect() as connection, connection.cursor() as cursor:
        for group in groups:
            receiptnos = sorted({str(no or "").strip() for no in group.get("receiptnos") or () if str(no or "").strip()})[:MAX_RECEIPTS]
            if not receiptnos:
                continue
            receipts = _load_receipts(cursor, user["companyid"], receiptnos, lock=False)
            items = build_items(receipts, write_date, taxtype)
            # build_items 가 고른 방식: 전표별 줄에는 비고 '전표 …' 가 붙고, 여러 전표인데 비고가 없으면 월 합계
            mode = ("전표별 1줄" if any(str(i.get("description") or "").startswith("전표 ") for i in items)
                    else "월 합계 1줄" if len(receipts) > 1 else "품목별")
            out.append({"customcode": group.get("customcode"), "items": items, "mode": mode,
                        "supplyamt": sum(i["supplyCost"] for i in items), "vat": sum(i["tax"] for i in items)})
    return {"groups": out}


def _client_reference(companyid: str, invoiceno: str) -> str:
    """볼타 요청자 관리번호 — 한 번 쓴 값은 볼타에서 영원히 다시 못 쓴다. 계산서 번호만 쓰면 데이터를 지우거나 옮긴 뒤
    번호가 다시 시작될 때 '이미 접수된 요청'으로 거절되므로(12/06 실제 발생) 매번 임의 값을 섞는다. 끝은 계산서 번호."""
    return f"{companyid}-{secrets.token_hex(4)}-{invoiceno}"


def _next_invoiceno(cursor, companyid: str) -> str:
    """TX + 오늘(KST) + 5자리. 실패한 장도 지우지 않으므로 번호는 다시 쓰이지 않는다."""
    prefix = f"TX{_today():%Y%m%d}"
    cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"taxinvoice01t-sequence:{companyid}:{prefix}",))
    start = len(prefix) + 1
    cursor.execute(
        """SELECT COALESCE(MAX(substring(invoiceno FROM %s)::bigint), 0) FROM taxinvoice01t
            WHERE companyid = %s AND invoiceno LIKE %s AND substring(invoiceno FROM %s) ~ '^[0-9]{1,18}$'""",
        (start, companyid, prefix + "%", start),
    )
    return f"{prefix}{cursor.fetchone()[0] + 1:05d}"


def _party(company: dict, manager_email: str, manager_name: str) -> dict:
    manager = {"email": manager_email}
    if manager_name:
        manager["name"] = _cut(manager_name, 30)
    party = {
        "identificationNumber": _digits(company["businessno"]),
        "taxRegistrationId": None,
        "organizationName": _cut(company["companyname"], 70),
        "representativeName": _cut(company["ceoname"], 30),
        "manager": manager,
    }
    address = _cut(" ".join(x for x in (company["address1"], company["address2"]) if x), 150)
    if address:
        party["address"] = address
    if str(company["businesstype"] or "").strip():
        party["businessType"] = _cut(company["businesstype"], 100)   # 업태
    if str(company["industry"] or "").strip():
        party["businessItem"] = _cut(company["industry"], 100)       # 종목
    return party


def _supplied(customer: dict, emails: list[str]) -> dict:
    party = {
        "identificationNumber": _digits(customer["businessno"]),
        "taxRegistrationId": None,
        "organizationName": _cut(customer["customername"], 70),
        "representativeName": _cut(customer["ceoname"], 30),
        "managers": [{"email": email} for email in emails],
    }
    address = _cut(" ".join(x for x in (customer["address"], customer["address2"]) if x), 150)
    if address:
        party["address"] = address
    if str(customer["businesstype"] or "").strip():
        party["businessType"] = _cut(customer["businesstype"], 100)
    if str(customer["industry"] or "").strip():
        party["businessItem"] = _cut(customer["industry"], 100)
    return party


def _prepare(user: dict, company: dict, write_date: date, purpose: str, taxtype: str, group: dict) -> dict:
    """트랜잭션 1: 전표 잠금 → 검사 → SENDING 행 저장. 볼타에 보낼 본문과 번호를 돌려준다."""
    companyid = user["companyid"]
    receiptnos = sorted({str(no or "").strip() for no in group.get("receiptnos") or () if str(no or "").strip()})
    if not receiptnos:
        raise ValueError("매출전표를 골라 주세요.")
    if len(receiptnos) > MAX_RECEIPTS:
        raise ValueError(f"한 장에 매출전표는 {MAX_RECEIPTS}건까지 묶을 수 있습니다.")
    customcode = str(group.get("customcode") or "").strip()
    with _db.connect() as connection, connection.cursor() as cursor:
        # 매출 수정 · 삭제 · 반품과 같은 전표 잠금 (정렬 순서로 → 서로 기다리다 멈추지 않는다)
        for no in receiptnos:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"outbound:{companyid}:{no}",))
        receipts = _load_receipts(cursor, companyid, receiptnos)
        # 승인 대기 중인 요청(단가 수정 · 삭제 등)이 걸린 전표는 금액이 바뀔 수 있으니 발행하지 않는다
        cursor.execute(
            """SELECT ref_no, requestno FROM approval_request01t
                WHERE companyid = %s AND target = 'OUTBOUND' AND ref_no = ANY(%s) AND status IN ('PENDING', 'PROCESSING')
                ORDER BY createdat LIMIT 1""",
            (companyid, list(receiptnos)),
        )
        waiting = cursor.fetchone()
        if waiting:
            raise ValueError(f"매출전표 {josa(waiting[0], '은는')} 승인 대기 중인 요청({waiting[1]})이 있어 세금계산서를 발행할 수 없습니다. "
                             "요청이 처리된 뒤 다시 발행해 주세요.")
        if any(r["customcode"] != customcode for r in receipts):
            raise ValueError("한 장에는 같은 거래처의 매출전표만 묶을 수 있습니다.")
        months = {(r["receptdate"].year, r["receptdate"].month) for r in receipts}
        if months != {(write_date.year, write_date.month)}:
            raise ValueError("작성일자와 같은 달의 매출전표만 한 장으로 발행할 수 있습니다.")
        cursor.execute(
            f"""SELECT t.invoiceno, r.no FROM taxinvoice01t t, unnest(t.receiptnos) AS r(no)
                 WHERE t.companyid = %s AND t.receiptnos && %s::varchar[] AND r.no = ANY(%s) AND t.env = %s AND {ALIVE_CONDITION}
                 ORDER BY r.no LIMIT 1""",
            (companyid, receiptnos, receiptnos, bolta.env()),
        )
        taken = cursor.fetchone()
        if taken:
            raise ValueError(f"매출전표 {josa(taken[1], '은는')} 이미 세금계산서({taken[0]})에 들어 있습니다.")
        cursor.execute(
            """SELECT customercode, customername, businessno, ceoname, email, address, address2, businesstype, industry
                 FROM customer01t WHERE companyid = %s AND btrim(customercode) = %s LIMIT 1""",
            (companyid, customcode),
        )
        row = cursor.fetchone()
        if not row:
            raise ValueError("거래처를 찾을 수 없습니다. 거래처관리를 확인해 주세요.")
        customer = dict(zip(("customercode", "customername", "businessno", "ceoname", "email", "address", "address2",
                             "businesstype", "industry"), row))
        if not _digits(customer["businessno"]):
            raise ValueError(f"{customer['customername']}: 거래처관리에 사업자등록번호를 입력해 주세요.")
        if not _buyer_number_ok(customer["businessno"]):
            raise ValueError(f"{customer['customername']}: 사업자등록번호가 올바르지 않습니다. 거래처관리에서 번호를 확인해 주세요.")
        if not str(customer["ceoname"] or "").strip():
            raise ValueError(f"{customer['customername']}: 거래처관리에 대표자명을 입력해 주세요.")
        email = str(group.get("email") or customer["email"] or "").strip()
        email2 = str(group.get("email2") or "").strip()
        for value in [email] + ([email2] if email2 else []):
            if not _email_ok(value):
                raise ValueError(f"{customer['customername']}: 받는 사람 이메일을 확인해 주세요 ({value or '없음'}).")
        items = build_items(receipts, write_date, taxtype)
        supply, tax = check_amounts(items, taxtype)
        description = _cut(group.get("description"), 150)
        body = {
            "date": write_date.isoformat(),
            "purpose": purpose,
            "taxType": taxtype,
            "supplier": _party(company, company["manageremail"] or user.get("email") or "", user.get("username") or ""),
            "supplied": _supplied(customer, [email] + ([email2] if email2 and email2 != email else [])),
            "items": items,
        }
        if description:
            body["description"] = description
        invoiceno = _next_invoiceno(cursor, companyid)
        clientref = _client_reference(companyid, invoiceno)
        cursor.execute(
            """INSERT INTO taxinvoice01t (companyid, companyname, invoiceno, kind, writedate, purpose, taxtype,
                   customcode, customname, supplied_bizno, supplied_ceo, supplied_email, supplied_email2,
                   supplyamt, vat, totalamt, receiptnos, items, description, status, env, clientref, fee, cost, created_by)
               VALUES (%s, %s, %s, 'ISSUE', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'SENDING', %s, %s, %s, %s, %s)""",
            (companyid, user.get("companyname") or company["companyname"], invoiceno, write_date, purpose, taxtype,
             customcode, customer["customername"], _digits(customer["businessno"]), customer["ceoname"] or "", email,
             email2 if email2 != email else "", supply, tax, supply + tax, receiptnos, Json(items), description,
             bolta.env(), clientref, Prepaid.rates(cursor, companyid)["issue_fee"], BOLTA_COST, user.get("email")),
        )
        Prepaid.sync_invoice(cursor, companyid, invoiceno, user.get("email"), first=True)   # 잔액이 모자라면 ValueError → 행도 남지 않는다
    return {"invoiceno": invoiceno, "clientref": clientref, "body": body, "customname": customer["customername"],
            "supplyamt": supply, "vat": tax}


def _save_send_result(companyid: str, invoiceno: str, issuance_key: str | None, error: bolta.BoltaError | None,
                      actor: str | None) -> dict:
    """트랜잭션 2: 볼타 응답 저장. 응답을 못 받았으면(연결 실패 · 5xx) SENDING 그대로 → [상태 확인]."""
    with _db.connect() as connection, connection.cursor() as cursor:
        if issuance_key:
            cursor.execute(
                """UPDATE taxinvoice01t SET status = CASE WHEN status = 'SENDING' THEN 'REQUESTED' ELSE status END,
                          issuancekey = %s, errorcode = NULL, errormessage = NULL, updatedat = now(), updated_by = %s
                    WHERE companyid = %s AND invoiceno = %s""",
                (issuance_key, actor, companyid, invoiceno),
            )
            return {"status": "REQUESTED", "message": "발행 요청이 접수되었습니다. 국세청 처리 결과는 몇 분 안에 반영됩니다."}
        if error and error.status in SERVICE_ERROR_STATUS:
            logger.error("bolta refused by service state company=%s invoice=%s status=%s code=%s", companyid, invoiceno, error.status, error.code)
            message = ("요청이 많아 발행하지 못했습니다. 잠시 후 다시 발행해 주세요." if error.status == 429
                       else "세금계산서 서비스에 일시적인 문제가 있어 발행하지 못했습니다. 관리자에게 문의해 주세요.")
            _mark_failed(cursor, companyid, invoiceno, SERVICE_ERROR, message, actor)
            return {"status": "FAILED", "message": message}
        if error and not error.unknown_outcome:
            _mark_failed(cursor, companyid, invoiceno, error.code, error.message, actor)
            return {"status": "FAILED", "message": error.message or error.code}
        cursor.execute(
            """UPDATE taxinvoice01t SET errorcode = %s, errormessage = %s, updatedat = now(), updated_by = %s
                WHERE companyid = %s AND invoiceno = %s""",
            ((error.code if error else "") or "UNKNOWN", _cut(error.message if error else "", 500), actor, companyid, invoiceno),
        )
        return {"status": "SENDING", "message": "처리 결과를 아직 받지 못했습니다. 잠시 후 [상태 확인]을 눌러 주세요. 같은 건을 다시 발행하지 마세요."}


def _mark_failed(cursor, companyid: str, invoiceno: str, code: str, message: str, actor: str | None, only_unsent: bool = False) -> None:
    """only_unsent: '접수 안 됨' 판정용 — 그사이 [상태 확인] · 자동 확인이 볼타 키를 저장했으면(접수됨) 실패로 바꾸지 않는다.
    (안 그러면 접수된 장이 실패로 보여 같은 매출을 또 발행할 수 있다)"""
    cursor.execute(
        """UPDATE taxinvoice01t SET status = 'FAILED', errorcode = %s, errormessage = %s, updatedat = now(), updated_by = %s
            WHERE companyid = %s AND invoiceno = %s AND status <> 'ISSUED'"""
        + (" AND status = 'SENDING' AND issuancekey IS NULL" if only_unsent else "")
        + """
        RETURNING kind, orginvoiceno""",
        (_cut(code, 100) or "FAILED", _cut(message, 500), actor, companyid, invoiceno),
    )
    row = cursor.fetchone()
    if row and row[0] == "CANCEL":   # 수정발행이 실패하면 원 세금계산서는 그대로 살아 있다 → 다시 취소할 수 있게
        cursor.execute(
            "UPDATE taxinvoice01t SET cancelno = NULL, updatedat = now() WHERE companyid = %s AND invoiceno = %s AND cancelno = %s",
            (companyid, row[1], invoiceno),
        )
    if row:
        Prepaid.sync_invoice(cursor, companyid, invoiceno, actor)   # 볼타가 접수하지 않은 건이면 충전금을 되돌린다 (접수된 건은 그대로)


def _ready_company(user: dict, cursor) -> dict:
    if not bolta.configured():
        raise ValueError("세금계산서 연동이 설정되지 않았습니다. 관리자에게 문의해 주세요.")
    company = _company(cursor, user["companyid"])
    missing = _supplier_missing(company)
    if missing:
        raise ValueError("회사 정보에 " + josa(" · ".join(missing), "이가") + " 없습니다. 회사정보에서 먼저 입력해 주세요.")
    state = _issuer_state(company)
    if not state["registered"] or not state["cert_ok"]:
        raise ValueError("공동인증서가 등록되지 않았거나 만료되었습니다. 위의 [인증서 등록]을 먼저 해 주세요.")
    if not _email_ok(company["manageremail"] or user.get("email")):
        raise ValueError("공급자 담당자 이메일을 입력해 주세요.")
    return company


def _check_deadline(write_date: date) -> None:
    if write_date > _today():
        raise ValueError("작성일자는 오늘 이후로 할 수 없습니다.")
    try:
        due = bolta.issue_due_date(write_date.isoformat())
    except bolta.BoltaError:
        return   # 마감일 조회만 실패하면 발행 요청에서 볼타가 다시 검사한다
    if due and _today().isoformat() > due:
        raise ValueError(f"작성일자 {write_date:%Y-%m-%d}의 발행 마감일({due})이 지났습니다.")


def issue(user: dict, payload: dict) -> dict:
    """거래처별로 1장씩 보낸다. 한 거래처가 실패해도 나머지는 그대로 보낸다."""
    _require(user)
    write_date = _parse_date(payload.get("writedate"), "작성일자")
    purpose = str(payload.get("purpose") or "CLAIM").upper()
    taxtype = str(payload.get("taxtype") or "TAXABLE").upper()
    if purpose not in ("RECEIPT", "CLAIM"):
        raise ValueError("영수 · 청구 중에서 골라 주세요.")
    if taxtype != "TAXABLE":   # 12/06: 매출이 항상 부가세 10%로 저장되므로 영세율은 받지 않는다
        raise ValueError("지금은 과세 세금계산서만 발행할 수 있습니다.")
    groups = payload.get("groups") or []
    if not groups:
        raise ValueError("발행할 매출전표를 골라 주세요.")
    if len(groups) > 100:
        raise ValueError("한 번에 거래처 100곳까지 발행할 수 있습니다.")
    with _db.connect() as connection, connection.cursor() as cursor:
        company = _ready_company(user, cursor)
    _check_deadline(write_date)

    _recheck_late(user["companyid"], groups, user.get("email"))
    results = []
    for group in groups:
        try:
            prepared = _prepare(user, company, write_date, purpose, taxtype, group)
        except ValueError as error:
            results.append({"customcode": group.get("customcode"), "status": "FAILED", "message": str(error)})
            continue
        key, failure = None, None
        try:
            key = bolta.issue(prepared["body"], prepared["clientref"])
        except bolta.BoltaError as error:
            failure = error
            logger.warning("bolta issue failed %s %s: %s %s (trace %s)", user["companyid"], prepared["invoiceno"],
                           error.status, error.code, error.trace_id)
        saved = _save_send_result(user["companyid"], prepared["invoiceno"], key, failure, user.get("email"))
        results.append({"customcode": group.get("customcode"), "customname": prepared["customname"],
                        "invoiceno": prepared["invoiceno"], "supplyamt": prepared["supplyamt"], "vat": prepared["vat"], **saved})
    return {"results": results}


# ── 발행 내역 · 상태 확인 · 수정발행 ───────────────────────────────
LIST_COLUMNS = """invoiceno, kind, orginvoiceno, cancelno, writedate, purpose, taxtype, customcode, customname, supplied_bizno,
                  supplied_email, supplied_email2, supplyamt, vat, totalamt, receiptnos, items, description, status, env,
                  issuancekey, ntsno, invoiceurl, errorcode, errormessage, issuedat, fee, createdat, created_by,
                  (SELECT c.status FROM taxinvoice01t c
                    WHERE c.companyid = taxinvoice01t.companyid AND c.invoiceno = taxinvoice01t.cancelno) AS cancelstatus,
                  (SELECT MIN(d.invoiceno) FROM taxinvoice01t d
                    WHERE d.companyid = taxinvoice01t.companyid AND d.env = taxinvoice01t.env AND d.invoiceno <> taxinvoice01t.invoiceno
                      AND d.receiptnos && taxinvoice01t.receiptnos AND taxinvoice01t.kind = 'ISSUE' AND taxinvoice01t.status <> 'FAILED'
                      AND NOT EXISTS (SELECT 1 FROM taxinvoice01t x WHERE x.companyid = taxinvoice01t.companyid
                                         AND x.invoiceno = taxinvoice01t.cancelno AND x.status = 'ISSUED')
                      AND d.kind = 'ISSUE' AND d.status <> 'FAILED'
                      AND NOT EXISTS (SELECT 1 FROM taxinvoice01t x WHERE x.companyid = d.companyid
                                         AND x.invoiceno = d.cancelno AND x.status = 'ISSUED')) AS duplicateof"""
# duplicateof: 같은 매출이 살아 있는 계산서 두 장에 들어 있음 (실패 처리한 장이 뒤늦게 발행완료된 뒤 다시 발행한 경우, 12/12).
#   평소에는 발행 때 막혀 생기지 않는다. 한 장을 수정발행(취소)하면 사라진다.


def _invoice_row(row: dict) -> dict:
    out = {**row}
    for key in ("writedate", "issuedat", "createdat"):
        if out.get(key):
            out[key] = out[key].isoformat()
    out["statuslabel"] = _status_label(row["status"], row["createdat"])
    # 상태는 그 장의 발행 결과(성공 · 실패)만. 취소 여부는 구분 칸(수정발행 장)과 상세의 '수정발행' 줄로 본다.
    out["canceled"] = row["kind"] == "ISSUE" and bool(row.get("cancelno")) and row.get("cancelstatus") == "ISSUED"
    out["receiptnos"] = list(row["receiptnos"] or [])
    if out.get("errormessage") or row["status"] == "FAILED":   # 예전에 저장된 시스템 문구도 읽기 쉬운 문장으로
        out["errormessage"] = bolta.clean_message(out.get("errormessage"))
    out["cancelable"] = row["kind"] == "ISSUE" and row["status"] == "ISSUED" and not row["cancelno"]
    out["checkable"] = row["status"] in ("SENDING", "REQUESTED") or _late_watch(row)
    out["failable"] = _failable(row)   # 하루 넘게 결과가 없는 건 → [실패 처리]
    return out


def list_invoices(user: dict, date_from: date, date_to: date, q: str = "") -> dict:
    _require(user)
    if date_from > date_to:
        raise ValueError("시작일은 종료일보다 늦을 수 없습니다.")
    params = {"companyid": user["companyid"], "date_from": date_from, "date_to": date_to}
    sql = f"SELECT {LIST_COLUMNS} FROM taxinvoice01t WHERE companyid = %(companyid)s AND writedate BETWEEN %(date_from)s AND %(date_to)s"
    keyword = str(q or "").strip()
    if keyword:
        sql += """ AND (invoiceno ILIKE %(q)s OR customname ILIKE %(q)s OR customcode ILIKE %(q)s OR ntsno ILIKE %(q)s
                        OR array_to_string(receiptnos, ' ') ILIKE %(q)s)"""
        params["q"] = f"%{keyword}%"
    sql += f" ORDER BY writedate DESC, invoiceno DESC LIMIT {LIST_LIMIT + 1}"   # 한 건 더 읽어 잘렸는지 안다
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(sql, params)
        names = [d[0] for d in cursor.description]
        fetched = cursor.fetchall()
    rows = [_invoice_row(dict(zip(names, r))) for r in fetched[:LIST_LIMIT]]
    return {"items": rows, "truncated": len(fetched) > LIST_LIMIT, "limit": LIST_LIMIT}


def _get(cursor, companyid: str, invoiceno: str, lock: bool = False) -> dict:
    cursor.execute(f"SELECT {LIST_COLUMNS} FROM taxinvoice01t WHERE companyid = %s AND invoiceno = %s" + (" FOR UPDATE" if lock else ""),
                   (companyid, invoiceno))
    row = cursor.fetchone()
    if not row:
        raise LookupError("세금계산서를 찾을 수 없습니다.")
    return dict(zip([d[0] for d in cursor.description], row))


def _late_watch(row: dict) -> bool:
    """[실패 처리]했지만 볼타에는 접수됐던 건: 8일 안이면 계속 묻는다 (뒤늦게 발행될 수 있음)."""
    return (row["status"] == "FAILED" and row.get("errorcode") == MANUAL_FAILED and bool(row.get("issuancekey"))
            and bool(row.get("createdat")) and _now() - row["createdat"] < LATE_WATCH_FOR)


def _recheck_late(companyid: str, groups: list, actor: str | None) -> None:
    """다시 발행하기 직전: 같은 매출의 '실패 처리했지만 볼타에 접수됐던' 장(8일 안)을 볼타에 한 번 더 묻는다.
    그사이 발행완료됐으면 그 장이 살아나 _prepare 가 '이미 세금계산서에 들어 있습니다'로 막는다 → 같은 매출 두 장 발행을 줄인다 (12/12).
    볼타가 답하지 않으면 그대로 진행한다 (발행을 막지 않음 · 뒤늦게 발행되면 목록에 '중복 발행'으로 보인다)."""
    receiptnos = sorted({str(no or "").strip() for group in groups for no in (group.get("receiptnos") or ()) if str(no or "").strip()})
    if not receiptnos:
        return
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT invoiceno FROM taxinvoice01t
                WHERE companyid = %s AND env = %s AND kind = 'ISSUE' AND status = 'FAILED' AND errorcode = %s AND issuancekey IS NOT NULL
                  AND createdat > now() - %s AND receiptnos && %s::varchar[]
                ORDER BY invoiceno LIMIT 20""",
            (companyid, bolta.env(), MANUAL_FAILED, LATE_WATCH_FOR, receiptnos),
        )
        late = [r[0] for r in cursor.fetchall()]
    for invoiceno in late:
        try:
            _check(companyid, invoiceno, actor)
        except Exception:  # noqa: BLE001 — 확인을 못 해도 발행은 진행 (위 설명)
            logger.warning("late-watch recheck failed company=%s invoice=%s", companyid, invoiceno, exc_info=True)


def _apply_issued(companyid: str, invoiceno: str, detail: dict, url: str | None = None, actor: str | None = None) -> None:
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """UPDATE taxinvoice01t SET status = 'ISSUED', ntsno = COALESCE(%s, ntsno), invoiceurl = COALESCE(%s, invoiceurl),
                      issuedat = COALESCE(issuedat, %s, now()), errorcode = NULL, errormessage = NULL, updatedat = now(),
                      updated_by = COALESCE(%s, updated_by)
                WHERE companyid = %s AND invoiceno = %s
                RETURNING kind, orginvoiceno""",
            (detail.get("ntsTransactionId") or None, url or None, _parse_dt(detail.get("issuedAt")), actor, companyid, invoiceno),
        )
        row = cursor.fetchone()
        if row and row[0] == "CANCEL":   # 실패 처리로 풀었던 원 세금계산서의 수정발행 연결을 되살린다 (그사이 다른 수정발행이 없을 때만)
            cursor.execute("UPDATE taxinvoice01t SET cancelno = %s, updatedat = now() WHERE companyid = %s AND invoiceno = %s AND cancelno IS NULL",
                           (invoiceno, companyid, row[1]))
        Prepaid.sync_invoice(cursor, companyid, invoiceno, actor)   # 실패로 되돌렸던 건이 뒤늦게 발행완료되면 다시 뺀다
        if row and row[0] == "ISSUE":   # 실패 처리 뒤 같은 매출을 다시 발행했는데 이 장이 뒤늦게 발행완료 → 두 장 (목록 · 상세에 '중복 발행')
            duplicate = _get(cursor, companyid, invoiceno).get("duplicateof")
            if duplicate:
                logger.error("tax invoice duplicated by late issue company=%s invoice=%s other=%s", companyid, invoiceno, duplicate)


def _check(companyid: str, invoiceno: str, actor: str | None) -> None:
    """볼타에 결과를 묻는다: SENDING → 요청자 관리번호로 접수 확인, REQUESTED → 발행완료(국세청 승인번호) 확인.
    [상태 확인] 버튼과 서버 자동 확인이 같이 쓴다. 볼타 400(아직 없음 · 발행 전)은 조용히 넘기고, 그 밖의 오류는 그대로 올린다."""
    with _db.connect() as connection, connection.cursor() as cursor:
        row = _get(cursor, companyid, invoiceno)
        # 요청자 관리번호는 발행할 때 저장한 값을 그대로 쓴다 (임의 값이 섞여 있어 다시 만들 수 없다)
        cursor.execute("SELECT clientref FROM taxinvoice01t WHERE companyid = %s AND invoiceno = %s", (companyid, invoiceno))
        clientref = cursor.fetchone()[0]
    if row["env"] != bolta.env():
        raise ValueError("이 세금계산서는 지금 처리할 수 없습니다. 관리자에게 문의해 주세요.")
    try:
        if row["status"] == "SENDING":
            try:
                found = bolta.status_by_reference(clientref)
            except bolta.BoltaError as error:
                if error.status == 400 and _now() - row["createdat"] > SENDING_GRACE:
                    with _db.connect() as connection, connection.cursor() as cursor:
                        _mark_failed(cursor, companyid, invoiceno, "NOT_RECEIVED", "발행 요청이 접수되지 않았습니다. 다시 발행해 주세요.", actor,
                                     only_unsent=True)
                raise
            if found.get("issuanceKey"):
                _save_send_result(companyid, invoiceno, str(found["issuanceKey"]), None, actor)
                row["issuancekey"] = str(found["issuanceKey"])
                row["status"] = "REQUESTED"
        if (row["status"] == "REQUESTED" or _late_watch(row)) and row["issuancekey"]:
            try:
                detail = bolta.retrieve(row["issuancekey"])
            except bolta.BoltaError as error:
                if error.unknown_outcome:
                    raise
                detail = None   # 아직 발행 전 (국세청 전송 중)
            if detail and detail.get("ntsTransactionId"):
                _apply_issued(companyid, invoiceno, detail, actor=actor)
    except bolta.BoltaError as error:
        if error.status != 400:
            raise


def refresh(user: dict, invoiceno: str) -> dict:
    """[상태 확인] 버튼: 웹훅 · 자동 확인을 기다리지 않고 지금 바로 묻는다."""
    _require(user)
    companyid = user["companyid"]
    try:
        _check(companyid, invoiceno, user.get("email"))
    except bolta.BoltaError as error:
        logger.warning("bolta status check failed company=%s invoice=%s status=%s code=%s", companyid, invoiceno, error.status, error.code)
        raise ValueError("세금계산서 상태를 확인하지 못했습니다. 잠시 뒤 [상태 확인]을 다시 눌러 주세요.") from error
    with _db.connect() as connection, connection.cursor() as cursor:
        return _invoice_row(_get(cursor, companyid, invoiceno))


def auto_check_once() -> int:
    """접수 · 확인 필요 건 (발행 1분 뒤 ~ 하루) + 실패 처리했지만 볼타에 접수됐던 건 (8일 안) 을 볼타에 묻는다. 물어본 건수를 돌려준다."""
    if not bolta.configured():
        return 0
    with _db.connect() as connection, connection.cursor() as cursor:
        # 서버 워커가 여러 개면 같은 때에 모두 돈다 → 이번 차례는 한 워커만 (잠금은 트랜잭션이 끝나면 풀린다)
        cursor.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('taxinvoice:auto-check', 0))")
        if not cursor.fetchone()[0]:
            return 0
        cursor.execute(
            """SELECT companyid, invoiceno FROM taxinvoice01t
                WHERE env = %s AND ((status IN ('SENDING', 'REQUESTED') AND createdat <= now() - %s AND createdat > now() - %s)
                                    OR (status = 'FAILED' AND errorcode = %s AND issuancekey IS NOT NULL AND createdat > now() - %s))
                ORDER BY createdat LIMIT %s""",
            (bolta.env(), AUTO_CHECK_AFTER, AUTO_CHECK_FOR, MANUAL_FAILED, LATE_WATCH_FOR, AUTO_CHECK_BATCH),
        )
        rows = cursor.fetchall()
    for companyid, invoiceno in rows:
        try:
            _check(companyid, invoiceno, AUTO_ACTOR)
        except Exception:  # noqa: BLE001 — 한 건이 실패해도 나머지는 계속, 다음 차례에 다시 묻는다
            logger.info("tax invoice auto check failed company=%s invoice=%s", companyid, invoiceno, exc_info=True)
    return len(rows)


# ── 결과 미확인 건 실패 처리 (12/06 A안 · 1번: 고객사 담당자가 자기 회사 건을 직접) ─────────
# 볼타 조회로는 국세청 '실패'를 알 수 없고 실패 웹훅은 보류 중이라, 결과가 끝내 안 오는 건은 매출이 계속 잠긴다.
# 하루가 지나도 결과가 없는 건('확인 필요')에만 [실패 처리]를 연다. 운영 키는 보통 10분 안에 결과가 나오므로
# 하루를 기다리면 실제로 발행된 건을 실패로 바꿀 위험이 매우 낮고, 누르기 직전에 볼타에 한 번 더 묻는다.
FAILABLE_AFTER = AUTO_CHECK_FOR           # 하루 — 자동 확인이 멈추고 '확인 필요'로 보이는 때와 같다


def _failable(row: dict) -> bool:
    return row["status"] in ("SENDING", "REQUESTED") and bool(row.get("createdat")) and _now() - row["createdat"] > FAILABLE_AFTER


def force_fail(user: dict, invoiceno: str) -> dict:
    """볼타에 한 번 더 물어본 뒤에도 결과가 없을 때만 실패로 바꾼다 → 매출 잠금이 풀리고 다시 발행할 수 있다.
    이용료 (12/12): 볼타가 접수했던 건(MANUAL_FAILED)은 그대로 받고, 접수되지 않은 건(NOT_RECEIVED)은 되돌린다."""
    _require(user)
    companyid = user["companyid"]
    with _db.connect() as connection, connection.cursor() as cursor:
        row = _get(cursor, companyid, invoiceno)
    if row["status"] == "FAILED":
        return _invoice_row(row)
    if not _failable(row):
        raise ValueError("발행 요청 후 하루가 지나도 결과가 없는 세금계산서만 실패 처리할 수 있습니다.")
    try:
        _check(companyid, invoiceno, user.get("email"))    # 그사이 발행됐으면 성공으로 바뀐다
    except bolta.BoltaError as error:
        logger.warning("force fail pre-check failed company=%s invoice=%s status=%s", companyid, invoiceno, error.status)
        raise ValueError("발행 결과를 다시 확인하지 못해 실패 처리하지 않았습니다. 잠시 후 다시 시도해 주세요.") from error
    with _db.connect() as connection, connection.cursor() as cursor:
        row = _get(cursor, companyid, invoiceno, lock=True)
        if row["status"] == "ISSUED":
            raise ValueError("국세청 발행이 완료된 것으로 확인되어 실패 처리하지 않았습니다.")
        if row["status"] == "FAILED":
            return _invoice_row(row)
        code = MANUAL_FAILED if row["issuancekey"] else "NOT_RECEIVED"   # 접수된 건은 이용료 유지 · 접수 안 된 건은 되돌림 (Prepaid.billable_invoice)
        _mark_failed(cursor, companyid, invoiceno, code, "결과가 오지 않아 실패로 처리했습니다.", user.get("email"))
        logger.warning("tax invoice force-failed company=%s invoice=%s code=%s by=%s", companyid, invoiceno, code, user.get("email"))
        return _invoice_row(_get(cursor, companyid, invoiceno))


def _auto_check_loop() -> None:
    while True:
        time.sleep(AUTO_CHECK_EVERY)
        try:
            count = auto_check_once()
            if count:
                logger.info("tax invoice auto check: %s invoices", count)
        except Exception:  # noqa: BLE001 — DB 연결 등이 잠깐 안 돼도 다음 차례에 다시
            logger.exception("tax invoice auto check failed")


def start_auto_check() -> None:
    """서버 시작 때 한 번 부른다 (main.py). 여러 번 불러도 한 번만 돈다."""
    global _auto_started
    with _auto_lock:
        if _auto_started:
            return
        _auto_started = True
    threading.Thread(target=_auto_check_loop, name="tax-invoice-auto-check", daemon=True).start()


def cancel(user: dict, invoiceno: str, write_date_value) -> dict:
    """발행완료된 정발행을 '계약의 해제' 수정세금계산서(음수 전액)로 취소한다."""
    _require(user)
    companyid = user["companyid"]
    write_date = _parse_date(write_date_value, "수정발행 작성일자")
    if write_date > _today():
        raise ValueError("수정발행 작성일자는 오늘 이후로 할 수 없습니다.")
    with _db.connect() as connection, connection.cursor() as cursor:
        _ready_company(user, cursor)
        original = _get(cursor, companyid, invoiceno, lock=True)
        if original["kind"] != "ISSUE" or original["status"] != "ISSUED":
            raise ValueError("발행이 완료된 정발행 세금계산서만 수정발행할 수 있습니다.")
        if original["cancelno"]:
            raise ValueError(f"이미 수정발행({original['cancelno']})이 있습니다.")
        if original["env"] != bolta.env():
            raise ValueError("이 세금계산서는 지금 처리할 수 없습니다. 관리자에게 문의해 주세요.")
        if write_date.isoformat() < original["writedate"].isoformat():
            raise ValueError("수정발행 작성일자는 원 세금계산서 작성일자보다 빠를 수 없습니다.")
        cancelno = _next_invoiceno(cursor, companyid)
        clientref = _client_reference(companyid, cancelno)
        cursor.execute(
            """INSERT INTO taxinvoice01t (companyid, companyname, invoiceno, kind, orginvoiceno, writedate, purpose, taxtype,
                   customcode, customname, supplied_bizno, supplied_ceo, supplied_email, supplied_email2,
                   supplyamt, vat, totalamt, receiptnos, items, description, status, env, clientref, fee, cost, created_by)
               SELECT companyid, companyname, %s, 'CANCEL', invoiceno, %s, purpose, taxtype,
                      customcode, customname, supplied_bizno, supplied_ceo, supplied_email, supplied_email2,
                      -supplyamt, -vat, -totalamt, receiptnos, '[]'::jsonb, '계약의 해제', 'SENDING', env, %s, %s, %s, %s
                 FROM taxinvoice01t WHERE companyid = %s AND invoiceno = %s""",
            (cancelno, write_date, clientref, Prepaid.rates(cursor, companyid)["amend_fee"], BOLTA_COST, user.get("email"), companyid, invoiceno),
        )
        cursor.execute("UPDATE taxinvoice01t SET cancelno = %s, updatedat = now(), updated_by = %s WHERE companyid = %s AND invoiceno = %s",
                       (cancelno, user.get("email"), companyid, invoiceno))
        Prepaid.sync_invoice(cursor, companyid, cancelno, user.get("email"), first=True)   # 수정발행은 잔액이 모자라도 막지 않는다
        issuance_key = original["issuancekey"]
    key, failure = None, None
    try:
        key = bolta.amend_termination(issuance_key, write_date.isoformat(), clientref)
    except bolta.BoltaError as error:
        failure = error
    saved = _save_send_result(companyid, cancelno, key, failure, user.get("email"))
    if saved["status"] == "FAILED":
        raise ValueError(f"수정발행 실패: {saved['message']}")
    return {"invoiceno": cancelno, **saved}


# ── 볼타 웹훅 (로그인 없음 · 서명으로 확인) ────────────────────────
def handle_webhook(headers: dict, body: bytes) -> tuple[int, dict]:
    if not bolta.verify_webhook(headers, body):
        return 400, {"detail": "invalid signature"}
    try:
        event = json.loads(body.decode("utf-8"))
    except ValueError:
        return 400, {"detail": "invalid body"}
    event_type = str(event.get("eventType") or "")
    data = event.get("data") or {}
    key = str(data.get("issuanceKey") or "")
    if event_type not in ("TAX_INVOICE_ISSUANCE_SUCCESS", "TAX_INVOICE_ISSUANCE_FAILURE"):
        return 200, {"ignored": event_type}
    if not key:
        return 400, {"detail": "missing issuanceKey"}
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT companyid, invoiceno, status FROM taxinvoice01t WHERE issuancekey = %s FOR UPDATE", (key,))
        row = cursor.fetchone()
        if not row:
            return 404, {"detail": "unknown issuanceKey"}   # 접수 응답 저장보다 웹훅이 먼저 오면 볼타가 1분 뒤 다시 보낸다
        companyid, invoiceno, status = row
        if status == "ISSUED":
            return 200, {"ok": True, "duplicate": True}     # 같은 웹훅이 다시 오거나 순서가 바뀌어도 발행완료는 그대로
        if event_type == "TAX_INVOICE_ISSUANCE_FAILURE":
            cause = data.get("cause") or {}
            _mark_failed(cursor, companyid, invoiceno, str(cause.get("code") or ""), bolta.clean_message(cause.get("message")) or "국세청 발행에 실패했습니다.", "bolta-webhook")
            return 200, {"ok": True}
        cursor.execute(
            """UPDATE taxinvoice01t SET status = 'ISSUED', invoiceurl = %s, issuedat = now(), errorcode = NULL, errormessage = NULL,
                      updatedat = now(), updated_by = 'bolta-webhook'
                WHERE companyid = %s AND invoiceno = %s""",
            (_cut(data.get("taxInvoiceUrl"), 500) or None, companyid, invoiceno),
        )
        Prepaid.sync_invoice(cursor, companyid, invoiceno, "bolta-webhook")
    try:   # 국세청 승인번호 (실패해도 웹훅은 성공으로 답하고, [상태 확인]이 나중에 채운다)
        detail = bolta.retrieve(key)
        _apply_issued(companyid, invoiceno, detail)
    except Exception:  # noqa: BLE001
        logger.info("bolta retrieve after webhook failed for %s", invoiceno, exc_info=True)
    return 200, {"ok": True}


# ── 이용료 ─────────────────────────────────────────────────────────
def usage(user: dict, ym: str) -> dict:
    """그달 우리 회사의 이용료. 어느 회사든 자기 회사 것만 본다.
    12/12 결정: 돈이 빠진 날(차감일)의 달로 센다 — 충전금현황 · 충전금관리 · 이용현황과 같은 달 · 같은 금액.
      고객사: 충전금 장부 그대로 (TaxInvoiceUsage.ledger_stats). 발행 요청 때 빠진 결과 대기 건도 들어가고(pending 으로 따로 알림),
              볼타가 접수한 뒤 실패한 건은 이용료를 받고(failed, 건수에 포함), 볼타가 접수하지 않은 실패는 되돌린 달에서 빠진다 (12/12).
      모스코 · 모스코 사업장: 장부가 없으므로(차감 안 함) 발행 요청한 날(createdat)의 달 · 발행완료 + 볼타 접수 뒤 실패.
              fee 는 그 건들의 단가 합 (표시용 — 실제로 빠지지는 않음).
    count = 정발행 + 수정발행 + 실패 (이용료를 받는 건수).
    작성일자로 보는 발행 내역 탭과는 월말 작성 · 다음 달 발행 건만큼 달이 다를 수 있다."""
    _require(user)
    try:
        year, month = (int(x) for x in str(ym or "").split("-"))
        first = date(year, month, 1)
    except ValueError as error:
        raise ValueError("조회월을 확인해 주세요 (예: 2026-11).") from error
    nxt = date(year + (month == 12), 1 if month == 12 else month + 1, 1)
    companyid = user["companyid"]
    with _db.connect() as connection, connection.cursor() as cursor:
        if Prepaid.rates(cursor, companyid)["prepaid"]:
            rows = TaxInvoiceUsage.ledger_stats(cursor, first, nxt, companyid)
            issued, canceled, failed, pending, fee = (sum(int(r[i]) for r in rows) for i in range(2, 7))
        else:
            cursor.execute(
                """SELECT COUNT(*) FILTER (WHERE t.status = 'ISSUED' AND t.kind = 'ISSUE'),
                          COUNT(*) FILTER (WHERE t.status = 'ISSUED' AND t.kind = 'CANCEL'),
                          COUNT(*) FILTER (WHERE """ + Prepaid.CHARGED_FAIL_SQL + """), COALESCE(SUM(t.fee), 0)
                     FROM taxinvoice01t t
                    WHERE t.companyid = %s
                      AND (t.status = 'ISSUED' OR """ + Prepaid.CHARGED_FAIL_SQL + """)
                      AND t.createdat >= (%s::date::timestamp AT TIME ZONE 'Asia/Seoul') AND t.createdat < (%s::date::timestamp AT TIME ZONE 'Asia/Seoul')""",
                (companyid, first, nxt),
            )
            issued, canceled, failed, fee = (int(x) for x in cursor.fetchone())
            pending = 0
    return {"ym": f"{year:04d}-{month:02d}", "issued": issued, "canceled": canceled, "failed": failed, "pending": pending,
            "count": issued + canceled + failed, "fee": fee}
