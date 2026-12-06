import re
import db as _shared_db
from psycopg2.extras import execute_values
from config import DB_CONFIG
#from tkinter import Tk, filedialog 
from decimal import Decimal, InvalidOperation
from pydantic import model_validator, BaseModel, Field, field_validator
# 사업자번호 · 법인번호 검증 · 형식은 사업장관리와 같은 규칙
from services.masterdata.Workplace import _format as _format_number, valid_businessno, valid_corporationno
from typing import List

# PostgreSQL 접속 문자열
conn_str = (
    f"host={DB_CONFIG['host']} "
    f"port={DB_CONFIG['port']} "
    f"dbname={DB_CONFIG['database']} "
    f"user={DB_CONFIG['user']} "
    f"password={DB_CONFIG['password']}"
)

import logging
from validation_messages import josa

_logger = logging.getLogger(__name__)


def _ensure_opening_editable(cursor, companyid: str) -> None:
    """기초 미수 · 미지급금은 모든 기간의 잔액에 들어가므로, 월마감이 하나라도 있으면 바꿀 수 없다 (마감된 달 잔액이 바뀜)."""
    from services.closing import MonthClose as month_close_module

    through = month_close_module.closed_through(cursor, companyid)
    if through:
        raise ValueError(
            f"{through:%Y}년 {through.month}월까지 월마감되어 기초 미수금 · 미지급금을 바꿀 수 없습니다. "
            "차액은 수금/지급 전표로 처리하거나 월마감을 취소한 뒤 바꿔 주세요."
        )


def _safe_message(error: Exception) -> str:
    """사용자에게 보여 줄 오류 문구. 업무 오류(ValueError 등)는 그대로, DB · 내부 오류는 원문(SQL · 제약조건명)을 숨긴다."""
    if isinstance(error, (ValueError, LookupError, PermissionError)):
        return str(error)
    if getattr(error, "pgcode", None) == "23505":
        return "이미 등록된 값이 있어 저장하지 못했습니다. 거래처 코드 · 사업자번호 중복을 확인해 주세요."
    _logger.exception("customer service error")
    return "거래처 정보를 처리하지 못했습니다. 잠시 후 다시 시도해 주세요."


class CustomModifyRequest(BaseModel):
    companyid: str
    companyname: str
    customercode: str
    customername: str
    businessno: str = ""
    corporationno: str = ""
    ownertype: str = "CORP"   # 사업자 유형: CORP 법인 / INDIV 개인 (개인이면 법인번호를 비운다)
    ceoname: str = ""
    tradetype: str = ""
    businesstype: str = ""
    industry: str = ""
    manager: str = Field(default="", max_length=20)   # 담당자: 직접 입력 (거래처 담당자 이름)
    zipcode: str = ""
    address: str = ""
    address2: str = ""
    phone: str = ""
    fax: str = ""
    email: str = ""
    bankcode: str = ""
    accountno: str = ""
    useryn: str = "Y"
    remark: str = ""
    # 기초 미수금 / 기초 미지급금: 원장 시작일 이전부터 남아 있던 잔액 (MASTER/SUBMASTER만 변경 가능)
    openingreceivable: Decimal = Field(default=Decimal("0"), ge=0, max_digits=15, decimal_places=2)
    openingpayable: Decimal = Field(default=Decimal("0"), ge=0, max_digits=15, decimal_places=2)
    # 여신한도: 부가세 포함 금액, 비움(None)/0 = 한도 없음 (MASTER/SUBMASTER만 변경 가능, 결재설정 › 결재 · 통제 › 승인 통제 › 여신 통제에서 사용)
    creditlimit: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=0)

    @field_validator("ownertype", mode="before")
    @classmethod
    def _normalize_ownertype(cls, value):
        # 화면은 CORP/INDIV, 엑셀은 법인/개인으로도 들어온다. 비어 있으면 법인.
        text = str(value or "").strip().upper()
        mapped = {"": "CORP", "CORP": "CORP", "법인": "CORP", "법인사업자": "CORP",
                  "INDIV": "INDIV", "개인": "INDIV", "개인사업자": "INDIV"}.get(text)
        if mapped is None:
            raise ValueError("사업자 유형은 법인 또는 개인으로 입력해 주세요.")
        return mapped

    @model_validator(mode="after")
    def _individual_has_no_corporationno(self):
        # 데이터 정합성: 개인사업자는 법인번호가 없다
        if self.ownertype == "INDIV":
            self.corporationno = ""
        self.manager = (self.manager or "").strip()
        # 사업자번호 · 법인번호: 사업장관리 · 고객사등록과 같은 규칙 (검증번호 확인 + 000-00-00000 / 000000-0000000 형식)
        businessno = (self.businessno or "").strip()
        if businessno:
            if not valid_businessno(businessno):
                raise ValueError(f"사업자번호가 올바르지 않습니다 ({businessno}). 번호를 다시 확인해 주세요.")
            self.businessno = _format_number(businessno, (3, 5))
        corporationno = (self.corporationno or "").strip()
        if corporationno:
            if not valid_corporationno(corporationno):
                raise ValueError(f"법인번호가 올바르지 않습니다 ({corporationno}). 번호를 다시 확인해 주세요.")
            self.corporationno = _format_number(corporationno, (6,))
        return self

    @field_validator("creditlimit", mode="before")
    @classmethod
    def _normalize_credit_limit(cls, value):
        # 화면 · 엑셀: 빈칸 / 0 = 한도 없음, "50,000,000" 처럼 쉼표가 있어도 받는다
        if value is None:
            return None
        text = str(value).replace(",", "").strip()
        if not text:
            return None
        try:
            amount = Decimal(text)
        except InvalidOperation:
            raise ValueError("여신한도는 숫자로 입력해 주세요.")
        if amount < 0:
            raise ValueError("여신한도는 0 이상이어야 합니다.")
        return None if amount == 0 else amount.quantize(Decimal("1"))

    @field_validator("openingreceivable", "openingpayable", mode="before")
    @classmethod
    def _normalize_opening_amount(cls, value):
        # Excel uploads may send "", None or "1,234,000"; treat blanks as 0 and drop thousand separators.
        if value is None:
            return Decimal("0")
        if isinstance(value, str):
            text = value.replace(",", "").strip()
            if not text:
                return Decimal("0")
            try:
                return Decimal(text)
            except InvalidOperation:
                raise ValueError("기초 잔액은 숫자로 입력해 주세요.")
        return value


