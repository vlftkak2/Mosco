"""세금계산서 이용현황 (어드민 › 사용량현황의 [세금계산서] 탭 · 모스코 전용 메뉴 AI_COST, 12/12 통합) - 회사별 · 사용자별 월 발행 건수 · 이용료.

화면: frontend/src/pages/system/TaxInvoiceUsage.jsx (사용량현황 AiCost.jsx 안의 탭), API: routes/masterdata/TaxInvoiceUsage_routes.py
규칙 (세금계산서 발행 화면의 이용료 탭 · services/taxinvoice/TaxInvoice.usage 와 같은 기준, 12/06 결정):
  - 12/11: 후불을 없앴다 — 고객사 이용료는 모두 충전금에서 뺀다 (월말 청구 없음).
  - 12/12 결정: 자료는 충전금 장부(ledger_stats) — 돈이 빠진 날(차감일)의 달로 센다. 충전금현황 · 충전금관리와 달 · 금액이 같다.
    발행 요청 때 빼므로 결과 대기 건도 들어간다. 12/12 결정 "볼타 API 로 비용이 나갈 수 있는 건은 전부 차감" (Prepaid.billable_invoice):
    볼타가 접수한 뒤 실패한 건은 되돌리지 않고, 볼타가 접수하지 않은 실패만 되돌린다(되돌린 달에서 빠짐 — 그 달은 음수가 될 수 있음).
    작성일자로 보는 발행 내역 탭과는 월말 작성 · 다음 달 발행 건만큼 달이 다를 수 있다.
  - 구분 (뺀 건 +1, 되돌린 건 -1): 발행 실패 = 지금 실패이고 볼타가 접수했던 건(이용료 받음, Prepaid.CHARGED_FAIL_SQL),
    정발행 = ISSUE · 수정발행 = CANCEL 중 그 밖의 것. 이용 건수 = 정발행 + 수정발행 + 발행 실패 (= 이용료를 받은 건수).
    볼타가 접수하지 않은 실패는 이용료도 건수도 없다 (차감 +1 · 되돌림 -1 로 0).
  - 이용료: 장부 금액 합계 (원, 부가세 별도).
  - 대상: 모든 회사 (12/12 결정: 사용량현황처럼 모스코 · 모스코 사업장 줄도 넣는다).
    · 고객사: 위 충전금 장부 기준.
    · 모스코 쪽(security.PLATFORM_SIDE_SQL): 충전금을 쓰지 않아 장부가 없다 → 발행 기록(taxinvoice01t)을 요청한 날(createdat, KST)의 달로 센다.
      정발행 · 수정발행 = 발행완료(ISSUED)만 (결과 대기는 세지 않음), 실패 = 볼타가 접수한 뒤 실패한 건(볼타 비용이 나갈 수 있음),
      이용료 0원 (모스코는 받지 않음).
      세금계산서 발행 화면의 이용료 탭(TaxInvoice.usage)의 모스코 쪽 식과 같아 숫자가 맞는다. 줄에 platform=True.
  - 사용자별(users): 계산서를 요청한 사람(taxinvoice01t.created_by 이메일)마다, 조회 시작 ~ 기준월. 고객사 건도 장부 줄을 그 계산서의
    요청자로 묶으므로 사용자별 합계 = 회사별 합계. 이름 · 부서 · 직급은 직원 정보(user01t)의 지금 값 (AI 사용자별과 같은 방식).
  - 회사 목록: 발행 준비를 한 회사(발급자 등록) + 조회 기간에 발행한 회사.
  - 속도: 고객사 장부 + 모스코 쪽 발행 기록 집계 한 번(장부 차감일 인덱스 ix_prepaid_ledger01t_ledgerdate · _day,
    모스코 쪽은 ix_taxinvoice01t_company_date 의 회사 앞자리) + 회사 목록 · 직원 이름 한 번씩.
"""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import db as _shared_db
from security import CUSTOMER_SIDE_SQL, PLATFORM_SIDE_SQL
from services.masterdata.Prepaid import CHARGED_FAIL_SQL

