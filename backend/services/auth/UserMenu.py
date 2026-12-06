import db as _shared_db
from psycopg2.extras import RealDictCursor, execute_values
from pydantic import BaseModel, Field, field_validator

from config import DB_CONFIG
from security import COMPANY_ADMIN_MENUS, PLATFORM_SIDE_SQL

# 모스코 전용(PLATFORM) 메뉴를 받을 수 있는 회사인지 (%s = 회사 코드)
_PLATFORM_TARGET_SQL = "%s IN (SELECT c.companyid FROM company01t c WHERE " + PLATFORM_SIDE_SQL + ")"


conn_str = (
    f"host={DB_CONFIG['host']} "
    f"port={DB_CONFIG['port']} "
    f"dbname={DB_CONFIG['database']} "
    f"user={DB_CONFIG['user']} "
    f"password={DB_CONFIG['password']}"
)


class UserMenuPermissionInput(BaseModel):
    companyid: str = Field(min_length=1, max_length=50)
    useremail: str = Field(min_length=3, max_length=50)
    menuids: list[str] = Field(default_factory=list, max_length=500)

    @field_validator("companyid", "useremail", mode="before")
    @classmethod
    def strip_text(cls, value):
        return str(value or "").strip()

    @field_validator("useremail")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.lower()

    @field_validator("menuids", mode="before")
    @classmethod
    def normalize_menuids(cls, value):
        if not isinstance(value, list):
            return []
        return list(dict.fromkeys(str(item or "").strip() for item in value if str(item or "").strip()))


def _connect():
    # Borrow from the shared pool; commit/rollback and return on block exit.
    return _shared_db.connect()


def list_manageable_companies(manager_companyid: str, is_master: bool):
    with _connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        if is_master:
            cursor.execute(
                """SELECT companyid, companyname, company_status
                   FROM company01t
                   ORDER BY companyid"""
            )
        else:
            cursor.execute(
                """SELECT companyid, companyname, company_status
                   FROM company01t
                   WHERE companyid = %s
                   ORDER BY companyid""",
                (manager_companyid,),
            )
        return [dict(row) for row in cursor.fetchall()]


def list_manageable_users(companyid: str, is_master: bool):
    with _connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """SELECT companyid, companyname, company_status
               FROM company01t
               WHERE companyid = %s""",
            (companyid,),
        )
        company = cursor.fetchone()
        if not company:
            raise LookupError("고객사를 찾을 수 없습니다.")

        # 플랫폼 관리자 · 고객사 관리자 모두 고객사 계정(USER · SUBMASTER, 자기 포함)의 메뉴를 정한다. 회사 범위는 라우트에서 제한한다.
        allowed_roles = ("USER", "SUBMASTER")
        cursor.execute(
            """SELECT companyid, usercode, username, email, team,
                      UPPER(COALESCE(authority, 'USER')) AS authority,
                      UPPER(COALESCE(useyn, 'N')) AS useyn
               FROM user01t
               WHERE companyid = %s
                 AND UPPER(COALESCE(authority, 'USER')) = ANY(%s)
               ORDER BY length(usercode), usercode, LOWER(username), LOWER(email)""",
            (companyid, list(allowed_roles)),
        )
        return {"company": dict(company), "items": [dict(row) for row in cursor.fetchall()]}


def _get_target_user(cursor, companyid: str, useremail: str, is_master: bool):
    cursor.execute(
        """SELECT companyid, username, email, team,
                  UPPER(COALESCE(authority, 'USER')) AS authority,
                  UPPER(COALESCE(useyn, 'N')) AS useyn
           FROM user01t
           WHERE companyid = %s AND LOWER(email) = LOWER(%s)""",
        (companyid, useremail),
    )
    target = cursor.fetchone()
    if not target:
        raise LookupError("사용자 계정을 찾을 수 없습니다.")
    allowed_roles = {"USER", "SUBMASTER"}
    if target["authority"] not in allowed_roles:
        raise PermissionError("해당 계정의 메뉴 권한을 관리할 수 없습니다.")
    return target


