"""요금 단가 · 충전금 API (services/masterdata/Prepaid.py).
/api/prepaid-admin : 모스코 전용 (충전금관리 PREPAID_BALANCE) — 단가 · 충전 · 환불은 여기서만
/api/prepaid       : 고객사 (충전금내역 PLAN_USAGE) — 자기 회사 조회 · 충전 요청 · 요청 취소만"""
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

import security as security_module
from services.masterdata import Prepaid as prepaid

admin = APIRouter(
    prefix="/api/prepaid-admin", tags=["prepaid"],
    dependencies=[Depends(security_module.audit_platform_access), Depends(security_module.require_platform_company),
                  Depends(security_module.require_menu_access("PREPAID_BALANCE"))],
)
router = APIRouter(prefix="/api/prepaid", tags=["prepaid"], dependencies=[Depends(security_module.require_menu_access("PLAN_USAGE"))])


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs) or {"success": True}
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


def _actor(user: dict) -> str:
    return str(user.get("email") or "")


class Entry(BaseModel):
    companyid: str = Field(min_length=1, max_length=50)
    entrytype: Literal["CHARGE", "PAYBACK"]                   # 입금 충전 · 환불
    qty: int = Field(ge=1, le=100_000_000)                    # 금액 (원, 부가세 별도)
    ledgerdate: date | None = None
    depositor: str = Field(default="", max_length=50)
    memo: str = Field(default="", max_length=200)
    requestid: int | None = None
    request_key: str = Field(min_length=8, max_length=64)     # 두 번 눌러도 한 번만


class Memo(BaseModel):
    memo: str = Field(default="", max_length=200)


class DefaultRates(BaseModel):
    issue_fee: int = Field(ge=0, le=100_000)
    amend_fee: int = Field(ge=0, le=100_000)
    overdraft: int = Field(ge=0, le=10_000_000)
    low_balance: int = Field(ge=0, le=10_000_000)
    ai_markup_pct: int = Field(ge=100, le=1000)               # AI 원가 배수 % (200 = 2배)
    usd_krw: int = Field(ge=500, le=5000)                     # 환율 (원/달러)
    charge_amounts: list[int] = Field(min_length=1, max_length=6)
    bank_info: str = Field(default="", max_length=200)


class CompanyRates(BaseModel):
    prepaid: bool
    issue_fee: int | None = Field(default=None, ge=0, le=100_000)
    amend_fee: int | None = Field(default=None, ge=0, le=100_000)
    overdraft: int | None = Field(default=None, ge=0, le=10_000_000)


class ChargeRequest(BaseModel):
    qty: int = Field(ge=1, le=100_000_000)
    depositor: str = Field(min_length=1, max_length=50)


@admin.get("")
def admin_list(q: str = Query(default="", max_length=50), status: Literal["", "low", "prepaid", "postpaid"] = Query(default=""),
               page: int = Query(default=1, ge=1, le=100_000), size: int = Query(default=15, ge=1, le=100)):
    return _call(prepaid.admin_list, q, status, page, size)


@admin.get("/alerts")
def admin_alerts():
    return _call(prepaid.alerts_admin)


@admin.get("/history")
def admin_history(companyid: str = Query(max_length=50), date_from: date = Query(), date_to: date = Query(),
                  page: int = Query(default=1, ge=1, le=100_000), size: int = Query(default=15, ge=1, le=100)):
    return _call(prepaid.history, companyid, date_from, date_to, page, size, admin=True)


@admin.post("/entries")
def add_entry(data: Entry, user: dict = Depends(security_module.get_current_user)):
    return _call(prepaid.add_entry, _actor(user), data.model_dump())


@admin.post("/entries/{ledgerid}/cancel")
def cancel_entry(ledgerid: int, data: Memo, user: dict = Depends(security_module.get_current_user)):
    return _call(prepaid.cancel_entry, _actor(user), ledgerid, data.memo)


@admin.post("/requests/{requestid}/reject")
def reject_request(requestid: int, data: Memo, user: dict = Depends(security_module.get_current_user)):
    return _call(prepaid.close_request, _actor(user), requestid, "REJECTED", None, data.memo)


@admin.get("/rates")
def get_rates(companyid: str = Query(default=prepaid.DEFAULT, max_length=50)):
    return _call(prepaid.get_rates, companyid)


@admin.put("/rates")
def save_default(data: DefaultRates, user: dict = Depends(security_module.get_current_user)):
    if any(not 1 <= v <= 100_000_000 for v in data.charge_amounts):
        raise HTTPException(status_code=400, detail="충전 금액을 확인해 주세요.")
    return _call(prepaid.save_default, _actor(user), data.model_dump())


@admin.put("/rates/{companyid}")
def save_company(companyid: str, data: CompanyRates, user: dict = Depends(security_module.get_current_user)):
    return _call(prepaid.save_company, _actor(user), companyid, data.model_dump())


@router.get("/my")
def my(date_from: date = Query(), date_to: date = Query(), user: dict = Depends(security_module.get_current_user)):
    return _call(prepaid.my, user["companyid"], date_from, date_to)


@router.get("/my/alert")
def my_alert(user: dict = Depends(security_module.get_current_user)):
    return _call(prepaid.alert_mine, user["companyid"])


@router.get("/my/history")
def my_history(date_from: date = Query(), date_to: date = Query(), page: int = Query(default=1, ge=1, le=100_000),
               size: int = Query(default=15, ge=1, le=100), q: str = Query(default="", max_length=50),
               user: dict = Depends(security_module.get_current_user)):
    return _call(prepaid.history, user["companyid"], date_from, date_to, page, size, q)


@router.post("/my/requests")
def create_request(data: ChargeRequest, user: dict = Depends(security_module.get_current_user)):
    return _call(prepaid.create_request, user, data.qty, data.depositor)


@router.post("/my/requests/{requestid}/cancel")
def cancel_request(requestid: int, user: dict = Depends(security_module.get_current_user)):
    return _call(prepaid.close_request, _actor(user), requestid, "CANCELED", user["companyid"])
