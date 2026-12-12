"""AI 업무비서가 쓰는 조회 도구 (읽기 전용) · 메뉴별 업무 안내.

권한 원칙 (서버가 강제한다 · 모델이 정하지 않는다)
  - 도구마다 필요한 메뉴권한(menus, 하나라도 있으면 됨)을 둔다. 화면 API 와 같은 메뉴다.
  - 사용자에게 권한이 없는 도구는 모델에 아예 보여주지 않고, 실행 직전에 한 번 더 검사한다.
  - 회사는 항상 로그인한 사용자의 companyid. 모델이 회사를 고를 수 있는 인자는 없다.
  - 숫자는 각 화면과 같은 계산 함수 · 같은 조건(_search_conditions 등)을 써서 화면 숫자와 같다.
  - 급여 · 휴가는 본인 것만 (12/09): my_payroll(나의급여) · my_leave(나의휴가)는 사람을 고르는 인자 없이 로그인 계정으로만 조회한다.
    다른 사람의 급여 · 휴가 · 인사(급여등록 · 급여대장 · 급여설정 · 인사기록부 · 휴가현황 · 휴가설정 · 계정관리 · 권한관리)는
    권한과 관계없이(모스코 MASTER 포함) 도구도 업무 안내도 두지 않는다. 결재함 조회도 다른 사람의 휴가신청서는 뺀다.
  - 다른 회사(고객사) 자료 화면(고객사관리 · 라이선스현황 · 사용량현황 · 타사재고현황 · 세금계산서 이용현황 · 충전금관리)은
    사용 방법 안내만 두고 자료는 조회하지 않는다. 문의게시판은 공지사항만 (문의 글은 다른 회사 글이 섞인다).
업무 안내(MENU_GUIDES)도 권한이 있는 메뉴 것만 모델에 준다.
"""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import db as _shared_db
import security as security_module
from services.ai.AIChatGuides import GUIDES as MENU_GUIDE_DATA   # 메뉴별 업무 안내 (요약 · 상세)
from services.ai.AIChatGuides import GUIDE_MENUS
from validation_messages import josa

KST = ZoneInfo("Asia/Seoul")
MAX_GROUPS = 30          # 묶음 결과 최대 줄 수 (나머지는 '기타' 합계)
MAX_RANGE_DAYS = 1100    # 기간 조회 상한 (약 3년)


class ToolError(Exception):
    """모델에게 그대로 돌려줄 수 있는 안내 (내부 정보 없음)."""


# ── 공통 ─────────────────────────────────────────────────────────────
def _num(value: Any) -> float | int | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(round(value, 4))
    if isinstance(value, float):
        return round(value, 4)
    return value


def to_jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(v) for v in value]
    if isinstance(value, Decimal):
        return _num(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def today_kst() -> date:
    return datetime.now(KST).date()


def _text(value: Any, limit: int = 100) -> str:
    return str(value or "").strip()[:limit]


def _parse_date(value: Any, label: str) -> date:
    text = _text(value, 10)
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        raise ToolError(f"{josa(label, '은는')} YYYY-MM-DD 형식이어야 합니다.") from error


def _period(args: dict) -> tuple[date, date]:
    date_from = _parse_date(args.get("date_from"), "시작일")
    date_to = _parse_date(args.get("date_to"), "종료일")
    if date_from > date_to:
        raise ToolError("시작일이 종료일보다 늦습니다.")
    if (date_to - date_from).days > MAX_RANGE_DAYS:
        raise ToolError("조회 기간은 3년 이내로 지정해 주세요.")
    return date_from, date_to


def _ym(value: Any, label: str) -> str:
    text = _text(value, 7)
    if not re.fullmatch(r"\d{4}-\d{2}", text) or not 1 <= int(text[5:]) <= 12:
        raise ToolError(f"{label}은 YYYY-MM 형식이어야 합니다.")
    return text


def _fold_groups(rows: list[dict], measures: tuple[str, ...]) -> dict:
    """MAX_GROUPS 줄까지 보이고 나머지는 '기타'로 합친다 (합계가 맞게)."""
    shown = rows[:MAX_GROUPS]
    rest = rows[MAX_GROUPS:]
    out = {"group_count": len(rows), "groups": shown}
    if rest:
        out["others"] = {"label": f"기타 {len(rest)}개", **{m: _num(sum((r.get(m) or 0) for r in rest)) for m in measures}}
    return out


# ── 현재고 ───────────────────────────────────────────────────────────
_STOCK_GROUPS = {
    "none": [],
    "item": ["stock.itemname", "stock.materialname"],
    "spec": ["stock.itemname", "stock.materialname", "stock.thickness", "stock.width", "stock.length"],
    "warehouse": ["stock.warehousecodename"],
}
_STOCK_LABELS = {
    "stock.itemname": "itemname", "stock.materialname": "materialname", "stock.thickness": "thickness",
    "stock.width": "width", "stock.length": "length", "stock.warehousecodename": "warehouse",
}


def _stock_summary(user: dict, args: dict) -> dict:
    from services.inventory import CurrentStock as stock_module

    group_by = args.get("group_by") if args.get("group_by") in _STOCK_GROUPS else "none"
    with _shared_db.connect() as connection, connection.cursor() as cursor:
        source_lines = stock_module._uses_source_lines(cursor)
        where, params = stock_module._current_stock_conditions(
            user["companyid"], itemcode="", itemname="", thickness=_text(args.get("thickness"), 30),
            width=_text(args.get("width"), 30), length=_text(args.get("length"), 30),
            warehousecode="", warehousecodename="", source_lines=source_lines,
            item_search=_text(args.get("item_search"), 150), warehouse_search=_text(args.get("warehouse_search"), 100),
        )
        amount_sql = "COALESCE(SUM(stock.costamt), 0)" if source_lines else "NULL::numeric"
        columns = _STOCK_GROUPS[group_by]
        select_cols = "".join(f"{c} AS {_STOCK_LABELS[c]}, " for c in columns)
        group_sql = f"GROUP BY {', '.join(columns)}" if columns else ""
        cursor.execute(
            f"""SELECT {select_cols} COUNT(*) AS lot_count, COALESCE(SUM(stock.qty), 0) AS qty,
                       COALESCE(SUM(stock.weight), 0) AS weight, {amount_sql} AS stock_amount
                  FROM CurrentStock01t AS stock WHERE {where} {group_sql}
                 ORDER BY weight DESC""",
            params,
        )
        names = [c[0] for c in cursor.description]
        rows = [{k: _num(v) for k, v in zip(names, row)} for row in cursor.fetchall()]
    measures = ("lot_count", "qty", "weight", "stock_amount")
    totals = {m: _num(sum((r.get(m) or 0) for r in rows)) for m in measures}
    result = {"as_of": today_kst().isoformat(), "unit_note": "weight 는 kg, stock_amount 는 재고금액(원가, 원)", "totals": totals}
    if columns:
        result.update(_fold_groups(rows, measures))
    return result


# ── 매입 · 매출 현황 ──────────────────────────────────────────────────
_TRADE_GROUPS = {
    "none": None,
    "customer": ("r.customname", "customer"),
    "month": ("TO_CHAR(r.receptdate, 'YYYY-MM')", "month"),
    "item": ("COALESCE(r.itemname, '') || CASE WHEN r.materialname IS NULL THEN '' ELSE ' ' || r.materialname END", "item"),
    "warehouse": ("r.warehousecodename", "warehouse"),
}


def _trade_summary(kind: str, user: dict, args: dict) -> dict:
    date_from, date_to = _period(args)
    group_by = args.get("group_by") if args.get("group_by") in _TRADE_GROUPS else "none"
    customer = _text(args.get("customer"), 150)
    iteminfo = _text(args.get("item_search"), 150)
    warehouse = _text(args.get("warehouse"), 100)
    if kind == "inbound":
        from services.inbound import InboundSearch as search_module
        from services.inbound import InboundRegister as register_module

        rows_sql = search_module._rows_sql(False, False)
        where_sql, params = search_module._search_conditions(
            user["companyid"], date_from, date_to, "", customer, warehouse, "", "", "", "", iteminfo,
        )
        # 매입현황 요약과 같은 합계: 수량 · 중량(톤 단위는 kg 환산) · 합계금액(unitamt)
        measures_sql = ("COUNT(DISTINCT r.receiptno) AS receipt_count, COALESCE(SUM(r.qty), 0) AS qty, "
                        "COALESCE(SUM(r.weight), 0) AS weight, COALESCE(SUM(r.supplyamt), 0) AS supply_amount, "
                        "COALESCE(SUM(r.unitamt), 0) AS total_amount")
        measures = ("receipt_count", "qty", "weight", "supply_amount", "total_amount")
        connect = register_module._connect
        note = "매입현황(INBOUND_SEARCH)과 같은 기준. 매입 상세 + 매입 기타비용. total_amount = 합계금액(공급가+부가세), supply_amount = 공급가, weight 는 kg"
    else:
        from services.outbound import OutboundSearch as search_module
        from services.outbound import OutboundRegister as register_module

        rows_sql = search_module._ROWS_SQL
        where_sql, params = search_module._search_conditions(
            user["companyid"], date_from, date_to, "", "", "", "", "", customer, warehouse, iteminfo,
        )
        # 매출현황 요약과 같은 합계: 중량 = 총중량, 합계금액 = 매출 + 기타비용 '아니오', 비용(-) = 기타비용 '예'
        measures_sql = ("COUNT(DISTINCT r.receiptno) AS receipt_count, COALESCE(SUM(r.qty), 0) AS qty, "
                        "COALESCE(SUM(r.totalweight), 0) AS weight, COALESCE(SUM(r.supplyamt), 0) AS supply_amount, "
                        "COALESCE(SUM(r.unitamt), 0) AS total_amount, COALESCE(SUM(r.costamt), 0) AS cost_amount")
        measures = ("receipt_count", "qty", "weight", "supply_amount", "total_amount", "cost_amount")
        connect = register_module._connect
        note = ("매출현황(OUTBOUND_SEARCH)과 같은 기준. total_amount = 매출 합계금액(공급가+부가세, 기타비용 '아니오' 포함), "
                "supply_amount = 공급가, cost_amount = 비용(-)(기타비용 '예'), weight 는 kg")

    group = _TRADE_GROUPS[group_by]
    with connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"SELECT {measures_sql} FROM ({rows_sql}) AS r WHERE {where_sql}", params)
        names = [c[0] for c in cursor.description]
        totals = {k: _num(v) for k, v in zip(names, cursor.fetchone())}
        groups = []
        if group:
            expr, label = group
            order = f"{label}" if group_by == "month" else "total_amount DESC"
            cursor.execute(
                f"""SELECT {expr} AS {label}, {measures_sql}
                      FROM ({rows_sql}) AS r WHERE {where_sql}
                     GROUP BY 1 ORDER BY {order}""",
                params,
            )
            names = [c[0] for c in cursor.description]
            groups = [{k: _num(v) for k, v in zip(names, row)} for row in cursor.fetchall()]
    result = {"period": {"date_from": date_from.isoformat(), "date_to": date_to.isoformat()},
              "filters": {"customer": customer, "item_search": iteminfo, "warehouse": warehouse},
              "note": note, "totals": totals}
    if group:
        # 월별은 순서가 중요하므로 자르지 않는다 (최대 37개월)
        result.update({"group_count": len(groups), "groups": groups} if group_by == "month" else _fold_groups(groups, measures))
    return result


