"""단가단위(PRICE_UNIT) 계산 기준 — 금액 = 기준량 × 단가.

계산 기준은 기초코드 관리 › 단가단위의 '계산 기준' 칸(property1: 중량 · 톤 · 수량 · 길이)으로 정한다 (2026-12-05).
예전에는 6곳 넘게 단가단위 '이름 글자'로 기준을 추측해, 고객사가 "개" · "EA" 같은 이름을 만들면 조용히 중량으로
계산되고 화면마다 금액이 달랐다. 이제 매입 · 매출 · 기초재고 · 재고이전 · 승인통제 · 매출이익 · 반품이 모두 여기를 쓴다.

계산 기준이 비어 있는 코드(마이그레이션 0029 이전 자료)나 코드표에 없는 값만 예전 이름 규칙(guess_basis)으로 판단한다.
"""
from decimal import ROUND_HALF_UP, Decimal

WEIGHT, TON, QTY, LENGTH = "WEIGHT", "TON", "QTY", "LENGTH"
BASIS_LABELS = {WEIGHT: "중량", TON: "톤", QTY: "수량", LENGTH: "길이"}   # 화면 · 엑셀에 보이는 값 = property1 에 저장하는 값
LABEL_BASIS = {label: basis for basis, label in BASIS_LABELS.items()}
BASIS_CHOICES_TEXT = " · ".join(BASIS_LABELS.values())


def label_basis(label) -> str | None:
    """'중량' → 'WEIGHT'. 모르는 값 · 빈 값이면 None."""
    return LABEL_BASIS.get(str(label or "").strip())


def guess_basis(*texts) -> str:
    """예전 규칙: 코드 · 이름 글자로 추측 (수량 → 길이 → 톤 → 그 외 중량). 계산 기준이 없는 자료에만 쓴다."""
    token = " ".join(str(text or "") for text in texts).strip().upper()
    words = set(token.replace("_", " ").replace("-", " ").split())
    if "수량" in token or "QTY" in token or "COUNT" in token or words & {"EA", "PCS"}:
        return QTY
    if "길이" in token or "LENGTH" in token or "METER" in token or words & {"M", "MTR"}:
        return LENGTH
    if "TON" in token or "톤" in token:
        return TON
    return WEIGHT


def load(cursor, companyid: str) -> dict[str, str]:
    """{코드 또는 코드명: 계산 기준}. 사용중지 코드도 포함 (옛 전표 계산용). 전표 상세에는 코드(매입 · 기초재고)나
    코드명(매출)이 저장되므로 둘 다로 찾을 수 있게 하고, 겹치면 코드가 이긴다."""
    cursor.execute(
        "SELECT code, code_name, property1 FROM CodeMaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT'",
        (companyid,),
    )
    by_code, by_name = {}, {}
    for row in cursor.fetchall():
        code, name, label = (row["code"], row["code_name"], row["property1"]) if isinstance(row, dict) else row
        code, name = str(code or "").strip(), str(name or "").strip()
        basis = label_basis(label) or guess_basis(code, name)
        if code:
            by_code[code] = basis
        if name:
            by_name.setdefault(name, basis)
    return {**by_name, **by_code}


def basis_of(bases: dict[str, str], unit) -> str:
    """전표 줄의 단가기준 값(코드 또는 코드명) → 계산 기준."""
    unit = str(unit or "").strip()
    return bases.get(unit) or guess_basis(unit)


def base_quantity(basis: str, weight, qty, length) -> Decimal:
    """계산 기준에 맞는 기준량 (중량 kg · 톤 = kg/1000 · 수량 · 길이). 빈 값은 0."""
    value = {TON: weight, QTY: qty, LENGTH: length}.get(basis, weight)
    amount = Decimal(str(value or 0))
    return amount / Decimal("1000") if basis == TON else amount


def supply_amount(basis: str, weight, qty, length, unitprice) -> Decimal:
    """공급가 = 기준량 × 단가 (원 미만 둘째 자리 반올림, 저장 때와 같은 규칙)."""
    return (base_quantity(basis, weight, qty, length) * Decimal(str(unitprice or 0))).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP)


_FIELD_JOSA = {"중량": ("중량이", "중량을"), "수량": ("수량이", "수량을"), "길이": ("길이가", "길이를")}


