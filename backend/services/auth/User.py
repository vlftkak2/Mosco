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
    password: str = Field(min_length=1, max_length=128)
    authority: str = "USER"

    @field_validator("companyid", "companyname", "username", "email", mode="before")
    @classmethod
    def strip_text(cls, value):
        return str(value or "").strip()

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        return validate_new_password(value)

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
            raise ValueError("\uad8c\ud55c\uc740 USER, SUBMASTER \ub610\ub294 MASTER\ub85c \uc124\uc815\ud574 \uc8fc\uc138\uc694.")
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
            raise ValueError("\uad8c\ud55c\uc740 USER, SUBMASTER \ub610\ub294 MASTER\ub85c \uc124\uc815\ud574 \uc8fc\uc138\uc694.")
        return value

    @field_validator("useyn")
    @classmethod
    def validate_useyn(cls, value: str) -> str:
        value = str(value or "").strip().upper()
        if value not in {"Y", "N"}:
            raise ValueError("사용 여부는 Y 또는 N이어야 합니다.")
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
        raise ValueError("\ud50c\ub7ab\ud3fc MASTER \uad8c\ud55c\uc740 \uace0\uac1d\uc0ac\ucf54\ub4dc 001\uc5d0\ub9cc \uc9c0\uc815\ud560 \uc218 \uc788\uc2b5\ub2c8\ub2e4.")
    if authority == "SUBMASTER" and companyid == "001":
        raise ValueError("SUBMASTER \uad8c\ud55c\uc740 \uace0\uac1d\uc0ac \uacc4\uc815\uc5d0\ub9cc \uc9c0\uc815\ud560 \uc218 \uc788\uc2b5\ub2c8\ub2e4.")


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
            """SELECT companyid, companyname, company_status, licensed_seats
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
                      u.createdat, u.updatedat,
                      COALESCE((SELECT x.username FROM user01t x WHERE x.email = u.created_by LIMIT 1), u.created_by) AS created_by,
                      COALESCE((SELECT x.username FROM user01t x WHERE x.email = u.updated_by LIMIT 1), u.updated_by) AS updated_by
               FROM user01t u
               WHERE u.companyid = %s
               ORDER BY length(u.usercode), u.usercode""",   # 사용자 코드 순 (001 … 999, 1000 …)
            (companyid,),
        )
        return {
            "company": dict(company),
            "active_users": counts["active_users"],
            "total_users": counts["total_users"],
            "items": [dict(row) for row in cursor.fetchall()],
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
        raise ValueError("이용 상태가 ACTIVE인 고객사에만 계정을 등록하거나 활성화할 수 있습니다.")
    return companyname, int(licensed_seats or 0)


def create_user(
    data: UserCreateInput,
    *,
    created_by: str = "",
):
    _validate_authority_company(data.companyid, data.authority)
    with _connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        _companyname, licensed_seats = _lock_active_company(cursor, data.companyid)

        # Serialize registrations for the same email, including across different companies.
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(LOWER(%s), 0))", (data.email,))
        cursor.execute(
            """SELECT 1 FROM user01t WHERE LOWER(email) = LOWER(%s) LIMIT 1""",
            (data.email,),
        )
        if cursor.fetchone():
            raise ValueError("이미 등록된 이메일입니다.")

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
               (companyid, usercode, username, email, password, authority, useyn, created_by)
               VALUES (%s, %s, %s, %s, %s, %s, 'Y', %s)
               RETURNING companyid, usercode, username, email, team, authority, useyn""",
            (data.companyid, usercode, data.username, data.email, hash_password(data.password), data.authority,
             created_by or None),
        )
        created_user = dict(cursor.fetchone())
        # 새 계정은 업무 메뉴 권한 없이 시작한다 (최소 권한). 관리자가 메뉴권한관리에서 필요한 메뉴만 부여한다.
        # 단, 고객사 관리자(SUBMASTER)는 기본 관리 메뉴(메뉴권한관리 · 계정관리)를 켜고 시작한다.
        if data.authority == "SUBMASTER":
            _grant_admin_menus(cursor, data.companyid, data.email, created_by)
        # 계정을 지우면 메뉴 권한도 FK(ON DELETE CASCADE)로 함께 지워져, 같은 이메일로 다시 만들어도 예전 권한이 살아나지 않는다.
        return created_user


# 고객사 관리자(SUBMASTER)로 만들거나 올릴 때 자동으로 켜는 기본 관리 메뉴. 나머지 메뉴는 그 관리자가 메뉴권한관리에서 직접 켠다.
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


def _active_menuids(cursor, companyid: str, email: str) -> set:
    """로그인했을 때 실제로 쓸 수 있는 메뉴 (security._load_auth_snapshot 과 같은 조건)."""
    cursor.execute(
        """SELECT DISTINCT m.menuid
             FROM usermenupermission01t p
             JOIN menucatalog01t m ON m.menuid = p.menuid
                  AND m.assignable = TRUE AND UPPER(COALESCE(m.useyn, 'N')) = 'Y'
                  AND (m.access_scope = 'COMPANY' OR (m.access_scope = 'PLATFORM' AND p.companyid = '001'))
            WHERE p.companyid = %s AND LOWER(p.useremail) = LOWER(%s) AND UPPER(COALESCE(p.useyn, 'N')) = 'Y'""",
        (companyid, email),
    )
    return {row["menuid"] if isinstance(row, dict) else row[0] for row in cursor.fetchall()}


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
        items.append(f"통제 결재선({' · '.join(blocking)})에 있어, 사용중지하면 그 대상 저장이 막힙니다 (결재선을 고칠 때까지).")
    if idle:
        items.append(f"통제 결재선({' · '.join(idle)})에도 있습니다 (지금은 통제가 꺼져 있음 — 켜면 저장이 막힙니다).")
    if refs["eappr_forms"]:
        blocking.append(f"전자결재({refs['eappr_forms']})")
        items.append(f"전자결재 양식 결재선({refs['eappr_forms']})에 있어, 사용중지하면 그 양식 신청이 막힙니다 (결재선을 고칠 때까지).")
    if refs["control_wait"]:
        items.append(f"승인 대기 중인 통제 요청 {refs['control_wait']}건이 이 직원 차례에서 멈춥니다 (관리자가 결재자를 바꿔야 진행).")
    if refs["eappr_wait"]:
        items.append(f"결재 대기 중인 전자결재 문서 {refs['eappr_wait']}건이 이 직원 차례에서 멈춥니다 (관리자가 결재자를 바꿔야 진행).")
    message = "이 직원은 결재자로 지정되어 있습니다. 사용중지하기 전에 결재·통제 설정에서 결재선을 바꾸는 것을 권장합니다."
    # 퇴직 확인창용 한 줄 요약 (예: "통제 매입등록 · 대기 통제 1건 · 대기 결재 1건")
    brief = [f"통제 {' · '.join(TARGET_NAMES.get(r['target'], r['target']) for r in lines)}" if lines else "",
             f"전자결재 {refs['eappr_forms']}" if refs["eappr_forms"] else "",
             f"대기 통제 {refs['control_wait']}건" if refs["control_wait"] else "",
             f"대기 결재 {refs['eappr_wait']}건" if refs["eappr_wait"] else ""]
    waits = " · ".join(x for x in (f"대기 통제 {refs['control_wait']}건" if refs["control_wait"] else "",
                                  f"대기 결재 {refs['eappr_wait']}건" if refs["eappr_wait"] else "") if x)
    short = [line for line in (f"저장 · 신청 막힘: {' · '.join(blocking)}" if blocking else "",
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
            """SELECT useyn, authority FROM user01t
               WHERE companyid = %s AND LOWER(email) = LOWER(%s) FOR UPDATE""",
            (data.companyid, data.original_email),
        )
        current = cursor.fetchone()
        if not current:
            raise LookupError("사용자 계정을 찾을 수 없습니다.")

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
            # 고객사 관리자(SUBMASTER) 계정을 만들거나 고치는 것은 SUBMASTER 만 한다.
            # (계정관리 메뉴만 받은 일반 사용자가 관리자 계정을 만들거나 빼앗지 못하게)
            actor_authority = str(actor.get("authority") or "USER").upper()
            if not is_self and actor_authority != "SUBMASTER" and "SUBMASTER" in {current_authority, data.authority}:
                raise PermissionError("고객사 관리자(SUBMASTER) 계정은 고객사 관리자만 만들거나 수정할 수 있습니다.")
            # 계정 탈취 방지: 남의 비밀번호는 같은 고객사(모스코 제외)의 관리자만 바꿀 수 있다.
            # 다른 회사 계정 · 모스코(001) 직원 계정의 비밀번호는 모스코 최종관리자(MASTER)만 바꾼다.
            if data.password and not is_self and (data.companyid != actor_companyid or actor_companyid == "001"):
                raise PermissionError("이 계정의 비밀번호는 모스코 최종관리자만 바꿀 수 있습니다.")
            # 나보다 메뉴 권한이 많은 계정의 비밀번호는 바꾸지 못한다 (바꾼 뒤 그 계정으로 로그인하면 권한이 늘어나므로)
            if data.password and not is_self:
                extra = _active_menuids(cursor, data.companyid, data.original_email) - set(actor.get("menuids") or ())
                if extra:
                    raise PermissionError("이 계정은 내가 갖지 않은 메뉴 권한이 있어 비밀번호를 바꿀 수 없습니다. "
                                          "그 메뉴 권한을 가진 관리자에게 요청해 주세요.")
        _validate_authority_company(data.companyid, data.authority)
        next_useyn = data.useyn
        # 고객사 관리자(SUBMASTER)가 마지막 남은 활성 관리자를 일반 사용자로 내리거나 중지하면 그 회사를 관리할 사람이 없어진다
        if (data.companyid != "001" and current_authority == "SUBMASTER" and current_useyn == "Y"
                and (data.authority != "SUBMASTER" or next_useyn != "Y")):
            cursor.execute(
                """SELECT COUNT(*)::integer AS admin_count FROM user01t
                   WHERE companyid = %s AND UPPER(COALESCE(authority, '')) = 'SUBMASTER'
                     AND UPPER(COALESCE(useyn, 'N')) = 'Y'
                     AND LOWER(email) <> LOWER(%s)""",
                (data.companyid, data.original_email),
            )
            if cursor.fetchone()["admin_count"] == 0:
                raise ValueError("고객사 관리자 계정은 최소 한 개 이상 사용 상태로 남아 있어야 합니다.")
        if data.companyid == "001" and current_authority == "MASTER" and (data.authority != "MASTER" or next_useyn != "Y"):
            cursor.execute(
                """SELECT COUNT(*)::integer AS master_count FROM user01t
                   WHERE companyid = '001' AND UPPER(COALESCE(authority, '')) = 'MASTER'
                     AND UPPER(COALESCE(useyn, 'N')) = 'Y'
                     AND LOWER(email) <> LOWER(%s)""",
                (data.original_email,),
            )
            if cursor.fetchone()["master_count"] == 0:
                raise ValueError("최종관리자 계정은 최소 한 개 이상 활성 상태로 유지해야 합니다.")
        if next_useyn == "Y" and current_useyn != "Y":
            cursor.execute("SELECT retiredate FROM user01t WHERE companyid = %s AND LOWER(email) = LOWER(%s)",
                           (data.companyid, data.original_email))
            retired = cursor.fetchone()["retiredate"]
            if retired:
                raise ValueError(f"활성화 불가: 퇴사일({retired.isoformat()})이 등록된 퇴직 계정입니다. "
                                 "인사 › 인사기록부 등록에서 퇴사일을 삭제한 뒤 사용으로 바꾸세요.")
            if str(company["company_status"] or "").upper() != "ACTIVE":
                raise ValueError("이용 상태가 ACTIVE인 고객사에서만 계정을 활성화할 수 있습니다.")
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
        cursor.execute(
            """SELECT 1 FROM user01t
               WHERE LOWER(email) = LOWER(%s)
                 AND NOT (companyid = %s AND LOWER(email) = LOWER(%s))
               LIMIT 1""",
            (data.email, data.companyid, data.original_email),
        )
        if cursor.fetchone():
            raise ValueError("이미 등록된 이메일입니다.")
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
                raise ValueError(f"{new} 로 남아 있는 {label} 기록이 있어(이전에 삭제된 계정의 기록) 이 이메일로 바꿀 수 없습니다. "
                                 "다른 이메일을 쓰거나 관리자에게 기록 정리를 요청해 주세요.")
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
    with _connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            "SELECT company_status FROM company01t WHERE companyid = %s FOR UPDATE",
            (companyid,),
        )
        if not cursor.fetchone():
            raise LookupError("고객사를 찾을 수 없습니다.")

        cursor.execute(
            """SELECT username, authority, useyn FROM user01t
               WHERE companyid = %s AND LOWER(email) = LOWER(%s) FOR UPDATE""",
            (companyid, email),
        )
        target = cursor.fetchone()
        if not target:
            raise LookupError("삭제할 사용자 계정을 찾을 수 없습니다.")

        if actor:   # 모스코 MASTER 가 아닌 관리자
            actor_companyid = str(actor.get("companyid") or "")
            actor_email = str(actor.get("email") or "").strip().lower()
            if actor_companyid != "001" and companyid != actor_companyid:
                raise PermissionError("자기 회사 계정만 삭제할 수 있습니다.")
            if email.strip().lower() == actor_email:
                raise PermissionError("자기 계정은 삭제할 수 없습니다.")
            if str(target["authority"] or "USER").upper() != "USER":
                raise PermissionError("고객사 관리자는 일반 사용자 계정만 삭제할 수 있습니다.")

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
                raise ValueError("최종관리자 계정은 최소 한 개 이상 활성 상태로 유지해야 합니다.")

        if (
            companyid != "001"
            and str(target["authority"] or "").upper() == "SUBMASTER"
            and str(target["useyn"] or "N").upper() == "Y"
        ):
            cursor.execute(
                """SELECT COUNT(*)::integer AS admin_count FROM user01t
                   WHERE companyid = %s AND UPPER(COALESCE(authority, '')) = 'SUBMASTER'
                     AND UPPER(COALESCE(useyn, 'N')) = 'Y'
                     AND LOWER(email) <> LOWER(%s)""",
                (companyid, email),
            )
            if cursor.fetchone()["admin_count"] == 0:
                raise ValueError("고객사 관리자 계정은 최소 한 개 이상 사용 상태로 남아 있어야 합니다.")

        # 결재자로 걸려 있는 계정은 지우지 않는다: 지우면 결재 중인 문서 · 요청이 멈추고(처리할 사람이 없음),
        # 결재선에 지운 계정이 남아 그 양식 · 대상의 새 신청이 실패한다. 결재자를 먼저 바꾸거나 결재선에서 빼야 한다.
        # (사용중지는 되돌릴 수 있어 막지 않는다 — 사용중지된 결재자는 결재선에서 건너뛰거나 관리자가 교체한다)
        reasons = _approver_references(cursor, companyid, email)
        if reasons:
            raise ValueError(f"{target['username'] or email} 계정은 {' · '.join(reasons)}의 결재자로 지정되어 있어 삭제할 수 없습니다. "
                             "결재자를 먼저 바꾸거나 결재선에서 뺀 뒤 삭제해 주세요. (퇴사 처리는 사용중지로 할 수 있습니다)")
        # 업무 기록(급여 · 연차 · 결재 문서)이 있는 계정은 지우지 않는다: 기록은 이메일로 연결돼 있어,
        # 같은 이메일로 새 계정을 만들면 지운 직원의 급여 · 연차가 새 사람에게 보인다 → 사용중지로 처리
        records = _work_records(cursor, companyid, email)
        if records:
            raise ValueError(f"삭제 불가: {target['username'] or email} 계정에 업무 기록({', '.join(records)})이 연결되어 있습니다. "
                             "기록 보존을 위해 계정은 사용중지(퇴사자는 인사 › 인사기록부 등록에서 퇴사일 저장)로 처리하세요.")

        cursor.execute(
            "DELETE FROM user01t WHERE companyid = %s AND LOWER(email) = LOWER(%s)",
            (companyid, email),
        )
        return {"companyid": companyid, "username": target["username"], "email": email}
