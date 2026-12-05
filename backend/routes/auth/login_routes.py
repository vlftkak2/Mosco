import ipaddress
import os

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

import access_log
import security as security_module

# 모듈 임포트 (이름 충돌을 피하기 위해 as 사용)
from services.auth import login as auth_module

router = APIRouter(prefix="/api", tags=["login"])


def _trusted_proxy_networks() -> list:
    """TRUSTED_PROXY_IPS: 주소 정보(X-Real-IP)를 믿을 프록시의 IP 또는 대역 (쉼표로 여러 개, 예: 172.18.0.0/16)."""
    networks = []
    for text in os.getenv("TRUSTED_PROXY_IPS", "").split(","):
        if text.strip():
            try:
                networks.append(ipaddress.ip_network(text.strip(), strict=False))
            except ValueError:
                pass   # 잘못 적은 값은 무시 (믿지 않는 쪽이 안전)
    return networks


_TRUSTED_PROXIES = _trusted_proxy_networks()
_IN_DOCKER = os.getenv("RUNNING_IN_DOCKER") == "1"


def _from_trusted_proxy(request: Request) -> bool:
    """X-Real-IP 는 우리 nginx 가 붙여 줄 때만 믿는다. 클라이언트가 직접 붙인 헤더로 로그인 횟수 제한을 피하지 못하게 한다.
    - TRUSTED_PROXY_IPS 를 정했으면 그 주소에서 온 요청만 믿는다.
    - 정하지 않았으면 도커 안에서만 사설 IP 를 믿는다: docker-compose 에서 backend 는 포트를 밖에 열지 않아(expose)
      nginx 컨테이너만 닿는다.
    - 도커 밖(직접 실행)은 믿지 않는다: 사내망 PC 도 사설 IP 라, 예전에는 헤더만 바꿔 제한을 피할 수 있었다 (12/04 L8)."""
    host = request.client.host if request.client else ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if _TRUSTED_PROXIES:
        return any(address in network for network in _TRUSTED_PROXIES)
    return _IN_DOCKER and address.is_private and not address.is_loopback


def client_ip(request: Request) -> str:
    # nginx 가 X-Real-IP / X-Forwarded-For 를 붙여 준다. 없으면 직접 연결한 주소를 쓴다.
    if not _from_trusted_proxy(request):
        return request.client.host if request.client else ""
    real_ip = (request.headers.get("x-real-ip") or "").strip()
    if real_ip:
        return real_ip
    forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else ""


# 로그인 API
# auth_module 안에 있는 LoginRequest 클래스를 데이터 규격으로 사용합니다.
@router.post("/login")
def login_api(data: auth_module.LoginRequest, request: Request):
    ip = client_ip(request)
    try:
        result = auth_module.process_login(data, ip)
    except auth_module.LoginRateLimited as error:
        access_log.record("LOGIN_LOCKED", email=data.email, client_ip=ip)
        raise HTTPException(status_code=429, detail=str(error)) from error

    # 들어갈 수 있는 사업장이 여러 곳이고 비밀번호가 맞으면: 토큰 없이 사업장 목록 (화면에서 고른 뒤 다시 로그인)
    if result.get("need_company"):
        access_log.record("LOGIN_SITE_CHOICE", email=data.email, client_ip=ip, detail=f"{len(result['companies'])}개 사업장")
        return result
    # 실패했을 경우 401 에러
    if not result["success"]:
        access_log.record("LOGIN_FAIL", email=data.email, client_ip=ip, detail=result["message"][:100])
        raise HTTPException(status_code=401, detail=result["message"])
    access_log.record("LOGIN_SUCCESS", companyid=result.get("user_company"), email=result.get("user_email"), client_ip=ip)

    return result


# 로그아웃: 서버 세션을 끊어 이 토큰을 바로 못 쓰게 한다 (브라우저 저장소만 지우면 토큰이 8시간 살아 있다)
@router.post("/logout")
def logout_api(request: Request, user: dict = Depends(security_module.get_current_user)):
    access_log.record("LOGOUT", companyid=user["companyid"], email=user["email"], client_ip=client_ip(request))
    auth_module.process_logout(user["home_companyid"], user["email"], user.get("session_id", ""))   # 세션은 본사 계정에
    return {"success": True}


class SwitchSiteRequest(BaseModel):
    companyid: str = Field(min_length=1, max_length=20)


# 사업장 전환: 같은 세션으로 고른 사업장 토큰을 새로 준다 (화면은 새 토큰을 저장하고 홈으로 다시 연다)
@router.post("/switch-site")
def switch_site_api(data: SwitchSiteRequest, request: Request, user: dict = Depends(security_module.get_current_user)):
    try:
        result = auth_module.process_switch_site(user, data.companyid)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    access_log.record("SITE_SWITCH", companyid=result["user_company"], email=user["email"], client_ip=client_ip(request),
                      detail=f"{user['companyid']} → {result['user_company']}")
    return result
