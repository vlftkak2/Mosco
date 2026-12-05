-- 사업장 전환 (2026-12-05) · 여러 번 실행해도 같은 결과 · 0030 을 되돌린다
--  계정은 이메일 하나에 하나 (시스템 전체에서 유일 — 0030 이전처럼).
--  사업장 = 고객사(법인) 하나. 모스코가 고객사 관리에서 같은 회사의 사업장들을 법인 그룹(company01t.company_group, 0031)으로 묶고,
--  그 회사 관리자가 계정관리에서 계정마다 들어갈 사업장을 체크한다 → user01t.site_companyids.
--  로그인 · 화면 위 사업장 전환으로 그 사업장 자료를 쓴다 (자료는 사업장마다 따로). 메뉴 권한은 계정이 있는 고객사(본사)에서 준 것을 모든 사업장에 같게 쓴다.
--  site_companyids: 본사 말고 더 들어갈 수 있는 사업장의 고객사 코드. 같은 그룹 · 이용 중인 사업장만 실제로 열린다 (security.py 가 매번 확인).
--  등록 · 수정 칸(createdat, updatedat, created_by, updated_by)은 테이블 맨 오른쪽에 둔다 → 새 칸을 넣은 뒤 감사 칸을 뒤로 옮긴다.

-- 1) 이메일 전체 유일로 되돌리기: 같은 이메일 계정이 여러 회사에 있으면 멈춘다 (먼저 정리해야 한다)
DO $$
DECLARE dup text;
BEGIN
    SELECT string_agg(e, ', ') INTO dup FROM (
        SELECT LOWER(email) AS e FROM user01t WHERE email IS NOT NULL AND btrim(email) <> ''
        GROUP BY LOWER(email) HAVING COUNT(*) > 1) d;
    IF dup IS NOT NULL THEN
        RAISE EXCEPTION '같은 이메일 계정이 여러 회사에 있어 되돌릴 수 없습니다: % (한 곳만 남긴 뒤 다시 실행)', dup;
    END IF;
END $$;
DROP INDEX IF EXISTS ux_user01t_company_email_lower;
CREATE UNIQUE INDEX IF NOT EXISTS ux_user01t_email_lower
    ON user01t (lower(email))
    WHERE email IS NOT NULL AND btrim(email) <> '';
DROP INDEX IF EXISTS ix_user01t_email_lower;   -- 위 유일 인덱스가 같은 일을 한다

-- 2) 계정별 들어갈 사업장
ALTER TABLE user01t ADD COLUMN IF NOT EXISTS site_companyids varchar(20)[] NOT NULL DEFAULT '{}';

DO $$
DECLARE
    audit_min integer;
    other_max integer;
BEGIN
    SELECT MIN(ordinal_position) INTO audit_min FROM information_schema.columns
     WHERE table_name = 'user01t' AND column_name IN ('createdat', 'updatedat', 'created_by', 'updated_by');
    SELECT MAX(ordinal_position) INTO other_max FROM information_schema.columns
     WHERE table_name = 'user01t' AND column_name NOT IN ('createdat', 'updatedat', 'created_by', 'updated_by');
    IF audit_min < other_max THEN
        ALTER TABLE user01t RENAME COLUMN createdat TO createdat_old;
        ALTER TABLE user01t RENAME COLUMN updatedat TO updatedat_old;
        ALTER TABLE user01t RENAME COLUMN created_by TO created_by_old;
        ALTER TABLE user01t RENAME COLUMN updated_by TO updated_by_old;
        ALTER TABLE user01t ADD COLUMN createdat timestamp DEFAULT CURRENT_TIMESTAMP;
        ALTER TABLE user01t ADD COLUMN updatedat timestamp;
        ALTER TABLE user01t ADD COLUMN created_by varchar(100);
        ALTER TABLE user01t ADD COLUMN updated_by varchar(100);
        UPDATE user01t SET createdat = createdat_old, updatedat = updatedat_old,
                           created_by = created_by_old, updated_by = updated_by_old;
        ALTER TABLE user01t DROP COLUMN createdat_old;
        ALTER TABLE user01t DROP COLUMN updatedat_old;
        ALTER TABLE user01t DROP COLUMN created_by_old;
        ALTER TABLE user01t DROP COLUMN updated_by_old;
    END IF;
END $$;