def missing_base_field(basis: str, weight, qty, length, unitprice) -> str | None:
    """단가가 있는데 계산 기준의 기준량(중량 · 수량 · 길이)이 비었거나 0이면 그 칸 이름('길이' 등), 아니면 None.
    예전에는 이런 줄이 조용히 0원으로 저장됐다 (12/05 결정: 저장을 막는다). 단가 0 은 일부러 0원이므로 막지 않는다."""
    try:
        if Decimal(str(unitprice or 0)) == 0:
            return None
    except Exception:
        return None
    field = {QTY: "수량", LENGTH: "길이"}.get(basis, "중량")
    value = {TON: weight, QTY: qty, LENGTH: length}.get(basis, weight)
    try:
        amount = Decimal(str(value)) if value not in (None, "") else Decimal("0")
    except Exception:
        amount = Decimal("0")
    return field if amount == 0 else None


def missing_base_message(row_label: str, field: str, unit_name: str = "", stock_word: str = "",
                         advice: str = "다른 단가단위를 골라 주세요.") -> str:
    """'3행' + '길이' → 화면 안내 한 문장.
    stock_word: 그 값이 입력 칸이 아니라 재고에서 오는 경우의 이름 ('재고' — 매출의 길이, '기초재고' — 단가 수정).
    advice: 그 화면에서 할 수 있는 해결 방법 (저장된 매출 줄은 단가단위를 바꿀 수 없다)."""
    subject, object_ = _FIELD_JOSA.get(field, (f"{field}이", f"{field}을"))
    unit_text = f"단가단위({unit_name})" if unit_name else "단가단위"
    if stock_word:
        return f"{row_label} {stock_word}에 {subject} 없어 {field} 기준 {unit_text}로는 금액을 계산할 수 없습니다. {advice}"
    return f"{row_label} {unit_text}가 {field} 기준이라 {object_} 입력해 주세요."


def share_basis(basis: str) -> str:
    """반품 금액 나누기 기준: 수량 · 길이 단가는 수량 비율(한 줄 길이는 같다), 중량 · 톤은 중량 비율."""
    return "QTY" if basis in (QTY, LENGTH) else "WEIGHT"


def guess_sql(text_sql: str) -> str:
    """guess_basis 와 같은 규칙의 SQL 식 (LIKE 대신 POSITION 을 써서 % 이스케이프가 필요 없다)."""
    t = f"UPPER(BTRIM(COALESCE({text_sql}, '')))"
    return f"""(CASE
        WHEN POSITION('수량' IN {t}) > 0 OR POSITION('QTY' IN {t}) > 0 OR POSITION('COUNT' IN {t}) > 0
             OR {t} ~ '(^|[ _-])(EA|PCS)([ _-]|$)' THEN '{QTY}'
        WHEN POSITION('길이' IN {t}) > 0 OR POSITION('LENGTH' IN {t}) > 0 OR POSITION('METER' IN {t}) > 0
             OR {t} ~ '(^|[ _-])(M|MTR)([ _-]|$)' THEN '{LENGTH}'
        WHEN POSITION('TON' IN {t}) > 0 OR POSITION('톤' IN {t}) > 0 THEN '{TON}'
        ELSE '{WEIGHT}' END)"""


def label_sql(property_sql: str) -> str:
    """property1('중량' …) → 'WEIGHT' … (모르는 값이면 NULL)."""
    cases = " ".join(f"WHEN '{label}' THEN '{basis}'" for label, basis in LABEL_BASIS.items())
    return f"(CASE BTRIM(COALESCE({property_sql}, '')) {cases} END)"


def basis_sql(unit_sql: str, companyid_sql: str) -> str:
    """전표 줄의 단가기준 값(코드 또는 코드명) → 계산 기준 SQL 식 (load · basis_of 와 같은 규칙).
    코드가 먼저, 없으면 코드명. 찾은 코드에 계산 기준이 없으면 그 코드 · 이름으로, 코드표에 없으면 값 글자로 이름 규칙."""
    return f"""COALESCE((SELECT COALESCE({label_sql('pc.property1')},
                                 {guess_sql("COALESCE(pc.code, '') || ' ' || COALESCE(pc.code_name, '')")})
        FROM CodeMaster01t pc
        WHERE pc.companyid = {companyid_sql} AND pc.groupcode = 'PRICE_UNIT'
          AND (BTRIM(pc.code) = BTRIM({unit_sql}) OR BTRIM(pc.code_name) = BTRIM({unit_sql}))
        ORDER BY (BTRIM(pc.code) = BTRIM({unit_sql})) DESC LIMIT 1), {guess_sql(unit_sql)})"""
