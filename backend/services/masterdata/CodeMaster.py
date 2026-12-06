import logging

from psycopg2.extras import execute_values

import db as _shared_db
from services.masterdata import CodeUsage as code_usage_module
from services.masterdata import PriceUnit as price_unit_module
from validation_messages import josa


logger = logging.getLogger(__name__)

# Each group exposes one property while other legacy property columns remain untouched.
CODE_GROUPS = [
    ("MATERIAL", "강종구분", ("비중",)),
    ("SHAPE", "형태구분", ("속성",)),
    ("PROCESS", "공정구분", ("속성",)),
    ("OTHER_COST", "기타비용코드", ("속성",)),
    ("PRICE_UNIT", "단가단위", ("계산 기준",)),
    ("QTY", "수량단위", ("속성",)),
    ("BANK", "은행코드", ("속성",)),
    ("JOB", "직위구분", ("속성",)),
    ("WAREHOUSE", "창고", ("소속사업장",)),
    ("SURFACE", "표면", ("속성",)),
]
GROUP_NAMES = {code: name for code, name, _ in CODE_GROUPS}
# 고객사 등록 때 기본으로 넣는 코드 (groupcode, code, code_name).
#  단가기준의 금액 계산 방식은 계산 기준(property1: 중량 · 톤 · 수량 · 길이 — PriceUnit)으로 정해진다 (DEFAULT_PRICE_BASIS).
#  없으면 매입 · 매출을 저장할 수 없으므로 처음부터 깔아 둔다. 수량단위는 EA 하나만 (나머지는 회사마다 직접 추가).
DEFAULT_CODES = (
    ("PRICE_UNIT", "1", "Kg"),
    ("PRICE_UNIT", "2", "Ton"),
    ("PRICE_UNIT", "3", "수량"),
    ("PRICE_UNIT", "4", "길이"),
    ("QTY", "1", "EA"),
)
# 지울 수도 이름을 바꿀 수도 없는 기본 단가기준 (code → 이름). 쓰지 않으려면 사용중지.
LOCKED_PRICE_UNITS = {code: name for groupcode, code, name in DEFAULT_CODES if groupcode == "PRICE_UNIT"}
LOCKED_PRICE_UNIT_MESSAGE = "기본 단가기준(Kg · Ton · 수량 · 길이)은 금액 계산에 쓰여 삭제하거나 이름을 바꿀 수 없습니다. 쓰지 않으려면 사용중지해 주세요."
# 수량단위 EA: 매입 · 매출 · 기초재고 · 재고가공 화면이 새 줄의 기본값으로 쓴다. 지우거나 이름을 바꾸면 새 줄마다 저장이 막힌다.
LOCKED_QTY_UNITS = {code: name for groupcode, code, name in DEFAULT_CODES if groupcode == "QTY"}
LOCKED_QTY_UNIT_MESSAGE = "기본 수량단위(EA)는 새 줄의 기본값으로 쓰여 삭제하거나 이름을 바꿀 수 없습니다. 쓰지 않으려면 사용중지해 주세요."
LOCKED_CODES = {"PRICE_UNIT": (LOCKED_PRICE_UNITS, LOCKED_PRICE_UNIT_MESSAGE), "QTY": (LOCKED_QTY_UNITS, LOCKED_QTY_UNIT_MESSAGE)}
# 단가단위 계산 기준 (property1, services/masterdata/PriceUnit.py). 기본 4개는 고정, 새 단가단위는 직접 고른다.
DEFAULT_PRICE_BASIS = {"1": "중량", "2": "톤", "3": "수량", "4": "길이"}
PRICE_BASIS_REQUIRED_MESSAGE = f"단가단위의 계산 기준을 선택해 주세요 ({price_unit_module.BASIS_CHOICES_TEXT})."
LOCKED_PRICE_BASIS_MESSAGE = "기본 단가기준(Kg · Ton · 수량 · 길이)의 계산 기준은 바꿀 수 없습니다."
GROUP_PROPERTIES = {code: properties for code, _, properties in CODE_GROUPS}
GROUP_PROPERTY_COLUMNS = {groupcode: 1 for groupcode, _, _ in CODE_GROUPS}
ACTIVE_VALUE = "Y"
INACTIVE_VALUE = "N"
def _group_property_index(groupcode: str) -> int:
    return GROUP_PROPERTY_COLUMNS[groupcode]


