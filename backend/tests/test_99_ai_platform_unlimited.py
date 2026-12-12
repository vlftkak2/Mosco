"""AI 사용 한도 (12/12 결정): 횟수 · 예산 한도 없음. 모스코 · 모스코 사업장은 제한 없이, 고객사는 충전금 잔액이 있는 만큼 쓴다
(잔액으로 막는 것은 test_99_prepaid). 동시 실행 칸 제한(기술 보호)만 남는다.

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


def _crowd_today(table, companyid, email, count=250):
    """오늘 이 회사 · 이 사람이 이미 많이 쓴 것처럼 끝난 기록을 쌓는다 (예전 하루 한도 100회 · 200회를 넘게)."""
    ids = [str(uuid.uuid4()) for _ in range(count)]
    with db.connect() as connection, connection.cursor() as cursor:
        if table == "aiorderusage01t":
            user_hash = AIOrder._hash_secret(f"user|{companyid}|{email}")
            cursor.execute(
                """INSERT INTO aiorderusage01t (request_hash, companyid, companyname, user_hash, usage_day, usage_month, status, model,
                                                reserved_usd, estimated_cost_usd, request_id, created_at)
                   SELECT md5(r), %s, %s, %s, (now() AT TIME ZONE 'Asia/Seoul')::date, date_trunc('month', now() AT TIME ZONE 'Asia/Seoul')::date,
                          'failed', 'm', 50, 0, r::uuid, now() FROM unnest(%s::text[]) AS r""",
                (companyid, companyid, user_hash, ids))
        else:
            cursor.execute(
                """INSERT INTO aichatusage01t (request_id, companyid, companyname, username, user_email, usage_day, usage_month, question, status,
                                               model, reserved_usd, estimated_cost_usd, createdat)
                   SELECT r::uuid, %s, %s, 'm', %s, (now() AT TIME ZONE 'Asia/Seoul')::date, date_trunc('month', now() AT TIME ZONE 'Asia/Seoul')::date,
                          'q', 'complete', 'm', 0, 50, now() FROM unnest(%s::text[]) AS r""",
                (companyid, companyid, email, ids))
    return ids


@pytest.mark.parametrize("companyid", [PLATFORM, CUSTOMER])
def test_order_has_no_count_or_budget_limit(made, monkeypatch, companyid):
    """오늘 250번 · 실패 비용 12,500달러가 쌓여 있어도 주문서인식을 받는다 (모스코 쪽 · 고객사 모두)."""
    assert one("SELECT 1 AS x FROM company01t WHERE companyid = %s", (companyid,)), "시험 DB 에 회사가 있어야 한다"
    monkeypatch.setattr(AIOrder.Prepaid, "ai_check", lambda *a, **k: None)   # 잔액 검사는 test_99_prepaid 에서
    email = f"unlimited.{uuid.uuid4().hex[:8]}@mosco-test.local"
    made.extend(_crowd_today("aiorderusage01t", companyid, email))
    _order(companyid, email, made)


@pytest.mark.parametrize("companyid", [PLATFORM, CUSTOMER])
def test_chat_has_no_count_or_budget_limit(made, monkeypatch, companyid):
    """오늘 250번 · 이번 달 12,500달러가 쌓여 있어도 AI 업무비서 질문을 받는다."""
    monkeypatch.setattr(AIChat.Prepaid, "ai_check", lambda *a, **k: None)
    email = f"unlimited.{uuid.uuid4().hex[:8]}@mosco-test.local"
    made.extend(_crowd_today("aichatusage01t", companyid, email))
    _chat(companyid, email, made)

