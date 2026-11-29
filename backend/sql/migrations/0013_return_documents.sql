-- 0013: 매입반품 · 매출반품 전표 (2026-11-29)
--
-- 반품은 매입 · 매출과 같은 칸 이름의 별도 전표 테이블에 둔다 (기존 매입 · 매출 테이블은 바꾸지 않는다).
--   inboundreturn01t / 02t   매입반품 머리 / 줄  (번호 RI + 오늘(KST) + 5자리)
--   outboundreturn01t / 02t  매출반품 머리 / 줄  (번호 RO + 오늘(KST) + 5자리)
-- 줄마다 원전표 번호 · 순번(orgreceiptno, orglineno)과 재고 로트(stocksource*)를 저장하고 외래키로 묶는다:
--   반품이 붙은 원 매입 · 매출 줄과 로트는 지울 수 없다 (ON DELETE RESTRICT, 앱 검사를 놓쳐도 DB가 거부).
-- 수불장(iniop01t) 상세구분 추가: PUR_RET (OUT, 매입반품 = 로트에서 차감) · SAL_RET (IN, 매출반품 = 원래 로트로 복원)
-- 등록 · 수정 칸(created_at, updated_at, created_by, updated_by)은 테이블 맨 오른쪽.

-- ── 매입반품 ─────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS inboundreturn01t (
    companyid    varchar(50)  NOT NULL,
    companyname  varchar(50)  NOT NULL,
    receiptno    varchar(100) NOT NULL,
    receptdate   date         NOT NULL,
    customcode   varchar(50)  NOT NULL,
    customname   varchar(100),
    orgreceiptno varchar(100) NOT NULL,
    manager      varchar(100),
    description  varchar(500),
    subulyn      varchar(10)  DEFAULT 'N',
    created_at   timestamptz  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   timestamptz,
    created_by   varchar(100),
    updated_by   varchar(100),
    CONSTRAINT inboundreturn01t_pkey PRIMARY KEY (companyid, receiptno),
    CONSTRAINT inboundreturn01t_org_fkey FOREIGN KEY (companyid, orgreceiptno)
        REFERENCES inbound01t (companyid, receiptno) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS inboundreturn02t (
    companyid         varchar(50)   NOT NULL,
    companyname       varchar(50)   NOT NULL,
    receiptno         varchar(100)  NOT NULL,
    lineno            integer       NOT NULL,
    orgreceiptno      varchar(100)  NOT NULL,
    orglineno         integer       NOT NULL,
    stocksourcetype   varchar(20)   NOT NULL,
    stocksourceno     varchar(100)  NOT NULL,
    stocksourceline   integer       NOT NULL,
    itemcode          varchar(100)  NOT NULL,
    itemname          varchar(150)  NOT NULL,
    productname       varchar(100),
    surfacecode       varchar(100),
    surfacename       varchar(100),
    materialcode      varchar(100)  NOT NULL,
    materialname      varchar(100)  NOT NULL,
    myrtle            numeric(15,3),
    thickness         numeric(15,3),
    width             numeric(15,3),
    length            numeric(15,3),
    qty               numeric(15,3) NOT NULL CHECK (qty > 0),
    qtyunit           varchar(20)   NOT NULL,
    weight            numeric(15,3) NOT NULL CHECK (weight > 0),
    unit              varchar(20)   NOT NULL,
    unitprice         numeric(15,2) NOT NULL CHECK (unitprice >= 0),
    supplyamt         numeric(15,2) NOT NULL CHECK (supplyamt >= 0),
    vat               numeric(15,2) NOT NULL CHECK (vat >= 0),
    unitamt           numeric(15,2) NOT NULL CHECK (unitamt >= 0),
    warehousecode     varchar(50),
    warehousecodename varchar(50),
    description       varchar(500),
    manager           varchar(100),
    created_at        timestamptz   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        timestamptz,
    created_by        varchar(100),
    updated_by        varchar(100),
    CONSTRAINT inboundreturn02t_pkey PRIMARY KEY (companyid, receiptno, lineno),
    CONSTRAINT inboundreturn02t_orgline_once UNIQUE (companyid, receiptno, orglineno),
    CONSTRAINT inboundreturn02t_amount_check CHECK (unitamt = supplyamt + vat),
    CONSTRAINT inboundreturn02t_header_fkey FOREIGN KEY (companyid, receiptno)
        REFERENCES inboundreturn01t (companyid, receiptno) ON DELETE CASCADE,
    CONSTRAINT inboundreturn02t_orgline_fkey FOREIGN KEY (companyid, orgreceiptno, orglineno)
        REFERENCES inbound02t (companyid, receiptno, lineno) ON DELETE RESTRICT,
    CONSTRAINT inboundreturn02t_lot_fkey FOREIGN KEY (companyid, stocksourcetype, stocksourceno, stocksourceline)
        REFERENCES currentstock01t (companyid, sourcetype, sourceno, sourceline) ON DELETE RESTRICT
);

-- ── 매출반품 ─────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS outboundreturn01t (
    companyid    varchar(50)  NOT NULL,
    companyname  varchar(50)  NOT NULL,
    receiptno    varchar(100) NOT NULL,
    receptdate   date         NOT NULL,
    customcode   varchar(50)  NOT NULL,
    customname   varchar(100),
    orgreceiptno varchar(100) NOT NULL,
    manager      varchar(100),
    destination  varchar(500),
    description  varchar(500),
    subulyn      varchar(10)  DEFAULT 'N',
    created_at   timestamptz  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   timestamptz,
    created_by   varchar(100),
    updated_by   varchar(100),
    CONSTRAINT outboundreturn01t_pkey PRIMARY KEY (companyid, receiptno),
    CONSTRAINT outboundreturn01t_org_fkey FOREIGN KEY (companyid, orgreceiptno)
        REFERENCES outbound01t (companyid, receiptno) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS outboundreturn02t (
    companyid         varchar(50)   NOT NULL,
    companyname       varchar(50)   NOT NULL,
    receiptno         varchar(100)  NOT NULL,
    lineno            integer       NOT NULL,
    orgreceiptno      varchar(100)  NOT NULL,
    orglineno         integer       NOT NULL,
    stocksourcetype   varchar(20)   NOT NULL,
    stocksourceno     varchar(100)  NOT NULL,
    stocksourceline   integer       NOT NULL,
    itemcode          varchar(100)  NOT NULL,
    itemname          varchar(150)  NOT NULL,
    productname       varchar(100),
    surfacecode       varchar(100),
    surfacename       varchar(100),
    materialcode      varchar(100)  NOT NULL,
    materialname      varchar(100)  NOT NULL,
    myrtle            numeric(15,3),
    thickness         numeric(15,3),
    width             numeric(15,3),
    length            numeric(15,3),
    qty               numeric(15,3) NOT NULL CHECK (qty > 0),
    qtyunit           varchar(20)   NOT NULL,
    weight            numeric(15,3) NOT NULL CHECK (weight > 0),
    adjweight         numeric(15,3) NOT NULL DEFAULT 0 CHECK (adjweight = 0),
    unit              varchar(20)   NOT NULL,
    unitprice         numeric(15,2) NOT NULL CHECK (unitprice >= 0),
    supplyamt         numeric(15,2) NOT NULL CHECK (supplyamt >= 0),
    vat               numeric(15,2) NOT NULL CHECK (vat >= 0),
    unitamt           numeric(15,2) NOT NULL CHECK (unitamt >= 0),
    warehousecode     varchar(50),
    warehousecodename varchar(50),
    description       varchar(500),
    manager           varchar(100),
    created_at        timestamptz   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        timestamptz,
    created_by        varchar(100),
    updated_by        varchar(100),
    CONSTRAINT outboundreturn02t_pkey PRIMARY KEY (companyid, receiptno, lineno),
    CONSTRAINT outboundreturn02t_orgline_once UNIQUE (companyid, receiptno, orglineno),
    CONSTRAINT outboundreturn02t_amount_check CHECK (unitamt = supplyamt + vat),
    CONSTRAINT outboundreturn02t_header_fkey FOREIGN KEY (companyid, receiptno)
        REFERENCES outboundreturn01t (companyid, receiptno) ON DELETE CASCADE,
    CONSTRAINT outboundreturn02t_orgline_fkey FOREIGN KEY (companyid, orgreceiptno, orglineno)
        REFERENCES outbound02t (companyid, receiptno, lineno) ON DELETE RESTRICT,
    CONSTRAINT outboundreturn02t_lot_fkey FOREIGN KEY (companyid, stocksourcetype, stocksourceno, stocksourceline)
        REFERENCES currentstock01t (companyid, sourcetype, sourceno, sourceline) ON DELETE RESTRICT
);

-- ── 인덱스 (목록 · 원전표별 · 거래처별 · 로트별 · 품목별) ─────────────────
CREATE INDEX IF NOT EXISTS ix_inboundreturn01t_company_date ON inboundreturn01t (companyid, receptdate DESC, receiptno DESC);
CREATE INDEX IF NOT EXISTS ix_inboundreturn01t_org ON inboundreturn01t (companyid, orgreceiptno);
CREATE INDEX IF NOT EXISTS ix_inboundreturn01t_custkey_date ON inboundreturn01t (companyid, btrim(customcode), receptdate);
CREATE INDEX IF NOT EXISTS ix_inboundreturn01t_receiptno_pattern ON inboundreturn01t (companyid, receiptno varchar_pattern_ops);
CREATE INDEX IF NOT EXISTS ix_inboundreturn02t_orgline ON inboundreturn02t (companyid, orgreceiptno, orglineno);
CREATE INDEX IF NOT EXISTS ix_inboundreturn02t_lot ON inboundreturn02t (companyid, stocksourcetype, stocksourceno, stocksourceline);
CREATE INDEX IF NOT EXISTS ix_inboundreturn02t_item_wh ON inboundreturn02t (companyid, itemcode, warehousecode);

CREATE INDEX IF NOT EXISTS ix_outboundreturn01t_company_date ON outboundreturn01t (companyid, receptdate DESC, receiptno DESC);
CREATE INDEX IF NOT EXISTS ix_outboundreturn01t_org ON outboundreturn01t (companyid, orgreceiptno);
CREATE INDEX IF NOT EXISTS ix_outboundreturn01t_custkey_date ON outboundreturn01t (companyid, btrim(customcode), receptdate);
CREATE INDEX IF NOT EXISTS ix_outboundreturn01t_receiptno_pattern ON outboundreturn01t (companyid, receiptno varchar_pattern_ops);
CREATE INDEX IF NOT EXISTS ix_outboundreturn02t_orgline ON outboundreturn02t (companyid, orgreceiptno, orglineno);
CREATE INDEX IF NOT EXISTS ix_outboundreturn02t_lot ON outboundreturn02t (companyid, stocksourcetype, stocksourceno, stocksourceline);
CREATE INDEX IF NOT EXISTS ix_outboundreturn02t_item_wh ON outboundreturn02t (companyid, itemcode, warehousecode);

-- ── 월마감 · 변경 이력 트리거 (매입 · 매출 테이블과 같은 함수) ────────────
DROP TRIGGER IF EXISTS trg_inboundreturn01t_month_close ON inboundreturn01t;
CREATE TRIGGER trg_inboundreturn01t_month_close BEFORE INSERT OR DELETE OR UPDATE ON inboundreturn01t
    FOR EACH ROW EXECUTE FUNCTION mosco_check_month_close('receptdate');
DROP TRIGGER IF EXISTS trg_outboundreturn01t_month_close ON outboundreturn01t;
CREATE TRIGGER trg_outboundreturn01t_month_close BEFORE INSERT OR DELETE OR UPDATE ON outboundreturn01t
    FOR EACH ROW EXECUTE FUNCTION mosco_check_month_close('receptdate');

DROP TRIGGER IF EXISTS trg_inboundreturn01t_audit ON inboundreturn01t;
CREATE TRIGGER trg_inboundreturn01t_audit AFTER DELETE OR UPDATE ON inboundreturn01t FOR EACH ROW EXECUTE FUNCTION mosco_audit_row();
DROP TRIGGER IF EXISTS trg_inboundreturn02t_audit ON inboundreturn02t;
CREATE TRIGGER trg_inboundreturn02t_audit AFTER DELETE OR UPDATE ON inboundreturn02t FOR EACH ROW EXECUTE FUNCTION mosco_audit_row();
DROP TRIGGER IF EXISTS trg_outboundreturn01t_audit ON outboundreturn01t;
CREATE TRIGGER trg_outboundreturn01t_audit AFTER DELETE OR UPDATE ON outboundreturn01t FOR EACH ROW EXECUTE FUNCTION mosco_audit_row();
DROP TRIGGER IF EXISTS trg_outboundreturn02t_audit ON outboundreturn02t;
CREATE TRIGGER trg_outboundreturn02t_audit AFTER DELETE OR UPDATE ON outboundreturn02t FOR EACH ROW EXECUTE FUNCTION mosco_audit_row();

-- ── 수불장 상세구분: PUR_RET (OUT) · SAL_RET (IN) ──────────────────────
ALTER TABLE iniop01t DROP CONSTRAINT IF EXISTS ck_iniop01t_iniokind;
ALTER TABLE iniop01t ADD CONSTRAINT ck_iniop01t_iniokind CHECK (
       (iniotype = 'ST' AND iniokind = 'ST')
    OR (iniotype = 'IN' AND iniokind IN ('IN', 'PROCESS_IN', 'MOVE_IN', 'SAL_RET'))
    OR (iniotype = 'OUT' AND iniokind IN ('OUT', 'PROCESS_OUT', 'MOVE_OUT', 'PUR_RET'))
);

-- ── 메뉴: 매입반품(매입등록 다음) · 매출반품(매출등록 다음) ─────────────────
INSERT INTO menucatalog01t (menuid, menuname, access_scope, assignable, sort_order, useyn) VALUES
    ('INBOUND_RETURN',  '매입반품', 'COMPANY', TRUE, 0, 'Y'),
    ('OUTBOUND_RETURN', '매출반품', 'COMPANY', TRUE, 0, 'Y')
ON CONFLICT (menuid) DO NOTHING;

-- 순서: 매입등록(3) · 매입반품(4) · 매입현황(5) · 매출등록(6) · 매출반품(7) · 매출현황(8) · 그 뒤는 2칸씩 밀림 (다시 실행해도 같은 결과)
UPDATE menucatalog01t m SET sort_order = v.ord
  FROM (VALUES ('INBOUND_REGISTER', 3), ('INBOUND_RETURN', 4), ('INBOUND_SEARCH', 5),
               ('OUTBOUND_REGISTER', 6), ('OUTBOUND_RETURN', 7), ('OUTBOUND_SEARCH', 8)) AS v(menuid, ord)
 WHERE m.menuid = v.menuid;
UPDATE menucatalog01t SET sort_order = sort_order + 2
 WHERE menuid NOT IN ('HOME', 'AI_ASSISTANT', 'INBOUND_REGISTER', 'INBOUND_RETURN', 'INBOUND_SEARCH',
                      'OUTBOUND_REGISTER', 'OUTBOUND_RETURN', 'OUTBOUND_SEARCH')
   AND sort_order >= 7
   AND (SELECT g.sort_order FROM menucatalog01t g WHERE g.menuid = 'GROSS_PROFIT') = 7;   -- 아직 밀지 않았을 때만

-- 처음 한 번: 매입등록 권한이 있는 직원에게 매입반품, 매출등록 권한이 있는 직원에게 매출반품
INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
SELECT p.companyid, p.useremail, 'INBOUND_RETURN', 'Y', 'return-migration-20261129'
  FROM usermenupermission01t p
 WHERE p.menuid = 'INBOUND_REGISTER' AND UPPER(COALESCE(p.useyn, 'N')) = 'Y'
ON CONFLICT (companyid, useremail, menuid) DO NOTHING;
INSERT INTO usermenupermission01t (companyid, useremail, menuid, useyn, createdby)
SELECT p.companyid, p.useremail, 'OUTBOUND_RETURN', 'Y', 'return-migration-20261129'
  FROM usermenupermission01t p
 WHERE p.menuid = 'OUTBOUND_REGISTER' AND UPPER(COALESCE(p.useyn, 'N')) = 'Y'
ON CONFLICT (companyid, useremail, menuid) DO NOTHING;
