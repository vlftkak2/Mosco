"""급여관리 (메뉴: 급여입력 PAYROLL · 급여대장 PAYROLL_LEDGER(= PAYROLL 권한) · 나의 급여 PAYROLL_MY).

테이블: pay_slip01t (한 행 = 회사 × 귀속월 × 직원) · pay_item01t (회사별 지급항목: 기본 11개 사용 여부 + 추가 항목). 흐름은 세 단계뿐이다.
  0) 지급항목 설정(메뉴 PAYROLL_ITEMS = PAYROLL 권한): 항목 추가 · 삭제 · 순서 · 전월 복사 여부.
     기본 항목은 pay_slip01t 칸, 추가 항목(x1, x2 …) 금액은 pay_slip01t.pay_extra(jsonb)에 둔다.
     금액이 있는 급여가 있는 항목은 지워도 행을 남겨(useyn = 'N') 지난 급여 · 급여대장 · 나의 급여에 그대로 보인다.
     추가 항목의 이름 · 과세 기준은 급여마다 extra_info 에 남긴다: limit = 공제를 계산할 때 쓴 비과세 한도, label = 마감할 때 이름
     → 설정을 나중에 바꿔도 마감된 명세서는 그대로. 마감취소하면 이름은 지금 설정을 따르고, 과세 기준은 다시 계산할 때 바뀐다.
  1) 전월 불러오기 : 그달 재직자 행을 만든다. 지난달 행이 있으면 고정값(가족 수 · 기본급 · 고정수당 · 계좌)을 복사,
                     연장근무 · 상여 같은 변동분은 0. 공제는 자동 계산.
  2) 입력 · 저장   : 변동분을 넣으면 화면이 /calc 로 공제를 다시 계산해 채운다 (공제 칸은 직접 고칠 수 있다).
  3) 마감          : 그달 전체를 잠근다. 마감된 달만 직원 본인이 '나의 급여'에서 본다. 마감취소하면 다시 고칠 수 있다.

회사 분리: 모든 조회 · 저장은 로그인한 사용자의 companyid 로만 한다 (모스코 관리자도 다른 회사 급여는 볼 수 없다).

계산 규칙 (요율이 바뀌면 아래 표만 고친다)
  - 비과세: 식대 · 자가운전보조금 · 보육수당 · 연구수당(연구원 등 대상자) 각 월 20만원까지
            보육수당은 2026년부터 6세 이하 자녀 1명당 20만원 (childcare_cnt)
  - 국민연금 = 기본급(상 · 하한 적용, 천원 미만 절사) × 근로자 요율   ← 4대보험 보수월액 = 기본급 (따로 입력하지 않는다)
  - 건강보험 = 기본급 × 근로자 요율,  장기요양 = 건강보험료 × (장기요양요율 ÷ 건강보험요율)
  - 고용보험 = 과세 지급액 × 0.9%
  - 소득세   = 국세청 근로소득 간이세액표(과세 지급액 · 공제대상가족 수) − 자녀 공제, × 원천징수 비율(80/100/120%). 1,000원 미만이면 떼지 않는다(소액부징수)
  - 지방소득세 = 소득세 × 10%
  - 모든 공제액은 10원 미만 절사
  - 직접 입력한 공제(ded_manual)는 다시 계산하지 않는다. 장기요양 · 지방소득세는 직접 입력한 건강보험 · 소득세를 따라간다.
    다음 달 불러오기: 4대보험 0원(면제)은 계속, 국민연금 · 건강 · 장기요양 금액은 같은 해 안에서만 이어진다 (_carry_manual)
"""
import json
import re
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from psycopg2.extras import Json

import db as _db
from validation_messages import josa

KST = ZoneInfo("Asia/Seoul")
# 메뉴별 권한 = 화면 하나에 하나 (0028)
MENU_PAYROLL = "PAYROLL"        # 급여등록 (생성 · 계산 · 저장 · 삭제 · 마감)
MENU_LEDGER = "PAYROLL_LEDGER"  # 급여대장 (조회)
MENU_ITEMS = "PAYROLL_ITEMS"    # 급여설정 (지급 · 공제 항목)
MENU_MY = "PAYROLL_MY"          # 나의 급여

PAY_FIELDS = ("pay_base", "pay_position", "pay_duty", "pay_overtime", "pay_bonus", "pay_leave", "pay_etc",
              "pay_meal", "pay_car", "pay_childcare", "pay_research")
DED_FIELDS = ("ded_pension", "ded_health", "ded_care", "ded_employ", "ded_income", "ded_local", "ded_etc")
MANUAL_FIELDS = DED_FIELDS[:-1]   # 자동 계산하는 공제 (기타공제는 늘 직접 입력)
BASIS_FIELDS = ("base_monthly", "family_cnt", "child_cnt", "tax_rate", "childcare_cnt")
TEXT_FIELDS = ("bankname", "accountno", "remark")
# 전월 불러오기 때 복사하는 칸 (변동분 · 공제는 빼고)
COPY_FIELDS = BASIS_FIELDS + ("pay_base", "pay_position", "pay_duty", "pay_meal", "pay_car", "pay_childcare", "pay_research", "bankname", "accountno")
CHILDCARE_PER_CHILD_FROM = "2026-01"   # 보육수당 비과세: 이 귀속월부터 자녀 1명당 20만원 (그 전은 직원당 20만원)
MIN_INCOME_TAX = 1_000   # 소액부징수: 한 달 소득세가 이보다 적으면 떼지 않는다
NONTAX_LIMIT = {"pay_meal": 200_000, "pay_car": 200_000, "pay_childcare": 200_000, "pay_research": 200_000}
PAY_LABELS = {"pay_base": "기본급", "pay_position": "직책수당", "pay_duty": "업무분담수당", "pay_overtime": "연장근무수당",
              "pay_bonus": "상여", "pay_leave": "연차수당", "pay_etc": "기타지급", "pay_meal": "식대", "pay_car": "자가운전보조금",
              "pay_childcare": "보육수당", "pay_research": "연구수당"}
CUSTOM_KEY = re.compile(r"^x[1-9][0-9]{0,3}$")   # 추가 지급항목 키 (x1, x2 …)
MAX_CUSTOM = 30                                    # 회사별 추가 항목 (사용 중) 최대 개수

