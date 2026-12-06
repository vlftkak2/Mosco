-- 0043: 월마감 DB 강제를 전표 상세 줄까지 넓힌다 (12/06, 검증 L6)
-- 0001 · 0013 은 헤더(전표 머리) 테이블만 막아서, 마감된 달 전표의 상세 줄(품목 · 기타비용 · 수금지급 줄 등)을
-- SQL 로 직접 고치면 막히지 않았다. 앱 경로는 이미 모두 막혀 있고, 이 파일은 DB 에서도 같은 규칙을 지키게 한다.
--
--   상세 줄 등록 · 수정 · 삭제 → 그 줄의 전표(헤더) 일자가 마감된 달이면 거부 (0001 과 같은 안내 문구)
--   예외: 수금지급 상세의 증권 처리 칸(상태 · 처리일 · 할인료 · 처리메모)만 바뀌는 수정은 허용
--         (마감된 달에 받은 어음도 그 뒤 달에 결제 · 할인 · 부도 · 배서 처리하므로 — 지금 업무 흐름 그대로)
--   재고(currentstock01t) · 수불(iniop01t)은 대상 아님: 마감 뒤 달의 출고 · 반품도 옛 로트를 쓰고 원가를 다시 맞춘다.
--   관리 스크립트가 일부러 고쳐야 하면 0001 과 같이 그 트랜잭션에서만:
--         SELECT set_config('mosco.skip_close_check', 'on', true);
--
-- 인자: TG_ARGV[0] 헤더 테이블, [1] 헤더 · 상세 공통 번호 칸, [2] 헤더 일자 칸, [3] (선택) 수정을 허용하는 칸 목록(쉼표)

CREATE OR REPLACE FUNCTION mosco_check_month_close_detail() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    head_table  text := TG_ARGV[0];
    key_col     text := TG_ARGV[1];
    date_col    text := TG_ARGV[2];
    free_cols   text[];
    ignore_cols text[];
    cid         varchar;
    through     date;
    doc_no      text;
    doc_nos     text[] := ARRAY[]::text[];
    doc_date    date;
BEGIN
    IF current_setting('mosco.skip_close_check', true) = 'on' THEN
        RETURN COALESCE(NEW, OLD);
    END IF;

    -- INSERT 에는 OLD, DELETE 에는 NEW 가 없으므로 나눠서 읽는다
    IF TG_OP = 'DELETE' THEN
        cid := OLD.companyid;
    ELSE
        cid := NEW.companyid;
    END IF;
    SELECT (MAX(closemonth) + INTERVAL '1 month' - INTERVAL '1 day')::date INTO through
    FROM monthclose01t WHERE companyid = cid;
    IF through IS NULL THEN
        RETURN COALESCE(NEW, OLD);              -- 마감한 달이 없는 회사: 헤더 조회 없이 바로 통과
    END IF;

    IF TG_OP = 'UPDATE' AND TG_NARGS > 3 THEN
        free_cols := string_to_array(TG_ARGV[3], ',');
        ignore_cols := free_cols || ARRAY['updated_at', 'updated_by', 'updatedat', 'updatedby'];
        IF (to_jsonb(OLD) - ignore_cols) = (to_jsonb(NEW) - ignore_cols) THEN
            RETURN NEW;                         -- 허용 칸만 바뀜 (증권 처리)
        END IF;
    END IF;

    -- 바뀌기 전 · 후 전표 둘 다 검사 (줄을 다른 전표로 옮기는 경우 포함)
    IF TG_OP <> 'INSERT' THEN
        doc_nos := doc_nos || (to_jsonb(OLD) ->> key_col);
    END IF;
    IF TG_OP <> 'DELETE' THEN
        doc_nos := doc_nos || (to_jsonb(NEW) ->> key_col);
    END IF;
    FOREACH doc_no IN ARRAY doc_nos LOOP
        CONTINUE WHEN doc_no IS NULL;
        EXECUTE format('SELECT %I::date FROM %I WHERE companyid = $1 AND %I = $2', date_col, head_table, key_col)
            INTO doc_date USING cid, doc_no;
        -- 헤더가 없으면(헤더를 지우며 함께 지워지는 줄) 헤더 쪽 트리거가 이미 검사했다
        IF doc_date IS NOT NULL AND doc_date <= through THEN
            RAISE EXCEPTION 'MOSCO:%월까지 마감되어 그 기간의 전표는 등록 · 수정 · 삭제할 수 없습니다. 월마감 관리에서 마감을 취소한 뒤 처리해 주세요.',
                to_char(through, 'YYYY-MM') USING ERRCODE = 'P0001';
        END IF;
    END LOOP;
    RETURN COALESCE(NEW, OLD);
