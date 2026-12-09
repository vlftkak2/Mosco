"""승인 통제 (2026-12-08): 저장할 수 없는 등록은 요청도 만들지 않는다 · 같은 저장이 두 번 와도 요청은 하나 · 설정 변경 이력 (T04)."""
import threading
import uuid

import pytest

from helpers import inbound_line, inbound_payload, lots_of, ok, one, outbound_line, outbound_payload, rows, rp_payload
from integrity import assert_consistent
from test_30_receipt_payment import RP, cash, note
from test_71_control_full import ADMIN, APPROVER, APPROVER2, C, REQ, TARGETS, approve, pending, reject, settings, stock_inbound, t04  # noqa: F401
from test_72_control_scenarios import OFF, cleanup_docs, direct, only, reset  # noqa: F401

IN = "/api/inbound-register/receipts"
OUT = "/api/outbound-register/receipts"
RET = "/api/inbound-return/receipts"
ON = {"on_create": True}


@pytest.fixture
def lot(api):
    settings(api, policies=OFF)
    _inno, key = stock_inbound(api)
    yield key
    cleanup_docs(api)
    assert_consistent(C, "control request guards")


def waiting():
    return one("SELECT COUNT(*) n FROM approval_request01t WHERE companyid = %s AND status IN ('PENDING', 'PROCESSING')", (C,))["n"]


def refused(response, *words):
    """400 + 안내 문구, 대기 요청은 늘지 않는다."""
    assert response.status_code == 400, response.text
    for word in words:
        assert word in response.json()["detail"], response.text
    return response.json()["detail"]


def rp(items, kind="RECEIPT", code="C001", no="", key=None, day="2026-11-10"):
    return {**rp_payload(day, kind, code, "매출처A" if code == "C001" else "매입처A", items, receiptno=no), **({"request_key": key} if key else {})}


# ── 3. 저장할 수 없는 등록 ───────────────────────────────────────────────
def test_receipt_create_is_tried_first(api, lot):
    saved = direct(ok(api.put(RP, REQ, json=rp([note(1000, "DUP-1")]))))["receiptno"]
    settings(api, policies=only(RECEIPT_PAYMENT={**ON, "on_update": True, "on_delete": True}))
    before = waiting()
    refused(api.put(RP, REQ, json=rp([note(1000, "DUP-1")])), "DUP-1", saved)
    refused(api.put(RP, REQ, json=rp([cash(1)], code="NOPE")), "거래처")
    assert waiting() == before
    documents = rows("SELECT receiptno FROM receiptpayment01t WHERE companyid = %s ORDER BY 1", (C,))
    rq = pending(ok(api.put(RP, REQ, json=rp([note(1000, "DUP-2")]))))
    assert rows("SELECT receiptno FROM receiptpayment01t WHERE companyid = %s ORDER BY 1", (C,)) == documents   # 시험 저장은 남지 않는다
    approve(api, rq)


def test_inbound_outbound_create_is_tried_first(api, lot):
    settings(api, policies=only(INBOUND=ON, OUTBOUND=ON))
    before, stock = waiting(), one("SELECT SUM(weight) w, COUNT(*) n FROM currentstock01t WHERE companyid = %s", (C,))
    refused(api.put(IN, REQ, json=inbound_payload("2026-11-03", "NOPE", [inbound_line()])), "거래처")
    refused(api.put(IN, REQ, json=inbound_payload("2026-11-03", "V001", [inbound_line(itemcode="NOPE")])), "품목")
    refused(api.put(IN, REQ, json=inbound_payload("2026-11-03", "V001", [inbound_line(warehouse="NOPE")])), "창고")
    refused(api.post(OUT, REQ, json=outbound_payload("2026-11-05", [outbound_line(lot, 1, 100)], "NOPE")), "거래처")
    refused(api.post(OUT, REQ, json=outbound_payload("2026-11-05", [outbound_line(lot, 1, 100, unit="NOPE")])))
    refused(api.post(OUT, REQ, json=outbound_payload("2026-11-05", [outbound_line(lot, 1, 99_999_999)])))
    refused(api.post(OUT, REQ, json=outbound_payload("2026-11-05", [outbound_line((lot[0], "NOPE", 1), 1, 1)])))
    assert waiting() == before
    r1 = pending(ok(api.put(IN, REQ, json=inbound_payload("2026-11-03", "V001", [inbound_line()]))))
    r2 = pending(ok(api.post(OUT, REQ, json=outbound_payload("2026-11-05", [outbound_line(lot, 1, 100)]))))
    assert one("SELECT SUM(weight) w, COUNT(*) n FROM currentstock01t WHERE companyid = %s", (C,)) == stock   # 재고 그대로
    assert not rows("SELECT 1 FROM outbound01t WHERE companyid = %s", (C,))
    approve(api, r1)
    approve(api, r2)


