"""재고 저장 ↔ 계획 확정 · 주문 재고 연결이 같은 순간에 겹칠 때 (12/12 '라').

매출 · 이동 · 가공 · 반품 등 재고 저장은 회사 재고 잠금(stand-stock)을 잡은 뒤 '계획 · 주문 연결'을 검사하고 재고를 쓴다.
계획 확정 · 주문 재고 연결도 같은 잠금을 잡아야, 그쪽 검사를 통과한 직후 끼어들어 곧 비워질 재고에 계획 · 연결을 남기지 않는다.
매출 저장을 '연결 검사 통과 직후'에 멈춰 두고 그 사이에 확정 · 연결을 시도해 실제 순서를 재현한다.
"""
import threading
from types import SimpleNamespace

import pytest

from helpers import create_inbound, inbound_line, ok, outbound_line, outbound_payload, rows, one
from integrity import assert_consistent
from services.ai import AIOrderManage as order_manage, AIOrderOptimization as optimization
from services.outbound import OutboundRegister as outbound
from test_99_plan_link_weight_productno import C, T, _analyze, _coil, _order, _sid

WAIT = 20


class PausedSale:
    """매출 저장을 '계획 · 주문 연결 검사 통과 직후'에 멈춘다 (잠금은 쥔 채)."""

    def __init__(self, monkeypatch, lot, weight):
        self.passed, self.go, self.error, self.result = threading.Event(), threading.Event(), None, None
        original = outbound.ensure_not_linked

        def paused(*args, **kwargs):
            original(*args, **kwargs)
            self.passed.set()
            assert self.go.wait(WAIT), "테스트가 매출 저장을 풀어 주지 않음"

        monkeypatch.setattr(outbound, "ensure_not_linked", paused)
        payload = outbound.OutboundSaveRequest(**outbound_payload("2026-11-21", [outbound_line(lot, 1, weight)], is_new=True)).model_dump()
        payload["is_new"] = True

        def run():
            try:
                self.result = outbound.save_receipt(C, "T01", payload, actor="race-test")
            except Exception as exc:   # noqa: BLE001 — 결과를 본 스레드에서 확인
                self.error = exc

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        assert self.passed.wait(WAIT), "매출 저장이 연결 검사까지 오지 못함"

    def finish(self):
        self.go.set()
        self.thread.join(WAIT)
        assert not self.thread.is_alive()
        assert self.error is None, self.error
        return self.result


def _run(target):
    box = {}

    def run():
        try:
            box["result"] = target()
        except Exception as exc:   # noqa: BLE001
            box["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, box


def test_plan_confirm_waits_for_sale_and_does_not_hold_sold_coil(api, monkeypatch):
    """매출이 코일 전량을 팔기 직전(연결 검사 통과)에 계획 확정 → 확정은 매출이 끝날 때까지 기다리고, 팔린 코일이라 거절된다."""
    inno, coil = _coil(api)
    a = _order(api)
    result = _analyze(api, a, _sid(coil))
    plan = result["plans"][0]
    sale = PausedSale(monkeypatch, coil, "3000")
    body = {"planno": "", "status": "CONFIRMED", "keys": [(a, 1)], "settings": {"raw_id": result["raw"]["id"]},
            "plan_id": plan["id"], "description": "", "expect": plan["signature"]}
    thread, box = _run(lambda: optimization.save_plan(C, "T01", body, "race-test"))
    thread.join(1.5)
    assert thread.is_alive(), "확정이 매출 저장이 쥔 재고 잠금을 기다려야 한다"
    sold = sale.finish()
    thread.join(WAIT)
    assert not thread.is_alive()
    assert isinstance(box.get("error"), ValueError) and "재고" in str(box["error"]), box
    assert not rows("SELECT 1 FROM aiplan02t p JOIN aiplan01t h USING (companyid, planno) WHERE p.companyid = %s AND p.orderid = %s AND h.status = 'CONFIRMED'",
                    (C, a)), "팔린 코일에 확정 계획이 남으면 안 된다"
    assert one("SELECT optimize_status FROM aiorder02t WHERE companyid = %s AND orderid = %s AND lineno = 1", (C, a))["optimize_status"] == "WAITING"
    assert sold and one("SELECT weight FROM currentstock01t WHERE companyid = %s AND sourcetype = %s AND sourceno = %s AND sourceline = %s",
                        (C, *coil))["weight"] == 0, "매출은 그대로 저장된다"
    assert_consistent(C)


def test_stock_link_waits_for_sale_and_does_not_link_sold_coil(api, monkeypatch):
    """매출이 코일 전량을 팔기 직전에 주문서관리에서 그 코일을 연결 → 연결은 기다렸다가 '재고가 바뀜'으로 거절, 연결 행 없음."""
    inno, coil = _coil(api)
    b = _order(api, send=False)
    sale = PausedSale(monkeypatch, coil, "3000")
    source = SimpleNamespace(sourcetype=coil[0], sourceno=coil[1], sourceline=coil[2])
    thread, box = _run(lambda: order_manage.save_stock_matches(C, b, 1, [source], "race-test"))
    thread.join(1.5)
    assert thread.is_alive(), "연결이 매출 저장이 쥔 재고 잠금을 기다려야 한다"
    sale.finish()
    thread.join(WAIT)
    assert not thread.is_alive()
    assert isinstance(box.get("error"), ValueError) and "현재고가 변경" in str(box["error"]), box
    assert not rows("SELECT 1 FROM aiorder03t WHERE companyid = %s AND orderid = %s", (C, b))
    assert_consistent(C)


def test_sale_after_confirm_is_refused(api):
    """반대 순서: 확정이 먼저 끝나면 매출이 그 코일을 쓰지 못한다 (기존 규칙 그대로)."""
    inno, coil = _coil(api)
    a = _order(api)
    result = _analyze(api, a, _sid(coil))
    plan = result["plans"][0]
    saved = optimization.save_plan(C, "T01", {"planno": "", "status": "CONFIRMED", "keys": [(a, 1)], "settings": {"raw_id": result["raw"]["id"]},
                                              "plan_id": plan["id"], "description": "", "expect": plan["signature"]}, "race-test")
    refused = api.post("/api/outbound-register/receipts", json=outbound_payload("2026-11-21", [outbound_line(coil, 1, "3000")]))
    assert refused.status_code == 400 and saved["planno"] in refused.text, refused.text
    assert_consistent(C)


def test_draft_plan_and_unlink_do_not_take_stock_lock(api, monkeypatch):
    """임시저장 계획 · 연결 해제는 재고를 잡지 않으므로 매출 저장을 기다리지 않는다 (불필요하게 막지 않음)."""
    inno, coil = _coil(api)
    a = _order(api)
    result = _analyze(api, a, _sid(coil))
    plan = result["plans"][0]
    b = _order(api, send=False)
    sale = PausedSale(monkeypatch, coil, "3000")
    try:
        thread, box = _run(lambda: optimization.save_plan(C, "T01", {"planno": "", "status": "DRAFT", "keys": [(a, 1)],
                                                                     "settings": {"raw_id": result["raw"]["id"]}, "plan_id": plan["id"],
                                                                     "description": "", "expect": plan["signature"]}, "race-test"))
        thread.join(WAIT)
        assert not thread.is_alive() and "error" not in box, box
        thread, box = _run(lambda: order_manage.save_stock_matches(C, b, 1, [], "race-test"))
        thread.join(WAIT)
        assert not thread.is_alive() and "error" not in box, box
    finally:
        sale.finish()
    assert_consistent(C)
