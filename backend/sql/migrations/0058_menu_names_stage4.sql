-- 0058: 메뉴 이름 정리 4단계 (2026-12-11) · 다시 실행해도 같은 결과
--  1) 이름만 바꾼다. 메뉴 ID · 권한 행 · 화면 주소는 그대로.
--  2) 어드민 › 모니터링 순서: 사용량현황 → 라이선스현황 → 타사재고현황 → 세금계산서 이용현황
-- 자료를 바꾸는 파일이라 운영 배포 때 번호 승인 필요: --allow-data-change 0058

UPDATE menucatalog01t m
   SET menuname = v.name
  FROM (VALUES
    ('PAYROLL_MY', '나의급여'),
    ('EAPPROVAL_LEAVE', '나의휴가'),
    ('AI_ORDER_RECOGNITION', 'AI 주문서인식'),
    ('EAPPROVAL_LEAVE_LEDGER', '휴가현황'),
    ('CUSTOMER_SUPPORT', '문의게시판'),
    ('DATA_CODE', '공통코드관리'),
    ('DATA_ITEM', '품목코드관리'),
    ('PLAN_USAGE', '충전금현황'),
    ('AI_COST', '사용량현황')
  ) AS v(menuid, name)
 WHERE m.menuid = v.menuid
   AND m.menuname IS DISTINCT FROM v.name;

UPDATE menucatalog01t m
   SET sort_order = v.ord
  FROM (VALUES ('AI_COST', 57), ('LICENSE_REVENUE', 58)) AS v(menuid, ord)
 WHERE m.menuid = v.menuid
   AND m.sort_order IS DISTINCT FROM v.ord;
