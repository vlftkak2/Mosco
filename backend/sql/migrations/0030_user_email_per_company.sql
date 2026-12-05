-- 계정 이메일을 법인(회사)별로 유일하게 (2026-12-05) · 여러 번 실행해도 같은 결과
--  같은 사람이 같은 이메일로 여러 법인(예: 모스코 · 모두코)에 각각 계정을 가질 수 있게 한다.
--  계정 · 비밀번호 · 권한 · 업무 자료는 지금처럼 법인마다 따로이고, 로그인할 때 법인을 고른다
--  (이메일 + 비밀번호가 맞는 법인이 여러 개면 화면에서 고르고, 하나면 바로 들어간다 — services/auth/login.py).
--  전에는 이메일이 시스템 전체에서 하나뿐이어야 했다 (ux_user01t_email_lower).
DROP INDEX IF EXISTS ux_user01t_email_lower;
CREATE UNIQUE INDEX IF NOT EXISTS ux_user01t_company_email_lower
    ON user01t (companyid, lower(email))
    WHERE email IS NOT NULL AND btrim(email) <> '';
-- 로그인: 이메일로 모든 법인 계정을 찾는다 (법인 조건 없이)
CREATE INDEX IF NOT EXISTS ix_user01t_email_lower ON user01t (lower(email));
