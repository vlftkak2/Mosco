"""매출 승인요청 ↔ 주문 재고 연결이 같은 순간에 겹칠 때 (12/12 다).

승인요청은 '승인 때 할 저장'을 시험 실행해(주문 · 계획 연결 검사 포함) 되돌린 뒤, 재고를 예약하고 요청을 커밋한다.
시험 실행이 끝난 뒤 커밋 전 사이에 다른 사람이 그 재고를 주문에 연결(또는 계획 확정)하면,
연결된 재고에 예약이 걸린 요청이 생겨 승인 때 '주문에 연결된 재고'로 실패했다.
→ 요청을 만드는 연결이 매출 저장과 같은 회사 재고 잠금을 잡고 연결을 다시 본다. 정책이 켜진 회사 T03.
"""
import threading

from helpers import T03_APPROVER, T03_USER, create_inbound, inbound_line, ok, outbound_line, outbound_payload, rows, scalar
from integrity import assert_consistent
from services.ai import AIOrderManage as order_manage, stock_links
from services.control import Approval as approval

C = "T03"
ORD = "/api/ai-order/confirmed"
WAIT = 20


def _order(api):
    body = ok(api.post(f"{ORD}/manual", T03_APPROVER, json={"header": {"buyer": "매출처A", "order_date": "2026-11-20"}, "items": [
        {"source_product_name": "테스트시트", "steel_grade": "SS400", "thickness": "1.2", "width": "600", "length": "1200",
         "quantity": "1", "quantity_unit": "EA", "weight_kg": "10"}]}))
    return body.get("orderid") or body["order"]["orderid"]


def _source(key):
    return {"sourcetype": key[0], "sourceno": key[1], "sourceline": key[2]}


class _Sale:
    """T03_USER 의 매출 저장(→ 승인요청)을 다른 스레드에서. pause_at 에서 멈춘다."""

    def __init__(self, api, key):
        self.box, self.passed, self.go = {}, threading.Event(), threading.Event()
        payload = outbound_payload("2026-11-05", [outbound_line(key, 6, 600)])

        def run():
            response = api.post("/api/outbound-register/receipts", T03_USER, json=payload)
            self.box["response"] = response

        self.thread = threading.Thread(target=run, name="sale-request", daemon=True)

    def pause(self):
        self.passed.set()
        assert self.go.wait(WAIT), "테스트가 승인요청을 풀어 주지 않음"

    def start(self):
        self.thread.start()
        assert self.passed.wait(WAIT), "승인요청이 멈출 곳까지 오지 못함"

    def finish(self):
        self.go.set()
        self.thread.join(WAIT)
        assert not self.thread.is_alive()
        return self.box["response"]


def _cleanup(api, orderid, inno):
    ok(api.put(f"{ORD}/{orderid}/items/1/stock-matches", T03_APPROVER, json={"sources": []}))
    ok(api.call("DELETE", f"{ORD}/{orderid}", T03_APPROVER))
    for (requestno,) in [(r["requestno"],) for r in rows(
            "SELECT requestno FROM approval_request01t WHERE companyid = %s AND status = 'PENDING' AND created_by = %s", (C, T03_USER))]:
        ok(api.post(f"/api/control/requests/{requestno}/cancel", T03_USER))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}", T03_APPROVER))
    assert_consistent(C, "sale request link race")


def test_link_made_right_after_trial_run_stops_the_request(api, monkeypatch):
    """시험 실행 통과 직후(예약 전) 다른 사람이 그 재고를 주문에 연결 → 요청을 만들지 않는다 (예전엔 연결된 재고에 예약된 요청이 생김)."""
    inno, (key,) = create_inbound(api, "2026-11-02", user=T03_APPROVER, lines=[inbound_line(qty="10", weight="1000")])
    orderid = _order(api)
    requests_before = scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s", (C,))
    sale = _Sale(api, key)
    original = approval._trial_run

    def trial_then_pause(*args, **kwargs):
        original(*args, **kwargs)
        sale.pause()

    monkeypatch.setattr(approval, "_trial_run", trial_then_pause)
    sale.start()
    # 승인요청이 멈춘 사이 연결: 이 시점엔 잠금 · 예약이 없어 바로 된다
    ok(api.put(f"{ORD}/{orderid}/items/1/stock-matches", T03_APPROVER, json={"sources": [_source(key)]}))
    response = sale.finish()
    assert response.status_code == 400, (response.status_code, response.text[:300])
    assert orderid in response.text and "연결" in response.text, response.text
    assert scalar("SELECT COUNT(*) FROM approval_request01t WHERE companyid = %s", (C,)) == requests_before, "요청을 만들지 않는다"
    assert rows("SELECT 1 FROM aiorder03t WHERE companyid = %s AND orderid = %s", (C, orderid)), "연결은 그대로"
    _cleanup(api, orderid, inno)


def test_link_while_request_is_being_saved_waits_and_is_refused(api, monkeypatch):
    """요청이 재고 잠금을 잡고 연결을 다시 본 뒤(커밋 전) 연결 시도 → 요청이 끝날 때까지 기다렸다가 '예약'으로 거절."""
    inno, (key,) = create_inbound(api, "2026-11-02", user=T03_APPROVER, lines=[inbound_line(qty="10", weight="1000")])
    orderid = _order(api)
    sale = _Sale(api, key)
    original = stock_links.ensure_not_linked

    def check_then_pause(*args, **kwargs):
        original(*args, **kwargs)
        if not sale.passed.is_set() and approval_is_calling():
            sale.pause()

    monkeypatch.setattr(stock_links, "ensure_not_linked", check_then_pause)
    sale.start()
    box = {}
    link = threading.Thread(target=lambda: box.update(result=_try_link(orderid, key)), daemon=True)
    link.start()
    link.join(1.5)
    assert link.is_alive(), "연결이 승인요청이 쥔 재고 잠금을 기다려야 한다"
    response = sale.finish()
    link.join(WAIT)
    assert not link.is_alive()
    assert response.status_code == 200 and response.json().get("pending_approval"), response.text[:300]
    requestno = response.json()["requestno"]
    assert isinstance(box["result"], ValueError) and requestno in str(box["result"]) and "예약" in str(box["result"]), box
    assert not rows("SELECT 1 FROM aiorder03t WHERE companyid = %s AND orderid = %s", (C, orderid))
    _cleanup(api, orderid, inno)


def approval_is_calling():
    """지금 ensure_not_linked 를 부른 곳이 승인요청(intercept)인지 (시험 실행 안의 매출 저장 검사는 건너뛴다)."""
    import inspect
    return any(frame.function == "intercept" and frame.filename.endswith("Approval.py")
               for frame in inspect.stack()[2:4])


def _try_link(orderid, key):
    from types import SimpleNamespace
    try:
        return order_manage.save_stock_matches(C, orderid, 1, [SimpleNamespace(**_source(key))], "race-test")
    except Exception as exc:   # noqa: BLE001
        return exc
