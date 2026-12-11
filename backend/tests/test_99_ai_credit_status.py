"""AI 업무비서 · 여신 통제 조회(credit_status) — 실제 여신 확인과 같은 숫자, 권한별로 보이는 범위.

  - 채권채무 현황 · 승인 통제 권한: 거래처 한도 · 미수 잔액 · 승인 대기 · 남은 여신 + '이만큼 팔면?' 계산
    (숫자는 매출 저장 때 만든 여신 요청의 숫자와 같아야 한다)
  - 매출등록 권한만: 거래처 잔액은 안 보이고 내가 올린 요청의 여신 내역만
  - 업무 안내: 승인 통제 · 매출 · 수금 · 반품 안내에 여신 공식이 붙고, 반품 통제가 들어 있다
T03: 결재선 = 승인자 1명. 매출 등록 통제를 끄고(여신만) 끝나면 되돌린다 (test_99_credit_vat 와 같은 방식).
"""
from helpers import D, T03_APPROVER, T03_USER, create_inbound, execute, inbound_line, ok, outbound_line, outbound_payload, rows
from test_99_credit_vat import C, CTRL, OUT, _credit, _credit_on, _limit, _policy_outbound_create

from services.ai import AIChatTools as tools
from services.ai.AIChatGuides import GUIDES


def _user(email, menus):
    return {"companyid": C, "authority": "USER", "menuids": frozenset(menus), "email": email}


def _ask(user, customer=None, sale=None):
    return tools.run_tool(user, "credit_status", {"customer": customer, "sale_supply_amount": sale})


def test_credit_status_matches_real_credit_check(api):
    inno, (key,) = create_inbound(api, "2026-11-02", user=T03_APPROVER, lines=[inbound_line(qty="10", weight="1000")])
    manager = _user(T03_APPROVER, {"CUSTOMER_LEDGER"})
    seller = _user(T03_USER, {"OUTBOUND_REGISTER"})
    _policy_outbound_create("N")
    _credit_on("Y")
    requestno = None
    try:
        # 한도 없음: 여신으로 걸리지 않는다고 알려 준다
        _limit(None)
        info = _ask(manager, "매출처A")
        assert info["customer"] == "매출처A" and "한도 없음" in str(info["credit_limit"]) and "available" not in info, info

        # 한도 = 지금 미수 + 5만 → 10만(부가세 포함 11만) 매출은 6만 초과로 승인요청
        balance = D(_ask(manager, "C001")["receivable_balance"])
        _limit(balance + 50_000)
        body = ok(api.post(OUT, T03_USER, json=outbound_payload("2026-11-05", [outbound_line(key, 1, 100, unitprice="1000")])))
        assert body.get("pending_approval") is True and body["reason"] == "CREDIT", body
        requestno = body["requestno"]
        _, credit = _credit(requestno)

        info = _ask(manager, "매출처A", 100_000)
        # 미수 잔액 · 한도는 실제 요청의 숫자와 같고, 그 요청이 이제 '승인 대기'로 잡힌다
        assert D(info["receivable_balance"]) == D(credit["balance"]) == balance, (info, credit)
        assert D(info["credit_limit"]) == D(credit["limit"]) == balance + 50_000
        assert D(info["pending_increase"]) == D(credit["this"]) == 110_000
        assert D(info["available"]) == 50_000 - 110_000                       # 이미 6만 넘은 상태
        what_if = info["what_if"]
        assert D(what_if["this_request_with_vat"]) == 110_000 and what_if["needs_approval"] is True
        assert D(what_if["over"]) == 110_000 + 110_000 - 50_000
        # 최근 요청: 왜 걸렸는지 + 공식에 들어간 숫자
        recent = {r["requestno"]: r for r in info["recent_requests"]}
        assert recent[requestno]["why"] == ["여신한도 초과"]
        assert D(recent[requestno]["credit"]["over"]) == 60_000 and D(recent[requestno]["credit"]["total"]) == balance + 110_000

        # 매출 담당자: 거래처 잔액은 안 보이고 내가 올린 요청만
        mine = _ask(seller, "매출처A")
        assert "receivable_balance" not in mine and "credit_limit" not in mine and "no_permission" in mine, mine
        # 맨 앞이 방금 요청, 나머지도 모두 내가 올린 것 (앞선 테스트가 같은 사람 · 거래처로 남긴 요청이 있을 수 있다 — 전체 실행 순서와 무관하게)
        mine_nos = [r["requestno"] for r in mine["recent_requests"]]
        assert mine_nos[0] == requestno, mine_nos
        owners = {r["created_by"] for r in rows("SELECT created_by FROM approval_request01t WHERE companyid = 'T03' AND requestno = ANY(%s)", (mine_nos,))}
        assert owners == {T03_USER}, owners
        other = _ask(_user(T03_APPROVER, {"OUTBOUND_REGISTER"}))   # 남이 올린 요청은 안 보인다
        assert requestno not in [r["requestno"] for r in other["recent_requests"]]

        # 여러 거래처에 맞는 이름은 후보만
        many = _ask(manager, "매")
        assert "candidates" in many and "receivable_balance" not in many, many
    finally:
        if requestno:
            ok(api.post(f"{CTRL}/{requestno}/reject", T03_APPROVER, json={"reason": "테스트"}))
        _credit_on("N")
        _policy_outbound_create("Y")
        _limit(None)
        ok(api.delete(f"/api/inbound-register/receipts/{inno}", T03_APPROVER))


def test_credit_tool_permissions_and_guides():
    names = lambda menus: {t["name"] for t in tools.tools_for(_user(T03_USER, menus))}   # noqa: E731
    for menu in ("CUSTOMER_LEDGER", "CONTROL_MANAGEMENT", "OUTBOUND_REGISTER", "OUTBOUND_RETURN", "RECEIPT_PAYMENT"):
        assert "credit_status" in names({menu}), menu
    for menu in ("STOCK_CURRENT", "INBOUND_REGISTER", "INBOUND_RETURN"):
        assert "credit_status" not in names({menu}), menu
    assert "권한이 없어" in tools.run_tool(_user(T03_USER, {"STOCK_CURRENT"}), "credit_status",
                                        {"customer": None, "sale_supply_amount": None})["error"]

    for menuid in ("CONTROL_MANAGEMENT", "OUTBOUND_REGISTER", "OUTBOUND_RETURN", "RECEIPT_PAYMENT", "DATA_CUSTOMER", "CUSTOMER_LEDGER"):
        assert "합계 = 미수 잔액 + 승인 대기(미수 증가) + 이번 요청" in GUIDES[menuid]["detail"], menuid
    control = GUIDES["CONTROL_MANAGEMENT"]["detail"]
    assert "매입반품: 등록 · 삭제" in control and "매출반품: 등록 · 삭제" in control and "[반품 통제]" in control
    assert "[승인 통제]" in GUIDES["INBOUND_RETURN"]["detail"] and "[승인 통제]" in GUIDES["OUTBOUND_RETURN"]["detail"]
    assert "여신" not in GUIDES["INBOUND_RETURN"]["summary"]


def test_instructions_mention_credit_only_with_tool():
    from services.ai import AIChat as chat

    seller = {**_user(T03_USER, {"OUTBOUND_REGISTER"}), "companyname": "t", "username": "t"}
    stock = {**_user(T03_USER, {"STOCK_CURRENT"}), "companyname": "t", "username": "t"}
    assert "credit_status 로 숫자를 조회" in chat._instructions(seller, tools.tools_for(seller))
    assert "credit_status" not in chat._instructions(stock, tools.tools_for(stock))
