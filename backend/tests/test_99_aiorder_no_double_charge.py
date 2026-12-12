"""AI 주문서인식: 같은 파일 유료 분석이 두 번 돌지 않게 (12/12).

화면이 먼저 끝나(시간 초과 · 연결 끊김) 사용자가 다시 눌러도, 같은 사람 · 같은 파일의 분석이 아직 진행 중이면
새로 분석하지 않고 409 로 알린다. 끝난 뒤 다시 누르면 저장된 결과를 비용 없이 돌려준다.
AI 호출은 가짜(실제 비용 없음), 예약 · 기록 · 충전금 차감 호출은 실제 함수.
"""
import asyncio
import io
import json
from datetime import datetime, timedelta

import pytest
from PIL import Image

import db
from helpers import T02_MASTER
from services.ai import AIOrder

C = "T02"
EMPTY = {"header": {"buyer": "시험상사", "recipient": None, "order_date": None, "due_date": None, "delivery_location": None,
                    "needs_review": False, "review_reasons": [], "source_locations": []}, "items": []}


def _png(color):
    out = io.BytesIO()
    Image.new("RGB", (64, 64), color).save(out, format="PNG")
    return out.getvalue()


def _clean():
    with db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("DELETE FROM aiorderusage01t WHERE companyid = %s", (C,))
        cursor.execute("DELETE FROM aiorderanalysis01t WHERE companyid = %s", (C,))


class FakeAI:
    """responses.create 가 gate 가 열릴 때까지 기다린다 → 분석 '진행 중' 상태를 만든다."""
    calls = 0
    gate: asyncio.Event | None = None
    entered: asyncio.Event | None = None

    def __init__(self, **_):
        self.responses = self

    async def create(self, **_):
        FakeAI.calls += 1
        if FakeAI.entered:
            FakeAI.entered.set()
        if FakeAI.gate:
            await FakeAI.gate.wait()
        usage = type("U", (), {"input_tokens": 1000, "output_tokens": 100, "input_tokens_details": None, "output_tokens_details": None})()
        return type("R", (), {"usage": usage, "status": "completed", "output_text": json.dumps(EMPTY)})()

    async def close(self):
        return None


@pytest.fixture
def ai(monkeypatch):
    _clean()
    charged = []
    FakeAI.calls, FakeAI.gate, FakeAI.entered = 0, None, None
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(AIOrder, "AsyncOpenAI", FakeAI)
    monkeypatch.setattr(AIOrder.Prepaid, "ai_check", lambda *a, **k: None)
    monkeypatch.setattr(AIOrder.Prepaid, "ai_use", lambda cursor, companyid, kind, request_id, *a: charged.append(request_id))
    yield charged
    _clean()


def analyze(data, key):
    return AIOrder.analyze_order_document(
        companyid=C, companyname="T02", username="m", user_email=T02_MASTER, idempotency_key=key,
        filename="order.png", extension=".png", data=data, mime_type="image/png",
    )


def statuses():
    with db.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT status FROM aiorderanalysis01t WHERE companyid = %s ORDER BY created_at", (C,))
        audit = [r[0] for r in cursor.fetchall()]
        cursor.execute("SELECT status FROM aiorderusage01t WHERE companyid = %s ORDER BY created_at", (C,))
        return audit, [r[0] for r in cursor.fetchall()]