def test_pending_requests_do_not_share_instruments(api, lot):
    held = direct(ok(api.put(RP, REQ, json=rp([note(1000, "HELD-1"), note(1000, "HELD-2")]))))["receiptno"]
    source = lambda line: {**note(1000, f"HELD-{line}"), "source_receiptno": held, "source_lineno": line}   # noqa: E731
    settings(api, policies=only(RECEIPT_PAYMENT={**ON, "on_update": True}))
    first = pending(ok(api.put(RP, REQ, json=rp([note(1000, "W-1")]))))
    refused(api.put(RP, REQ, json=rp([note(5, " w-1 ")])), first)                  # 대소문자 · 공백만 다른 같은 번호
    refused(api.put(RP, APPROVER, json=rp([note(5, "W-1")])), first)               # 바로 저장하는 결재자도
    other = pending(ok(api.put(RP, REQ, json=rp([{**note(5, "W-1"), "issuercompany": "다른발행사"}]))))   # 발행회사가 다르면 다른 어음
    paid = pending(ok(api.put(RP, REQ, json=rp([source(1)], "PAYMENT", "V001"))))
    refused(api.put(RP, REQ, json=rp([source(1)], "PAYMENT", "V001")), paid)       # 같은 보유증권
    paid2 = pending(ok(api.put(RP, REQ, json=rp([source(2)], "PAYMENT", "V001"))))
    reject(api, first)
    again = pending(ok(api.put(RP, REQ, json=rp([note(1000, "W-1")]))))            # 반려되면 다시 요청할 수 있다
    # 저장된 전표의 수정 요청이 그 번호를 그대로 쓰고 있을 때: 기다리라는 말이 아니라 이미 있는 전표를 알려 준다
    plain = direct(ok(api.put(RP, APPROVER, json=rp([note(7, "PLAIN-1")]))))["receiptno"]
    kept = pending(ok(api.put(RP, REQ, json=rp([note(8, "PLAIN-1")], no=plain))))
    assert "승인 대기" not in refused(api.put(RP, REQ, json=rp([note(7, "PLAIN-1")])), plain)
    for rq in (kept, other, paid, paid2, again):
        approve(api, rq)                                                          # 만들어진 요청은 모두 승인된다
    settings(api, policies=OFF)
    for r in rows("SELECT receiptno FROM receiptpayment01t WHERE companyid = %s AND transactiontype = 'PAYMENT'", (C,)):
        ok(api.delete(f"{RP}/{r['receiptno']}", APPROVER))                         # 어음을 쓴 지급부터 지워야 수금을 지울 수 있다


# ── 4. 같은 저장이 두 번 ────────────────────────────────────────────────
def sends(lot):
    return {"INBOUND": ("PUT", IN, inbound_payload("2026-11-03", "V001", [inbound_line()])),
            "OUTBOUND": ("POST", OUT, outbound_payload("2026-11-05", [outbound_line(lot, 1, 100)])),
            "RECEIPT_PAYMENT": ("PUT", RP, rp([cash(1000)])),
            "INBOUND_RETURN": ("POST", RET, {"orgreceiptno": lot[1], "receptdate": "2026-11-06", "manager": "", "description": "",
                                             "items": [{"orglineno": lot[2], "qty": "1", "weight": "100", "description": ""}]})}


@pytest.mark.parametrize("target", ["INBOUND", "OUTBOUND", "RECEIPT_PAYMENT", "INBOUND_RETURN"])
def test_same_save_twice_makes_one_request(api, lot, target):
    method, path, body = sends(lot)[target]
    body = {**body, "request_key": str(uuid.uuid4())}
    send = lambda user=REQ, **kw: api.call(method, path, user, json={**body, **kw})   # noqa: E731
    settings(api, policies=only(**{target: ON}))
    before = waiting()
    rq = pending(ok(send()))
    refused(send(), "이미 승인을 요청한 전표", rq)
    settings(api, policies=OFF)                                    # 통제를 꺼도 대기 중인 같은 전표를 따로 저장하지 못한다
    refused(send(), rq)
    settings(api, policies=only(**{target: ON}))
    assert waiting() == before + 1
    reject(api, rq)
    rq = pending(ok(send()))                                       # 반려 뒤 같은 화면에서 다시 저장
    ok(api.post(f"/api/control/requests/{rq}/cancel", REQ, json={}))
    rq = pending(ok(send()))                                       # 회수 뒤에도
    approve(api, rq)
    refused(send(), "이미 저장된 요청")                              # 승인돼 전표가 생긴 뒤
    assert waiting() == before


