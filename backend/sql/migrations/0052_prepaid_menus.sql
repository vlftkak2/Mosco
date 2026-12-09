-- 0052: 요금관리 메뉴 정리 (2026-12-08) · 다시 실행해도 같은 결과
--  요금제정보 · 사용량현황(둘 다 준비 중 화면)을 '충전금내역' 한 화면으로 합친다. 메뉴 ID 는 PLAN_USAGE 를 그대로 쓴다.
--  요금제정보만 켜져 있던 계정은 충전금내역을 켜 주고, 요금제정보는 메뉴 목록에서 뺀다 (권한 행은 지우지 않음).
INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
SELECT p.companyid, p.useremail, 'PLAN_USAGE', 'Y', 'prepaid-menus-20261208'
  FROM usermenupermission01t p
 WHERE p.menuid = 'PLAN_INFO' AND UPPER(COALESCE(p.useyn, 'N')) = 'Y'
ON CONFLICT (companyid, useremail, menuid) DO NOTHING;
UPDATE menucatalog01t SET menuname = '충전금내역' WHERE menuid = 'PLAN_USAGE' AND menuname IS DISTINCT FROM '충전금내역';
UPDATE menucatalog01t SET useyn = 'N' WHERE menuid = 'PLAN_INFO' AND useyn IS DISTINCT FROM 'N';
