"""대시보드 (메뉴: HOME) - 실제 전표로 계산.

숫자는 각 전용 화면과 같은 계산을 그대로 가져다 쓴다 → 화면끼리 숫자가 항상 같다.
  매출 · 비용 · 매출이익 · 월별 추이 : 매출이익 현황 (GrossProfitDashboard.dashboard)
  미수금 · 오래된 미수금 · 선급금     : 거래처 잔액 현황 (CustomerLedger.dashboard)
  매입                               : 매입 전표 공급가액 합계 (Inbound02t.supplyamt) − 매입반품 공급가 (매입반품한 날 기준)
  최근 전표                          : 매입 · 매출 전표 + 매입반품 · 매출반품 전표 (반품은 is_return, 금액 · 중량 마이너스)
  장기재고                           : 현재고(잔량 > 0) 의 입고일 · 기초재고일부터 오늘까지 경과일
                                       재고이동으로 생긴 재고는 처음 출처(입고 · 기초 · 가공)의 날짜를 쓴다.
권한: 항목마다 그 메뉴 권한이 있는 사용자에게만 내려준다 (계산은 같고, 권한 없는 항목은 응답에서 뺀다).
  매출 · 최근 매출 : 매출현황 · 매출등록 · 매출이익 메뉴     매입 · 최근 매입 : 매입현황 · 매입등록 메뉴
  현재고 · 장기재고 : 현재고현황 메뉴     매출이익 : 매출이익 메뉴     미수금 : 채권채무 메뉴
"""
import threading
from concurrent.futures import ThreadPoolExecutor
import time
from datetime import date
from decimal import Decimal

import db as _db
import report_cache
from services.outbound import GrossProfitDashboard as gross_profit_dashboard
from services.receiptpayment import CustomerLedger as customer_ledger

ZERO = Decimal("0")
STOCK_AGING = [
    ("m3", "3개월 이내", 0, 91),
    ("m6", "3~6개월", 92, 182),
    ("m9", "6~9개월", 183, 273),
    ("y1", "9개월~1년", 274, 365),
    ("over1", "1년 초과", 366, None),
]
LONG_TERM_DAYS = 366  # 1년 넘으면 장기재고

PROFIT_MENUS = {"GROSS_PROFIT_DASHBOARD", "GROSS_PROFIT"}
BALANCE_MENUS = {"CUSTOMER_BALANCE_DASHBOARD", "CUSTOMER_LEDGER"}
# 매출이익 화면에도 매출액이 나오므로 매출이익 메뉴가 있으면 매출도 보인다 (AI 대화의 전표 권한과 같은 기준)
SALES_MENUS = {"OUTBOUND_SEARCH", "OUTBOUND_REGISTER"} | PROFIT_MENUS
PURCHASE_MENUS = {"INBOUND_SEARCH", "INBOUND_REGISTER"}
STOCK_MENUS = {"STOCK_CURRENT"}


def _rows(cursor, sql, params):
    cursor.execute(sql, params)
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _num(value) -> float:
    return float(value or 0)


