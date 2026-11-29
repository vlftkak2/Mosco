-- 0017: 전자세금계산서 (볼타 API 대리 정발행) (2026-11-29) · 여러 번 실행해도 같은 결과
--
-- 테이블은 taxinvoice01t 하나: 한 행 = 볼타로 보낸 세금계산서 1장 (정발행 · 취소발행(계약의 해제) 모두)
--   - 품목은 보낸 그대로 items(jsonb)에 남긴다 (품목 테이블 없음). 원 매출전표 번호는 receiptnos 배열.
--   - 한 매출전표는 살아 있는 정발행(전송중 · 접수 · 발행완료, 취소 안 됨) 한 장에만 들어간다 → 앱이 전표 잠금 안에서 검사.
--   - 상태: SENDING(볼타로 보내는 중 · 응답 못 받음) → REQUESTED(볼타 접수) → ISSUED(국세청 전송 완료) / FAILED(실패)
--   - 이용료(fee)는 보낼 때의 단가를 행에 저장한다. 발행완료(ISSUED)된 장만 청구 대상 (단가는 서버 코드 services/taxinvoice).
--   - 번호(invoiceno)는 다시 쓰지 않는다: 실패한 장을 다시 보내면 새 번호로 만든다 (볼타 요청자 관리번호도 재사용 불가).
-- 발급자(공급자 = 고객사) 정보는 company01t 에 둔다: 볼타 발급자 ID · 환경(test/live) · 인증서 만료일시 · 담당자 이메일
-- 칼럼 규칙: companyid · companyname 맨 앞, 감사 칼럼(createdat · updatedat · created_by · updated_by) 맨 끝

CREATE TABLE IF NOT EXISTS taxinvoice01t (
    companyid      varchar(50)   NOT NULL,
    companyname    varchar(100)  NOT NULL,
    invoiceno      varchar(30)   NOT NULL,                                   -- TX + 오늘(KST) yyyymmdd + 5자리
    kind           varchar(10)   NOT NULL DEFAULT 'ISSUE' CHECK (kind IN ('ISSUE', 'CANCEL')),   -- 정발행 · 취소발행(계약의 해제)
    orginvoiceno   varchar(30),                                              -- 취소발행이면 원 세금계산서 번호
    cancelno       varchar(30),                                              -- 정발행: 이 장을 취소한 취소발행 번호 (취소 실패면 다시 비운다)
    writedate      date          NOT NULL,                                   -- 작성일자
    purpose        varchar(10)   NOT NULL CHECK (purpose IN ('RECEIPT', 'CLAIM')),          -- 영수 · 청구
    taxtype        varchar(10)   NOT NULL CHECK (taxtype IN ('TAXABLE', 'ZERO_RATE')),      -- 과세 · 영세율
    customcode     varchar(50)   NOT NULL,
    customname     varchar(100)  NOT NULL,
    supplied_bizno varchar(13)   NOT NULL,                                   -- 공급받는자 사업자번호(10) · 주민번호(13)
    supplied_ceo   varchar(50)   NOT NULL DEFAULT '',
    supplied_email varchar(255)  NOT NULL,
    supplied_email2 varchar(255) NOT NULL DEFAULT '',
    supplyamt      bigint        NOT NULL,                                   -- 공급가액 합계 (취소발행은 음수)
    vat            bigint        NOT NULL,                                   -- 세액 합계
    totalamt       bigint        NOT NULL,
    receiptnos     varchar(100)[] NOT NULL DEFAULT '{}',                     -- 원 매출전표 번호
    items          jsonb         NOT NULL DEFAULT '[]'::jsonb,               -- 볼타로 보낸 품목 (최대 16줄)
    description    varchar(150)  NOT NULL DEFAULT '',                        -- 비고
    status         varchar(10)   NOT NULL DEFAULT 'SENDING' CHECK (status IN ('SENDING', 'REQUESTED', 'ISSUED', 'FAILED')),
    env            varchar(4)    NOT NULL CHECK (env IN ('test', 'live')),   -- 보낸 볼타 키 환경
    clientref      varchar(120)  NOT NULL,                                   -- 볼타 요청자 관리번호 (companyid-invoiceno)
    issuancekey    varchar(100),                                             -- 볼타 발행 요청 식별번호
    ntsno          varchar(50),                                              -- 국세청 승인번호
    invoiceurl     varchar(500),                                             -- 볼타 세금계산서 보기 주소
    errorcode      varchar(100),
    errormessage   varchar(500),
    issuedat       timestamptz,                                              -- 발행완료 일시
    fee            integer       NOT NULL DEFAULT 0 CHECK (fee >= 0),        -- 고객사 이용료 (원, 부가세 별도)
    cost           integer       NOT NULL DEFAULT 0 CHECK (cost >= 0),       -- 볼타 원가 (원, 부가세 별도)
    createdat      timestamptz   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updatedat      timestamptz,
    created_by     varchar(100),
    updated_by     varchar(100),
    CONSTRAINT taxinvoice01t_pkey PRIMARY KEY (companyid, invoiceno),
    CONSTRAINT taxinvoice01t_amount_check CHECK (totalamt = supplyamt + vat),
    CONSTRAINT taxinvoice01t_cancel_check CHECK ((kind = 'CANCEL') = (orginvoiceno IS NOT NULL))
);
-- 목록: 회사 + 작성일자 순
CREATE INDEX IF NOT EXISTS ix_taxinvoice01t_company_date ON taxinvoice01t (companyid, writedate DESC, invoiceno DESC);
-- 매출전표가 세금계산서에 들어갔는지 (receiptnos @> ARRAY[번호])
CREATE INDEX IF NOT EXISTS ix_taxinvoice01t_receiptnos ON taxinvoice01t USING gin (receiptnos);
-- 볼타 웹훅: 발행 요청 식별번호로 찾는다 · 요청자 관리번호는 다시 쓰지 않는다
CREATE UNIQUE INDEX IF NOT EXISTS ux_taxinvoice01t_issuancekey ON taxinvoice01t (issuancekey) WHERE issuancekey IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_taxinvoice01t_clientref ON taxinvoice01t (clientref);
-- 이용료 집계: 발행완료 일시 기준 월별
CREATE INDEX IF NOT EXISTS ix_taxinvoice01t_issued ON taxinvoice01t (issuedat) WHERE status = 'ISSUED';

