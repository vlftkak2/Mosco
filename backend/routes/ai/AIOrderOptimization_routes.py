"""가공 최적화 API (메뉴: AI_OPTIMIZATION)."""
import asyncio
import logging
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

import security as security_module
from services.ai import AIOrderOptimization as service

router = APIRouter(prefix="/api/ai-optimization", tags=["ai-optimization"])
logger = logging.getLogger(__name__)
require_access = security_module.require_menu_access("AI_OPTIMIZATION")


class LineKey(BaseModel):
    orderid: str = Field(min_length=1, max_length=100)
    lineno: int = Field(gt=0, le=1_000_000)


# 계산 설정 크기 제한: 화면이 보내는 값보다 넉넉하게. 아주 큰 목록 · 문서로 계산 스레드를 오래 붙잡지 못하게 한다.
SETTINGS_MAX_BYTES = 20_000
SETTINGS_MAX_ITEMS = {"splitweights": 20, "newcandidates": 50, "newwidths": 50, "newsizes": 50, "extrawidths": 50,
                      "extralengths": 50, "history_patterns": 10, "excluded_raw": 100}


def _check_settings(value: dict) -> dict:
    import json
    import math
    try:
        text = json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        raise ValueError("계산 설정 값이 올바르지 않습니다. 숫자를 확인해 주세요.")
    if len(text.encode("utf-8")) > SETTINGS_MAX_BYTES:
        raise ValueError("계산할 품목이나 설정이 너무 많습니다. 품목 수를 줄여 다시 계산해 주세요.")
    for key, limit in SETTINGS_MAX_ITEMS.items():
        items = value.get(key)
        if items is not None and (not isinstance(items, list) or len(items) > limit):
            raise ValueError(f"계산 설정 항목이 너무 많습니다. {limit}개 이하로 줄여 주세요.")

    def walk(node):   # 숫자는 유한하고 상식적인 범위만 (폭 · 중량 · 비중 등 모두 1e9 미만)
        if isinstance(node, dict):
            for item in node.values():
                walk(item)
        elif isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, (int, float)) and not isinstance(node, bool):
            if not math.isfinite(node) or abs(node) >= 1e9:
                raise ValueError("계산 설정 숫자가 너무 크거나 올바르지 않습니다.")
    walk(value)
    return value


class AnalyzeRequest(BaseModel):
    keys: list[LineKey] = Field(min_length=1, max_length=50)
    settings: dict = Field(default_factory=dict)
    planno: str = Field(default="", max_length=30)

    @field_validator("settings")
    @classmethod
    def _settings_size(cls, value: dict) -> dict:
        return _check_settings(value)


class SavePlanRequest(AnalyzeRequest):
    status: Literal["DRAFT", "CONFIRMED"] = "DRAFT"
    plan_id: str = Field(default="A", max_length=2)
    description: str | None = Field(default=None, max_length=500)
    # 화면이 보고 있던 계획의 서명 (analyze 결과 plan.signature) → 서버가 다시 계산한 결과와 다르면 저장하지 않는다
    expect: dict | None = None

    @field_validator("expect")
    @classmethod
    def _expect_size(cls, value):
        if value is not None and len(str(value)) > 5_000:
            raise ValueError("계산 결과가 너무 큽니다. 품목 수를 줄여 다시 계산해 주세요.")
        return value


class ReturnRequest(BaseModel):
    keys: list[LineKey] = Field(min_length=1, max_length=200)


class LineUpdate(BaseModel):
    thickness: Decimal | None = Field(default=None, gt=0, max_digits=15, decimal_places=3)
    width: Decimal | None = Field(default=None, gt=0, max_digits=15, decimal_places=3)
    length: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=3)
    quantity: Decimal | None = Field(default=None, gt=0, max_digits=15, decimal_places=3)
    weight_kg: Decimal | None = Field(default=None, gt=0, max_digits=15, decimal_places=3)


def _keys(keys: list[LineKey]):
    return [(k.orderid, k.lineno) for k in keys]


async def _call(fn, *args, fail="요청을 처리하지 못했습니다. 다시 시도해 주세요."):
    try:
        return await asyncio.to_thread(fn, *args)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("AI optimization failed fn=%s error_type=%s", getattr(fn, "__name__", fn), type(exc).__name__)
        raise HTTPException(500, fail) from exc


