-- 사업장 계정 권한 등급 맞추기 (2026-12-05) · 여러 번 실행해도 같은 결과
--  사업장 계정(user01t.home_companyid 있음)의 권한 등급은 로그인 계정 것을 그대로 따른다 (같은 사람은 모든 사업장에서 같은 등급).
--  서버는 요청마다 로그인 계정 등급으로 판단하지만, 계정관리 목록 · 관리자 수 계산이 맞도록 저장된 값도 맞춘다.
--  (0033 직후 사업장에서 따로 고른 등급으로 만든 사업장 계정이 있을 수 있음)
UPDATE user01t s
   SET authority = h.authority,
       updatedat = CURRENT_TIMESTAMP,
       updated_by = 'migration-0034'
  FROM user01t h
 WHERE s.home_companyid IS NOT NULL
   AND h.companyid = s.home_companyid
   AND h.home_companyid IS NULL
   AND LOWER(h.email) = LOWER(s.email)
   AND UPPER(COALESCE(s.authority, 'USER')) IS DISTINCT FROM UPPER(COALESCE(h.authority, 'USER'));