def get_user_menu_permissions(companyid: str, useremail: str, is_master: bool):
    with _connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        target = _get_target_user(cursor, companyid, useremail, is_master)
        cursor.execute(
            """SELECT m.menuid, m.menuname, m.sort_order, m.access_scope,
                      UPPER(COALESCE(m.useyn, 'N')) AS useyn,
                      CASE
                          WHEN UPPER(COALESCE(p.useyn, 'N')) = 'Y'
                          THEN TRUE ELSE FALSE
                      END AS granted,
                      p.createdat AS created_at, p.updatedat AS updated_at,
                      COALESCE((SELECT u.username FROM user01t u WHERE u.email = p.createdby ORDER BY (u.companyid = p.companyid) DESC, u.companyid LIMIT 1), p.createdby) AS created_by,
                      COALESCE((SELECT u.username FROM user01t u WHERE u.email = p.updatedby ORDER BY (u.companyid = p.companyid) DESC, u.companyid LIMIT 1), p.updatedby) AS updated_by
               FROM menucatalog01t m
               LEFT JOIN usermenupermission01t p
                 ON p.companyid = %s
                AND LOWER(p.useremail) = LOWER(%s)
                AND p.menuid = m.menuid
               WHERE m.assignable = TRUE
                 AND (m.access_scope = 'COMPANY' OR (m.access_scope = 'PLATFORM' AND """ + _PLATFORM_TARGET_SQL + """))
               ORDER BY m.sort_order, m.menuname, m.menuid""",
            (companyid, target["email"], companyid),
        )
        items = [dict(row) for row in cursor.fetchall()]
        if companyid != "001" and not is_master:
            # 모스코 사업장 계정의 모스코 전용 메뉴는 모스코(001) 직원만 주고 뺀다 — 사업장 관리자는 보기만
            for item in items:
                if item["access_scope"] == "PLATFORM":
                    item["locked"] = True
                    item["locked_reason"] = "모스코 전용 메뉴는 모스코 본사에서만 줄 수 있습니다."
        if companyid != "001":
            # 고객사의 관리 메뉴(계정관리 · 메뉴권한관리)는 권한으로 정해진다: 고객사 관리자는 항상 체크, 일반 사용자는 항상 해제.
            #   화면에는 보이되 체크를 바꿀 수 없다 (locked). 저장 때는 무시한다.
            is_admin = target["authority"] == "SUBMASTER"
            for item in items:
                if item["menuid"] in COMPANY_ADMIN_MENUS:
                    item["granted"] = is_admin
                    item["locked"] = True
                    item["locked_reason"] = ("고객사 관리자는 항상 사용합니다." if is_admin
                                             else "고객사 관리자로 바꾸면 자동으로 생깁니다.")
        return {"target": dict(target), "items": items}


