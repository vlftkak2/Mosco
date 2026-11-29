-- 메뉴 이름 변경 (2026-11-29) · 여러 번 실행해도 같은 결과 · 0014 다음
--  PAYROLL_ITEMS: '지급항목 설정' → '급여설정' (화면 MainLayout 메뉴 이름과 같게)
UPDATE menucatalog01t SET menuname = '급여설정' WHERE menuid = 'PAYROLL_ITEMS' AND menuname IS DISTINCT FROM '급여설정';
