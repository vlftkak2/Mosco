-- 거래처 사용여부(customer01t.useyn) 값 정리 (2026-11-29) · 여러 번 실행해도 같은 결과
--
-- 화면 · API 는 UPPER(BTRIM(COALESCE(useyn, 'N'))) = 'Y' 를 사용중으로 본다.
-- 예전 자료의 NULL · 공백 · 소문자 · '미사용' / '사용중지' 같은 값을 'Y' / 'N' 두 값으로 맞추고,
-- 앞으로는 NULL 이나 다른 값이 들어가지 않게 기본값 'Y' + NOT NULL + CHECK 를 둔다.
--   - NULL · 빈 값 · 그 밖의 값 → 'Y' (컬럼 기본값과 같이 사용중)
--   - 'N' · '미사용' · '사용중지' → 'N'

UPDATE customer01t
   SET useyn = CASE WHEN UPPER(BTRIM(COALESCE(useyn, 'Y'))) IN ('N', '미사용', '사용중지') THEN 'N' ELSE 'Y' END
 WHERE useyn IS DISTINCT FROM
       (CASE WHEN UPPER(BTRIM(COALESCE(useyn, 'Y'))) IN ('N', '미사용', '사용중지') THEN 'N' ELSE 'Y' END);

ALTER TABLE customer01t ALTER COLUMN useyn SET DEFAULT 'Y';
ALTER TABLE customer01t ALTER COLUMN useyn SET NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
         WHERE conrelid = 'customer01t'::regclass AND conname = 'customer01t_useyn_check'
    ) THEN
        ALTER TABLE customer01t ADD CONSTRAINT customer01t_useyn_check CHECK (useyn IN ('Y', 'N'));
    END IF;
END $$;
