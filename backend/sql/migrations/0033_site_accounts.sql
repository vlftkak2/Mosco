-- 사업장 계정 (2026-12-05) · 여러 번 실행해도 같은 결과 · 0032 의 '계정별 사업장 체크'를 바꾼다
--  같은 법인 그룹(company01t.company_group, 0031)으로 묶인 고객사끼리 사업장 전환을 한다.
--  사업장마다 계정 · 메뉴 권한을 따로 둔다: 그 사업장 관리자가 계정관리에서 같은 그룹 다른 고객사 계정의 이메일로 '사업장 계정'을 추가한다.
--    · 로그인 계정(home_companyid IS NULL): 비밀번호 · 세션은 여기에만. 이메일은 로그인 계정끼리 시스템 전체에서 하나.
--    · 사업장 계정(home_companyid = 로그인 계정의 고객사): 비밀번호 없음(이것만으로는 로그인 못 함). 권한 · 메뉴 · 사용 여부는 그 사업장 것.
--      라이선스 · 결재자 · 인원 목록에 그 사업장 계정으로 그대로 잡힌다.
--  모스코(001)에는 사업장 계정을 두지 않는다 (플랫폼 권한 보호 — 서버가 막는다).
--  등록 · 수정 칸(createdat, updatedat, created_by, updated_by)은 테이블 맨 오른쪽에 둔다 → 새 칸을 넣은 뒤 감사 칸을 뒤로 옮긴다.

ALTER TABLE user01t ADD COLUMN IF NOT EXISTS home_companyid varchar(20);

-- 1) 0032 체크(site_companyids)를 사업장 계정으로 옮긴다 (같은 그룹 · 001 아닌 곳만, 메뉴 권한은 업무 메뉴만 복사)
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'user01t' AND column_name = 'site_companyids') THEN
        INSERT INTO user01t (companyid, email, username, password, authority, useyn, usercode, home_companyid, created_by)
        SELECT x.site, x.email, x.username, NULL,
               CASE WHEN UPPER(COALESCE(x.authority, 'USER')) = 'MASTER' THEN 'SUBMASTER' ELSE UPPER(COALESCE(x.authority, 'USER')) END,
               'Y',
               lpad((COALESCE((SELECT MAX(z.usercode::integer) FROM user01t z WHERE z.companyid = x.site AND z.usercode ~ '^[0-9]+$'), 0)
                     + ROW_NUMBER() OVER (PARTITION BY x.site ORDER BY x.email))::text, 3, '0'),
               x.companyid, 'migration-0033'
        FROM (SELECT u.companyid, u.email, u.username, u.authority, s.companyid AS site
              FROM user01t u
              JOIN company01t h ON h.companyid = u.companyid
              JOIN company01t s ON s.companyid = ANY(u.site_companyids)
              WHERE h.company_group IS NOT NULL AND s.company_group = h.company_group
                AND s.companyid <> h.companyid AND s.companyid <> '001') x
        WHERE NOT EXISTS (SELECT 1 FROM user01t e WHERE e.companyid = x.site AND LOWER(e.email) = LOWER(x.email));

        INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
        SELECT su.companyid, su.email, p.menuid, 'Y', 'migration-0033'
        FROM user01t su
        JOIN usermenupermission01t p ON p.companyid = su.home_companyid AND LOWER(p.useremail) = LOWER(su.email)
                                    AND UPPER(COALESCE(p.useyn, 'N')) = 'Y'
        JOIN menucatalog01t m ON m.menuid = p.menuid AND m.access_scope = 'COMPANY'
        WHERE su.created_by = 'migration-0033'
        ON CONFLICT (companyid, useremail, menuid) DO NOTHING;

        ALTER TABLE user01t DROP COLUMN site_companyids;
    END IF;
END $$;

-- 2) 이메일: 로그인 계정끼리만 전체 유일 (사업장 계정은 같은 이메일로 다른 고객사에 있다. 한 고객사 안에서는 PK(companyid, email))
DROP INDEX IF EXISTS ux_user01t_email_lower;
CREATE UNIQUE INDEX IF NOT EXISTS ux_user01t_login_email_lower
    ON user01t (lower(email))
    WHERE home_companyid IS NULL AND email IS NOT NULL AND btrim(email) <> '';
CREATE INDEX IF NOT EXISTS ix_user01t_home_email
    ON user01t (home_companyid, lower(email))
    WHERE home_companyid IS NOT NULL;

-- 3) 감사 칸을 맨 오른쪽으로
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
