"""전자결재 API (services/eapproval/EApproval.py)."""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

import security as security_module
from services.eapproval import ApprovalBox as approval_box
from services.eapproval import EApproval as eapproval_module

router = APIRouter(prefix="/api/eapproval", tags=["eapproval"])


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


class DocInput(BaseModel):
    formcode: str = Field(min_length=1, max_length=20)
    content: dict = Field(default_factory=dict)
    docno: str | None = Field(default=None, max_length=30)


class CommentInput(BaseModel):
    comment: str = Field(default="", max_length=500)


class AdminInput(BaseModel):
    forms: list[dict] | None = Field(default=None, max_length=20)
    year: int | None = Field(default=None, ge=2000, le=2100)
    leaves: list[dict] | None = Field(default=None, max_length=2000)
    times: dict | None = None   # 반차 · 반반차 시간대 {HALF_AM: [{from, to}], HALF_PM: [...], QUARTER: [...]}


@router.get("/summary")
def summary(user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.summary, user)


@router.get("/notify-stamp")
def notify_stamp(user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.notify_stamp, user)


@router.get("/forms")
def forms(user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.forms_for_writer, user)


@router.get("/leave")
def leave(year: int | None = Query(None, ge=2000, le=2100), user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.leave_status, user, year)


@router.get("/my-leave")
def my_leave(year: int | None = Query(None, ge=2000, le=2100), user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.my_leave, user, year)


@router.get("/leave-ledger")
def leave_ledger(year: int | None = Query(None, ge=2000, le=2100), user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.leave_ledger, user, year)


@router.get("/leave-ledger/docs")
def ledger_leaves(email: str = Query(..., min_length=1, max_length=100), year: int = Query(..., ge=2000, le=2100),
                  user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.ledger_leaves, user, email, year)


@router.post("/leave-ledger/docs/{docno}/cancel")
def cancel_leave(docno: str, data: CommentInput, user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.cancel_leave, user, docno, data.comment)


@router.get("/docs")
def list_docs(
    box: str = Query("mine", pattern="^(drafts|mine|todo|done)$"),
    status: str = Query("", max_length=12), formcode: str = Query("", max_length=20), q: str = Query("", max_length=100),
    date_from: date | None = Query(None), date_to: date | None = Query(None),
    page: int = Query(1, ge=1), page_size: int = Query(30, ge=1, le=200),
    user: dict = Depends(security_module.get_current_user),
):
    return _call(eapproval_module.list_docs, user, box, status, formcode, q, date_from, date_to, page, page_size)


# 결재함 · 보낸문서함 한 목록 (결재 문서 + 통제 승인요청) — services/eapproval/ApprovalBox.py
#  category: '' · DOC · DOC:<양식> · CONTROL · CONTROL:<통제 대상>
@router.get("/box")
def list_box(
    box: str = Query("todo", pattern="^(todo|done|mine)$"),
    status: str = Query("", max_length=12), category: str = Query("", max_length=40), q: str = Query("", max_length=100),
    date_from: date | None = Query(None), date_to: date | None = Query(None),
    page: int = Query(1, ge=1), page_size: int = Query(30, ge=1, le=200),
    user: dict = Depends(security_module.get_current_user),
):
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="시작일은 종료일보다 늦을 수 없습니다.")
    return _call(approval_box.list_box, user, box, status, category, q, date_from, date_to, page, page_size)


@router.get("/docs/{docno}")
def get_doc(docno: str, user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.get_doc, user, docno)


@router.post("/docs/draft")
def save_draft(data: DocInput, user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.save_draft, user, data.formcode, data.content, data.docno)


@router.post("/docs/submit")
def submit(data: DocInput, user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.submit, user, data.formcode, data.content, data.docno)


@router.delete("/docs/{docno}")
def delete_draft(docno: str, user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.delete_draft, user, docno)


@router.post("/docs/{docno}/approve")
def approve(docno: str, data: CommentInput, user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.approve, user, docno, data.comment)


@router.post("/docs/{docno}/reject")
def reject(docno: str, data: CommentInput, user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.reject, user, docno, data.comment)


@router.post("/docs/{docno}/withdraw")
def withdraw(docno: str, user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.withdraw, user, docno)


@router.get("/admin")
def admin(year: int | None = Query(None, ge=2000, le=2100), user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.admin_settings, user, year)


@router.put("/admin")
def save_admin(data: AdminInput, user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.save_admin, user, data.forms, data.year, data.leaves, data.times)


class FormInput(BaseModel):
    formname: str = Field(min_length=1, max_length=100)
    fields: list[dict] = Field(default_factory=list, max_length=30)
    template: str = Field(default="", max_length=200_000)
    category: str = Field(default="", max_length=20)


class CategoryInput(BaseModel):
    category: str = Field(default="", max_length=20)


class CategoriesInput(BaseModel):
    items: list[dict] = Field(default_factory=list, max_length=20)


class TemplateInput(BaseModel):
    template: str = Field(default="", max_length=200_000)


@router.post("/admin/forms")
def create_form(data: FormInput, user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.create_form, user, data.formname, data.fields, data.template, data.category)


@router.put("/admin/forms/{formcode}")
def update_form(formcode: str, data: FormInput, user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.update_form, user, formcode, data.formname, data.fields, data.template, data.category)


@router.put("/admin/categories")
def save_categories(data: CategoriesInput, user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.save_categories, user, data.items)


@router.put("/admin/forms/{formcode}/category")
def set_form_category(formcode: str, data: CategoryInput, user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.set_form_category, user, formcode, data.category)


@router.delete("/admin/forms/{formcode}")
def delete_form(formcode: str, user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.delete_form, user, formcode)


@router.post("/admin/forms/preview")
def preview_template(data: TemplateInput, user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.preview_template, user, data.template)


class ApproverInput(BaseModel):
    step: int = Field(ge=1, le=50)
    approver: str = Field(min_length=1, max_length=100)


@router.get("/admin/pending")
def admin_pending(
    q: str = Query("", max_length=100), formcode: str = Query("", max_length=20),
    date_from: date | None = Query(None), date_to: date | None = Query(None),
    page: int = Query(1, ge=1), page_size: int = Query(30, ge=1, le=200),
    user: dict = Depends(security_module.get_current_user),
):
    return _call(eapproval_module.admin_pending, user, q, formcode, date_from, date_to, page, page_size)


@router.post("/admin/docs/{docno}/approver")
def admin_change_approver(docno: str, data: ApproverInput, user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.admin_change_approver, user, docno, data.step, data.approver)


@router.post("/admin/docs/{docno}/reject")
def admin_force_reject(docno: str, data: CommentInput, user: dict = Depends(security_module.get_current_user)):
    return _call(eapproval_module.admin_force_reject, user, docno, data.comment)