# ── 매출이익 ─────────────────────────────────────────────────────────
def _gross_profit(user: dict, args: dict) -> dict:
    from services.outbound import GrossProfitDashboard as dashboard_module

    date_from, date_to = _period(args)
    if (date_to - date_from).days > 366:
        raise ToolError("매출이익 조회 기간은 1년 이내로 지정해 주세요.")
    data = dashboard_module.dashboard(user["companyid"], date_from, date_to, None)
    keep = ("sales", "cost", "profit", "margin_rate", "weight", "sales_per_ton", "profit_per_ton")
    pick = lambda row: {k: _num(row.get(k)) for k in keep if k in row}  # noqa: E731
    customer = _text(args.get("customer"), 100)
    customers = [
        {"customcode": r.get("customcode"), "customname": r.get("customname"), **pick(r),
         "prev_sales": _num(r.get("prev_sales")), "prev_profit": _num(r.get("prev_profit")), "share": _num(r.get("share"))}
        for r in data.get("customers") or []
        if not customer or customer in str(r.get("customname") or "") or customer == str(r.get("customcode") or "")
    ]
    total = data.get("total") or {}
    return {
        "period": to_jsonable(data.get("period")),
        "note": "매출이익률분석과 같은 계산. 공급가(부가세 제외) 기준. 매출 = 매출금액+매출비용(+), 비용 = 매입원가+판매비용, "
                "순이익(profit) = 매출 − 비용, margin_rate(%) = 순이익 ÷ 매출 × 100, weight 는 kg, *_per_ton 은 원/톤, "
                "purchase_return_profit = 매입반품에서 돌려받지 못한 매입 부대비 손익(순이익에는 포함, 거래처별 목록 · 손해 본 거래처에는 없음)",
        "total": {**pick(total), "customer_count": total.get("customer_count"),
                  "loss_customer_count": total.get("loss_customer_count"), "loss_amount": _num(total.get("loss_amount")),
                  "purchase_return_profit": _num(total.get("purchase_return_profit"))},
        "prev_total": pick(data.get("prev_total") or {}),
        "yoy_total": pick(data.get("yoy_total") or {}),
        "customer_filter": customer,
        "customers": customers[:MAX_GROUPS],
        "customer_count": len(customers),
        "trend_12_months": [{"month": r.get("month"), **pick(r), "ly_sales": _num(r.get("ly_sales")),
                             "ly_profit": _num(r.get("ly_profit"))} for r in data.get("trend") or []],
    }


# ── 채권 · 채무 ──────────────────────────────────────────────────────
def _receivable_payable(user: dict, args: dict) -> dict:
    from services.receiptpayment import CustomerLedger as ledger_module

    as_of = _parse_date(args["as_of"], "기준일") if args.get("as_of") else today_kst()
    with_vat = bool(args.get("with_vat"))
    data = ledger_module.dashboard(user["companyid"], as_of, with_vat=with_vat, date_from=None, ckey=None)
    data = to_jsonable(data)
    trim = lambda rows, n=15: (rows or [])[:n]  # noqa: E731
    return {
        "as_of": data.get("as_of"),
        "note": ("거래처원장과 같은 계산. 금액 기준 = " + ("합계금액(공급가+부가세)" if with_vat else "공급가(부가세 제외)")
                 + ". receivable = 받을 돈(미수금), payable = 줄 돈(미지급금)"),
        "summary": data.get("summary"),
        "top_receivable": trim(data.get("top_receivable")),
        "top_payable": trim(data.get("top_payable")),
        "aging": [{k: v for k, v in (row or {}).items() if k in ("label", "amount", "customer_count")}
                  for row in data.get("aging") or []],
        "overdue": trim(data.get("overdue")),
        "trend": data.get("trend"),
    }


# ── 공통: 목록 · 전표를 모델에 줄 크기로 ──────────────────────────────
_DROP_KEYS = {"companyid", "companyname", "created_at", "updated_at", "createdat", "updatedat", "updated_by",
              "stocksourcetype", "stocksourceno", "stocksourceline", "source_lineno", "subulyn", "edit_lock",
              "min_receptdate", "header_created_at", "header_updated_at"}
MAX_LIST_ROWS = 30
MAX_DOC_LINES = 50


def _slim(row: dict, drop: set[str] = frozenset()) -> dict:
    """빈 값 · 내부 칸을 빼고 JSON 으로 (모델 입력을 줄인다)."""
    out = {}
    for key, value in (row or {}).items():
        if key in _DROP_KEYS or key in drop or value is None or value == "":
            continue
        if isinstance(value, (list, dict)):
            continue
        out[key] = value.strip() if isinstance(value, str) else to_jsonable(value)   # char 칸의 뒤 공백 ('Y         ')
    return out


def _optional_period(args: dict) -> tuple[date | None, date | None]:
    if not args.get("date_from") and not args.get("date_to"):
        return None, None
    if not args.get("date_from") or not args.get("date_to"):
        raise ToolError("시작일과 종료일을 함께 지정해 주세요.")
    return _period(args)


# ── 수금 · 지급 ─────────────────────────────────────────────────────
_RP_TYPES = {"RECEIPT": "수금", "PAYMENT": "지급"}
_RP_MEASURES = ("totalamt", "settleamt", "ledgeramt", "cashamt", "instrumentamt", "bankamt", "cardamt", "offsetamt")


def _receipt_payment_summary(user: dict, args: dict) -> dict:
    from services.receiptpayment import ReceiptPayment as rp_module

    date_from, date_to = _period(args)
    customer = _text(args.get("customer"), 150)
    kind = args.get("transactiontype") if args.get("transactiontype") in _RP_TYPES else ""
    group_by = args.get("group_by") if args.get("group_by") in {"none", "customer", "month"} else "none"
    # 수금/지급 현황 화면과 같은 함수로 전표를 모두 읽어 묶는다 (전표 5,000장까지)
    docs, summary, page = [], None, 1
    while True:
        data = rp_module.list_documents(user["companyid"], page, 200, date_from, date_to, "", customer, kind)
        summary = summary or data.get("summary")
        docs.extend(data.get("documents") or [])
        if len(docs) >= int(data.get("total") or 0) or not data.get("documents"):
            break
        if len(docs) >= 5000:
            raise ToolError("전표가 너무 많습니다. 기간이나 거래처를 좁혀 주세요.")
        page += 1
    result = {
        "period": {"date_from": date_from.isoformat(), "date_to": date_to.isoformat()},
        "filters": {"customer": customer, "transactiontype": _RP_TYPES.get(kind, "전체")},
        "note": ("수금지급현황과 같은 기준 (원). totalamt = 자금 합계(현금+수표·어음+은행+카드), settleamt = 상계 · 잡손실 · 잡이익, "
                 "ledgeramt = 전표 합계(= totalamt + settleamt, 거래처원장에서 미수/미지급을 줄이는 금액)"),
        "summary": to_jsonable(summary),
        "document_count": len(docs),
    }
    if group_by != "none":
        groups: dict[tuple, dict] = {}
        for doc in docs:
            label = doc.get("customname") if group_by == "customer" else str(doc.get("receiptdate"))[:7]
            key = (label, doc.get("transactiontype"))
            row = groups.setdefault(key, {group_by: label, "type": _RP_TYPES.get(doc.get("transactiontype"), ""), "documents": 0,
                                          **{m: 0 for m in _RP_MEASURES}})
            row["documents"] += 1
            for m in _RP_MEASURES:
                row[m] += float(doc.get(m) or 0)
        rows = [{k: _num(v) if isinstance(v, float) else v for k, v in r.items()} for r in groups.values()]
        if group_by == "month":
            rows.sort(key=lambda r: (r["month"], r["type"]))
            result.update({"group_count": len(rows), "groups": rows})
        else:
            rows.sort(key=lambda r: -(r["ledgeramt"] or 0))
            result.update(_fold_groups(rows, ("documents",) + _RP_MEASURES))
    result["recent_documents"] = [
        {**_slim(doc, {"description", "created_by", "line_count"}), "type": _RP_TYPES.get(doc.get("transactiontype"), "")}
        for doc in sorted(docs, key=lambda d: (str(d.get("receiptdate")), d.get("receiptno")), reverse=True)[:10]
    ]
    return result


# ── 재고수불 (입고 · 출고 · 가공 · 이동) ───────────────────────────────
_INIO_GROUPS = {
    "none": None,
    "item": ("COALESCE(i.itemname, '') || CASE WHEN i.materialname IS NULL THEN '' ELSE ' ' || i.materialname END", "item"),
    "month": ("TO_CHAR(i.iniodate, 'YYYY-MM')", "month"),
    "warehouse": ("i.warehousecodename", "warehouse"),
    "customer": ("i.customname", "customer"),
}