MAX_MONTHS = 36
KST = ZoneInfo("Asia/Seoul")
CERT_WARN_DAYS = 30
# 장부 한 줄 = +1(차감) / -1(되돌림). 계산서 구분은 그 계산서의 지금 상태로 (발행 실패 = 볼타 접수 뒤 실패, 이용료 받음)
_SIGN = "CASE p.entrytype WHEN 'USE' THEN 1 ELSE -1 END"
_LEDGER_COLUMNS = (
    "COALESCE(SUM(" + _SIGN + ") FILTER (WHERE t.kind = 'ISSUE' AND NOT " + CHARGED_FAIL_SQL + "), 0), "
    "COALESCE(SUM(" + _SIGN + ") FILTER (WHERE t.kind = 'CANCEL' AND NOT " + CHARGED_FAIL_SQL + "), 0), "
    "COALESCE(SUM(" + _SIGN + ") FILTER (WHERE " + CHARGED_FAIL_SQL + "), 0), "
    "COUNT(*) FILTER (WHERE p.entrytype = 'USE' AND t.status IN ('SENDING', 'REQUESTED')), "
    "COALESCE(-SUM(p.qty), 0)")
# 모스코 쪽(장부 없음): 발행완료 + 볼타 접수 뒤 실패. 결과 대기 0, 이용료 0 (TaxInvoice.usage 의 모스코 쪽과 같은 식)
_PLATFORM_COLUMNS = (
    "COUNT(*) FILTER (WHERE t.kind = 'ISSUE' AND t.status = 'ISSUED'), "
    "COUNT(*) FILTER (WHERE t.kind = 'CANCEL' AND t.status = 'ISSUED'), "
    "COUNT(*) FILTER (WHERE " + CHARGED_FAIL_SQL + "), 0")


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
    if row["count_now"] or row["fee_now"]:
        return "이용 중"
    if not row["issuer"] or not row["cert_expires"]:
        return "미등록"
    if row["cert_expires"] < now:
        return "인증서 만료"
    return "준비 완료"


def ledger_stats(cursor, first: date, end: date, companyid: str | None = None, customers_sql: str = "TRUE") -> list[tuple]:
    """고객사 계산서 이용을 충전금 장부로 센다 (12/12 결정: 돈이 빠진 날 기준 — 충전금현황 · 충전금관리와 같은 달 · 같은 금액).
    한 줄 = (companyid, 달, 정발행, 수정발행, 실패, 결과 대기, 이용료). 달 = 장부 차감일(ledgerdate)의 달.
    차감(USE)은 +1건 · +이용료, 되돌림(RETURN, 볼타가 접수하지 않은 실패)은 -1건 · -이용료 → 차감한 달과 되돌린 달이 다르면 되돌린 달이 음수가 될 수 있다.
    실패 = 볼타가 접수한 뒤 실패한 건 (이용료 받음). 결과 대기 = 그달 뺀 건 중 아직 결과가 없는 것.
    이용 건수 = 정발행 + 수정발행 + 실패."""
    cursor.execute(
        """SELECT p.companyid, date_trunc('month', p.ledgerdate)::date, """ + _LEDGER_COLUMNS + """
             FROM prepaid_ledger01t p
             JOIN company01t c ON c.companyid = p.companyid
             LEFT JOIN taxinvoice01t t ON t.companyid = p.companyid AND t.invoiceno = p.refno
            WHERE p.kind = 'TAX' AND p.entrytype IN ('USE', 'RETURN') AND p.ledgerdate >= %(d1)s AND p.ledgerdate < %(d2)s
              AND """ + customers_sql + """ AND (%(c)s::varchar IS NULL OR p.companyid = %(c)s)
            GROUP BY 1, 2""",
        {"d1": first, "d2": end, "c": companyid},
    )
    return cursor.fetchall()


