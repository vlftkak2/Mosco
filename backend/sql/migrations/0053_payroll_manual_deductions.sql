-- 0053: 급여 공제 직접 입력 표시 · 보육수당 자녀 수 (2026-12-08) · 여러 번 실행해도 같은 결과
--  ded_manual   : 직접 입력한 공제 칸 이름 목록 (예: ["ded_pension"]) — 자동 계산이 덮어쓰지 않는다. 기존 급여는 빈 목록(모두 자동)
--  childcare_cnt: 보육수당 대상 6세 이하 자녀 수 — 2026년부터 비과세 한도가 자녀 1명당 월 20만원. 기존 급여는 1명(지금까지와 같은 20만원)
--  칼럼 규칙: 감사 칸(createdat · updatedat · created_by · updated_by)은 맨 끝 → 새 칸을 넣은 뒤 값 그대로 뒤로 옮긴다 (0014 와 같은 방식).

ALTER TABLE pay_slip01t ADD COLUMN IF NOT EXISTS ded_manual    jsonb    NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE pay_slip01t ADD COLUMN IF NOT EXISTS childcare_cnt smallint NOT NULL DEFAULT 1 CHECK (childcare_cnt BETWEEN 1 AND 20);

DO $$
DECLARE
    audit_min integer;
    other_max integer;
BEGIN
    SELECT MIN(ordinal_position) FILTER (WHERE column_name IN ('createdat', 'updatedat', 'created_by', 'updated_by')),
           MAX(ordinal_position) FILTER (WHERE column_name NOT IN ('createdat', 'updatedat', 'created_by', 'updated_by'))
      INTO audit_min, other_max
      FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'pay_slip01t';
    IF audit_min < other_max THEN
        ALTER TABLE pay_slip01t RENAME COLUMN createdat TO createdat_old;
        ALTER TABLE pay_slip01t RENAME COLUMN updatedat TO updatedat_old;
        ALTER TABLE pay_slip01t RENAME COLUMN created_by TO created_by_old;
        ALTER TABLE pay_slip01t RENAME COLUMN updated_by TO updated_by_old;
        ALTER TABLE pay_slip01t ADD COLUMN createdat timestamptz DEFAULT CURRENT_TIMESTAMP, ADD COLUMN updatedat timestamptz,
                                ADD COLUMN created_by varchar(100), ADD COLUMN updated_by varchar(100);
        UPDATE pay_slip01t SET createdat = createdat_old, updatedat = updatedat_old, created_by = created_by_old, updated_by = updated_by_old;
        ALTER TABLE pay_slip01t ALTER COLUMN createdat SET NOT NULL;
        ALTER TABLE pay_slip01t DROP COLUMN createdat_old, DROP COLUMN updatedat_old, DROP COLUMN created_by_old, DROP COLUMN updated_by_old;
    END IF;
END $$;