def _stock_movement(user: dict, args: dict) -> dict:
    from services.inventory import IniopStock as iniop_module

    date_from, date_to = _period(args)
    group_by = args.get("group_by") if args.get("group_by") in _INIO_GROUPS else "none"
    where, params = iniop_module._conditions(
        user["companyid"], date_from, date_to, "", "", "", "", "", "", _text(args.get("thickness"), 30),
        _text(args.get("width"), 30), _text(args.get("length"), 30), "", "",
        item_search=_text(args.get("item_search"), 150), warehouse_search=_text(args.get("warehouse_search"), 100),
    )
    group = _INIO_GROUPS[group_by]
    select = f"{group[0]} AS {group[1]}, " if group else ""
    group_sql = "GROUP BY 1, i.iniokind, i.iniotype" if group else "GROUP BY i.iniokind, i.iniotype"
    with _shared_db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT {select} i.iniokind, i.iniotype, COUNT(*) AS lines, COALESCE(SUM(i.qty), 0) AS qty,
                       COALESCE(SUM(i.weight), 0) AS weight, COALESCE(SUM(i.costamt), 0) AS costamt
                  FROM Iniop01t AS i WHERE {where} {group_sql}""",
            params,
        )
        names = [c[0] for c in cursor.description]
        raw = [dict(zip(names, row)) for row in cursor.fetchall()]
    kinds = iniop_module.KIND_NAMES
    by_kind: dict[str, dict] = {}
    for row in raw:
        k = by_kind.setdefault(row["iniokind"], {"kind": kinds.get(row["iniokind"], row["iniokind"]), "lines": 0, "qty": 0, "weight": 0, "costamt": 0})
        for m in ("lines", "qty", "weight", "costamt"):
            k[m] += row[m] or 0
    result = {
        "period": {"date_from": date_from.isoformat(), "date_to": date_to.isoformat()},
        "note": "재고수불현황과 같은 자료(Iniop01t). 기초 · 매입입고 · 가공입고 · 이동입고 · 매출반품은 들어온 것, "
                "매출출고 · 가공투입 · 이동출고 · 매입반품은 나간 것. "
                "weight 는 kg, costamt 는 원가(원)",
        "by_kind": [{key: _num(v) if not isinstance(v, str) else v for key, v in row.items()} for row in by_kind.values()],
    }
    if group:
        label = group[1]
        merged: dict[str, dict] = {}
        for row in raw:
            g = merged.setdefault(row[label] or "", {label: row[label] or "", "in_weight": 0, "out_weight": 0, "in_qty": 0, "out_qty": 0})
            direction = "out" if row["iniotype"] == "OUT" else "in"   # PUR_RET(매입반품)은 OUT, SAL_RET(매출반품)은 IN
            g[f"{direction}_weight"] += row["weight"] or 0
            g[f"{direction}_qty"] += row["qty"] or 0
        rows = [{k: _num(v) if not isinstance(v, str) else v for k, v in r.items()} for r in merged.values()]
        if group_by == "month":
            rows.sort(key=lambda r: r["month"])
            result.update({"group_count": len(rows), "groups": rows})
        else:
            rows.sort(key=lambda r: -((r["in_weight"] or 0) + (r["out_weight"] or 0)))
            result.update(_fold_groups(rows, ("in_weight", "out_weight", "in_qty", "out_qty")))
    return result


# ── 재고이동 ─────────────────────────────────────────────────────────
def _transfer_summary(user: dict, args: dict) -> dict:
    from services.inoutmove import inoutmoveSearch as move_module

    date_from, date_to = _period(args)
    filters = dict(fromwarehouse=_text(args.get("from_warehouse"), 100), towarehouse=_text(args.get("to_warehouse"), 100),
                   iteminfo=_text(args.get("item_search"), 150))
    details = move_module.list_transfer_details(user["companyid"], 1, 1, date_from, date_to, **filters)
    docs = move_module.list_transfer_documents(user["companyid"], 1, MAX_LIST_ROWS, date_from, date_to, **filters)
    return {
        "period": {"date_from": date_from.isoformat(), "date_to": date_to.isoformat()},
        "note": "재고이동현황과 같은 자료. weight 는 kg",
        "summary": to_jsonable(details.get("summary")),
        "document_count": docs.get("total"),
        "documents": [_slim(d, {"fromwarehousecode", "towarehousecode", "description"}) for d in docs.get("items") or []],
    }


# ── 전표 검색 · 상세 (종류마다 그 메뉴 권한) ─────────────────────────────
DOC_KINDS = {
    "inbound": ("매입", ("INBOUND_SEARCH", "INBOUND_REGISTER")),
    "outbound": ("매출", ("OUTBOUND_SEARCH", "OUTBOUND_REGISTER")),
    "receipt_payment": ("수금/지급", ("RECEIPT_PAYMENT_SEARCH", "RECEIPT_PAYMENT")),
    "transfer": ("재고이동", ("INOUTMOVE_SEARCH", "INOUTMOVE_REGISTER")),
    "process": ("재고가공", ("ITEM_PROCESS_SEARCH", "ITEM_PROCESS_REGISTER")),
    "inbound_return": ("매입반품", ("INBOUND_RETURN",)),
    "outbound_return": ("매출반품", ("OUTBOUND_RETURN",)),
}
_DOC_MENUS = tuple(m for _, menus in DOC_KINDS.values() for m in menus)


def doc_kinds_for(user: dict) -> list[str]:
    return [kind for kind, (_, menus) in DOC_KINDS.items() if allowed(user, menus)]


def _doc_kind(user: dict, args: dict) -> str:
    kind = args.get("kind")
    if kind not in DOC_KINDS:
        raise ToolError("전표 종류를 확인해 주세요.")
    if not allowed(user, DOC_KINDS[kind][1]):
        raise ToolError(f"{DOC_KINDS[kind][0]} 메뉴 권한이 없어 조회할 수 없습니다.")
    return kind


def _trade_documents(kind: str, user: dict, date_from, date_to, customer: str, keyword: str) -> dict:
    """매입 · 매출: 현황 화면과 같은 행(_rows_sql)을 전표번호로 묶는다."""
    if kind == "inbound":
        from services.inbound import InboundSearch as search_module
        from services.inbound import InboundRegister as register_module
        rows_sql = search_module._rows_sql(False, False)
        where_sql, params = search_module._search_conditions(
            user["companyid"], date_from, date_to, keyword if keyword.upper().startswith("IN") else "", customer, "", "", "", "", "",
            "" if keyword.upper().startswith("IN") else keyword)
        weight = "r.weight"
    else:
        from services.outbound import OutboundSearch as search_module
        from services.outbound import OutboundRegister as register_module
        rows_sql = search_module._ROWS_SQL
        where_sql, params = search_module._search_conditions(
            user["companyid"], date_from, date_to, keyword if keyword.upper().startswith("OUT") else "", "", "", "", "", customer, "",
            "" if keyword.upper().startswith("OUT") else keyword)
        weight = "r.totalweight"
    with register_module._connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT r.receiptno, MIN(r.receptdate) AS date, MAX(r.customname) AS customer, COUNT(*) AS lines,
                       COALESCE(SUM(r.qty), 0) AS qty, COALESCE(SUM({weight}), 0) AS weight,
                       COALESCE(SUM(r.supplyamt), 0) AS supply_amount, COALESCE(SUM(r.unitamt), 0) AS total_amount,
                       COUNT(*) OVER () AS document_count
                  FROM ({rows_sql}) AS r WHERE {where_sql}
                 GROUP BY r.receiptno ORDER BY date DESC, r.receiptno DESC LIMIT %s""",
            (*params, MAX_LIST_ROWS),
        )
        names = [c[0] for c in cursor.description]
        rows = [dict(zip(names, row)) for row in cursor.fetchall()]
    count = rows[0]["document_count"] if rows else 0
    return {"document_count": count, "documents": [_slim({k: v for k, v in r.items() if k != "document_count"}) for r in rows]}


def _document_search(user: dict, args: dict) -> dict:
    kind = _doc_kind(user, args)
    date_from, date_to = _optional_period(args)
    if date_from is None:
        date_to = today_kst()
        date_from = date_to.replace(day=1) if not args.get("keyword") else date(date_to.year - 3, 1, 1)
    customer, keyword = _text(args.get("customer"), 150), _text(args.get("keyword"), 100)
    if kind in {"inbound", "outbound"}:
        data = _trade_documents(kind, user, date_from, date_to, customer, keyword)
    elif kind == "receipt_payment":
        from services.receiptpayment import ReceiptPayment as rp_module
        raw = rp_module.list_documents(user["companyid"], 1, MAX_LIST_ROWS, date_from, date_to, keyword, customer, "")
        data = {"document_count": raw.get("total"),
                "documents": [{**_slim(d, {"description", "line_count"}), "type": _RP_TYPES.get(d.get("transactiontype"), "")}
                              for d in raw.get("documents") or []]}
    elif kind in {"inbound_return", "outbound_return"}:
        if kind == "inbound_return":
            from services.inbound import InboundReturn as return_module
        else:
            from services.outbound import OutboundReturn as return_module
        raw = return_module.list_returns(user["companyid"], 1, MAX_LIST_ROWS, keyword or customer, date_from, date_to)
        data = {"document_count": raw.get("total"),
                "documents": [_slim(d, {"created_at", "created_by"}) for d in raw.get("items") or []]}
    elif kind == "transfer":
        from services.inoutmove import inoutmoveSearch as move_module
        raw = move_module.list_transfer_documents(user["companyid"], 1, MAX_LIST_ROWS, date_from, date_to,
                                                  receiptno=keyword, iteminfo="" if keyword.upper().startswith("MV") else "")
        data = {"document_count": raw.get("total"), "documents": [_slim(d, {"fromwarehousecode", "towarehousecode"}) for d in raw.get("items") or []]}
    else:
        from services.process import ItemProcess as process_module
        raw = process_module.list_documents(user["companyid"], 1, MAX_LIST_ROWS, date_from, date_to, keyword, customer)
        data = {"document_count": raw.get("total"), "documents": [_slim(d) for d in raw.get("items") or []]}
    return {"kind": DOC_KINDS[kind][0], "period": {"date_from": date_from.isoformat(), "date_to": date_to.isoformat()},
            "filters": {"customer": customer, "keyword": keyword},
            "note": f"최근 순 최대 {MAX_LIST_ROWS}건. 전표 한 장의 품목은 document_detail 로 본다. weight 는 kg, 금액은 원", **data}


def _document_detail(user: dict, args: dict) -> dict:
    kind = _doc_kind(user, args)
    receiptno = _text(args.get("receiptno"), 100)
    if not receiptno:
        raise ToolError("전표번호를 알려 주세요.")
    companyid = user["companyid"]
    if kind == "inbound":
        from services.inbound import InboundRegister as module
        doc = module.get_receipt(companyid, receiptno)
    elif kind == "outbound":
        from services.outbound import OutboundRegister as module
        doc = module.get_receipt(companyid, receiptno)
    elif kind == "receipt_payment":
        from services.receiptpayment import ReceiptPayment as module
        doc = module.get_document(companyid, receiptno)
    elif kind == "inbound_return":
        from services.inbound import InboundReturn as module
        doc = module.get_return(companyid, receiptno)
    elif kind == "outbound_return":
        from services.outbound import OutboundReturn as module
        doc = module.get_return(companyid, receiptno)
    elif kind == "transfer":
        from services.inoutmove import inoutmoveSearch as module
        doc = module.get_transfer_document(companyid, receiptno)
    else:
        from services.process import ItemProcessRegister as module
        doc = module.get_document(companyid, receiptno)
    if not doc:
        return {"error": f"{DOC_KINDS[kind][0]} 전표 {josa(receiptno, '을를')} 찾을 수 없습니다."}
    if kind == "process":
        # 가공: 헤더 + 원소재(source)마다 만든 가공품(products)
        drop = {"levelno", "parentlineno", "sourcelineno", "processid", "can_edit", "planno", "created_by"}
        lines = []
        for group in doc.get("sources") or []:
            source = group.get("source") or {}
            lines.append({**_slim(source, drop), "role": "원소재(투입)"})
            lines.extend({**_slim(product, drop), "role": "가공품"} for product in group.get("products") or [])
        out = {"kind": DOC_KINDS[kind][0], "header": _slim(doc.get("header") or {}, {"can_edit"}),
               "lines": lines[:MAX_DOC_LINES], "note": "재고가공 화면과 같은 자료. 원소재 아래 줄이 그 원소재로 만든 가공품. weight 는 kg, 금액은 원"}
        if len(lines) > MAX_DOC_LINES:
            out["lines_more"] = len(lines) - MAX_DOC_LINES
        return out
    out = {"kind": DOC_KINDS[kind][0], "header": _slim(doc, {"items", "expenses"})}
    for key in ("items", "expenses", "lines", "details", "products", "materials"):
        rows = doc.get(key)
        if isinstance(rows, list) and rows:
            out[key] = [_slim(r, {"receiptno", "processno", "receptdate", "customcode", "customname", "current_qty", "current_weight"})
                        for r in rows[:MAX_DOC_LINES]]
            if len(rows) > MAX_DOC_LINES:
                out[f"{key}_more"] = len(rows) - MAX_DOC_LINES
    out["note"] = "전표 화면과 같은 자료. weight 는 kg, 금액은 원"
    return out


# ── 수표 · 어음 ─────────────────────────────────────────────────────
_INSTRUMENT_KIND_LABELS = {"RECEIVABLE": "받을어음(보유)", "PAYABLE": "지급어음(발행)", "ENDORSED_OUT": "배서양도", "RETURNED_OWN": "회수된 자수어음",
                           "UNSPECIFIED": "미지정"}


def _instrument_summary(user: dict, args: dict) -> dict:
    from services.receiptpayment import InstrumentStatus as instrument_module

    kind = args.get("kind") if args.get("kind") in {"RECEIVABLE", "PAYABLE"} else ""
    maturity_from = _parse_date(args["maturity_from"], "만기 시작일") if args.get("maturity_from") else None
    maturity_to = _parse_date(args["maturity_to"], "만기 종료일") if args.get("maturity_to") else None
    status = "ALL" if args.get("include_closed") else "OPEN"
    data = instrument_module.list_instruments(user["companyid"], 1, MAX_LIST_ROWS, kind=kind, status=status,
                                              maturity_from=maturity_from, maturity_to=maturity_to,
                                              customer=_text(args.get("customer"), 150))
    summary = data.get("summary") or {}
    cards = {key: _slim(summary.get(key) or {}) for key in ("held_receivable", "unpaid_payable", "due_30", "dishonored")}
    return {
        "as_of": today_kst().isoformat(),
        "note": ("어음수표현황과 같은 자료 (원). held_receivable = 보유 중인 받을어음, unpaid_payable = 결제 전 지급어음, "
                 "due_30 = 30일 안 만기, dishonored = 부도. 목록은 만기 가까운 순"),
        "filters": {"kind": _INSTRUMENT_KIND_LABELS.get(kind, "전체"), "open_only": status == "OPEN"},
        "cards": cards,
        "maturity_buckets": to_jsonable(data.get("aging")),
        "count": data.get("total"), "total_amount": _num(data.get("total_amount")),
        "items": [{**_slim(r, {"custodyaccount", "custodybank", "description", "lineno", "processmemo"}),
                   "kind": _INSTRUMENT_KIND_LABELS.get(r.get("kind"), r.get("kind"))} for r in data.get("items") or []],
    }


