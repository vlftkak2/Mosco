import base64
import hashlib
import hmac
import re
import secrets

import db as _shared_db
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel, Field, field_validator

from config import DB_CONFIG


conn_str = (
    f"host={DB_CONFIG['host']} "
    f"port={DB_CONFIG['port']} "
    f"dbname={DB_CONFIG['database']} "
    f"user={DB_CONFIG['user']} "
    f"password={DB_CONFIG['password']}"
)

PASSWORD_SCHEME = "pbkdf2_sha256"
PASSWORD_ITERATIONS = 310_000
EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
AUTHORITY_VALUES = {"USER", "MASTER", "SUBMASTER"}
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128


def validate_new_password(value) -> str:
    """새로 정하는 비밀번호 규칙: 8자 이상, 영문과 숫자를 모두 포함. 기존 비밀번호 로그인에는 적용하지 않는다."""
    value = str(value or "")
    if not value.strip():
        raise ValueError("비밀번호를 입력해 주세요.")
    if len(value) < PASSWORD_MIN_LENGTH or len(value) > PASSWORD_MAX_LENGTH:
        raise ValueError(f"비밀번호는 {PASSWORD_MIN_LENGTH}자 이상 {PASSWORD_MAX_LENGTH}자 이하로 입력해 주세요.")
    if not re.search(r"[A-Za-z]", value) or not re.search(r"\d", value):
        raise ValueError("비밀번호는 영문과 숫자를 모두 포함해야 합니다.")
    return value


class UserCreateInput(BaseModel):
    companyid: str = Field(min_length=1, max_length=50)
    companyname: str = Field(default="", max_length=100)
    username: str = Field(min_length=1, max_length=20)
    email: str = Field(min_length=3, max_length=50)
    # 같은 법인 그룹 다른 고객사의 로그인 계정 이메일이면 사업장 계정으로 추가된다 (비밀번호 없음 — 0033). 그 밖에는 필수.
    password: str = Field(default="", max_length=128)
    authority: str = "USER"

    @field_validator("companyid", "companyname", "username", "email", mode="before")
    @classmethod
    def strip_text(cls, value):
        return str(value or "").strip()

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        value = str(value or "")
        return validate_new_password(value) if value else ""

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        if not EMAIL_PATTERN.fullmatch(value):
            raise ValueError("올바른 이메일 주소를 입력해 주세요.")
        return value.lower()

    @field_validator("authority")
    @classmethod
    def validate_authority(cls, value: str) -> str:
        value = str(value or "USER").strip().upper()
        if value not in AUTHORITY_VALUES:
            raise ValueError("권한을 다시 선택해 주세요.")
        return value


class UserUpdateInput(BaseModel):
    companyid: str = Field(min_length=1, max_length=50)
    companyname: str = Field(default="", max_length=100)
    original_email: str = Field(min_length=3, max_length=50)
    email: str = Field(min_length=3, max_length=50)
    username: str = Field(min_length=1, max_length=20)
    authority: str = "USER"
    useyn: str = "Y"
    password: str = Field(default="", max_length=128)
    # 결재자 사용중지 경고를 보고 '그래도 사용중지'를 누른 경우 (경고 내용은 ApproverDeactivationWarning)
    confirm_approver_deactivate: bool = False

    @field_validator("companyid", "companyname", "original_email", "email", "username", mode="before")
    @classmethod
    def strip_text(cls, value):
        return str(value or "").strip()

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        if not EMAIL_PATTERN.fullmatch(value):
            raise ValueError("올바른 이메일 주소를 입력해 주세요.")
        return value.lower()

    @field_validator("original_email")
    @classmethod
    def validate_original_email(cls, value: str) -> str:
        if not EMAIL_PATTERN.fullmatch(value):
            raise ValueError("기존 이메일 주소를 확인해 주세요.")
        return value.lower()

    @field_validator("authority")
    @classmethod
    def validate_authority(cls, value: str) -> str:
        value = str(value or "USER").strip().upper()
        if value not in AUTHORITY_VALUES:
            raise ValueError("권한을 다시 선택해 주세요.")
        return value

    @field_validator("useyn")
    @classmethod
    def validate_useyn(cls, value: str) -> str:
        value = str(value or "").strip().upper()
        if value not in {"Y", "N"}:
            raise ValueError("사용 여부를 선택해 주세요.")
        return value

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        # 빈 값이면 비밀번호를 바꾸지 않는다. 값을 넣었으면 새 비밀번호 규칙을 따른다.
        value = str(value or "")
        return validate_new_password(value) if value else ""


def _connect():
    # Borrow from the shared pool; commit/rollback and return on block exit.
    return _shared_db.connect()


def _validate_authority_company(companyid: str, authority: str):
    if authority == "MASTER" and companyid != "001":
        raise ValueError("플랫폼 관리자 권한은 모스코 계정에만 줄 수 있습니다.")
    if authority == "SUBMASTER" and companyid == "001":
        raise ValueError("고객사 관리자 권한은 고객사 계정에만 줄 수 있습니다.")


# 고객사(001 제외)를 관리하는 등급: 고객사 관리자 + 모스코 계정을 사업장 계정으로 추가한 플랫폼 관리자.
# '마지막 관리자' 규칙은 둘을 합쳐 센다 (둘 다 그 사업장의 계정관리 · 메뉴권한관리를 가진다)
COMPANY_ADMIN_AUTHORITIES = ("SUBMASTER", "MASTER")
LAST_COMPANY_ADMIN_MESSAGE = "사용 중인 관리자 계정이 최소 한 개는 있어야 합니다."
LAST_PLATFORM_ADMIN_MESSAGE = "사용 중인 플랫폼 관리자 계정이 최소 한 개는 있어야 합니다."


