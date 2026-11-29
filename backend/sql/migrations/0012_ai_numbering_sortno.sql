-- AI 주문 · 가공계획 번호를 다시 쓰지 않기 + 주문 상세 행 순서 (2026-11-29) · 여러 번 실행해도 같은 결과
--
-- 1) ainumber01t: 회사별 마지막으로 쓴 번호. 주문을 지워도 번호가 되돌아가지 않는다 (예전: MAX+1 이라 마지막 번호를 지우면 같은 번호가 다시 나옴)
--    numkey 예) 'AIORDER:AI20261129' (그날 주문번호) · 'AIPLAN:PL20261129' (그날 계획번호) · 'AILINE:AI2026112900001' (그 주문의 상세 행 번호)
--    처음 쓸 때는 기존 데이터의 최댓값부터 이어서 매긴다 (services/ai/numbering.py).
-- 2) aiorder02t.sortno: 화면에 보이는 행 순서. 행 번호(lineno)는 계획 · 재고연결이 가리키는 키라 바꾸지 않고,
--    중간에 끼워 넣은 행도 저장한 순서대로 보이게 순서만 따로 둔다 (비어 있으면 lineno 순).
-- 등록 · 수정 칸(created_at, updated_at, created_by, updated_by)은 테이블 맨 오른쪽에 둔다 → 새 칸을 넣은 뒤 감사 칸을 뒤로 옮긴다.

CREATE TABLE IF NOT EXISTS ainumber01t (
    companyid  varchar(50)  NOT NULL,
    numkey     varchar(120) NOT NULL,
    lastno     integer      NOT NULL DEFAULT 0 CHECK (lastno >= 0),
    created_at timestamptz  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamptz,
    PRIMARY KEY (companyid, numkey)
);

ALTER TABLE aiorder02t ADD COLUMN IF NOT EXISTS sortno integer;

DO $$
DECLARE
    audit_min integer;
    other_max integer;
BEGIN
    SELECT MIN(ordinal_position) INTO audit_min FROM information_schema.columns
     WHERE table_schema = 'public' AND table_name = 'aiorder02t' AND column_name IN ('created_at', 'updated_at', 'created_by', 'updated_by');
    SELECT MAX(ordinal_position) INTO other_max FROM information_schema.columns
     WHERE table_schema = 'public' AND table_name = 'aiorder02t' AND column_name NOT IN ('created_at', 'updated_at', 'created_by', 'updated_by');
    IF audit_min < other_max THEN
        ALTER TABLE aiorder02t RENAME COLUMN created_at TO created_at_old;
        ALTER TABLE aiorder02t RENAME COLUMN updated_at TO updated_at_old;
        ALTER TABLE aiorder02t RENAME COLUMN created_by TO created_by_old;
        ALTER TABLE aiorder02t RENAME COLUMN updated_by TO updated_by_old;
        ALTER TABLE aiorder02t ADD COLUMN created_at timestamptz DEFAULT CURRENT_TIMESTAMP;
        ALTER TABLE aiorder02t ADD COLUMN updated_at timestamptz;
        ALTER TABLE aiorder02t ADD COLUMN created_by varchar(100);
        ALTER TABLE aiorder02t ADD COLUMN updated_by varchar(100);
        UPDATE aiorder02t SET created_at = created_at_old, updated_at = updated_at_old,
                              created_by = created_by_old, updated_by = updated_by_old;
        ALTER TABLE aiorder02t ALTER COLUMN created_at SET NOT NULL;
        ALTER TABLE aiorder02t DROP COLUMN created_at_old;
        ALTER TABLE aiorder02t DROP COLUMN updated_at_old;
        ALTER TABLE aiorder02t DROP COLUMN created_by_old;
        ALTER TABLE aiorder02t DROP COLUMN updated_by_old;
    END IF;
END $$;
