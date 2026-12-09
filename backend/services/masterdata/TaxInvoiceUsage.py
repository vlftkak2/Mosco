"""세금계산서 이용현황 (어드민 › 모니터링 · 모스코 전용 메뉴 TAX_INVOICE_USAGE) - 고객사별 월 발행 건수 · 이용료.

화면: frontend/src/pages/system/TaxInvoiceUsage.jsx, API: routes/masterdata/TaxInvoiceUsage_routes.py
규칙 (세금계산서 발행 화면의 이용료 탭 · services/taxinvoice/TaxInvoice.usage 와 같은 기준, 12/06 결정):
  - 자료: 발행 내역과 같은 기준 (12/06 결정) — taxinvoice01t 중 발행완료(ISSUED) 이거나 발행 실패(FAILED). 테스트 · 운영 구분 없이 센다
    (운영은 개발 데이터를 지우고 시작하므로 테스트 발행이 청구에 섞이지 않는다).
    단 우리 쪽 문제로 실패한 건은 뺀다 (UNBILLED_ERRORS, 12/06 결정): 접수조차 안 된 NOT_RECEIVED · 볼타가 우리 쪽 사정(키 · 포인트 · 요청 과다)으로
    거절한 SERVICE_ERROR · 결과가 오지 않아 모스코 운영자가 실패 처리한 MANUAL_FAILED.
    12/08: 이용 건수 · 이용료는 발행완료만 (발행 실패는 0원 · 건수만 참고). 이용료 중 충전금에서 이미 뺀 금액(prepaid)을 뺀 나머지(bill)만 월말에 청구한다. 결과가 아직 없는 확인 필요 · 접수 중은 세지 않는다.
  - 구분: 정발행 = ISSUED · ISSUE, 수정발행 = ISSUED · CANCEL, 발행 실패 = FAILED.
  - 달: 작성일자(writedate)의 달 — 발행 내역 탭을 같은 기간으로 조회하면 건수가 맞는다. 이번 달은 아직 진행 중.
  - 이용료: 장마다 보낼 때 저장한 이용료(fee) 합계 (원, 부가세 별도).
  - 대상: 고객사만 — 모스코(001) · 모스코 사업장(같은 법인 그룹)은 뺀다 (라이선스현황과 같은 security.CUSTOMER_SIDE_SQL).
  - 고객사 목록: 발행 준비를 한 고객사(발급자 등록) + 조회 기간에 발행한 고객사.
  - 속도: 집계 쿼리 한 번(작성일자 인덱스 ix_taxinvoice01t_company_date) + 회사 목록 한 번.
"""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import db as _shared_db
from security import CUSTOMER_SIDE_SQL

MAX_MONTHS = 36
KST = ZoneInfo("Asia/Seoul")
CERT_WARN_DAYS = 30
UNBILLED_ERRORS = ("NOT_RECEIVED", "SERVICE_ERROR", "MANUAL_FAILED")   # 실패해도 이용료를 받지 않는 오류 (TaxInvoice.usage 와 같게 유지)


def _month(value: date) -> date:
    return value.replace(day=1)


def _add_months(value: date, months: int) -> date:
    index = value.year * 12 + value.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def _months_between(first: date, last: date) -> int:
    return (last.year - first.year) * 12 + last.month - first.month + 1


def this_month() -> date:
    return _month(datetime.now(KST).date())


def _status(row: dict, now: datetime) -> str:
    """이번 달(기준월)에 발행했으면 이용 중, 발급자 등록 · 인증서가 살아 있으면 준비 완료, 만료면 인증서 만료, 아니면 미등록.
    [인증서 등록]만 누르고 인증서를 올리지 않은 고객사(만료일 없음)도 발행할 수 없으므로 미등록."""
    if row["count_now"]:
        return "이용 중"
    if not row["issuer"] or not row["cert_expires"]:
        return "미등록"
    if row["cert_expires"] < now:
        return "인증서 만료"
    return "준비 완료"


