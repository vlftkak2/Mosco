from fastapi import APIRouter, Depends, HTTPException, Query, status

from services.masterdata import Company as company_module
import security as security_module

router = APIRouter(prefix="/api/companies", tags=["companies"], dependencies=[Depends(security_module.audit_platform_access)])

require_master = security_module.require_menu_access("COMPANY_REGISTRATION")   # 모스코 전용 메뉴 (메뉴권한관리에서 부여)


def require_company_list(user: dict = Depends(security_module.get_current_user)) -> dict:
    """고객사 목록 조회: 고객사관리 권한, 또는 모스코 직원의 계정관리 권한 (고객계정관리에서 회사를 고를 때)."""
    if security_module.has_menu(user, "COMPANY_REGISTRATION") or (
            security_module.is_platform_company(user) and security_module.has_menu(user, "COMPANY_USER_MANAGEMENT")):
        return user
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="고객사 목록을 볼 권한이 없습니다.")


@router.get("")
def get_companies(
    q: str = Query("", max_length=100),
    plan_code: str = Query("", max_length=20),
    company_status: str = Query("", max_length=20),
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=200),
    user: dict = Depends(require_company_list),
):
    del user
    return {"success": True, **company_module.list_companies(q, plan_code, company_status, page, page_size)}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_company(data: company_module.CompanyInput, user: dict = Depends(require_master)):
    try:
        item = company_module.create_company(data, actor=user.get("email"))
        security_module.invalidate_all_access_cache()   # 법인 그룹을 넣어 등록하면 같은 그룹 계정의 사업장 목록이 바뀔 수 있다
        return {"success": True, "item": item}
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.put("/{companyid}")
def update_company(companyid: str, data: company_module.CompanyInput, user: dict = Depends(require_master)):
    try:
        item = company_module.update_company(companyid, data, actor=user.get("email"))
        security_module.invalidate_all_access_cache()   # 그룹 · 이용 상태가 바뀌면 다른 회사 계정의 사업장 목록도 바뀐다
        return {"success": True, "item": item}
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.delete("/{companyid}")
def delete_company(companyid: str, user: dict = Depends(require_master)):
    del user
    try:
        if not company_module.delete_company(companyid):
            raise HTTPException(status_code=404, detail="고객사를 찾을 수 없습니다.")
        security_module.invalidate_all_access_cache()   # 지운 고객사는 다른 계정의 사업장 목록에서도 빠진다
        return {"success": True}
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