def _db_useyn(value: str) -> str:
    return "N" if (value or "").strip().upper() in {"N", "미사용", "사용중지"} else "Y"


def _filter_useyn(value: str) -> str:
    normalized = (value or "").strip()
    if normalized in {"사용중", "Y"}:
        return "Y"
    if normalized in {"사용중지", "미사용", "N"}:
        return "N"
    return normalized


def _useyn_condition(column: str, status: str, params: list) -> str:
    """사용여부 필터: 다른 화면과 같이 UPPER(BTRIM(COALESCE(useyn,'N'))) = 'Y' 를 사용중으로 본다."""
    value = _filter_useyn(status)
    expression = f"UPPER(BTRIM(COALESCE({column}, 'N')))"
    if value == "Y":
        return f"{expression} = 'Y'"
    if value == "N":
        return f"{expression} <> 'Y'"
    params.append(value)
    return f"{column} = %s"


def _next_customer_code(cursor, companyid: str) -> str:
    # Serialize code allocation per company so simultaneous registrations cannot get the same preview/save code.
    cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (companyid,))
    # 승인 대기 중인 등록 요청(승인 통제)이 쓰고 있는 코드도 건너뛴다 — 안 그러면 다음 코드를 받아 저장할 때
    # '승인 대기 중인 등록 요청에 이미 있습니다'로 막힌다 (Approval._ensure_customer_codes_free 와 같은 요청을 본다)
    cursor.execute(
        """
        SELECT COALESCE(MAX(substring(code FROM 6)::bigint), 0) FROM (
            SELECT customercode AS code FROM customer01t
             WHERE companyid = %s AND customercode ~* '^Cust-[0-9]+$'
            UNION ALL
            SELECT BTRIM(x->>'customercode') FROM approval_request01t q
             CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN q.op = 'bulk_create' THEN COALESCE(q.payload#>'{data,items}', '[]'::jsonb)
                                                         ELSE jsonb_build_array(q.payload#>'{data,item}') END) x
             WHERE q.companyid = %s AND q.target = 'CUSTOMER' AND q.op IN ('create', 'bulk_create')
               AND q.status IN ('PENDING', 'PROCESSING') AND BTRIM(x->>'customercode') ~* '^Cust-[0-9]+$'
        ) codes
        """,
        (companyid, companyid),
    )
    return f"Cust-{cursor.fetchone()[0] + 1:05d}"


def CustomerNextCode(companyid: str):
    conn = None
    try:
        conn = _shared_db.open_connection()
        with conn.cursor() as cursor:
            code = _next_customer_code(cursor, companyid)
        conn.commit()
        return {"success": True, "customercode": code}
    except Exception as e:
        if conn:
            conn.rollback()
        return {"success": False, "message": _safe_message(e)}
    finally:
        if conn:
            conn.close()


