-- 0020: 통제관리 메뉴를 다른 메뉴처럼 고객사 안에서 부여해 쓸 수 있게 · 다시 실행해도 안전
--  문제: 통제관리는 처음 만들 때 고객사 관리자에게 미리 넣어 두지 않았다 (급여 · 세금계산서는 넣어 둠).
--        메뉴별 권한은 '자기 계정은 직접 못 바꿈' 이라, 고객사 관리자가 자기에게 줄 수 없어 플랫폼 관리자만 부여할 수 있었다.
--  조치: ① 카탈로그를 고객사 부여 메뉴로 확정 (예전 설계에서 남은 값이 있어도 맞춘다)
--        ② 처음 한 번: 메뉴권한관리 권한이 있는 직원(회사 관리자)에게 통제관리 권한 (세금계산서 0017 과 같은 방식)

UPDATE menucatalog01t
   SET access_scope = 'COMPANY', assignable = TRUE, useyn = 'Y'
 WHERE menuid = 'CONTROL_MANAGEMENT'
   AND (access_scope IS DISTINCT FROM 'COMPANY' OR assignable IS DISTINCT FROM TRUE OR useyn IS DISTINCT FROM 'Y');

INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
SELECT p.companyid, p.useremail, 'CONTROL_MANAGEMENT', 'Y', 'control-menu-migration-20261201'
  FROM usermenupermission01t p
  JOIN menucatalog01t m ON m.menuid = 'CONTROL_MANAGEMENT'
 WHERE p.menuid = 'USER_MENU_PERMISSION' AND UPPER(COALESCE(p.useyn, 'N')) = 'Y'
ON CONFLICT (companyid, useremail, menuid) DO NOTHING;