# ── 재고가공 · 가공주문 ───────────────────────────────────────────────
def _process_summary(user: dict, args: dict) -> dict:
    from services.process import ItemProcess as process_module

    date_from, date_to = _period(args)
    data = process_module.list_documents(user["companyid"], 1, MAX_LIST_ROWS, date_from, date_to, "",
                                         _text(args.get("customer"), 150), _text(args.get("warehouse"), 100),
                                         _text(args.get("item_search"), 150))
    return {
        "period": {"date_from": date_from.isoformat(), "date_to": date_to.isoformat()},
        "note": "재고가공현황과 같은 자료. 금액 = 가공금액(원), weight 는 kg. 목록은 최근 순 최대 30건",
        "summary": to_jsonable(data.get("summary")), "document_count": data.get("total"),
        "documents": [_slim(d, {"description"}) for d in data.get("items") or []],
    }


_PROGRESS_LABELS = {"NONE": "미전송", "PARTIAL": "일부 전송", "SENT": "최적화 전송", "DONE": "가공완료"}


def _ai_order_status(user: dict, args: dict) -> dict:
    from services.ai import AIOrderManage as order_module

    date_from, date_to = _optional_period(args)
    progress = args.get("progress") if args.get("progress") in _PROGRESS_LABELS else None
    buyer = _text(args.get("buyer"), 100) or None
    common = dict(start_date=date_from, end_date=date_to, buyer=buyer)
    counts = {label: int(order_module.list_orders(user["companyid"], page=1, page_size=1, progress=key, **common).get("total") or 0)
              for key, label in _PROGRESS_LABELS.items()}
    data = order_module.list_orders(user["companyid"], page=1, page_size=MAX_LIST_ROWS, progress=progress, **common)
    return {
        "period": {"date_from": date_from.isoformat() if date_from else None, "date_to": date_to.isoformat() if date_to else None},
        "note": "주문서관리와 같은 자료. 진행 = 품목들의 최적화 전송 · 가공완료 상태. total_weight 는 kg. 목록은 최근 순 최대 30건",
        "count_by_progress": counts,
        "filter_progress": _PROGRESS_LABELS.get(progress, "전체"),
        "orders": [{**_slim(o, {"useremail", "created_by", "updated_by", "manual"}), "progress": _PROGRESS_LABELS.get(o.get("progress"), o.get("progress"))}
                   for o in data.get("items") or []],
    }


# ── 월마감 · 승인 대기 ──────────────────────────────────────────────
def _month_close_status(user: dict, args: dict) -> dict:
    from services.closing import MonthClose as close_module

    year = args.get("year") or today_kst().year
    if not isinstance(year, int) or not 2000 <= year <= 2100:
        raise ToolError("연도를 확인해 주세요.")
    data = close_module.list_months(user["companyid"], year)
    return {
        "year": year,
        "note": "월마감관리와 같은 자료. closed_through = 이 날짜까지 전표를 고칠 수 없음, next_closable = 다음에 마감할 수 있는 달, "
                "counts = 그달 전표 수(종류별)",
        "last_closed": data.get("last_closed"), "closed_through": to_jsonable(data.get("closed_through")),
        "next_closable": data.get("next_closable"),
        "months": [{"month": m.get("month"), "closed": m.get("closed"), "closed_at": to_jsonable(m.get("closed_at")),
                    "closed_by": m.get("closed_by"), "documents": m.get("total"), "counts": to_jsonable(m.get("counts"))}
                   for m in data.get("months") or []],
    }


def _approval_status(user: dict, args: dict) -> dict:
    from services.control import Approval as approval_module

    data = approval_module.summary(user)
    return {
        "note": "통제관리 승인 현황 (헤더 알림과 같은 자료). 결재선 결재자는 내 차례인 요청, 그 밖에는 내 최근 요청 (회사 전체 대기 건수는 pending_all — 승인 통제 권한자만) (결재 진행 n/m · 지금 결재자 포함). 금액은 원",
        "control_on": data.get("active"), "can_manage": data.get("can_manage"), "is_approver": data.get("is_approver"),
        "pending": data.get("pending"), "pending_all": data.get("pending_all"), "my_pending": data.get("my_pending"), "my_rejected_7days": data.get("my_rejected"),
        "items": [{key: to_jsonable(item.get(key)) for key in ("requestno", "target_label", "action_label", "status_label", "party",
                                                               "doc_date", "summary", "amount", "requested_name", "requested_at",
                                                               "decided_name", "reject_reason", "step_total", "step_done", "current_approver_name", "my_turn")
                  if item.get(key) not in (None, "")}
                 | _request_reasons(item)
                  for item in data.get("items") or []],
    }


# ── 여신 (여신 통제가 왜 걸리는지 · 얼마 남았는지) ──────────────────────────
_REASON_LABELS = {"AMOUNT": "금액 기준 이상", "ACTION": "승인 통제 대상 동작", "CREDIT": "여신한도 초과"}
# 거래처 미수 잔액 · 여신 여유까지 보는 권한 (거래처원장 · 승인 통제). 그 밖(매출 · 수금 · 매출반품 담당)은 내가 올린 요청의 여신 내역만
_CREDIT_FULL_MENUS = ("CUSTOMER_LEDGER", "CONTROL_MANAGEMENT")
CREDIT_FORMULA = "합계 = 미수 잔액 + 승인 대기(미수 증가) + 이번 요청. 합계가 여신한도보다 크면 승인요청 (모두 부가세 포함, 같으면 통과)"


def _request_reasons(item: dict) -> dict:
    """요청이 왜 승인요청이 됐는지 + 여신 내역 (요청 상세의 '여신' 카드와 같은 숫자)."""
    out = {}
    reasons = item.get("reasons") if isinstance(item.get("reasons"), list) else []
    if reasons:
        out["why"] = [_REASON_LABELS.get(r, r) for r in reasons]
    credit = item.get("credit")
    if isinstance(credit, dict) and credit.get("limit") is not None:
        out["credit"] = {"customer": credit.get("customname"), "limit": _num(credit.get("limit")), "receivable_balance": _num(credit.get("balance")),
                         "pending_increase": _num(credit.get("pending")), "this_request": _num(credit.get("this")),
                         "total": _num(credit.get("used")), "over": _num(credit.get("over"))}
    return out


def _credit_status(user: dict, args: dict) -> dict:
    from services.control import Approval as approval_module

    companyid = user["companyid"]
    customer = _text(args.get("customer"), 150)
    sale = args.get("sale_supply_amount")
    full = allowed(user, _CREDIT_FULL_MENUS)
    out: dict[str, Any] = {"formula": CREDIT_FORMULA,
                           "note": ("금액은 원 · 부가세 포함. 미수 잔액 = 거래처원장 '합계금액 기준'의 지금 미수 (날짜 제한 없이 저장된 전표 전부). "
                                    "승인 대기 = 같은 거래처의 아직 승인 안 된 요청 중 미수를 늘리는 것의 늘어나는 금액. "
                                    "답할 때 공식에 숫자를 넣어 설명한다. 승인 · 반려는 결재자가 정한다 (승인하면 한도를 넘어도 저장).")}
    if customer and full:
        info = approval_module.credit_overview(companyid, customer)
        out["credit_control_on"] = info["control_on"]
        if "candidates" in info:
            out["candidates"] = info["candidates"]
            out["error"] = "거래처를 하나로 정할 수 없습니다. 후보 중 하나를 골라 다시 물어보세요." if info["candidates"] else "그런 거래처가 없습니다."
            return out
        limit, balance, pending = info["limit"], info["balance"], info["pending"]
        used = balance + pending
        out["customer"] = info["customname"]
        out["credit_limit"] = _num(limit) if limit is not None else "한도 없음 (여신 통제에 걸리지 않음)"
        out["receivable_balance"], out["pending_increase"], out["used_now"] = _num(balance), _num(pending), _num(used)
        if limit is not None:
            out["available"] = _num(limit - used)   # 음수면 이미 한도를 넘은 상태 (다음 매출은 금액과 관계없이 승인요청)
        if isinstance(sale, (int, float)) and sale > 0:
            this = (Decimal(str(sale)) * Decimal("1.1")).quantize(Decimal("1"))
            total = used + this
            out["what_if"] = {"sale_supply_amount": _num(sale), "this_request_with_vat": _num(this), "total": _num(total),
                              "needs_approval": bool(info["control_on"] and limit is not None and total > limit),
                              "over": _num(max(total - limit, Decimal(0))) if limit is not None else 0,
                              "note": "부가세 10% 단순 계산. 실제 저장 때는 줄마다 부가세를 반올림해 몇 원 다를 수 있다. 매출처 부담 기타비용도 더해진다."}
    elif customer:
        out["no_permission"] = "거래처 여신 잔액은 거래처원장 또는 승인 통제 권한이 있어야 볼 수 있다. 아래는 내가 올린 요청의 여신 내역만."
    requests = approval_module.credit_requests(companyid, None if full else user.get("email"), customer)
    out["recent_requests"] = [{
        "requestno": r["requestno"], "kind": f"{approval_module.TARGET_LABEL.get(r['target'], r['target'])} "
                                             f"{approval_module.OP_LABEL.get(r['op']) or approval_module.ACTION_LABEL.get(r['action'], '')}",
        "status": approval_module.STATUS_LABEL.get(r["status"], r["status"]), "requested_at": to_jsonable(r["createdat"]),
        "summary": r.get("summary"), **({"reject_reason": r["reject_reason"]} if r.get("reject_reason") else {}),
        **_request_reasons(r)} for r in requests]
    if not full and not requests:
        out["recent_requests_note"] = "내가 올린 요청 중 여신 내역이 있는 것이 없다."
    return out


# ── 본인 급여 · 본인 휴가 (12/09: 본인 것만 · 사람을 고르는 인자가 없다) ──────────────────────
# 화면(나의급여 · 나의휴가)과 같은 함수를 쓴다 → 로그인 계정 이메일 + 소속 사업장으로만 조회된다.
# 모델이 다른 사람 이름 · 이메일을 넣을 칸이 아예 없으므로, 지시를 어겨도 다른 사람 자료는 꺼낼 수 없다.
_DED_LABELS = {"ded_pension": "국민연금", "ded_health": "건강보험", "ded_care": "장기요양보험", "ded_employ": "고용보험",
               "ded_income": "소득세", "ded_local": "지방소득세", "ded_etc": "기타공제"}