def BankList(companyid: str):
    conn = None
    try:
        conn = _shared_db.open_connection()
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT code, code_name
                FROM CodeMaster01t
                WHERE companyid = %s
                  AND groupcode = 'BANK'
                  AND BTRIM(use_yn) IN ('Y', '사용중')
                  AND NULLIF(BTRIM(code_name), '') IS NOT NULL
                ORDER BY code_name, code
                """,
                (companyid,),
            )
            return {"success": True, "data": [
                {"bankcode": row[0], "bankname": row[1]} for row in cursor.fetchall()
            ]}
    except Exception as error:
        return {"success": False, "error": _safe_message(error)}
    finally:
        if conn:
            conn.close()


def CustomerManagerList(companyid: str):
    """Return active employee names available as customer managers."""
    conn = None
    try:
        conn = _shared_db.open_connection()
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT DISTINCT username
                FROM user01t
                WHERE companyid = %s
                  AND UPPER(BTRIM(COALESCE(useyn, 'N'))) = 'Y'
                  AND NULLIF(BTRIM(username), '') IS NOT NULL
                ORDER BY username
                """,
                (companyid,),
            )
            return {"success": True, "data": [row[0] for row in cursor.fetchall()]}
    except Exception as error:
        return {"success": False, "error": _safe_message(error)}
    finally:
        if conn:
            conn.close()


def _validate_customer_references(cursor, item: CustomModifyRequest, original_bankcode: str | None = None):
    """original_bankcode: 수정 전 저장된 은행코드 — 바꾸지 않았으면 그 은행이 사용중지됐어도 허용한다."""
    item.manager = (item.manager or "").strip()
    item.bankcode = (item.bankcode or "").strip()

    # 담당자는 거래처 쪽 담당자 이름을 직접 적는 칸이라 회사 계정과 대조하지 않는다.

    if item.bankcode and item.bankcode != (original_bankcode or "").strip():
        cursor.execute(
            """
            SELECT 1 FROM CodeMaster01t
            WHERE companyid = %s AND groupcode = 'BANK' AND code = %s
              AND BTRIM(use_yn) IN ('Y', '사용중')
            LIMIT 1
            """,
            (item.companyid, item.bankcode),
        )
        if not cursor.fetchone():
            return {"success": False, "message": "은행코드 " + josa(f"'{item.bankcode}'", "은는") + " 사용할 수 없습니다. 기본정보관리에서 은행을 확인해 주세요."}

    return {"success": True}


def _validate_customer_batch_references(cursor, items: List[CustomModifyRequest], companyid: str):
    bank_values = set()
    manager_values = set()
    for item in items:
        item.manager = (item.manager or "").strip()
        item.bankcode = (item.bankcode or "").strip()
        if item.manager:
            manager_values.add(item.manager)
        if item.bankcode:
            bank_values.add(item.bankcode)

    if bank_values:
        cursor.execute(
            """
            SELECT DISTINCT code FROM CodeMaster01t
            WHERE companyid = %s AND groupcode = 'BANK'
              AND BTRIM(use_yn) IN ('Y', '사용중') AND code = ANY(%s)
            """,
            (companyid, list(bank_values)),
        )
        missing_banks = bank_values - {row[0] for row in cursor.fetchall()}
        if missing_banks:
            return {"success": False, "message": "은행을 선택해 주세요."}

    return {"success": True}


# 거래처 등록
def CustomerCreate(item: CustomModifyRequest, actor: str | None = None):

    conn = None
    try:
        # DB 연결
        conn = _shared_db.open_connection()
        cursor = conn.cursor()
        reference_check = _validate_customer_references(cursor, item)
        if not reference_check["success"]:
            return reference_check
        customercode = (item.customercode or "").strip()
        if customercode:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (item.companyid,))
            cursor.execute(
                "SELECT 1 FROM customer01t WHERE companyid = %s AND LOWER(customercode) = LOWER(%s) LIMIT 1",
                (item.companyid, customercode),
            )
            if cursor.fetchone():
                return {"success": False, "message": f"이미 등록된 거래처코드입니다: {customercode}"}
        else:
            customercode = _next_customer_code(cursor, item.companyid)

        if item.openingreceivable or item.openingpayable:
            _ensure_opening_editable(cursor, item.companyid)
        # 사용자정보 등록
        query = """
            INSERT INTO customer01t (
                companyid, companyname, customercode, customername, businessno,
                corporationno, ceoname, tradetype, businesstype, industry, manager,
                zipcode, address, address2, phone, fax, email, bankcode, accountno, useyn, remark, createdby,
                openingreceivable, openingpayable, ownertype, creditlimit
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """
        cursor.execute(query, (
            item.companyid, item.companyname, customercode, item.customername,
            item.businessno, item.corporationno, item.ceoname, item.tradetype,
            item.businesstype, item.industry, item.manager, item.zipcode, item.address, item.address2 or None, item.phone,
            item.fax, item.email, item.bankcode or None, item.accountno, _db_useyn(item.useryn), item.remark,
            actor or None, item.openingreceivable, item.openingpayable, item.ownertype, item.creditlimit,
        ))

        conn.commit()
        
        if cursor.rowcount > 0:
            return {"success": True, "customercode": customercode, "message": f"거래처를 등록했습니다 ({customercode})."}
        else:
            return {"success": False, "message": "거래처 정보를 저장하지 못했습니다. 다시 시도해 주세요."} 

    except Exception as e: # 이 except 블록이 누락되었는지 확인하세요!
        return {"success": False, "message": _safe_message(e)}

    finally:
        if conn:
            conn.close() 