# Connections come from the single shared pool (backend/db.py).
_connect = _shared_db.connect


class CodeMasterDatabaseError(Exception):
    pass


class CodeMasterConflictError(Exception):
    pass


def list_groups(companyid: str) -> list[dict]:
    try:
        with _connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT cm.groupcode, cm.groupname, cm.code, cm.code_name,
                       cm.property1, cm.property2, cm.property3, cm.property4,
                       cm.sort_order, cm.use_yn, cm.description,
                       COALESCE((SELECT u.username FROM user01t u WHERE u.email = cm.created_by ORDER BY (u.companyid = cm.companyid) DESC, u.companyid LIMIT 1), cm.created_by),
                       COALESCE((SELECT u.username FROM user01t u WHERE u.email = cm.updated_by ORDER BY (u.companyid = cm.companyid) DESC, u.companyid LIMIT 1), cm.updated_by)
                FROM CodeMaster01t cm
                WHERE cm.companyid = %s AND cm.groupcode = ANY(%s)
                ORDER BY cm.groupcode, cm.sort_order, cm.code
                """,
                (companyid, list(GROUP_NAMES)),
            )
            records = cursor.fetchall()

        groups = {
            code: {
                "id": code,
                "groupcode": code,
                "name": name,
                "property_labels": list(GROUP_PROPERTIES[code]),
                "property_index": _group_property_index(code),
                "description": f"{name} 코드",
                "rows": [],
            }
            for code, name, _ in CODE_GROUPS
        }
        for (groupcode, _groupname, code, codename, property1, property2,
             property3, property4, sortorder, useyn, description, created_by, updated_by) in records:
            groups[groupcode]["rows"].append({
                "id": f"{groupcode}:{code}",
                "code": code,
                "name": codename,
                "properties": [property1 or "", property2 or "", property3 or "", property4 or ""],
                "order": sortorder,
                "use": str(useyn).strip() in (ACTIVE_VALUE, "Y"),
                "description": description or "",
                "created_by": created_by or "",
                "updated_by": updated_by or "",
            })
        return list(groups.values())
    except Exception as error:
        logger.exception("Failed to list common code groups")
        raise CodeMasterDatabaseError from error


def list_group_summaries(companyid: str) -> list[dict]:
    """Return per-company counts and the first page for instant group switching."""
    try:
        with _connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT requested.groupcode,
                       COALESCE(summary.row_count, 0)::integer AS row_count,
                       COALESCE(summary.max_order, 0) AS max_order,
                       preview.code, preview.code_name,
                       preview.property1, preview.property2, preview.property3, preview.property4,
                       preview.sort_order, preview.use_yn, preview.description
                FROM unnest(%s::varchar[]) AS requested(groupcode)
                LEFT JOIN LATERAL (
                    SELECT COUNT(*) AS row_count, MAX(sort_order) AS max_order
                    FROM CodeMaster01t
                    WHERE companyid = %s AND groupcode = requested.groupcode
                ) AS summary ON TRUE
                LEFT JOIN LATERAL (
                    SELECT code, code_name, property1, property2, property3, property4,
                           sort_order, use_yn, description
                    FROM CodeMaster01t
                    WHERE companyid = %s AND groupcode = requested.groupcode
                    ORDER BY sort_order, code
                    LIMIT 45
                ) AS preview ON TRUE
                ORDER BY requested.groupcode, preview.sort_order, preview.code
                """,
                (list(GROUP_NAMES), companyid, companyid),
            )
            previews = {}
            for (groupcode, row_count, max_order, code, code_name, property1, property2,
                 property3, property4, sort_order, use_yn, description) in cursor.fetchall():
                group = previews.setdefault(groupcode, {
                    "row_count": row_count,
                    "max_order": max_order,
                    "items": [],
                })
                group["items"].append({
                    "id": f"{groupcode}:{code}",
                    "code": code,
                    "name": code_name,
                    "properties": [property1 or "", property2 or "", property3 or "", property4 or ""],
                    "order": sort_order,
                    "use": str(use_yn).strip() == ACTIVE_VALUE,
                    "description": description or "",
                    "isNew": False,
                    "isDirty": False,
                })

        return [
            {
                "id": groupcode,
                "groupcode": groupcode,
                "name": name,
                "property_labels": list(GROUP_PROPERTIES[groupcode]),
                "property_index": _group_property_index(groupcode),
                "row_count": previews.get(groupcode, {}).get("row_count", 0),
                "max_order": previews.get(groupcode, {}).get("max_order", 0),
                "initial_items": previews.get(groupcode, {}).get("items", []),
            }
            for groupcode, name, _ in CODE_GROUPS
        ]
    except Exception as error:
        logger.exception("Failed to list common code group summaries")
        raise CodeMasterDatabaseError from error


