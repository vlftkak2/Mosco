from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query

import db as shared_db
import security as security_module
from services.control import Approval as approval_module
from services.outbound import OutboundReturn as return_module

router = APIRouter(
    prefix="/api/outbound-return",
    tags=["outbound-return"],
    dependencies=[Depends(security_module.require_menu_access("OUTBOUND_RETURN"))],
)


def _dates(date_from, date_to):
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="시작일은 종료일보다 늦을 수 없습니다.")


@router.get("/receipts")
def get_returns(page: int = Query(default=1, ge=1), page_size: int = Query(default=50, ge=1, le=200),
                q: str = Query(default="", max_length=150), date_from: date | None = Query(default=None),
                date_to: date | None = Query(default=None), focus_receiptno: str = Query(default="", max_length=100),
                receiptno: str = Query(default="", max_length=100), customer: str = Query(default="", max_length=100),
                warehouse: str = Query(default="", max_length=100), orgreceiptno: str = Query(default="", max_length=100),
                user: dict = Depends(security_module.get_current_user)):
    _dates(date_from, date_to)
    try:
        return {"success": True, **return_module.list_returns(user["companyid"], page, page_size, q, date_from, date_to,
                                                              focus_receiptno=focus_receiptno, receiptno=receiptno,
                                                              customer=customer, warehouse=warehouse, orgreceiptno=orgreceiptno)}
    except Exception as error:
        raise HTTPException(status_code=500, detail="매출반품 목록을 조회하지 못했습니다.") from error


@router.get("/receipts/{receiptno}")
def get_return(receiptno: str, user: dict = Depends(security_module.get_current_user)):
    try:
        receipt = return_module.get_return(user["companyid"], receiptno)
    except Exception as error:
        raise HTTPException(status_code=500, detail="매출반품 상세를 조회하지 못했습니다.") from error
    if receipt is None:
        raise HTTPException(status_code=404, detail="매출반품 전표를 찾을 수 없습니다.")
    return {"success": True, "receipt": receipt}


@router.get("/original-lines")
def get_original_lines(page: int = Query(default=1, ge=1), page_size: int = Query(default=50, ge=1, le=100),
                       date_from: date | None = Query(default=None), date_to: date | None = Query(default=None),
                       receiptno: str = Query(default="", max_length=100), customname: str = Query(default="", max_length=150),
                       item_search: str = Query(default="", max_length=150), materialname: str = Query(default="", max_length=100),
                       warehouse_search: str = Query(default="", max_length=100),
                       thickness: Decimal | None = Query(default=None, ge=0), width: Decimal | None = Query(default=None, ge=0),
                       length: Decimal | None = Query(default=None, ge=0), only_returnable: bool = Query(default=True),
                       user: dict = Depends(security_module.get_current_user)):
    """원전표 줄 선택 창: 매출 줄을 펼쳐서 (매출 재고 선택과 같은 조회조건)."""
    _dates(date_from, date_to)
    filters = {"date_from": date_from, "date_to": date_to, "receiptno": receiptno, "customname": customname,
               "item_search": item_search, "materialname": materialname, "warehouse_search": warehouse_search,
               "thickness": thickness, "width": width, "length": length}
    try:
        return {"success": True, **return_module.list_original_lines(user["companyid"], page, page_size, filters, only_returnable)}
    except Exception as error:
        raise HTTPException(status_code=500, detail="매출전표 줄을 조회하지 못했습니다.") from error


@router.get("/originals")
def get_originals(page: int = Query(default=1, ge=1), page_size: int = Query(default=30, ge=1, le=100),
                  q: str = Query(default="", max_length=150), date_from: date | None = Query(default=None),
                  date_to: date | None = Query(default=None), user: dict = Depends(security_module.get_current_user)):
    _dates(date_from, date_to)
    try:
        return {"success": True, **return_module.list_originals(user["companyid"], page, page_size, q, date_from, date_to)}
    except Exception as error:
        raise HTTPException(status_code=500, detail="매출전표 목록을 조회하지 못했습니다.") from error


@router.get("/originals/{receiptno}")
def get_original(receiptno: str, user: dict = Depends(security_module.get_current_user)):
    try:
        receipt = return_module.get_original(user["companyid"], receiptno)
    except Exception as error:
        raise HTTPException(status_code=500, detail="매출전표를 조회하지 못했습니다.") from error
    if receipt is None:
        raise HTTPException(status_code=404, detail="매출전표를 찾을 수 없습니다.")
    return {"success": True, "receipt": receipt}


@router.post("/receipts")
def save_return(data: return_module.OutboundReturnSaveRequest, user: dict = Depends(security_module.get_current_user)):
    try:
        weight = sum((item.weight for item in data.items), 0)
        with shared_db.shared_transaction():
            pending = approval_module.intercept(
                user, "OUTBOUND_RETURN", "CREATE", "save", {"item": data.model_dump(mode="json")},
                f"{data.orgreceiptno} 반품 · {data.receptdate} · {len(data.items)}건 · {weight:,.0f}kg",
                dates=[data.receptdate],
            )
            if pending:
                return pending
            result = return_module.save_return(user["companyid"], user.get("companyname") or user["companyid"],
                                               data.model_dump(), actor=user.get("email"))
        return {"success": True, **result}
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:
        raise HTTPException(status_code=500, detail="매출반품을 저장하지 못했습니다. 다시 시도해 주세요.") from error


@router.patch("/receipts/{receiptno}/manager")
def update_return_manager(receiptno: str, data: return_module.ReturnManagerUpdateRequest,
                          user: dict = Depends(security_module.get_current_user)):
    """저장된 매출반품의 담당자만 바꾼다 (금액 · 재고와 무관해 승인통제 대상이 아니다)."""
    try:
        updated = return_module.update_return_manager(user["companyid"], receiptno, data.manager, actor=user.get("email"))
        return {"success": True, "updated_count": updated}
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:
        raise HTTPException(status_code=500, detail="담당자를 바꾸지 못했습니다. 다시 시도해 주세요.") from error


@router.delete("/receipts/{receiptno}")
def delete_return(receiptno: str, user: dict = Depends(security_module.get_current_user)):
    try:
        # 삭제하면 미수금이 다시 늘어난다 → 여신 확인과 삭제를 한 트랜잭션으로
        with shared_db.shared_transaction():
            pending = approval_module.intercept(user, "OUTBOUND_RETURN", "DELETE", "delete", {"receiptno": receiptno},
                                                f"{receiptno} 삭제", ref_no=receiptno)
            if pending:
                return pending
            deleted = return_module.delete_return(user["companyid"], receiptno, actor=user.get("email"))
        if not deleted:
            raise HTTPException(status_code=404, detail="매출반품 전표를 찾을 수 없습니다.")
        return {"success": True, "deleted_count": deleted}
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(status_code=500, detail="매출반품을 삭제하지 못했습니다. 다시 시도해 주세요.") from error
