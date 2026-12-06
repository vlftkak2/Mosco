"""사용자관리 (메뉴: USER_MANAGEMENT) — 로그인한 회사 사용자들의 인사 기본정보를 입력한다.

계정 등록 · 삭제 · 권한 · 비밀번호 · 사용여부는 어드민 > 고객사관리(services/auth/User.py)에서 하고, 여기서는 다루지 않는다.
여기서 저장하는 칸: 사원번호 · 근무유형 · 부서 · 직급 · 생년월일 · 휴대폰 · 입사일 · 퇴사일 · 사진.
  - 쓸 수 있는 사람: 메뉴 권한을 받은 계정 (플랫폼 관리자 001 MASTER 는 항상).
  - 자기 회사(companyid) 계정만 조회 · 수정한다.
  - 사진은 user01t.photoimage(BYTEA)에 저장하고, 화면에는 상세 조회 때만 data URL 로 내려준다 (목록에는 싣지 않는다).
  - 퇴사 처리: 사용 중인 계정에 퇴사일을 저장하면 그 즉시 계정을 비활성화(useyn N)하고 접속(세션)을 끊는다 (퇴사일이 미래여도).
    급여 · 연차 · 결재 기록은 그대로 남고, 급여 '전월 불러오기'는 퇴사일 기준으로 퇴사월까지 대상에 넣는다.
    다시 쓰려면 여기서 퇴사일을 지운 뒤 어드민 › 계정관리에서 '사용'으로 바꾼다 (퇴사일이 있으면 계정관리에서 활성화되지 않는다).
"""
import base64
import binascii
import re
from datetime import date

from psycopg2 import errors as pg_errors
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel, Field, field_validator, model_validator

import db
from services.masterdata.Workplace import _detect_image_mime
from validation_messages import josa

PLATFORM_COMPANY = "001"
MENU_ID = "USER_MANAGEMENT"
PHOTO_MAX_BYTES = 500 * 1024
_DATA_URL = re.compile(r"^data:(image/(?:png|jpeg));base64,(.+)$", re.S)
_MOBILE = re.compile(r"^01\d-\d{3,4}-\d{4}$")

# 목록 · 상세 공통 칸 (사진 제외)
_FIELDS_SQL = """username, email, COALESCE(empno, '') AS empno, COALESCE(team, '') AS team,
       COALESCE(position, '') AS position, COALESCE(worktype, 'REGULAR') AS worktype,
       birthdate, COALESCE(mobile, '') AS mobile,
       hiredate, retiredate,
       CASE WHEN retiredate IS NOT NULL THEN 'RETIRED' ELSE 'ACTIVE' END AS workstatus,
       UPPER(COALESCE(useyn, 'N')) AS useyn"""


class UserInfoInput(BaseModel):
    email: str = Field(min_length=3, max_length=50)
    empno: str = Field(default="", max_length=20)
    team: str = Field(default="", max_length=50)
    position: str = Field(default="", max_length=30)
    worktype: str = "REGULAR"
    birthdate: date | None = None
    mobile: str = Field(default="", max_length=20)
    hiredate: date | None = None
    retiredate: date | None = None
    # 사진: None = 그대로 둔다, "" = 지운다, "data:image/...;base64,..." = 바꾼다
    photo: str | None = None
    # 퇴사 처리 확인: 사용 중인 계정에 퇴사일을 저장하면 즉시 비활성화되므로, 409(RETIRE_DEACTIVATE) 확인 후 true 로 다시 보낸다
    confirm_retire: bool = False

    @field_validator("email", "empno", "team", "position", "mobile", mode="before")
    @classmethod
    def strip_text(cls, value):
        return str(value or "").strip()

    @field_validator("birthdate", "hiredate", "retiredate", mode="before")
    @classmethod
    def blank_date(cls, value):
        return value or None

    @field_validator("worktype")
    @classmethod
    def check_worktype(cls, value):
        value = str(value or "").strip().upper()
        if value not in {"REGULAR", "CONTRACT"}:
            raise ValueError("근무유형은 정규직 또는 계약직만 선택할 수 있습니다.")
        return value

    @field_validator("mobile")
    @classmethod
    def check_mobile(cls, value):
        if value and not _MOBILE.fullmatch(value):
            raise ValueError("휴대폰번호는 010-0000-0000 형식으로 입력해 주세요.")
        return value

    @model_validator(mode="after")
    def check_dates(self):
        if self.hiredate and self.retiredate and self.retiredate < self.hiredate:
            raise ValueError("퇴사일은 입사일보다 빠를 수 없습니다.")
        if self.birthdate and self.birthdate > date.today():
            raise ValueError("생년월일이 오늘보다 늦습니다. 날짜를 확인해 주세요.")
        return self