def _other_active_company_admins(cursor, companyid: str, email: str) -> int:
    """이 계정을 빼고 남는 사용 중 관리자 수 (고객사 관리자 + 사업장 플랫폼 관리자)."""
    cursor.execute(
        """SELECT COUNT(*) FROM user01t
           WHERE companyid = %s AND UPPER(COALESCE(authority, '')) IN ('SUBMASTER', 'MASTER')
             AND UPPER(COALESCE(useyn, 'N')) = 'Y' AND LOWER(email) <> LOWER(%s)""",
        (companyid, email),
    )
    row = cursor.fetchone()
    return int(row[0] if isinstance(row, tuple) else next(iter(row.values())))


def hash_password(password: str) -> str:
    encode = lambda value: base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")
    salt = encode(secrets.token_bytes(16))
    digest = encode(hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), base64.urlsafe_b64decode(salt + "=="), PASSWORD_ITERATIONS
    ))
    return f"{PASSWORD_SCHEME}${PASSWORD_ITERATIONS}${salt}${digest}"


def is_password_hash(value: str) -> bool:
    return isinstance(value, str) and value.startswith(f"{PASSWORD_SCHEME}$")


def verify_password(password: str, stored_value: str) -> bool:
    if not isinstance(password, str) or not isinstance(stored_value, str) or not password:
        return False
    # 평문으로 저장된 비밀번호는 더 이상 받지 않는다. PBKDF2 해시만 로그인할 수 있다.
    if not is_password_hash(stored_value):
        return False
    try:
        scheme, iterations, salt, expected = stored_value.split("$", 3)
        if scheme != PASSWORD_SCHEME:
            return False
        decode = lambda value: base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        digest = base64.urlsafe_b64encode(hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), decode(salt), int(iterations)
        )).decode("ascii").rstrip("=")
        return hmac.compare_digest(digest, expected)
    except (ValueError, TypeError):
        return False


def list_company_users(companyid: str):
    with _connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """SELECT companyid, companyname, company_status, licensed_seats, company_group
               FROM company01t WHERE companyid = %s""",
            (companyid,),
        )
        company = cursor.fetchone()
        if not company:
            raise LookupError("고객사를 찾을 수 없습니다.")

        cursor.execute(
            """SELECT COUNT(*) FILTER (WHERE UPPER(COALESCE(useyn, 'N')) = 'Y')::integer AS active_users,
                      COUNT(*)::integer AS total_users
               FROM user01t WHERE companyid = %s""",
            (companyid,),
        )
        counts = cursor.fetchone()
        cursor.execute(
            """SELECT u.companyid, u.usercode, u.username, u.email, u.team, u.authority, u.useyn,
                      u.home_companyid, (SELECT hc.companyname FROM company01t hc WHERE hc.companyid = u.home_companyid) AS home_companyname,
                      u.createdat, u.updatedat,
                      COALESCE((SELECT x.username FROM user01t x WHERE x.email = u.created_by ORDER BY (x.companyid = u.companyid) DESC, x.companyid LIMIT 1), u.created_by) AS created_by,
                      COALESCE((SELECT x.username FROM user01t x WHERE x.email = u.updated_by ORDER BY (x.companyid = u.companyid) DESC, x.companyid LIMIT 1), u.updated_by) AS updated_by
               FROM user01t u
               WHERE u.companyid = %s
               ORDER BY length(u.usercode), u.usercode""",   # 사용자 코드 순 (001 … 999, 1000 …)
            (companyid,),
        )
        items = [dict(row) for row in cursor.fetchall()]
        return {
            "company": dict(company),
            "active_users": counts["active_users"],
            "total_users": counts["total_users"],
            "items": items,
        }


def _lock_active_company(cursor, companyid: str):
    cursor.execute(
        """SELECT companyname, company_status, licensed_seats
           FROM company01t WHERE companyid = %s FOR UPDATE""",
        (companyid,),
    )
    company = cursor.fetchone()
    if not company:
        raise LookupError("고객사를 찾을 수 없습니다.")
    companyname = company["companyname"]
    company_status = company["company_status"]
    licensed_seats = company["licensed_seats"]
    if str(company_status or "").upper() != "ACTIVE":
        raise ValueError("이용 중인 고객사에서만 계정을 등록하거나 사용 상태로 바꿀 수 있습니다.")
    return companyname, int(licensed_seats or 0)


SITE_ACCOUNT_PASSWORD_MESSAGE = "사업장 계정의 비밀번호는 로그인하는 고객사의 계정에서 바꿔 주세요."


def _site_link_home(cursor, companyid: str, email: str) -> dict | None:
    """이 이메일의 로그인 계정이 같은 법인 그룹의 다른 고객사에 있으면 그 계정 (사업장 계정으로 추가할 수 있음). 모스코(001)에는 안 됨."""
    if companyid == "001":
        return None
    cursor.execute(
        """SELECT u.companyid, u.email, c.companyname, UPPER(COALESCE(u.authority, 'USER')) AS authority, u.username
           FROM user01t u
           JOIN company01t c ON c.companyid = u.companyid
           JOIN company01t t ON t.companyid = %s
           WHERE LOWER(u.email) = LOWER(%s) AND u.home_companyid IS NULL AND u.companyid <> t.companyid
             AND t.company_group IS NOT NULL AND c.company_group = t.company_group
           LIMIT 1""",
        (companyid, email),
    )
    row = cursor.fetchone()
    if not row:
        return None
    home = dict(row)
    # MASTER 는 모스코 계정만 (사업장 계정으로 추가해도 유지). 고객사의 예전 MASTER 는 고객사 관리자로 복사한다 (12/12)
    if home["authority"] == "MASTER" and home["companyid"] != "001":
        home["authority"] = "SUBMASTER"
    return home


