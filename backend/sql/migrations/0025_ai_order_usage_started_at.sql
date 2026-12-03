-- 0025: AI 주문서인식 사용량에 분석 시작 시각(started_at) 추가 · 다시 실행해도 안전
--  '처리 중'이 너무 오래된 기록을 정리할 때, 접수 시각(created_at)이 아니라 실제 분석을 시작한 시각으로 판단한다.
--  (대기열에서 오래 기다리다 방금 시작한 분석이 멈춘 것으로 잘못 정리되던 문제)
ALTER TABLE aiorderusage01t ADD COLUMN IF NOT EXISTS started_at timestamp with time zone;
