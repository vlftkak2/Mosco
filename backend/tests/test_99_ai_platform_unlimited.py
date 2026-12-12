"""AI 사용 한도 (12/12 결정): 모스코 · 모스코 사업장은 횟수 · 예산 제한 없이, 고객사는 하루 횟수 · 충전금 잔액으로만 막는다.

예전에는 모스코 쪽 주문서인식 월 예산(20달러, 실패도 건당 0.5달러로 셈)과 AI 업무비서 전체 월 예산(10달러, 모든 회사 합계)이 있어
실제 비용이 거의 없어도 그 달 AI 가 막힐 수 있었다.
"""
import uuid

import pytest

import db
from helpers import T01_MASTER, one
from services.ai import AIChat, AIOrder

PLATFORM, CUSTOMER = "001", "T01"


@pytest.fixture
def made():
    ids = []
    yield ids
    with db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("DELETE FROM aiorderusage01t WHERE request_id::text = ANY(%s)", (ids,))
        cursor.execute("DELETE FROM aichatusage01t WHERE request_id::text = ANY(%s)", (ids,))


def _order(companyid, email, ids):
    rid = str(uuid.uuid4())
    ids.append(rid)
    AIOrder._reserve_request(companyid, companyid, email, uuid.uuid4().hex, rid)
    return rid


def _chat(companyid, email, ids):
    rid = str(uuid.uuid4())
    ids.append(rid)
    AIChat._reserve(companyid, companyid, "m", email, rid, "q")
    return rid


def test_platform_side_has_no_order_limits(made, monkeypatch):
    """모스코: 하루 횟수를 넘어도, 이번 달 실패 · 비용이 많이 쌓여 있어도 분석을 받는다."""
    assert one("SELECT 1 AS x FROM company01t WHERE companyid = %s", (PLATFORM,)), "시험 DB 에 001 이 있어야 한다"
    monkeypatch.setattr(AIOrder, "DAILY_LIMIT", 1)
    monkeypatch.setattr(AIOrder, "COMPANY_DAILY_LIMIT", 1)
    email = f"unlimited.{uuid.uuid4().hex[:8]}@mosco-test.local"
    for _ in range(3):
        rid = _order(PLATFORM, email, made)
        with db.connect() as connection, connection.cursor() as cursor:   # 실패 · 비싼 기록으로 남김 (예전 월 예산이면 막혔을 양)
            cursor.execute("UPDATE aiorderusage01t SET status = 'failed', reserved_usd = 50 WHERE request_id = %s", (rid,))
    assert len(made) == 3


def test_customer_keeps_daily_limit_for_order(made, monkeypatch):
    monkeypatch.setattr(AIOrder, "DAILY_LIMIT", 1)
    monkeypatch.setattr(AIOrder.Prepaid, "ai_check", lambda *a, **k: None)   # 잔액 검사는 test_99_prepaid 에서
    with db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("DELETE FROM aiorderusage01t WHERE companyid = %s", (CUSTOMER,))
    _order(CUSTOMER, T01_MASTER, made)
    with pytest.raises(AIOrder.AIOrderError, match="오늘 분석 한도"):
        _order(CUSTOMER, T01_MASTER, made)


def test_platform_side_has_no_chat_limits(made, monkeypatch):
    """모스코: AI 업무비서도 하루 횟수 · 월 예산 없이 (모든 회사 합계 월 예산이 차 있어도)."""
    monkeypatch.setattr(AIChat, "USER_DAILY_LIMIT", 1)
    monkeypatch.setattr(AIChat, "COMPANY_DAILY_LIMIT", 1)
    monkeypatch.setattr(AIChat, "MAX_CONCURRENT_PER_USER", 100)
    monkeypatch.setattr(AIChat, "MAX_CONCURRENT_GLOBAL", 100)
    email = f"unlimited.{uuid.uuid4().hex[:8]}@mosco-test.local"
    for _ in range(3):
        rid = _chat(PLATFORM, email, made)
        with db.connect() as connection, connection.cursor() as cursor:
            cursor.execute("UPDATE aichatusage01t SET status = 'complete', estimated_cost_usd = 50, reserved_usd = 0 WHERE request_id = %s", (rid,))
    assert len(made) == 3


def test_customer_chat_daily_limit_and_no_shared_budget(made, monkeypatch):
    """고객사: 하루 횟수는 그대로. 다른 회사가 많이 써도(예전 전체 월 예산) 막히지 않는다."""
    monkeypatch.setattr(AIChat, "USER_DAILY_LIMIT", 2)
    monkeypatch.setattr(AIChat, "MAX_CONCURRENT_PER_USER", 100)
    monkeypatch.setattr(AIChat, "MAX_CONCURRENT_GLOBAL", 100)
    monkeypatch.setattr(AIChat.Prepaid, "ai_check", lambda *a, **k: None)
    with db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("DELETE FROM aichatusage01t WHERE companyid = %s", (CUSTOMER,))
    other = f"unlimited.{uuid.uuid4().hex[:8]}@mosco-test.local"
    rid = _chat(PLATFORM, other, made)
    with db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("UPDATE aichatusage01t SET status = 'complete', estimated_cost_usd = 500, reserved_usd = 0 WHERE request_id = %s", (rid,))
    _chat(CUSTOMER, T01_MASTER, made)
    _chat(CUSTOMER, T01_MASTER, made)
    with pytest.raises(AIChat.AIChatError, match="질문 한도"):
        _chat(CUSTOMER, T01_MASTER, made)
