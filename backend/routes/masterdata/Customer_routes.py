from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from typing import List

# 모듈 임포트 (이름 충돌을 피하기 위해 as 사용)
from services.masterdata import Customer as customer_module
import security as security_module
from services.control import Approval as approval_module
from services.receiptpayment import CustomerLedger as ledger_module

router = APIRouter(
    prefix="/api",
    tags=["customer"],
)

# 거래처 등록 · 수정 · 일괄등록 · 기초잔액 반영은 거래처관리(DATA_CUSTOMER) 권한만 할 수 있다.
# 거래처 목록(/api/list)은 거래처를 골라 쓰는 화면(매입 · 매출 · 기초재고 · 수금지급)도 조회한다.
CUSTOMER_LIST_MENUS = ("DATA_CUSTOMER", "INBOUND_REGISTER", "OUTBOUND_REGISTER", "STOCK_INITIAL",
                       "RECEIPT_PAYMENT")
require_customer_master = security_module.require_menu_access("DATA_CUSTOMER")

class CustomerBulkCreateRequest(BaseModel):
    customers: List[customer_module.CustomModifyRequest] = Field(..., min_items=1, max_items=10000)


@router.get("/next-code")
def get_next_customer_code(user: dict = Depends(require_customer_master)):
    result = customer_module.CustomerNextCode(user["companyid"])
    if not result["success"]:
        raise HTTPException(status_code=500, detail=result["message"])
    return result


@router.get("/banks")
def get_banks(user: dict = Depends(require_customer_master)):
    result = customer_module.BankList(user["companyid"])
    if not result["success"]:
        raise HTTPException(status_code=500, detail=result["error"])
    return result


@router.get("/managers")
def get_customer_managers(user: dict = Depends(require_customer_master)):
    result = customer_module.CustomerManagerList(user["companyid"])
    if not result["success"]:
        raise HTTPException(status_code=500, detail=result["error"])
    return result


def _intercept(*args, **kwargs):
    """승인 통제 검사 (대기 중인 요청이 걸린 거래처 · 승인자 없음 등은 400 으로 알려 준다)."""
    try:
        return approval_module.intercept(*args, **kwargs)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


# 고객 생성 API
# customer_module 안에 있는 CustomModifyRequest 클래스를 데이터 규격으로 사용합니다.
@router.post("/create")
def create_customer(
    data: customer_module.CustomModifyRequest,
    user: dict = Depends(require_customer_master),
):
    data.companyid = user["companyid"]
    data.companyname = user.get("companyname") or user["companyid"]
    # 승인 통제: 거래처 등록이 통제 대상이면 승인요청으로 보관 (승인되면 등록)
    pending = _intercept(user, "CUSTOMER", "CREATE", "create", {"item": data.model_dump(mode="json")},
                                        f"{data.customername} ({data.customercode or '코드 자동'})")
    if pending:
        return pending
    result = customer_module.CustomerCreate(data, actor=user.get("email"))
    
    # 실패: 사유를 그대로 보여 준다 (401 은 로그인 만료로 오해되므로 400)
    if not result["success"]:
        raise HTTPException(status_code=400, detail=result["message"])
        
    return result


@router.post("/bulk-create")
def bulk_create_customers(
    data: CustomerBulkCreateRequest,
    user: dict = Depends(require_customer_master),
):
    companyname = user.get("companyname") or user["companyid"]
    for customer in data.customers:
        customer.companyid = user["companyid"]
        customer.companyname = companyname
    first = data.customers[0].customername if data.customers else ""
    try:   # 같은 거래처명 (이미 등록 · 승인 대기 · 파일 안): 승인요청을 만들기 전에 막는다
        customer_module.ensure_bulk_names_free(user["companyid"], data.customers)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    pending = _intercept(user, "CUSTOMER", "CREATE", "bulk_create",
                                        {"items": [customer.model_dump(mode="json") for customer in data.customers]},
                                        f"엑셀 일괄 등록 {len(data.customers)}건 ({first}{' 외' if len(data.customers) > 1 else ''})")
    if pending:
        return pending
    result = customer_module.CustomerBulkCreate(data.customers, actor=user.get("email"))
    if not result["success"]:
        raise HTTPException(status_code=400, detail=result["message"])
    return result


