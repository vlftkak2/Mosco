-- 법인 그룹 (2026-12-05) · 여러 번 실행해도 같은 결과
--  같은 회사의 사업장(= 고객사 하나씩, 과금도 따로)을 모스코가 고객사 관리에서 한 그룹으로 묶는다.
--  같은 그룹 사업장끼리만 계정이 사업장을 전환해 들어갈 수 있다 (계정별 사업장 체크: user01t.site_companyids, 0032).
--  company_group: 영문 대문자 · 숫자 · - _ (최대 20자). 비우면 그룹 없음. 모스코(001)는 그룹을 갖지 않는다.
--  등록 · 수정 칸(createdat, updatedat, created_by, updated_by)은 테이블 맨 오른쪽에 둔다 → 새 칸을 넣은 뒤 감사 칸을 뒤로 옮긴다.
ALTER TABLE company01t ADD COLUMN IF NOT EXISTS company_group varchar(20);

DO $$
DECLARE
    audit_min integer;
    other_max integer;
BEGIN
    SELECT MIN(ordinal_position) INTO audit_min FROM information_schema.columns
     WHERE table_name = 'company01t' AND column_name IN ('createdat', 'updatedat', 'created_by', 'updated_by');
    SELECT MAX(ordinal_position) INTO other_max FROM information_schema.columns
     WHERE table_name = 'company01t' AND column_name NOT IN ('createdat', 'updatedat', 'created_by', 'updated_by');
    IF audit_min < other_max THEN
        ALTER TABLE company01t RENAME COLUMN createdat TO createdat_old;
        ALTER TABLE company01t RENAME COLUMN updatedat TO updatedat_old;
        ALTER TABLE company01t RENAME COLUMN created_by TO created_by_old;
        ALTER TABLE company01t RENAME COLUMN updated_by TO updated_by_old;
        ALTER TABLE company01t ADD COLUMN createdat timestamptz DEFAULT CURRENT_TIMESTAMP;
        ALTER TABLE company01t ADD COLUMN updatedat timestamptz;
        ALTER TABLE company01t ADD COLUMN created_by varchar(100);
        ALTER TABLE company01t ADD COLUMN updated_by varchar(100);
        UPDATE company01t SET createdat = createdat_old, updatedat = updatedat_old,
                              created_by = created_by_old, updated_by = updated_by_old;
        ALTER TABLE company01t ALTER COLUMN createdat SET NOT NULL;
        ALTER TABLE company01t DROP COLUMN createdat_old;
        ALTER TABLE company01t DROP COLUMN updatedat_old;
        ALTER TABLE company01t DROP COLUMN created_by_old;
        ALTER TABLE company01t DROP COLUMN updated_by_old;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS ix_company01t_company_group ON company01t (company_group) WHERE company_group IS NOT NULL;
