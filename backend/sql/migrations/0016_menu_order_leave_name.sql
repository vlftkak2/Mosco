-- 메뉴 이름 · 순서 정리 (2026-11-29) · 여러 번 실행해도 같은 결과 · 0015 다음
--  1) 급여설정(PAYROLL_ITEMS): 내 급여현황(PAYROLL_MY) 바로 다음 순서 (화면 메뉴 MainLayout 과 같게)
--     뒤 메뉴들은 순서를 하나씩 민다 (서로의 앞뒤는 그대로).
--  2) 휴가현황 → 내 휴가현황 (본인 휴가만 보는 화면)
--  3) 메뉴권한관리에 보이는 권한 이름도 맞춘다
--     EAPPROVAL: '결재 문서 · 휴가현황' → '결재 문서 · 내 휴가현황'
--     PAYROLL  : '급여등록 · 급여대장' → '급여등록 · 급여대장 · 급여설정' (급여설정도 이 권한으로 들어간다)
DO $$
DECLARE
    my_sort integer;
BEGIN
    SELECT sort_order INTO my_sort FROM menucatalog01t WHERE menuid = 'PAYROLL_MY';
    IF my_sort IS NOT NULL AND (SELECT sort_order FROM menucatalog01t WHERE menuid = 'PAYROLL_ITEMS') IS DISTINCT FROM my_sort + 1 THEN
        UPDATE menucatalog01t SET sort_order = sort_order + 1 WHERE sort_order > my_sort AND menuid <> 'PAYROLL_ITEMS';
        UPDATE menucatalog01t SET sort_order = my_sort + 1 WHERE menuid = 'PAYROLL_ITEMS';
    END IF;
END $$;

UPDATE menucatalog01t SET menuname = '내 휴가현황' WHERE menuid = 'EAPPROVAL_LEAVE' AND menuname IS DISTINCT FROM '내 휴가현황';
UPDATE menucatalog01t SET menuname = '결재 문서 · 내 휴가현황' WHERE menuid = 'EAPPROVAL' AND menuname IS DISTINCT FROM '결재 문서 · 내 휴가현황';
UPDATE menucatalog01t SET menuname = '급여등록 · 급여대장 · 급여설정' WHERE menuid = 'PAYROLL' AND menuname IS DISTINCT FROM '급여등록 · 급여대장 · 급여설정';