# 4대보험 근로자 부담 요율 (귀속년도별). 장기요양은 (장기요양요율, 건강보험요율) 비율로 건강보험료에 곱한다.
INSURANCE_RATES = {
    2025: {"pension": 0.045, "health": 0.03545, "care": (0.9182, 7.09), "employ": 0.009},
    2026: {"pension": 0.0475, "health": 0.03595, "care": (0.9448, 7.19), "employ": 0.009},
    2027: {"pension": 0.05, "health": 0.03595, "care": (0.9994, 7.19), "employ": 0.009},
}
# 국민연금 기준소득월액 상 · 하한 (적용 시작 귀속월 → (하한, 상한)) — 매년 7월에 바뀐다
PENSION_LIMITS = [("2025-07", 400_000, 6_370_000), ("2026-07", 410_000, 6_590_000)]
# 간이세액표 자녀 공제 (8세 이상 20세 이하): (적용 시작 귀속월, 1명, 2명, 3명부터 1명당 추가)
CHILD_CREDIT = [("2024-03", 12_500, 29_160, 25_000), ("2026-03", 20_830, 45_830, 33_330)]

_TABLE = json.loads((Path(__file__).with_name("income_tax_table.json")).read_text(encoding="utf-8"))
_ROWS = _TABLE["rows"]            # [이상(천원), 미만(천원), 가족 1~11명 세액]
_AT_10000 = _TABLE["at_10000"]    # 월급여 1,000만원일 때 가족 1~11명 세액


def _today() -> date:
    return datetime.now(KST).date()