def _name_key(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()


_NAME_SQL = r"LOWER(BTRIM(REGEXP_REPLACE({}, '\s+', ' ', 'g')))"


def bulk_name_conflict(cursor, companyid: str, items, include_pending: bool = False) -> str | None:
    """엑셀 일괄등록: 같은 거래처명이 파일 안 · 이미 등록된 거래처 · (선택) 승인 대기 중인 등록 요청에 있으면 알릴 문장.
    같은 파일을 다시 올려 같은 거래처가 두 번 등록되는 것을 막는다. 없으면 None."""
    keys, seen, repeated = [], set(), []
    for item in items:
        key = _name_key(item.customername)
        if key in seen and item.customername not in repeated:
            repeated.append(item.customername)
        seen.add(key)
        keys.append(key)
    if repeated:
        return f"파일 안에 같은 거래처명이 두 번 이상 있습니다: {', '.join(repeated[:10])}"
    cursor.execute(
        f"SELECT customername, customercode FROM customer01t WHERE companyid = %s AND {_NAME_SQL.format('customername')} = ANY(%s) ORDER BY customercode",
        (companyid, keys),
    )
    taken = [f"{name} ({code})" for name, code in cursor.fetchall()]
    if taken:
        return f"이미 등록된 거래처명이 있습니다: {', '.join(taken[:10])}{' 외' if len(taken) > 10 else ''}"
    if include_pending:
        cursor.execute(
            f"""SELECT q.requestno, x->>'customername'
                FROM approval_request01t q
                CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN q.op = 'bulk_create' THEN COALESCE(q.payload#>'{{data,items}}', '[]'::jsonb)
                                                            ELSE jsonb_build_array(q.payload#>'{{data,item}}') END) x
                WHERE q.companyid = %s AND q.target = 'CUSTOMER' AND q.op IN ('create', 'bulk_create')
                  AND q.status IN ('PENDING', 'PROCESSING') AND {_NAME_SQL.format("x->>'customername'")} = ANY(%s)
                ORDER BY q.requestno""",
            (companyid, keys),
        )
        waiting = [f"{name} ({requestno})" for requestno, name in cursor.fetchall()]
        if waiting:
            return f"승인 대기 중인 등록 요청에 같은 거래처명이 있습니다: {', '.join(waiting[:10])}{' 외' if len(waiting) > 10 else ''}"
    return None


def ensure_bulk_names_free(companyid: str, items) -> None:
    """승인요청을 만들기 전 검사: 같은 거래처명이 있으면 ValueError."""
    with _shared_db.connect() as connection, connection.cursor() as cursor:
        message = bulk_name_conflict(cursor, companyid, items, include_pending=True)
    if message:
        raise ValueError(message + ". 해당 행을 지우고 다시 올려 주세요.")


def CustomerBulkCreate(items: List[CustomModifyRequest], actor: str | None = None):
    """Insert a customer batch in one database operation and one transaction."""
    if not items:
        return {"success": False, "message": "등록할 거래처가 없습니다."}

    conn = None
    try:
        conn = _shared_db.open_connection()
        with conn.cursor() as cursor:
            company_ids = {item.companyid for item in items}
            if len(company_ids) != 1:
                return {"success": False, "message": "업로드 데이터의 회사 정보가 일치하지 않습니다. 다시 로그인한 뒤 업로드해 주세요."}

            companyid = next(iter(company_ids))
            reference_check = _validate_customer_batch_references(cursor, items, companyid)
            if not reference_check["success"]:
                return reference_check

            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (companyid,))
            requested_codes = [(item.customercode or "").strip() for item in items]
            if any(not (item.customername or "").strip() for item in items):
                return {"success": False, "message": "엑셀 일괄등록은 거래처명이 필수입니다."}
            name_conflict = bulk_name_conflict(cursor, companyid, items)
            if name_conflict:
                return {"success": False, "message": name_conflict + ". 해당 행을 지우고 다시 올려 주세요."}
            normalized_codes = [code.casefold() for code in requested_codes if code]
            if len(normalized_codes) != len(set(normalized_codes)):
                return {"success": False, "message": "업로드 파일에 중복된 거래처코드가 있습니다."}

            if normalized_codes:
                cursor.execute(
                    "SELECT customercode FROM customer01t WHERE companyid = %s AND LOWER(customercode) = ANY(%s)",
                    (companyid, normalized_codes),
                )
                duplicates = [row[0] for row in cursor.fetchall()]
                if duplicates:
                    return {"success": False, "message": f"이미 등록된 거래처코드가 있습니다: {', '.join(duplicates[:10])}"}

            # 거래처코드가 빈 행: 화면 신규 등록과 같은 규칙으로 자동 채번 (Cust-00001 …, 파일에 적힌 코드와 겹치지 않게)
            assigned_codes = list(requested_codes)
            generated_codes = []
            if not all(requested_codes):
                cursor.execute(
                    """SELECT COALESCE(MAX(substring(customercode FROM 6)::bigint), 0)
                       FROM customer01t WHERE companyid = %s AND customercode ~* '^Cust-[0-9]+$'""",
                    (companyid,),
                )
                next_number = cursor.fetchone()[0]
                taken = set(normalized_codes)
                for index, code in enumerate(assigned_codes):
                    if code:
                        continue
                    while True:
                        next_number += 1
                        candidate = f"Cust-{next_number:05d}"
                        if candidate.casefold() not in taken:
                            break
                    taken.add(candidate.casefold())
                    assigned_codes[index] = candidate
                    generated_codes.append(candidate)

            if any(item.openingreceivable or item.openingpayable for item in items):
                _ensure_opening_editable(cursor, items[0].companyid)
            query = """
                INSERT INTO customer01t
                    (companyid, companyname, customercode, customername, businessno,
                     corporationno, ceoname, tradetype, businesstype, industry, manager,
                     zipcode, address, address2, phone, fax, email, bankcode, accountno, useyn, remark, createdby,
                     openingreceivable, openingpayable, ownertype, creditlimit)
                VALUES %s
            """
            values = [
                (item.companyid, item.companyname, assigned_code, item.customername,
                 item.businessno, item.corporationno, item.ceoname, item.tradetype,
                 item.businesstype, item.industry, item.manager, item.zipcode, item.address, item.address2 or None, item.phone,
                 item.fax, item.email, item.bankcode or None, item.accountno, _db_useyn(item.useryn), item.remark,
                 actor or None, item.openingreceivable, item.openingpayable, item.ownertype, item.creditlimit)
                for item, assigned_code in zip(items, assigned_codes)
            ]
            execute_values(cursor, query, values, page_size=1000)
        conn.commit()
        message = f"거래처 {len(items)}건을 일괄 등록했습니다."
        # 알림만 (막지 않음): 사용중지로 올렸는데 기초 미수 · 미지급이 남은 거래처 (수금 · 지급 등록은 할 수 있음)
        unpaid_inactive = [
            f"{item.customername} ({code})"
            for item, code in zip(items, assigned_codes)
            if _db_useyn(item.useryn) == "N" and (Decimal(item.openingreceivable or 0) or Decimal(item.openingpayable or 0))
        ]
        if unpaid_inactive:
            message += (f" 사용중지인데 미수 · 미지급 잔액이 있는 거래처 {len(unpaid_inactive)}건: "
                        f"{', '.join(unpaid_inactive[:10])}{' 외' if len(unpaid_inactive) > 10 else ''}"
                        " (수금 · 지급 등록은 할 수 있습니다).")
        return {"success": True, "count": len(items), "codes": assigned_codes, "generated_codes": generated_codes,
                "message": message, "inactive_with_balance": unpaid_inactive}
    except Exception as e:
        if conn:
            conn.rollback()
        return {"success": False, "message": _safe_message(e)}
    finally:
        if conn:
            conn.close()
            
