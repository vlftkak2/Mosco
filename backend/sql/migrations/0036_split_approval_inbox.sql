-- 0036: 결재함을 대기결재함 · 완료결재함 두 메뉴로 나눈다 (2026-12-06) · 다시 실행해도 같은 결과
--  메뉴권한은 화면 하나에 하나 (0028 과 같은 규칙) → 완료결재함 권한을 새로 둔다.
--  EAPPROVAL_INBOX = 대기결재함 (결재 · 반려. 결재선에 넣을 수 있는 직원도 이 권한으로 정한다 — 그대로)
--  EAPPROVAL_DONE  = 완료결재함 (내가 승인 · 반려한 건 조회)
--  데이터는 그대로. 기존 결재함 권한을 가진 사람에게는 완료결재함 권한도 켜 준다 (잃는 화면이 없게).

-- ① 이름 · 새 메뉴 (순서는 결재함 자리 38)
UPDATE menucatalog01t SET menuname = '대기결재함' WHERE menuid = 'EAPPROVAL_INBOX';

INSERT INTO menucatalog01t (menuid, menuname, access_scope, assignable, sort_order, useyn)
VALUES ('EAPPROVAL_DONE', '완료결재함', 'COMPANY', TRUE, 38, 'Y')
ON CONFLICT (menuid) DO UPDATE SET menuname = EXCLUDED.menuname, assignable = TRUE, useyn = 'Y';

-- ② 기존 결재함 권한 → 완료결재함 권한 (꺼져 있던 행이 있으면 켠다)
INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
SELECT p.companyid, p.useremail, 'EAPPROVAL_DONE', 'Y', 'split-inbox-20261206'
  FROM usermenupermission01t p
 WHERE p.menuid = 'EAPPROVAL_INBOX' AND UPPER(COALESCE(p.useyn, 'N')) = 'Y'
ON CONFLICT (companyid, useremail, menuid) DO UPDATE
   SET useyn = 'Y', updatedby = EXCLUDED.createdby, updatedat = CURRENT_TIMESTAMP
 WHERE UPPER(COALESCE(usermenupermission01t.useyn, 'N')) <> 'Y';
