-- 12/11 결정: 모든 고객사는 충전식 (후불 없음), AI 월 호출 한도 없앰 (고객사는 충전금으로 관리).
--  billing_rate01t.prepaid : 충전식 켬/끔 칸. 이제 '고객사인지'로 정해지므로 칸을 지운다
--                            (모스코 · 모스코 사업장은 충전금을 쓰지 않음 — Prepaid.rates()).
--  company_ai_quota01t     : 고객사관리의 'AI 월 호출 한도'. 화면 · 검사 모두 없앴으므로 표를 지운다.
-- 자료를 지우는 파일이라 운영 배포 때 번호 승인 필요: --allow-data-change 0057
ALTER TABLE billing_rate01t DROP COLUMN IF EXISTS prepaid;
DROP TABLE IF EXISTS company_ai_quota01t;
