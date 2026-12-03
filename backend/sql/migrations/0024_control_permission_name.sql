-- 0024: 결재·통제 설정의 탭을 [결재선 · 통제] 하나로 합침 (① 전자결재 양식 ② 승인 통제) · 다시 실행해도 안전
--  메뉴별 권한 화면의 이름을 화면의 구역 이름과 맞춘다 (권한 ID 는 그대로)
UPDATE menucatalog01t SET menuname = '결재·통제 설정(승인 통제)'
 WHERE menuid = 'CONTROL_MANAGEMENT' AND menuname IS DISTINCT FROM '결재·통제 설정(승인 통제)';