END
$$;

DROP TRIGGER IF EXISTS trg_inbound02t_month_close ON inbound02t;
CREATE TRIGGER trg_inbound02t_month_close BEFORE INSERT OR UPDATE OR DELETE ON inbound02t
    FOR EACH ROW EXECUTE FUNCTION mosco_check_month_close_detail('inbound01t', 'receiptno', 'receptdate');
DROP TRIGGER IF EXISTS trg_inbound03t_month_close ON inbound03t;
CREATE TRIGGER trg_inbound03t_month_close BEFORE INSERT OR UPDATE OR DELETE ON inbound03t
    FOR EACH ROW EXECUTE FUNCTION mosco_check_month_close_detail('inbound01t', 'receiptno', 'receptdate');

DROP TRIGGER IF EXISTS trg_outbound02t_month_close ON outbound02t;
CREATE TRIGGER trg_outbound02t_month_close BEFORE INSERT OR UPDATE OR DELETE ON outbound02t
    FOR EACH ROW EXECUTE FUNCTION mosco_check_month_close_detail('outbound01t', 'receiptno', 'receptdate');
DROP TRIGGER IF EXISTS trg_outbound03t_month_close ON outbound03t;
CREATE TRIGGER trg_outbound03t_month_close BEFORE INSERT OR UPDATE OR DELETE ON outbound03t
    FOR EACH ROW EXECUTE FUNCTION mosco_check_month_close_detail('outbound01t', 'receiptno', 'receptdate');

DROP TRIGGER IF EXISTS trg_receiptpayment02t_month_close ON receiptpayment02t;
CREATE TRIGGER trg_receiptpayment02t_month_close BEFORE INSERT OR UPDATE OR DELETE ON receiptpayment02t
    FOR EACH ROW EXECUTE FUNCTION mosco_check_month_close_detail('receiptpayment01t', 'receiptno', 'receiptdate',
                                                                 'instrumentstatus,processdate,discountfee,processmemo');

DROP TRIGGER IF EXISTS trg_inoutmove02t_month_close ON inoutmove02t;
CREATE TRIGGER trg_inoutmove02t_month_close BEFORE INSERT OR UPDATE OR DELETE ON inoutmove02t
    FOR EACH ROW EXECUTE FUNCTION mosco_check_month_close_detail('inoutmove01t', 'receiptno', 'receptdate');

DROP TRIGGER IF EXISTS trg_process02t_month_close ON process02t;
CREATE TRIGGER trg_process02t_month_close BEFORE INSERT OR UPDATE OR DELETE ON process02t
    FOR EACH ROW EXECUTE FUNCTION mosco_check_month_close_detail('process01t', 'processno', 'processdate');

DROP TRIGGER IF EXISTS trg_inboundreturn02t_month_close ON inboundreturn02t;
CREATE TRIGGER trg_inboundreturn02t_month_close BEFORE INSERT OR UPDATE OR DELETE ON inboundreturn02t
    FOR EACH ROW EXECUTE FUNCTION mosco_check_month_close_detail('inboundreturn01t', 'receiptno', 'receptdate');
DROP TRIGGER IF EXISTS trg_outboundreturn02t_month_close ON outboundreturn02t;
CREATE TRIGGER trg_outboundreturn02t_month_close BEFORE INSERT OR UPDATE OR DELETE ON outboundreturn02t
    FOR EACH ROW EXECUTE FUNCTION mosco_check_month_close_detail('outboundreturn01t', 'receiptno', 'receptdate');