# 거래처 수정
def CustomerModify(item: CustomModifyRequest, actor: str | None = None, update_opening_balances: bool = True):
    """update_opening_balances=False: 기초 미수금/미지급금 · 여신한도는 저장된 값 그대로 (MASTER/SUBMASTER 가 아닌 계정)."""

    conn = None
    try:
        # DB 연결
        conn = _shared_db.open_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT bankcode FROM customer01t WHERE companyid = %s AND customercode = %s",
            (item.companyid, item.customercode),
        )
        original = cursor.fetchone()
        reference_check = _validate_customer_references(cursor, item, original[0] if original else None)
        if not reference_check["success"]:
            return reference_check

        if update_opening_balances:
            cursor.execute(
                """SELECT COALESCE(openingreceivable, 0), COALESCE(openingpayable, 0) FROM customer01t
                   WHERE companyid = %s AND customercode = %s FOR UPDATE""",
                (item.companyid, item.customercode),
            )
            current = cursor.fetchone()
            if current and (Decimal(current[0]) != Decimal(item.openingreceivable or 0)
                            or Decimal(current[1]) != Decimal(item.openingpayable or 0)):
                _ensure_opening_editable(cursor, item.companyid)

        # 거래처정보 업데이트
        query = """
            UPDATE customer01t
            SET customername=%s, businessno=%s, corporationno=%s, ownertype=%s, ceoname=%s,
                tradetype=%s, businesstype=%s, industry=%s, manager=%s,
                zipcode=%s, address=%s, address2=%s, phone=%s, fax=%s, email=%s, bankcode=%s, accountno=%s,
                useyn=%s, remark=%s, updatedat=NOW(), updatedby=%s,
                openingreceivable = CASE WHEN %s THEN %s ELSE openingreceivable END,
                openingpayable = CASE WHEN %s THEN %s ELSE openingpayable END,
                creditlimit = CASE WHEN %s THEN %s ELSE creditlimit END
            WHERE companyid=%s AND customercode=%s
        """
        cursor.execute(query, (
            item.customername, item.businessno, item.corporationno, item.ownertype, item.ceoname,
            item.tradetype, item.businesstype, item.industry, item.manager,
            item.zipcode, item.address, item.address2 or None, item.phone, item.fax, item.email, item.bankcode or None, item.accountno,
            _db_useyn(item.useryn), item.remark, actor or None,
            bool(update_opening_balances), item.openingreceivable,
            bool(update_opening_balances), item.openingpayable,
            bool(update_opening_balances), item.creditlimit,
            item.companyid, item.customercode,
        ))
        updated = cursor.rowcount
        conn.commit()

        if updated > 0:
            return {"success": True, "message": "거래처 정보를 저장했습니다."}
        return {"success": False, "message": "일치하는 거래처를 찾을 수 없습니다."}

    except Exception as e:   # 등록과 같이 실패 사유를 돌려준다 (예전에는 500 '알 수 없는 오류'로 끝났다)
        return {"success": False, "message": _safe_message(e)}
    finally:
        if conn:
            conn.close()           


