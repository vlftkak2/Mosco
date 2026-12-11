-- 0056: 충전금 장부 조회 속도 (2026-12-09) · 인덱스만 추가 (자료 변경 없음)
--  잔액 = 회사의 마지막 줄 (companyid, ledgerid DESC) — 계산서 발행 · AI 사용 · 충전금관리 목록마다 한 줄만 읽는다
--  이번 달 사용 · 월별 요약 (companyid, ledgerdate) / 충전 · 사용 내역 기간 조회 (companyid, createdat) / 이번 달 입금 합계 (ledgerdate)
CREATE INDEX IF NOT EXISTS ix_prepaid_ledger01t_last ON prepaid_ledger01t (companyid, ledgerid DESC);
CREATE INDEX IF NOT EXISTS ix_prepaid_ledger01t_day ON prepaid_ledger01t (companyid, ledgerdate);
CREATE INDEX IF NOT EXISTS ix_prepaid_ledger01t_created ON prepaid_ledger01t (companyid, createdat);
CREATE INDEX IF NOT EXISTS ix_prepaid_ledger01t_ledgerdate ON prepaid_ledger01t (ledgerdate);