def save_user_menu_permissions(data: UserMenuPermissionInput, manager_email: str, is_master: bool,
                               actor: dict | None = None):
    actor = actor or {}
    actor_is_platform_admin = actor.get("companyid") == "001" and str(actor.get("authority") or "").upper() == "MASTER"
    # 고객사에서 이 화면을 쓰는 사람은 고객사 관리자(SUBMASTER)뿐이다 (메뉴권한관리는 관리자에게만 켜짐, security.company_menuids).
    #   관리자는 자기 회사 계정(자기 포함)의 메뉴에 전권을 가진다. 회사 범위는 라우트에서 막는다.
    # 모스코(001) 직원의 권한(플랫폼 메뉴 포함)은 모스코 최종관리자만 바꾼다
    if data.companyid == "001" and not actor_is_platform_admin:
        raise PermissionError("모스코 직원의 메뉴 권한은 플랫폼 관리자만 바꿀 수 있습니다.")
    with _connect() as connection, connection.cursor(cursor_factory=RealDictCursor) as cursor:
        target = _get_target_user(cursor, data.companyid, data.useremail, is_master)

        # 모스코 · 모스코 사업장 계정에만 모스코 전용(PLATFORM) 메뉴를 줄 수 있고, 주는 사람은 모스코(001) 직원뿐이다.
        # 고객사의 관리 메뉴(계정관리 · 메뉴권한관리)는 권한으로 정해지므로 여기서 주고받지 않는다 (저장된 값도 건드리지 않음).
        cursor.execute(
            """SELECT menuid
               FROM menucatalog01t
               WHERE assignable = TRUE
                 AND (access_scope = 'COMPANY' OR (access_scope = 'PLATFORM' AND %s AND """ + _PLATFORM_TARGET_SQL + """))""",
            (bool(is_master), data.companyid),
        )
        assignable_menuids = {row["menuid"] for row in cursor.fetchall()}
        if data.companyid != "001":
            assignable_menuids -= COMPANY_ADMIN_MENUS
        requested_menuids = set(data.menuids)
        if not is_master:   # 모스코 사업장 화면에 잠겨 보이는 모스코 전용 메뉴는 저장에서 뺀다 (이미 받은 것은 그대로 둔다)
            cursor.execute("SELECT menuid FROM menucatalog01t WHERE access_scope = 'PLATFORM' AND " + _PLATFORM_TARGET_SQL,
                           (data.companyid,))
            requested_menuids -= {row["menuid"] for row in cursor.fetchall()}
        if data.companyid != "001":
            requested_menuids -= COMPANY_ADMIN_MENUS   # 화면에 잠겨 보이는 관리 메뉴는 권한으로 정해지므로 저장에서 뺀다
        invalid_menuids = sorted(requested_menuids - assignable_menuids)
        if invalid_menuids:
            # 화면에는 메뉴 ID 대신 메뉴 이름을 보여 준다
            cursor.execute("SELECT menuname FROM menucatalog01t WHERE menuid = ANY(%s) ORDER BY sort_order, menuname",
                           (invalid_menuids,))
            names = [row["menuname"] for row in cursor.fetchall() if row["menuname"]]
            raise ValueError(f"줄 수 없는 메뉴가 있습니다: {', '.join(names)}" if names else "줄 수 없는 메뉴가 있습니다. 화면을 새로고침해 주세요.")

        # 바뀐 메뉴만 수정일자 · 수정자를 남긴다: 해제는 '이번에 빠진 메뉴'만, 부여는 '새로 켜진 메뉴'만.
        cursor.execute(
            """UPDATE usermenupermission01t
               SET useyn = 'N', updatedby = %s, updatedat = CURRENT_TIMESTAMP
               WHERE companyid = %s
                 AND LOWER(useremail) = LOWER(%s)
                 AND menuid = ANY(%s)
                 AND NOT (menuid = ANY(%s))
                 AND UPPER(COALESCE(useyn, 'N')) <> 'N'""",
            (manager_email, data.companyid, target["email"], sorted(assignable_menuids), sorted(requested_menuids)),
        )

        rows = [
            (data.companyid, target["email"], menuid, manager_email)
            for menuid in sorted(requested_menuids)
        ]
        if rows:
            execute_values(
                cursor,
                """INSERT INTO usermenupermission01t
                       (companyid, useremail, menuid, useyn, createdby, updatedby, updatedat)
                   VALUES %s
                   ON CONFLICT (companyid, useremail, menuid)
                   DO UPDATE SET
                       useyn = 'Y',
                       -- the new-row template leaves updatedby NULL; an existing row is updated BY the manager
                       updatedby = EXCLUDED.createdby,
                       updatedat = CURRENT_TIMESTAMP
                   -- 이미 켜져 있던 메뉴는 건드리지 않는다 (수정일자 · 수정자 그대로)
                   WHERE UPPER(COALESCE(usermenupermission01t.useyn, 'N')) <> 'Y'""",
                rows,
                template="(%s, %s, %s, 'Y', %s, NULL, NULL)",
            )

        return {
            "companyid": data.companyid,
            "useremail": target["email"],
            "username": target["username"],
            "granted_count": len(requested_menuids),
        }


# ── 메뉴 즐겨찾기 (사용자별) ─────────────────────────────────────────────
# 왼쪽 메뉴의 ☆. 목록 전체를 한 번에 바꿔 저장한다 (순서 = 전달한 순서).

class MenuFavoriteInput(BaseModel):
    menuids: list[str] = Field(default_factory=list, max_length=200)

    @field_validator("menuids", mode="before")
    @classmethod
    def normalize_menuids(cls, value):
        if not isinstance(value, list):
            return []
        return list(dict.fromkeys(str(item or "").strip() for item in value if str(item or "").strip()))


def get_menu_favorites(companyid: str, useremail: str) -> list[str]:
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT menuid
               FROM usermenufavorite01t
               WHERE companyid = %s AND useremail = %s
               ORDER BY sort_order, created_at""",
            (companyid, useremail.lower()),
        )
        return [row[0] for row in cursor.fetchall()]


def save_menu_favorites(companyid: str, useremail: str, menuids: list[str]) -> list[str]:
    email = useremail.lower()
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            "DELETE FROM usermenufavorite01t WHERE companyid = %s AND useremail = %s",
            (companyid, email),
        )
        if menuids:
            # 메뉴 목록에 있는 메뉴만 저장한다 (없는 ID는 조용히 버림)
            cursor.execute(
                """INSERT INTO usermenufavorite01t (companyid, useremail, menuid, sort_order)
                   SELECT %s, %s, item.menuid, item.ord::int
                   FROM unnest(%s::varchar[]) WITH ORDINALITY AS item(menuid, ord)
                   JOIN menucatalog01t m ON m.menuid = item.menuid""",
                (companyid, email, menuids),
            )
    return get_menu_favorites(companyid, email)