def check_new_email(companyid: str, email: str) -> dict:
    """새 계정 화면에서 이메일을 넣었을 때 어떻게 등록될지 미리 알려 준다 (저장 규칙은 create_user 와 같다).
    new = 새 로그인 계정(비밀번호 필요) · site = 같은 법인 그룹 로그인 계정 → 사업장 계정(비밀번호 없음, 이름 · 권한은 원래 계정 것)
    exists = 이 고객사에 이미 있음 · taken = 다른 곳에서 쓰는 이메일(어느 회사인지는 알려 주지 않는다)"""
    email = str(email or "").strip()
    with _connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute("SELECT 1 FROM user01t WHERE companyid = %s AND LOWER(email) = LOWER(%s) LIMIT 1", (companyid, email))
        if cursor.fetchone():
            return {"status": "exists"}
        cursor.execute("SELECT 1 FROM user01t WHERE LOWER(email) = LOWER(%s) AND home_companyid IS NULL LIMIT 1", (email,))
        if not cursor.fetchone():
            return {"status": "new"}
        home = _site_link_home(cursor, companyid, email)
        if not home:
            return {"status": "taken"}
        return {"status": "site", "home_companyid": home["companyid"], "home_companyname": home["companyname"],
                "username": home["username"] or "", "authority": home["authority"]}


def _has_site_accounts(cursor, companyid: str, email: str) -> bool:
    cursor.execute("SELECT 1 FROM user01t WHERE home_companyid = %s AND LOWER(email) = LOWER(%s) LIMIT 1", (companyid, email))
    return cursor.fetchone() is not None


def create_user(
    data: UserCreateInput,
    *,
    created_by: str = "",
):
    with _connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        _companyname, licensed_seats = _lock_active_company(cursor, data.companyid)

        # 로그인 이메일은 시스템 전체에서 하나 (0032). 같은 법인 그룹 다른 고객사의 로그인 계정 이메일이면
        # 이 고객사의 사업장 계정으로 추가한다 (비밀번호 없음 · 권한과 메뉴는 이 고객사에서 따로 — 0033).
        # Serialize registrations for the same email, including across different companies.
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(LOWER(%s), 0))", (data.email,))
        cursor.execute(
            """SELECT 1 FROM user01t WHERE LOWER(email) = LOWER(%s) AND (home_companyid IS NULL OR companyid = %s) LIMIT 1""",
            (data.email, data.companyid),
        )
        home = None
        if cursor.fetchone():
            home = _site_link_home(cursor, data.companyid, data.email)
            cursor.execute("SELECT 1 FROM user01t WHERE companyid = %s AND LOWER(email) = LOWER(%s)", (data.companyid, data.email))
            if not home or cursor.fetchone():
                raise ValueError("이미 등록된 이메일입니다.")
        elif not data.password:
            raise ValueError("비밀번호를 입력해 주세요.")
        # 사업장 계정은 로그인 계정의 권한 등급 · 메뉴를 복사해 시작한다 (이후는 이 사업장에서 고친다)
        authority = home["authority"] if home else data.authority
        if not home:
            _validate_authority_company(data.companyid, authority)

        cursor.execute(
            """SELECT COUNT(*)::integer AS active_users FROM user01t
               WHERE companyid = %s AND UPPER(COALESCE(useyn, 'N')) = 'Y'""",
            (data.companyid,),
        )
        active_users = cursor.fetchone()["active_users"]
        if active_users >= licensed_seats:
            raise ValueError(f"라이선스 {licensed_seats}개를 모두 사용 중입니다.")

        # 사용자 코드: 회사별 001, 002, … (회사 행을 위에서 FOR UPDATE 로 잠가 같은 회사 등록이 겹치지 않는다)
        cursor.execute(
            """SELECT lpad((COALESCE(MAX(usercode::integer), 0) + 1)::text, 3, '0') AS next_code
               FROM user01t WHERE companyid = %s AND usercode ~ '^[0-9]+$'""",
            (data.companyid,),
        )
        usercode = cursor.fetchone()["next_code"]
        cursor.execute(
            """INSERT INTO user01t
               (companyid, usercode, username, email, password, authority, useyn, home_companyid, created_by)
               VALUES (%s, %s, %s, %s, %s, %s, 'Y', %s, %s)
               RETURNING companyid, usercode, username, email, team, authority, useyn, home_companyid""",
            (data.companyid, usercode, data.username,
             home["email"] if home else data.email,                      # 사업장 계정은 로그인 계정과 같은 이메일 그대로
             None if home else hash_password(data.password), authority,
             home["companyid"] if home else None, created_by or None),
        )
        created_user = dict(cursor.fetchone())
        if home:
            created_user["home_companyname"] = home["companyname"]
            # 업무(COMPANY) 메뉴만 복사 (모스코 전용 메뉴는 사업장에서 쓰지 않는다)
            cursor.execute(
                """INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
                   SELECT %s, %s, p.menuid, 'Y', %s
                   FROM usermenupermission01t p
                   JOIN menucatalog01t m ON m.menuid = p.menuid AND m.access_scope = 'COMPANY'
                   WHERE p.companyid = %s AND LOWER(p.useremail) = LOWER(%s) AND UPPER(COALESCE(p.useyn, 'N')) = 'Y'
                   ON CONFLICT (companyid, useremail, menuid) DO NOTHING""",
                (data.companyid, created_user["email"], created_by or None, home["companyid"], home["email"]),
            )
        # 새 계정은 업무 메뉴 권한 없이 시작한다 (최소 권한). 관리자가 메뉴권한관리에서 필요한 메뉴만 부여한다.
        # 단, 고객사 관리자(SUBMASTER)는 기본 관리 메뉴(메뉴권한관리 · 계정관리)를 켜고 시작한다.
        if authority == "SUBMASTER":
            _grant_admin_menus(cursor, data.companyid, created_user["email"], created_by)
        # 계정을 지우면 메뉴 권한도 FK(ON DELETE CASCADE)로 함께 지워져, 같은 이메일로 다시 만들어도 예전 권한이 살아나지 않는다.
        return created_user


