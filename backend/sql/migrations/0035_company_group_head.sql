-- 법인 그룹 본사 (2026-12-06) · 여러 번 실행해도 같은 결과
--  고객사등록에서 법인 그룹마다 본사(루트) 고객사를 하나 정해 목록에 보여 준다 (관리 편의용 표시 · 권한 판단에는 쓰지 않음).
--  group_head_yn: Y = 그 법인 그룹의 본사. 그룹이 없으면 N. 그룹마다 본사는 하나까지.
--  처음 값: 모스코(001)에 그룹이 있으면 001 을 그 그룹 본사로 둔다 (001 은 본사로만 쓰임). 다른 그룹은 고객사등록에서 정한다.
--  등록 · 수정 칸(createdat, updatedat, created_by, updated_by)은 테이블 맨 오른쪽에 둔다 → 새 칸을 넣은 뒤 감사 칸을 뒤로 옮긴다.
ALTER TABLE company01t ADD COLUMN IF NOT EXISTS group_head_yn char(1) NOT NULL DEFAULT 'N';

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

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_company01t_group_head_yn') THEN
        ALTER TABLE company01t ADD CONSTRAINT ck_company01t_group_head_yn
            CHECK (group_head_yn IN ('Y', 'N') AND (group_head_yn = 'N' OR company_group IS NOT NULL));
    END IF;
END $$;

UPDATE company01t c
   SET group_head_yn = 'Y'
 WHERE c.companyid = '001' AND c.company_group IS NOT NULL AND c.group_head_yn <> 'Y'
   AND NOT EXISTS (SELECT 1 FROM company01t o WHERE o.company_group = c.company_group AND o.group_head_yn = 'Y');

CREATE UNIQUE INDEX IF NOT EXISTS ux_company01t_group_head ON company01t (company_group) WHERE group_head_yn = 'Y';
