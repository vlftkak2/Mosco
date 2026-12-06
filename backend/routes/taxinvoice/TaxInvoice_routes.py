"""세금계산서 발행 API (services/taxinvoice/TaxInvoice.py). 웹훅을 뺀 모든 요청은 로그인한 회사(companyid) 것만 다룬다."""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import security as security_module
from services.taxinvoice import TaxInvoice as tax_module

router = APIRouter(prefix="/api/taxinvoice", tags=["taxinvoice"])


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


class SetupInput(BaseModel):
    manageremail: str = Field(min_length=3, max_length=255)


class IssueGroup(BaseModel):
    customcode: str = Field(min_length=1, max_length=50)
    receiptnos: list[str] = Field(min_length=1, max_length=500)
    email: str = Field(default="", max_length=255)
    email2: str = Field(default="", max_length=255)
    description: str = Field(default="", max_length=150)


class IssueInput(BaseModel):
    writedate: date
    purpose: str = Field(default="CLAIM", pattern=r"^(RECEIPT|CLAIM)$")
    taxtype: str = Field(default="TAXABLE", pattern=r"^(TAXABLE|ZERO_RATE)$")
    groups: list[IssueGroup] = Field(min_length=1, max_length=100)


class PreviewInput(BaseModel):
    writedate: date
    taxtype: str = Field(default="TAXABLE", pattern=r"^(TAXABLE|ZERO_RATE)$")
    groups: list[IssueGroup] = Field(default_factory=list, max_length=100)


class CancelInput(BaseModel):
    writedate: date


@router.get("/setup")
def get_setup(user: dict = Depends(security_module.get_current_user)):
    return _call(tax_module.get_setup, user)


@router.put("/setup")
def save_setup(data: SetupInput, user: dict = Depends(security_module.get_current_user)):
    return _call(tax_module.save_setup, user, data.manageremail)


@router.post("/cert/url")
def certificate_url(user: dict = Depends(security_module.get_current_user)):
    return _call(tax_module.certificate_url, user)


@router.post("/cert/check")
def check_certificate(user: dict = Depends(security_module.get_current_user)):
    return _call(tax_module.check_certificate, user)


@router.get("/targets")
def list_targets(date_from: date = Query(...), date_to: date = Query(...), q: str = Query("", max_length=100),
                 user: dict = Depends(security_module.get_current_user)):
    return _call(tax_module.list_targets, user, date_from, date_to, q)


@router.post("/preview")
def preview(data: PreviewInput, user: dict = Depends(security_module.get_current_user)):
    return _call(tax_module.preview, user, data.model_dump())


@router.post("/issue")
def issue(data: IssueInput, user: dict = Depends(security_module.get_current_user)):
    return _call(tax_module.issue, user, data.model_dump())


@router.get("/invoices")
def list_invoices(date_from: date = Query(...), date_to: date = Query(...), q: str = Query("", max_length=100),
                  user: dict = Depends(security_module.get_current_user)):
    return _call(tax_module.list_invoices, user, date_from, date_to, q)


@router.post("/invoices/{invoiceno}/refresh")
def refresh(invoiceno: str, user: dict = Depends(security_module.get_current_user)):
    return _call(tax_module.refresh, user, invoiceno)


@router.post("/invoices/{invoiceno}/cancel")
def cancel(invoiceno: str, data: CancelInput, user: dict = Depends(security_module.get_current_user)):
    return _call(tax_module.cancel, user, invoiceno, data.writedate)


@router.post("/invoices/{invoiceno}/fail")
def force_fail(invoiceno: str, user: dict = Depends(security_module.get_current_user)):
    """하루가 지나도 결과가 없는 건 실패 처리 (12/06 A안)."""
    return _call(tax_module.force_fail, user, invoiceno)


@router.get("/usage")
def usage(ym: str = Query(..., pattern=r"^\d{4}-\d{2}$"), user: dict = Depends(security_module.get_current_user)):
    return _call(tax_module.usage, user, ym)


# 볼타 웹훅: 로그인 없이 받고 서명(BOLTA_WEBHOOK_SECRET)으로 확인한다. 개발자센터 웹훅 주소 = https://<도메인>/api/taxinvoice/webhook/bolta
@router.post("/webhook/bolta", include_in_schema=False)
async def bolta_webhook(request: Request):
    body = await request.body()
    # DB 작업 · 볼타 조회(최대 15초)가 있으므로 별도 스레드에서 — 이벤트 루프를 막으면 그 워커의 모든 요청이 멈춘다
    status, content = await run_in_threadpool(tax_module.handle_webhook, dict(request.headers), body)
    return JSONResponse(status_code=status, content=content)