def report(date_from: date, date_to: date, companyid: str | None = None) -> dict:
    """companyid 가 있으면 그 고객사 하나만 (모든 숫자가 그 고객사 기준)."""
    first = _month(min(date_from, date_to))
    last = _month(max(date_from, date_to))
    if _months_between(first, last) > MAX_MONTHS:
        first = _add_months(last, -(MAX_MONTHS - 1))
    months = [_add_months(first, offset) for offset in range(_months_between(first, last))]
    index_of = {m: i for i, m in enumerate(months)}
    span = len(months)
    current = this_month()
    end = _add_months(last, 1)
    now = datetime.now(KST)

    with _shared_db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT c.companyid, c.companyname, c.company_status, c.tax_issuerid IS NOT NULL, c.tax_certexpires
                 FROM company01t c
                WHERE """ + CUSTOMER_SIDE_SQL + """ AND (%s::varchar IS NULL OR c.companyid = %s)""",
            (companyid, companyid),
        )
        companies = {r[0]: {"companyid": r[0], "companyname": r[1] or r[0], "company_status": r[2], "issuer": bool(r[3]),
                            "cert_expires": r[4]} for r in cursor.fetchall()}
        cursor.execute(
            """SELECT t.companyid, date_trunc('month', t.writedate)::date AS m,
                      COUNT(*) FILTER (WHERE t.status = 'ISSUED' AND t.kind = 'ISSUE'),
                      COUNT(*) FILTER (WHERE t.status = 'ISSUED' AND t.kind = 'CANCEL'),
                      COUNT(*) FILTER (WHERE t.status = 'FAILED'), COALESCE(SUM(t.fee) FILTER (WHERE t.status = 'ISSUED'), 0),
                      COALESCE(SUM(t.fee) FILTER (WHERE t.status = 'ISSUED' AND EXISTS (
                          SELECT 1 FROM prepaid_ledger01t p WHERE p.companyid = t.companyid AND p.refkey = t.clientref)), 0)
                 FROM taxinvoice01t t JOIN company01t c ON c.companyid = t.companyid
                WHERE (t.status = 'ISSUED' OR (t.status = 'FAILED' AND COALESCE(t.errorcode, '') <> ALL(%s)))
                  AND t.writedate >= %s AND t.writedate < %s
                  AND """ + CUSTOMER_SIDE_SQL + """ AND (%s::varchar IS NULL OR t.companyid = %s)
                GROUP BY 1, 2""",
            (list(UNBILLED_ERRORS), first, end, companyid, companyid),
        )
        stats = cursor.fetchall()

    base_month = current if first <= current <= last else last
    base = index_of[base_month]
    rows: dict[str, dict] = {}

    def company_row(cid: str) -> dict:
        info = companies[cid]
        return rows.setdefault(cid, {**info, "fees": [0] * span, "bills": [0] * span, "issued": [0] * span, "canceled": [0] * span,
                                         "failed": [0] * span, "counts": [0] * span})

    for cid, month, issued, canceled, failed, fee, prepaid in stats:
        if month not in index_of or cid not in companies:
            continue
        row = company_row(cid)
        i = index_of[month]
        row["issued"][i] += int(issued)
        row["canceled"][i] += int(canceled)
        row["failed"][i] += int(failed)
        row["counts"][i] += int(issued) + int(canceled)
        row["fees"][i] += int(fee)
        row["bills"][i] += int(fee) - int(prepaid)
    for cid, info in companies.items():     # 발행 준비를 한 고객사는 아직 발행이 없어도 보인다
        if info["issuer"]:
            company_row(cid)

    out = []
    for row in rows.values():
        row["total_fee"] = sum(row["fees"])
        row["total_bill"] = sum(row["bills"])
        row["total_count"] = sum(row["counts"])
        row["total_issued"] = sum(row["issued"])
        row["total_canceled"] = sum(row["canceled"])
        row["total_failed"] = sum(row["failed"])
        row["fee_now"] = row["fees"][base]
        row["count_now"] = row["counts"][base]
        row["status"] = _status(row, now)
        row["cert_soon"] = bool(row["cert_expires"] and now <= row["cert_expires"] < now + timedelta(days=CERT_WARN_DAYS))
        out.append(row)
    out.sort(key=lambda r: (-r["fee_now"], -r["total_fee"], r["companyname"], r["companyid"]))

    trend = []
    for i, month in enumerate(months):
        trend.append({
            "month": month.strftime("%Y-%m"), "current": month == current, "in_progress": month >= current,
            "fee": sum(r["fees"][i] for r in out), "bill": sum(r["bills"][i] for r in out), "issued": sum(r["issued"][i] for r in out),
            "canceled": sum(r["canceled"][i] for r in out), "failed": sum(r["failed"][i] for r in out), "count": sum(r["counts"][i] for r in out),
            "companies": sum(1 for r in out if r["counts"][i]),
        })
    return {
        "month_from": first.strftime("%Y-%m"), "month_to": last.strftime("%Y-%m"), "months": [t["month"] for t in trend],
        "current_month": current.strftime("%Y-%m"), "base_month": base_month.strftime("%Y-%m"),
        "summary": {
            "companies_now": trend[base]["companies"], "count_now": trend[base]["count"], "fee_now": trend[base]["fee"], "bill_now": trend[base]["bill"],
            "base_in_progress": base_month >= current,
            "period_fee": sum(t["fee"] for t in trend[:base + 1]), "period_count": sum(t["count"] for t in trend[:base + 1]),
            "ready_count": sum(1 for r in out if r["status"] in ("이용 중", "준비 완료")),
            "cert_soon_count": sum(1 for r in out if r["cert_soon"]),
            "expired_count": sum(1 for r in out if r["status"] == "인증서 만료"),
        },
        "trend": trend,
        "companies": [{**r, "cert_expires": r["cert_expires"].astimezone(KST).date().isoformat() if r["cert_expires"] else None} for r in out],
    }


def search_companies(keyword: str, limit: int = 10) -> list[dict]:
    """고객사 조건 자동완성 (회사명 · 회사코드, 고객사만)."""
    text = (keyword or "").strip()
    if not text:
        return []
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    with _shared_db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT c.companyid, c.companyname FROM company01t c
               WHERE """ + CUSTOMER_SIDE_SQL + """ AND (c.companyname ILIKE %(like)s OR c.companyid ILIKE %(like)s)
               ORDER BY (c.companyname = %(text)s) DESC, (c.companyname ILIKE %(prefix)s) DESC, c.companyname, c.companyid
               LIMIT %(limit)s""",
            {"like": f"%{escaped}%", "prefix": f"{escaped}%", "text": text, "limit": limit},
        )
        return [{"ckey": cid, "customcode": cid, "customname": name or ""} for cid, name in cursor.fetchall()]