# 고객 수정 API
# customer_module 안에 있는 CustomModifyRequest 클래스를 데이터 규격으로 사용합니다.
@router.post("/update")
def update_customer(
    data: customer_module.CustomModifyRequest,
    user: dict = Depends(require_customer_master),
):
    data.companyid = user["companyid"]
    pending = _intercept(user, "CUSTOMER", "UPDATE", "update",
                                        {"item": data.model_dump(mode="json"), "update_opening": True},
                                        f"{data.customername} ({data.customercode}) 수정", ref_no=data.customercode)
    if pending:
        return pending
    result = customer_module.CustomerModify(
        data,
        actor=user.get("email"),
        update_opening_balances=True,   # 기초잔액 · 여신한도도 거래처등록 권한으로 수정 (막으려면 결재설정 › 결재 · 통제 › 승인 통제 › 거래처 수정 승인)
    )
    
    # 실패: 사유를 그대로 보여 준다 (401 은 로그인 만료로 오해되므로 400)
    if not result["success"]:
        raise HTTPException(status_code=400, detail=result["message"])
        
    return result

# 고객 조회 API
# customer_module 안에 있는 CustomerList 함수를 사용합니다.
@router.get("/list")
def get_customers(
    user: dict = Depends(security_module.require_any_menu_access(*CUSTOMER_LIST_MENUS)),
    search_keyword: str = Query(None, max_length=200),
    status: str = Query(None),
    tradetype: str = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    include_total: bool = Query(True),
):
    result = customer_module.CustomerList(
        companyid=user["companyid"],
        search_keyword=search_keyword,
        status=status,
        tradetype=tradetype,
        page=page,
        page_size=page_size,
        include_total=include_total,
    )
    
    if not result["success"]:
        raise HTTPException(status_code=404, detail=result["error"])
        
    return result


@router.get("/customer-balance")
def get_customer_balance(
    customercode: str = Query(..., min_length=1, max_length=100),
    user: dict = Depends(require_customer_master),
):
    """거래처 사용중지 전 경고용: 현재 미수 · 미지급 잔액 (부가세 포함 = 실제 받을 · 줄 돈, 읽기 전용, 로그인 회사 거래처만)."""
    try:
        return {"success": True, **ledger_module.customer_balance(user["companyid"], customercode, with_vat=True)}
    except Exception as error:
        raise HTTPException(status_code=500, detail="거래처 잔액을 조회하지 못했습니다.") from error


@router.get("/export")
def export_customers(
    user: dict = Depends(require_customer_master),
    search_keyword: str = Query(None, max_length=200),
    status: str = Query(None),
    tradetype: str = Query(None),
):
    result = customer_module.CustomerExport(
        companyid=user["companyid"],
        search_keyword=search_keyword,
        status=status,
        tradetype=tradetype,
    )
    if not result["success"]:
        raise HTTPException(status_code=500, detail=result["error"])
    return result


# ---------------------------------------------------------------------------
# 기초잔액 일괄 반영: 양식 받기(GET) / 미리보기·반영(POST dry_run)
# ---------------------------------------------------------------------------
class OpeningBalanceApplyRequest(BaseModel):
    rows: List[customer_module.OpeningBalanceRow] = Field(..., min_length=1, max_length=20000)
    dry_run: bool = True


@router.get("/opening-balances")
def get_opening_balances(user: dict = Depends(require_customer_master)):
    try:
        return {"success": True, "items": customer_module.OpeningBalanceList(user["companyid"])}
    except Exception as error:
        raise HTTPException(status_code=500, detail="기초잔액 양식을 만들지 못했습니다.") from error


@router.post("/opening-balances")
def apply_opening_balances(data: OpeningBalanceApplyRequest, user: dict = Depends(require_customer_master)):
    if not data.dry_run:
        try:   # 승인 대기 중인 요청 검사는 OpeningBalanceApply 가 금액이 바뀌는 거래처만 골라서 한다 (파일 전체가 아니라)
            # 거래처 '수정' 통제가 켜져 있으면 일괄반영은 승인을 우회하므로 막는다 (개별 수정은 승인요청으로)
            approval_module.ensure_bulk_allowed(user, "CUSTOMER", "UPDATE", "기초잔액 일괄반영")
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
    try:
        result = customer_module.OpeningBalanceApply(user["companyid"], data.rows, data.dry_run, user.get("email"))
    except Exception as error:
        raise HTTPException(status_code=500, detail="기초잔액을 반영하지 못했습니다. 변경 사항은 모두 취소했습니다.") from error
    if not result.get("success"):
        raise HTTPException(status_code=409 if result.get("pending") else 422, detail=result.get("message") or "업로드 파일을 확인해 주세요.")
    return result
