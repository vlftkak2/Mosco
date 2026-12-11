"""AI 업무비서: 모스코 전용 + 메뉴권한별 자료 제한 (OpenAI 는 호출하지 않는다).

  - 고객사 계정은 API 자체가 403 (메뉴권한을 어떻게 넣든)
  - 조회 도구는 사용자의 메뉴권한에 맞는 것만 모델에 보이고, 실행 직전에 다시 검사한다
  - 급여 · 휴가는 본인 것만 (12/09): 나의 급여 · 나의 휴가 도구는 사람을 고르는 칸이 없고 로그인 계정 것만 준다
  - 다른 사람의 급여 · 휴가 · 인사 화면은 권한과 관계없이(모스코 MASTER 포함) 도구도 업무 안내도 없다
  - 다른 회사 자료는 어떤 도구로도 나오지 않는다 (회사는 늘 로그인한 회사)
"""
import json
from helpers import T01_MASTER, T01_USER

from services.ai import AIChatTools as tools


def _user(menus, companyid="001", authority="USER"):
    return {"companyid": companyid, "authority": authority, "menuids": frozenset(menus), "email": "chat@test.local"}


def test_customer_company_cannot_use_assistant(api):
    for who in (T01_MASTER, T01_USER):
        assert api.get("/api/ai-chat/status", user=who).status_code == 403
        assert api.post("/api/ai-chat/messages", user=who,
                        json={"messages": [{"role": "user", "content": "재고 알려줘"}]}).status_code == 403


def _data_tools(user):
    """자료 조회 도구 (메뉴 사용 방법 menu_guide 는 안내가 있는 메뉴가 하나라도 있으면 같이 보인다)."""
    return [t["name"] for t in tools.tools_for(user) if t["name"] != "menu_guide"]


def test_tools_follow_menu_permissions():
    assert _data_tools(_user({"STOCK_CURRENT"})) == ["stock_summary"]
    assert tools.tools_for(_user(set())) == []
    # 같은 계산을 쓰는 두 메뉴 중 하나만 있어도 된다
    assert _data_tools(_user({"GROSS_PROFIT"})) == ["gross_profit_summary"]
    assert _data_tools(_user({"CUSTOMER_LEDGER"})) == ["receivable_payable_summary", "credit_status"]
    # 다른 사람 급여 · 인사 화면 권한만 있으면 쓸 도구도 안내도 없다
    assert tools.tools_for(_user({"PAYROLL", "PAYROLL_LEDGER", "PAYROLL_ITEMS", "USER_MANAGEMENT",
                                  "EAPPROVAL_LEAVE_LEDGER", "EAPPROVAL_LEAVE_SETTING"})) == []
    # 본인 급여 · 휴가는 그 화면 권한으로
    assert _data_tools(_user({"PAYROLL_MY"})) == ["my_payroll"]
    assert _data_tools(_user({"EAPPROVAL_LEAVE"})) == ["my_leave"]
    # 모스코 MASTER 는 전부
    assert len(tools.tools_for(_user(set(), authority="MASTER"))) == len(tools.TOOLS)


def test_run_tool_rechecks_permission_even_if_model_calls_it():
    user = _user({"STOCK_CURRENT"})
    result = tools.run_tool(user, "outbound_summary", {"date_from": "2026-11-01", "date_to": "2026-11-30",
                                                       "customer": None, "item_search": None, "warehouse": None, "group_by": "none"})
    assert "권한이 없어" in result["error"]
    assert "error" in tools.run_tool(user, "no_such_tool", {})


def test_process_guides_follow_menu_permissions():
    names = [name for name, _ in tools.guides_for(_user({"STOCK_CURRENT"}))]
    assert names == ["현재고현황"]
    assert not any("급여" in name for name in names)


