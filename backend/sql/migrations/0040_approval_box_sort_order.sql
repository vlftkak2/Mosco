-- 0040: 결재 메뉴 순서 바로잡기 (2026-12-06) · 다시 실행해도 같은 결과
--  0036 에서 대기결재함 · 완료결재함 · 양식관리가 같은 순서값(38)이라 메뉴권한관리에 이름순(대기결재함 → 양식관리 → 완료결재함)으로 보였다.
--  리본 메뉴와 같게: 보낸문서함(37) → 대기결재함(38) → 완료결재함(39) → 양식관리(40) → 결재설정(전자결재) …
--  뒤쪽 메뉴는 순서값을 2씩 민다 (완료결재함이 아직 38 일 때 한 번만).
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM menucatalog01t WHERE menuid = 'EAPPROVAL_DONE' AND sort_order = 38) THEN
        UPDATE menucatalog01t SET sort_order = sort_order + 2 WHERE sort_order >= 39;
        UPDATE menucatalog01t SET sort_order = 39 WHERE menuid = 'EAPPROVAL_DONE';
        UPDATE menucatalog01t SET sort_order = 40 WHERE menuid = 'EAPPROVAL_FORM_MANAGE';
    END IF;
END $$;
