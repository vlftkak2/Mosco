"""전자세금계산서 발행 (메뉴: 자금 › 세금계산서 발행 TAX_INVOICE) — 볼타 API 대리 정발행.

구조: 모스코가 볼타 API 키 1개로 연동하고, 고객사마다 볼타 '발급자'로 등록한다.
  고객사 담당자가 볼타 화면에서 자기 공동인증서를 직접 등록하면, 모스코가 고객사 명의로 정발행한다.
  볼타 포인트는 모스코 계정에서만 차감되고, 고객사에는 발행완료 1장당 FEE_PER_INVOICE 원(부가세 별도)을 따로 청구한다.

테이블: taxinvoice01t (한 행 = 볼타로 보낸 세금계산서 1장) + company01t.tax_* (발급자 ID · 인증서 만료일 · 담당자 이메일)

흐름
  0) 발행 준비 : 공급자(회사) 정보 확인 → [인증서 등록] = 발급자 등록(처음 한 번) + 볼타 인증서 등록 화면(5분 유효)
                 → 등록 창이 닫히면 /cert/check 가 30초 안에 결과(0000 = 성공)와 만료일을 가져온다.
  1) 발행     : 매출전표를 고르면 거래처마다 1장 (같은 달 전표만). 전표 1장이고 줄이 16개 이하면 품목별,
                 아니면 전표별 1줄 (전표가 16장을 넘으면 'n월 매출 합계' 1줄). 반품은 원 매출에서 뺀다.
                 ① DB에 SENDING 으로 먼저 남기고(번호 · 요청자 관리번호 확정) ② 볼타 호출 ③ 결과 저장.
                 응답을 못 받으면 SENDING 으로 두고, [상태 확인]이 요청자 관리번호로 접수 여부를 조회한다 (같은 요청을 다시 보내지 않는다).
  2) 결과     : 볼타 웹훅(발행 성공 · 실패) 또는 [상태 확인] → ISSUED(국세청 승인번호) / FAILED(사유)
  3) 취소발행 : 발행완료된 장을 '계약의 해제' 수정세금계산서로 상계한다. 취소가 발행완료되면 원 매출전표를 다시 고칠 수 있다.

매출 보호: 살아 있는 세금계산서에 들어간 매출전표는 수정 · 삭제 · 단가 변경 · 매출반품 등록 · 삭제가 막힌다 (guard.py).
회사 분리: 모든 조회 · 저장은 로그인한 사용자의 companyid 로만 한다. 이용료 집계만 모스코 MASTER 가 전체 회사를 본다.
"""
import json
import logging
import re
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from psycopg2.extras import Json

import db as _db
import security
from services.taxinvoice import bolta
from validation_messages import josa
from services.taxinvoice.guard import ALIVE_CONDITION

logger = logging.getLogger(__name__)

KST = ZoneInfo("Asia/Seoul")
MENU = "TAX_INVOICE"
FEE_PER_INVOICE = 100     # 고객사 이용료 (발행완료 1장당, 원, 부가세 별도)
BOLTA_COST = 90           # 볼타 정발행 · 수정발행 단가 (1장당, 원, 부가세 별도) — 참고용으로 행에 남긴다
MAX_ITEMS = 16            # 볼타 품목 최대 줄 수
MAX_RECEIPTS = 500        # 한 장에 묶을 수 있는 매출전표 수 (화면 실수 방지)
SENDING_GRACE = timedelta(minutes=2)   # 이 시간이 지나도 볼타에 없으면 '접수 안 됨'으로 본다
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
STATUS_LABELS = {"SENDING": "전송중", "REQUESTED": "접수", "ISSUED": "발행완료", "FAILED": "실패"}


def _now() -> datetime:
    return datetime.now(KST)


def _today() -> date:
    return _now().date()


def _require(user: dict) -> None:
    if not ((user.get("companyid") == "001" and user.get("authority") == "MASTER") or MENU in (user.get("menuids") or ())):
        raise PermissionError("세금계산서 발행 권한이 없습니다.")