def list_group_items(
    companyid: str,
    groupcode: str,
    page: int,
    page_size: int,
    query: str = "",
    include_total: bool = True,
    active_only: bool = False,
) -> dict:
    """Return one company-scoped page of code rows and the matching total."""
    if groupcode not in GROUP_NAMES:
        return {"items": [], "total": 0}
    try:
        search = query.strip()
        where = "companyid = %s AND groupcode = %s"
        params: list = [companyid, groupcode]
        if active_only:
            # 사용 중인 코드만 (use_yn 은 CHAR 라 공백이 붙어 있어 BTRIM · UPPER 로 비교)
            where += " AND UPPER(BTRIM(use_yn)) = 'Y'"
        if search:
            where += " AND (code ILIKE %s OR code_name ILIKE %s)"
            pattern = f"%{search}%"
            params.extend((pattern, pattern))

        with _connect() as connection, connection.cursor() as cursor:
            total = None
            if include_total:
                cursor.execute(f"SELECT COUNT(*) FROM CodeMaster01t WHERE {where}", params)
                total = cursor.fetchone()[0]
            cursor.execute(
                f"""
                SELECT code, code_name, property1, property2, property3, property4,
                       sort_order, use_yn, description
                FROM CodeMaster01t
                WHERE {where}
                ORDER BY sort_order, code
                LIMIT %s OFFSET %s
                """,
                (*params, page_size, (page - 1) * page_size),
            )
            records = cursor.fetchall()

        items = [{
            "id": f"{groupcode}:{code}",
            "code": code,
            "name": code_name,
            "properties": [property1 or "", property2 or "", property3 or "", property4 or ""],
            "order": sort_order,
            "use": str(use_yn or "").strip().upper() == ACTIVE_VALUE,   # SQL 의 UPPER(BTRIM(use_yn))='Y' 와 같은 규칙
            "description": description or "",
            "isNew": False,
            "isDirty": False,
        } for (code, code_name, property1, property2, property3, property4,
               sort_order, use_yn, description) in records]
        return {"items": items, "total": total}
    except Exception as error:
        logger.exception("Failed to list common codes page")
        raise CodeMasterDatabaseError from error


def _insert_codes(cursor, rows: list[tuple], conflict_message) -> None:
    """rows = (companyid, companyname, groupcode, groupname, code, code_name, property1..4, sort_order, use_yn,
    description, created_by). 한 번에 INSERT 하고, 이미 있어서 들어가지 않은 첫 줄을 예전과 같은 충돌 오류로 알린다."""
    if not rows:
        return
    inserted = execute_values(
        cursor,
        """
        INSERT INTO CodeMaster01t (
            companyid, companyname, groupcode, groupname, code, code_name,
            property1, property2, property3, property4,
            sort_order, use_yn, description, created_at, created_by
        ) VALUES %s
        ON CONFLICT (companyid, groupcode, code) DO NOTHING
        RETURNING groupcode, code
        """,
        rows,
        template="(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP, %s)",
        page_size=500,
        fetch=True,
    )
    done = {(groupcode, code) for groupcode, code in inserted}
    for row in rows:
        if (row[2], row[4]) not in done:
            raise CodeMasterConflictError(conflict_message(row))


def insert_default_codes(cursor, companyid: str, companyname: str, actor: str | None = None) -> None:
    """고객사 등록 때 기본 코드(DEFAULT_CODES)를 넣는다. 이미 있는 코드는 그대로 둔다."""
    execute_values(
        cursor,
        """INSERT INTO CodeMaster01t (companyid, companyname, groupcode, groupname, code, code_name, property1,
                                      sort_order, use_yn, created_at, created_by)
           VALUES %s
           ON CONFLICT (companyid, groupcode, code) DO NOTHING""",
        [(companyid, companyname, groupcode, GROUP_NAMES[groupcode], code, name,
          DEFAULT_PRICE_BASIS.get(code) if groupcode == "PRICE_UNIT" else None, int(code), ACTIVE_VALUE, actor or None)
         for groupcode, code, name in DEFAULT_CODES],
        template="(%s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP, %s)",
    )


