-- 전자결재 양식 분류 (2026-11-29) · 여러 번 실행해도 같은 결과 · eappr_form01t 가 있어야 한다
--  새 문서 작성 화면에서 양식 카드를 분류(일반 · 재무 · 인사 · 총무)별로 묶어 보여 준다.
--  category : 분류 이름. 빈 값이면 코드의 기본 분류 (휴가신청서 → 인사, 그 밖 → 일반).
--             고를 수 있는 값은 코드(backend/services/eapproval/EApproval.py FORM_CATEGORIES)가 정한다.
--  등록 · 수정 칸(createdat, updatedat, created_by, updated_by)은 테이블 맨 오른쪽에 둔다 → 새 칸을 넣은 뒤 감사 칸을 뒤로 옮긴다.
ALTER TABLE eappr_form01t ADD COLUMN IF NOT EXISTS category varchar(20) NOT NULL DEFAULT '';

DO $$
DECLARE
    audit_min integer;
    other_max integer;
BEGIN
    SELECT MIN(ordinal_position) INTO audit_min FROM information_schema.columns
     WHERE table_name = 'eappr_form01t' AND column_name IN ('createdat', 'updatedat', 'created_by', 'updated_by');
    SELECT MAX(ordinal_position) INTO other_max FROM information_schema.columns
     WHERE table_name = 'eappr_form01t' AND column_name NOT IN ('createdat', 'updatedat', 'created_by', 'updated_by');
    IF audit_min < other_max THEN
        ALTER TABLE eappr_form01t RENAME COLUMN createdat TO createdat_old;
        ALTER TABLE eappr_form01t RENAME COLUMN updatedat TO updatedat_old;
        ALTER TABLE eappr_form01t RENAME COLUMN created_by TO created_by_old;
        ALTER TABLE eappr_form01t RENAME COLUMN updated_by TO updated_by_old;
        ALTER TABLE eappr_form01t ADD COLUMN createdat timestamptz DEFAULT CURRENT_TIMESTAMP;
        ALTER TABLE eappr_form01t ADD COLUMN updatedat timestamptz;
        ALTER TABLE eappr_form01t ADD COLUMN created_by varchar(100);
        ALTER TABLE eappr_form01t ADD COLUMN updated_by varchar(100);
        UPDATE eappr_form01t SET createdat = createdat_old, updatedat = updatedat_old,
                                 created_by = created_by_old, updated_by = updated_by_old;
        ALTER TABLE eappr_form01t ALTER COLUMN createdat SET NOT NULL;
        ALTER TABLE eappr_form01t DROP COLUMN createdat_old;
        ALTER TABLE eappr_form01t DROP COLUMN updatedat_old;
        ALTER TABLE eappr_form01t DROP COLUMN created_by_old;
        ALTER TABLE eappr_form01t DROP COLUMN updated_by_old;
    END IF;
END $$;
