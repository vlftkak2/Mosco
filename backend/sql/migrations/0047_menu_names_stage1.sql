-- 0047: 메뉴 명칭 변경 1단계 (12/06 요청 '[스틸119] 메뉴 명칭 변경 요청 (1단계: 이름만)') · 다시 실행해도 안전
-- 메뉴 카탈로그의 이름(menuname)만 바꾼다. 메뉴 ID · 권한 · 정렬 순서 · 공개 범위는 그대로.
-- 결재설정의 두 권한('결재설정(전자결재)' · '결재설정(승인 통제)')과 이름이 그대로인 메뉴는 건드리지 않는다.
UPDATE menucatalog01t m
   SET menuname = v.menuname
  FROM (VALUES
    ('EAPPROVAL_INBOX',            '결재대기함'),
    ('EAPPROVAL_DONE',             '결재완료함'),
    ('STOCK_HISTORY',              '재고수불현황'),
    ('STOCK_INITIAL',              '기초재고등록'),
    ('INOUTMOVE_REGISTER',         '재고이동등록'),
    ('INOUTMOVE_SEARCH',           '재고이동현황'),
    ('AI_ORDER_RECOGNITION',       '주문서인식'),
    ('AI_ORDER_MANAGEMENT',        '주문서관리'),
    ('AI_OPTIMIZATION',            '가공최적화'),
    ('ITEM_PROCESS_REGISTER',      '재고가공등록'),
    ('ITEM_PROCESS_SEARCH',        '재고가공현황'),
    ('ITEM_PROCESS_MASTER',        '가공공정등록'),
    ('GROSS_PROFIT',               '매출이익률분석'),
    ('GROSS_PROFIT_DASHBOARD',     '이익현황'),
    ('RECEIPT_PAYMENT',            '수금지급등록'),
    ('RECEIPT_PAYMENT_SEARCH',     '수금지급현황'),
    ('INSTRUMENT_STATUS',          '어음수표현황'),
    ('CUSTOMER_LEDGER',            '거래처원장'),
    ('CUSTOMER_BALANCE_DASHBOARD', '자금현황'),
    ('TAX_INVOICE',                '전자세금계산서'),
    ('EAPPROVAL_LEAVE_LEDGER',     '연차관리'),
    ('WORKPLACE_MANAGEMENT',       '회사정보'),
    ('DATA_CODE',                  '공통코드'),
    ('DATA_ITEM',                  '품목코드'),
    ('COMPANY_REGISTRATION',       '고객사관리'),
    ('USER_MENU_PERMISSION',       '권한관리'),
    ('LICENSE_REVENUE',            '라이선스현황'),
    ('SHARED_STOCK',               '타사재고현황'),
    ('AI_COST',                    '연동비용현황')
  ) AS v(menuid, menuname)
 WHERE m.menuid = v.menuid
   AND m.menuname IS DISTINCT FROM v.menuname;
