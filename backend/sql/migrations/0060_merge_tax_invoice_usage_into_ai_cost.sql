-- 0060: 세금계산서 이용현황 → 사용량현황의 [세금계산서] 탭으로 합침 (2026-12-12) · 다시 실행해도 같은 결과
--  메뉴권한은 화면 하나에 하나 (0028 규칙) → 합친 화면은 사용량현황(AI_COST) 권한 하나로 연다.
--  1) 세금계산서 이용현황 권한이 켜진 계정에게 사용량현황 권한을 켠다 (이전에 보던 화면을 계속 보도록).
--  2) 세금계산서 이용현황 메뉴(TAX_INVOICE_USAGE)는 끈다 (행 · 권한 기록은 지우지 않음 — 되돌릴 때 useyn 만 'Y').
--  새 테이블 · 칼럼 없음.
-- 자료를 바꾸는 파일이라 운영 배포 때 번호 승인 필요: --allow-data-change 0060

INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
SELECT p.companyid, p.useremail, 'AI_COST', 'Y', 'merge-tax-usage-20261212'
  FROM usermenupermission01t p
 WHERE p.menuid = 'TAX_INVOICE_USAGE' AND UPPER(COALESCE(p.useyn, 'N')) = 'Y'
ON CONFLICT (companyid, useremail, menuid) DO UPDATE
   SET useyn = 'Y', updatedby = EXCLUDED.createdby, updatedat = CURRENT_TIMESTAMP
 WHERE UPPER(COALESCE(usermenupermission01t.useyn, 'N')) <> 'Y';

UPDATE menucatalog01t
   SET useyn = 'N', assignable = FALSE
 WHERE menuid = 'TAX_INVOICE_USAGE'
   AND (useyn IS DISTINCT FROM 'N' OR assignable IS DISTINCT FROM FALSE);