# 고객사 관리자(SUBMASTER)로 만들거나 올릴 때 켜 두는 기본 관리 메뉴. 실제 접근은 권한으로 정해지지만(security.company_menuids)
# '메뉴권한관리를 가진 사람에게 새 메뉴를 켜 주는' 마이그레이션들이 관리자를 찾을 수 있게 행도 맞춰 둔다.
SUBMASTER_DEFAULT_MENUS = ("USER_MENU_PERMISSION", "COMPANY_USER_MANAGEMENT")


def _grant_admin_menus(cursor, companyid: str, email: str, actor: str | None) -> None:
    """기본 관리 메뉴를 켠다. 이미 켜진 메뉴는 그대로 두고(수정일자 · 수정자 유지), 꺼져 있던 메뉴만 다시 켠다."""
    for menuid in SUBMASTER_DEFAULT_MENUS:
        cursor.execute(
            """INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
               VALUES (%s, %s, %s, 'Y', %s)
               ON CONFLICT (companyid, useremail, menuid) DO UPDATE
               SET useyn = 'Y', updatedby = EXCLUDED.createdby, updatedat = CURRENT_TIMESTAMP
               WHERE UPPER(COALESCE(usermenupermission01t.useyn, 'N')) <> 'Y'""",
            (companyid, email, menuid, actor or None),
        )


class ApproverDeactivationWarning(Exception):
    """결재자로 지정된 계정을 사용중지하려 할 때: 화면이 확인 창을 띄우고, 확인하면 confirm_approver_deactivate=True 로 다시 보낸다."""

    def __init__(self, impacts: dict):
        super().__init__(impacts["message"])
        self.impacts = impacts


TARGET_NAMES = {"CUSTOMER": "거래처등록", "INBOUND": "매입등록", "INBOUND_RETURN": "매입반품", "OUTBOUND": "매출등록",
                "OUTBOUND_RETURN": "매출반품", "RECEIPT_PAYMENT": "수금/지급등록"}


