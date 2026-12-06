import secrets
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from threading import RLock
from time import monotonic

import jwt
import psycopg2
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from config import JWT_SECRET_KEY


ALGORITHM = "HS256"
ISSUER = "mosco-api"
AUDIENCE = "mosco-client"
ACCESS_TOKEN_MINUTES = 480
AUTH_CACHE_TTL_SECONDS = 20
AUTH_CACHE_MAX_ENTRIES = 5000
# 같은 계정으로 다른 곳에서 로그인하면 먼저 접속한 쪽 토큰은 이 문구로 거절된다 (프론트가 이 문구로 구분한다).
SESSION_REPLACED_MESSAGE = "다른 곳에서 같은 계정으로 로그인하여 접속이 종료되었습니다."
# 로그아웃 · 비밀번호 변경 · 사용 중지로 서버 세션이 끊긴 경우
SESSION_ENDED_MESSAGE = "접속이 종료되었습니다. 다시 로그인해 주세요."
bearer_scheme = HTTPBearer(auto_error=False)

_auth_cache: OrderedDict[tuple[str, str], tuple[float, dict]] = OrderedDict()
_auth_cache_lock = RLock()


def _connect():
    # Borrow from the shared pool (backend/db.py); returned when the with-block exits.
    import db as _shared_db

    return _shared_db.connect()


# 고객사 관리 메뉴: 고객사에서는 메뉴권한으로 주고받지 않고 권한(authority)으로 정한다.
#   고객사 관리자(SUBMASTER) = 항상 켜짐(회사 안 계정 · 메뉴 전권), 일반 사용자 = 항상 꺼짐.
#   관리자를 늘리려면 모스코나 그 회사 관리자가 계정관리에서 고객사 관리자로 올린다. 모스코(001)는 기존대로 메뉴권한으로 준다.
COMPANY_ADMIN_MENUS = frozenset({"COMPANY_USER_MANAGEMENT", "USER_MENU_PERMISSION"})


def company_menuids(companyid: str, authority: str, menuids) -> frozenset:
    menuids = frozenset(menuids or ())
    if companyid == "001":
        return menuids
    if str(authority or "").upper() in ("SUBMASTER", "MASTER"):   # 고객사 MASTER 는 예전 자료에만 있을 수 있다 (관리자로 취급)
        return menuids | COMPANY_ADMIN_MENUS
    return menuids - COMPANY_ADMIN_MENUS


# 사업장 전환 (0031 법인 그룹 · 0033 사업장 계정): 같은 법인 그룹 고객사끼리 전환한다.
# 로그인 계정(user01t.home_companyid IS NULL)이 비밀번호 · 세션을 갖고, 다른 사업장에는 그 사업장 관리자가 추가한
# 사업장 계정(home_companyid = 로그인 계정의 고객사, 같은 이메일)이 있다. 토큰의 companyid = 지금 사업장, home = 로그인 계정의 고객사.
# 세션 · 퇴사/중지 · 이용 상태는 로그인 계정 기준, 권한 등급 · 메뉴 권한 · 사용 여부는 지금 사업장 계정 기준.
# 사업장 계정을 추가할 때 로그인 계정의 등급 · 메뉴를 복사해 시작하고, 이후는 그 사업장에서 고친다 (services/auth/User.py).
# 사업장의 MASTER(모스코 MASTER 를 추가한 경우)는 그 사업장 메뉴가 모두 열린다
# (고객사등록 같은 모스코 전용 기능은 모스코로 전환해서 쓴다 — 회사 범위가 지금 사업장이므로).
# 모스코(001)에는 사업장 계정을 두지 않는다 (플랫폼 권한 보호): 모스코 직원은 다른 사업장으로 가도 되지만 반대는 안 된다.
SITE_DENIED_MESSAGE = "이 사업장에 들어갈 수 없게 되었으니 다시 로그인해 주세요."