def _is_platform(user: dict) -> bool:
    """이용료(고객사 청구)는 모스코 · 모스코 사업장만 본다 — 모스코 전용 메뉴와 같은 기준 (security.is_platform_side)."""
    return security.is_platform_side(user)


def _digits(value) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _won(value) -> int:
    """금액(원, 소수 2자리까지 저장)을 정수 원으로 (반올림)."""
    return int(Decimal(str(value or 0)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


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
        cursor.execute(
            """SELECT COUNT(*), COALESCE(SUM(fee), 0) FROM taxinvoice01t
                WHERE companyid = %s AND status = 'ISSUED' AND env = %s
                  AND issuedat >= date_trunc('month', now() AT TIME ZONE 'Asia/Seoul') AT TIME ZONE 'Asia/Seoul'""",
            (user["companyid"], bolta.env()),
        )
        month_count, month_fee = cursor.fetchone()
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
        "fee": FEE_PER_INVOICE,
        "month": {"count": int(month_count), "fee": int(month_fee)},
        "usage_visible": _is_platform(user),
    }


def save_setup(user: dict, manageremail: str) -> dict:
    _require(user)
    email = str(manageremail or "").strip()
    if not EMAIL_RE.match(email) or len(email) > 255:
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
    """발급자가 없으면 등록하고, 공동인증서 등록 화면 주소(5분 유효)를 준다."""
    _require(user)
    companyid = user["companyid"]
    with _db.connect() as connection, connection.cursor() as cursor:
        company = _company(cursor, companyid)
    missing = _supplier_missing(company)
    if missing:
        raise ValueError("회사 정보에 " + josa(" · ".join(missing), "이가") + " 없습니다. 사업장관리에서 먼저 입력해 주세요.")
    issuer_id = company["issuerid"] if company["issuerenv"] == bolta.env() else None
    try:
        if not issuer_id:
            bizno = _digits(company["businessno"])
            try:
                issuer_id = str(bolta.register_issuer(bizno, _cut(company["companyname"], 70), _cut(company["ceoname"], 30)).get("issuerId") or "")
            except bolta.BoltaError as error:
                issuer_id = _find_issuer(bizno) if error.status in (400, 409) or error.unknown_outcome else None
                if not issuer_id:
                    raise
                # 볼타 계정은 모든 고객사가 함께 쓰므로, 같은 사업자번호의 기존 발급자가 이미 다른 회사에
                # 연결돼 있으면 가져오지 않는다 (다른 회사 명의 · 인증서로 발행되는 것을 막음).
                with _db.connect() as connection, connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT companyid FROM company01t WHERE tax_issuerid = %s AND companyid <> %s LIMIT 1",
                        (issuer_id, companyid),
                    )
                    if cursor.fetchone():
                        raise ValueError("이 사업자번호의 세금계산서 발급자가 이미 다른 회사에 연결되어 있습니다. "
                                         "사업자번호를 확인하거나 관리자에게 문의해 주세요.")
            with _db.connect() as connection, connection.cursor() as cursor:
                cursor.execute(
                    """UPDATE company01t SET tax_issuerid = %s, tax_issuerenv = %s, tax_certexpires = NULL
                        WHERE companyid = %s""",
                    (issuer_id, bolta.env(), companyid),
                )
        url = bolta.certificate_url(issuer_id)
    except bolta.BoltaError as error:
        logger.warning("bolta certificate url failed company=%s status=%s code=%s", companyid, error.status, error.code)
        raise ValueError("인증서 등록을 시작하지 못했습니다. 잠시 뒤 다시 눌러 주세요.") from error
    if not url:
        raise ValueError("볼타에서 인증서 등록 주소를 받지 못했습니다. 잠시 뒤 다시 눌러 주세요.")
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
       t.invoiceno, t.status, p.requestno AS pendingno
  FROM Outbound01t h
  LEFT JOIN LATERAL (SELECT COUNT(*) AS cnt, SUM(d.supplyamt) AS s, SUM(d.vat) AS v,
                            (ARRAY_AGG(d.itemname ORDER BY d.lineno))[1] AS firstname
                       FROM Outbound02t d WHERE d.companyid = h.companyid AND d.receiptno = h.receiptno) i ON TRUE
  LEFT JOIN LATERAL (SELECT SUM(e.supplyamt) AS s, SUM(e.vat) AS v FROM Outbound03t e
                      WHERE e.companyid = h.companyid AND e.receiptno = h.receiptno
                        AND UPPER(COALESCE(e.purchaseyn, 'N')) <> 'Y') x ON TRUE
  LEFT JOIN LATERAL (SELECT COUNT(*) AS cnt, SUM(rd.supplyamt) AS s, SUM(rd.vat) AS v FROM outboundreturn02t rd
                      WHERE rd.companyid = h.companyid AND rd.orgreceiptno = h.receiptno) r ON TRUE
  LEFT JOIN customer01t c ON c.companyid = h.companyid AND btrim(c.customercode) = btrim(h.customcode)
  LEFT JOIN LATERAL (SELECT t.invoiceno, t.status FROM taxinvoice01t t
                      WHERE t.companyid = h.companyid AND t.receiptnos @> ARRAY[h.receiptno]::varchar[] AND {ALIVE_CONDITION}
                      ORDER BY t.invoiceno LIMIT 1) t ON TRUE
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
    if len(_digits(row.get("businessno"))) not in (10, 13):
        missing.append("사업자등록번호")
    if not str(row.get("ceoname") or "").strip():
        missing.append("대표자명")
    if not EMAIL_RE.match(str(row.get("email") or "").strip()):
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
        "pending": row["pendingno"],   # 승인 대기 중인 요청 번호 (있으면 발행 불가)
    }