def deactivation_impacts(cursor, companyid: str, email: str) -> dict:
    """이 계정을 사용중지하면 생기는 일 (dict 커서). items = 화면에 줄로 보일 내용, blocking = 저장 · 신청이 막히는 곳.
      · 통제 결재선: 사용중지된 결재자가 있으면 그 대상 저장이 막힌다 (건너뛰지 않음 — Approval._request_steps).
        통제가 켜진 대상이면 blocking, 꺼져 있으면 켤 때 막힌다는 안내만.
      · 전자결재 양식 결재선: 그 양식 신청이 막힌다 (EApproval.submit) → blocking
      · 진행 중인 통제 요청 · 전자결재 문서에서 이 사람 차례가 남아 있으면 '결재 멈춤' (관리자가 결재자를 바꿔야 진행)"""
    cursor.execute(
        """SELECT l.target,
                  EXISTS (SELECT 1 FROM control_policy01t p
                           WHERE p.companyid = l.companyid AND 'Y' IN (p.on_create, p.on_update, p.on_delete)
                             AND (p.target = l.target OR (p.target = 'CREDIT' AND l.target = 'OUTBOUND'))) AS control_on
           FROM control_line01t l
           WHERE l.companyid = %(c)s AND LOWER(l.approver) = LOWER(%(e)s) ORDER BY l.target""",
        {"c": companyid, "e": email},
    )
    lines = cursor.fetchall()
    blocking = [TARGET_NAMES.get(r["target"], r["target"]) for r in lines if r["control_on"]]
    idle = [TARGET_NAMES.get(r["target"], r["target"]) for r in lines if not r["control_on"]]
    cursor.execute(
        """SELECT
             (SELECT COUNT(*) FROM approval_request01t q
               WHERE q.companyid = %(c)s AND q.status = 'PENDING'
                 AND EXISTS (SELECT 1 FROM jsonb_array_elements(COALESCE(q.steps, '[]'::jsonb)) st
                              WHERE LOWER(st->>'approver') = LOWER(%(e)s) AND st->>'status' = 'WAIT')) AS control_wait,
             (SELECT COUNT(*) FROM eappr_step01t s JOIN eappr_doc01t d ON d.companyid = s.companyid AND d.docno = s.docno
               WHERE s.companyid = %(c)s AND LOWER(s.approver) = LOWER(%(e)s) AND s.status = 'WAIT' AND d.status = 'PENDING') AS eappr_wait,
             (SELECT STRING_AGG(DISTINCT COALESCE(f.formname, l.formcode), ', ')
                FROM eappr_line01t l LEFT JOIN eappr_form01t f ON f.companyid = l.companyid AND f.formcode = l.formcode
               WHERE l.companyid = %(c)s AND LOWER(l.approver) = LOWER(%(e)s)) AS eappr_forms""",
        {"c": companyid, "e": email},
    )
    refs = cursor.fetchone()
    items = []
    if blocking:
        items.append(f"통제 결재선({' · '.join(blocking)})에 있어, 사용중지하면 그 대상의 저장이 막힙니다.")
    if idle:
        items.append(f"꺼져 있는 통제 결재선({' · '.join(idle)})에도 있습니다. 통제를 켜면 저장이 막힙니다.")
    if refs["eappr_forms"]:
        blocking.append(f"전자결재({refs['eappr_forms']})")
        items.append(f"전자결재 양식 결재선({refs['eappr_forms']})에 있어, 사용중지하면 그 양식의 신청이 막힙니다.")
    if refs["control_wait"]:
        items.append(f"승인 대기 중인 통제 요청 {refs['control_wait']}건이 이 직원 차례에서 멈춥니다. 결재자를 바꿔야 진행됩니다.")
    if refs["eappr_wait"]:
        items.append(f"결재 대기 중인 전자결재 문서 {refs['eappr_wait']}건이 이 직원 차례에서 멈춥니다. 결재자를 바꿔야 진행됩니다.")
    message = "이 직원은 결재자로 지정되어 있습니다. 사용중지하기 전에 결재설정에서 결재선을 바꿔 주세요."
    # 퇴직 확인창용 한 줄 요약 (예: "통제 매입등록 · 대기 통제 1건 · 대기 결재 1건")
    brief = [f"통제 {' · '.join(TARGET_NAMES.get(r['target'], r['target']) for r in lines)}" if lines else "",
             f"전자결재 {refs['eappr_forms']}" if refs["eappr_forms"] else "",
             f"대기 통제 {refs['control_wait']}건" if refs["control_wait"] else "",
             f"대기 결재 {refs['eappr_wait']}건" if refs["eappr_wait"] else ""]
    waits = " · ".join(x for x in (f"대기 통제 {refs['control_wait']}건" if refs["control_wait"] else "",
                                  f"대기 결재 {refs['eappr_wait']}건" if refs["eappr_wait"] else "") if x)
    short = [line for line in (f"저장 · 신청이 막힘: {' · '.join(blocking)}" if blocking else "",
                               f"통제 켜면 막힘: {' · '.join(idle)}" if idle else "",
                               f"결재 멈춤: {waits}" if waits else "") if line]
    return {"code": "APPROVER_DEACTIVATE", "message": message, "items": items, "blocking": blocking,
            "brief": " · ".join(b for b in brief if b), "short": short}


