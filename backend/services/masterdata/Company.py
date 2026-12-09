import re
from datetime import date

import db as _shared_db
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel, Field, field_validator, model_validator

from config import DB_CONFIG
from services.inventory.CurrentStock import user_name_sql
# 사업자번호 · 법인등록번호 검증과 표시 형식은 회사정보와 같은 규칙 (company01t 의 같은 칸을 함께 쓴다)
from services.masterdata.Workplace import _format as _format_number, valid_businessno, valid_corporationno
from services.masterdata import CodeMaster as code_master
from services.masterdata import LicenseCharge as license_charge
from services.masterdata.Workplace import ensure_unique_businessno



conn_str = (
    f"host={DB_CONFIG['host']} "
    f"port={DB_CONFIG['port']} "
    f"dbname={DB_CONFIG['database']} "
    f"user={DB_CONFIG['user']} "
    f"password={DB_CONFIG['password']}"
)


class CompanyInput(BaseModel):
    companyid: str = Field(min_length=1, max_length=50)
    companyname: str = Field(min_length=1, max_length=100)
    businessno: str = Field(default="", max_length=20)
    corporationno: str = Field(default="", max_length=20)
    ceoname: str = Field(default="", max_length=100)
    phone: str = Field(default="", max_length=30)
    zipcode: str = Field(default="", max_length=10)
    address1: str = Field(default="", max_length=300)
    address2: str = Field(default="", max_length=300)
    plan_code: str = "BASIC"
    company_status: str = "PENDING"
    licensed_seats: int = Field(default=0, ge=0)
    # 라이선스: licensed_seats = 라이선스 개수. 과금 기간 + 계정당 월 요금. 월 청구액 = 개수 × 요금 (전월 확정: LicenseCharge.py)
    license_start: date | None = None
    license_end: date | None = None
    license_unit_price: int = Field(default=0, ge=0, le=999_999_999)
    # AI 월 호출 한도 (이번 달 성공한 AI 분석 건수 기준). None = 제한 없음, 0 = 사용 안 함 → company_ai_quota01t
    ai_monthly_limit: int | None = Field(default=None, ge=0, le=1_000_000)
    # 재고 공개 동의 (서면 계약): Y 면 모스코(001)가 타사 재고현황에서 이 회사 재고를 본다
    stock_open_yn: str = "N"
    stock_open_date: date | None = None
    # 법인 그룹 (0031, 한글 가능): 같은 그룹 법인끼리만 같은 이메일 계정을 둘 수 있다. 비우면 그룹 없음. 모스코(001)는 그룹을 갖지 않는다.
    company_group: str = Field(default="", max_length=20)
    # 법인 그룹 본사 (0035): Y = 그 그룹의 본사(루트). 그룹마다 하나. 목록 표시용 (권한 판단에는 쓰지 않음)
    group_head_yn: str = "N"

    @field_validator("company_group", mode="before")
    @classmethod
    def validate_company_group(cls, value):
        value = str(value or "").strip().upper()
        if value and not re.fullmatch(r"[A-Z0-9가-힣_-]{1,20}", value):
            raise ValueError("법인 그룹은 한글 · 영문 · 숫자 · - _ 로 20자까지 입력해 주세요.")
        return value

    @field_validator("companyid", "companyname", "businessno", "corporationno", "ceoname", "phone", "zipcode",
                     "address1", "address2", mode="before")
    @classmethod
    def strip_text(cls, value):
        return str(value or "").strip()

    @field_validator("stock_open_yn", mode="before")
    @classmethod
    def validate_stock_open(cls, value):
        value = str(value or "N").strip().upper()
        if value not in {"Y", "N"}:
            raise ValueError("재고 공개 여부를 선택해 주세요.")
        return value

    @field_validator("ai_monthly_limit", mode="before")
    @classmethod
    def empty_limit(cls, value):
        return None if value in (None, "") else value

    @field_validator("license_start", "license_end", "stock_open_date", mode="before")
    @classmethod
    def empty_date(cls, value):
        return value or None

    @field_validator("plan_code")
    @classmethod
    def validate_plan(cls, value: str) -> str:
        value = str(value or "").strip().upper()
        if value not in {"BASIC", "EXTENDED"}:
            raise ValueError("서비스 유형은 기본형 또는 확장형만 선택할 수 있습니다.")
        return value

    @field_validator("company_status")
    @classmethod
    def validate_status(cls, value: str) -> str:
        value = str(value or "").strip().upper()
        if value not in {"PENDING", "ACTIVE", "SUSPENDED", "CLOSED"}:
            raise ValueError("올바른 고객사 상태를 선택해 주세요.")
        return value

    @model_validator(mode="after")
    def check_license(self):
        if self.license_start and self.license_end and self.license_end < self.license_start:
            raise ValueError("과금 종료일은 과금 시작일보다 앞설 수 없습니다.")
        if self.licensed_seats * self.license_unit_price > 0 and not self.license_start:
            raise ValueError("계정당 월 요금을 넣으면 과금 시작일도 입력해 주세요.")
        if self.company_status in {"SUSPENDED", "CLOSED"} and not self.license_end:
            raise ValueError("이용정지나 종료 상태로 저장하시려면 과금 종료일을 입력해 주세요.")   # 비우면 매달 계속 청구된다 (12/08)
        if self.stock_open_yn == "Y" and not self.stock_open_date:
            raise ValueError("재고를 공개하면 공개 동의일(서면 계약일)도 입력해 주세요.")
        if self.stock_open_yn == "N":
            self.stock_open_date = None
        if self.companyid == "001" and self.stock_open_yn == "Y":
            raise ValueError("플랫폼 운영사(모스코)는 재고 공개 대상이 아닙니다.")
        self.group_head_yn = "Y" if str(self.group_head_yn or "").strip().upper() == "Y" and self.company_group else "N"
        return self

    @model_validator(mode="after")
    def check_businessno(self):
        # 비워 두면 그대로 저장 (고객사를 먼저 만들고 번호는 나중에 넣을 수 있게). 입력하면 검증하고 000-00-00000 형식으로 맞춘다
        if self.businessno:
            if not valid_businessno(self.businessno):
                raise ValueError("사업자번호가 올바르지 않습니다. 번호를 다시 확인해 주세요.")
            self.businessno = _format_number(self.businessno, (3, 5))
        return self

    @model_validator(mode="after")
    def check_corporationno(self):
        # 비워 두면 그대로 저장. 입력하면 회사정보와 같은 규칙으로 검증하고 000000-0000000 형식으로 맞춘다
        if self.corporationno:
            if not valid_corporationno(self.corporationno):
                raise ValueError("법인등록번호가 올바르지 않습니다. 번호를 다시 확인해 주세요.")
            self.corporationno = _format_number(self.corporationno, (6,))
        return self