def _load_sites(cursor, home: str, email: str) -> list[dict]:
    """들어갈 수 있는 사업장: 로그인 계정의 고객사 + 사용 중인 사업장 계정이 있는 같은 그룹 · 이용 중 · 이용 기간 안 고객사 (본사가 맨 앞).
    authority = 그 사업장 계정의 권한 (본사는 None — 로그인 계정 권한)."""
    cursor.execute(
        """SELECT h.companyid, h.companyname, 0 AS ord, NULL::text AS authority
           FROM company01t h WHERE h.companyid = %(home)s
           UNION ALL
           SELECT s.companyid, s.companyname, 1, UPPER(COALESCE(su.authority, 'USER'))
           FROM user01t su
           JOIN company01t s ON s.companyid = su.companyid
           JOIN company01t h ON h.companyid = %(home)s
           WHERE su.home_companyid = %(home)s AND LOWER(su.email) = LOWER(%(email)s)
             AND UPPER(COALESCE(su.useyn, 'N')) = 'Y'
             AND h.company_group IS NOT NULL AND s.company_group = h.company_group AND s.companyid <> h.companyid
             AND s.companyid <> '001'
             AND UPPER(COALESCE(s.company_status, '')) = 'ACTIVE'
             AND NOT (s.license_end IS NOT NULL AND s.license_end < (now() AT TIME ZONE 'Asia/Seoul')::date)
           ORDER BY ord, companyid""",
        {"home": home, "email": email},
    )
    return [{"companyid": str(row[0]), "companyname": row[1] or "", "authority": row[3]} for row in cursor.fetchall()]