def _user_stats(cursor, first: date, end: date, companyid: str | None) -> list[tuple]:
    """회사 · 달 · 요청자별 (companyid, 달, 이메일 소문자, 이메일, 정발행, 수정발행, 실패, 결과 대기, 이용료, 모스코 쪽?).
    고객사 = 충전금 장부(ledger_stats 와 같은 식, 요청자로 한 번 더 나눔)
    모스코 쪽 = 발행 기록: 요청한 날의 달 · 발행완료 + 볼타 접수 뒤 실패 · 결과 대기 0 · 이용료 0
    (TaxInvoice.usage 의 모스코 쪽과 같은 식 → 그 회사의 이용료 탭과 같은 건수)."""
    params = {"d1": first, "d2": end, "c": companyid,
              "t1": datetime(first.year, first.month, 1, tzinfo=KST), "t2": datetime(end.year, end.month, 1, tzinfo=KST)}
    cursor.execute(
        """SELECT p.companyid, date_trunc('month', p.ledgerdate)::date, LOWER(COALESCE(t.created_by, '')), MAX(COALESCE(t.created_by, '')),
                  """ + _LEDGER_COLUMNS + """, FALSE
             FROM prepaid_ledger01t p
             JOIN company01t c ON c.companyid = p.companyid
             LEFT JOIN taxinvoice01t t ON t.companyid = p.companyid AND t.invoiceno = p.refno
            WHERE p.kind = 'TAX' AND p.entrytype IN ('USE', 'RETURN') AND p.ledgerdate >= %(d1)s AND p.ledgerdate < %(d2)s
              AND """ + CUSTOMER_SIDE_SQL + """ AND (%(c)s::varchar IS NULL OR p.companyid = %(c)s)
            GROUP BY 1, 2, 3
           UNION ALL
           SELECT t.companyid, date_trunc('month', t.createdat AT TIME ZONE 'Asia/Seoul')::date, LOWER(COALESCE(t.created_by, '')), MAX(COALESCE(t.created_by, '')),
                  """ + _PLATFORM_COLUMNS + """, 0, TRUE
             FROM taxinvoice01t t
             JOIN company01t c ON c.companyid = t.companyid
            WHERE t.createdat >= %(t1)s AND t.createdat < %(t2)s
              AND """ + PLATFORM_SIDE_SQL + """ AND (%(c)s::varchar IS NULL OR t.companyid = %(c)s)
            GROUP BY 1, 2, 3""",
        params,
    )
    return cursor.fetchall()


