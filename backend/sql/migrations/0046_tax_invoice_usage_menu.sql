-- 0046: 세금계산서 이용현황 메뉴 추가 (2026-12-06) · 다시 실행해도 같은 결과
--  관리 › 서비스 모니터링 › 세금계산서 이용현황 = 고객사별 월 발행 장수 · 이용료 (라이선스 현황 · AI 비용현황과 같은 모양).
--  모스코 전용(PLATFORM) 메뉴: 모스코 · 모스코 사업장 계정만 받을 수 있다. 메뉴권한은 화면 하나에 하나 (0028 규칙).
--  새 테이블 · 칼럼 없음 (taxinvoice01t · company01t 를 읽기만).
--  라이선스 현황(고객사 청구를 보는 사람)을 이미 받은 계정에게 이 메뉴도 켜 준다.

-- ① 메뉴 (순서는 AI 비용현황 다음)
INSERT INTO menucatalog01t (menuid, menuname, access_scope, assignable, sort_order, useyn)
VALUES ('TAX_INVOICE_USAGE', '세금계산서 이용현황', 'PLATFORM', TRUE, 56, 'Y')
ON CONFLICT (menuid) DO UPDATE SET menuname = EXCLUDED.menuname, access_scope = 'PLATFORM', assignable = TRUE, useyn = 'Y';

-- ② 라이선스 현황 권한 → 세금계산서 이용현황 권한 (꺼져 있던 행이 있으면 켠다)
INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
SELECT p.companyid, p.useremail, 'TAX_INVOICE_USAGE', 'Y', 'tax-invoice-usage-20261206'
  FROM usermenupermission01t p
 WHERE p.menuid = 'LICENSE_REVENUE' AND UPPER(COALESCE(p.useyn, 'N')) = 'Y'
ON CONFLICT (companyid, useremail, menuid) DO UPDATE
   SET useyn = 'Y', updatedby = EXCLUDED.createdby, updatedat = CURRENT_TIMESTAMP
 WHERE UPPER(COALESCE(usermenupermission01t.useyn, 'N')) <> 'Y';
