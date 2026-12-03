-- 0023: 메뉴 '결재설정' → '결재·통제 설정' (전자결재 양식 · 결재선과 승인 통제 설정을 한 메뉴에서 관리) · 다시 실행해도 안전
--  권한 ID 는 그대로 (EAPPROVAL_FORM · CONTROL_MANAGEMENT), 메뉴별 권한 화면에 보이는 이름만 바꾼다.
--   EAPPROVAL_FORM     : 결재·통제 설정의 [양식 · 결재선] · [진행 문서] 탭 + 양식관리 + 인사 › 휴가설정
--   CONTROL_MANAGEMENT : 결재·통제 설정의 [통제 설정] 탭

UPDATE menucatalog01t SET menuname = '결재·통제 설정(양식·결재선) · 휴가설정'
 WHERE menuid = 'EAPPROVAL_FORM' AND menuname IS DISTINCT FROM '결재·통제 설정(양식·결재선) · 휴가설정';

UPDATE menucatalog01t SET menuname = '결재·통제 설정(통제 설정)'
 WHERE menuid = 'CONTROL_MANAGEMENT' AND menuname IS DISTINCT FROM '결재·통제 설정(통제 설정)';
