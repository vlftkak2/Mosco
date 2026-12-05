-- 0028: 메뉴별 권한을 화면(메뉴) 하나에 하나씩으로 나눈다 · 한 번만 실행 (적용 기록으로 관리)
--  예전: 권한 하나가 여러 화면을 열었다 (급여 = 급여등록 · 급여대장 · 급여설정, 전자결재 = 결재 문서 4개 · 내 휴가현황,
--        결재양식 = 결재·통제 설정 · 양식관리 · 휴가설정). 화면용 ID 는 '내메뉴 저장용'(assignable = FALSE)으로만 있었다.
--  지금: 화면마다 따로 부여한다. 결재·통제 설정은 한 화면에 구역이 둘이라 권한도 둘 (전자결재 · 승인 통제).
--  기존 사용자는 잃는 화면이 없게, 예전 묶음 권한을 가진 사람에게 나뉜 화면 권한을 모두 켜 준다.

-- ① 양식관리 화면 ID (예전에는 결재양식 권한을 그대로 써서 카탈로그에 없었다)
INSERT INTO menucatalog01t (menuid, menuname, access_scope, assignable, sort_order, useyn)
VALUES ('EAPPROVAL_FORM_MANAGE', '양식관리', 'COMPANY', TRUE, 38, 'Y')
ON CONFLICT (menuid) DO NOTHING;

-- ② 나뉜 화면을 부여 대상으로 · 이름 · 순서는 리본 메뉴와 같게
UPDATE menucatalog01t m
   SET assignable = TRUE, menuname = v.menuname, sort_order = v.sort_order
  FROM (VALUES
        ('EAPPROVAL_LEAVE',         '내 휴가현황',              29),
        ('EAPPROVAL_LEAVE_SETTING', '휴가설정',                 30),
        ('PAYROLL',                 '급여등록',                 31),
        ('PAYROLL_LEDGER',          '급여대장',                 32),
        ('PAYROLL_ITEMS',           '급여설정',                 34),
        ('EAPPROVAL',               '새 문서 작성',             35),
        ('EAPPROVAL_DRAFTS',        '임시저장함',               36),
        ('EAPPROVAL_MINE',          '내 결재현황',              37),
        ('EAPPROVAL_INBOX',         '결재함',                   38),
        ('EAPPROVAL_FORM_MANAGE',   '양식관리',                 38),
        ('EAPPROVAL_FORM',          '결재·통제 설정(전자결재)', 39)
       ) AS v(menuid, menuname, sort_order)
 WHERE m.menuid = v.menuid;

-- ③ 예전 묶음 권한을 가진 사람 → 나뉜 화면 권한 (꺼져 있던 행이 있으면 켠다)
INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
SELECT p.companyid, p.useremail, s.child, 'Y', 'split-permissions-20261205'
  FROM usermenupermission01t p
  JOIN (VALUES
        ('PAYROLL',        'PAYROLL_LEDGER'),
        ('PAYROLL',        'PAYROLL_ITEMS'),
        ('EAPPROVAL',      'EAPPROVAL_DRAFTS'),
        ('EAPPROVAL',      'EAPPROVAL_MINE'),
        ('EAPPROVAL',      'EAPPROVAL_INBOX'),
        ('EAPPROVAL',      'EAPPROVAL_LEAVE'),
        ('EAPPROVAL_FORM', 'EAPPROVAL_FORM_MANAGE'),
        ('EAPPROVAL_FORM', 'EAPPROVAL_LEAVE_SETTING')
       ) AS s(parent, child) ON s.parent = p.menuid
 WHERE UPPER(COALESCE(p.useyn, 'N')) = 'Y'
ON CONFLICT (companyid, useremail, menuid) DO UPDATE
   SET useyn = 'Y', updatedby = EXCLUDED.createdby, updatedat = CURRENT_TIMESTAMP
 WHERE UPPER(COALESCE(usermenupermission01t.useyn, 'N')) <> 'Y';