@router.get("/queue")
async def queue(status: Literal["WAITING", "PLANNED", "ALL"] = "WAITING",
                buyer: str = Query(default="", max_length=100), itemname: str = Query(default="", max_length=150),
                user: dict = Depends(require_access)):
    return await _call(service.list_queue, user["companyid"], status, buyer, itemname, fail="최적화 대기 품목을 불러오지 못했습니다.")


@router.post("/analyze")
async def analyze(payload: AnalyzeRequest, user: dict = Depends(require_access)):
    return await _call(service.analyze, user["companyid"], _keys(payload.keys), payload.settings, payload.planno,
                       fail="가공 최적화 계산에 실패했습니다.")


@router.get("/history")
async def history(kind: Literal["purchase", "sales", "processing"], material: Literal["COIL", "SHEET"] = "COIL",
                  itemname: str = Query(default="", max_length=150), months: int = Query(default=0, ge=0, le=120),
                  q: str = Query(default="", max_length=100),
                  name_exact: bool = Query(default=False),
                  productname: str = Query(default="", max_length=150), steelgrade: str = Query(default="", max_length=100),
                  surface: str = Query(default="", max_length=100), warehouse: str = Query(default="", max_length=100),
                  thickness_from: Decimal | None = Query(default=None, ge=0, le=1000), thickness_to: Decimal | None = Query(default=None, ge=0, le=1000),
                  width: Decimal | None = Query(default=None, ge=0, le=100000), length: Decimal | None = Query(default=None, ge=0, le=100000),
                  user: dict = Depends(require_access)):
    filters = {"name_exact": name_exact, "productname": productname, "steelgrade": steelgrade, "surface": surface, "warehouse": warehouse,
               "thickness_from": thickness_from, "thickness_to": thickness_to, "width": width, "length": length}
    return await _call(service.history, user["companyid"], kind, material, itemname, months, q, 200, filters, fail="이력을 불러오지 못했습니다.")


@router.get("/plans")
async def plans(status: Literal["OPEN", "DRAFT", "CONFIRMED", "DONE", "ALL"] = "OPEN", user: dict = Depends(require_access)):
    return await _call(service.list_plans, user["companyid"], status, fail="가공 계획을 불러오지 못했습니다.")


@router.get("/plans/{planno}")
async def plan_detail(planno: str, user: dict = Depends(require_access)):
    result = await _call(service.get_plan, user["companyid"], planno, fail="가공 계획을 불러오지 못했습니다.")
    if result is None:
        raise HTTPException(404, "가공 계획을 찾을 수 없습니다.")
    return result


@router.post("/plans")
async def save_plan(payload: SavePlanRequest, user: dict = Depends(require_access)):
    body = {"planno": payload.planno, "status": payload.status, "keys": _keys(payload.keys),
            "settings": payload.settings, "plan_id": payload.plan_id, "description": payload.description, "expect": payload.expect}
    return await _call(service.save_plan, user["companyid"], str(user.get("companyname") or ""), body, user["email"],
                       fail="가공 계획을 저장하지 못했습니다.")


@router.post("/plans/{planno}/cancel")
async def cancel_plan(planno: str, user: dict = Depends(require_access)):
    done = await _call(service.cancel_plan, user["companyid"], planno, user["email"], fail="가공 계획을 취소하지 못했습니다.")
    if not done:
        raise HTTPException(404, "가공 계획을 찾을 수 없습니다.")
    return {"planno": planno, "cancelled": True}


@router.post("/return")
async def return_lines(payload: ReturnRequest, user: dict = Depends(require_access)):
    return await _call(service.return_lines, user["companyid"], _keys(payload.keys), user["email"],
                       fail="주문서 관리로 돌려보내지 못했습니다.")


@router.put("/lines/{orderid}/{lineno}")
async def update_line(orderid: str, lineno: int, payload: LineUpdate, user: dict = Depends(require_access)):
    # 보내지 않았거나 null 인 값은 바꾸지 않는다 (null 로 기존 값을 지우지 못하게)
    values = {key: value for key, value in payload.model_dump(exclude_unset=True).items() if value is not None}
    done = await _call(service.update_line, user["companyid"], orderid, lineno, values, user["email"], fail="품목 값을 저장하지 못했습니다.")
    if not done:
        raise HTTPException(404, "품목을 찾을 수 없습니다.")
    return {"orderid": orderid, "lineno": lineno, "updated": True}
