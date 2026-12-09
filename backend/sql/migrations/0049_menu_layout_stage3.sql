-- 0049: 메뉴 개편 3단계 (2026-12-08 네비 시안 V3) · 다시 실행해도 같은 결과
--  1) 이름: 가공공정등록 → 가공공정관리
--  2) 충전금관리: 설정 › 요금관리 → 어드민 › 서비스관리. 어드민은 모스코 전용이라 이 메뉴도 모스코 전용(PLATFORM)으로 바꾼다.
--     고객사 계정에 켜져 있던 권한 행은 지우지 않는다 (PLATFORM 메뉴는 행이 있어도 고객사에서는 열리지 않음).
--  3) 정렬 순서(sort_order)를 새 네비 순서로 (권한관리 화면의 묶음 안 순서). 메뉴 ID · 권한 행은 그대로.

UPDATE menucatalog01t SET menuname = '가공공정관리'
 WHERE menuid = 'ITEM_PROCESS_MASTER' AND menuname IS DISTINCT FROM '가공공정관리';

UPDATE menucatalog01t SET access_scope = 'PLATFORM'
 WHERE menuid = 'PREPAID_BALANCE' AND access_scope IS DISTINCT FROM 'PLATFORM';

UPDATE menucatalog01t m
   SET sort_order = v.ord
  FROM (VALUES
    ('USER_MANAGEMENT', 38), ('PAYROLL', 39), ('PAYROLL_LEDGER', 40), ('PAYROLL_ITEMS', 41),
    ('EAPPROVAL_LEAVE_LEDGER', 42), ('EAPPROVAL_LEAVE_SETTING', 43),
    ('NOTICE', 44), ('CUSTOMER_SUPPORT', 45),
    ('WORKPLACE_MANAGEMENT', 46), ('DATA_CODE', 47), ('DATA_ITEM', 48), ('DATA_CUSTOMER', 49),
    ('COMPANY_USER_MANAGEMENT', 50), ('USER_MENU_PERMISSION', 51), ('MONTH_CLOSING', 52),
    ('PLAN_INFO', 53), ('PLAN_USAGE', 54),
    ('COMPANY_REGISTRATION', 55), ('PREPAID_BALANCE', 56),
    ('LICENSE_REVENUE', 57), ('AI_COST', 58), ('SHARED_STOCK', 59), ('TAX_INVOICE_USAGE', 60)
  ) AS v(menuid, ord)
 WHERE m.menuid = v.menuid
   AND m.sort_order IS DISTINCT FROM v.ord;