def update_user(data: UserUpdateInput, *, actor: dict | None = None, actor_email: str | None = None):
    # `actor` (SUBMASTER only) drives permission checks; `actor_email` is recorded as 수정자 for every editor.
    with _connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            "SELECT company_status, licensed_seats FROM company01t WHERE companyid = %s FOR UPDATE",
            (data.companyid,),
        )
        company = cursor.fetchone()
        if not company:
            raise LookupError("고객사를 찾을 수 없습니다.")

        cursor.execute(
            """SELECT useyn, authority, home_companyid FROM user01t
               WHERE companyid = %s AND LOWER(email) = LOWER(%s) FOR UPDATE""",
            (data.companyid, data.original_email),
        )
        current = cursor.fetchone()
        if not current:
            raise LookupError("사용자 계정을 찾을 수 없습니다.")
        email_changed = data.email.strip().lower() != data.original_email.strip().lower()
        if current["home_companyid"]:   # 사업장 계정: 이메일 · 비밀번호는 원래(로그인) 계정 것
            if email_changed:
                raise ValueError("사업장 계정의 이메일은 바꿀 수 없습니다.")
            if data.password:
                raise ValueError(SITE_ACCOUNT_PASSWORD_MESSAGE)
            # 사업장 계정의 MASTER 는 모스코(001) 로그인 계정을 추가한 경우에만 (다른 회사 직원을 플랫폼 관리자로 올리지 않는다)
            if data.authority == "MASTER" and current["home_companyid"] != "001":
                raise ValueError("플랫폼 관리자 권한은 모스코 계정에만 줄 수 있습니다.")

        current_useyn = str(current["useyn"] or "N").upper()
        current_authority = str(current["authority"] or "USER").upper()
        if actor:   # 모스코 MASTER 가 아닌 관리자
            actor_companyid = str(actor.get("companyid") or "")
            if actor_companyid != "001" and data.companyid != actor_companyid:
                raise PermissionError("자기 회사 계정만 수정할 수 있습니다.")
            if current_authority not in {"USER", "SUBMASTER"}:
                raise PermissionError("플랫폼 관리자 계정은 수정할 수 없습니다.")
            if data.authority not in {"USER", "SUBMASTER"}:
                raise PermissionError("고객사 관리자는 일반 사용자 · 고객사 관리자 권한만 줄 수 있습니다.")
            actor_login = str(actor.get("email") or "").strip().lower()
            is_self = data.companyid == actor_companyid and data.original_email.strip().lower() == actor_login
            # 권한 상승 방지: 자기 권한은 스스로 바꾸지 못한다
            if is_self and data.authority != current_authority:
                raise PermissionError("자기 계정의 권한은 직접 바꿀 수 없습니다.")
            # 계정 탈취 방지: 남의 비밀번호는 같은 고객사(모스코 제외)의 관리자만 바꿀 수 있다.
            # 다른 회사 계정 · 모스코(001) 직원 계정의 비밀번호는 모스코 최종관리자(MASTER)만 바꾼다.
            if data.password and not is_self and (data.companyid != actor_companyid or actor_companyid == "001"):
                raise PermissionError("이 계정의 비밀번호는 모스코 플랫폼 관리자만 바꿀 수 있습니다.")
        if not current["home_companyid"]:
            _validate_authority_company(data.companyid, data.authority)
        next_useyn = data.useyn
        # 고객사의 마지막 남은 활성 관리자를 일반 사용자로 내리거나 중지하면 그 회사를 관리할 사람이 없어진다.
        # 관리자 = 고객사 관리자 또는 (모스코 계정을 추가한) 사업장 플랫폼 관리자 → 둘 사이 승격 · 강등은 막지 않는다
        if (data.companyid != "001" and current_authority in COMPANY_ADMIN_AUTHORITIES and current_useyn == "Y"
                and (data.authority not in COMPANY_ADMIN_AUTHORITIES or next_useyn != "Y")
                and _other_active_company_admins(cursor, data.companyid, data.original_email) == 0):
            raise ValueError(LAST_COMPANY_ADMIN_MESSAGE)
        if data.companyid == "001" and current_authority == "MASTER" and (data.authority != "MASTER" or next_useyn != "Y"):
            cursor.execute(
                """SELECT COUNT(*)::integer AS master_count FROM user01t
                   WHERE companyid = '001' AND UPPER(COALESCE(authority, '')) = 'MASTER'
                     AND UPPER(COALESCE(useyn, 'N')) = 'Y'
                     AND LOWER(email) <> LOWER(%s)""",
                (data.original_email,),
            )
            if cursor.fetchone()["master_count"] == 0:
                raise ValueError(LAST_PLATFORM_ADMIN_MESSAGE)
        if next_useyn == "Y" and current_useyn != "Y":
            cursor.execute("SELECT retiredate FROM user01t WHERE companyid = %s AND LOWER(email) = LOWER(%s)",
                           (data.companyid, data.original_email))
            retired = cursor.fetchone()["retiredate"]
            if retired:
                raise ValueError(f"퇴사일({retired.isoformat()})이 등록된 계정이라 사용으로 바꿀 수 없습니다. "
                                 "인사기록부에서 퇴사일을 지운 뒤 다시 시도해 주세요.")
            if str(company["company_status"] or "").upper() != "ACTIVE":
                raise ValueError("이용 중인 고객사에서만 계정을 사용 상태로 바꿀 수 있습니다.")
            cursor.execute(
                """SELECT COUNT(*)::integer AS active_users FROM user01t
                   WHERE companyid = %s AND UPPER(COALESCE(useyn, 'N')) = 'Y'""",
                (data.companyid,),
            )
            active_users = cursor.fetchone()["active_users"]
            if active_users >= int(company["licensed_seats"] or 0):
                raise ValueError(f"라이선스 {int(company['licensed_seats'] or 0)}개를 모두 사용 중입니다.")
        # 결재자 사용중지 경고: 결재선 · 대기 중인 결재가 있으면 먼저 알리고, 확인(confirm_approver_deactivate)해야 진행
        if current_useyn == "Y" and next_useyn != "Y" and not data.confirm_approver_deactivate:
            impacts = deactivation_impacts(cursor, data.companyid, data.original_email)
            if impacts["items"]:
                raise ApproverDeactivationWarning(impacts)

        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(LOWER(%s), 0))", (data.email,))
        if email_changed:
            # 이메일은 시스템 전체에서 하나: 다른 계정(어느 회사든, 사업장 계정 포함)과 겹치면 막는다
            cursor.execute("SELECT 1 FROM user01t WHERE LOWER(email) = LOWER(%s) LIMIT 1", (data.email,))
            if cursor.fetchone():
                raise ValueError("이미 등록된 이메일입니다.")
            if _has_site_accounts(cursor, data.companyid, data.original_email):
                raise ValueError("다른 고객사에 사업장 계정이 있어 이메일을 바꿀 수 없으니, 사업장 계정을 먼저 지운 뒤 바꿔 주세요.")
        # 결재자의 이메일(로그인 ID)을 바꾸면 결재선 · 대기 중인 결재가 옛 이메일을 가리켜 멈추고 통제가 꺼진다 → 막는다
        if data.email.strip().lower() != data.original_email.strip().lower():
            approver_refs = _approver_references(cursor, data.companyid, data.original_email)
            if approver_refs:
                raise ValueError(f"이 계정은 {' · '.join(approver_refs)}의 결재자로 지정되어 있어 이메일을 바꿀 수 없습니다. "
                                 "결재자를 먼저 바꾸거나 결재선에서 뺀 뒤 바꿔 주세요.")

        if data.password:
            cursor.execute(
                """UPDATE user01t
                   SET username = %s, email = %s, authority = %s, useyn = %s, password = %s,
                       session_id = NULL,   -- 비밀번호가 바뀌면 기존 접속(토큰)을 모두 끊는다
                       updatedat = CURRENT_TIMESTAMP, updated_by = %s
                   WHERE companyid = %s AND LOWER(email) = LOWER(%s)
                   RETURNING companyid, usercode, username, email, team, authority, useyn""",
                (data.username, data.email, data.authority, next_useyn, hash_password(data.password),
                 actor_email or None, data.companyid, data.original_email),
            )
        else:
            cursor.execute(
                """UPDATE user01t
                   SET username = %s, email = %s, authority = %s, useyn = %s,
                       session_id = CASE WHEN %s = 'Y' THEN session_id END,   -- 사용 중지하면 접속을 끊는다
                       updatedat = CURRENT_TIMESTAMP, updated_by = %s
                   WHERE companyid = %s AND LOWER(email) = LOWER(%s)
                   RETURNING companyid, usercode, username, email, team, authority, useyn""",
                (data.username, data.email, data.authority, next_useyn, next_useyn, actor_email or None,
                 data.companyid, data.original_email),
            )
        updated_user = dict(cursor.fetchone())
        if data.email.strip().lower() != data.original_email.strip().lower():
            _carry_user_email(cursor, data.companyid, data.original_email, updated_user["email"])
        # 고객사 관리자(SUBMASTER)로 올리면 기본 관리 메뉴(메뉴권한관리 · 계정관리)를 켠다
        if data.authority == "SUBMASTER" and current_authority != "SUBMASTER":
            _grant_admin_menus(cursor, data.companyid, data.email, actor_email)
        return updated_user


