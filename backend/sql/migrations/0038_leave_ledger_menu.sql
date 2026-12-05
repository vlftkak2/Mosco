-- 0038: 휴가현황 메뉴 추가 (2026-12-06) · 다시 실행해도 같은 결과
--  인사 › 인사·휴가 › 휴가현황 = 직원별 연차 부여 · 사용 · 결재중 · 잔여 · 월별 사용 (급여대장과 같은 모양).
--  메뉴권한은 화면 하나에 하나 (0028 과 같은 규칙) → 새 권한을 둔다. 새 테이블 없음 (eappr_leave01t · eappr_doc01t 를 읽기만).
--  직원별 연차를 이미 보던 휴가설정 권한자에게 휴가현황 권한도 켜 준다.

-- ① 메뉴 (순서는 휴가설정 자리 30)
INSERT INTO menucatalog01t (menuid, menuname, access_scope, assignable, sort_order, useyn)
VALUES ('EAPPROVAL_LEAVE_LEDGER', '휴가현황', 'COMPANY', TRUE, 30, 'Y')
ON CONFLICT (menuid) DO UPDATE SET menuname = EXCLUDED.menuname, assignable = TRUE, useyn = 'Y';

-- ② 휴가설정 권한 → 휴가현황 권한 (꺼져 있던 행이 있으면 켠다)
INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
SELECT p.companyid, p.useremail, 'EAPPROVAL_LEAVE_LEDGER', 'Y', 'leave-ledger-20261206'
  FROM usermenupermission01t p
 WHERE p.menuid = 'EAPPROVAL_LEAVE_SETTING' AND UPPER(COALESCE(p.useyn, 'N')) = 'Y'
ON CONFLICT (companyid, useremail, menuid) DO UPDATE
   SET useyn = 'Y', updatedby = EXCLUDED.createdby, updatedat = CURRENT_TIMESTAMP
 WHERE UPPER(COALESCE(usermenupermission01t.useyn, 'N')) <> 'Y';
