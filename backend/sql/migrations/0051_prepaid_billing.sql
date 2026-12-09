-- 0051: 요금 단가 · 충전금 장부 · 충전 요청 (2026-12-08) · 다시 실행해도 같은 결과 · 기존 자료는 바꾸지 않는다 (추가만)
--  billing_rate01t    : 요금 설정. companyid '*' = 전체 기본값, 회사 행 = 그 고객사 예외 (빈 칸은 기본값을 따름).
--                       prepaid = 충전식 적용 (기본 꺼짐 → 지금처럼 후불). 바꾼 기록은 audit_log01t.
--  prepaid_ledger01t  : 충전금 장부. 추가만 한다 (고치거나 지우지 못함 · 잘못 넣으면 반대 기록). 잔액 = qty 합계.
--                       kind TAX = 세금계산서(원, 부가세 별도) · AI = 횟수.
--  prepaid_request01t : 고객사 충전 요청. 회사 · 종류마다 대기는 하나.
CREATE TABLE IF NOT EXISTS billing_rate01t (
    companyid       varchar(50)  NOT NULL PRIMARY KEY,
    prepaid         boolean      NOT NULL DEFAULT FALSE,
    issue_fee       integer      CHECK (issue_fee BETWEEN 0 AND 100000),
    amend_fee       integer      CHECK (amend_fee BETWEEN 0 AND 100000),
    ai_free         integer      CHECK (ai_free BETWEEN 0 AND 1000000),
    overdraft       integer      CHECK (overdraft BETWEEN 0 AND 10000000),
    low_balance     integer      CHECK (low_balance BETWEEN 0 AND 10000000),
    ai_order_cost   integer      CHECK (ai_order_cost BETWEEN 0 AND 1000),
    ai_chat_cost    integer      CHECK (ai_chat_cost BETWEEN 0 AND 1000),
    charge_amounts  jsonb,
    ai_packs        jsonb,
    bank_info       varchar(200),
    createdat       timestamptz  NOT NULL DEFAULT now(),
    updatedat       timestamptz,
    created_by      varchar(150),
    updated_by      varchar(150)
);
INSERT INTO billing_rate01t (companyid, issue_fee, amend_fee, ai_free, overdraft, low_balance, ai_order_cost, ai_chat_cost,
                             charge_amounts, ai_packs, bank_info, created_by)
VALUES ('*', 150, 150, 300, 10000, 10000, 5, 1, '[50000, 100000, 300000]',
        '[{"count": 100, "price": 1000}, {"count": 300, "price": 2500}, {"count": 1000, "price": 7000}]', '', 'migration-0051')
ON CONFLICT (companyid) DO NOTHING;
DROP TRIGGER IF EXISTS trg_billing_rate01t_audit ON billing_rate01t;
CREATE TRIGGER trg_billing_rate01t_audit AFTER INSERT OR UPDATE OR DELETE ON billing_rate01t
    FOR EACH ROW EXECUTE FUNCTION mosco_audit_row();

CREATE TABLE IF NOT EXISTS prepaid_request01t (
    requestid   bigint       GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    companyid   varchar(50)  NOT NULL,
    companyname varchar(100),
    kind        varchar(5)   NOT NULL CHECK (kind IN ('TAX', 'AI')),
    qty         integer      NOT NULL CHECK (qty > 0),
    supplyamt   integer      NOT NULL CHECK (supplyamt >= 0),
    vat         integer      NOT NULL CHECK (vat >= 0),
    depositor   varchar(50)  NOT NULL,
    status      varchar(10)  NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'DONE', 'REJECTED', 'CANCELED')),
    memo        varchar(200),
    createdat   timestamptz  NOT NULL DEFAULT now(),
    updatedat   timestamptz,
    created_by  varchar(150),
    updated_by  varchar(150)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_prepaid_request01t_pending ON prepaid_request01t (companyid, kind) WHERE status = 'PENDING';
CREATE INDEX IF NOT EXISTS ix_prepaid_request01t_company ON prepaid_request01t (companyid, requestid DESC);

CREATE TABLE IF NOT EXISTS prepaid_ledger01t (
    ledgerid    bigint       GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    companyid   varchar(50)  NOT NULL,
    companyname varchar(100),
    kind        varchar(5)   NOT NULL CHECK (kind IN ('TAX', 'AI')),
    entrytype   varchar(10)  NOT NULL CHECK (entrytype IN ('CHARGE', 'GIFT', 'CANCEL', 'PAYBACK', 'USE', 'RETURN')),
    qty         integer      NOT NULL,                 -- 잔액 증감 (TAX 원 · AI 충전 횟수)
    freeqty     integer      NOT NULL DEFAULT 0 CHECK (freeqty >= 0),   -- AI: 월 기본 제공에서 쓴 횟수
    balance     bigint       NOT NULL,                 -- 이 기록 뒤 잔액
    supplyamt   integer      NOT NULL DEFAULT 0,       -- 입금(+) · 환불(-) 공급가
    vat         integer      NOT NULL DEFAULT 0,
    ledgerdate  date         NOT NULL,                 -- 한국 날짜 (충전은 입금일)
    refkey      varchar(100),                          -- 계산서 clientref · AI request_id (번호가 다시 쓰여도 안 섞임)
    refno       varchar(50),                           -- 화면에 보일 번호 · 기능
    requestid   bigint,
    cancelof    bigint,                                -- CANCEL: 취소한 충전 기록
    depositor   varchar(50),
    memo        varchar(200),
    createdat   timestamptz  NOT NULL DEFAULT clock_timestamp(),
    created_by  varchar(150),
    CHECK (CASE entrytype WHEN 'CHARGE' THEN qty > 0 WHEN 'GIFT' THEN qty > 0 WHEN 'RETURN' THEN qty > 0
                          WHEN 'USE' THEN qty <= 0 ELSE qty < 0 END)
);
CREATE INDEX IF NOT EXISTS ix_prepaid_ledger01t_company ON prepaid_ledger01t (companyid, kind, ledgerid DESC);
CREATE INDEX IF NOT EXISTS ix_prepaid_ledger01t_ref ON prepaid_ledger01t (companyid, refkey) WHERE refkey IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_prepaid_ledger01t_request ON prepaid_ledger01t (requestid) WHERE requestid IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_prepaid_ledger01t_cancel ON prepaid_ledger01t (cancelof) WHERE cancelof IS NOT NULL;

-- 장부는 어떤 경로로도 고치거나 지우지 못한다. 운영 전 시험 자료 정리처럼 꼭 필요할 때만 그 트랜잭션에서:
--   SELECT set_config('mosco.skip_close_check', 'on', true);
CREATE OR REPLACE FUNCTION mosco_prepaid_ledger_locked() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF current_setting('mosco.skip_close_check', true) = 'on' THEN
        RETURN CASE TG_OP WHEN 'DELETE' THEN OLD ELSE NEW END;
    END IF;
    RAISE EXCEPTION '충전금 장부는 수정하거나 삭제할 수 없습니다.';
END
$$;
DROP TRIGGER IF EXISTS trg_prepaid_ledger01t_locked ON prepaid_ledger01t;
CREATE TRIGGER trg_prepaid_ledger01t_locked BEFORE UPDATE OR DELETE ON prepaid_ledger01t
    FOR EACH ROW EXECUTE FUNCTION mosco_prepaid_ledger_locked();