# 이메일(로그인 ID)로 '그 사람 것'을 가리키는 업무 기록: 이메일을 바꾸면 같이 옮긴다 (usermenupermission01t 은 FK ON UPDATE CASCADE).
# access_log01t · 각 테이블의 created_by/updated_by 감사 칸은 '그때 누가 했는지' 이력이라 옮기지 않는다
# (단, 결재 문서 · 통제 요청의 created_by 는 신청자 = 소유자로 쓰이므로 옮긴다).
_OWNED_BY_EMAIL = (
    ("pay_slip01t", "useremail", "급여"),
    ("eappr_leave01t", "useremail", "연차 발생일수"),
    ("eappr_doc01t", "created_by", "전자결재 문서"),
    ("eappr_step01t", "approver", None),
    ("approval_request01t", "created_by", "통제 승인요청"),
    ("usermenufavorite01t", "useremail", None),
    ("aiorder01t", "useremail", None),
    ("aiorderanalysis01t", "useremail", None),
    ("aichatusage01t", "user_email", None),
)


def _carry_user_email(cursor, companyid: str, old: str, new: str) -> None:
    """계정 이메일 변경을 업무 기록에 반영한다 (같은 트랜잭션). 새 이메일로 남은 기록(예전에 지운 계정)이 있으면 섞이지 않게 막는다."""
    for table, column, label in _OWNED_BY_EMAIL:
        if label:
            cursor.execute(f"SELECT COUNT(*) AS n FROM {table} WHERE companyid = %s AND LOWER({column}) = LOWER(%s)", (companyid, new))
            if cursor.fetchone()["n"]:
                raise ValueError(f"{new}에는 이전 계정의 {label} 기록이 남아 있어 이 이메일로 바꿀 수 없습니다. "
                                 "다른 이메일을 입력해 주세요.")
    for table, column, _label in _OWNED_BY_EMAIL:
        cursor.execute(f"UPDATE {table} SET {column} = %s WHERE companyid = %s AND LOWER({column}) = LOWER(%s)", (new, companyid, old))
    # 통제 요청 결재 이력(steps jsonb)의 결재자 이메일 (진행 중인 결재자는 이메일 변경 자체가 막혀 있음 — 끝난 이력만)
    cursor.execute(
        """UPDATE approval_request01t q
              SET steps = (SELECT jsonb_agg(CASE WHEN LOWER(st->>'approver') = LOWER(%(old)s)
                                                 THEN jsonb_set(st, '{approver}', to_jsonb(%(new)s::text)) ELSE st END ORDER BY ord)
                             FROM jsonb_array_elements(q.steps) WITH ORDINALITY AS e(st, ord))
            WHERE q.companyid = %(c)s AND jsonb_typeof(q.steps) = 'array'
              AND EXISTS (SELECT 1 FROM jsonb_array_elements(q.steps) st WHERE LOWER(st->>'approver') = LOWER(%(old)s))""",
        {"c": companyid, "old": old, "new": new},
    )


def _work_records(cursor, companyid: str, email: str) -> list[str]:
    """계정에 딸린 업무 기록 (있으면 계정을 지우지 않는다 — 같은 이메일로 새 계정을 만들면 그 사람에게 붙기 때문)."""
    found = []
    for table, column, label in _OWNED_BY_EMAIL:
        if not label:
            continue
        cursor.execute(f"SELECT COUNT(*) AS n FROM {table} WHERE companyid = %s AND LOWER({column}) = LOWER(%s)", (companyid, email))
        count = cursor.fetchone()["n"]
        if count:
            found.append(f"{label} {count:,}건")
    return found


