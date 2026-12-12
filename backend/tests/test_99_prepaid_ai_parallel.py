"""AI 동시 요청이 충전금 잔액 검사를 모두 통과해 크게 마이너스가 되지 않는다 (12/12 전체 점검 2번).

ai_check 가 회사 잠금 안에서 '처리 중인 요청의 예약 금액'을 잔액에서 빼고 본다.
주문서인식 예약 = 0.5달러 → 1,400원 × 2배 = 1,400원. 잔액 1,000원이면 동시에 5건이 들어와도 1건만 받는다.
앞 요청이 끝나면(예약 0) 다음 요청을 받는다. 오래 멈춘 요청(30분 넘음)의 예약은 세지 않는다.
"""
import uuid

import pytest

from helpers import T01_MASTER, execute
from services.ai import AIChat, AIOrder
from test_96_tax_invoice import fake  # noqa: F401  (fixture)
from test_99_prepaid import C, bal, hq, together  # noqa: F401  (fixture)


def _reserve_order(results):
    try:
        AIOrder._reserve_request(C, "T01", T01_MASTER, uuid.uuid4().hex, str(uuid.uuid4()))
        results.append("ok")
    except AIOrder.AIOrderError as error:
        results.append(error.detail)


def test_parallel_ai_requests_see_each_others_reservation(hq):
    hq.entry(1000)
    results = []
    together(*[(_reserve_order, results) for _ in range(5)])
    assert results.count("ok") == 1 and len(results) == 5, results
    assert all("잔액" in r for r in results if r != "ok"), results
    # 처리 중인 예약이 있으면 업무비서도 잔액에서 그만큼 빼고 본다 (1,000 - 1,400 < 0)
    with pytest.raises(AIChat.AIChatError, match="잔액"):
        AIChat._reserve(C, "T01", "m", T01_MASTER, str(uuid.uuid4()), "q")
    # 멈춘 요청(30분 넘음)은 예약을 잡지 않는다 → 다시 받는다
    execute("UPDATE aiorderusage01t SET created_at = now() - interval '31 minutes' WHERE companyid = %s", (C,))
    AIChat._reserve(C, "T01", "m", T01_MASTER, str(uuid.uuid4()), "q")
    assert bal() == 1000, "예약만으로는 장부에 쓰지 않는다"
