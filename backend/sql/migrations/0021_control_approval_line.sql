-- 0021: 승인 통제를 전자결재처럼 결재선 순서대로 (누구 하나가 아니라 1차 → 2차 … 모두 승인해야 반영) · 다시 실행해도 안전
--  결재선   : control_line01t (고객사 × 통제 대상 × 단계 → 결재자). 등록 · 수정 · 삭제는 같은 결재선, 여신 초과는 매출 결재선.
--  요청      : approval_request01t.steps = 요청 때 복사해 둔 결재선과 단계별 결과, current_step = 지금 결재할 단계
--             (결재선을 나중에 바꿔도 진행 중인 요청은 그대로. 요청자 본인 단계는 빠진다)
--  예전 승인자(control_approver01t)는 대상마다 1차 결재자로 옮긴다. 승인자가 여럿이면 먼저 지정된 1명만 1차로
--  (나머지는 통제관리에서 결재선에 다시 넣어야 함 → 마이그레이션 메시지로 회사를 알려 준다).
--  control_approver01t 는 지우지 않고 남겨 둔다 (확인 후 정리).

CREATE TABLE IF NOT EXISTS control_line01t (
    companyid   varchar(20)  NOT NULL,
    companyname varchar(100),
    target      varchar(30)  NOT NULL,          -- CUSTOMER · INBOUND · INBOUND_RETURN · OUTBOUND · OUTBOUND_RETURN · RECEIPT_PAYMENT
    step        smallint     NOT NULL CHECK (step BETWEEN 1 AND 10),
    approver    varchar(100) NOT NULL,          -- 결재자 이메일 (user01t.email)
    createdat   timestamptz  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updatedat   timestamptz,
    created_by  varchar(100),
    updated_by  varchar(100),
    PRIMARY KEY (companyid, target, step),
    UNIQUE (companyid, target, approver)       -- 한 결재선에 같은 사람 두 번 X
);
COMMENT ON TABLE control_line01t IS '승인 통제 결재선: 통제 대상별 1차 · 2차 … 결재자 (등록 · 수정 · 삭제 공통, 여신 초과는 매출 결재선)';
-- 승인함 · 알림: 내가 결재선에 있는 회사인지
CREATE INDEX IF NOT EXISTS control_line01t_approver_idx ON control_line01t (companyid, approver);

ALTER TABLE approval_request01t ADD COLUMN IF NOT EXISTS current_step smallint;
ALTER TABLE approval_request01t ADD COLUMN IF NOT EXISTS steps jsonb NOT NULL DEFAULT '[]'::jsonb;
COMMENT ON COLUMN approval_request01t.current_step IS '지금 결재할 단계 (대기 중일 때만, 처리되면 NULL)';
COMMENT ON COLUMN approval_request01t.steps IS '요청 때 복사한 결재선과 결과 [{step, approver, status WAIT/APPROVED/REJECTED, acted_at, acted_by, comment}]';
-- 승인함: 내가 결재선에 있는 요청 (steps @> [{"approver": ...}])
CREATE INDEX IF NOT EXISTS approval_request01t_steps_idx ON approval_request01t USING gin (steps jsonb_path_ops);

-- approval_request01t 등록 · 수정 칸을 다시 맨 오른쪽으로 (0017 과 같은 방법). 칸을 다시 만들면 그 칸을 쓰는 인덱스도 지워지므로 다시 만든다.
DO $$
DECLARE
    first_audit integer;
    last_other integer;