def can_use_menu(user: dict) -> bool:
    """직원관리(USER_MANAGEMENT) 메뉴 권한 (모스코 MASTER 는 항상)."""
    authority = str(user.get("authority") or "").upper()
    if authority == "MASTER" and user.get("companyid") == PLATFORM_COMPANY:
        return True
    return MENU_ID in user.get("menuids", ())


def _decode_photo(value: str) -> tuple[bytes, str]:
    match = _DATA_URL.match(value)
    if not match:
        raise ValueError("사진은 JPG나 PNG 이미지로 올려 주세요.")
    try:
        content = base64.b64decode(match.group(2), validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValueError("사진 파일을 읽지 못했습니다. 다른 파일로 다시 시도해 주세요.") from error
    if not content:
        raise ValueError("빈 파일은 올릴 수 없습니다. 다른 사진을 선택해 주세요.")
    if len(content) > PHOTO_MAX_BYTES:
        raise ValueError("사진은 500KB 이하로 올려 주세요.")
    # 파일 이름(형식 표시)은 바꿔 보낼 수 있으므로 실제 내용으로 다시 확인한다 (회사정보 이미지와 같은 검사)
    actual_mime = _detect_image_mime(content)
    if actual_mime not in ("image/png", "image/jpeg"):
        raise ValueError("선택한 파일이 이미지가 아닙니다. JPG나 PNG 사진 파일을 선택해 주세요.")
    return content, actual_mime


def list_users(user: dict, keyword: str = "", useyn: str = ""):
    where, params = ["companyid = %s"], [user["companyid"]]
    if keyword:
        where.append("(username ILIKE %s OR email ILIKE %s OR empno ILIKE %s OR team ILIKE %s OR position ILIKE %s)")
        params += [f"%{keyword}%"] * 5
    if useyn in {"Y", "N"}:
        where.append("UPPER(COALESCE(useyn, 'N')) = %s")
        params.append(useyn)
    with db.connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            f"""SELECT {_FIELDS_SQL}
                FROM user01t
                WHERE {' AND '.join(where)}
                ORDER BY empno IS NULL, empno, LOWER(username), LOWER(email)""",
            params,
        )
        return {"items": [dict(row) for row in cursor.fetchall()]}


def get_user(user: dict, email: str):
    with db.connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            f"""SELECT {_FIELDS_SQL}, photoimage, photomime
                FROM user01t WHERE companyid = %s AND LOWER(email) = LOWER(%s)""",
            (user["companyid"], email),
        )
        row = cursor.fetchone()
    if not row:
        raise LookupError("사용자 계정을 찾을 수 없습니다.")
    item = dict(row)
    image, mime = item.pop("photoimage"), item.pop("photomime")
    item["photo"] = f"data:{mime};base64,{base64.b64encode(bytes(image)).decode()}" if image and mime else ""
    return item


class RetireConfirmRequired(Exception):
    """사용 중인 계정에 퇴사일을 저장하려 할 때: 화면이 확인 창을 띄우고, 확인하면 confirm_retire=True 로 다시 보낸다."""

    def __init__(self, detail: dict):
        super().__init__(detail["message"])
        self.detail = detail