def test_other_peoples_payroll_is_blocked_for_everyone():
    """다른 사람 급여 · 휴가 · 인사 화면은 어떤 도구 · 안내에도 묶이지 않는다. 본인 도구는 사람을 고르는 칸이 없다."""
    master = _user(set(), authority="MASTER")
    hr_admin = {"PAYROLL", "PAYROLL_LEDGER", "PAYROLL_ITEMS", "USER_MANAGEMENT", "EAPPROVAL_LEAVE_LEDGER", "EAPPROVAL_LEAVE_SETTING"}
    assert not hr_admin & {menu for t in tools.TOOLS for menu in t["menus"]}
    assert "error" in tools.run_tool(master, "payroll_summary", {"from_ym": "2026-01", "to_ym": "2026-02", "detail_ym": None})
    specs = {t["name"]: t for t in tools.openai_tools(tools.tools_for(master), master)}
    assert set(specs["my_payroll"]["parameters"]["properties"]) == {"payym", "year"}
    assert set(specs["my_leave"]["parameters"]["properties"]) == {"year"}
    from services.ai.AIChatGuides import GUIDES, GUIDE_MENUS
    assert not hr_admin & set(GUIDES) and not hr_admin & {m for ms in GUIDE_MENUS.values() for m in ms}
    assert tools.OTHER_PEOPLE_MENUS >= hr_admin


def test_instructions_own_only_and_other_company():
    from services.ai import AIChat as chat

    master = {**_user(set(), authority="MASTER"), "companyname": "모스코", "username": "t"}
    text = chat._instructions(master, tools.tools_for(master))
    assert "다른 사람의 급여 · 휴가 · 인사 정보는 AI 업무비서에서 안내하지 않습니다" in text
    assert "본인 급여는 my_payroll 로만" in text and "본인 휴가 · 연차는 my_leave 로만" in text
    assert "다른 회사 자료는 볼 수 없습니다" in text and "다른 회사 자료는 AI 업무비서에서 안내하지 않습니다" in text
    assert "그 자료는 AI 업무비서에서 조회하지 않습니다" in text and "그 메뉴 권한이 없어 답할 수 없습니다" in text
    # 본인 급여 권한이 없으면 권한 문구로
    user = {**_user({"STOCK_CURRENT"}), "companyname": "모스코", "username": "t"}
    text = chat._instructions(user, tools.tools_for(user))
    assert "나의 급여 메뉴 권한이 없어 답할 수 없습니다" in text and "my_payroll 로만" not in text
    assert "현재고현황" in text.split("자료까지 조회해 답하는 메뉴:")[1].split("\n")[0]
    assert "매출현황" in text.split("메뉴 묶음 (이 사용자 기준)")[1].split("- 권한 없는 메뉴:")[1]


def test_bad_tool_arguments_return_message_not_exception():
    user = _user({"OUTBOUND_SEARCH"})
    result = tools.run_tool(user, "outbound_summary", {"date_from": "2026-12-01", "date_to": "2026-01-01",
                                                       "customer": None, "item_search": None, "warehouse": None, "group_by": "none"})
    assert result == {"error": "시작일이 종료일보다 늦습니다."}
    result = tools.run_tool(user, "outbound_summary", {"date_from": "x", "date_to": "2026-01-01",
                                                       "customer": None, "item_search": None, "warehouse": None, "group_by": "none"})
    assert "YYYY-MM-DD" in result["error"]


def test_leave_guides_only_for_own_screens():
    """휴가 안내는 나의 휴가(본인 화면)에만 — 휴가설정 · 연차관리 권한만으로는 휴가 안내가 없다."""
    names = [name for name, _ in tools.guides_for(_user({"EAPPROVAL_LEAVE_SETTING", "EAPPROVAL_LEAVE_LEDGER", "PAYROLL"}))]
    assert names == []
    assert [name for name, _ in tools.guides_for(_user({"EAPPROVAL_LEAVE"}))] == ["나의 휴가"]
    assert [name for name, _ in tools.guides_for(_user({"PAYROLL_MY"}))] == ["나의 급여"]


def test_new_tools_follow_menu_permissions():
    expect = {
        "RECEIPT_PAYMENT_SEARCH": "receipt_payment_summary", "STOCK_HISTORY": "stock_movement_summary",
        "INOUTMOVE_SEARCH": "transfer_summary", "INSTRUMENT_STATUS": "instrument_summary",
        "ITEM_PROCESS_SEARCH": "process_summary", "AI_ORDER_MANAGEMENT": "ai_order_status",
        "MONTH_CLOSING": "month_close_status", "CONTROL_MANAGEMENT": "approval_status",
    }
    for menu, name in expect.items():
        names = [t["name"] for t in tools.tools_for(_user({menu}))]
        assert name in names, menu
        others = set(expect.values()) - {name}
        assert not others & set(names), menu