BEGIN
    SELECT MIN(ordinal_position) INTO first_audit FROM information_schema.columns
     WHERE table_schema = current_schema() AND table_name = 'approval_request01t'
       AND column_name IN ('createdat', 'updatedat', 'created_by', 'updated_by');
    SELECT MAX(ordinal_position) INTO last_other FROM information_schema.columns
     WHERE table_schema = current_schema() AND table_name = 'approval_request01t'
       AND column_name NOT IN ('createdat', 'updatedat', 'created_by', 'updated_by');
    IF first_audit < last_other THEN
        ALTER TABLE approval_request01t RENAME COLUMN createdat TO createdat_old;
        ALTER TABLE approval_request01t RENAME COLUMN updatedat TO updatedat_old;
        ALTER TABLE approval_request01t RENAME COLUMN created_by TO created_by_old;
        ALTER TABLE approval_request01t RENAME COLUMN updated_by TO updated_by_old;
        ALTER TABLE approval_request01t ADD COLUMN createdat timestamptz DEFAULT CURRENT_TIMESTAMP;
        ALTER TABLE approval_request01t ADD COLUMN updatedat timestamptz;
        ALTER TABLE approval_request01t ADD COLUMN created_by varchar(100);
        ALTER TABLE approval_request01t ADD COLUMN updated_by varchar(100);
        UPDATE approval_request01t SET createdat = createdat_old, updatedat = updatedat_old,
                                       created_by = created_by_old, updated_by = updated_by_old;
        ALTER TABLE approval_request01t ALTER COLUMN createdat SET NOT NULL;
        ALTER TABLE approval_request01t DROP COLUMN createdat_old;
        ALTER TABLE approval_request01t DROP COLUMN updatedat_old;
        ALTER TABLE approval_request01t DROP COLUMN created_by_old;
        ALTER TABLE approval_request01t DROP COLUMN updated_by_old;
        COMMENT ON COLUMN approval_request01t.createdat IS '요청 시각';
        COMMENT ON COLUMN approval_request01t.created_by IS '요청자';
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS approval_request01t_status_idx ON approval_request01t (companyid, status, createdat DESC);
CREATE INDEX IF NOT EXISTS approval_request01t_requester_idx ON approval_request01t (companyid, created_by, createdat DESC);
CREATE INDEX IF NOT EXISTS approval_request01t_created_idx ON approval_request01t (companyid, createdat DESC);
CREATE INDEX IF NOT EXISTS approval_request01t_recent_idx ON approval_request01t (companyid, created_by, (COALESCE(decided_at, createdat)) DESC);

-- ① 예전 승인자 → 대상마다 1차 결재자 (결재선이 아직 없는 회사만)
INSERT INTO control_line01t (companyid, companyname, target, step, approver, created_by)
SELECT a.companyid, a.companyname, t.target, 1, a.useremail, 'control-line-migration-20261201'
  FROM (SELECT DISTINCT ON (companyid) companyid, companyname, useremail
          FROM control_approver01t ORDER BY companyid, createdat, useremail) a
 CROSS JOIN (VALUES ('CUSTOMER'), ('INBOUND'), ('INBOUND_RETURN'), ('OUTBOUND'), ('OUTBOUND_RETURN'), ('RECEIPT_PAYMENT')) AS t(target)
 WHERE NOT EXISTS (SELECT 1 FROM control_line01t l WHERE l.companyid = a.companyid)
ON CONFLICT DO NOTHING;

DO $$
DECLARE r record;
BEGIN
    FOR r IN SELECT companyid, COUNT(*) AS n FROM control_approver01t GROUP BY companyid HAVING COUNT(*) > 1 LOOP
        RAISE NOTICE '회사 % : 예전 승인자 %명 중 1명만 1차 결재자로 옮겼습니다. 통제관리에서 결재선을 확인해 주세요.', r.companyid, r.n;
    END LOOP;
END $$;

-- ② 진행 중인 요청: 1단계 결재선 (그 회사 1차 결재자). 요청자 본인이면 그래도 1단계로 둔다 (예전 규칙: 본인 요청도 승인 가능)
UPDATE approval_request01t q
   SET steps = jsonb_build_array(jsonb_build_object('step', 1, 'approver', l.approver, 'status', 'WAIT',
                                                    'acted_at', NULL, 'acted_by', NULL, 'comment', NULL)),
       current_step = 1
  FROM control_line01t l
 WHERE l.companyid = q.companyid AND l.target = q.target AND l.step = 1
   AND q.status IN ('PENDING', 'PROCESSING') AND q.steps = '[]'::jsonb;

-- ③ 처리된 요청: 처리한 사람을 1단계로 기록 (상세 화면의 결재 진행 표시용)
UPDATE approval_request01t
   SET steps = jsonb_build_array(jsonb_build_object('step', 1, 'approver', decided_by, 'status', status,
                                                    'acted_at', decided_at, 'acted_by', decided_by, 'comment', reject_reason)),
       current_step = NULL
 WHERE status IN ('APPROVED', 'REJECTED') AND steps = '[]'::jsonb AND decided_by IS NOT NULL;