def test_same_file_while_running_is_refused_and_charged_once(ai):
    """첫 분석이 진행 중일 때 같은 파일 다시 분석 → 409 (AI 호출 · 차감 없음). 다른 파일은 그대로 분석.
    첫 분석이 끝난 뒤 같은 파일 → 저장된 결과(무료)."""
    a, b = _png("white"), _png("black")

    async def run():
        FakeAI.gate, FakeAI.entered = asyncio.Event(), asyncio.Event()
        first = asyncio.create_task(analyze(a, "k1"))
        await asyncio.wait_for(FakeAI.entered.wait(), 30)
        with pytest.raises(AIOrder.AIOrderError) as refused:
            await analyze(a, "k2")                              # 화면이 먼저 끝나 다시 누른 경우 (새 키)
        assert refused.value.status_code == 409 and "지금 분석하고" in refused.value.detail
        assert FakeAI.calls == 1
        other = asyncio.create_task(analyze(b, "k3"))          # 다른 파일은 막지 않는다
        await asyncio.sleep(0.5)
        FakeAI.gate.set()
        return await first, await other

    first, other = asyncio.run(run())
    assert first["usage"]["mode"] == "openai" and other["usage"]["mode"] == "openai"
    assert FakeAI.calls == 2 and len(ai) == 2 and first["request_id"] != other["request_id"]
    again = asyncio.run(analyze(a, "k4"))                       # 끝난 뒤 다시 → 저장된 결과, 비용 없음
    assert again["usage"]["mode"] == "cached" and again["request_id"] == first["request_id"] and FakeAI.calls == 2 and len(ai) == 2
    audit, usage = statuses()
    assert audit == ["succeeded", "succeeded"] and usage == ["complete", "complete"]


def test_stop_before_ai_frees_the_file(ai, monkeypatch):
    """대기열 초과 · 파일 변환 오류로 AI 에 보내기 전에 멈추면 기록을 실패로 닫는다 → 곧바로 다시 분석할 수 있다."""
    data = _png("white")

    async def full_queue(*_):
        raise AIOrder.AIOrderError(429, "AI 분석 대기열이 가득 찼습니다. 잠시 후 다시 요청해 주세요.")

    monkeypatch.setattr(AIOrder, "_wait_for_analysis_slot", full_queue)
    with pytest.raises(AIOrder.AIOrderError, match="대기열"):
        asyncio.run(analyze(data, "k1"))
    monkeypatch.undo()
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(AIOrder, "AsyncOpenAI", FakeAI)
    monkeypatch.setattr(AIOrder.Prepaid, "ai_check", lambda *a, **k: None)
    monkeypatch.setattr(AIOrder.Prepaid, "ai_use", lambda cursor, companyid, kind, request_id, *a: ai.append(request_id))

    def broken_crops(*_):
        raise RuntimeError("crop failed")

    monkeypatch.setattr(AIOrder, "_create_order_detail_crops", broken_crops)
    with pytest.raises(AIOrder.AIOrderError) as error:          # 예상 못 한 오류도 안내 문구로 바꾸고 기록을 닫는다
        asyncio.run(analyze(data, "k2"))
    assert error.value.status_code == 502 and FakeAI.calls == 0 and ai == []
    monkeypatch.setattr(AIOrder, "_create_order_detail_crops", lambda *_: [])
    assert asyncio.run(analyze(data, "k3"))["request_id"]       # 막히지 않고 분석
    audit, usage = statuses()
    assert audit == ["failed_unknown", "failed_unknown", "succeeded"] and usage == ["failed", "failed", "complete"] and len(ai) == 1


def test_stale_running_record_does_not_block_forever(ai):
    """서버가 멈춰 '진행 중'으로 남은 기록은 최대 처리 시간이 지나면 막지 않는다. 다른 사람 · 다른 회사 기록도 막지 않는다."""
    data = _png("white")
    sha = __import__("hashlib").sha256(data).hexdigest()
    old = datetime.now(AIOrder.SEOUL) - timedelta(seconds=AIOrder.IN_PROGRESS_GUARD_SECONDS + 60)
    with db.connect() as connection, connection.cursor() as cursor:
        for email, when in ((T02_MASTER, old), ("someone.else@mosco-test.local", datetime.now(AIOrder.SEOUL))):
            cursor.execute(
                "INSERT INTO aiorderanalysis01t (request_id, companyid, companyname, username, useremail, sourcefilename, file_sha256, model, status, created_at) "
                "VALUES (gen_random_uuid(), %s, 'T02', 'x', %s, 'order.png', %s, %s, 'processing', %s)",
                (C, email, sha, AIOrder.MODEL, when),
            )
    assert asyncio.run(analyze(data, "k1"))["request_id"] and FakeAI.calls == 1