def _load_auth_snapshot(companyid: str, email: str) -> dict | None:
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT u.companyid, c.companyname, u.username, u.email,
                      UPPER(COALESCE(u.authority, 'USER')) AS authority,
                      UPPER(COALESCE(u.useyn, 'N')) AS user_useyn,
                      UPPER(COALESCE(c.company_status, '')) AS company_status,
                      u.session_id,
                      -- 이용 기간(라이선스) 종료일이 지났으면 운영사(001)를 빼고 접속을 막는다 (KST 기준)
                      (c.companyid <> '001' AND c.license_end IS NOT NULL
                       AND c.license_end < (now() AT TIME ZONE 'Asia/Seoul')::date) AS license_expired,
                      COALESCE(ARRAY_AGG(DISTINCT m.menuid) FILTER (WHERE m.menuid IS NOT NULL), ARRAY[]::varchar[]) AS menuids,
                      u.home_companyid
               FROM user01t u
               JOIN company01t c ON c.companyid = u.companyid
               LEFT JOIN usermenupermission01t p
                 ON p.companyid = u.companyid
                AND p.useremail = u.email
                AND UPPER(COALESCE(p.useyn, 'N')) = 'Y'
               LEFT JOIN menucatalog01t m
                 ON m.menuid = p.menuid
                AND (m.access_scope = 'COMPANY' OR (m.access_scope = 'PLATFORM' AND """ + PLATFORM_SIDE_SQL + """))
                AND m.assignable = TRUE
                AND UPPER(COALESCE(m.useyn, 'N')) = 'Y'
               WHERE u.companyid = %s
                 AND u.email = %s
               GROUP BY u.companyid, c.companyname, u.username, u.email,
                        u.authority, u.useyn, c.companyid, c.company_status, u.session_id, c.license_end, u.home_companyid
               LIMIT 1""",
            (companyid, email),
        )
        row = cursor.fetchone()
        # 사업장 계정이면 사업장 목록은 필요 없다 (로그인 계정 쪽 스냅샷이 갖는다)
        sites = _load_sites(cursor, companyid, email) if row and row[10] is None else []
    if not row:
        return None
    (companyid_value, companyname, username, db_email, authority, user_useyn, company_status, session_id,
     license_expired, menuids, home_companyid) = row
    if str(user_useyn).upper() != "Y" or str(company_status).upper() != "ACTIVE" or license_expired:
        return None
    authority = str(authority or "USER").upper()
    snapshot = {
        "companyid": str(companyid_value),
        "companyname": companyname or "",
        "username": username or "",
        "email": db_email,
        "authority": authority,
        "menuids": company_menuids(str(companyid_value), authority, menuids),
        "raw_menuids": frozenset(menuids or ()),   # 사업장에서 로그인 계정 등급으로 다시 계산할 때 쓴다
        "session_id": session_id or "",
        "home_companyid": str(home_companyid or companyid_value),   # 사업장 계정이면 로그인 계정의 고객사
        "sites": sites,
    }
    return snapshot


def _get_auth_snapshot(companyid: str, email: str) -> dict | None:
    companyid = str(companyid).strip()
    email = str(email).strip()
    key = (companyid, email.lower())
    now = monotonic()
    with _auth_cache_lock:
        cached = _auth_cache.get(key)
        if cached and cached[0] > now:
            _auth_cache.move_to_end(key)
            return cached[1]
        if cached:
            _auth_cache.pop(key, None)

    snapshot = _load_auth_snapshot(companyid, email)
    if snapshot is None:
        return None
    with _auth_cache_lock:
        _auth_cache[key] = (monotonic() + AUTH_CACHE_TTL_SECONDS, snapshot)
        _auth_cache.move_to_end(key)
        while len(_auth_cache) > AUTH_CACHE_MAX_ENTRIES:
            _auth_cache.popitem(last=False)
    return snapshot


def invalidate_user_access_cache(companyid: str, email: str | None = None) -> None:
    companyid = str(companyid or "").strip()
    normalized_email = str(email or "").strip().lower()
    with _auth_cache_lock:
        keys = [
            key for key in _auth_cache
            if key[0] == companyid and (not normalized_email or key[1] == normalized_email)
        ]
        for key in keys:
            _auth_cache.pop(key, None)


def invalidate_all_access_cache() -> None:
    with _auth_cache_lock:
        _auth_cache.clear()
    _platform_cache["until"] = 0.0   # 법인 그룹이 바뀌면 모스코 쪽 회사 목록도 다시 읽는다


def create_access_token(user: dict) -> str:
    if len(JWT_SECRET_KEY) < 32:
        raise RuntimeError("JWT_SECRET_KEY must be configured with at least 32 characters")

    now = datetime.now(timezone.utc)
    payload = {
        "sub": user["user_email"],
        "companyid": str(user["user_company"]),              # 지금 보는 사업장
        "home": str(user.get("home_company") or user["user_company"]),   # 계정이 있는 고객사 (본사)
        "companyname": user.get("user_companyname", ""),
        "username": user.get("user_name", ""),
        "sid": user["session_id"],
        "iat": now,
        "nbf": now,
        "exp": now + timedelta(minutes=ACCESS_TOKEN_MINUTES),
        "iss": ISSUER,
        "aud": AUDIENCE,
    }
    return jwt.encode(payload, JWT_SECRET_KEY, algorithm=ALGORITHM)


def _session_matches(sid: str, snapshot: dict) -> bool:
    return bool(snapshot["session_id"]) and secrets.compare_digest(sid, snapshot["session_id"])


RETIRED_PREFIX = "퇴직 처리된 계정입니다"   # 화면(utils/sessionGuard.js)이 이 글자로 시작하면 그대로 보여 준다


def _rejected_detail(companyid: str, email: str) -> str:
    """토큰은 맞는데 계정을 쓸 수 없을 때의 사유. 퇴직 처리(퇴사일 + 사용중지)면 퇴직 안내, 그 밖은 기존 문구."""
    try:
        with _connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """SELECT retiredate FROM user01t WHERE companyid = %s AND email = %s
                     AND UPPER(COALESCE(useyn, 'N')) <> 'Y' AND retiredate IS NOT NULL""",
                (companyid, email),
            )
            row = cursor.fetchone()
    except psycopg2.Error:
        row = None
    if row:
        return f"{RETIRED_PREFIX} (퇴사일 {row[0].isoformat()}). 접속이 종료되었습니다."
    return "계정 또는 회사 이용 상태를 확인해 주세요."


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> dict:
    if len(JWT_SECRET_KEY) < 32:
        raise HTTPException(status_code=503, detail="지금 서비스에 접속할 수 없습니다. 관리자에게 문의해 주세요.")
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="로그인이 필요합니다.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        claims = jwt.decode(
            credentials.credentials,
            JWT_SECRET_KEY,
            algorithms=[ALGORITHM],
            issuer=ISSUER,
            audience=AUDIENCE,
            options={"require": ["exp", "iat", "sub", "companyid", "sid"]},
        )
    except jwt.PyJWTError as error:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="로그인 정보가 만료되었거나 유효하지 않습니다.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from error

    home = str(claims.get("home") or claims["companyid"])   # 사업장 전환 전 토큰은 home 이 없다 = 본사
    active = str(claims["companyid"])
    try:
        snapshot = _get_auth_snapshot(home, str(claims["sub"]))
    except psycopg2.Error as error:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="계정 권한 확인에 실패했습니다.") from error
    if snapshot is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_rejected_detail(home, str(claims["sub"])))
    # 계정당 활성 세션 1개: 마지막 로그인에서 발급한 세션 ID 와 다르면 다른 곳에서 다시 로그인한 것이다.
    sid = str(claims["sid"])
    if not _session_matches(sid, snapshot):
        # 캐시에 이전 세션 ID 가 남아 있을 수 있다 (로그인은 다른 워커가 처리). DB 를 다시 읽어 확인한다.
        invalidate_user_access_cache(home, str(claims["sub"]))
        try:
            snapshot = _get_auth_snapshot(home, str(claims["sub"]))
        except psycopg2.Error as error:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="계정 권한 확인에 실패했습니다.") from error
        if snapshot is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_rejected_detail(home, str(claims["sub"])))
    if not _session_matches(sid, snapshot):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=SESSION_REPLACED_MESSAGE if snapshot["session_id"] else SESSION_ENDED_MESSAGE,
            headers={"WWW-Authenticate": "Bearer"},
        )
    return with_site(snapshot, active)


def with_site(snapshot: dict, active: str) -> dict:
    """본사 계정 정보에 지금 사업장을 입힌다. 들어갈 수 없는 사업장(그룹에서 빠짐 · 체크 해제 · 이용 정지)이면 401."""
    if active == snapshot["home_companyid"]:
        return snapshot
    if not any(s["companyid"] == active for s in snapshot.get("sites") or ()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=SITE_DENIED_MESSAGE, headers={"WWW-Authenticate": "Bearer"})
    site = _get_auth_snapshot(active, snapshot["email"])   # 그 사업장 계정 (메뉴 · 사용 여부)
    if site is None or site["home_companyid"] != snapshot["home_companyid"]:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=SITE_DENIED_MESSAGE, headers={"WWW-Authenticate": "Bearer"})
    authority = site["authority"]   # 권한 등급 · 메뉴는 그 사업장 계정 것
    menuids = _company_scope_menus(site["companyid"] in platform_companies()) if authority == "MASTER" else site["menuids"]
    return {**snapshot, "companyid": site["companyid"], "companyname": site["companyname"],
            "authority": authority, "menuids": menuids}


_company_menu_cache: tuple[float, frozenset, frozenset] = (0.0, frozenset(), frozenset())


def _company_scope_menus(platform: bool = False) -> frozenset:
    """사업장 MASTER(모스코 MASTER 를 추가한 경우)가 여는 메뉴: 업무(COMPANY) 메뉴 전체,
    모스코 사업장이면 모스코 전용(PLATFORM) 메뉴까지 (60초 캐시)."""
    global _company_menu_cache
    now = monotonic()
    if _company_menu_cache[0] <= now:
        with _connect() as connection, connection.cursor() as cursor:
            cursor.execute("""SELECT menuid, access_scope FROM menucatalog01t
                              WHERE access_scope IN ('COMPANY', 'PLATFORM') AND assignable = TRUE AND UPPER(COALESCE(useyn, 'N')) = 'Y'""")
            rows = cursor.fetchall()
        _company_menu_cache = (now + 60, frozenset(r[0] for r in rows if r[1] == "COMPANY"),
                               frozenset(r[0] for r in rows if r[1] == "PLATFORM"))
    return _company_menu_cache[1] | (_company_menu_cache[2] if platform else frozenset())


# 플랫폼(모스코) 쪽 회사 = 모스코(001) + 모스코와 같은 법인 그룹의 사업장.
#   모스코 전용(PLATFORM) 메뉴는 이 회사들의 계정만 받을 수 있다 (고객사는 받을 수 없음). SQL 에서는 c = company01t.
PLATFORM_SIDE_SQL = """(c.companyid = '001' OR (c.company_group IS NOT NULL
        AND c.company_group = (SELECT pg.company_group FROM company01t pg WHERE pg.companyid = '001')))"""
# 고객사 쪽 회사 = 위가 아닌 회사 (라이선스 현황 · 타사재고 현황의 대상). 001 에 법인 그룹이 없으면 위 식의 그룹 비교가
#   NULL 이 되어 NOT 만 붙이면 그룹이 있는 고객사가 모두 빠진다 → COALESCE 로 '모스코 쪽 아님'으로 본다.
CUSTOMER_SIDE_SQL = "NOT COALESCE(" + PLATFORM_SIDE_SQL + ", FALSE)"
_platform_cache: dict = {"until": 0.0, "ids": frozenset({"001"})}


def platform_companies() -> frozenset:
    """플랫폼 쪽 회사 코드 (10초 기억 — 고객사등록에서 법인 그룹을 바꾸면 곧 반영)."""
    now = monotonic()
    if _platform_cache["until"] <= now:
        with _connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT c.companyid FROM company01t c WHERE " + PLATFORM_SIDE_SQL)
            _platform_cache["ids"] = frozenset(row[0] for row in cursor.fetchall()) | {"001"}
        _platform_cache["until"] = now + 10
    return _platform_cache["ids"]


def is_platform_side(user: dict) -> bool:
    """지금 회사가 모스코 또는 모스코 사업장인지 — 모스코 전용 메뉴 화면을 열 수 있는 회사."""
    return user.get("companyid") in platform_companies()


def has_platform_admin_role(user: dict) -> bool:
    """모스코(001) MASTER: 잠김 방지를 위해 모든 메뉴 · 기능을 연다. 그 밖의 권한은 모두 메뉴권한(menuids)으로 판단한다."""
    return user.get("companyid") == "001" and user.get("authority") == "MASTER"


def has_menu(user: dict, menuid: str) -> bool:
    """메뉴 · 기능 권한이 있는지 (모스코 MASTER 는 항상 있음)."""
    return has_platform_admin_role(user) or menuid in (user.get("menuids") or ())


def is_platform_company(user: dict) -> bool:
    """모스코(001) 직원: 관리자 메뉴 권한을 받으면 전체 고객사를 다룬다 (다른 회사 직원은 자기 회사만)."""
    return user.get("companyid") == "001"


def user_has_menu_access(companyid: str, email: str, menuid: str) -> bool:
    """companyid 가 사업장이어도 된다 (사업장 계정이면 로그인 계정으로 그 사업장에 들어갈 수 있는지까지 확인)."""
    snapshot = _get_auth_snapshot(companyid, email)
    if not snapshot:
        return False
    if snapshot["home_companyid"] != snapshot["companyid"]:
        home = _get_auth_snapshot(snapshot["home_companyid"], email)
        if not home:
            return False
        try:
            snapshot = with_site(home, companyid)   # 사업장에서의 권한 (그 사업장 계정 등급 · 메뉴)
        except HTTPException:
            return False
    return has_platform_admin_role(snapshot) or menuid in snapshot["menuids"]


def require_platform_company(user: dict = Depends(get_current_user)) -> dict:
    """모스코 전용 메뉴 화면: 모스코 · 모스코 사업장 계정만 통과 (메뉴 권한은 따로 본다). 고객사 계정은 403."""
    if not is_platform_side(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="이 기능을 사용할 권한이 없습니다.")
    return user


def require_menu_access(menuid: str):
    def dependency(user: dict = Depends(get_current_user)) -> dict:
        # Platform administrators retain platform-wide access; account and company status
        # are still checked by get_current_user before reaching this exception.
        if has_platform_admin_role(user):
            return user
        if menuid not in user["menuids"]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="이 메뉴에 접근할 권한이 없습니다.")
        return user

    return dependency


def require_any_menu_access(*menuids: str):
    """조회용 API: 나열한 메뉴 중 하나라도 권한이 있으면 통과한다 (플랫폼 관리자는 항상 통과)."""
    allowed = frozenset(menuids)

    def dependency(user: dict = Depends(get_current_user)) -> dict:
        if has_platform_admin_role(user):
            return user
        if not allowed & user["menuids"]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="이 메뉴에 접근할 권한이 없습니다.")
        return user

    return dependency


def audit_platform_access(request: Request, user: dict = Depends(get_current_user)) -> dict:
    """모스코 · 모스코 사업장 직원이 고객사 관리 · 타사 데이터 화면을 쓴 기록 (access_log01t). 고객사 계정은 남기지 않는다."""
    path = request.url.path
    if is_platform_side(user) and not path.endswith(("/mine", "/favorites")):
        import access_log

        target = request.query_params.get("companyid") or request.path_params.get("companyid")
        access_log.record(
            "PLATFORM_ACCESS", companyid=user.get("companyid"), email=user.get("email"),
            client_ip=request.client.host if request.client else None,
            target_companyid=target, method=request.method, path=path,
            detail=(request.url.query or "")[:500] or None,
        )
    return user
