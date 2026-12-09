-- 0050: 승인 통제 설정 · 결재선 변경 기록 (2026-12-08) · 다시 실행해도 같은 결과
--  통제를 껐다 다시 켜거나 결재자를 뺀 일이 남지 않던 것 → 기존 변경 기록(audit_log01t)에 누가 · 언제 · 전/후 값을 남긴다.
--  화면: 결재설정 › 승인 통제 › [변경 이력]. 기존 자료는 바꾸지 않는다 (적용한 뒤의 변경부터 남음).
DROP TRIGGER IF EXISTS trg_control_policy01t_audit ON control_policy01t;
CREATE TRIGGER trg_control_policy01t_audit AFTER INSERT OR UPDATE OR DELETE ON control_policy01t
    FOR EACH ROW EXECUTE FUNCTION mosco_audit_row();
DROP TRIGGER IF EXISTS trg_control_line01t_audit ON control_line01t;
CREATE TRIGGER trg_control_line01t_audit AFTER INSERT OR UPDATE OR DELETE ON control_line01t
    FOR EACH ROW EXECUTE FUNCTION mosco_audit_row();