def _plain(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


# 재고 나이 기준일: 재고이동 재고는 처음 출처 행의 입고일(receiptdate), 나머지는 자기 입고일
_STOCK_SQL = """
SELECT s.itemcode, s.itemname, s.productname, s.materialname, s.surfacename,
       s.thickness, s.width, s.length, s.warehousecodename, s.customname,
       COALESCE(s.origintype, s.sourcetype) AS kind,
       COALESCE(o.receiptdate, s.receiptdate) AS agedate,
       s.weight, s.qty, COALESCE(s.costamt, 0) AS amount  -- 남은 원가금액 (운반비·가공원가 포함, 끝전까지 맞음)
FROM CurrentStock01t s
LEFT JOIN CurrentStock01t o
  ON s.originno IS NOT NULL AND o.companyid = s.companyid
 AND o.sourcetype = s.origintype AND o.sourceno = s.originno AND o.sourceline = s.originline
WHERE s.companyid = %(companyid)s AND s.weight > 0   -- (= COALESCE(weight,0) > 0, 부분 인덱스를 타도록)
  AND (%(cust)s::varchar IS NULL OR COALESCE(o.customcode, s.customcode) = %(cust)s::varchar)
"""


def _stock_aging(cursor, companyid: str, today: date, customcode: str | None = None) -> dict:
    lots = _rows(cursor, _STOCK_SQL, {"companyid": companyid, "cust": customcode})
    buckets = {key: {"key": key, "label": label, "weight": ZERO, "amount": ZERO, "lots": 0} for key, label, *_ in STOCK_AGING}
    unknown = {"key": "unknown", "label": "날짜 없음", "weight": ZERO, "amount": ZERO, "lots": 0}
    oldest = []
    total_weight = ZERO
    total_amount = ZERO
    for lot in lots:
        weight = lot["weight"] or ZERO
        amount = lot["amount"] or ZERO
        total_weight += weight
        total_amount += amount
        if lot["agedate"] is None:
            target = unknown
            days = None
        else:
            days = max((today - lot["agedate"]).days, 0)
            target = next(buckets[key] for key, _label, low, high in STOCK_AGING if days >= low and (high is None or days <= high))
        target["weight"] += weight
        target["amount"] += amount
        target["lots"] += 1
        if days is not None and days >= LONG_TERM_DAYS:
            oldest.append({**lot, "days": days})
    oldest.sort(key=lambda row: (-row["days"], -(row["weight"] or 0)))
    long_weight = sum((row["weight"] or ZERO for row in oldest), ZERO)
    long_amount = sum((row["amount"] or ZERO for row in oldest), ZERO)
    return {
        "total_weight": total_weight, "total_amount": total_amount, "lots": len(lots),
        "long_weight": long_weight, "long_amount": long_amount, "long_lots": len(oldest),
        "buckets": list(buckets.values()) + ([unknown] if unknown["lots"] else []),
        "oldest": oldest[:8],
    }


def _purchase_trend(cursor, companyid: str, months: list[str], customcode: str | None = None) -> list[dict]:
    """매출이익 현황 추이와 같은 12개월(YYYY-MM)의 월별 매입 공급가액 · 중량."""
    if not months:
        return []
    first = date(int(months[0][:4]), int(months[0][5:7]), 1)
    last_year, last_month = int(months[-1][:4]), int(months[-1][5:7])
    after = date(last_year + (last_month == 12), last_month % 12 + 1, 1)
    cursor.execute(
        """SELECT month, SUM(amount), SUM(weight) FROM (
               SELECT TO_CHAR(h.receptdate, 'YYYY-MM') AS month, d.supplyamt AS amount, d.weight
               FROM Inbound01t h JOIN Inbound02t d ON d.companyid = h.companyid AND d.receiptno = h.receiptno
               WHERE h.companyid = %(companyid)s AND h.receptdate >= %(first)s AND h.receptdate < %(after)s
                 AND (%(cust)s::varchar IS NULL OR h.customcode = %(cust)s::varchar)
               UNION ALL
               SELECT TO_CHAR(h.receptdate, 'YYYY-MM'), -d.supplyamt, -d.weight
               FROM inboundreturn01t h JOIN inboundreturn02t d ON d.companyid = h.companyid AND d.receiptno = h.receiptno
               WHERE h.companyid = %(companyid)s AND h.receptdate >= %(first)s AND h.receptdate < %(after)s
                 AND (%(cust)s::varchar IS NULL OR h.customcode = %(cust)s::varchar)
           ) AS m GROUP BY 1""",
        {"companyid": companyid, "first": first, "after": after, "cust": customcode},
    )
    found = {month: (amount, weight) for month, amount, weight in cursor.fetchall()}
    return [{"month": month, "amount": found.get(month, (ZERO, ZERO))[0], "weight": found.get(month, (ZERO, ZERO))[1]} for month in months]


def _purchase(cursor, companyid: str, date_from: date, date_to: date, head: str = "Inbound01t", line: str = "Inbound02t",
              customcode: str | None = None) -> dict:
    cursor.execute(
        f"""SELECT COALESCE(SUM(d.supplyamt), 0), COALESCE(SUM(d.weight), 0), COUNT(DISTINCT h.receiptno)
           FROM {head} h JOIN {line} d ON d.companyid = h.companyid AND d.receiptno = h.receiptno
           WHERE h.companyid = %(companyid)s AND h.receptdate BETWEEN %(date_from)s AND %(date_to)s
             AND (%(cust)s::varchar IS NULL OR h.customcode = %(cust)s::varchar)""",
        {"companyid": companyid, "date_from": date_from, "date_to": date_to, "cust": customcode},
    )
    amount, weight, count = cursor.fetchone()
    return {"amount": amount, "weight": weight, "count": count}


def _net_of_returns(cursor, companyid: str, date_from: date, date_to: date, total: dict, customcode: str | None = None) -> dict:
    """매입 합계에서 같은 기간 매입반품(공급가 · 중량)을 뺀다. 반품 금액은 return 에 따로 (카드 마우스 올림)."""
    returned = _purchase(cursor, companyid, date_from, date_to, "inboundreturn01t", "inboundreturn02t", customcode=customcode)
    return {**total, "amount": total["amount"] - returned["amount"], "weight": total["weight"] - returned["weight"],
            "gross_amount": total["amount"], "return": returned}


def _purchase_expense(cursor, companyid: str, date_from: date, date_to: date, customcode: str | None = None):
    """기간 매입 기타비용 공급가 (매입 카드 마우스 올림: 매입 공급가와 따로 보여 준다)."""
    cursor.execute(
        """SELECT COALESCE(SUM(x.supplyamt), 0), COUNT(*)
           FROM Inbound03t x JOIN Inbound01t h ON h.companyid = x.companyid AND h.receiptno = x.receiptno
           WHERE h.companyid = %(companyid)s AND h.receptdate BETWEEN %(date_from)s AND %(date_to)s
             AND (%(cust)s::varchar IS NULL OR h.customcode = %(cust)s::varchar)""",
        {"companyid": companyid, "date_from": date_from, "date_to": date_to, "cust": customcode},
    )
    amount, count = cursor.fetchone()
    return {"amount": amount, "count": count}


# 최근 전표: 전표 한 장 = 한 줄 (첫 품목 + 외 N건)
_RECENT_SQL = """
SELECT h.receiptno, h.receptdate, h.customname,
       MIN(d.itemname) FILTER (WHERE d.lineno = first.lineno) AS itemname,
       MIN(CONCAT_WS('×', NULLIF(TRIM(TO_CHAR(NULLIF(d.thickness, 0), 'FM999990.###')), ''),
                          NULLIF(TRIM(TO_CHAR(NULLIF(d.width, 0), 'FM999990.###')), ''),
                          NULLIF(TRIM(TO_CHAR(NULLIF(d.length, 0), 'FM9999990.###')), '')))
         FILTER (WHERE d.lineno = first.lineno) AS spec,
       MIN(d.thickness) FILTER (WHERE d.lineno = first.lineno) AS thickness,
       MIN(d.width) FILTER (WHERE d.lineno = first.lineno) AS width,
       MIN(d.length) FILTER (WHERE d.lineno = first.lineno) AS length,
       COUNT(d.lineno)::integer AS line_count,
       COALESCE(SUM(d.weight), 0) AS weight,
       COALESCE(SUM(d.supplyamt), 0) AS amount
FROM {head} h
JOIN {line} d ON d.companyid = h.companyid AND d.receiptno = h.receiptno
JOIN LATERAL (SELECT MIN(x.lineno) AS lineno FROM {line} x WHERE x.companyid = h.companyid AND x.receiptno = h.receiptno) first ON TRUE
WHERE h.companyid = %(companyid)s AND h.receptdate BETWEEN %(date_from)s AND %(date_to)s
  AND (%(cust)s::varchar IS NULL OR h.customcode = %(cust)s::varchar)
GROUP BY h.receiptno, h.receptdate, h.customname
ORDER BY h.receptdate DESC, h.receiptno DESC
LIMIT %(limit)s
"""


def _recent(cursor, head: str, line: str, companyid: str, date_from: date, date_to: date, limit: int = 30,
            customcode: str | None = None, return_head: str | None = None, return_line: str | None = None):
    """최근 전표 (일자 · 번호 역순). return_head/line 을 주면 반품 전표도 섞는다 (is_return, 금액 · 중량 마이너스)."""
    params = {"companyid": companyid, "date_from": date_from, "date_to": date_to, "limit": limit, "cust": customcode}
    rows = [{**row, "is_return": False} for row in _rows(cursor, _RECENT_SQL.format(head=head, line=line), params)]
    if return_head:
        for row in _rows(cursor, _RECENT_SQL.format(head=return_head, line=return_line), params):
            rows.append({**row, "is_return": True, "weight": -(row["weight"] or ZERO), "amount": -(row["amount"] or ZERO)})
        rows.sort(key=lambda row: (row["receptdate"], row["receiptno"]), reverse=True)
    return rows[:limit]


def overview(user: dict, date_from: date, date_to: date, today: date, is_admin: bool, customcode: str | None = None) -> dict:
    """customcode 가 있으면 모든 숫자를 그 거래처 하나로 (재고는 그 거래처에서 매입한 재고)."""
    menus = set(user.get("menuids") or [])
    can_profit = is_admin or bool(menus & PROFIT_MENUS)
    can_balance = is_admin or bool(menus & BALANCE_MENUS)
    can_sales = is_admin or bool(menus & SALES_MENUS)
    can_purchase = is_admin or bool(menus & PURCHASE_MENUS)
    can_stock = is_admin or bool(menus & STOCK_MENUS)
    # 결과 캐시 키: 회사 · 기간 · 오늘 · 거래처 · 볼 수 있는 항목(권한) — 그 회사 저장이 있으면 바로 무효 (report_cache.py)
    return _overview(user["companyid"], date_from, date_to, today, customcode or None, can_profit, can_balance,
                     can_sales=can_sales, can_purchase=can_purchase, can_stock=can_stock)


@report_cache.cached("home-overview")
def _overview(companyid: str, date_from: date, date_to: date, today: date, cust: str | None,
              can_profit: bool, can_balance: bool, can_sales: bool = True, can_purchase: bool = True,
              can_stock: bool = True) -> dict:
    # 가장 무거운 두 집계(매출이익 현황 · 미수 잔액)는 각자 연결로 동시에 계산하고, 그동안 나머지 집계를 한다.
    # (읽기만 하므로 순서와 상관없이 같은 숫자; 풀 연결을 최대 3개 쓴다)
    with ThreadPoolExecutor(max_workers=2) as pool:
        profit_future = pool.submit(gross_profit_dashboard.dashboard, companyid, date_from, date_to, cust,
                                    include_last_year=False)   # 홈은 전년 비교를 쓰지 않는다
        ledger_future = pool.submit(customer_ledger.dashboard, companyid, today, top_n=5, ckey=cust) if can_balance else None
        result = _overview_rest(companyid, date_from, date_to, today, cust, can_profit, can_balance,
                                profit_future, ledger_future)
    # 권한 없는 항목은 응답에서 뺀다 (계산은 그대로라 권한 있는 사람이 보는 숫자는 바뀌지 않는다)
    result["permissions"].update({"sales": can_sales, "purchase": can_purchase, "stock": can_stock})
    if not can_sales:
        result.pop("sales", None)
        result.pop("recent_outbound", None)
    if not can_purchase:
        result.pop("purchase", None)
        result.pop("recent_inbound", None)
    if not can_stock:
        result.pop("stock", None)
    return result


def _overview_rest(companyid, date_from, date_to, today, cust, can_profit, can_balance, profit_future, ledger_future) -> dict:
    with _db.connect() as connection, connection.cursor() as cursor:
        purchase = _net_of_returns(cursor, companyid, date_from, date_to,
                                   _purchase(cursor, companyid, date_from, date_to, customcode=cust), cust)
        purchase["expense"] = _purchase_expense(cursor, companyid, date_from, date_to, customcode=cust)
        # 비교: 매출이익 현황과 같은 '전월 같은 기간'
        prev_from, prev_to = gross_profit_dashboard.previous_period(date_from, date_to)
        purchase_prev = _net_of_returns(cursor, companyid, prev_from, prev_to,
                                        _purchase(cursor, companyid, prev_from, prev_to, customcode=cust), cust)
        sales_slips = _purchase(cursor, companyid, date_from, date_to, "Outbound01t", "Outbound02t", customcode=cust)["count"]
        stock = _stock_aging(cursor, companyid, today, cust)
        recent_inbound = _recent(cursor, "Inbound01t", "Inbound02t", companyid, date_from, date_to, customcode=cust,
                                 return_head="inboundreturn01t", return_line="inboundreturn02t")
        recent_outbound = _recent(cursor, "Outbound01t", "Outbound02t", companyid, date_from, date_to, customcode=cust,
                                  return_head="outboundreturn01t", return_line="outboundreturn02t")

    profit = profit_future.result()
    with _db.connect() as connection, connection.cursor() as cursor:
        purchase_trend = _purchase_trend(cursor, companyid, [row["month"] for row in profit["trend"]], cust)
    sales = {
        "total": {**{key: profit["total"].get(key) for key in ("sales", "sales_goods", "sales_plus", "weight", "line_count")}, "slips": sales_slips},
        "prev": {key: profit["prev_total"].get(key) for key in ("sales", "weight")},
        "trend": [{"month": row["month"], "sales": row["sales"], "weight": row["weight"]} for row in profit["trend"]],
    }
    result = {
        "period": {"date_from": date_from, "date_to": date_to, "prev_from": prev_from, "prev_to": prev_to, "today": today},
        "permissions": {"profit": can_profit, "balance": can_balance},
        "sales": sales,
        "purchase": {"total": purchase, "prev": purchase_prev, "trend": purchase_trend},
        "stock": stock,
        "recent_inbound": recent_inbound,
        "recent_outbound": recent_outbound,
    }
    if can_profit:
        total = profit["total"]
        losers = sorted((row for row in profit["customers"] if row["profit"] < 0), key=lambda row: row["profit"])
        result["profit"] = {
            "total": {key: total.get(key) for key in ("profit", "margin_rate", "cost", "sales", "cost_of_goods", "selling_cost",
                                                      "purchase_amt", "purchase_cost", "process_amt", "material_amt")},
            "prev": {key: profit["prev_total"].get(key) for key in ("profit", "margin_rate")},
            "trend": [{"month": row["month"], "profit": row["profit"], "cost": row["cost"], "sales": row["sales"], "margin_rate": row["margin_rate"]} for row in profit["trend"]],
            "loss_customers": [{"customname": row["customname"], "profit": row["profit"]} for row in losers[:5]],
            "loss_count": len(losers),
        }
    if can_balance:
        ledger = ledger_future.result()
        late = sum((row["amount"] for row in ledger["aging"] if row["key"] in ("d60", "d90", "over90")), ZERO)
        over90 = sum((row["amount"] for row in ledger["aging"] if row["key"] == "over90"), ZERO)
        prepaid = [row for row in ledger["attention"] if row["kind"] == "선급금"]
        result["balance"] = {
            "receivable": ledger["summary"]["receivable"], "payable": ledger["summary"]["payable"],
            "receivable_customers": ledger["summary"]["receivable_customers"],
            "trend": [{"month": row.get("month"), "recv": row.get("recv_balance")} for row in ledger["trend"]],
            "late": late, "over90": over90,
            "top_receivable": ledger["top_receivable"],
            "prepaid_count": len(prepaid), "prepaid_amount": sum((-(row["pay"] or ZERO) for row in prepaid), ZERO),
            # 미수금 카드 마우스 올림
            "recv_close_all": ledger["breakdown"]["recv_close_all"], "advance_amount": ledger["breakdown"]["advance_amount"],
            "advance_count": ledger["breakdown"]["advance_count"],
            "aging": [{"label": row["label"], "amount": row["amount"]} for row in ledger["aging"]],
        }
    return _plain(result)