def test_document_kinds_follow_menu_permissions():
    user = _user({"INBOUND_SEARCH"})
    specs = {t["name"]: t for t in tools.openai_tools(tools.tools_for(user), user)}
    assert specs["document_search"]["parameters"]["properties"]["kind"]["enum"] == ["inbound"]
    assert specs["document_detail"]["parameters"]["properties"]["kind"]["enum"] == ["inbound"]
    # 모델이 다른 종류를 억지로 넣어도 실행 직전에 막는다
    result = tools.run_tool(user, "document_detail", {"kind": "outbound", "receiptno": "OUT1"})
    assert "권한이 없어" in result["error"]
    result = tools.run_tool(user, "document_search", {"kind": "receipt_payment", "date_from": None, "date_to": None,
                                                      "customer": None, "keyword": None})
    assert "권한이 없어" in result["error"]
    # 전표 메뉴가 하나도 없으면 전표 도구 자체가 없다
    assert not {"document_search", "document_detail"} & {t["name"] for t in tools.tools_for(_user({"STOCK_CURRENT"}))}


def test_menu_guide_follows_menu_permissions():
    user = _user({"STOCK_CURRENT", "INBOUND_REGISTER"})
    spec = {t["name"]: t for t in tools.openai_tools(tools.tools_for(user), user)}["menu_guide"]
    assert set(spec["parameters"]["properties"]["menus"]["items"]["enum"]) == {"현재고현황", "매입등록"}
    result = tools.run_tool(user, "menu_guide", {"menus": ["매입등록", "매출등록", "없는메뉴"]})
    assert [g["menu"] for g in result["guides"]] == ["매입등록"]
    assert result["no_permission"] == ["매출등록"] and result["unknown"] == ["없는메뉴"]
    # 요약은 권한 있는 메뉴만
    assert sorted(name for name, _ in tools.guides_for(user)) == ["매입등록", "현재고현황"]


def test_guides_have_no_sensitive_topics():
    """급여 · 휴가 이야기는 본인 화면 안내(나의 급여 · 나의 휴가)와 AI 업무비서 안내에만."""
    from services.ai.AIChatGuides import GUIDES
    for menuid, guide in GUIDES.items():
        if menuid in {"PAYROLL_MY", "EAPPROVAL_LEAVE", "AI_ASSISTANT"}:
            continue
        text = guide["summary"] + guide["detail"]
        assert "급여" not in text and "휴가" not in text and "연차" not in text, menuid
    assert not {"PAYROLL", "PAYROLL_LEDGER", "PAYROLL_ITEMS", "USER_MANAGEMENT", "EAPPROVAL_LEAVE_LEDGER", "EAPPROVAL_LEAVE_SETTING"} & set(GUIDES)


def test_guides_cover_current_menus_with_current_names(api):
    """현재 메뉴(menucatalog01t) 기준: 안내 이름 = 메뉴 이름, 다른 사람 인사 화면을 뺀 모든 메뉴에 안내가 있다,
    모든 메뉴가 AI 답변 묶음(자료 · 방법만 · 다른 사람 · 다른 회사) 중 하나로 정해진다."""
    from helpers import rows
    from services.ai.AIChatGuides import GUIDES, GUIDE_MENUS

    catalog = {r["menuid"]: r["menuname"] for r in rows("SELECT menuid, menuname FROM menucatalog01t WHERE useyn = 'Y'")}
    for menuid, guide in GUIDES.items():
        assert menuid in catalog, menuid
        if menuid != "EAPPROVAL":   # 결재 문서함 5개를 묶은 안내
            assert guide["label"] == catalog[menuid], (menuid, guide["label"], catalog[menuid])
    covered = set(GUIDES) | {m for ms in GUIDE_MENUS.values() for m in ms}
    no_guide = {"PAYROLL", "PAYROLL_LEDGER", "PAYROLL_ITEMS", "USER_MANAGEMENT", "EAPPROVAL_LEAVE_LEDGER", "EAPPROVAL_LEAVE_SETTING"}
    assert set(catalog) - covered == no_guide
    for menuid in catalog:   # 도구 · 묶음 목록의 메뉴 코드가 현재 메뉴에 있다 (이름이 바뀌어도 코드는 그대로)
        pass
    assert {m for t in tools.TOOLS for m in t["menus"]} <= set(catalog)
    assert tools.OTHER_PEOPLE_MENUS <= set(catalog) and tools.OTHER_COMPANY_MENUS <= set(catalog)
    tools._MENU_CACHE["until"] = 0
    cover = tools.menu_coverage(_user(set(), authority="MASTER"))
    assert cover["no_permission"] == []
    assert sum(len(v) for v in cover.values()) == len(catalog) - 1   # AI 업무비서 자신만 빠진다
    assert "대시보드" in cover["guide_only"] and "급여등록" in cover["other_people"] and "타사재고현황" in cover["other_company"]
    assert {"나의 급여", "나의 휴가", "전자세금계산서", "거래처관리", "결재대기함"} <= set(cover["data"])