# 거래처 조회: 회사별 검색 및 서버 페이지 처리
def CustomerList(
    companyid: str,
    search_keyword: str = None,
    status: str = "전체",
    tradetype: str = "전체",
    page: int = 1,
    page_size: int = 50,
    include_total: bool = True,
):
    conn = None
    try:
        conn = _shared_db.open_connection()
        cursor = conn.cursor()

        conditions = ["companyid = %s"]
        params = [companyid]

        # 검색은 거래처명만 대상으로 합니다.
        if search_keyword:
            conditions.append("(customername ILIKE %s OR customercode ILIKE %s)")
            params.extend([f"%{search_keyword}%", f"%{search_keyword}%"])

        if status and status != "전체":
            conditions.append(_useyn_condition("useyn", status, params))

        if tradetype and tradetype != "전체":
            conditions.append("tradetype = %s")
            params.append(tradetype)

        where_sql = " AND ".join(conditions)
        total = None
        if include_total:
            cursor.execute(f"SELECT COUNT(*) FROM customer01t WHERE {where_sql}", tuple(params))
            total = cursor.fetchone()[0]

        cursor.execute(
            f"""
            SELECT page.*,
                   COALESCE((SELECT u.username FROM user01t u WHERE u.email = page.createdby ORDER BY (u.companyid = page.companyid) DESC, u.companyid LIMIT 1), page.createdby) AS createdbyname,
                   COALESCE((SELECT u.username FROM user01t u WHERE u.email = page.updatedby ORDER BY (u.companyid = page.companyid) DESC, u.companyid LIMIT 1), page.updatedby) AS updatedbyname,
                   -- 은행명: 사용중지된 은행도 상세에서 이름으로 보이게 (목록 API 는 사용 중 은행만 준다)
                   (SELECT b.code_name FROM CodeMaster01t b
                     WHERE b.companyid = page.companyid AND b.groupcode = 'BANK' AND b.code = page.bankcode
                     LIMIT 1) AS bankname
            FROM (
                SELECT * FROM customer01t
                WHERE {where_sql}
                ORDER BY
                  CASE WHEN customercode ~* '^Cust-[0-9]+$'
                       THEN substring(customercode FROM 6)::bigint END ASC NULLS LAST,
                  customercode ASC
                LIMIT %s OFFSET %s
            ) AS page
            ORDER BY
              CASE WHEN page.customercode ~* '^Cust-[0-9]+$'
                   THEN substring(page.customercode FROM 6)::bigint END ASC NULLS LAST,
              page.customercode ASC
            """,
            (*params, page_size, (page - 1) * page_size),
        )

        columns = [column[0] for column in cursor.description]
        result = [dict(zip(columns, row)) for row in cursor.fetchall()]

        # The UI already has the total when paging; only count an empty, stale page to recover.
        if total is None and not result and page > 1:
            cursor.execute(f"SELECT COUNT(*) FROM customer01t WHERE {where_sql}", tuple(params))
            total = cursor.fetchone()[0]

        return {"success": True, "data": result, "total": total, "page": page, "page_size": page_size}

    except Exception as e:
        return {"success": False, "error": _safe_message(e)}
    finally:
        if conn:
            conn.close()