def _check_retire(cursor, user: dict, target: dict, data: "UserInfoInput") -> None:
    """퇴사 처리(= 계정 비활성) 전 검사. 계정관리의 사용중지와 같은 보호 규칙을 따른다 (dict 커서)."""
    from services.auth import User as account_module   # 순환 import 방지

    actor_email = str(user.get("email") or "").lower()
    actor_authority = str(user.get("authority") or "USER").upper()
    platform_admin = user.get("companyid") == PLATFORM_COMPANY and actor_authority == "MASTER"
    target_authority = str(target["authority"] or "USER").upper()
    if target["email"].lower() == actor_email:
        raise PermissionError("본인 계정은 퇴사 처리할 수 없습니다. 다른 관리자에게 요청해 주세요.")
    if target_authority == "MASTER" and not platform_admin:
        raise PermissionError("최종관리자 계정은 모스코 최종관리자만 퇴사 처리할 수 있습니다.")
    if target_authority == "SUBMASTER" and not (platform_admin or actor_authority == "SUBMASTER"):
        raise PermissionError("고객사 관리자 계정은 고객사 관리자만 퇴사 처리할 수 있습니다.")
    if target_authority in ("SUBMASTER", "MASTER"):
        if user["companyid"] == PLATFORM_COMPANY:   # 모스코: 최종관리자끼리 센다
            cursor.execute(
                """SELECT COUNT(*) AS n FROM user01t WHERE companyid = %s AND UPPER(COALESCE(authority, '')) = 'MASTER'
                     AND UPPER(COALESCE(useyn, 'N')) = 'Y' AND LOWER(email) <> LOWER(%s)""",
                (user["companyid"], target["email"]),
            )
            others = cursor.fetchone()["n"]
        else:   # 고객사: 고객사 관리자 + 사업장 플랫폼 관리자를 합쳐 센다 (계정관리와 같은 규칙)
            others = account_module._other_active_company_admins(cursor, user["companyid"], target["email"])
        if others == 0:
            raise ValueError(f"마지막 {'최종관리자' if user['companyid'] == PLATFORM_COMPANY else '관리자'} 계정이라 퇴사 처리할 수 없으니, "
                             "다른 관리자 계정을 먼저 사용 상태로 바꿔 주세요.")
    if data.confirm_retire:
        return
    impacts = account_module.deactivation_impacts(cursor, user["companyid"], target["email"])
    future = data.retiredate > _today()
    items = ["로그인 차단 (계정 비활성 · 접속 중이면 종료)", "급여 · 연차 · 결재 기록은 보존"]
    if impacts["brief"]:
        items.append(f"결재선 변경 필요 (결재설정): {impacts['brief']}")
    raise RetireConfirmRequired({
        "code": "RETIRE_DEACTIVATE",
        "message": f"퇴사일 {data.retiredate.isoformat()}{' (미래 날짜)' if future else ''} · 저장 즉시 적용",
        "items": items,
        "blocking": impacts["blocking"],
    })


def _today() -> date:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Asia/Seoul")).date()


def update_user(user: dict, data: UserInfoInput):
    photo_sql, photo_params = "", []
    if data.photo is not None:
        if data.photo == "":
            photo_sql = ", photoimage = NULL, photomime = NULL"
        else:
            content, mime = _decode_photo(data.photo)
            photo_sql, photo_params = ", photoimage = %s, photomime = %s", [content, mime]
    try:
        with db.connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """SELECT email, username, authority, UPPER(COALESCE(useyn, 'N')) AS useyn, retiredate
                     FROM user01t WHERE companyid = %s AND LOWER(email) = LOWER(%s) FOR UPDATE""",
                (user["companyid"], data.email),
            )
            target = cursor.fetchone()
            if not target:
                raise LookupError("사용자 계정을 찾을 수 없습니다.")
            # 사용 중인 계정에 퇴사일 저장 = 퇴사 처리 (즉시 비활성 · 세션 종료)
            retiring = bool(data.retiredate) and target["useyn"] == "Y"
            if retiring:
                _check_retire(cursor, user, target, data)
            cursor.execute(
                f"""UPDATE user01t
                   SET empno = NULLIF(%s, ''), team = NULLIF(%s, ''), position = NULLIF(%s, ''),
                       worktype = %s,
                       birthdate = %s, mobile = NULLIF(%s, ''), hiredate = %s, retiredate = %s{photo_sql},
                       useyn = CASE WHEN %s THEN 'N' ELSE useyn END,
                       session_id = CASE WHEN %s THEN NULL ELSE session_id END,
                       updatedat = CURRENT_TIMESTAMP, updated_by = %s
                   WHERE companyid = %s AND LOWER(email) = LOWER(%s)""",
                [data.empno, data.team, data.position, data.worktype, data.birthdate, data.mobile, data.hiredate, data.retiredate, *photo_params,
                 retiring, retiring, user.get("email"), user["companyid"], data.email],
            )
    except pg_errors.UniqueViolation as error:
        raise ValueError(f"사원번호 {josa(data.empno, '은는')} 이미 다른 사용자가 쓰고 있습니다.") from error
    item = get_user(user, data.email)
    item["deactivated"] = retiring
    item["notice"] = ""
    if retiring:
        item["notice"] = "로그인을 차단했습니다 (계정 중지)."
    elif not data.retiredate and target["retiredate"] and target["useyn"] != "Y":
        item["notice"] = "퇴사일을 삭제했습니다. 계정은 아직 중지 상태입니다 (어드민 › 계정관리에서 '사용'으로 변경)."
    return item
