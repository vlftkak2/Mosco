from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query

import security as security_module
from services.masterdata import TaxInvoiceUsage as tax_usage_module


# 세금계산서 이용현황 (어드민 › 사용량현황의 [세금계산서] 탭 · 12/12 통합: 사용량현황 메뉴 권한 AI_COST + 모스코 · 모스코 사업장 계정)
router = APIRouter(
    prefix="/api/tax-invoice-usage",
    tags=["tax-invoice-usage"],
    dependencies=[Depends(security_module.audit_platform_access), Depends(security_module.require_platform_company),
                  Depends(security_module.require_menu_access("AI_COST"))],
)


@router.get("")
def get_tax_invoice_usage(date_from: date = Query(...), date_to: date = Query(...),
                          companyid: str | None = Query(default=None, max_length=20)):
    if date_from > date_to:
        raise HTTPException(status_code=422, detail="시작일은 종료일보다 늦을 수 없습니다.")
    try:
        return {"success": True, **tax_usage_module.report(date_from, date_to, (companyid or "").strip() or None)}
    except Exception as error:
        raise HTTPException(status_code=500, detail="세금계산서 이용현황을 불러오지 못했습니다.") from error


@router.get("/companies")
def search_companies(keyword: str = Query(default="", max_length=100)):
    """고객사 조건 자동완성."""
    try:
        return {"items": tax_usage_module.search_companies(keyword)}
    except Exception as error:
        raise HTTPException(status_code=500, detail="고객사를 찾지 못했습니다.") from error