def _connect():
    # Borrow from the shared pool; commit/rollback and return on block exit.
    return _shared_db.connect()


def is_master(companyid: str, email: str) -> bool:
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT 1
               FROM user01t
               WHERE companyid = %s
                 AND LOWER(email) = LOWER(%s)
                 AND UPPER(COALESCE(authority, '')) = 'MASTER'
                 AND UPPER(COALESCE(useyn, 'N')) = 'Y'
               LIMIT 1""",
            (companyid, email),
        )
        return cursor.fetchone() is not None


_COLUMN_NAMES: list[str] | None = None


def _company_columns(cursor) -> list[str]:
    """company01t 의 바이너리가 아닌 칸 이름 (한 번만 읽어 둔다)."""
    global _COLUMN_NAMES
    if _COLUMN_NAMES is None:
        cursor.execute(
            """SELECT column_name FROM information_schema.columns
               WHERE table_schema = current_schema() AND table_name = 'company01t' AND data_type <> 'bytea'
               ORDER BY ordinal_position"""
        )
        _COLUMN_NAMES = [row["column_name"] if isinstance(row, dict) else row[0] for row in cursor.fetchall()]
    return _COLUMN_NAMES


def _returning_sql(cursor) -> str:
    """저장 후 돌려줄 칸 (이미지 BYTEA 제외 — RETURNING * 이면 이미지가 있는 고객사 저장 응답이 500 오류가 난다)."""
    return ", ".join(f'"{name}"' for name in _company_columns(cursor))


def _list_columns_sql(cursor) -> str:
    """목록에 실을 company01t 칸 (바이너리 칸 제외).

    회사정보에서 올린 로고 · 직인 · 사업자등록증 이미지(BYTEA)를 c.* 로 함께 읽으면
    응답을 JSON 으로 바꾸지 못해 목록이 500 오류가 나고, 이미지만큼 전송량도 커진다. 칸 이름은 한 번만 읽어 둔다.
    """
    return ", ".join(f'c."{name}"' for name in _company_columns(cursor))


def list_companies(q: str = "", plan_code: str = "", company_status: str = "", page: int = 1, page_size: int = 30):
    conditions = ["TRUE"]
    params = []
    q = (q or "").strip()
    if q:
        conditions.append("(c.companyid ILIKE %s OR c.companyname ILIKE %s OR c.businessno ILIKE %s OR c.company_group ILIKE %s)")
        pattern = f"%{q}%"
        params.extend([pattern, pattern, pattern, pattern])
    if plan_code:
        conditions.append("c.plan_code = %s")
        params.append(plan_code.strip().upper())
    if company_status:
        conditions.append("c.company_status = %s")
        params.append(company_status.strip().upper())
    where = " AND ".join(conditions)

    with _connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(f"SELECT COUNT(*) AS total FROM company01t c WHERE {where}", params)
        total = cursor.fetchone()["total"]
        cursor.execute(
            f"""SELECT {_list_columns_sql(cursor)},
                       {user_name_sql('c.created_by', 'c.companyid')} AS created_by_name,
                       {user_name_sql('c.updated_by', 'c.companyid')} AS updated_by_name,
                       COUNT(u.email) FILTER (WHERE UPPER(COALESCE(u.useyn, 'N')) = 'Y')::integer AS active_users,
                       COUNT(u.email)::integer AS total_users,
                       MAX(l.unit_price) AS license_unit_price,
                       -- 이번 달 청구액 (라이선스현황과 같은 기준: 이번 달이 과금 시작월 ~ 종료월 안일 때만)
                       MAX(CASE WHEN date_trunc('month', now() AT TIME ZONE 'Asia/Seoul')
                                     BETWEEN date_trunc('month', c.license_start::timestamp)
                                         AND COALESCE(date_trunc('month', c.license_end::timestamp), 'infinity'::timestamp)
                                THEN c.licensed_seats * l.unit_price ELSE 0 END) AS license_fee,
                       MAX(q.monthly_limit) AS ai_monthly_limit,
                       (SELECT COUNT(*) FROM aiorderanalysis01t a
                         WHERE a.companyid = c.companyid AND a.status = 'succeeded' AND COALESCE(a.error_type, '') <> 'reorder_copy'
                           AND a.created_at >= date_trunc('month', CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul') AT TIME ZONE 'Asia/Seoul')::integer AS ai_used_month
                FROM company01t c
                LEFT JOIN user01t u ON u.companyid = c.companyid
                LEFT JOIN company_license01t l ON l.companyid = c.companyid
                LEFT JOIN company_ai_quota01t q ON q.companyid = c.companyid
                WHERE {where}
                GROUP BY c.companyid
                -- 모스코(001) 맨 위 → 모스코와 같은 그룹 → 법인 그룹별로 모아서 → 그룹 없는 고객사. 그룹 안은 본사 먼저, 그다음 고객사코드 순
                ORDER BY (c.companyid = '001') DESC,
                         (c.company_group IS NOT NULL
                          AND c.company_group = (SELECT g.company_group FROM company01t g WHERE g.companyid = '001')) DESC,
                         c.company_group ASC NULLS LAST,
                         (c.group_head_yn = 'Y') DESC,
                         c.companyid ASC
                LIMIT %s OFFSET %s""",
            [*params, page_size, (page - 1) * page_size],
        )
        return {"items": list(cursor.fetchall()), "total": total, "page": page, "page_size": page_size}


def create_company(data: CompanyInput, actor: str | None = None):
    with _connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute("SELECT 1 FROM company01t WHERE LOWER(companyid) = LOWER(%s)", (data.companyid,))
        if cursor.fetchone():
            raise ValueError("이미 등록된 고객사 코드입니다.")
        # 사업자번호 중복: 회사정보와 같은 규칙 (숫자 비교 + 번호별 잠금)
        ensure_unique_businessno(cursor, data.businessno)
        _check_company_group(cursor, data.companyid, data.company_group)
        _check_group_head(cursor, data.companyid, data)
        cursor.execute(
            """INSERT INTO company01t
               (companyid, companyname, businessno, corporationno, ceoname, phone, zipcode,
                address1, address2, plan_code, company_status, licensed_seats,
                license_start, license_end, stock_open_yn, stock_open_date, company_group, group_head_yn, created_by)
               VALUES (%s, %s, NULLIF(%s, ''), NULLIF(%s, ''), NULLIF(%s, ''), NULLIF(%s, ''),
                       NULLIF(%s, ''), NULLIF(%s, ''), NULLIF(%s, ''),
                       %s, %s, %s, %s, %s, %s, %s, NULLIF(%s, ''), %s, %s)
               RETURNING """ + _returning_sql(cursor),
            (data.companyid, data.companyname, data.businessno, data.corporationno, data.ceoname, data.phone,
             data.zipcode, data.address1, data.address2, data.plan_code,
             data.company_status, data.licensed_seats,
             data.license_start, data.license_end, data.stock_open_yn, data.stock_open_date, data.company_group, data.group_head_yn, actor or None),
        )
        item = dict(cursor.fetchone())
        license_charge.save_setting(cursor, data.companyid, data.license_unit_price, actor)
        license_charge.close_months(cursor, data.companyid, actor)  # 과금 시작이 지난달 이전이면 그 달들을 지금 설정으로 채움
        _save_ai_limit(cursor, data.companyid, data.ai_monthly_limit, actor)
        # 기본 코드 (단가기준 4개 · 수량단위 EA): 없으면 매입 · 매출을 저장할 수 없다
        code_master.insert_default_codes(cursor, data.companyid, data.companyname, actor)
        item["ai_monthly_limit"] = data.ai_monthly_limit
        return item


def _check_group_head(cursor, companyid: str, data: CompanyInput) -> None:
    """법인 그룹 본사는 그룹마다 하나: 이미 다른 고객사가 본사면 막는다 (그쪽에서 먼저 풀도록)."""
    if data.group_head_yn != "Y":
        return
    cursor.execute(
        """SELECT companyid, companyname FROM company01t
           WHERE company_group = %s AND group_head_yn = 'Y' AND companyid <> %s LIMIT 1""",
        (data.company_group, companyid),
    )
    row = cursor.fetchone()
    if row:
        row = dict(row) if isinstance(row, dict) else {"companyid": row[0], "companyname": row[1]}
        raise ValueError(f"법인 그룹 {data.company_group}에는 이미 본사({row['companyname'] or row['companyid']})가 있으니, 그 고객사를 먼저 사업장으로 바꿔 주세요.")


def _check_company_group(cursor, companyid: str, group: str) -> None:
    """법인 그룹 검사 (사업장 전환): 모스코(001)도 그룹을 둘 수 있다(001 은 본사로만 쓰임 — security._load_sites).
    그룹을 바꾸거나 빼서, 이미 체크된 사업장 연결(이 회사 계정 → 다른 사업장, 다른 회사 계정 → 이 회사)이 그룹 밖으로 갈라지면 막는다."""
    group = str(group or "").strip().upper()
    cursor.execute(
        """SELECT DISTINCT o.companyid, o.companyname, COALESCE(o.company_group, '') AS company_group
           FROM user01t u JOIN company01t o ON o.companyid = u.home_companyid
           WHERE u.companyid = %(c)s                     -- 이 회사의 사업장 계정 → 로그인 계정이 있는 고객사
           UNION
           SELECT DISTINCT o.companyid, o.companyname, COALESCE(o.company_group, '')
           FROM user01t u JOIN company01t o ON o.companyid = u.companyid
           WHERE u.home_companyid = %(c)s                -- 이 회사 계정의 사업장 계정이 있는 고객사
           ORDER BY 1""",
        {"c": companyid},
    )
    rows = [dict(row) if isinstance(row, dict) else {"companyid": row[0], "companyname": row[1], "company_group": row[2]} for row in cursor.fetchall()]
    apart = [row for row in rows if not group or row["company_group"] != group]
    if apart:
        names = ", ".join(row["companyname"] or row["companyid"] for row in apart)
        raise ValueError(f"사업장 계정으로 연결된 고객사({names})와 그룹이 달라지니, 계정관리에서 사업장 계정을 먼저 지우거나 같은 그룹으로 정해 주세요.")


def _save_ai_limit(cursor, companyid: str, monthly_limit: int | None, actor: str | None) -> None:
    """AI 월 호출 한도 저장 (company_ai_quota01t). 바뀐 경우에만 수정일자 · 수정자를 남긴다. 비우면 제한 없음(NULL)."""
    cursor.execute(
        """INSERT INTO company_ai_quota01t (companyid, monthly_limit, created_by)
           VALUES (%s, %s, %s)
           ON CONFLICT (companyid) DO UPDATE
           SET monthly_limit = EXCLUDED.monthly_limit, updatedat = CURRENT_TIMESTAMP, updated_by = %s
           WHERE company_ai_quota01t.monthly_limit IS DISTINCT FROM EXCLUDED.monthly_limit""",
        (companyid, monthly_limit, actor or None, actor or None),
    )


def update_company(companyid: str, data: CompanyInput, actor: str | None = None):
    with _connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        if companyid != data.companyid:
            raise ValueError("등록된 고객사 코드는 변경할 수 없습니다.")
        if companyid == "001" and str(data.company_status or "").upper() != "ACTIVE":
            # 운영사를 정지하면 최종관리자를 포함한 전원이 로그인하지 못한다
            raise ValueError("플랫폼 운영사(모스코)의 이용 상태는 '이용중'에서 바꿀 수 없습니다.")
        # 고치기 전 라이선스 개수 · 요금으로 지난달까지 먼저 확정 → 고친 값은 이번 달부터만 반영
        license_charge.close_months(cursor, companyid, actor)
        cursor.execute(
            """SELECT license_start, license_end,
                      COALESCE(licensed_seats, 0) * COALESCE((SELECT l.unit_price FROM company_license01t l
                                                               WHERE l.companyid = company01t.companyid), 0) AS license_fee,
                      regexp_replace(COALESCE(businessno, ''), '[^0-9]', '', 'g') AS businessno_digits,
                      COALESCE(tax_issuerid, '') AS tax_issuerid
               FROM company01t WHERE companyid = %s FOR UPDATE""",
            (companyid,),
        )
        before = cursor.fetchone()
        # 세금계산서 발급자(볼타)는 등록 때의 사업자번호로 발행한다 → 등록 뒤에는 바꾸지 못한다 (회사정보와 같은 규칙, 12/04 L2).
        # 하이픈 등 모양만 다른 것은 같은 번호로 본다.
        new_digits = "".join(ch for ch in str(data.businessno or "") if ch.isdigit())
        if before and before["tax_issuerid"] and before["businessno_digits"] != new_digits:
            raise ValueError("이 고객사는 세금계산서 발급자(공동인증서)가 등록되어 있어 사업자번호를 바꿀 수 없습니다.")

        cursor.execute(
            """SELECT COUNT(*) FILTER (WHERE UPPER(COALESCE(useyn, 'N')) = 'Y')::integer AS active_users
               FROM user01t WHERE companyid = %s""",
            (companyid,),
        )
        active_users = cursor.fetchone()["active_users"]
        if data.licensed_seats < active_users:
            raise ValueError(f"라이선스 개수는 현재 활성 계정 수({active_users}명)보다 작게 설정할 수 없습니다.")
        # 사업자번호 중복: 회사정보와 같은 규칙 (숫자 비교 + 번호별 잠금)
        ensure_unique_businessno(cursor, data.businessno, companyid)
        _check_company_group(cursor, companyid, data.company_group)
        _check_group_head(cursor, companyid, data)
        cursor.execute(
            """UPDATE company01t
               SET companyid = %s, companyname = %s, businessno = NULLIF(%s, ''), corporationno = NULLIF(%s, ''),
                   ceoname = NULLIF(%s, ''), phone = NULLIF(%s, ''), zipcode = NULLIF(%s, ''),
                   address1 = NULLIF(%s, ''), address2 = NULLIF(%s, ''), plan_code = %s,
                   company_status = %s, licensed_seats = %s,
                   license_start = %s, license_end = %s, stock_open_yn = %s, stock_open_date = %s,
                   company_group = NULLIF(%s, ''), group_head_yn = %s,
                   updatedat = CURRENT_TIMESTAMP, updated_by = %s
               WHERE companyid = %s
               RETURNING """ + _returning_sql(cursor),
            (data.companyid, data.companyname, data.businessno, data.corporationno, data.ceoname, data.phone,
             data.zipcode, data.address1, data.address2, data.plan_code,
             data.company_status, data.licensed_seats,
             data.license_start, data.license_end, data.stock_open_yn, data.stock_open_date, data.company_group,
             data.group_head_yn, actor or None, companyid),
        )
        row = cursor.fetchone()
        if not row:
            raise LookupError("고객사를 찾을 수 없습니다.")
        license_charge.save_setting(cursor, companyid, data.license_unit_price, actor)
        # 과금 기간이 바뀌었으면 확정된 청구를 맞춘다 (지난 매출은 남기고, 쉰 달은 0원 — 규칙은 change_period)
        license_charge.change_period(cursor, companyid, {"start": before["license_start"], "end": before["license_end"],
                                                         "amount": before["license_fee"]}, data.license_start, data.license_end, actor)
        license_charge.close_months(cursor, companyid, actor)   # 그 밖에 새로 생긴 지난달은 지금 설정으로
        _save_ai_limit(cursor, companyid, data.ai_monthly_limit, actor)
        return {**dict(row), "ai_monthly_limit": data.ai_monthly_limit}


# 고객사를 지울 때 함께 지우는 테이블 (계정 · 메뉴권한). 그 밖에 companyid 칸이 있는 테이블에 자료가 있으면 업무 자료로 보고 삭제를 막는다.
_COMPANY_ACCOUNT_TABLES = {"company01t", "user01t", "usermenupermission01t", "company_license01t", "company_license_charge01t", "company_ai_quota01t", "billing_rate01t"}
# 시스템이 자동으로 남기는 기록 (고객사 등록 · 로그인 때 생김) — 업무 자료가 아니므로 삭제를 막지 않고, 지운 뒤에도 그대로 남겨 둔다.
_COMPANY_LOG_TABLES = {"audit_log01t", "access_log01t"}


def _only_auto_defaults(cursor, companyid: str, table: str) -> bool:
    """처음 쓸 때 시스템이 넣는 기본값만 있는지 (손대지 않았으면 업무 자료가 아니다).
    - codemaster01t: 등록 때 넣는 기본 코드 + 전자결재 양식 분류 기본 4개(이름까지 그대로)
    - eappr_form01t: 전자결재 기본 양식 3개를 '사용 안 함' · 분류 없음 · 수정 이력 없음 그대로"""
    from services.eapproval import EApproval as eapproval   # 순환 import 방지
    if table == "codemaster01t":
        defaults = set(code_master.DEFAULT_CODES) | {(eapproval.CATEGORY_GROUP, code, name) for code, name in eapproval.DEFAULT_CATEGORIES}
        cursor.execute("SELECT groupcode, code, code_name FROM codemaster01t WHERE companyid = %s", (companyid,))
        return all(tuple(row) in defaults for row in cursor.fetchall())
    if table == "eappr_form01t":
        cursor.execute("SELECT formcode, formname, useyn, COALESCE(category, ''), updatedat, COALESCE(template, '') FROM eappr_form01t WHERE companyid = %s", (companyid,))
        return all(eapproval.FORM_NAME.get(code) == name and str(useyn or "").strip().upper() == "N" and not category and updated is None and not template
                   for code, name, useyn, category, updated, template in cursor.fetchall())
    return False


def delete_company(companyid: str) -> bool:
    """고객사 삭제: 플랫폼 운영사(001, MASTER 소속)는 지울 수 없다.
    업무 자료(전표 · 재고 · 거래처 · 코드 · 게시글 등)나 확정된 라이선스 청구가 하나라도 있으면 막고 이용상태 변경을 안내한다.
    세금계산서 발급자(공동인증서)가 등록된 고객사도 막는다 (12/08 결정).
    자료가 없으면 메뉴권한 → 계정 → 고객사 순서로 한 번에 지운다."""
    if companyid == "001":
        raise ValueError("플랫폼 운영사(모스코)는 삭제할 수 없습니다.")
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT COALESCE(tax_issuerid, '') FROM company01t WHERE companyid = %s FOR UPDATE", (companyid,))
        row = cursor.fetchone()
        if not row:
            return False
        # 볼타에는 이 회사의 발급자 · 공동인증서가 남는다. 지우면 나중에 같은 사업자번호를 넣은 다른 고객사가 그 인증서에 연결될 수 있다 (12/08)
        if row[0]:
            raise ValueError("세금계산서 인증서 등록을 시작한 고객사는 삭제할 수 없습니다. 이용상태를 종료로 변경해 주세요.")
        # 확정된 라이선스 청구(매출 기록)가 있으면 지우지 않는다 (지우면 라이선스 매출현황의 지난 매출도 사라짐)
        cursor.execute("SELECT 1 FROM company_license_charge01t WHERE companyid = %s AND amount > 0 LIMIT 1", (companyid,))
        if cursor.fetchone():
            raise ValueError("라이선스 청구 내역이 있는 고객사는 삭제할 수 없습니다. 이용상태를 이용정지 또는 종료로 변경해 주세요.")
        cursor.execute(
            """SELECT c.table_name
               FROM information_schema.columns c
               JOIN information_schema.tables t USING (table_schema, table_name)
               WHERE c.table_schema = 'public' AND c.column_name = 'companyid' AND t.table_type = 'BASE TABLE'
               ORDER BY c.table_name"""
        )
        tables = [row[0] for row in cursor.fetchall()
                  if row[0] not in _COMPANY_ACCOUNT_TABLES and row[0] not in _COMPANY_LOG_TABLES
                  and not row[0].endswith("_backup")]
        for table in tables:
            # 등록 때 · 처음 쓸 때 자동으로 넣은 기본값만 있으면 업무 자료가 아니다 (이름을 바꾸거나 더 넣었으면 업무 자료)
            if table in {"codemaster01t", "eappr_form01t"} and _only_auto_defaults(cursor, companyid, table):
                continue
            cursor.execute(f'SELECT 1 FROM "{table}" WHERE companyid = %s LIMIT 1', (companyid,))
            if cursor.fetchone():
                raise ValueError("업무 자료가 있는 고객사는 삭제할 수 없습니다. 이용상태를 종료로 변경해 주세요.")
        cursor.execute("DELETE FROM company_license_charge01t WHERE companyid = %s", (companyid,))
        cursor.execute("DELETE FROM company_license01t WHERE companyid = %s", (companyid,))
        cursor.execute("DELETE FROM company_ai_quota01t WHERE companyid = %s", (companyid,))
        cursor.execute("DELETE FROM billing_rate01t WHERE companyid = %s", (companyid,))   # 요금 설정만 (충전금 장부가 있으면 위에서 막힘)
        cursor.execute("DELETE FROM codemaster01t WHERE companyid = %s", (companyid,))   # 기본 코드뿐 (위에서 확인)
        cursor.execute("DELETE FROM eappr_form01t WHERE companyid = %s", (companyid,))   # 손대지 않은 기본 양식뿐 (위에서 확인)
        cursor.execute("DELETE FROM usermenupermission01t WHERE companyid = %s", (companyid,))
        cursor.execute("DELETE FROM user01t WHERE companyid = %s", (companyid,))
        cursor.execute("DELETE FROM company01t WHERE companyid = %s", (companyid,))
        return cursor.rowcount == 1