def _my_payroll(user: dict, args: dict) -> dict:
    from services.payroll import Payroll as payroll_module

    payym = _ym(args["payym"], "귀속월") if args.get("payym") else None
    year = args.get("year")
    if year is not None and (not isinstance(year, int) or not 2000 <= year <= 2100):
        raise ToolError("연도를 확인해 주세요.")
    data = payroll_module.my_slips(user)
    slips = data.get("items") or []
    defs = {d["key"]: d["label"] for d in data.get("pay_items") or []}
    months = [s["payym"] for s in slips]
    if payym:
        picked = [s for s in slips if s["payym"] == payym]
    elif year:
        picked = [s for s in slips if str(s["payym"]).startswith(str(year))]
    else:
        picked = slips[:12]

    def slip_out(s: dict) -> dict:
        names = s.get("pay_names") or {}
        keys = list(payroll_module.PAY_FIELDS) + [k for k in (s.get("pay_extra") or {}) if k not in payroll_module.PAY_FIELDS]
        pays = {names.get(k) or defs.get(k) or payroll_module.PAY_LABELS.get(k, k): int(s.get(k) or 0) for k in keys if int(s.get(k) or 0)}
        deds = {label: int(s.get(k) or 0) for k, label in _DED_LABELS.items() if int(s.get(k) or 0)}
        return {"payym": s["payym"], "paydate": s.get("paydate"), "pay_total": s.get("pay_total"), "ded_total": s.get("ded_total"),
                "net_pay": s.get("net_pay"), "taxable": s.get("taxable"), "pays": pays, "deductions": deds,
                **({"remark": s["remark"]} if s.get("remark") else {})}

    by_year: dict[str, dict] = {}
    for s in slips:
        y = by_year.setdefault(str(s["payym"])[:4], {"months": 0, "pay_total": 0, "ded_total": 0, "net_pay": 0})
        y["months"] += 1
        for k in ("pay_total", "ded_total", "net_pay"):
            y[k] += int(s.get(k) or 0)
    first = slips[0] if slips else {}
    return {
        "note": ("로그인한 본인의 급여만 (나의급여 화면과 같은 자료 · 마감된 달만). 다른 사람 급여는 이 도구로 볼 수 없다. "
                 "pay_total = 지급 합계, ded_total = 공제 합계, net_pay = 실지급액, taxable = 과세 대상 지급액 (원)"),
        "employee": {k: first.get(k) for k in ("username", "empno", "team", "position") if first.get(k)},
        "home_company": (data.get("home") or {}).get("companyname"),
        "closed_months": months[:36],
        "year_totals": by_year,
        "slips": [slip_out(s) for s in picked],
        **({"error": f"{payym} 급여는 아직 마감되지 않았거나 없습니다."} if payym and not picked else {}),
    }