def is_only_default_codes(cursor, companyid: str) -> bool:
    """이 회사의 코드가 기본 코드(이름까지 그대로)뿐인지 — 고객사 삭제 때 업무 자료로 치지 않기 위해."""
    cursor.execute("SELECT groupcode, code, code_name FROM CodeMaster01t WHERE companyid = %s", (companyid,))
    defaults = set(DEFAULT_CODES)
    return all((groupcode, code, code_name) in defaults for groupcode, code, code_name in cursor.fetchall())


def _check_price_basis(cursor, companyid: str, items: list[dict]) -> list[dict]:
    """단가단위 저장 전 계산 기준(property) 확인 · 정리한 items 를 돌려준다.
    기본 4개(1~4)는 정해진 값으로 고정, 새 코드는 필수, 수정 때 비워 보내면 지금 값을 그대로 두고,
    전표에 쓰인 코드는 기준을 바꿀 수 없다 (옛 전표를 고칠 때 금액이 다른 기준으로 다시 계산되므로)."""
    cursor.execute(
        "SELECT code, code_name, property1 FROM CodeMaster01t WHERE companyid = %s AND groupcode = 'PRICE_UNIT' AND code = ANY(%s)",
        (companyid, [item["code"] for item in items]),
    )
    current = {}
    for code, name, label in cursor.fetchall():
        label = str(label or "").strip()
        if price_unit_module.label_basis(label) is None:   # 계산 기준이 없던 옛 코드: 지금까지 계산되던 기준
            label = price_unit_module.BASIS_LABELS[price_unit_module.guess_basis(code, name)]
        current[str(code)] = label
    result, changes = [], {}
    for item in items:
        code = item["code"]
        value = str(item.get("property") or "").strip()
        if code in DEFAULT_PRICE_BASIS:
            if value and value != DEFAULT_PRICE_BASIS[code]:
                raise CodeMasterConflictError(LOCKED_PRICE_BASIS_MESSAGE)
            value = DEFAULT_PRICE_BASIS[code]
        else:
            if not value and code in current and not item.get("is_new"):
                value = current[code]
            if price_unit_module.label_basis(value) is None:
                raise CodeMasterConflictError(f"코드 {code}: {PRICE_BASIS_REQUIRED_MESSAGE}")
            if code in current and not item.get("is_new") and value != current[code]:
                changes[code] = (current[code], value)
        result.append({**item, "property": value})
    error = code_usage_module.price_basis_change_error(cursor, companyid, changes)
    if error:
        raise CodeMasterConflictError(error)
    return result


def _price_unit_name_conflicts(cursor, companyid: str) -> dict:
    """단가단위 전체(사용중지 포함)에서 이름이 겹치거나 이름이 다른 코드와 같은 경우 → {(코드, 코드): 안내 문구}.
    대소문자 · 앞뒤 공백은 구분하지 않는다 (Kg / kg / ' Kg ' 은 같은 이름)."""
    cursor.execute(
        """SELECT BTRIM(code), BTRIM(COALESCE(code_name, '')) FROM CodeMaster01t
           WHERE companyid = %s AND groupcode = 'PRICE_UNIT' ORDER BY code""",
        (companyid,),
    )
    rows = cursor.fetchall()
    seen_names: dict[str, str] = {}
    codes = {code.upper(): code for code, _name in rows}
    conflicts: dict = {}
    for code, name in rows:
        key = name.upper()
        if not key:
            continue
        if key in seen_names:
            conflicts.setdefault(("NAME", seen_names[key], code),
                                 f"단가단위 '{name}' 이름이 겹칩니다 (코드 {seen_names[key]} · {code}). 다른 이름을 써 주세요.")
        else:
            seen_names[key] = code
        other = codes.get(key)
        if other is not None and other != code:
            conflicts.setdefault(("CODE", other, code),
                                 f"단가단위 '{name}' 이름이 다른 단가단위의 코드({other})와 같습니다. 다른 이름을 써 주세요.")
    return conflicts


