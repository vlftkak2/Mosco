from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query

import db as shared_db
import security as security_module
from services.control import Approval as approval_module
from services.receiptpayment import ReceiptPayment as receipt_payment_module


router = APIRouter(
    prefix="/api/receipt-payment",
    tags=["receipt-payment"],
    dependencies=[Depends(security_module.require_menu_access("RECEIPT_PAYMENT"))],
)


@router.get("/documents")
def get_documents(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=15, ge=1, le=200),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    receiptno: str = Query(default="", max_length=100),
    customer: str = Query(default="", max_length=150),
    transactiontype: str = Query(default="", max_length=10),
    focus_receiptno: str = Query(default="", max_length=30),
    user: dict = Depends(security_module.get_current_user),
):
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="시작일은 종료일보다 늦을 수 없습니다.")
    if transactiontype and transactiontype not in {"RECEIPT", "PAYMENT"}:
        raise HTTPException(status_code=422, detail="수금/지급 구분 값이 올바르지 않습니다.")
    try:
        return {
            "success": True,
            **receipt_payment_module.list_documents(
                user["companyid"], page, page_size, date_from, date_to,
                receiptno, customer, transactiontype, focus_receiptno,
            ),
        }
    except Exception as error:
        raise HTTPException(status_code=500, detail="수금/지급 목록을 조회하지 못했습니다.") from error


@router.get("/customers")
def get_customers(
    q: str = Query(default="", max_length=150),
    user: dict = Depends(security_module.get_current_user),
):
    try:
        return {"success": True, "customers": receipt_payment_module.search_customers(user["companyid"], q)}
    except Exception as error:
        raise HTTPException(status_code=500, detail="거래처 목록을 조회하지 못했습니다.") from error


@router.get("/instrument-numbers")
def check_instrument_numbers(
    no: str = Query(..., min_length=1, max_length=100),
    issuer: str = Query(default="", max_length=150),
    transactiontype: str = Query(default="RECEIPT", max_length=10),
    exclude_receiptno: str = Query(default="", max_length=30),
    user: dict = Depends(security_module.get_current_user),
):
    """입력한 '어음번호 + 발행회사'가 같은 구분의 다른 전표에 이미 있는지 (화면에서 입력하자마자 알림용)."""
    if transactiontype not in {"RECEIPT", "PAYMENT"}:
        raise HTTPException(status_code=422, detail="수금/지급 구분 값이 올바르지 않습니다.")
    try:
        return {"success": True, "items": receipt_payment_module.find_instrument_numbers(user["companyid"], [(no, issuer)], transactiontype, exclude_receiptno)}
    except Exception as error:
        raise HTTPException(status_code=500, detail="어음번호를 확인하지 못했습니다.") from error


@router.get("/held-instruments")
def get_held_instruments(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    maturity_from: date | None = Query(default=None),
    maturity_to: date | None = Query(default=None),
    customer: str = Query(default="", max_length=150),
    keyword: str = Query(default="", max_length=150),
    instrumenttype: str = Query(default="", max_length=20),
    user: dict = Depends(security_module.get_current_user),
):
    """보유증권 불러오기: 보관 중인 수금 증권 목록."""
    try:
        return {"success": True, **receipt_payment_module.list_held_instruments(
            user["companyid"], page, page_size, maturity_from, maturity_to, customer, keyword, instrumenttype,
        )}
    except Exception as error:
        raise HTTPException(status_code=500, detail="보유증권을 조회하지 못했습니다.") from error


@router.get("/documents/{receiptno}")
def get_document(receiptno: str, user: dict = Depends(security_module.get_current_user)):
    try:
        document = receipt_payment_module.get_document(user["companyid"], receiptno)
        if document is None:
            raise HTTPException(status_code=404, detail="수금/지급 전표를 찾을 수 없습니다.")
        return {"success": True, "document": document}
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(status_code=500, detail="수금/지급 상세를 조회하지 못했습니다.") from error