def report(date_from: date, date_to: date, companyid: str | None = None) -> dict:
    """companyid 가 있으면 그 회사 하나만 (모든 숫자가 그 회사 기준)."""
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
            """SELECT c.companyid, c.companyname, c.company_status, c.tax_issuerid IS NOT NULL, c.tax_certexpires,
                      COALESCE(""" + PLATFORM_SIDE_SQL + """, FALSE)
                 FROM company01t c
                WHERE (%s::varchar IS NULL OR c.companyid = %s)""",
            (companyid, companyid),
        )
        companies = {r[0]: {"companyid": r[0], "companyname": r[1] or r[0], "company_status": r[2], "issuer": bool(r[3]),
                            "cert_expires": r[4], "platform": bool(r[5])} for r in cursor.fetchall()}
        stats = _user_stats(cursor, first, end, companyid)
        keys = sorted({(r[0], r[2]) for r in stats if r[2]})
        people = {}
        if keys:
            cursor.execute(
                """SELECT u.companyid, LOWER(u.email), u.username, COALESCE(u.team, ''), COALESCE(u.position, ''), UPPER(COALESCE(u.useyn, 'N'))
                   FROM user01t u
                   JOIN UNNEST(%s::varchar[], %s::varchar[]) AS k(cid, mail) ON u.companyid = k.cid AND LOWER(u.email) = k.mail""",
                ([k[0] for k in keys], [k[1] for k in keys]),
            )
            people = {(r[0], r[1]): {"username": r[2], "team": r[3], "position": r[4], "active": r[5] == "Y"} for r in cursor.fetchall()}

    base_month = current if first <= current <= last else last
    base = index_of[base_month]
    rows: dict[str, dict] = {}
    users: dict[tuple, dict] = {}

    def company_row(cid: str) -> dict:
        info = companies[cid]
        return rows.setdefault(cid, {**info, "fees": [0] * span, "issued": [0] * span, "canceled": [0] * span,
                                         "failed": [0] * span, "pending": [0] * span, "counts": [0] * span})

    def user_row(cid: str, key: str, mail: str) -> dict:
        row = users.get((cid, key))
        if row is None:
            person = people.get((cid, key)) or {}
            row = users[(cid, key)] = {
                "companyid": cid, "companyname": companies[cid]["companyname"], "platform": companies[cid]["platform"],
                "email": mail, "username": person.get("username") or "", "team": person.get("team", ""),
                "position": person.get("position", ""), "active": person.get("active", False),
                "issued": 0, "canceled": 0, "failed": 0, "pending": 0, "count": 0, "fee": 0, "count_now": 0, "fee_now": 0,
            }
        return row

    for cid, month, key, mail, issued, canceled, failed, pending, fee, _platform in stats:
        if month not in index_of or cid not in companies:
            continue
        issued, canceled, failed, pending, fee = int(issued), int(canceled), int(failed), int(pending), int(fee)
        row = company_row(cid)
        i = index_of[month]
        row["issued"][i] += issued
        row["canceled"][i] += canceled
        row["failed"][i] += failed
        row["pending"][i] += pending
        row["counts"][i] += issued + canceled + failed     # 이용 건수 = 이용료를 받은(볼타 비용이 나갈 수 있는) 건수
        row["fees"][i] += fee
        if i > base:     # 사용자별은 기준월까지 (요약 카드의 누적과 같은 기간)
            continue
        person = user_row(cid, key, mail)
        person["issued"] += issued
        person["canceled"] += canceled
        person["failed"] += failed
        person["pending"] += pending
        person["count"] += issued + canceled + failed
        person["fee"] += fee
        if i == base:
            person["count_now"] += issued + canceled + failed
            person["fee_now"] += fee
    for cid, info in companies.items():     # 발행 준비를 한 회사는 아직 발행이 없어도 보인다
        if info["issuer"]:
            company_row(cid)

    out = []
    for row in rows.values():
        row["total_fee"] = sum(row["fees"])
        row["total_count"] = sum(row["counts"])
        row["total_issued"] = sum(row["issued"])
        row["total_canceled"] = sum(row["canceled"])
        row["total_failed"] = sum(row["failed"])
        row["total_pending"] = sum(row["pending"])
        row["fee_now"] = row["fees"][base]
        row["count_now"] = row["counts"][base]
        row["status"] = _status(row, now)
        row["cert_soon"] = bool(row["cert_expires"] and now <= row["cert_expires"] < now + timedelta(days=CERT_WARN_DAYS))
        out.append(row)
    out.sort(key=lambda r: (-r["fee_now"], -r["total_fee"], -r["count_now"], -r["total_count"], r["companyname"], r["companyid"]))
    # 사용자별: 기간 동안 한 건도 남지 않은 사람(뺀 건이 모두 되돌려진 경우 등)은 뺀다
    user_rows = [r for r in users.values() if r["count"] or r["fee"] or r["failed"] or r["pending"]]
    user_rows.sort(key=lambda r: (-r["fee"], -r["count"], r["companyname"], r["username"] or r["email"], r["email"]))

    trend = []
    for i, month in enumerate(months):
        trend.append({
            "month": month.strftime("%Y-%m"), "current": month == current, "in_progress": month >= current,
            "fee": sum(r["fees"][i] for r in out), "issued": sum(r["issued"][i] for r in out),
            "canceled": sum(r["canceled"][i] for r in out), "failed": sum(r["failed"][i] for r in out), "pending": sum(r["pending"][i] for r in out),
            "count": sum(r["counts"][i] for r in out), "companies": sum(1 for r in out if r["counts"][i] or r["fees"][i]),
        })
    return {
        "month_from": first.strftime("%Y-%m"), "month_to": last.strftime("%Y-%m"), "months": [t["month"] for t in trend],
        "current_month": current.strftime("%Y-%m"), "base_month": base_month.strftime("%Y-%m"),
        "summary": {
            "companies_now": trend[base]["companies"], "count_now": trend[base]["count"], "fee_now": trend[base]["fee"],
            "base_in_progress": base_month >= current,
            "period_fee": sum(t["fee"] for t in trend[:base + 1]), "period_count": sum(t["count"] for t in trend[:base + 1]),
            "ready_count": sum(1 for r in out if r["status"] in ("이용 중", "준비 완료")),
            "cert_soon_count": sum(1 for r in out if r["cert_soon"]),
            "expired_count": sum(1 for r in out if r["status"] == "인증서 만료"),
        },
        "trend": trend,
        "companies": [{**r, "cert_expires": r["cert_expires"].astimezone(KST).date().isoformat() if r["cert_expires"] else None} for r in out],
        "users": user_rows,
    }


def search_companies(keyword: str, limit: int = 10) -> list[dict]:
    """회사 조건 자동완성 (회사명 · 회사코드, 모스코 · 모스코 사업장 포함 — 사용량현황과 같게)."""
    text = (keyword or "").strip()
    if not text:
        return []
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    with _shared_db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT c.companyid, c.companyname FROM company01t c
               WHERE c.companyname ILIKE %(like)s OR c.companyid ILIKE %(like)s
               ORDER BY (c.companyname = %(text)s) DESC, (c.companyname ILIKE %(prefix)s) DESC, c.companyname, c.companyid
               LIMIT %(limit)s""",
            {"like": f"%{escaped}%", "prefix": f"{escaped}%", "text": text, "limit": limit},
        )
        return [{"ckey": cid, "customcode": cid, "customname": name or ""} for cid, name in cursor.fetchall()]