def test_return_documents_and_stock_direction(api):
    """반품 전표: 메뉴권한별 전표 종류 + 수불 방향 (매입반품 = 나감, 매출반품 = 들어옴)."""
    from helpers import create_inbound, create_outbound, inbound_line, ok, outbound_line

    user = _user({"INBOUND_RETURN"})
    specs = {t["name"]: t for t in tools.openai_tools(tools.tools_for(user), user)}
    assert specs["document_search"]["parameters"]["properties"]["kind"]["enum"] == ["inbound_return"]
    assert "권한이 없어" in tools.run_tool(user, "document_detail", {"kind": "outbound_return", "receiptno": "RO1"})["error"]

    inno, (key,) = create_inbound(api, "2026-11-02", lines=[inbound_line(itemname="테스트시트", qty="10", weight="1000")])
    outno = create_outbound(api, "2026-11-05", [outbound_line(key, 4, 400)])
    back = ok(api.post("/api/outbound-return/receipts", json={"receptdate": "2026-11-06", "orgreceiptno": outno,
                                                              "items": [{"orglineno": 1, "qty": "1", "weight": "100"}]}))["receiptno"]
    t01 = {"companyid": "T01", "authority": "USER", "menuids": frozenset({"STOCK_HISTORY", "OUTBOUND_RETURN"}), "email": "chat@test.local"}
    moved = tools.run_tool(t01, "stock_movement_summary", {"date_from": "2026-11-01", "date_to": "2026-11-30", "group_by": "month",
                                                  "item_search": None, "warehouse_search": None, "thickness": None,
                                                  "width": None, "length": None})
    assert "groups" in moved, moved
    month = next(g for g in moved["groups"] if g["month"] == "2026-11")
    assert (month["in_weight"], month["out_weight"]) == (1100, 400), month   # 매입 1000 + 매출반품 100 / 매출 400
    found = tools.run_tool(t01, "document_detail", {"kind": "outbound_return", "receiptno": back})
    assert found["header"]["orgreceiptno"] == outno and found["items"][0]["weight"] == 100
    ok(api.delete(f"/api/outbound-return/receipts/{back}"))
    ok(api.delete(f"/api/outbound-register/receipts/{outno}"))
    ok(api.delete(f"/api/inbound-register/receipts/{inno}"))


# ── 12/09 본인 급여 · 본인 휴가 · 결재함 · 기준정보 · 공지 ──────────────────────────────────
from helpers import T01_MASTER, T01_USER, execute   # noqa: E402

_SLIP = """INSERT INTO pay_slip01t (companyid, payym, useremail, paydate, pay_base, ded_income, closeyn)
           VALUES ('T01', %s, %s, %s, %s, %s, %s)"""


def _clean_hr():
    execute("DELETE FROM pay_slip01t WHERE companyid = 'T01' AND payym IN ('2025-01', '2025-02')")
    execute("DELETE FROM eappr_step01t WHERE companyid = 'T01' AND docno LIKE 'AICT%%'")
    execute("DELETE FROM eappr_doc01t WHERE companyid = 'T01' AND docno LIKE 'AICT%%'")
    execute("DELETE FROM eappr_leave01t WHERE companyid = 'T01' AND leaveyear = 2025 AND useremail = ANY(%s)", ([T01_MASTER, T01_USER],))


