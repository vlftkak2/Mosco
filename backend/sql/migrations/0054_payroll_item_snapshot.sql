-- 0054: 마감된 급여명세서의 추가 지급항목 이름 · 과세 기준 고정 (2026-12-08) · 여러 번 실행해도 같은 결과
--  extra_info: 추가 지급항목별 기준 {"x1": {"limit": null, "label": "통신비"}}
--    limit = 공제를 계산할 때 쓴 월 비과세 한도 (null 과세), label = 마감할 때의 항목 이름 (마감한 급여에만)
--  급여설정에서 이름 · 과세 구분을 바꿔도 마감된 명세서 표시가 바뀌지 않는다. 기존 급여는 지금 설정으로 채운다.
--  칼럼 규칙: 감사 칸은 맨 끝 (0053 과 같은 방식).

ALTER TABLE pay_slip01t ADD COLUMN IF NOT EXISTS extra_info jsonb NOT NULL DEFAULT '{}'::jsonb;

UPDATE pay_slip01t s
   SET extra_info = x.info
  FROM (SELECT p.companyid, p.payym, p.useremail,
               jsonb_object_agg(e.key, CASE WHEN p.closeyn = 'Y' THEN jsonb_build_object('limit', i.taxfree_limit, 'label', COALESCE(i.itemname, e.key))
                                            ELSE jsonb_build_object('limit', i.taxfree_limit) END) AS info
          FROM pay_slip01t p
         CROSS JOIN LATERAL jsonb_each(p.pay_extra) e
          JOIN pay_item01t i ON i.companyid = p.companyid AND i.itemkey = e.key
         WHERE p.extra_info = '{}'::jsonb
         GROUP BY p.companyid, p.payym, p.useremail) x
 WHERE s.companyid = x.companyid AND s.payym = x.payym AND s.useremail = x.useremail;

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
