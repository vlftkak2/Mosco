-- 0041: 인사 메뉴 순서 바로잡기 (2026-12-06) · 다시 실행해도 같은 결과
--  0038 에서 휴가현황 · 휴가설정이 같은 순서값(30)이라 메뉴권한관리에 이름순(휴가설정 → 휴가현황)으로 보였다.
--  리본 메뉴와 같게: 나의 휴가(29) → 휴가현황(30) → 휴가설정(31) → 급여등록 …
--  뒤쪽 메뉴는 순서값을 1씩 민다 (두 메뉴가 아직 같은 값일 때 한 번만).
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM menucatalog01t a JOIN menucatalog01t b ON a.sort_order = b.sort_order
                WHERE a.menuid = 'EAPPROVAL_LEAVE_LEDGER' AND b.menuid = 'EAPPROVAL_LEAVE_SETTING') THEN
        UPDATE menucatalog01t SET sort_order = sort_order + 1
         WHERE sort_order > (SELECT sort_order FROM menucatalog01t WHERE menuid = 'EAPPROVAL_LEAVE_SETTING');
        UPDATE menucatalog01t SET sort_order = sort_order + 1 WHERE menuid = 'EAPPROVAL_LEAVE_SETTING';
    END IF;
END $$;