def _floor10(value: float) -> int:
    value = round(value, 4)   # 3,550,000 × 0.009 = 31949.999… 같은 소수 오차를 먼저 없앤다
    return int(value // 10 * 10) if value > 0 else 0


def _has(user: dict, menuid: str) -> bool:
    return (user.get("companyid") == "001" and user.get("authority") == "MASTER") or menuid in (user.get("menuids") or ())


def _require(user: dict, menuid: str = MENU_PAYROLL, what: str = "급여등록"):
    if not _has(user, menuid):
        raise PermissionError(f"{what} 권한이 없습니다.")


def _require_any(user: dict, menuids: tuple, what: str):
    if not any(_has(user, menuid) for menuid in menuids):
        raise PermissionError(f"{what} 권한이 없습니다.")


def _check_ym(payym: str) -> str:
    text = str(payym or "").strip()
    try:
        year, month = (int(x) for x in text.split("-"))
        if not (2000 <= year <= 2100 and 1 <= month <= 12):
            raise ValueError
    except ValueError as error:
        raise ValueError("귀속년월을 확인해 주세요 (예: 2026-05).") from error
    return f"{year:04d}-{month:02d}"


def _ym_text(payym: str) -> str:
    """'2026-05' → '2026년 5월' (안내 문구용)."""
    year, month = str(payym).split("-")[:2]
    return f"{int(year)}년 {int(month)}월"


def _month_range(payym: str) -> tuple[date, date]:
    year, month = (int(x) for x in payym.split("-"))
    first = date(year, month, 1)
    last = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return first, date.fromordinal(last.toordinal() - 1)


def _pick(periods: list, payym: str):
    """(시작 귀속월, ...) 목록에서 payym 에 적용되는 것 (없으면 가장 이른 것)."""
    found = periods[0]
    for period in periods:
        if period[0] <= payym:
            found = period
    return found


# ── 계산 ───────────────────────────────────────────────────────────
def _extra(slip: dict) -> dict:
    return slip.get("pay_extra") or {}


def _kept(slip: dict, what: str) -> dict:
    """급여에 남긴 추가 항목 기준: what = limit(비과세 한도) · label(마감할 때 이름) → {키: 값}."""
    return {k: v[what] for k, v in (slip.get("extra_info") or {}).items() if what in v}


def pay_sum(slip: dict) -> int:
    """지급 합계 = 기본 항목 칸 + 추가 항목(pay_extra)."""
    return sum(int(slip.get(f) or 0) for f in PAY_FIELDS) + sum(int(v or 0) for v in _extra(slip).values())


def taxable_pay(slip: dict, limits: dict | None = None) -> int:
    """과세 지급액 = 지급 합계 − 비과세(식대 · 자가운전 · 보육 · 연구 각 20만원까지 + 추가 항목 중 비과세는 그 한도까지).
    limits: 추가 항목 키 → 월 비과세 한도 (None 또는 없으면 과세). 급여에 남긴 기준(extra_info)이 있으면 그것이 먼저."""
    limits = {**(limits or {}), **_kept(slip, "limit")}
    total = 0
    for field in PAY_FIELDS:
        amount = int(slip.get(field) or 0)
        limit = NONTAX_LIMIT.get(field)
        if field == "pay_childcare" and str(slip.get("payym") or "") >= CHILDCARE_PER_CHILD_FROM:
            limit *= int(slip.get("childcare_cnt") or 1)
        total += max(0, amount - limit) if limit else amount
    for key, value in _extra(slip).items():
        amount = int(value or 0)
        limit = limits.get(key)
        total += max(0, amount - limit) if limit is not None else amount
    return total


def table_tax(monthly: int, family: int) -> int:
    """간이세액표 세액 (자녀 공제 · 비율 적용 전). 가족 11명 초과는 표의 규칙대로 1명당 (10명 − 11명) 차이만큼 더 뺀다."""
    family = max(1, int(family or 1))

    def by_family(values: list) -> int:
        if family <= 11:
            return values[family - 1]
        return max(0, values[10] - (values[9] - values[10]) * (family - 11))

    thousand = monthly // 1000
    if thousand < 770:
        return 0
    if thousand < 10_000:
        for row in _ROWS:
            if row[0] <= thousand < row[1]:
                return by_family(row[2:])
        return 0
    base = by_family(_AT_10000)
    if monthly == 10_000_000:
        return base
    over = monthly - 10_000_000
    if monthly <= 14_000_000:
        return int(base + over * 0.98 * 0.35 + 25_000)
    if monthly <= 28_000_000:
        return int(base + 1_397_000 + (monthly - 14_000_000) * 0.98 * 0.38)
    if monthly <= 30_000_000:
        return int(base + 6_610_600 + (monthly - 28_000_000) * 0.98 * 0.40)
    if monthly <= 45_000_000:
        return int(base + 7_394_600 + (monthly - 30_000_000) * 0.40)
    if monthly <= 87_000_000:
        return int(base + 13_394_600 + (monthly - 45_000_000) * 0.42)
    return int(base + 31_034_600 + (monthly - 87_000_000) * 0.45)


def income_tax(payym: str, monthly: int, family: int, children: int, rate: int) -> int:
    tax = table_tax(monthly, family)
    _, one, two, extra = _pick(CHILD_CREDIT, payym)
    children = max(0, int(children or 0))
    credit = 0 if children == 0 else one if children == 1 else two + extra * (children - 2)
    tax = max(0, tax - credit)
    tax = _floor10(tax * (int(rate or 100) / 100))
    return tax if tax >= MIN_INCOME_TAX else 0


def calc_deductions(payym: str, slip: dict, limits: dict | None = None) -> dict:
    """공제 자동 계산 (기타공제는 그대로 둔다). 국민연금 · 건강보험은 기본급 기준 (기본급이 없으면 과세 지급액).
    slip['ded_manual'] 에 있는 칸은 직접 입력한 값 그대로."""
    payym = _check_ym(payym)
    slip = {**slip, "payym": payym}
    manual = set(slip.get("ded_manual") or ())

    def pick(field: str, auto: int) -> int:
        return int(slip.get(field) or 0) if field in manual else auto

    year = int(payym[:4])
    rates = INSURANCE_RATES.get(year) or INSURANCE_RATES[max(INSURANCE_RATES) if year > max(INSURANCE_RATES) else min(INSURANCE_RATES)]
    taxable = taxable_pay(slip, limits)
    if pay_sum(slip) <= 0:
        # 지급이 없는 달(무급휴직 등)은 보험료 · 세금도 떼지 않는다
        return {**{f: pick(f, 0) for f in MANUAL_FIELDS}, "ded_etc": int(slip.get("ded_etc") or 0)}
    basis = int(slip.get("pay_base") or 0) or taxable
    _, low, high = _pick(PENSION_LIMITS, payym)
    pension_basis = min(max(basis, low), high) // 1000 * 1000 if basis > 0 else 0
    health = pick("ded_health", _floor10(basis * rates["health"]))
    care_rate, health_rate = rates["care"]
    tax = pick("ded_income", income_tax(payym, taxable, slip.get("family_cnt") or 1, slip.get("child_cnt") or 0, slip.get("tax_rate") or 100))
    return {
        "ded_pension": pick("ded_pension", _floor10(pension_basis * rates["pension"])),
        "ded_health": health,
        "ded_care": pick("ded_care", _floor10(health * care_rate / health_rate)),
        "ded_employ": pick("ded_employ", _floor10(taxable * rates["employ"])),
        "ded_income": tax,
        "ded_local": pick("ded_local", _floor10(tax * 0.1)),
        "ded_etc": int(slip.get("ded_etc") or 0),
    }


def _carry_manual(base: dict, payym: str) -> dict:
    """다음 달로 이어 갈 직접 입력 공제 {칸: 금액}. 0원(면제 대상)은 계속 이어지고, 금액은 요율이 바뀌는 새해 전까지만.
    고용보험 금액 · 소득세 · 지방소득세는 그달 지급액에 따라 달라 매달 새로 계산한다."""
    same_year = base["payym"][:4] == payym[:4]
    return {f: int(base[f]) for f in ("ded_pension", "ded_health", "ded_care", "ded_employ")
            if f in (base["ded_manual"] or ()) and (not base[f] or (same_year and f != "ded_employ"))}


def _totals(slip: dict, limits: dict | None = None) -> dict:
    pay = pay_sum(slip)
    ded = sum(int(slip.get(f) or 0) for f in DED_FIELDS)
    return {"pay_total": pay, "ded_total": ded, "net_pay": pay - ded, "taxable": taxable_pay(slip, limits)}


# ── 입력값 정리 ─────────────────────────────────────────────────────
def _money(value, what: str) -> int:
    try:
        amount = int(round(float(value or 0)))
    except (TypeError, ValueError) as error:
        raise ValueError(f"{what} 금액은 숫자로 입력해 주세요.") from error
    if abs(amount) > 10_000_000_000:
        raise ValueError(f"{what} 금액이 너무 큽니다. 금액을 확인해 주세요.")
    return amount


def _clean(data: dict, defs: list | None = None) -> dict:
    """화면 값 정리. 추가 항목 금액은 data[키] 또는 data['pay_extra'][키] 로 받아 pay_extra 에 모은다 (0원은 뺀다).
    defs: 회사 지급항목 (삭제된 항목 포함 — 지난 급여에 남은 금액도 저장할 수 있게). 모르는 키는 버린다."""
    out = {}
    for field in PAY_FIELDS + DED_FIELDS + ("base_monthly",):
        try:
            value = int(round(float(data.get(field) or 0)))
        except (TypeError, ValueError) as error:
            raise ValueError("금액은 숫자로 입력해 주세요.") from error
        if field != "pay_etc" and field != "ded_etc" and value < 0:
            raise ValueError("금액은 0 이상으로 입력해 주세요 (기타지급 · 기타공제만 음수 가능).")
        if abs(value) > 10_000_000_000:
            raise ValueError("금액이 너무 큽니다. 금액을 확인해 주세요.")
        out[field] = value
    try:
        out["family_cnt"] = int(data.get("family_cnt") or 1)
        out["child_cnt"] = int(data.get("child_cnt") or 0)
        out["tax_rate"] = int(data.get("tax_rate") or 100)
        out["childcare_cnt"] = int(data.get("childcare_cnt") or 1)
    except (TypeError, ValueError) as error:
        raise ValueError("공제대상가족 수 · 자녀 수는 숫자로 입력해 주세요.") from error
    if not 1 <= out["family_cnt"] <= 20:
        raise ValueError("공제대상가족 수는 본인을 포함해 1~20명으로 입력해 주세요.")
    if not 0 <= out["child_cnt"] <= out["family_cnt"] - 1:
        raise ValueError("자녀 수는 공제대상가족 수(본인 포함)보다 1명 이상 적어야 합니다.")
    if out["tax_rate"] not in (80, 100, 120):
        raise ValueError("원천징수 비율은 80 · 100 · 120% 중에서 골라 주세요.")
    if not 1 <= out["childcare_cnt"] <= 20:
        raise ValueError("보육수당을 받는 6세 이하 자녀 수는 1~20명으로 입력해 주세요.")
    manual = data.get("ded_manual")
    out["ded_manual"] = [f for f in MANUAL_FIELDS if isinstance(manual, list) and f in manual]
    out["base_monthly"] = out["pay_base"]   # 보수월액 칸은 기록용: 항상 기본급과 같다
    given = data.get("pay_extra") if isinstance(data.get("pay_extra"), dict) else {}
    # 과세 기준: 화면이 마지막 공제 계산(/calc) 때 받은 값을 그대로 돌려보낸다 (계좌만 고쳐 저장하면 예전 기준 유지). 없으면 지금 설정
    basis = data.get("pay_limits") if isinstance(data.get("pay_limits"), dict) else {}
    extra, info = {}, {}
    for item in defs or ():
        key = item["key"]
        if item["builtin"] or (key not in data and key not in given):
            continue
        amount = _money(data[key] if key in data else given.get(key), item["label"])
        if amount < 0:
            raise ValueError(f"{item['label']} 금액은 0 이상으로 입력해 주세요.")
        if amount:
            extra[key] = amount
            limit = basis.get(key, item["limit"])
            info[key] = {"limit": limit if limit is None or (type(limit) is int and 0 <= limit <= 10_000_000) else item["limit"]}
    out["pay_extra"], out["extra_info"] = extra, info
    for field, size in (("bankname", 50), ("accountno", 50), ("remark", 200)):
        out[field] = str(data.get(field) or "").strip()[:size]
    return out


# ── DB ─────────────────────────────────────────────────────────────
_SLIP_COLS = ", ".join(("s.payym", "s.useremail", "s.paydate") + tuple(f"s.{f}" for f in BASIS_FIELDS + PAY_FIELDS + DED_FIELDS + TEXT_FIELDS) + ("s.pay_extra", "s.extra_info", "s.ded_manual", "s.closeyn"))
_USER_COLS = """COALESCE(u.username, s.useremail) AS username, COALESCE(u.empno, '') AS empno, COALESCE(u.team, '') AS team,
                COALESCE(u.position, '') AS position, COALESCE(u.worktype, 'REGULAR') AS worktype, u.birthdate, u.hiredate, u.retiredate"""


def _rows(cursor) -> list:
    cols = [c[0] for c in cursor.description]
    return [dict(zip(cols, row)) for row in cursor.fetchall()]


def _out(row: dict, limits: dict | None = None) -> dict:
    """화면용 한 줄: 추가 항목 금액은 키 그대로 펼친다 (x1: 50000) — 화면은 기본 · 추가 항목을 같은 방식으로 읽는다."""
    item = {k: (v.isoformat() if isinstance(v, date) else v) for k, v in row.items()}
    item["pay_extra"] = dict(_extra(row))
    item.pop("extra_info", None)
    item["pay_limits"], item["pay_names"] = _kept(row, "limit"), _kept(row, "label")
    for key, value in item["pay_extra"].items():
        item.setdefault(key, value)
    item.update(_totals(row, limits))
    return item


def _is_closed(cursor, companyid: str, payym: str) -> bool:
    """그달이 마감됐는지. 그달 행을 잠가 마감(set_close)과 동시에 고치는 일을 막는다 (트랜잭션 끝까지)."""
    cursor.execute("SELECT closeyn FROM pay_slip01t WHERE companyid = %s AND payym = %s FOR UPDATE", (companyid, payym))
    return any(row[0] == "Y" for row in cursor.fetchall())


def _active_users(cursor, companyid: str, payym: str) -> list:
    """그달 재직자: (계정 사용 중 또는 퇴사 처리된 계정) + 입사일 ≤ 말일 + (퇴사일 없음 또는 ≥ 1일).
    퇴사일을 저장하면 계정이 바로 비활성되므로, 퇴사월 급여가 빠지지 않게 퇴사일이 있는 계정은 날짜로만 판단한다.
    사업장 계정(다른 사업장 소속 직원의 업무용 계정)은 빠진다 — 급여는 소속 사업장 한 곳에서만 (12/06)."""
    first, last = _month_range(payym)
    cursor.execute(
        """SELECT email, username, COALESCE(empno, '') AS empno, COALESCE(team, '') AS team, COALESCE(position, '') AS position
             FROM user01t
            WHERE companyid = %s AND home_companyid IS NULL AND (UPPER(COALESCE(useyn, 'N')) = 'Y' OR retiredate IS NOT NULL)
              AND (hiredate IS NULL OR hiredate <= %s) AND (retiredate IS NULL OR retiredate >= %s)
            ORDER BY empno NULLS LAST, username""",
        (companyid, last, first),
    )
    return _rows(cursor)


def list_slips(user: dict, payym: str) -> dict:
    """급여입력 · 급여대장: 그달 급여 목록 + 아직 급여가 없는 재직자(추가 후보)."""
    _require_any(user, (MENU_PAYROLL, MENU_LEDGER), "급여등록")   # 급여대장도 명세를 연다
    companyid, payym = user["companyid"], _check_ym(payym)
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT {_SLIP_COLS}, {_USER_COLS}
                  FROM pay_slip01t s
                  LEFT JOIN user01t u ON u.companyid = s.companyid AND u.email = s.useremail
                 WHERE s.companyid = %s AND s.payym = %s
                 ORDER BY COALESCE(u.empno, '') = '', u.empno, u.username""",
            (companyid, payym),
        )
        rows = _rows(cursor)   # 항목 조회 전에 받아 둔다 (같은 커서)
        defs = _item_defs(cursor, companyid)
        items = [_out(r, _limits(defs)) for r in rows]
        have = {i["useremail"] for i in items}
        candidates = [u for u in _active_users(cursor, companyid, payym) if u["email"] not in have]
        cursor.execute("SELECT MAX(payym) FROM pay_slip01t WHERE companyid = %s AND payym < %s", (companyid, payym))
        last_ym = cursor.fetchone()[0]
    return {"payym": payym, "closed": any(i["closeyn"] == "Y" for i in items), "items": items,
            "candidates": candidates, "last_payym": last_ym, "today": _today().isoformat(), "pay_items": defs}


# ── 지급항목 설정 (pay_item01t) ──────────────────────────────────────
def _item_defs(cursor, companyid: str) -> list:
    """회사 지급항목 (사용 중 → 삭제됨, 각각 화면 순서). 기본 11개는 항상 들어 있고(행이 없으면 사용),
    추가 항목은 금액이 남아 삭제 표시만 된 것(use False)도 포함한다 — 지난 급여에서 이름을 보여 주려고.
    한 항목: {key, label, builtin, limit(월 비과세 한도 · 과세면 None), fixed(전월 복사), use, sort}"""
    cursor.execute(
        "SELECT itemkey, itemname, taxfree_limit, fixedyn, sort_order, useyn FROM pay_item01t WHERE companyid = %s",
        (companyid,),
    )
    saved = {r[0]: r for r in cursor.fetchall()}
    defs = []
    for index, key in enumerate(PAY_FIELDS):
        _, _, _, fixedyn, sort_order, useyn = saved.get(key) or (key, None, None, None, None, "Y")
        defs.append({
            "key": key, "label": PAY_LABELS[key], "builtin": True, "limit": NONTAX_LIMIT.get(key),
            "fixed": True if key == "pay_base" else (fixedyn == "Y") if fixedyn else key in COPY_FIELDS,
            "use": key == "pay_base" or useyn == "Y", "sort": index if sort_order is None else sort_order,
        })
    for key, name, limit, fixedyn, sort_order, useyn in saved.values():
        if key in PAY_FIELDS or not CUSTOM_KEY.match(key):
            continue
        defs.append({
            "key": key, "label": name or key, "builtin": False, "limit": limit, "fixed": fixedyn == "Y",
            "use": useyn == "Y", "sort": 100 + int(key[1:]) if sort_order is None else sort_order,
        })
    defs.sort(key=lambda d: (not d["use"], d["sort"], d["key"]))
    return defs


def _limits(defs: list) -> dict:
    """추가 항목 키 → 월 비과세 한도 (과세 항목은 None)."""
    return {d["key"]: d["limit"] for d in defs if not d["builtin"]}


def _used_extra_keys(cursor, companyid: str) -> set:
    """금액이 남아 있는 추가 항목 키 (지울 때 행을 남길지 정한다)."""
    cursor.execute(
        "SELECT DISTINCT jsonb_object_keys(pay_extra) FROM pay_slip01t WHERE companyid = %s AND pay_extra <> '{}'::jsonb",
        (companyid,),
    )
    return {r[0] for r in cursor.fetchall()}


def get_items(user: dict) -> dict:
    """지급항목 설정 화면: 회사 지급항목 + used(금액이 있는 급여가 있는지 — 삭제해도 지난 급여에 남는다는 안내용)."""
    _require(user, MENU_ITEMS, "급여설정")
    companyid = user["companyid"]
    with _db.connect() as connection, connection.cursor() as cursor:
        defs = _item_defs(cursor, companyid)
        used = _used_extra_keys(cursor, companyid)
        cursor.execute(
            f"SELECT {', '.join(f'BOOL_OR({f} <> 0)' for f in PAY_FIELDS)} FROM pay_slip01t WHERE companyid = %s",
            (companyid,),
        )
        flags = cursor.fetchone() or ()
    used |= {f for f, flag in zip(PAY_FIELDS, flags) if flag}
    return {"pay_items": [{**d, "used": d["key"] in used} for d in defs]}


def save_items(user: dict, items: list) -> dict:
    """지급항목 설정 저장. items = 쓰는 항목 (화면 순서) [{key?, label, limit, fixed}] — key 가 없으면 새 추가 항목.
    목록에 없는 항목은 삭제: 기본 항목 · 금액이 남은 추가 항목은 useyn = 'N'(지난 급여에 그대로 보임),
    한 번도 쓰지 않은 추가 항목은 행을 지운다. 기본 항목은 이름 · 과세 구분을 바꿀 수 없다 (법정 비과세는 코드 기준)."""
    _require(user, MENU_ITEMS, "급여설정")
    companyid = user["companyid"]
    if not isinstance(items, list):
        raise ValueError("지급항목 정보가 올바르지 않습니다. 화면을 새로 조회한 뒤 다시 저장해 주세요.")
    with _db.connect() as connection, connection.cursor() as cursor:
        # 같은 회사 설정을 동시에 저장하지 않게 회사 행들을 잠근다
        cursor.execute("SELECT itemkey FROM pay_item01t WHERE companyid = %s FOR UPDATE", (companyid,))
        defs = {d["key"]: d for d in _item_defs(cursor, companyid)}
        next_no = max([int(k[1:]) for k in defs if CUSTOM_KEY.match(k)] or [0]) + 1
        listed, names, rows = set(), set(), []
        for raw in items:
            raw = raw if isinstance(raw, dict) else {}
            key = str(raw.get("key") or "").strip()
            if key and key not in defs:
                raise LookupError("지급항목을 찾을 수 없습니다. 화면을 새로 조회해 주세요.")
            if key and key in listed:
                raise ValueError("같은 지급항목이 두 번 들어 있습니다.")
            builtin = key in PAY_FIELDS
            if builtin:
                label, limit = PAY_LABELS[key], NONTAX_LIMIT.get(key)
            else:
                label = re.sub(r"\s+", " ", str(raw.get("label") or "")).strip()
                if not label:
                    raise ValueError("추가 항목 이름을 입력해 주세요.")
                if len(label) > 50:
                    raise ValueError(f"항목 이름은 50자까지 입력할 수 있습니다 ({label[:20]}…).")
                limit = raw.get("limit")
                if limit in (None, ""):
                    limit = None
                else:
                    try:
                        limit = int(limit)
                    except (TypeError, ValueError) as error:
                        raise ValueError(f"{label}의 비과세 한도는 숫자로 입력해 주세요.") from error
                    if not 0 <= limit <= 10_000_000:
                        raise ValueError(f"{label}의 비과세 한도는 0원에서 1,000만원 사이로 입력해 주세요.")
                if not key:
                    key = f"x{next_no}"
                    next_no += 1
            if label in names:
                raise ValueError(f"'{label}' 항목이 이미 있습니다. 이름을 다르게 입력해 주세요.")
            names.add(label)
            listed.add(key)
            rows.append((key, builtin, label, limit, True if key == "pay_base" else bool(raw.get("fixed"))))
        if "pay_base" not in listed:
            rows.insert(0, ("pay_base", True, PAY_LABELS["pay_base"], None, True))
            listed.add("pay_base")
        if sum(1 for r in rows if not r[1]) > MAX_CUSTOM:
            raise ValueError(f"추가 항목은 {MAX_CUSTOM}개까지 쓸 수 있습니다.")
        # 삭제해도 남는 항목(기본 항목 · 금액이 있는 추가 항목)과 같은 이름은 지난 급여에서 헷갈린다 → '다시 사용'으로 되살린다
        used = _used_extra_keys(cursor, companyid)
        for key, d in defs.items():
            if key not in listed and d["label"] in names and (d["builtin"] or key in used):
                raise ValueError(josa(f"'{d['label']}'", "은는") + " 삭제한 항목 이름입니다. "
                                 f"삭제한 항목에서 [다시 사용]을 누르거나 다른 이름을 입력해 주세요.")

        def upsert(key, name, limit, fixed, sort, use):
            cursor.execute(
                """INSERT INTO pay_item01t (companyid, companyname, itemkey, itemname, taxfree_limit, fixedyn, sort_order, useyn, created_by)
                   VALUES (%s, (SELECT companyname FROM company01t WHERE companyid = %s), %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (companyid, itemkey)
                   DO UPDATE SET itemname = EXCLUDED.itemname, taxfree_limit = EXCLUDED.taxfree_limit, fixedyn = EXCLUDED.fixedyn,
                                 sort_order = EXCLUDED.sort_order, useyn = EXCLUDED.useyn,
                                 updatedat = CURRENT_TIMESTAMP, updated_by = EXCLUDED.created_by
                   WHERE (pay_item01t.itemname, pay_item01t.taxfree_limit, pay_item01t.fixedyn, pay_item01t.sort_order, pay_item01t.useyn)
                         IS DISTINCT FROM (EXCLUDED.itemname, EXCLUDED.taxfree_limit, EXCLUDED.fixedyn, EXCLUDED.sort_order, EXCLUDED.useyn)""",
                (companyid, companyid, key, name, limit, "Y" if fixed else "N", sort, "Y" if use else "N", user.get("email")),
            )

        for sort, (key, builtin, label, limit, fixed) in enumerate(rows):
            upsert(key, None if builtin else label, None if builtin else limit, fixed, sort, True)
        hidden = removed = 0
        rest = [(k, d) for k, d in defs.items() if k not in listed]
        for sort, (key, d) in enumerate(rest, start=len(rows)):
            if d["builtin"] or key in used:
                hidden += 1 if d["use"] else 0
                upsert(key, None if d["builtin"] else d["label"], None if d["builtin"] else d["limit"], d["fixed"], sort, False)
            else:
                cursor.execute("DELETE FROM pay_item01t WHERE companyid = %s AND itemkey = %s", (companyid, key))
                removed += 1
    result = get_items(user)
    result.update({"hidden": hidden, "removed": removed})
    return result


def period_ledger(user: dict, from_ym: str, to_ym: str) -> dict:
    """기간 급여대장: 시작월 ~ 끝월의 년-월별 급여 줄. 귀속월 범위로 조회해 PK 인덱스를 탄다."""
    _require(user, MENU_LEDGER, "급여대장")
    companyid = user["companyid"]
    from_ym, to_ym = _check_ym(from_ym), _check_ym(to_ym)
    if from_ym > to_ym:
        raise ValueError("시작월은 종료월보다 늦을 수 없습니다.")
    span = (int(to_ym[:4]) - int(from_ym[:4])) * 12 + int(to_ym[5:]) - int(from_ym[5:]) + 1
    if span > 36:
        raise ValueError("한 번에 36개월까지 조회할 수 있습니다.")
    with _db.connect() as connection, connection.cursor() as cursor:
        # 년-월별 급여 줄 (귀속월 → 사원번호 순) — 화면이 월마다 소계를 붙인다
        cursor.execute(
            f"""SELECT {_SLIP_COLS}, {_USER_COLS}
                  FROM pay_slip01t s
                  LEFT JOIN user01t u ON u.companyid = s.companyid AND u.email = s.useremail
                 WHERE s.companyid = %s AND s.payym BETWEEN %s AND %s
                 ORDER BY s.payym, COALESCE(u.empno, '') = '', u.empno, u.username""",
            (companyid, from_ym, to_ym),
        )
        rows = _rows(cursor)   # 항목 조회 전에 받아 둔다 (같은 커서)
        defs = _item_defs(cursor, companyid)
        items = [_out(r, _limits(defs)) for r in rows]
        # 기간 안 귀속월별 마감 여부 (급여가 있는 달만)
        cursor.execute(
            """SELECT payym, BOOL_AND(closeyn = 'Y') FROM pay_slip01t
                WHERE companyid = %s AND payym BETWEEN %s AND %s GROUP BY payym ORDER BY payym""",
            (companyid, from_ym, to_ym),
        )
        months = [{"payym": ym, "closed": bool(closed)} for ym, closed in cursor.fetchall()]
    return {"from_ym": from_ym, "to_ym": to_ym, "span": span, "items": items, "months": months, "pay_items": defs}


def calc(user: dict, payym: str, data: dict) -> dict:
    _require(user)
    with _db.connect() as connection, connection.cursor() as cursor:
        defs = _item_defs(cursor, user["companyid"])
    slip = _clean({**data, "pay_limits": None}, defs)   # 계산은 늘 지금 설정으로
    limits = _limits(defs)
    result = calc_deductions(payym, slip, limits)
    return {**result, **_totals({**slip, **result, "payym": payym}, limits), "pay_limits": limits}


def generate(user: dict, payym: str, paydate: date) -> dict:
    """전월 불러오기: 급여가 없는 재직자 행을 만든다. 가장 가까운 지난 급여(없으면 가장 가까운 뒤 달 급여)의 고정값을 복사한다."""
    _require(user)
    companyid, payym = user["companyid"], _check_ym(payym)
    with _db.connect() as connection, connection.cursor() as cursor:
        if _is_closed(cursor, companyid, payym):
            raise ValueError(f"{_ym_text(payym)} 급여는 마감되었습니다. 마감을 취소한 뒤 불러와 주세요.")
        cursor.execute("SELECT useremail FROM pay_slip01t WHERE companyid = %s AND payym = %s", (companyid, payym))
        have = {r[0] for r in cursor.fetchall()}
        targets = [u for u in _active_users(cursor, companyid, payym) if u["email"] not in have]
        if not targets:
            return {"created": 0, "copied": 0}
        # 복사하는 칸: 계산 기준 · 계좌 + 지급항목 설정에서 '전월 복사'인 사용 중 항목
        defs = _item_defs(cursor, companyid)
        limits = _limits(defs)
        copy_pay = tuple(d["key"] for d in defs if d["builtin"] and d["use"] and d["fixed"])
        copy_extra = {d["key"] for d in defs if not d["builtin"] and d["use"] and d["fixed"]}
        copy_fields = BASIS_FIELDS + copy_pay + ("bankname", "accountno")
        # 직원마다 가장 가까운 급여: 이번 달 이전 것이 있으면 그것, 없으면 이후 가장 가까운 달 (지난 급여를 거꾸로 입력할 때)
        cursor.execute(
            f"""SELECT DISTINCT ON (useremail) useremail, payym, {', '.join(copy_fields + MANUAL_FIELDS)}, pay_extra, ded_manual
                  FROM pay_slip01t
                 WHERE companyid = %s AND payym <> %s AND useremail = ANY(%s)
                 ORDER BY useremail, (payym > %s), CASE WHEN payym < %s THEN payym END DESC, payym""",
            (companyid, payym, [u["email"] for u in targets], payym, payym),
        )
        prev = {r["useremail"]: r for r in _rows(cursor)}
        copied = 0
        for target in targets:
            base = prev.get(target["email"])
            slip = {f: 0 for f in PAY_FIELDS + DED_FIELDS}
            slip.update({"base_monthly": 0, "family_cnt": 1, "child_cnt": 0, "tax_rate": 100, "childcare_cnt": 1, "bankname": "", "accountno": "", "remark": "",
                         "pay_extra": {}, "extra_info": {}, "ded_manual": []})
            if base:
                copied += 1
                slip.update({f: base[f] for f in copy_fields})
                slip["pay_extra"] = {k: v for k, v in _extra(base).items() if k in copy_extra and v}
                slip["extra_info"] = {k: {"limit": limits.get(k)} for k in slip["pay_extra"]}
                carried = _carry_manual(base, payym) if pay_sum(slip) > 0 else {}
                slip.update(carried, ded_manual=list(carried))
            year, month = payym.split("-")
            slip["remark"] = f"{year}년 {int(month)}월 급여"
            slip["base_monthly"] = slip["pay_base"]
            if base:
                slip.update(calc_deductions(payym, slip, limits))
            _insert(cursor, user, payym, target["email"], paydate, slip)
    return {"created": len(targets), "copied": copied}


_WRITE_FIELDS = BASIS_FIELDS + PAY_FIELDS + DED_FIELDS + TEXT_FIELDS + ("pay_extra", "extra_info", "ded_manual")


def _values(slip: dict) -> list:
    return [Json(slip[f]) if f in ("pay_extra", "extra_info", "ded_manual") else slip[f] for f in _WRITE_FIELDS]


def _insert(cursor, user: dict, payym: str, email: str, paydate: date, slip: dict):
    cursor.execute(
        f"""INSERT INTO pay_slip01t (companyid, companyname, payym, useremail, paydate, {', '.join(_WRITE_FIELDS)}, created_by)
            VALUES (%s, (SELECT companyname FROM company01t WHERE companyid = %s), %s, %s, %s, {', '.join(['%s'] * len(_WRITE_FIELDS))}, %s)""",
        (user["companyid"], user["companyid"], payym, email, paydate, *_values(slip), user.get("email")),
    )


def _upsert(cursor, user: dict, payym: str, email: str, paydate: date, slip: dict) -> bool:
    """한 명 저장 (있으면 고치고 없으면 추가). 새로 만들었으면 True."""
    sets = ", ".join(f"{f} = %s" for f in _WRITE_FIELDS)
    cursor.execute(
        f"""UPDATE pay_slip01t SET paydate = %s, {sets}, updatedat = CURRENT_TIMESTAMP, updated_by = %s
             WHERE companyid = %s AND payym = %s AND useremail = %s""",
        (paydate, *_values(slip), user.get("email"), user["companyid"], payym, email),
    )
    if cursor.rowcount:
        return False
    _insert(cursor, user, payym, email, paydate, slip)
    return True


def _company_emails(cursor, companyid: str) -> dict:
    """그 사업장 계정들: 이메일 → 사업장 계정 여부."""
    cursor.execute("SELECT email, home_companyid IS NOT NULL FROM user01t WHERE companyid = %s", (companyid,))
    return dict(cursor.fetchall())


def save(user: dict, payym: str, email: str, paydate: date, data: dict) -> dict:
    """한 명 저장 (없으면 추가). 공제는 화면이 보낸 값 그대로 (자동 계산 후 고친 값 포함)."""
    return save_bulk(user, payym, paydate, [{"useremail": email, "slip": data}]) and {"payym": _check_ym(payym), "useremail": email}


def save_bulk(user: dict, payym: str, paydate: date, rows: list) -> dict:
    """여러 명 한 번에 저장 (목록에서 바로 입력). 한 명이라도 잘못되면 모두 저장하지 않는다."""
    _require(user)
    companyid, payym = user["companyid"], _check_ym(payym)
    if not rows:
        raise ValueError("저장할 급여가 없습니다.")
    if len(rows) > 1000:
        raise ValueError("한 번에 1,000명까지 저장할 수 있습니다.")
    with _db.connect() as connection, connection.cursor() as cursor:
        defs = _item_defs(cursor, companyid)
        cleaned = []
        for row in rows:
            email = str(row.get("useremail") or "").strip()
            try:
                cleaned.append((email, _clean(row.get("slip") or {}, defs)))
            except ValueError as error:
                # 오류 문구 앞에는 이메일 대신 직원 이름 + 사원번호 (동명이인 구분, 화면 급여 목록의 사원번호 · 사원명 칸과 같음)
                cursor.execute("SELECT username, empno FROM user01t WHERE companyid = %s AND email = %s", (companyid, email))
                found = cursor.fetchone() or ("", "")
                name, empno = str(found[0] or "").strip(), str(found[1] or "").strip()
                who = (f"{name}(사원번호 {empno})" if name and empno else name or (f"사원번호 {empno}" if empno else "직원"))
                raise ValueError(f"{who}의 급여를 저장하지 못했습니다. {error}") from error
        if _is_closed(cursor, companyid, payym):
            raise ValueError(f"{_ym_text(payym)} 급여는 마감되었습니다. 마감을 취소한 뒤 수정해 주세요.")
        emails = _company_emails(cursor, companyid)
        missing = [e for e, _ in cleaned if e not in emails]
        if missing:
            raise LookupError("직원을 찾을 수 없습니다.")
        if any(emails[e] for e, _ in cleaned):
            raise ValueError("다른 사업장 소속 직원의 급여는 소속 사업장에서 등록해 주세요.")
        for email, slip in cleaned:
            _upsert(cursor, user, payym, email, paydate, slip)
    return {"payym": payym, "saved": len(cleaned)}


def delete(user: dict, payym: str, email: str) -> dict:
    _require(user)
    companyid, payym = user["companyid"], _check_ym(payym)
    with _db.connect() as connection, connection.cursor() as cursor:
        if _is_closed(cursor, companyid, payym):
            raise ValueError(f"{_ym_text(payym)} 급여는 마감되었습니다. 마감을 취소한 뒤 삭제해 주세요.")
        cursor.execute("DELETE FROM pay_slip01t WHERE companyid = %s AND payym = %s AND useremail = %s", (companyid, payym, email))
        if cursor.rowcount == 0:
            raise LookupError("삭제할 급여가 없습니다.")
    return {"deleted": 1}


def set_close(user: dict, payym: str, close: bool) -> dict:
    """마감 / 마감취소: 그달 전체. 마감할 때 추가 항목 이름을 급여에 남기고, 마감취소하면 지운다 (이미 마감된 급여를 또 마감해도 이름은 그대로)."""
    _require(user)
    companyid, payym = user["companyid"], _check_ym(payym)
    with _db.connect() as connection, connection.cursor() as cursor:
        _is_closed(cursor, companyid, payym)   # 그달 행 잠금: 저장 중인 급여가 끝난 뒤 새로 읽는다
        cursor.execute("SELECT useremail, extra_info, pay_extra FROM pay_slip01t WHERE companyid = %s AND payym = %s AND closeyn <> %s",
                       (companyid, payym, "Y" if close else "N"))
        rows = _rows(cursor)
        defs = {d["key"]: d for d in _item_defs(cursor, companyid)} if rows else {}
        for row in rows:
            kept, info = _kept(row, "limit"), {}
            for key in row["pay_extra"]:
                item = defs.get(key) or {"label": key, "limit": None}
                info[key] = {"limit": kept.get(key, item["limit"]), **({"label": item["label"]} if close else {})}
            cursor.execute("UPDATE pay_slip01t SET extra_info = %s WHERE companyid = %s AND payym = %s AND useremail = %s",
                           (Json(info), companyid, payym, row["useremail"]))
        cursor.execute(
            """UPDATE pay_slip01t SET closeyn = %s, updatedat = CURRENT_TIMESTAMP, updated_by = %s
                WHERE companyid = %s AND payym = %s""",
            ("Y" if close else "N", user.get("email"), companyid, payym),
        )
        count = cursor.rowcount
        if count == 0:
            raise ValueError(f"{_ym_text(payym)} 급여가 없습니다.")
    return {"payym": payym, "closed": close, "count": count}


def my_slips(user: dict) -> dict:
    """나의 급여: 마감된 내 급여만 (최근 달부터)."""
    _require(user, MENU_MY, "나의 급여")
    # 다른 사업장에 들어가 있어도 소속 사업장(로그인 계정의 고객사)에서 받은 내 급여 (12/06)
    companyid, email = str(user.get("home_companyid") or user["companyid"]), user.get("email")
    with _db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT {_SLIP_COLS}, {_USER_COLS}, COALESCE(s.companyname, '') AS companyname
                  FROM pay_slip01t s
                  LEFT JOIN user01t u ON u.companyid = s.companyid AND u.email = s.useremail
                 WHERE s.companyid = %s AND s.useremail = %s AND s.closeyn = 'Y'
                 ORDER BY s.payym DESC""",
            (companyid, email),
        )
        # 항목 이름 · 순서 (삭제된 항목 포함 — 지난 명세서에 금액이 있으면 그 이름으로 보인다)
        rows = _rows(cursor)   # 항목 조회 전에 받아 둔다 (같은 커서)
        defs = _item_defs(cursor, companyid)
        items = [_out(r, _limits(defs)) for r in rows]
    # 명세서에 필요 없는 칸은 빼고 내려준다
    for item in items:
        item.pop("retiredate", None)
    pay_items = [{k: d[k] for k in ("key", "label", "builtin", "limit", "use")} for d in defs]
    from services.eapproval.EApproval import _home_info   # 소속 사업장 안내 (나의 휴가와 같은 정보)
    return {"items": items, "pay_items": pay_items, "home": _home_info(user)}