def test_same_save_at_once_makes_one_request(api, lot):
    settings(api, policies=only(INBOUND=ON, OUTBOUND=ON, RECEIPT_PAYMENT=ON))
    for method, path, body in list(sends(lot).values())[:3]:
        body, before, results, barrier = {**body, "request_key": str(uuid.uuid4())}, waiting(), [], threading.Barrier(6)

        def run():
            barrier.wait()
            results.append(api.call(method, path, REQ, json=body))
        threads = [threading.Thread(target=run) for _ in range(6)]
        [t.start() for t in threads]
        [t.join(60) for t in threads]
        assert sorted(r.status_code for r in results) == [200] + [400] * 5, [r.text for r in results]
        assert waiting() == before + 1
        approve(api, next(r.json()["requestno"] for r in results if r.status_code == 200))


def test_same_note_number_at_once_makes_one_request(api, lot):
    settings(api, policies=only(RECEIPT_PAYMENT=ON))
    results, barrier = [], threading.Barrier(6)

    def run():
        barrier.wait()
        results.append(api.put(RP, REQ, json=rp([note(1000, "ONCE-1")], key=str(uuid.uuid4()))))
    threads = [threading.Thread(target=run) for _ in range(6)]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert sorted(r.status_code for r in results) == [200] + [400] * 5, [r.text for r in results]
    approve(api, next(r.json()["requestno"] for r in results if r.status_code == 200))


# ── 5. 설정 변경 이력 ───────────────────────────────────────────────────
def history(api):
    return ok(api.get("/api/control/settings/history", ADMIN, params={"page_size": 200}))["items"]


def latest(api):
    item = history(api)[0]
    return {c["label"]: (c["before"], c["after"]) for c in item["changes"]}


def test_settings_history(api, lot):
    settings(api, policies=only(OUTBOUND={"on_update": True, "update_min": 5_000_000}))
    assert latest(api) == {"매출 수정": ("승인 없이 저장", "500만원 이상 승인")}
    count = len(history(api))
    settings(api, policies=only(OUTBOUND={"on_update": True, "update_min": 5_000_000}))
    assert len(history(api)) == count                              # 바뀐 게 없으면 남지 않는다
    settings(api, policies=only(OUTBOUND={"on_update": True}))
    assert latest(api) == {"매출 수정": ("500만원 이상 승인", "모든 금액 승인")}
    settings(api, policies=OFF)                                    # 껐다가
    settings(api, policies=only(OUTBOUND={"on_update": True}))      # 다시 켠 일이 둘 다 남는다
    assert [[(c["before"], c["after"]) for c in item["changes"]] for item in history(api)[:2]] == [[("승인 없이 저장", "모든 금액 승인")], [("모든 금액 승인", "승인 없이 저장")]]
    assert all(item["changed_by"] and item["changed_at"] for item in history(api))
    for user in (REQ, APPROVER):
        assert api.get("/api/control/settings/history", user).status_code == 403
    # 결재선: 추가 · 순서 변경 · 여신 통제
    name = {u: one("SELECT username FROM user01t WHERE companyid = %s AND email = %s", (C, u))["username"] for u in (APPROVER, APPROVER2)}
    line = lambda *emails: settings(api, policies=only(OUTBOUND={"on_update": True}), lines={**{t: [APPROVER] for t in TARGETS}, "OUTBOUND": list(emails)})   # noqa: E731
    line(APPROVER, APPROVER2)
    assert latest(api) == {"매출 결재선": (f"1차 {name[APPROVER]}", f"1차 {name[APPROVER]}, 2차 {name[APPROVER2]}")}
    line(APPROVER2, APPROVER)
    assert latest(api) == {"매출 결재선": (f"1차 {name[APPROVER]}, 2차 {name[APPROVER2]}", f"1차 {name[APPROVER2]}, 2차 {name[APPROVER]}")}
    settings(api, policies=only(OUTBOUND={"on_update": True}), credit_on=True)
    assert latest(api) == {"매출 결재선": (f"1차 {name[APPROVER2]}, 2차 {name[APPROVER]}", f"1차 {name[APPROVER]}"), "여신 통제": ("사용 안 함", "한도 초과 시 승인")}
    # 쪽 나누기: 이어 붙이면 전체와 같고, 마지막 쪽 다음은 비어 있다
    everything, pages = history(api), []
    last = -(-len(everything) // 2)
    for page in range(1, last + 2):
        body = ok(api.get("/api/control/settings/history", ADMIN, params={"page": page, "page_size": 2}))
        assert body["total"] == len(everything) and len(body["items"]) <= 2
        pages += body["items"]
    assert pages == everything and body["items"] == []