def _ensure_price_unit_names_unique(cursor, companyid: str, before: dict | None = None) -> None:
    """저장 뒤 단가단위 이름이 겹치면 막는다 (12/05 결정).
    매출상세는 단가단위를 이름으로 저장해, 같은 이름이 둘이면 어느 계산 기준인지 알 수 없어 금액이 틀어졌다.
    before = 저장 전에 이미 있던 겹침 → 그것 때문에 그룹 저장(순서 변경 · 추가 · 사용중지)이 영영 막히지 않게
    이번 저장으로 새로 생긴 겹침만 막는다 (12/05 검토 ②)."""
    for key, message in _price_unit_name_conflicts(cursor, companyid).items():
        if key not in (before or {}):
            raise CodeMasterConflictError(message)


def save_group(companyid: str, companyname: str, groupcode: str, items: list[dict], actor: str | None = None) -> bool:
    groupname = GROUP_NAMES.get(groupcode)
    if groupname is None:
        return False
    try:
        with _connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"{companyid}:{groupcode}",),
            )
            cursor.execute(
                "SELECT code FROM CodeMaster01t WHERE companyid = %s AND groupcode = %s AND code = ANY(%s) FOR UPDATE",
                (companyid, groupcode, [item["code"] for item in items]),
            )
            existing_codes = {row[0] for row in cursor.fetchall()}
            if groupcode == "PRICE_UNIT":
                items = _check_price_basis(cursor, companyid, items)
            property_column = f"property{_group_property_index(groupcode)}"
            # 검증은 예전처럼 한 줄씩, 쓰기는 모아서 한 번에 (INSERT 전부 → UPDATE 전부: 같은 코드는 INSERT 가 먼저)
            insert_rows: list[tuple] = []
            update_rows: dict[str, tuple] = {}   # 같은 코드를 여러 번 수정하면 마지막 값 (예전 순차 UPDATE 결과와 같음)
            for item in items:
                code = item["code"]
                if item.get("is_new"):
                    if code in existing_codes:
                        raise CodeMasterConflictError(f"코드 {josa(code, '은는')} 이미 등록되어 있습니다. 다시 조회해 주세요.")
                    properties = [None, None, None, None]
                    properties[_group_property_index(groupcode) - 1] = item.get("property") or None
                    insert_rows.append(
                        (companyid, companyname, groupcode, groupname, code, item["codename"],
                         *properties, item["sortorder"], ACTIVE_VALUE if item.get("use", True) else INACTIVE_VALUE,
                         item.get("description") or None, actor or None),
                    )
                    existing_codes.add(code)
                    continue

                if code not in existing_codes:
                    raise CodeMasterConflictError(f"코드 {josa(code, '이가')} 변경되었거나 삭제되었습니다. 다시 조회해 주세요.")
                update_rows.pop(code, None)
                update_rows[code] = (
                    code, item["codename"], item.get("property") or None, item["sortorder"],
                    ACTIVE_VALUE if item.get("use", True) else INACTIVE_VALUE, item.get("description") or None,
                )

            # 단위 · 은행: 전표에 쓰인 코드는 이름을 바꾸지 않는다 (CodeUsage.common_code_rename_error)
            if update_rows:
                cursor.execute(
                    "SELECT code, code_name FROM CodeMaster01t WHERE companyid = %s AND groupcode = %s AND code = ANY(%s)",
                    (companyid, groupcode, list(update_rows)),
                )
                current_names = {row[0]: (row[1] or "").strip() for row in cursor.fetchall()}
                renames = {code: (row[1] or "").strip() for code, row in update_rows.items()
                           if (row[1] or "").strip() != current_names.get(code, "")}
                locked, locked_message = LOCKED_CODES.get(groupcode, ({}, ""))
                if any(code in locked for code in renames):
                    raise CodeMasterConflictError(locked_message)
                rename_error = code_usage_module.common_code_rename_error(cursor, companyid, groupcode, renames)
                if rename_error:
                    raise CodeMasterConflictError(rename_error)
            names_before = _price_unit_name_conflicts(cursor, companyid) if groupcode == "PRICE_UNIT" else {}
            _insert_codes(cursor, insert_rows,
                          lambda row: f"코드 {josa(row[4], '은는')} 이미 등록되어 있습니다. 다시 조회해 주세요.")
            if update_rows:
                rows = list(update_rows.values())
                cursor.execute(
                    f"""
                    UPDATE CodeMaster01t AS t
                    SET code_name = v.code_name, {property_column} = v.property,
                        sort_order = v.sort_order, use_yn = v.use_yn, description = v.description,
                        updated_at = CURRENT_TIMESTAMP, updated_by = %s
                    FROM unnest(%s::varchar[], %s::varchar[], %s::varchar[], %s::integer[], %s::varchar[], %s::varchar[])
                         AS v(code, code_name, property, sort_order, use_yn, description)
                    WHERE t.companyid = %s AND t.groupcode = %s AND t.code = v.code
                    """,
                    (actor or None, *([row[i] for row in rows] for i in range(6)), companyid, groupcode),
                )
            if groupcode == "PRICE_UNIT":
                _ensure_price_unit_names_unique(cursor, companyid, names_before)
        return True
    except CodeMasterConflictError:
        raise
    except Exception as error:
        logger.exception("Failed to save common code group")
        raise CodeMasterDatabaseError from error


