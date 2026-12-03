-- 0022: 통제 설정을 결재 › 결재설정 › [통제 설정] 탭으로 옮김 · 예전 승인자 테이블 정리 · 다시 실행해도 안전
--  ① 통제 승인자는 0021 에서 결재선(control_line01t)으로 옮겼고 코드에서 더 쓰지 않는다 → control_approver01t 삭제
--  ② 메뉴 권한 이름: '통제관리' 권한(CONTROL_MANAGEMENT)은 그대로, 메뉴별 권한 화면에서 어디서 쓰는지 보이게 이름만 바꾼다

DROP TABLE IF EXISTS control_approver01t;

UPDATE menucatalog01t SET menuname = '통제 설정 (결재설정)'
 WHERE menuid = 'CONTROL_MANAGEMENT' AND menuname IS DISTINCT FROM '통제 설정 (결재설정)';