-- 고객사 = 볼타 발급자
ALTER TABLE company01t ADD COLUMN IF NOT EXISTS tax_issuerid varchar(100);       -- 볼타 발급자 ID (issuerId 전체 문자열)
ALTER TABLE company01t ADD COLUMN IF NOT EXISTS tax_issuerenv varchar(4);        -- 발급자를 등록한 키 환경 (test · live)
ALTER TABLE company01t ADD COLUMN IF NOT EXISTS tax_certexpires timestamptz;     -- 공동인증서 만료일시 (볼타 발급자 조회 값)
ALTER TABLE company01t ADD COLUMN IF NOT EXISTS tax_manageremail varchar(255);   -- 세금계산서 공급자 담당자 이메일

-- company01t 등록 · 수정 칸을 다시 맨 오른쪽으로 (company_license_migration.sql 과 같은 방법)
DO $$
DECLARE
    first_audit integer;
    last_other integer;
BEGIN
    SELECT MIN(ordinal_position) INTO first_audit FROM information_schema.columns
     WHERE table_schema = current_schema() AND table_name = 'company01t'
       AND column_name IN ('createdat', 'updatedat', 'created_by', 'updated_by');
    SELECT MAX(ordinal_position) INTO last_other FROM information_schema.columns
     WHERE table_schema = current_schema() AND table_name = 'company01t'
       AND column_name NOT IN ('createdat', 'updatedat', 'created_by', 'updated_by');
    IF first_audit < last_other THEN
        ALTER TABLE company01t RENAME COLUMN createdat TO createdat_old;
        ALTER TABLE company01t RENAME COLUMN updatedat TO updatedat_old;
        ALTER TABLE company01t RENAME COLUMN created_by TO created_by_old;
        ALTER TABLE company01t RENAME COLUMN updated_by TO updated_by_old;
        ALTER TABLE company01t ADD COLUMN createdat timestamptz DEFAULT CURRENT_TIMESTAMP;
        ALTER TABLE company01t ADD COLUMN updatedat timestamptz;
        ALTER TABLE company01t ADD COLUMN created_by varchar(100);
        ALTER TABLE company01t ADD COLUMN updated_by varchar(100);
        UPDATE company01t SET createdat = createdat_old, updatedat = updatedat_old,
                              created_by = created_by_old, updated_by = updated_by_old;
        ALTER TABLE company01t ALTER COLUMN createdat SET NOT NULL;
        ALTER TABLE company01t DROP COLUMN createdat_old;
        ALTER TABLE company01t DROP COLUMN updatedat_old;
        ALTER TABLE company01t DROP COLUMN created_by_old;
        ALTER TABLE company01t DROP COLUMN updated_by_old;
    END IF;
END $$;

-- 메뉴: 세금계산서 발행 (자금 › 계산서 관리) — 채권채무 분석 바로 다음 순서
INSERT INTO menucatalog01t (menuid, menuname, access_scope, assignable, sort_order, useyn)
VALUES ('TAX_INVOICE', '세금계산서 발행', 'COMPANY', TRUE, 0, 'Y')
ON CONFLICT (menuid) DO NOTHING;
DO $$
DECLARE
    prev_sort integer;
BEGIN
    SELECT sort_order INTO prev_sort FROM menucatalog01t WHERE menuid = 'CUSTOMER_BALANCE_DASHBOARD';
    IF prev_sort IS NOT NULL AND (SELECT sort_order FROM menucatalog01t WHERE menuid = 'TAX_INVOICE') IS DISTINCT FROM prev_sort + 1 THEN
        UPDATE menucatalog01t SET sort_order = sort_order + 1 WHERE sort_order > prev_sort AND menuid <> 'TAX_INVOICE';
        UPDATE menucatalog01t SET sort_order = prev_sort + 1 WHERE menuid = 'TAX_INVOICE';
    END IF;
END $$;

-- 처음 한 번: 메뉴권한관리 권한이 있는 직원(회사 관리자)에게 세금계산서 발행 권한
INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
SELECT p.companyid, p.useremail, 'TAX_INVOICE', 'Y', 'taxinvoice-migration-20261129'
  FROM usermenupermission01t p
 WHERE p.menuid = 'USER_MENU_PERMISSION' AND UPPER(COALESCE(p.useyn, 'N')) = 'Y'
ON CONFLICT (companyid, useremail, menuid) DO NOTHING;