def CustomerExport(companyid: str, search_keyword: str = None, status: str = "전체", tradetype: str = "전체"):
    """Return all customers matching the list filters for spreadsheet export."""
    conn = None
    try:
        conn = _shared_db.open_connection()
        cursor = conn.cursor()
        conditions = ["c.companyid = %s"]
        params = [companyid]
        if search_keyword:
            conditions.append("(c.customername ILIKE %s OR c.customercode ILIKE %s)")
            params.extend([f"%{search_keyword}%", f"%{search_keyword}%"])
        if status and status != "전체":
            conditions.append(_useyn_condition("c.useyn", status, params))
        if tradetype and tradetype != "전체":
            conditions.append("c.tradetype = %s")
            params.append(tradetype)

        cursor.execute(
            f"""SELECT c.*, b.code_name AS bankname,
                       COALESCE((SELECT u.username FROM user01t u WHERE u.email = c.createdby ORDER BY (u.companyid = c.companyid) DESC, u.companyid LIMIT 1), c.createdby) AS createdbyname,
                       COALESCE((SELECT u.username FROM user01t u WHERE u.email = c.updatedby ORDER BY (u.companyid = c.companyid) DESC, u.companyid LIMIT 1), c.updatedby) AS updatedbyname
                FROM customer01t AS c
                LEFT JOIN CodeMaster01t AS b
                  ON b.companyid = c.companyid
                 AND b.groupcode = 'BANK'
                 AND b.code = c.bankcode
                WHERE {' AND '.join(conditions)}
                ORDER BY CASE WHEN c.customercode ~* '^Cust-[0-9]+$'
                              THEN substring(c.customercode FROM 6)::bigint END ASC NULLS LAST,
                         c.customercode ASC""",
            tuple(params),
        )
        columns = [column[0] for column in cursor.description]
        result = [dict(zip(columns, row)) for row in cursor.fetchall()]
        return {"success": True, "data": result, "total": len(result)}
    except Exception as e:
        return {"success": False, "error": _safe_message(e)}
    finally:
        if conn:
            conn.close()


# ---------------------------------------------------------------------------
# 기초잔액 일괄 반영 (거래처원장용)
# 이미 등록된 거래처의 기초 미수금 / 기초 미지급금만 바꾼다. 다른 거래처 정보는 건드리지 않는다.
# 같은 함수로 미리보기(dry_run)와 반영을 처리하므로, 미리보기 결과와 실제 반영 결과가 다를 수 없다.
# ---------------------------------------------------------------------------
OPENING_BALANCE_LIMIT = Decimal("9999999999999.99")


class OpeningBalanceRow(BaseModel):
    customercode: str = Field(..., min_length=1, max_length=50)
    openingreceivable: Decimal = Field(default=Decimal("0"))
    openingpayable: Decimal = Field(default=Decimal("0"))
    rowno: int | None = None  # 엑셀 행 번호 (안내용)

    @field_validator("customercode", mode="before")
    @classmethod
    def strip_code(cls, value):
        return str(value or "").strip()

    @field_validator("openingreceivable", "openingpayable", mode="before")
    @classmethod
    def parse_amount(cls, value):
        text = str(value if value is not None else "").replace(",", "").strip()
        if not text:
            return Decimal("0")  # 빈칸 = 0원
        try:
            amount = Decimal(text)
        except InvalidOperation as error:
            raise ValueError("금액은 숫자로 입력해 주세요.") from error
        if amount < 0:
            raise ValueError("금액은 0 이상이어야 합니다.")
        if amount > OPENING_BALANCE_LIMIT:
            raise ValueError("금액이 너무 큽니다.")
        return amount.quantize(Decimal("0.01"))


