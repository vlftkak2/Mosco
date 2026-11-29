-- 급여 지급항목 추가 · 삭제 (2026-11-29) · 여러 번 실행해도 같은 결과 · 0013 다음
--  메뉴 '지급항목 설정'(PAYROLL_ITEMS, 권한은 급여등록 PAYROLL 과 같음)에서 회사별 지급항목을 추가 · 삭제 · 순서 변경한다.
--  pay_item01t: 회사가 쓰는 지급항목 (기본 항목 11개 + 회사가 추가한 항목)
--   - 기본 항목(pay_base 등): pay_slip01t 의 칸. 이름 · 과세 구분은 코드에 고정, 사용 여부 · 순서 · 전월 복사만 바꾼다.
--   - 추가 항목(itemkey = x1, x2 …): 이름 · 과세/비과세(월 한도) · 전월 복사를 회사가 정한다. 금액은 pay_slip01t.pay_extra 에 둔다.
--   - 삭제: 그 항목 금액이 있는 급여가 있으면 행을 남기고 useyn = 'N' (지난 급여 · 급여대장 · 내 급여현황에는 그대로 보인다),
--           한 번도 쓰지 않은 추가 항목은 행을 지운다.
--  pay_slip01t.pay_extra: 추가 항목 금액 {"x1": 50000, ...} — 0원은 넣지 않는다. 합계에 더해 조회할 때 계산한다.
--  칼럼 규칙: 감사 칼럼(createdat · updatedat · created_by · updated_by)은 맨 끝 → 새 칸을 넣은 뒤 뒤로 옮긴다.

ALTER TABLE pay_item01t ADD COLUMN IF NOT EXISTS itemname      varchar(50);                       -- 추가 항목 이름 (기본 항목은 NULL = 코드 이름)
ALTER TABLE pay_item01t ADD COLUMN IF NOT EXISTS taxfree_limit bigint CHECK (taxfree_limit IS NULL OR taxfree_limit >= 0);  -- 추가 항목: NULL 과세 · 값 = 월 비과세 한도
ALTER TABLE pay_item01t ADD COLUMN IF NOT EXISTS fixedyn       varchar(1) CHECK (fixedyn IS NULL OR fixedyn IN ('Y', 'N'));  -- 전월 불러오기 때 복사 (NULL = 코드 기본값)
ALTER TABLE pay_item01t ADD COLUMN IF NOT EXISTS sort_order    smallint;                          -- 화면 순서 (NULL = 코드 순서)

ALTER TABLE pay_slip01t ADD COLUMN IF NOT EXISTS pay_extra jsonb NOT NULL DEFAULT '{}'::jsonb;    -- 추가 지급항목 금액

-- 감사 칸이 맨 끝이 아니면 뒤로 옮긴다 (이름 바꿈 → 새로 추가 → 값 복사 → 옛 칸 삭제)
DO $$
DECLARE
    tbl text;
    audit_min integer;
    other_max integer;
BEGIN
    FOREACH tbl IN ARRAY ARRAY['pay_item01t', 'pay_slip01t'] LOOP
        SELECT MIN(ordinal_position) INTO audit_min FROM information_schema.columns
         WHERE table_schema = current_schema() AND table_name = tbl AND column_name IN ('createdat', 'updatedat', 'created_by', 'updated_by');
        SELECT MAX(ordinal_position) INTO other_max FROM information_schema.columns
         WHERE table_schema = current_schema() AND table_name = tbl AND column_name NOT IN ('createdat', 'updatedat', 'created_by', 'updated_by');
        IF audit_min < other_max THEN
            EXECUTE format('ALTER TABLE %I RENAME COLUMN createdat TO createdat_old', tbl);
            EXECUTE format('ALTER TABLE %I RENAME COLUMN updatedat TO updatedat_old', tbl);
            EXECUTE format('ALTER TABLE %I RENAME COLUMN created_by TO created_by_old', tbl);
            EXECUTE format('ALTER TABLE %I RENAME COLUMN updated_by TO updated_by_old', tbl);
            EXECUTE format('ALTER TABLE %I ADD COLUMN createdat timestamptz DEFAULT CURRENT_TIMESTAMP', tbl);
            EXECUTE format('ALTER TABLE %I ADD COLUMN updatedat timestamptz', tbl);
            EXECUTE format('ALTER TABLE %I ADD COLUMN created_by varchar(100)', tbl);
            EXECUTE format('ALTER TABLE %I ADD COLUMN updated_by varchar(100)', tbl);
            EXECUTE format('UPDATE %I SET createdat = createdat_old, updatedat = updatedat_old, created_by = created_by_old, updated_by = updated_by_old', tbl);
            EXECUTE format('ALTER TABLE %I ALTER COLUMN createdat SET NOT NULL', tbl);
            EXECUTE format('ALTER TABLE %I DROP COLUMN createdat_old, DROP COLUMN updatedat_old, DROP COLUMN created_by_old, DROP COLUMN updated_by_old', tbl);
        END IF;
    END LOOP;
END $$;

-- 메뉴: 지급항목 설정 (급여등록 PAYROLL 권한을 그대로 쓴다 → 부여 대상 아님, 즐겨찾기 저장용)
INSERT INTO menucatalog01t (menuid, menuname, access_scope, assignable, sort_order, useyn) VALUES
    ('PAYROLL_ITEMS', '지급항목 설정', 'COMPANY', FALSE, 29, 'Y')
ON CONFLICT (menuid) DO NOTHING;