def save_bulk_items(companyid: str, companyname: str, items: list[dict], actor: str | None = None) -> int:
    """Insert a complete bulk upload atomically across all code groups."""
    if not items:
        return 0

    groupcodes = sorted({item["groupcode"] for item in items})
    if any(groupcode not in GROUP_NAMES for groupcode in groupcodes):
        raise CodeMasterConflictError("없는 코드 그룹이 들어 있습니다. 화면을 새로고침한 뒤 다시 시도해 주세요.")
    seen: set[tuple[str, str]] = set()
    for item in items:
        if not item["code"]:
            continue
        key = (item["groupcode"], item["code"])
        if key in seen:
            raise CodeMasterConflictError(f"업로드 파일에 중복 코드가 있습니다: {key[0]} / {key[1]}")
        seen.add(key)
    # 단가단위는 계산 기준(중량 · 톤 · 수량 · 길이)이 있어야 한다 (save_group 의 _check_price_basis 와 같은 기준)
    for item in items:
        if item["groupcode"] != "PRICE_UNIT":
            continue
        value = str(item.get("property") or "").strip()
        fixed = DEFAULT_PRICE_BASIS.get(item["code"] or "")
        if fixed and value and value != fixed:
            raise CodeMasterConflictError(LOCKED_PRICE_BASIS_MESSAGE)
        if not fixed and price_unit_module.label_basis(value) is None:
            raise CodeMasterConflictError(f"단가단위 {item['codename'] or item['code']}: {PRICE_BASIS_REQUIRED_MESSAGE}")
        item["property"] = fixed or value

    try:
        with _connect() as connection, connection.cursor() as cursor:
            for groupcode in groupcodes:
                cursor.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (f"{companyid}:{groupcode}",),
                )

            # 같은 그룹에 같은 코드명: 파일 안 · 이미 등록된 것과 겹치면 막는다 (코드를 비운 파일을 다시 올려 두 번 등록되는 것 방지)
            name_key = lambda value: " ".join(str(value or "").split()).lower()   # noqa: E731
            names_in_file: set[tuple[str, str]] = set()
            for item in items:
                key = (item["groupcode"], name_key(item["codename"]))
                if key in names_in_file:
                    raise CodeMasterConflictError(f"코드명 '{item['codename']}'{josa(item['codename'], '이가')[len(item['codename']):]} 파일 안에서 겹칩니다. 한 줄만 남기고 다시 올려 주세요.")
                names_in_file.add(key)
            for groupcode in groupcodes:
                cursor.execute(
                    "SELECT code, code_name FROM CodeMaster01t WHERE companyid = %s AND groupcode = %s",
                    (companyid, groupcode),
                )
                existing_names = {name_key(name): code for code, name in cursor.fetchall()}
                taken = [f"{item['codename']} ({existing_names[name_key(item['codename'])]})" for item in items
                         if item["groupcode"] == groupcode and name_key(item["codename"]) in existing_names]
                if taken:
                    raise CodeMasterConflictError(f"이미 등록된 코드명과 겹칩니다: {', '.join(taken[:10])}{' 외' if len(taken) > 10 else ''}. 해당 행을 지우고 다시 올려 주세요.")

            requested_by_group = {
                groupcode: {item["code"] for item in items if item["groupcode"] == groupcode and item["code"]}
                for groupcode in groupcodes
            }
            existing_by_group: dict[str, set[str]] = {}
            for groupcode in groupcodes:
                requested_codes = requested_by_group[groupcode]
                if requested_codes:
                    cursor.execute(
                        "SELECT code FROM CodeMaster01t WHERE companyid = %s AND groupcode = %s AND code = ANY(%s) FOR UPDATE",
                        (companyid, groupcode, list(requested_codes)),
                    )
                else:
                    existing_by_group[groupcode] = set()
                    continue
                existing_by_group[groupcode] = {row[0] for row in cursor.fetchall()}

            reserved_by_group = {groupcode: set(requested_by_group[groupcode]) for groupcode in groupcodes}
            for groupcode, code in seen:
                reserved_by_group[groupcode].add(code)

            prepared_items = []
            code_sequence_by_group: dict[str, tuple[int, int]] = {}
            for item in items:
                prepared = dict(item)
                groupcode = item["groupcode"]
                code = item["code"]
                if not code:
                    if groupcode not in code_sequence_by_group:
                        cursor.execute(
                            "SELECT COALESCE(MAX(code::numeric), 0), COALESCE(MAX(LENGTH(code)), 3) "
                            "FROM CodeMaster01t WHERE companyid = %s AND groupcode = %s AND code ~ '^[0-9]+$'",
                            (companyid, groupcode),
                        )
                        maximum, width = cursor.fetchone()
                        code_sequence_by_group[groupcode] = (int(maximum) + 1, max(3, width))
                    next_number, width = code_sequence_by_group[groupcode]
                    code = str(next_number).zfill(width)
                    while code in reserved_by_group[groupcode]:
                        next_number += 1
                        code = str(next_number).zfill(width)
                    code_sequence_by_group[groupcode] = (next_number + 1, width)
                    prepared["code"] = code
                    reserved_by_group[groupcode].add(code)
                prepared_items.append(prepared)

            for groupcode, code in seen:
                if code in existing_by_group[groupcode]:
                    raise CodeMasterConflictError(f"이미 등록된 코드입니다: {groupcode} / {code}")

            insert_rows = []
            for item in prepared_items:
                groupcode = item["groupcode"]
                properties = [None, None, None, None]
                properties[_group_property_index(groupcode) - 1] = item.get("property") or None
                insert_rows.append((
                    companyid, companyname, groupcode, GROUP_NAMES[groupcode], item["code"], item["codename"],
                    *properties, item["sortorder"], ACTIVE_VALUE if item.get("use", True) else INACTIVE_VALUE,
                    item.get("description") or None, actor or None,
                ))
            names_before = _price_unit_name_conflicts(cursor, companyid) if "PRICE_UNIT" in groupcodes else {}
            _insert_codes(cursor, insert_rows, lambda row: f"이미 등록된 코드입니다: {row[2]} / {row[4]}")
            if "PRICE_UNIT" in groupcodes:
                _ensure_price_unit_names_unique(cursor, companyid, names_before)
        return len(items)
    except CodeMasterConflictError:
        raise
    except Exception as error:
        logger.exception("Failed to bulk insert common codes")
        raise CodeMasterDatabaseError from error


def delete_codes(companyid: str, groupcode: str, codes: list[str]) -> int:
    if groupcode not in GROUP_NAMES or not codes:
        return 0
    try:
        with _connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"{companyid}:{groupcode}",),
            )
            locked, locked_message = LOCKED_CODES.get(groupcode, ({}, ""))
            if any(code in locked for code in codes):
                raise CodeMasterConflictError(locked_message)
            # Codes still used by stock / documents cannot be deleted (switch them to 사용중지 instead).
            usage_error = code_usage_module.common_code_usage_error(cursor, companyid, groupcode, codes)
            if usage_error:
                raise CodeMasterConflictError(usage_error)
            cursor.execute(
                "DELETE FROM CodeMaster01t WHERE companyid = %s AND groupcode = %s AND code = ANY(%s)",
                (companyid, groupcode, codes),
            )
            return cursor.rowcount
    except CodeMasterConflictError:
        raise
    except Exception as error:
        logger.exception("Failed to delete common codes")
        raise CodeMasterDatabaseError from error


def delete_code(companyid: str, groupcode: str, code: str) -> bool:
    return delete_codes(companyid, groupcode, [code]) > 0