def _doc(no, writer, formcode, status, content, approver=None):
    execute("""INSERT INTO eappr_doc01t (companyid, companyname, docno, formcode, title, status, content, current_step, submitted_at, created_by)
               VALUES ('T01', 'T', %s, %s, %s, %s, %s::jsonb, 1, now(), %s)""",
            (no, formcode, f"{formcode} 테스트", status, json.dumps(content), writer))
    if approver:
        execute("INSERT INTO eappr_step01t (companyid, docno, step, approver, status) VALUES ('T01', %s, 1, %s, 'WAIT')", (no, approver))


def test_my_payroll_and_leave_return_only_own(api):
    _clean_hr()
    try:
        execute(_SLIP, ("2025-01", T01_USER, "2025-01-25", 3_000_000, 50_000, "Y"))
        execute(_SLIP, ("2025-02", T01_USER, "2025-02-25", 3_100_000, 51_000, "N"))   # 마감 전 → 안 보임
        execute(_SLIP, ("2025-01", T01_MASTER, "2025-01-25", 9_000_000, 900_000, "Y"))
        execute("INSERT INTO eappr_leave01t (companyid, companyname, useremail, leaveyear, granted_days, created_by) VALUES ('T01', 'T', %s, 2025, 15, 'pytest')", (T01_USER,))
        execute("INSERT INTO eappr_leave01t (companyid, companyname, useremail, leaveyear, granted_days, created_by) VALUES ('T01', 'T', %s, 2025, 25, 'pytest')", (T01_MASTER,))
        _doc("AICT0001", T01_USER, "LEAVE", "APPROVED", {"kind": "ANNUAL", "date_from": "2025-03-03", "date_to": "2025-03-04", "days": 2, "reason": "본인"})
        _doc("AICT0002", T01_MASTER, "LEAVE", "APPROVED", {"kind": "ANNUAL", "date_from": "2025-03-03", "date_to": "2025-03-07", "days": 5, "reason": "남"})
        # 급여 담당 권한(급여등록)까지 있어도 본인 것만, 모델이 남의 이메일을 넣어도 무시된다
        me = {**_user({"PAYROLL_MY", "PAYROLL", "EAPPROVAL_LEAVE", "EAPPROVAL_LEAVE_LEDGER"}, companyid="T01"), "email": T01_USER}
        pay = tools.run_tool(me, "my_payroll", {"payym": None, "year": 2025, "email": T01_MASTER, "useremail": T01_MASTER})
        assert [s["payym"] for s in pay["slips"]] == ["2025-01"], pay
        assert pay["slips"][0]["pays"] == {"기본급": 3_000_000} and pay["slips"][0]["net_pay"] == 2_950_000
        assert "9000000" not in json.dumps(pay) and "accountno" not in json.dumps(pay)
        assert "error" in tools.run_tool(me, "my_payroll", {"payym": "2025-02", "year": None})   # 마감 전
        leave = tools.run_tool(me, "my_leave", {"year": 2025, "email": T01_MASTER})
        assert leave["current"]["granted"] == 15 and leave["current"]["used"] == 2 and leave["current"]["remain"] == 13
        assert [i["docno"] for i in leave["approved_items"]] == ["AICT0001"]
        # 권한이 없으면 도구가 없고, 억지로 불러도 막힌다
        other = {**_user({"PAYROLL", "EAPPROVAL_LEAVE_LEDGER"}, companyid="T01"), "email": T01_USER}
        assert "권한이 없어" in tools.run_tool(other, "my_payroll", {"payym": None, "year": None})["error"]
        assert "권한이 없어" in tools.run_tool(other, "my_leave", {"year": None})["error"]
    finally:
        _clean_hr()