def _approver_references(cursor, companyid: str, email: str) -> list[str]:
    """이 계정이 결재자로 걸려 있는 곳 (삭제 · 이메일 변경을 막는 기준). dict 커서용."""
    cursor.execute(
        """SELECT
             (SELECT COUNT(*) FROM eappr_step01t s JOIN eappr_doc01t d ON d.companyid = s.companyid AND d.docno = s.docno
               WHERE s.companyid = %(c)s AND LOWER(s.approver) = LOWER(%(e)s) AND s.status = 'WAIT' AND d.status = 'PENDING') AS eappr_wait,
             (SELECT COUNT(*) FROM approval_request01t q
               WHERE q.companyid = %(c)s AND q.status = 'PENDING'
                 AND EXISTS (SELECT 1 FROM jsonb_array_elements(COALESCE(q.steps, '[]'::jsonb)) st
                              WHERE LOWER(st->>'approver') = LOWER(%(e)s) AND st->>'status' = 'WAIT')) AS control_wait,
             (SELECT COUNT(*) FROM eappr_line01t WHERE companyid = %(c)s AND LOWER(approver) = LOWER(%(e)s)) AS eappr_line,
             (SELECT COUNT(*) FROM control_line01t WHERE companyid = %(c)s AND LOWER(approver) = LOWER(%(e)s)) AS control_line""",
        {"c": companyid, "e": email},
    )
    refs = cursor.fetchone()
    reasons = [label for key, label in (("eappr_wait", "결재 대기 중인 전자결재 문서"), ("control_wait", "승인 대기 중인 통제 요청"),
                                        ("eappr_line", "전자결재 양식 결재선"), ("control_line", "승인 통제 결재선"))
               if refs[key]]
    return reasons


def delete_user(companyid: str, email: str, *, actor: dict | None = None):
    # 다른 회사 계정은 무엇을 조회하기 전에 거절한다 (계정이 있는지 · 이름이 응답으로 드러나지 않고, 남의 행을 잠그지도 않게)
    if actor and str(actor.get("companyid") or "") != "001" and companyid != str(actor.get("companyid") or ""):
        raise PermissionError("다른 회사 계정은 삭제할 수 없습니다.")
    with _connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            "SELECT company_status FROM company01t WHERE companyid = %s FOR UPDATE",
            (companyid,),
        )
        if not cursor.fetchone():
            raise LookupError("고객사를 찾을 수 없습니다.")

        cursor.execute(
            """SELECT username, authority, useyn, home_companyid FROM user01t
               WHERE companyid = %s AND LOWER(email) = LOWER(%s) FOR UPDATE""",
            (companyid, email),
        )
        target = cursor.fetchone()
        if not target:
            raise LookupError("삭제할 사용자 계정을 찾을 수 없습니다.")
        if not target["home_companyid"] and _has_site_accounts(cursor, companyid, email):
            raise ValueError(f"{target['username'] or email} 계정은 다른 고객사에 사업장 계정이 있으니, 사업장 계정을 먼저 지우거나 사용중지로 바꿔 주세요.")

        if actor:   # 모스코 MASTER 가 아닌 관리자
            actor_email = str(actor.get("email") or "").strip().lower()
            if email.strip().lower() == actor_email:
                raise PermissionError("자기 계정은 삭제할 수 없습니다.")
            if str(target["authority"] or "USER").upper() not in {"USER", "SUBMASTER"}:
                raise PermissionError("플랫폼 관리자 계정은 삭제할 수 없습니다.")

        if (
            companyid == "001"
            and str(target["authority"] or "").upper() == "MASTER"
            and str(target["useyn"] or "N").upper() == "Y"
        ):
            cursor.execute(
                """SELECT COUNT(*)::integer AS master_count FROM user01t
                   WHERE companyid = '001' AND UPPER(COALESCE(authority, '')) = 'MASTER'
                     AND UPPER(COALESCE(useyn, 'N')) = 'Y'
                     AND LOWER(email) <> LOWER(%s)""",
                (email,),
            )
            if cursor.fetchone()["master_count"] == 0:
                raise ValueError(LAST_PLATFORM_ADMIN_MESSAGE)

        if (
            companyid != "001"
            and str(target["authority"] or "").upper() in COMPANY_ADMIN_AUTHORITIES
            and str(target["useyn"] or "N").upper() == "Y"
            and _other_active_company_admins(cursor, companyid, email) == 0
        ):
            raise ValueError(LAST_COMPANY_ADMIN_MESSAGE)

        # 결재자로 걸려 있는 계정은 지우지 않는다: 지우면 결재 중인 문서 · 요청이 멈추고(처리할 사람이 없음),
        # 결재선에 지운 계정이 남아 그 양식 · 대상의 새 신청이 실패한다. 결재자를 먼저 바꾸거나 결재선에서 빼야 한다.
        # (사용중지는 되돌릴 수 있어 막지 않는다 — 사용중지된 결재자는 결재선에서 건너뛰거나 관리자가 교체한다)
        reasons = _approver_references(cursor, companyid, email)
        if reasons:
            raise ValueError(f"{target['username'] or email} 계정은 {' · '.join(reasons)}의 결재자로 지정되어 있어 삭제할 수 없습니다. "
                             "결재선에서 먼저 뺀 뒤 삭제해 주세요.")
        # 업무 기록(급여 · 연차 · 결재 문서)이 있는 계정은 지우지 않는다: 기록은 이메일로 연결돼 있어,
        # 같은 이메일로 새 계정을 만들면 지운 직원의 급여 · 연차가 새 사람에게 보인다 → 사용중지로 처리
        records = _work_records(cursor, companyid, email)
        if records:
            raise ValueError(f"{target['username'] or email} 계정은 업무 기록({', '.join(records)})이 있어 삭제할 수 없습니다. "
                             "사용중지로 바꿔 주세요.")

        cursor.execute(
            "DELETE FROM user01t WHERE companyid = %s AND LOWER(email) = LOWER(%s)",
            (companyid, email),
        )
        return {"companyid": companyid, "username": target["username"], "email": email}