def OpeningBalanceList(companyid: str):
    """양식용: 등록된 거래처 전체의 코드 · 이름 · 현재 기초잔액."""
    with _shared_db.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT customercode, customername,
                      COALESCE(openingreceivable, 0) AS openingreceivable,
                      COALESCE(openingpayable, 0) AS openingpayable
               FROM customer01t WHERE companyid = %s
               ORDER BY customercode""",
            (companyid,),
        )
        columns = [column[0] for column in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]


def OpeningBalanceApply(companyid: str, rows: List[OpeningBalanceRow], dry_run: bool = True, actor: str | None = None):
    """엑셀 행을 거래처코드로 찾아 기초잔액을 비교하고, dry_run=False 이면 바뀐 거래처만 한 번에 반영한다."""
    seen = {}
    duplicates = []
    for row in rows:
        key = row.customercode.lower()
        if key in seen:
            duplicates.append(row.customercode)
        seen[key] = row
    if duplicates:
        return {"success": False, "message": f"파일에 같은 거래처코드가 두 번 이상 있습니다: {', '.join(sorted(set(duplicates))[:10])}"}

    with _shared_db.connect() as connection, connection.cursor() as cursor:
        if not dry_run:
            # 같은 회사의 기초잔액을 두 사람이 동시에 반영하지 않도록 잠근다.
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"opening-balance:{companyid}",))
        cursor.execute(
            """SELECT customercode, customername,
                      COALESCE(openingreceivable, 0), COALESCE(openingpayable, 0)
               FROM customer01t WHERE companyid = %s AND LOWER(customercode) = ANY(%s)""",
            (companyid, list(seen.keys())),
        )
        existing = {code.lower(): (code, name, Decimal(recv), Decimal(pay)) for code, name, recv, pay in cursor.fetchall()}

        changed, unchanged, missing = [], [], []
        for key, row in seen.items():
            current = existing.get(key)
            if not current:
                missing.append({"rowno": row.rowno, "customercode": row.customercode})
                continue
            code, name, recv, pay = current
            if recv == row.openingreceivable and pay == row.openingpayable:
                unchanged.append(code)
                continue
            changed.append({
                "rowno": row.rowno, "customercode": code, "customername": name,
                "before_receivable": recv, "after_receivable": row.openingreceivable,
                "before_payable": pay, "after_payable": row.openingpayable,
            })

        # 승인 대기 중인 거래처 요청: 금액이 실제로 바뀌는 거래처만 본다.
        # (대기 요청이 나중에 승인되면 새 기초잔액을 옛 값으로 덮어쓸 수 있으므로 막는다. 금액을 고치지 않은 거래처는 상관없다.)
        pending = []
        if changed:
            cursor.execute(
                """SELECT DISTINCT ON (LOWER(ref_no)) LOWER(ref_no), requestno FROM approval_request01t
                   WHERE companyid = %s AND target = 'CUSTOMER' AND status IN ('PENDING', 'PROCESSING')
                     AND LOWER(ref_no) = ANY(%s)
                   ORDER BY LOWER(ref_no), createdat""",
                (companyid, [item["customercode"].lower() for item in changed]),
            )
            waiting = dict(cursor.fetchall())
            for item in changed:
                requestno = waiting.get(item["customercode"].lower())
                if requestno:
                    item["pending_requestno"] = requestno
                    pending.append({"rowno": item["rowno"], "customercode": item["customercode"],
                                    "customername": item["customername"], "requestno": requestno})
        if not dry_run and pending:
            names = ", ".join(f"{item['customercode']} ({item['requestno']})" for item in pending[:5])
            return {"success": False, "pending": True,
                    "message": f"승인 대기 중인 요청이 있는 거래처는 기초잔액을 바꿀 수 없습니다: {names}"
                               f"{f' 외 {len(pending) - 5}곳' if len(pending) > 5 else ''}. "
                               "요청이 처리된 뒤 다시 반영하거나, 그 거래처 줄을 파일에서 원래 금액으로 되돌려 주세요."}

        if not dry_run and changed:
            _ensure_opening_editable(cursor, companyid)
            for start in range(0, len(changed), 500):
                chunk = changed[start:start + 500]
                execute_values(
                    cursor,
                    """UPDATE customer01t AS c
                       SET openingreceivable = v.recv, openingpayable = v.pay,
                           updatedat = NOW(), updatedby = v.actor
                       FROM (VALUES %s) AS v(companyid, code, recv, pay, actor)
                       WHERE c.companyid = v.companyid AND c.customercode = v.code""",
                    [(companyid, item["customercode"], item["after_receivable"], item["after_payable"], actor or None) for item in chunk],
                    template="(%s, %s, %s::numeric, %s::numeric, %s)",
                )

    return {
        "success": True,
        "applied": not dry_run,
        "changed_count": len(changed), "unchanged_count": len(unchanged), "missing_count": len(missing),
        # 승인 대기 거래처를 목록 앞에 둔다 (300곳 넘게 바뀌어도 화면에 보이게)
        "changed": sorted(changed, key=lambda item: not item.get("pending_requestno"))[:300], "missing": missing[:100],
        "pending_count": len(pending), "pending": pending[:100],
    }