def _my_leave(user: dict, args: dict) -> dict:
    from services.eapproval import EApproval as ea_module

    year = args.get("year")
    if year is not None and (not isinstance(year, int) or not 2000 <= year <= 2100):
        raise ToolError("연도를 확인해 주세요.")
    data = ea_module.my_leave(user, year)
    companyid, email = ea_module.home_company(user), user.get("email")
    with _shared_db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT docno, content FROM eappr_doc01t
                WHERE companyid = %s AND created_by = %s AND formcode = 'LEAVE' AND status = 'PENDING'
                ORDER BY content->>'date_from' DESC LIMIT 20""",
            (companyid, email),
        )
        pending = [{"docno": no, "kind": ea_module.LEAVE_KINDS.get((c or {}).get("kind"), (c or {}).get("kind")),
                    "date_from": (c or {}).get("date_from"), "date_to": (c or {}).get("date_to"), "days": (c or {}).get("days")}
                   for no, c in cursor.fetchall()]
    return {
        "note": ("로그인한 본인의 휴가만 (나의휴가 화면과 같은 계산). 다른 사람 휴가는 이 도구로 볼 수 없다. "
                 "잔여 = 발생 − 사용 − 결재중 (일). 연차에서 빠지는 것은 연차휴가 · 오전반차 · 오후반차 · 반반차만, 해는 시작일 기준. "
                 "registered=false 면 그 해 연차 발생 일수가 아직 등록되지 않음"),
        "year": data["year"], "current": data["current"], "years": data["years"][:5],
        "approved_items": [{k: i.get(k) for k in ("docno", "kind_label", "date_from", "date_to", "time_from", "time_to", "days", "deduct", "reason")
                            if i.get(k) not in (None, "")} for i in data.get("items") or []][:30],
        "pending_items": pending,
        "home_company": (data.get("home") or {}).get("companyname"),
    }


# ── 전자결재 결재함 (임시저장함 · 보낸문서함 · 결재대기함 · 결재완료함) ─────────────────────────
# 다른 사람의 휴가신청서는 빼고 보낸다 (본인 휴가신청서만). 결재대기함 화면에 함께 보이는 승인 통제 요청은 따로 센다.
EAPPROVAL_BOXES = {"drafts": ("임시저장함", "EAPPROVAL_DRAFTS"), "mine": ("보낸문서함", "EAPPROVAL_MINE"),
                   "todo": ("결재대기함", "EAPPROVAL_INBOX"), "done": ("결재완료함", "EAPPROVAL_DONE")}
_EAPPROVAL_SCAN = 300   # 한 번에 읽는 문서 수 (최근 순)


def eapproval_boxes_for(user: dict) -> list[str]:
    return [box for box, (_, menu) in EAPPROVAL_BOXES.items() if security_module.has_menu(user, menu)]


def _eapproval_status(user: dict, args: dict) -> dict:
    from services.eapproval import EApproval as ea_module

    box = args.get("box")
    if box not in EAPPROVAL_BOXES:
        raise ToolError("결재함을 확인해 주세요.")
    label, menu = EAPPROVAL_BOXES[box]
    if not security_module.has_menu(user, menu):
        raise ToolError(f"{label} 메뉴 권한이 없어 조회할 수 없습니다.")
    status = args.get("status") if args.get("status") in {"PENDING", "APPROVED", "REJECTED"} else ""
    date_from, date_to = _optional_period(args)
    data = ea_module.list_docs(user, box, status, "", _text(args.get("keyword"), 100), date_from, date_to, 1, _EAPPROVAL_SCAN)
    email = user.get("email")
    every = data.get("items") or []
    rows = [r for r in every if r.get("formcode") != "LEAVE" or r.get("writer") == email]
    hidden = len(every) - len(rows)
    turn = lambda r: r.get("my_step") is not None and r.get("my_step") == r.get("current_step")  # noqa: E731

    def row_out(r: dict) -> dict:
        out = {k: to_jsonable(r.get(k)) for k in ("docno", "formname", "title", "status_label", "writer_name", "current_approver_name",
                                                   "step_done", "step_total", "submitted_at", "completed_at", "createdat")
               if r.get(k) not in (None, "")}
        if box == "todo":
            out["my_turn"] = turn(r)
        return out

    result = {
        "box": label,
        "note": (f"전자결재 {label} (화면과 같은 목록 · 최근 순). document_count · my_turn_count 는 화면과 같은 전체 건수(휴가신청서 포함). "
                 "다른 사람의 휴가신청서는 개인 정보라 documents 목록에서 빼고 hidden_leave_docs 에 건수만 준다 → "
                 "'휴가신청서 ○건은 개인 정보라 AI 업무비서에서 안내하지 않습니다. 화면에서 확인해 주세요'라고 말하고 누구 것인지 · 기간은 말하지 않는다. "
                 + ("결재대기함 화면에는 승인 통제 요청도 함께 보인다 → control_requests_my_turn 에 따로 센다. " if box == "todo" else "")
                 + "상태: 임시저장 / 진행중 / 완료 / 반려"),
        "document_count": len(every),
        "documents": [row_out(r) for r in rows[:MAX_LIST_ROWS]],
    }
    if box == "todo":
        result["my_turn_count"] = sum(1 for r in every if turn(r))
        from services.control import Approval as approval_module
        control = approval_module.summary(user)
        result["control_requests_my_turn"] = control.get("my_turn") or 0
        result["control_requests"] = [{k: to_jsonable(i.get(k)) for k in ("requestno", "target_label", "action_label", "party", "amount",
                                                                           "requested_name", "requested_at") if i.get(k) not in (None, "")}
                                      for i in control.get("items") or [] if i.get("my_turn")]
    if hidden:
        result["hidden_leave_docs"] = hidden
    if int(data.get("total") or 0) > _EAPPROVAL_SCAN:
        result["note"] += f" 문서가 많아 최근 {_EAPPROVAL_SCAN}건 안에서 셌다."
    return result


# ── 전자세금계산서 (발행 내역 · 아직 발행하지 않은 매출) ─────────────────────────────────
_TAX_STATUS = {"ISSUED": ("ISSUED",), "FAILED": ("FAILED",), "WAITING": ("REQUESTED", "SENDING")}


def _tax_invoice_status(user: dict, args: dict) -> dict:
    from services.taxinvoice import TaxInvoice as tax_module

    date_from, date_to = _period(args)
    customer = _text(args.get("customer"), 100)
    status = args.get("status") if args.get("status") in _TAX_STATUS else ""
    data = tax_module.list_invoices(user, date_from, date_to, customer)
    rows = [r for r in data.get("items") or [] if not status or r["status"] in _TAX_STATUS[status]]
    counts: dict[str, int] = {}
    for r in data.get("items") or []:
        counts[r["statuslabel"]] = counts.get(r["statuslabel"], 0) + 1

    def total(kind: str) -> dict:
        hit = [r for r in rows if r["kind"] == kind and r["status"] == "ISSUED"]
        return {"count": len(hit), **{k: _num(sum(Decimal(str(r.get(k) or 0)) for r in hit)) for k in ("supplyamt", "vat", "totalamt")}}

    result = {
        "period": {"date_from": date_from.isoformat(), "date_to": date_to.isoformat()},
        "note": ("전자세금계산서 발행 내역과 같은 자료 (작성일자 기준, 원). 상태: 성공(발행 완료) · 실패 · 접수(결과 기다림) · 확인 필요. "
                 "정발행(kind 정발행)과 수정발행(취소, 금액 음수)을 나눠 말한다. issued_total = 성공한 정발행 합계, cancel_total = 성공한 수정발행 합계, "
                 "canceled=true 면 수정발행으로 취소된 정발행"),
        "count_by_status": counts,
        "issued_total": total("ISSUE"), "cancel_total": total("CANCEL"),
        "count_by_kind": {"정발행": sum(1 for r in rows if r["kind"] == "ISSUE"), "수정발행": sum(1 for r in rows if r["kind"] == "CANCEL")},
        "invoice_count": len(rows),
        "invoices": [{**{k: to_jsonable(r.get(k)) for k in ("invoiceno", "writedate", "customname", "supplyamt", "vat", "totalamt",
                                                            "statuslabel", "ntsno", "orginvoiceno", "cancelno", "errormessage")
                         if r.get(k) not in (None, "")},
                      "kind": "수정발행" if r["kind"] == "CANCEL" else "정발행", "canceled": r.get("canceled"),
                      "receipts": len(r.get("receiptnos") or [])} for r in rows[:MAX_LIST_ROWS]],
    }
    if (date_to - date_from).days <= 92:
        targets = tax_module.list_targets(user, date_from, date_to, customer)["items"]
        todo = [t for t in targets if not t.get("invoiceno")]
        result["unissued_sales"] = {
            "note": "세금계산서가 아직 없는 매출전표 (매출일 기준 · 발행할 매출 탭과 같음). missing = 발행 전에 거래처관리에서 채울 칸, pending = 승인 대기 요청",
            "count": len(todo),
            **{k: sum(int(t.get(k) or 0) for t in todo) for k in ("supplyamt", "vat", "totalamt")},
            "items": [{k: t.get(k) for k in ("receiptno", "receptdate", "customname", "totalamt", "missing", "pending") if t.get(k) not in (None, "", [])}
                      for t in todo[:15]],
        }
    else:
        result["unissued_sales"] = {"note": "미발행 매출은 3개월 이내 기간으로 물어야 셀 수 있다."}
    if data.get("truncated"):
        result["note"] += f" 발행 내역이 많아 최근 {data.get('limit')}건만 셌다."
    return result


# ── 기준정보 · 회사정보 (거래처관리 · 품목코드 · 공통코드 · 회사정보) ─────────────────────────
MASTER_KINDS = {"customer": ("거래처관리", "DATA_CUSTOMER"), "item": ("품목코드관리", "DATA_ITEM"),
                "code": ("공통코드관리", "DATA_CODE"), "company": ("회사정보", "WORKPLACE_MANAGEMENT")}


def master_kinds_for(user: dict) -> list[str]:
    return [kind for kind, (_, menu) in MASTER_KINDS.items() if security_module.has_menu(user, menu)]


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _master_lookup(user: dict, args: dict) -> dict:
    kind = args.get("kind")
    if kind not in MASTER_KINDS:
        raise ToolError("조회할 기준정보 종류를 확인해 주세요.")
    label, menu = MASTER_KINDS[kind]
    if not security_module.has_menu(user, menu):
        raise ToolError(f"{label} 메뉴 권한이 없어 조회할 수 없습니다.")
    companyid = user["companyid"]
    keyword = _text(args.get("keyword"), 100)
    include_unused = bool(args.get("include_unused"))
    with _shared_db.connect() as connection, connection.cursor() as cursor:
        if kind == "company":
            cursor.execute(
                """SELECT companyname, ownertype, businessno, corporationno, ceoname, businesstype, industry, openingdate,
                          phone, fax, zipcode, address1, address2, ledgerstartdate, tax_manageremail
                     FROM company01t WHERE companyid = %s""", (companyid,))
            names = [c[0] for c in cursor.description]
            row = cursor.fetchone()
            return {"kind": label, "note": "지금 들어와 있는 우리 회사(사업장)의 회사정보 화면 값. ownertype CORP=법인 · INDIV=개인, ledgerstartdate = 시스템 시작일",
                    "company": {"companyname": row[0], **_slim(dict(zip(names, row)))} if row else {}}
        if kind == "customer":
            where, params = ["c.companyid = %s"], [companyid]
            if keyword:
                where.append("(c.customercode ILIKE %s OR c.customername ILIKE %s OR c.businessno ILIKE %s OR c.ceoname ILIKE %s)")
                params += [_like(keyword)] * 4
            if not include_unused:
                where.append("UPPER(COALESCE(c.useyn, 'Y')) = 'Y'")
            sql = f"""SELECT c.customercode, c.customername, c.tradetype, c.ownertype, c.businessno, c.corporationno, c.ceoname,
                             c.businesstype, c.industry, c.manager, c.phone, c.fax, c.email, c.zipcode, c.address, c.address2,
                             (SELECT b.code_name FROM codemaster01t b WHERE b.companyid = c.companyid AND b.groupcode = 'BANK' AND b.code = c.bankcode) AS bank,
                             c.accountno, c.useyn, c.creditlimit, c.openingreceivable, c.openingpayable, c.remark,
                             COUNT(*) OVER () AS total_count
                        FROM customer01t c WHERE {' AND '.join(where)} ORDER BY c.customername, c.customercode LIMIT %s"""
            note = ("거래처관리 화면 값. creditlimit = 여신한도(부가세 포함 원, 빈칸 · 0 = 한도 없음), openingreceivable/openingpayable = 기초 미수/미지급, "
                    "useyn N = 사용중지. 지금 미수 잔액은 receivable_payable_summary · credit_status 로 본다")
        elif kind == "item":
            where, params = ["companyid = %s"], [companyid]
            if keyword:
                where.append("(itemcode ILIKE %s OR itemname ILIKE %s)")
                params += [_like(keyword)] * 2
            if not include_unused:
                where.append("UPPER(COALESCE(use_yn, 'Y')) = 'Y'")
            sql = f"""SELECT itemcode, itemname, itemtypecodenm AS shape, use_yn, description, COUNT(*) OVER () AS total_count
                        FROM ItemCode01t WHERE {' AND '.join(where)} ORDER BY itemname, itemcode LIMIT %s"""
            note = "품목코드 화면 값. shape = 형태구분, use_yn N = 사용중지"
        else:
            group = _text(args.get("code_group"), 50)
            if not group and not keyword:
                cursor.execute("""SELECT groupcode, groupname, COUNT(*) AS codes, COUNT(*) FILTER (WHERE UPPER(COALESCE(use_yn, 'Y')) = 'Y') AS in_use
                                    FROM codemaster01t WHERE companyid = %s GROUP BY groupcode, groupname ORDER BY groupname""", (companyid,))
                return {"kind": label, "note": "공통코드 그룹 목록. 그룹 안의 코드는 code_group 에 그룹 이름을 넣어 다시 조회",
                        "groups": [{"groupcode": g, "groupname": n, "codes": c, "in_use": u} for g, n, c, u in cursor.fetchall()]}
            where, params = ["companyid = %s"], [companyid]
            if group:
                where.append("(groupcode ILIKE %s OR groupname ILIKE %s)")
                params += [_like(group)] * 2
            if keyword:
                where.append("(code ILIKE %s OR code_name ILIKE %s)")
                params += [_like(keyword)] * 2
            if not include_unused:
                where.append("UPPER(COALESCE(use_yn, 'Y')) = 'Y'")
            sql = f"""SELECT groupname, code, code_name, property1, property2, property3, property4, use_yn, description,
                             COUNT(*) OVER () AS total_count
                        FROM codemaster01t WHERE {' AND '.join(where)} ORDER BY groupname, sort_order NULLS LAST, code LIMIT %s"""
            note = "공통코드 화면 값. property1~4 = 속성(강종 = 비중, 창고 = 소속사업장, 단가단위 = 계산 기준 등), use_yn N = 사용중지"
        cursor.execute(sql, (*params, MAX_LIST_ROWS))
        names = [c[0] for c in cursor.description]
        rows = [dict(zip(names, r)) for r in cursor.fetchall()]
    total = rows[0]["total_count"] if rows else 0
    return {"kind": label, "note": note + (" (사용중지 포함)" if include_unused else " (사용 중인 것만)") + f". count = 전체 건수, rows 는 최대 {MAX_LIST_ROWS}건",
            "count": total, "rows": [_slim(r, {"total_count"}) for r in rows]}


# ── 가공최적화 계획 ─────────────────────────────────────────────────────
_PLAN_LABELS = {"DRAFT": "임시저장", "CONFIRMED": "계획확정", "DONE": "가공완료", "CANCELLED": "취소"}


def _optimization_status(user: dict, args: dict) -> dict:
    from services.ai import AIOrderOptimization as opt_module

    status = args.get("status") if args.get("status") in {"OPEN", "DRAFT", "CONFIRMED", "DONE", "ALL"} else "OPEN"
    plans = opt_module.list_plans(user["companyid"], status).get("items") or []
    waiting = opt_module.list_queue(user["companyid"], "WAITING").get("items") or []
    counts: dict[str, int] = {}
    for p in plans:
        counts[_PLAN_LABELS.get(p["status"], p["status"])] = counts.get(_PLAN_LABELS.get(p["status"], p["status"]), 0) + 1
    return {
        "note": ("가공최적화 화면과 같은 자료. waiting_lines = 주문서관리에서 보내 계획을 기다리는 품목 줄, "
                 "계획 상태: 임시저장 → 계획확정 → 가공완료(재고가공등록), 취소. weight 는 kg, yieldrate 는 수율 %, stock_issue = 임시저장 뒤 원자재 재고가 바뀐 경우"),
        "waiting_lines": len(waiting),
        "plan_count_by_status": counts,
        "plans": [{**_slim(p, {"materialtype", "rawkind", "updated_at"}), "status": _PLAN_LABELS.get(p["status"], p["status"]),
                   "raw": "현재고" if p.get("rawkind") == "STOCK" else "신규 매입"} for p in plans[:MAX_LIST_ROWS]],
    }


# ── 공지사항: 문의게시판 공지(운영사 → 모든 고객사, CUSTOMER_SUPPORT) · 사내 공지(지금 회사, NOTICE · 12/12) ──────
#    문의 글은 다른 회사 글이 섞이므로 조회하지 않는다. 메뉴 권한이 있는 쪽 공지만 본다.
def _notice_scopes(user: dict) -> list[tuple[str, str, list]]:
    scopes = []
    if security_module.has_menu(user, "NOTICE"):
        scopes.append(("사내 공지", "category = 'company' AND companyid = %s", [user["companyid"]]))
    if security_module.has_menu(user, "CUSTOMER_SUPPORT"):
        scopes.append(("운영사 공지", "category = 'notice'", []))
    return scopes


def _notice_list(user: dict, args: dict) -> dict:
    post_id = args.get("post_id")
    keyword = _text(args.get("keyword"), 100)
    scopes = _notice_scopes(user)
    if not scopes:
        return {"error": "공지사항을 볼 권한이 없어 조회할 수 없습니다."}
    with _shared_db.connect() as connection, connection.cursor() as cursor:
        if post_id is not None:
            for label, scope, scope_params in scopes:
                cursor.execute(f"""SELECT id, title, content, created_name, created_at, pinned FROM board01t
                                    WHERE id = %s AND {scope}""", (post_id, *scope_params))
                row = cursor.fetchone()
                if row:
                    names = [c[0] for c in cursor.description]
                    item = dict(zip(names, row))
                    item["content"] = str(item.get("content") or "")[:4000]
                    return {"board": label, "notice": to_jsonable(item)}
            return {"error": "그 공지를 찾을 수 없습니다."}
        boards = []
        for label, scope, scope_params in scopes:
            where, params = [scope], list(scope_params)
            if keyword:
                where.append("(title ILIKE %s OR content ILIKE %s)")
                params += [_like(keyword)] * 2
            cursor.execute(f"""SELECT id, title, created_name, created_at, pinned, COUNT(*) OVER () AS total_count FROM board01t
                                WHERE {' AND '.join(where)} ORDER BY pinned DESC, id DESC LIMIT 15""", params)
            names = [c[0] for c in cursor.description]
            rows = [dict(zip(names, r)) for r in cursor.fetchall()]
            boards.append({"board": label, "count": rows[0]["total_count"] if rows else 0, "notices": [_slim(r, {"total_count"}) for r in rows]})
    return {"note": "사내 공지 = 사내게시판 › 공지사항(우리 회사), 운영사 공지 = 문의게시판 › 공지사항. 상단 고정 먼저, 최근 순 15건씩. 내용은 post_id 로 다시 조회",
            "boards": boards}


# ── 메뉴별 업무 안내 (AIChatGuides: 요약은 늘 · 상세는 menu_guide 로 · 권한 있는 메뉴만) ─────

MENU_GUIDES: dict[str, tuple[str, str]] = {menuid: (g["label"], g["summary"]) for menuid, g in MENU_GUIDE_DATA.items()}


def _can_see_guide(user: dict, menuid: str) -> bool:
    """안내를 볼 수 있는지: 그 안내에 묶인 화면 권한 중 하나라도 있으면 (예: 결재 문서 안내 = 문서작성 · 결재함 등)."""
    return any(security_module.has_menu(user, m) for m in GUIDE_MENUS.get(menuid, (menuid,)))


def guides_for(user: dict) -> list[tuple[str, str]]:
    """질문마다 AI 에게 주는 요약 (권한 있는 메뉴만)."""
    return [guide for menuid, guide in MENU_GUIDES.items() if _can_see_guide(user, menuid)]


def guide_labels_for(user: dict) -> list[str]:
    return [g["label"] for menuid, g in MENU_GUIDE_DATA.items() if _can_see_guide(user, menuid)]


def _menu_guide(user: dict, args: dict) -> dict:
    """메뉴 사용 방법 · 규칙 상세 (권한 있는 메뉴만 · 여러 개 한 번에)."""
    wanted = [str(x).strip() for x in (args.get("menus") or []) if str(x).strip()][:4]
    if not wanted:
        raise ToolError("볼 메뉴 이름을 알려 주세요.")
    by_label = {g["label"]: (menuid, g) for menuid, g in MENU_GUIDE_DATA.items()}
    out, denied, unknown = [], [], []
    for label in wanted:
        hit = by_label.get(label)
        if hit is None:
            unknown.append(label)
        elif not _can_see_guide(user, hit[0]):
            denied.append(label)
        else:
            out.append({"menu": label, "guide": hit[1]["detail"]})
    result = {"guides": out, "note": "현재 화면 동작 기준 안내. 여기 없는 내용은 모른다고 답한다."}
    if denied:
        result["no_permission"] = denied
    if unknown:
        result["unknown"] = unknown
    return result


# ── 도구 목록 ────────────────────────────────────────────────────────
def _nullable(kind: str, description: str, **extra) -> dict:
    return {"type": [kind, "null"], "description": description, **extra}


_PERIOD_PROPS = {
    "date_from": {"type": "string", "description": "시작일 YYYY-MM-DD"},
    "date_to": {"type": "string", "description": "종료일 YYYY-MM-DD"},
}


def _schema(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


TOOLS: list[dict] = [
    {
        "name": "stock_summary",
        "menus": ("STOCK_CURRENT",),
        "label": "현재고현황",
        "description": "현재고(지금 남은 재고) 합계와 품명 · 규격 · 창고별 묶음. 중량 kg, 재고금액은 원가.",
        "parameters": _schema({
            "item_search": _nullable("string", "품목코드 · 품명 · 규격 일부 (예: SUS304)"),
            "warehouse_search": _nullable("string", "창고코드 또는 창고명 일부"),
            "thickness": _nullable("string", "두께 일부 (예: 1.2)"),
            "width": _nullable("string", "폭 일부"),
            "length": _nullable("string", "길이 일부"),
            "group_by": {"type": "string", "enum": ["none", "item", "spec", "warehouse"], "description": "묶는 기준"},
        }),
        "run": _stock_summary,
    },
    {
        "name": "inbound_summary",
        "menus": ("INBOUND_SEARCH",),
        "label": "매입현황",
        "description": "기간 매입(입고) 합계와 매입처 · 월 · 품목 · 창고별 묶음.",
        "parameters": _schema({
            **_PERIOD_PROPS,
            "customer": _nullable("string", "매입처 코드 또는 이름 일부"),
            "item_search": _nullable("string", "품목코드 또는 품명 일부"),
            "warehouse": _nullable("string", "창고코드 또는 창고명 일부"),
            "group_by": {"type": "string", "enum": ["none", "customer", "month", "item", "warehouse"], "description": "묶는 기준"},
        }),
        "run": lambda user, args: _trade_summary("inbound", user, args),
    },
    {
        "name": "outbound_summary",
        "menus": ("OUTBOUND_SEARCH",),
        "label": "매출현황",
        "description": "기간 매출(출고) 합계와 매출처 · 월 · 품목 · 창고별 묶음.",
        "parameters": _schema({
            **_PERIOD_PROPS,
            "customer": _nullable("string", "매출처 코드 또는 이름 일부"),
            "item_search": _nullable("string", "품목코드 또는 품명 일부"),
            "warehouse": _nullable("string", "창고코드 또는 창고명 일부"),
            "group_by": {"type": "string", "enum": ["none", "customer", "month", "item", "warehouse"], "description": "묶는 기준"},
        }),
        "run": lambda user, args: _trade_summary("outbound", user, args),
    },
    {
        "name": "gross_profit_summary",
        "menus": ("GROSS_PROFIT_DASHBOARD", "GROSS_PROFIT"),
        "label": "매출이익",
        "description": "기간 매출 · 비용 · 순이익 · 마진율, 전월 · 전년 동월 비교, 거래처별 이익, 최근 12개월 추이. 기간 1년 이내.",
        "parameters": _schema({
            **_PERIOD_PROPS,
            "customer": _nullable("string", "특정 거래처만 볼 때 거래처명 일부 또는 코드"),
        }),
        "run": _gross_profit,
    },
    {
        "name": "receivable_payable_summary",
        "menus": ("CUSTOMER_BALANCE_DASHBOARD", "CUSTOMER_LEDGER"),
        "label": "채권채무",
        "description": "기준일의 받을 돈(미수금) · 줄 돈(미지급금) 합계, 많은 거래처, 연령(경과일) 분석, 장기 미수, 월별 추이.",
        "parameters": _schema({
            "as_of": _nullable("string", "기준일 YYYY-MM-DD (없으면 오늘)"),
            "with_vat": {"type": "boolean", "description": "true = 합계금액(부가세 포함) 기준, false = 공급가 기준(기본)"},
        }),
        "run": _receivable_payable,
    },
    {
        "name": "receipt_payment_summary",
        "menus": ("RECEIPT_PAYMENT_SEARCH", "RECEIPT_PAYMENT"),
        "label": "수금지급현황",
        "description": "기간 수금 · 지급 합계(현금 · 어음 · 은행 · 카드 · 상계), 거래처 · 월별 묶음, 최근 전표 10건.",
        "parameters": _schema({
            **_PERIOD_PROPS,
            "customer": _nullable("string", "거래처 코드 또는 이름 일부"),
            "transactiontype": {"type": "string", "enum": ["ALL", "RECEIPT", "PAYMENT"], "description": "RECEIPT = 수금, PAYMENT = 지급"},
            "group_by": {"type": "string", "enum": ["none", "customer", "month"], "description": "묶는 기준"},
        }),
        "run": _receipt_payment_summary,
    },
    {
        "name": "stock_movement_summary",
        "menus": ("STOCK_HISTORY",),
        "label": "재고수불현황",
        "description": "기간 재고 입출고(기초 · 매입입고 · 매출출고 · 가공투입/입고 · 이동출고/입고) 수량 · 중량 · 원가. 품목 · 월 · 창고 · 거래처별 입고/출고.",
        "parameters": _schema({
            **_PERIOD_PROPS,
            "item_search": _nullable("string", "품목코드 · 품명 · 규격 일부"),
            "warehouse_search": _nullable("string", "창고코드 또는 창고명 일부"),
            "thickness": _nullable("string", "두께 일부"),
            "width": _nullable("string", "폭 일부"),
            "length": _nullable("string", "길이 일부"),
            "group_by": {"type": "string", "enum": ["none", "item", "month", "warehouse", "customer"], "description": "묶는 기준"},
        }),
        "run": _stock_movement,
    },
    {
        "name": "transfer_summary",
        "menus": ("INOUTMOVE_SEARCH",),
        "label": "재고이동현황",
        "description": "기간 창고 간 재고이동 합계와 최근 이동 전표 30건.",
        "parameters": _schema({
            **_PERIOD_PROPS,
            "from_warehouse": _nullable("string", "보내는 창고 일부"),
            "to_warehouse": _nullable("string", "받는 창고 일부"),
            "item_search": _nullable("string", "품목코드 또는 품명 일부"),
        }),
        "run": _transfer_summary,
    },
    {
        "name": "document_search",
        "menus": _DOC_MENUS,
        "label": "전표 검색",
        "description": "전표 목록 찾기 (최근 순 30건). 거래처 · 기간 · 전표번호/품목으로 찾는다. 기간이 없으면 이번 달(전표번호로 찾을 땐 최근 3년).",
        "parameters": lambda user: _schema({
            "kind": {"type": "string", "enum": doc_kinds_for(user), "description": "전표 종류 (inbound 매입, outbound 매출, receipt_payment 수금/지급, transfer 재고이동, process 재고가공, "
                                                                            "inbound_return 매입반품(RI…), outbound_return 매출반품(RO…))"},
            "date_from": _nullable("string", "시작일 YYYY-MM-DD"),
            "date_to": _nullable("string", "종료일 YYYY-MM-DD"),
            "customer": _nullable("string", "거래처 코드 또는 이름 일부"),
            "keyword": _nullable("string", "전표번호 일부 또는 품목코드 · 품명 일부"),
        }),
        "run": _document_search,
    },
    {
        "name": "document_detail",
        "menus": _DOC_MENUS,
        "label": "전표 상세",
        "description": "전표 한 장의 헤더와 품목(최대 50줄) · 기타비용. 전표번호를 모르면 먼저 document_search.",
        "parameters": lambda user: _schema({
            "kind": {"type": "string", "enum": doc_kinds_for(user), "description": "전표 종류"},
            "receiptno": {"type": "string", "description": "전표번호 (가공은 가공번호)"},
        }),
        "run": _document_detail,
    },
    {
        "name": "instrument_summary",
        "menus": ("INSTRUMENT_STATUS",),
        "label": "어음수표현황",
        "description": "보유 받을어음 · 결제 전 지급어음 · 30일 내 만기 · 부도 요약, 만기 구간별 금액, 만기 가까운 순 목록 30건.",
        "parameters": _schema({
            "kind": {"type": "string", "enum": ["ALL", "RECEIVABLE", "PAYABLE"], "description": "RECEIVABLE = 받을어음, PAYABLE = 지급어음"},
            "maturity_from": _nullable("string", "만기 시작일 YYYY-MM-DD"),
            "maturity_to": _nullable("string", "만기 종료일 YYYY-MM-DD"),
            "customer": _nullable("string", "거래처 코드 또는 이름 일부"),
            "include_closed": {"type": "boolean", "description": "true = 결제 · 할인 · 부도 처리된 것까지, false = 아직 남은 것만(기본)"},
        }),
        "run": _instrument_summary,
    },
    {
        "name": "process_summary",
        "menus": ("ITEM_PROCESS_SEARCH",),
        "label": "재고가공현황",
        "description": "기간 재고가공 합계(건수 · 수량 · 중량 · 가공금액)와 최근 가공 전표 30건.",
        "parameters": _schema({
            **_PERIOD_PROPS,
            "customer": _nullable("string", "가공처 코드 또는 이름 일부"),
            "warehouse": _nullable("string", "창고 일부"),
            "item_search": _nullable("string", "품목코드 또는 품명 일부"),
        }),
        "run": _process_summary,
    },
    {
        "name": "ai_order_status",
        "menus": ("AI_ORDER_MANAGEMENT",),
        "label": "주문서관리",
        "description": "가공주문(주문서인식 · 직접 등록) 진행 상태별 건수(미전송 · 일부 전송 · 최적화 전송 · 가공완료)와 주문 목록 30건.",
        "parameters": _schema({
            "date_from": _nullable("string", "발주일 시작 YYYY-MM-DD"),
            "date_to": _nullable("string", "발주일 끝 YYYY-MM-DD"),
            "buyer": _nullable("string", "발주처 일부"),
            "progress": {"type": "string", "enum": ["ALL", "NONE", "PARTIAL", "SENT", "DONE"],
                         "description": "NONE 미전송, PARTIAL 일부 전송, SENT 최적화 전송, DONE 가공완료"},
        }),
        "run": _ai_order_status,
    },
    {
        "name": "month_close_status",
        "menus": ("MONTH_CLOSING",),
        "label": "월마감관리",
        "description": "몇 월까지 마감됐는지, 다음에 마감할 달, 연도의 월별 마감 여부 · 전표 수.",
        "parameters": _schema({
            "year": {"type": ["integer", "null"], "description": "연도 (없으면 올해)"},
        }),
        "run": _month_close_status,
    },
    {
        "name": "menu_guide",
        "menus": tuple(MENU_GUIDE_DATA),
        "label": "메뉴 사용 방법",
        "description": "메뉴(화면)의 사용 방법 · 입력 순서 · 저장 규칙 · 막히는 경우 · 수정/삭제 조건 상세 안내. '어떻게 해?', '왜 안 돼?' 같은 질문에 쓴다. 한 번에 최대 4개.",
        "parameters": lambda user: _schema({
            "menus": {"type": "array", "items": {"type": "string", "enum": guide_labels_for(user)}, "description": "메뉴 이름 (최대 4개)"},
        }),
        "run": _menu_guide,
    },
    {
        "name": "approval_status",
        "menus": ("CONTROL_MANAGEMENT",),
        "label": "승인 통제 현황",
        "description": "승인 통제 대기 건수와 대기 중인 요청 목록(최근 8건), 내 요청 · 반려 현황. 요청마다 승인요청이 된 이유(why)와 여신 내역.",
        "parameters": _schema({}),
        "run": _approval_status,
    },
    {
        "name": "credit_status",
        "menus": _CREDIT_FULL_MENUS + ("OUTBOUND_REGISTER", "OUTBOUND_RETURN", "RECEIPT_PAYMENT"),
        "label": "여신 통제",
        "description": ("여신 통제 계산. '왜 여신통제가 걸렸어?', 'OO상사 여신 얼마 남았어?', '500만원 더 팔면 걸려?' 같은 질문에 쓴다. "
                        "거래처의 여신한도 · 미수 잔액 · 승인 대기 · 남은 여신과 최근 여신 요청 내역(공식에 들어간 숫자)을 준다. "
                        "거래처원장 · 승인 통제 권한이 없으면 내가 올린 요청의 여신 내역만 나온다."),
        "parameters": _schema({
            "customer": _nullable("string", "거래처명 또는 거래처코드 (없으면 최근 여신 요청만)"),
            "sale_supply_amount": _nullable("number", "더 팔려는 매출 공급가(원, 부가세 별도). '이만큼 팔면 걸려?' 질문일 때만"),
        }),
        "run": _credit_status,
    },
    {
        "name": "my_payroll",
        "menus": ("PAYROLL_MY",),
        "label": "나의급여",
        "description": ("질문한 사람 본인의 급여 명세(마감된 달): 지급 · 공제 항목, 지급 합계 · 공제 합계 · 실지급액, 연도별 합계. "
                        "본인 것만 나온다 — 다른 사람 · 회사 전체 급여는 조회할 수 없다."),
        "parameters": _schema({
            "payym": _nullable("string", "귀속월 YYYY-MM (한 달만 볼 때)"),
            "year": {"type": ["integer", "null"], "description": "연도 (그해 명세를 모두 볼 때). 둘 다 없으면 최근 12개월"},
        }),
        "run": _my_payroll,
    },
    {
        "name": "my_leave",
        "menus": ("EAPPROVAL_LEAVE",),
        "label": "나의휴가",
        "description": ("질문한 사람 본인의 연차 발생 · 사용 · 결재중 · 잔여(연도별)와 승인된 휴가 · 결재중인 휴가 목록. "
                        "본인 것만 나온다 — 다른 사람 휴가는 조회할 수 없다."),
        "parameters": _schema({
            "year": {"type": ["integer", "null"], "description": "연도 (없으면 올해)"},
        }),
        "run": _my_leave,
    },
    {
        "name": "eapproval_status",
        "menus": tuple(menu for _, menu in EAPPROVAL_BOXES.values()),
        "label": "전자결재 결재함",
        "description": ("전자결재 문서함 조회: drafts 임시저장함 · mine 보낸문서함(내가 신청한 문서) · todo 결재대기함(내가 결재할 문서, "
                        "내 차례 건수와 결재대기함에 함께 보이는 승인 통제 요청 건수 포함) · done 결재완료함(내가 처리한 문서). 최근 순 30건."),
        "parameters": lambda user: _schema({
            "box": {"type": "string", "enum": eapproval_boxes_for(user), "description": "결재함"},
            "status": {"type": "string", "enum": ["ALL", "PENDING", "APPROVED", "REJECTED"], "description": "PENDING 진행중, APPROVED 완료, REJECTED 반려"},
            "date_from": _nullable("string", "신청일 시작 YYYY-MM-DD"),
            "date_to": _nullable("string", "신청일 끝 YYYY-MM-DD"),
            "keyword": _nullable("string", "문서번호 · 제목 · 작성자 일부"),
        }),
        "run": _eapproval_status,
    },
    {
        "name": "tax_invoice_status",
        "menus": ("TAX_INVOICE",),
        "label": "전자세금계산서",
        "description": ("기간(작성일자)의 전자세금계산서 발행 내역: 상태별 건수(성공 · 실패 · 접수 · 확인 필요), 정발행 · 수정발행 금액 합계, 목록 30건, "
                        "그리고 기간이 3개월 이내면 아직 세금계산서를 발행하지 않은 매출전표(건수 · 금액 · 거래처 정보 부족)."),
        "parameters": _schema({
            **_PERIOD_PROPS,
            "customer": _nullable("string", "거래처명 · 코드 · 계산서번호 · 전표번호 일부"),
            "status": {"type": "string", "enum": ["ALL", "ISSUED", "FAILED", "WAITING"], "description": "ISSUED 성공, FAILED 실패, WAITING 접수 · 확인 필요"},
        }),
        "run": _tax_invoice_status,
    },
    {
        "name": "master_lookup",
        "menus": tuple(menu for _, menu in MASTER_KINDS.values()),
        "label": "기준정보 조회",
        "description": ("우리 회사 기준정보 찾기: customer 거래처(사업자번호 · 대표자 · 연락처 · 주소 · 계좌 · 여신한도 · 기초잔액), item 품목코드, "
                        "code 공통코드(창고 · 강종 · 표면 · 단위 · 공정 · 기타비용 · 은행 등), company 우리 회사 회사정보. 최대 30건."),
        "parameters": lambda user: _schema({
            "kind": {"type": "string", "enum": master_kinds_for(user), "description": "종류"},
            "keyword": _nullable("string", "코드 · 이름 · 사업자번호 일부"),
            "code_group": _nullable("string", "공통코드 그룹 이름 또는 코드 (예: 창고, WAREHOUSE). code 일 때만"),
            "include_unused": {"type": "boolean", "description": "true = 사용중지 포함"},
        }),
        "run": _master_lookup,
    },
    {
        "name": "optimization_status",
        "menus": ("AI_OPTIMIZATION",),
        "label": "가공최적화",
        "description": "가공최적화 계획 목록(임시저장 · 계획확정 · 가공완료 · 취소, 원자재 · 수율 · 투입/로스 중량)과 계획을 기다리는 품목 줄 수.",
        "parameters": _schema({
            "status": {"type": "string", "enum": ["OPEN", "DRAFT", "CONFIRMED", "DONE", "ALL"],
                       "description": "OPEN = 취소 제외 전부(기본), DRAFT 임시저장, CONFIRMED 계획확정, DONE 가공완료, ALL 취소 포함"},
        }),
        "run": _optimization_status,
    },
    {
        "name": "notice_list",
        "menus": ("CUSTOMER_SUPPORT", "NOTICE"),
        "label": "공지사항",
        "description": "공지사항 목록(사내 공지 · 운영사 공지, 권한 있는 쪽만, 상단 고정 먼저, 최근 15건씩) 또는 공지 한 건의 내용(post_id).",
        "parameters": _schema({
            "keyword": _nullable("string", "제목 · 내용 일부"),
            "post_id": {"type": ["integer", "null"], "description": "내용을 볼 공지 번호(id)"},
        }),
        "run": _notice_list,
    },
]
TOOLS_BY_NAME = {tool["name"]: tool for tool in TOOLS}


def allowed(user: dict, menus: tuple[str, ...]) -> bool:
    return any(security_module.has_menu(user, menuid) for menuid in menus)


def tools_for(user: dict) -> list[dict]:
    return [tool for tool in TOOLS if allowed(user, tool["menus"])]


# ── 메뉴별 답할 수 있는 범위 (현재 메뉴 목록 menucatalog01t 기준 · 12/09) ─────────────────────
# 화면은 있지만 AI 가 자료를 일부러 조회하지 않는 메뉴: 다른 사람의 급여 · 휴가 · 인사 · 계정 / 다른 회사(고객사) 자료
OTHER_PEOPLE_MENUS = frozenset({"PAYROLL", "PAYROLL_LEDGER", "PAYROLL_ITEMS", "USER_MANAGEMENT", "EAPPROVAL_LEAVE_LEDGER",
                                "EAPPROVAL_LEAVE_SETTING", "COMPANY_USER_MANAGEMENT", "USER_MENU_PERMISSION"})
OTHER_COMPANY_MENUS = frozenset({"COMPANY_REGISTRATION", "LICENSE_REVENUE", "AI_COST", "SHARED_STOCK",
                                 "PREPAID_BALANCE"})
DATA_MENUS = frozenset(m for tool in TOOLS if tool["name"] != "menu_guide" for m in tool["menus"])
_MENU_CACHE: dict[str, Any] = {"until": 0.0, "names": {}}


def menu_names() -> dict[str, str]:
    """사용 중인 메뉴 {menuid: 메뉴 이름} (화면 순서 · 60초 기억)."""
    from time import monotonic

    if _MENU_CACHE["until"] <= monotonic():
        with _shared_db.connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT menuid, menuname FROM menucatalog01t WHERE useyn = 'Y' ORDER BY sort_order, menuid")
            _MENU_CACHE["names"] = {m: n for m, n in cursor.fetchall()}
        _MENU_CACHE["until"] = monotonic() + 60
    return _MENU_CACHE["names"]


def menu_coverage(user: dict) -> dict[str, list[str]]:
    """사용자 메뉴를 AI 가 답하는 방식으로 나눈다 → 안내문에 넣어 '권한 없음'과 'AI 가 조회하지 않음'을 구분해 답하게 한다."""
    out: dict[str, list[str]] = {"data": [], "guide_only": [], "other_people": [], "other_company": [], "no_permission": []}
    for menuid, name in menu_names().items():
        if menuid == "AI_ASSISTANT":
            continue
        if not security_module.has_menu(user, menuid):
            out["no_permission"].append(name)
        elif menuid in OTHER_PEOPLE_MENUS:
            out["other_people"].append(name)
        elif menuid in OTHER_COMPANY_MENUS:
            out["other_company"].append(name)
        elif menuid in DATA_MENUS:
            out["data"].append(name)
        else:
            out["guide_only"].append(name)
    return out


def openai_tools(tools: list[dict], user: dict) -> list[dict]:
    """도구 정의. 전표 종류처럼 사용자 권한에 따라 고를 수 있는 값이 달라지는 도구는 그 사람 기준으로 만든다."""
    return [{"type": "function", "name": t["name"], "description": t["description"],
             "parameters": t["parameters"](user) if callable(t["parameters"]) else t["parameters"], "strict": True} for t in tools]


def run_tool(user: dict, name: str, args: dict) -> dict:
    """권한 재검사 후 실행. 실패해도 예외 대신 모델이 읽을 안내를 돌려준다."""
    tool = TOOLS_BY_NAME.get(name)
    if tool is None:
        return {"error": "없는 도구입니다."}
    if not allowed(user, tool["menus"]):
        return {"error": f"{tool['label']} 메뉴 권한이 없어 조회할 수 없습니다."}
    try:
        return to_jsonable(tool["run"](user, args if isinstance(args, dict) else {}))
    except (ToolError, PermissionError, LookupError, ValueError) as error:   # 화면 함수의 안내 문구 (권한 · 없음 · 입력 오류)
        return {"error": str(error)}


def month_bounds(value: date) -> tuple[date, date]:
    return value.replace(day=1), value.replace(day=calendar.monthrange(value.year, value.month)[1])
