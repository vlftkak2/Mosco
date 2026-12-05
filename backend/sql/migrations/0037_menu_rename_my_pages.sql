-- 0037: 메뉴 이름 바꾸기 (2026-12-06) · 다시 실행해도 같은 결과
--  내 급여현황 → 나의 급여 · 내 휴가현황 → 나의 휴가 · 인사기록부 등록 → 인사기록부
--  권한 ID 는 그대로 (이름만 리본 메뉴와 같게).
UPDATE menucatalog01t SET menuname = '나의 급여' WHERE menuid = 'PAYROLL_MY'       AND menuname IS DISTINCT FROM '나의 급여';
UPDATE menucatalog01t SET menuname = '나의 휴가' WHERE menuid = 'EAPPROVAL_LEAVE'  AND menuname IS DISTINCT FROM '나의 휴가';
UPDATE menucatalog01t SET menuname = '인사기록부' WHERE menuid = 'USER_MANAGEMENT' AND menuname IS DISTINCT FROM '인사기록부';