@router.get("/documents/{receiptno}/lock")
def get_document_lock(receiptno: str, user: dict = Depends(security_module.get_current_user)):
    """저장된 전표의 상태 배지 (승인 대기 · 월마감 · 배서 사용 · 증권 처리). 전표를 열 때마다 가볍게 다시 읽는다."""
    try:
        lock = receipt_payment_module.delete_lock(user["companyid"], receiptno)
        if lock is None:
            raise HTTPException(status_code=404, detail="수금/지급 전표를 찾을 수 없습니다.")
        return {"success": True, **lock}
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(status_code=500, detail="전표 상태를 확인하지 못했습니다.") from error


@router.put("/documents")
def save_document(
    data: receipt_payment_module.ReceiptPaymentSaveRequest,
    user: dict = Depends(security_module.get_current_user),
):
    try:
        is_create = not data.receiptno
        amount = sum((row.cashamt + row.instrumentamt + row.bankamt + row.cardamt + row.offsetamt) for row in data.items)
        # 통제 확인(여신: 수금 감액 · 거래처 변경 = 미수 증가)과 저장을 한 트랜잭션으로 (매출 저장과 같음)
        with shared_db.shared_transaction():
            # 승인 대기 중인 수금 전표의 증권은 지급에 쓸 수 없다 (지급 승인요청도 만들지 않는다)
            receipt_payment_module.ensure_source_instruments_free(user["companyid"], [row.model_dump() for row in data.items])
            pending = approval_module.intercept(
                user, "RECEIPT_PAYMENT", "CREATE" if is_create else "UPDATE", "save", {"item": data.model_dump(mode="json")},
                f"{'수금' if data.transactiontype == 'RECEIPT' else '지급'} · {data.customname} · {data.receiptdate} · {amount:,.0f}원"
                + ("" if is_create else f" ({data.receiptno} 수정)"),
                ref_no=None if is_create else data.receiptno, dates=[data.receiptdate],
            )
            if pending:
                return pending
            result = receipt_payment_module.save_document(
                user["companyid"], user.get("companyname") or user["companyid"], data.model_dump(),
                actor=user.get("email"),
            )
        return {"success": True, **result}
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:
        raise HTTPException(status_code=500, detail="수금·지급 전표를 저장하지 못했습니다. 다시 시도해 주세요.") from error


@router.post("/documents/{receiptno}/instrument-process")
def process_instruments(
    receiptno: str,
    data: receipt_payment_module.InstrumentProcessRequest,
    user: dict = Depends(security_module.get_current_user),
):
    """결제·할인·부도·처리취소 (저장된 전표의 증권 행)."""
    try:
        approval_module.assert_no_pending(user, "RECEIPT_PAYMENT", receiptno)   # 승인 대기 중인 전표는 처리 불가
        return {"success": True, **receipt_payment_module.process_instruments(
            user["companyid"], receiptno, data.model_dump(), actor=user.get("email"),
        )}
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except Exception as error:
        raise HTTPException(status_code=500, detail="증권을 처리하지 못했습니다. 다시 시도해 주세요.") from error


@router.delete("/documents/{receiptno}")
def delete_document(receiptno: str, user: dict = Depends(security_module.get_current_user)):
    try:
        # 통제 확인(여신: 수금 삭제 = 미수 증가)과 삭제를 한 트랜잭션으로
        with shared_db.shared_transaction():
            pending = approval_module.intercept(user, "RECEIPT_PAYMENT", "DELETE", "delete", {"receiptno": receiptno},
                                                f"{receiptno} 삭제", ref_no=receiptno)
            if pending:
                return pending
            if not receipt_payment_module.delete_document(user["companyid"], receiptno, actor=user.get("email")):
                raise HTTPException(status_code=404, detail="수금/지급 전표를 찾을 수 없습니다.")
        return {"success": True, "deleted_count": 1}
    except HTTPException:
        raise
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except Exception as error:
        raise HTTPException(status_code=500, detail="수금/지급 전표를 삭제하지 못했습니다.") from error