def list_targets(user: dict, date_from: date, date_to: date, q: str = "") -> dict:
    _require(user)
    if date_from > date_to:
        raise ValueError("시작일은 종료일보다 늦을 수 없습니다.")
    if (date_to - date_from).days > 92:
        raise ValueError("조회 기간은 3개월 이내로 해 주세요.")
    params = {"companyid": user["companyid"], "date_from": date_from, "date_to": date_to}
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
    dims = [line.get("thickness"), line.get("width"), line.get("length")]
    parts = [f"{Decimal(str(v)).normalize():f}" for v in dims if v not in (None, "") and Decimal(str(v)) != 0]
    return _cut(" × ".join(parts), 60)


def build_items(receipts: list[dict], write_date: date, taxtype: str) -> list[dict]:
    """receipts: [{receiptno, receptdate, lines:[{name, spec?, qty?, supplyamt, vat}], expenses:[…], returns:[…]}]
    → 볼타 items. 금액은 정수 원 (줄마다 반올림, 합계는 줄의 합)."""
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
        lines = [item(day, l["name"], l["supplyamt"], l["vat"], l.get("spec") or "", l.get("qty")) for l in receipt["lines"]]
        lines += [item(day, e["name"], e["supplyamt"], e["vat"]) for e in receipt.get("expenses") or ()]
        lines += [item(day, f"반품 {r['name']}", -Decimal(str(r["supplyamt"])), -Decimal(str(r["vat"])), r.get("spec") or "")
                  for r in receipt.get("returns") or ()]
        return [line for line in lines if line["supplyCost"] or line["tax"]]

    def totals(receipt: dict) -> tuple[int, int]:
        lines = receipt_lines(receipt)
        return sum(l["supplyCost"] for l in lines), sum(l["tax"] for l in lines)

    if len(receipts) == 1:
        lines = receipt_lines(receipts[0])
        if len(lines) <= MAX_ITEMS:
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
        """SELECT receiptno, itemname, thickness, width, length, qty, supplyamt, vat FROM Outbound02t
            WHERE companyid = %s AND receiptno = ANY(%s) ORDER BY receiptno, lineno""",
        (companyid, receiptnos),
    )
    for no, name, thickness, width, length, qty, supply, vat in cursor.fetchall():
        line = {"name": name, "thickness": thickness, "width": width, "length": length, "qty": qty, "supplyamt": supply or 0, "vat": vat or 0}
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
        """SELECT orgreceiptno, itemname, thickness, width, length, supplyamt, vat FROM outboundreturn02t
            WHERE companyid = %s AND orgreceiptno = ANY(%s) ORDER BY orgreceiptno, receiptno, lineno""",
        (companyid, receiptnos),
    )
    for no, name, thickness, width, length, supply, vat in cursor.fetchall():
        line = {"name": name, "thickness": thickness, "width": width, "length": length, "supplyamt": supply or 0, "vat": vat or 0}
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
            # build_items 가 고른 방식: 전표별 줄에는 비고 '전표 …' 가 붙는다
            mode = ("월 합계 1줄" if len(receipts) > MAX_ITEMS
                    else "전표별 1줄" if any(str(i.get("description") or "").startswith("전표 ") for i in items) else "품목별")
            out.append({"customcode": group.get("customcode"), "items": items, "mode": mode,
                        "supplyamt": sum(i["supplyCost"] for i in items), "vat": sum(i["tax"] for i in items)})
    return {"groups": out}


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
                 WHERE t.companyid = %s AND t.receiptnos && %s::varchar[] AND r.no = ANY(%s) AND {ALIVE_CONDITION}
                 ORDER BY r.no LIMIT 1""",
            (companyid, receiptnos, receiptnos),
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
        if len(_digits(customer["businessno"])) not in (10, 13):
            raise ValueError(f"{customer['customername']}: 거래처관리에 사업자등록번호를 입력해 주세요.")
        if not str(customer["ceoname"] or "").strip():
            raise ValueError(f"{customer['customername']}: 거래처관리에 대표자명을 입력해 주세요.")
        email = str(group.get("email") or customer["email"] or "").strip()
        email2 = str(group.get("email2") or "").strip()
        for value in [email] + ([email2] if email2 else []):
            if not EMAIL_RE.match(value) or len(value) > 255:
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
        clientref = f"{companyid}-{invoiceno}"
        cursor.execute(
            """INSERT INTO taxinvoice01t (companyid, companyname, invoiceno, kind, writedate, purpose, taxtype,
                   customcode, customname, supplied_bizno, supplied_ceo, supplied_email, supplied_email2,
                   supplyamt, vat, totalamt, receiptnos, items, description, status, env, clientref, fee, cost, created_by)
               VALUES (%s, %s, %s, 'ISSUE', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'SENDING', %s, %s, %s, %s, %s)""",
            (companyid, user.get("companyname") or company["companyname"], invoiceno, write_date, purpose, taxtype,
             customcode, customer["customername"], _digits(customer["businessno"]), customer["ceoname"] or "", email,
             email2 if email2 != email else "", supply, tax, supply + tax, receiptnos, Json(items), description,
             bolta.env(), clientref, FEE_PER_INVOICE, BOLTA_COST, user.get("email")),
        )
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
            return {"status": "REQUESTED", "message": "볼타에 접수되었습니다. 국세청 전송 결과는 몇 분 안에 바뀝니다."}
        if error and not error.unknown_outcome:
            _mark_failed(cursor, companyid, invoiceno, error.code, error.message, actor)
            return {"status": "FAILED", "message": error.message or error.code}
        cursor.execute(
            """UPDATE taxinvoice01t SET errorcode = %s, errormessage = %s, updatedat = now(), updated_by = %s
                WHERE companyid = %s AND invoiceno = %s""",
            ((error.code if error else "") or "UNKNOWN", _cut(error.message if error else "", 500), actor, companyid, invoiceno),
        )
        return {"status": "SENDING", "message": "볼타 응답을 받지 못했습니다. 잠시 뒤 [상태 확인]을 눌러 주세요 (같은 건을 다시 발행하지 마세요)."}


def _mark_failed(cursor, companyid: str, invoiceno: str, code: str, message: str, actor: str | None) -> None:
    cursor.execute(
        """UPDATE taxinvoice01t SET status = 'FAILED', errorcode = %s, errormessage = %s, updatedat = now(), updated_by = %s
            WHERE companyid = %s AND invoiceno = %s AND status <> 'ISSUED'
        RETURNING kind, orginvoiceno""",
        (_cut(code, 100) or "FAILED", _cut(message, 500), actor, companyid, invoiceno),
    )
    row = cursor.fetchone()
    if row and row[0] == "CANCEL":   # 취소발행이 실패하면 원 세금계산서는 그대로 살아 있다 → 다시 취소할 수 있게
        cursor.execute(
            "UPDATE taxinvoice01t SET cancelno = NULL, updatedat = now() WHERE companyid = %s AND invoiceno = %s AND cancelno = %s",
            (companyid, row[1], invoiceno),
        )


def _ready_company(user: dict, cursor) -> dict:
    if not bolta.configured():
        raise ValueError("세금계산서 연동이 설정되지 않았습니다. 관리자에게 문의해 주세요.")
    company = _company(cursor, user["companyid"])
    missing = _supplier_missing(company)
    if missing:
        raise ValueError("회사 정보에 " + josa(" · ".join(missing), "이가") + " 없습니다. 사업장관리에서 먼저 입력해 주세요.")
    state = _issuer_state(company)
    if not state["registered"] or not state["cert_ok"]:
        raise ValueError("공동인증서가 등록되지 않았거나 만료되었습니다. 위의 [인증서 등록]을 먼저 해 주세요.")
    if not EMAIL_RE.match(str(company["manageremail"] or user.get("email") or "")):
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
    if taxtype not in ("TAXABLE", "ZERO_RATE"):
        raise ValueError("과세 · 영세율 중에서 골라 주세요.")
    groups = payload.get("groups") or []
    if not groups:
        raise ValueError("발행할 매출전표를 골라 주세요.")
    if len(groups) > 100:
        raise ValueError("한 번에 거래처 100곳까지 발행할 수 있습니다.")
    with _db.connect() as connection, connection.cursor() as cursor:
        company = _ready_company(user, cursor)
    _check_deadline(write_date)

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


# ── 발행 내역 · 상태 확인 · 취소발행 ───────────────────────────────
LIST_COLUMNS = """invoiceno, kind, orginvoiceno, cancelno, writedate, purpose, taxtype, customcode, customname, supplied_bizno,
                  supplied_email, supplied_email2, supplyamt, vat, totalamt, receiptnos, items, description, status, env,
                  issuancekey, ntsno, invoiceurl, errorcode, errormessage, issuedat, fee, createdat, created_by"""


def _invoice_row(row: dict) -> dict:
    out = {**row}
    for key in ("writedate", "issuedat", "createdat"):
        if out.get(key):
            out[key] = out[key].isoformat()
    out["statuslabel"] = STATUS_LABELS.get(row["status"], row["status"])
    out["receiptnos"] = list(row["receiptnos"] or [])
    out["cancelable"] = row["kind"] == "ISSUE" and row["status"] == "ISSUED" and not row["cancelno"]
    out["checkable"] = row["status"] in ("SENDING", "REQUESTED")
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
    sql += " ORDER BY writedate DESC, invoiceno DESC LIMIT 2000"
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(sql, params)
        names = [d[0] for d in cursor.description]
        rows = [_invoice_row(dict(zip(names, r))) for r in cursor.fetchall()]
    return {"items": rows}


def _get(cursor, companyid: str, invoiceno: str, lock: bool = False) -> dict:
    cursor.execute(f"SELECT {LIST_COLUMNS} FROM taxinvoice01t WHERE companyid = %s AND invoiceno = %s" + (" FOR UPDATE" if lock else ""),
                   (companyid, invoiceno))
    row = cursor.fetchone()
    if not row:
        raise LookupError("세금계산서를 찾을 수 없습니다.")
    return dict(zip([d[0] for d in cursor.description], row))


def _apply_issued(companyid: str, invoiceno: str, detail: dict, url: str | None = None) -> None:
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """UPDATE taxinvoice01t SET status = 'ISSUED', ntsno = COALESCE(%s, ntsno), invoiceurl = COALESCE(%s, invoiceurl),
                      issuedat = COALESCE(issuedat, %s, now()), errorcode = NULL, errormessage = NULL, updatedat = now()
                WHERE companyid = %s AND invoiceno = %s""",
            (detail.get("ntsTransactionId") or None, url or None, _parse_dt(detail.get("issuedAt")), companyid, invoiceno),
        )


def refresh(user: dict, invoiceno: str) -> dict:
    """웹훅을 못 받았을 때: SENDING → 요청자 관리번호로 접수 확인, REQUESTED → 발행완료(국세청 승인번호) 확인."""
    _require(user)
    companyid = user["companyid"]
    with _db.connect() as connection, connection.cursor() as cursor:
        row = _get(cursor, companyid, invoiceno)
    if row["env"] != bolta.env():
        raise ValueError("테스트로 발행한 세금계산서라 여기서 처리할 수 없습니다. 관리자에게 문의해 주세요.")
    try:
        if row["status"] == "SENDING":
            try:
                found = bolta.status_by_reference(f"{companyid}-{invoiceno}")
            except bolta.BoltaError as error:
                if error.status == 400 and _now() - row["createdat"] > SENDING_GRACE:
                    with _db.connect() as connection, connection.cursor() as cursor:
                        _mark_failed(cursor, companyid, invoiceno, "NOT_RECEIVED", "볼타에 접수되지 않았습니다. 다시 발행해 주세요.", user.get("email"))
                raise
            if found.get("issuanceKey"):
                _save_send_result(companyid, invoiceno, str(found["issuanceKey"]), None, user.get("email"))
                row["issuancekey"] = str(found["issuanceKey"])
                row["status"] = "REQUESTED"
        if row["status"] == "REQUESTED" and row["issuancekey"]:
            try:
                detail = bolta.retrieve(row["issuancekey"])
            except bolta.BoltaError as error:
                if error.unknown_outcome:
                    raise
                detail = None   # 아직 발행 전 (국세청 전송 중)
            if detail and detail.get("ntsTransactionId"):
                _apply_issued(companyid, invoiceno, detail)
    except bolta.BoltaError as error:
        if error.status != 400:
            logger.warning("bolta status check failed company=%s invoice=%s status=%s code=%s", companyid, invoiceno, error.status, error.code)
            raise ValueError("세금계산서 상태를 확인하지 못했습니다. 잠시 뒤 [상태 확인]을 다시 눌러 주세요.") from error
    with _db.connect() as connection, connection.cursor() as cursor:
        return _invoice_row(_get(cursor, companyid, invoiceno))


def cancel(user: dict, invoiceno: str, write_date_value) -> dict:
    """발행완료된 정발행을 '계약의 해제' 수정세금계산서(음수 전액)로 취소한다."""
    _require(user)
    companyid = user["companyid"]
    write_date = _parse_date(write_date_value, "계약 해제일(작성일자)")
    if write_date > _today():
        raise ValueError("계약 해제일은 오늘 이후로 할 수 없습니다.")
    with _db.connect() as connection, connection.cursor() as cursor:
        _ready_company(user, cursor)
        original = _get(cursor, companyid, invoiceno, lock=True)
        if original["kind"] != "ISSUE" or original["status"] != "ISSUED":
            raise ValueError("발행완료된 정발행 세금계산서만 취소할 수 있습니다.")
        if original["cancelno"]:
            raise ValueError(f"이미 취소발행({original['cancelno']})이 있습니다.")
        if original["env"] != bolta.env():
            raise ValueError("테스트로 발행한 세금계산서라 여기서 처리할 수 없습니다. 관리자에게 문의해 주세요.")
        if write_date.isoformat() < original["writedate"].isoformat():
            raise ValueError("계약 해제일은 원 작성일자보다 빠를 수 없습니다.")
        cancelno = _next_invoiceno(cursor, companyid)
        clientref = f"{companyid}-{cancelno}"
        cursor.execute(
            """INSERT INTO taxinvoice01t (companyid, companyname, invoiceno, kind, orginvoiceno, writedate, purpose, taxtype,
                   customcode, customname, supplied_bizno, supplied_ceo, supplied_email, supplied_email2,
                   supplyamt, vat, totalamt, receiptnos, items, description, status, env, clientref, fee, cost, created_by)
               SELECT companyid, companyname, %s, 'CANCEL', invoiceno, %s, purpose, taxtype,
                      customcode, customname, supplied_bizno, supplied_ceo, supplied_email, supplied_email2,
                      -supplyamt, -vat, -totalamt, receiptnos, '[]'::jsonb, '계약의 해제', 'SENDING', env, %s, %s, %s, %s
                 FROM taxinvoice01t WHERE companyid = %s AND invoiceno = %s""",
            (cancelno, write_date, clientref, FEE_PER_INVOICE, BOLTA_COST, user.get("email"), companyid, invoiceno),
        )
        cursor.execute("UPDATE taxinvoice01t SET cancelno = %s, updatedat = now(), updated_by = %s WHERE companyid = %s AND invoiceno = %s",
                       (cancelno, user.get("email"), companyid, invoiceno))
        issuance_key = original["issuancekey"]
    key, failure = None, None
    try:
        key = bolta.amend_termination(issuance_key, write_date.isoformat(), clientref)
    except bolta.BoltaError as error:
        failure = error
    saved = _save_send_result(companyid, cancelno, key, failure, user.get("email"))
    if saved["status"] == "FAILED":
        raise ValueError(f"취소발행 실패: {saved['message']}")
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
            _mark_failed(cursor, companyid, invoiceno, str(cause.get("code") or ""), str(cause.get("message") or "발행 실패"), "bolta-webhook")
            return 200, {"ok": True}
        cursor.execute(
            """UPDATE taxinvoice01t SET status = 'ISSUED', invoiceurl = %s, issuedat = now(), errorcode = NULL, errormessage = NULL,
                      updatedat = now(), updated_by = 'bolta-webhook'
                WHERE companyid = %s AND invoiceno = %s""",
            (_cut(data.get("taxInvoiceUrl"), 500) or None, companyid, invoiceno),
        )
    try:   # 국세청 승인번호 (실패해도 웹훅은 성공으로 답하고, [상태 확인]이 나중에 채운다)
        detail = bolta.retrieve(key)
        _apply_issued(companyid, invoiceno, detail)
    except Exception:  # noqa: BLE001
        logger.info("bolta retrieve after webhook failed for %s", invoiceno, exc_info=True)
    return 200, {"ok": True}


# ── 이용료 ─────────────────────────────────────────────────────────
def usage(user: dict, ym: str) -> dict:
    """월별 발행완료 장수 · 이용료 — 고객사 청구용이라 모스코 · 모스코 사업장만 보고, 전체 고객사를 보여 준다."""
    _require(user)
    try:
        year, month = (int(x) for x in str(ym or "").split("-"))
        first = date(year, month, 1)
    except ValueError as error:
        raise ValueError("조회월을 확인해 주세요 (예: 2026-11).") from error
    nxt = date(year + (month == 12), 1 if month == 12 else month + 1, 1)
    params = {"first": first, "next": nxt}
    if not _is_platform(user):
        raise PermissionError("이용료는 모스코에서만 볼 수 있습니다.")
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT t.companyid, MAX(t.companyname), COUNT(*) FILTER (WHERE t.kind = 'ISSUE'), COUNT(*) FILTER (WHERE t.kind = 'CANCEL'),
                       COUNT(*), SUM(t.fee), SUM(t.cost)
                  FROM taxinvoice01t t
                 WHERE t.status = 'ISSUED' AND t.env = 'live'
                   AND t.issuedat >= (%(first)s::timestamp AT TIME ZONE 'Asia/Seoul')
                   AND t.issuedat <  (%(next)s::timestamp AT TIME ZONE 'Asia/Seoul')
                 GROUP BY t.companyid ORDER BY t.companyid""",
            params,
        )
        rows = [{"companyid": r[0], "companyname": r[1], "issued": int(r[2]), "canceled": int(r[3]), "count": int(r[4]),
                 "fee": int(r[5] or 0), "cost": int(r[6] or 0)} for r in cursor.fetchall()]
    return {"ym": f"{year:04d}-{month:02d}", "items": rows,
            "total": {k: sum(r[k] for r in rows) for k in ("issued", "canceled", "count", "fee", "cost")}}