def test_eapproval_box_hides_other_peoples_leave(api):
    _clean_hr()
    try:
        _doc("AICT0011", T01_MASTER, "LEAVE", "PENDING", {"kind": "ANNUAL", "date_from": "2025-04-01", "date_to": "2025-04-01", "days": 1, "reason": "남의 휴가"}, approver=T01_USER)
        _doc("AICT0012", T01_MASTER, "TRIP", "PENDING", {"title": "출장"}, approver=T01_USER)
        me = {**_user({"EAPPROVAL_INBOX"}, companyid="T01"), "email": T01_USER}
        spec = {t["name"]: t for t in tools.openai_tools(tools.tools_for(me), me)}["eapproval_status"]
        assert spec["parameters"]["properties"]["box"]["enum"] == ["todo"]
        result = tools.run_tool(me, "eapproval_status", {"box": "todo", "status": "ALL", "date_from": None, "date_to": None, "keyword": None})
        assert [d["docno"] for d in result["documents"]] == ["AICT0012"] and result["hidden_leave_docs"] == 1
        # 건수는 화면과 같게(휴가신청서 포함), 내용은 빼고
        assert result["document_count"] == 2 and result["my_turn_count"] == 2
        text = json.dumps(result, ensure_ascii=False)
        assert "남의 휴가" not in text and "2025-04-01" not in text and "AICT0011" not in text
        # 다른 결재함은 그 화면 권한이 있어야
        assert "권한이 없어" in tools.run_tool(me, "eapproval_status", {"box": "mine", "status": "ALL", "date_from": None, "date_to": None, "keyword": None})["error"]
        # 본인이 쓴 휴가신청서는 본인 보낸문서함에 보인다
        writer = {**_user({"EAPPROVAL_MINE"}, companyid="T01"), "email": T01_MASTER}
        mine = tools.run_tool(writer, "eapproval_status", {"box": "mine", "status": "ALL", "date_from": None, "date_to": None, "keyword": None})
        assert {"AICT0011", "AICT0012"} <= {d["docno"] for d in mine["documents"]} and "hidden_leave_docs" not in mine
    finally:
        _clean_hr()


def test_master_lookup_is_company_scoped_and_menu_scoped(api):
    execute("DELETE FROM customer01t WHERE customercode = 'AIX01'")
    try:
        execute("""INSERT INTO customer01t (companyid, companyname, customercode, customername, businessno, useyn)
                   VALUES ('T02', 'T02', 'AIX01', 'AI격리거래처', '000-00-00000', 'Y')""")
        args = {"kind": "customer", "keyword": "AI격리", "code_group": None, "include_unused": True}
        t01 = _user({"DATA_CUSTOMER"}, companyid="T01")
        t02 = _user({"DATA_CUSTOMER"}, companyid="T02")
        assert tools.run_tool(t01, "master_lookup", args)["count"] == 0
        assert tools.run_tool(t02, "master_lookup", args)["rows"][0]["customername"] == "AI격리거래처"
        # 모델이 회사를 바꾸려 해도 칸이 없다
        assert tools.run_tool(t01, "master_lookup", {**args, "companyid": "T02"})["count"] == 0
        # 종류마다 그 화면 권한
        spec = {t["name"]: t for t in tools.openai_tools(tools.tools_for(t01), t01)}["master_lookup"]
        assert spec["parameters"]["properties"]["kind"]["enum"] == ["customer"]
        assert "권한이 없어" in tools.run_tool(t01, "master_lookup", {**args, "kind": "item"})["error"]
        company = tools.run_tool(_user({"WORKPLACE_MANAGEMENT"}, companyid="T01"), "master_lookup",
                                 {"kind": "company", "keyword": None, "code_group": None, "include_unused": False})
        assert company["company"]["companyname"] and "logoimage" not in company["company"]
    finally:
        execute("DELETE FROM customer01t WHERE customercode = 'AIX01'")


def test_new_tools_need_their_menus():
    cases = {"TAX_INVOICE": "tax_invoice_status", "AI_OPTIMIZATION": "optimization_status", "CUSTOMER_SUPPORT": "notice_list",
             "NOTICE": "notice_list", "EAPPROVAL_DONE": "eapproval_status", "DATA_CODE": "master_lookup"}
    for menu, name in cases.items():
        assert name in _data_tools(_user({menu})), menu
    nobody = _user({"HOME"})
    for name in set(cases.values()) | {"my_payroll", "my_leave"}:
        assert "권한이 없어" in tools.run_tool(nobody, name, {})["error"], name
    # 다른 회사 자료 화면 권한만 있으면 자료 도구가 없다 (사용 방법만)
    assert _data_tools(_user(tools.OTHER_COMPANY_MENUS)) == []
