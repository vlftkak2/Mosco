-- 0048: 메뉴 개편 2단계 (2026-12-06) · 다시 실행해도 같은 결과
--  1) 새 메뉴 4개 (화면은 '준비 중' · 기능은 나중에): 게시판 › 고객센터 › 공지사항,
--     설정 › 요금관리 › 요금제정보 · 사용량현황 · 충전금관리. 메뉴권한은 화면 하나에 하나 (0028 규칙).
--  2) 정렬 순서(sort_order)를 새 네비 순서로: 메인 · 결재 · 매입 · 재고 · 가공 · 매출 · 자금 · 인사 · 게시판 · 설정 · 어드민
--     (권한관리 화면의 묶음 안 순서가 이 값을 따른다). 메뉴 ID · 이름 · 기존 권한은 그대로.
--  3) 새 메뉴 권한: 공지사항 = 상담게시판을 쓰는 계정, 요금관리 3개 = 권한관리를 가진 계정(회사 관리자)에게 켜 준다.

-- ① 새 메뉴
INSERT INTO menucatalog01t (menuid, menuname, access_scope, assignable, sort_order, useyn) VALUES
    ('NOTICE',          '공지사항',   'COMPANY', TRUE, 44, 'Y'),
    ('PLAN_INFO',       '요금제정보', 'COMPANY', TRUE, 53, 'Y'),
    ('PLAN_USAGE',      '사용량현황', 'COMPANY', TRUE, 54, 'Y'),
    ('PREPAID_BALANCE', '충전금관리', 'COMPANY', TRUE, 55, 'Y')
ON CONFLICT (menuid) DO UPDATE
   SET menuname = EXCLUDED.menuname, access_scope = EXCLUDED.access_scope, assignable = TRUE, useyn = 'Y';

-- ② 정렬 순서 (새 네비 순서)
UPDATE menucatalog01t m
   SET sort_order = v.ord
  FROM (VALUES
    ('HOME', 1), ('AI_ASSISTANT', 2), ('PAYROLL_MY', 3), ('EAPPROVAL_LEAVE', 4),
    ('EAPPROVAL', 5), ('EAPPROVAL_DRAFTS', 6), ('EAPPROVAL_MINE', 7), ('EAPPROVAL_INBOX', 8), ('EAPPROVAL_DONE', 9),
    ('EAPPROVAL_FORM_MANAGE', 10), ('EAPPROVAL_FORM', 11), ('CONTROL_MANAGEMENT', 12),
    ('INBOUND_REGISTER', 13), ('INBOUND_RETURN', 14), ('INBOUND_SEARCH', 15),
    ('STOCK_CURRENT', 16), ('STOCK_HISTORY', 17), ('STOCK_INITIAL', 18), ('INOUTMOVE_REGISTER', 19), ('INOUTMOVE_SEARCH', 20),
    ('AI_ORDER_RECOGNITION', 21), ('AI_ORDER_MANAGEMENT', 22), ('AI_OPTIMIZATION', 23),
    ('ITEM_PROCESS_REGISTER', 24), ('ITEM_PROCESS_SEARCH', 25), ('ITEM_PROCESS_MASTER', 26),
    ('GROSS_PROFIT_DASHBOARD', 27), ('OUTBOUND_REGISTER', 28), ('OUTBOUND_RETURN', 29), ('OUTBOUND_SEARCH', 30),
    ('GROSS_PROFIT', 31), ('TAX_INVOICE', 32),
    ('CUSTOMER_BALANCE_DASHBOARD', 33), ('RECEIPT_PAYMENT', 34), ('RECEIPT_PAYMENT_SEARCH', 35), ('INSTRUMENT_STATUS', 36),
    ('CUSTOMER_LEDGER', 37),
    ('USER_MANAGEMENT', 38), ('EAPPROVAL_LEAVE_LEDGER', 39), ('EAPPROVAL_LEAVE_SETTING', 40),
    ('PAYROLL', 41), ('PAYROLL_LEDGER', 42), ('PAYROLL_ITEMS', 43),
    ('NOTICE', 44), ('CUSTOMER_SUPPORT', 45),
    ('DATA_CODE', 46), ('DATA_ITEM', 47), ('DATA_CUSTOMER', 48), ('WORKPLACE_MANAGEMENT', 49),
    ('COMPANY_USER_MANAGEMENT', 50), ('USER_MENU_PERMISSION', 51), ('MONTH_CLOSING', 52),
    ('PLAN_INFO', 53), ('PLAN_USAGE', 54), ('PREPAID_BALANCE', 55),
    ('COMPANY_REGISTRATION', 56), ('LICENSE_REVENUE', 57), ('SHARED_STOCK', 58), ('AI_COST', 59), ('TAX_INVOICE_USAGE', 60)
  ) AS v(menuid, ord)
 WHERE m.menuid = v.menuid
   AND m.sort_order IS DISTINCT FROM v.ord;

-- ③ 새 메뉴 권한 (이미 있는 행은 건드리지 않는다 → 관리자가 끈 것은 다시 켜지지 않음)
INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
SELECT p.companyid, p.useremail, 'NOTICE', 'Y', 'menu-layout-20261206'
  FROM usermenupermission01t p
 WHERE p.menuid = 'CUSTOMER_SUPPORT' AND UPPER(COALESCE(p.useyn, 'N')) = 'Y'
ON CONFLICT (companyid, useremail, menuid) DO NOTHING;

INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
SELECT p.companyid, p.useremail, v.menuid, 'Y', 'menu-layout-20261206'
  FROM usermenupermission01t p
 CROSS JOIN (VALUES ('PLAN_INFO'), ('PLAN_USAGE'), ('PREPAID_BALANCE')) AS v(menuid)
 WHERE p.menuid = 'USER_MENU_PERMISSION' AND UPPER(COALESCE(p.useyn, 'N')) = 'Y'
ON CONFLICT (companyid, useremail, menuid) DO NOTHING;
