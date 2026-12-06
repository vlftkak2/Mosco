-- 0044: 0043 월마감 상세 줄 차단 함수를 빠르게 (같은 규칙, 결과 같음, 12/06)
-- 0043 은 줄마다 동적 SQL(EXECUTE format)과 JSON 변환으로 전표 일자를 읽어 대량 저장이 느렸다
-- (성능 DB 측정: 마감 달이 있는 회사의 기타비용 5,000줄 추가 0.11초 → 1.8초).
-- 칸 이름을 직접 쓴 조회로 바꿔 계획을 재사용한다 (같은 측정 0.41초, 상세 25,000줄 수정은 측정 오차 안).
-- 트리거는 0043 그대로 두고 함수만 바꾼다.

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

    -- 바뀌기 전 · 후 전표 번호 (줄을 다른 전표로 옮기는 경우 포함, 같으면 한 번만 본다)
    -- 칸 이름을 직접 써서 읽는다 (대량 저장에서도 빠르게: 동적 SQL · JSON 변환 없이 계획을 재사용)
    -- (OLD.processno 와 OLD.receiptno 는 한 문장에 같이 쓰면 없는 칸 오류가 나므로 문장을 나눈다)
    IF TG_OP <> 'INSERT' THEN
        IF key_col = 'processno' THEN
            doc_nos := doc_nos || OLD.processno::text;
        ELSE
            doc_nos := doc_nos || OLD.receiptno::text;
        END IF;
    END IF;
    IF TG_OP <> 'DELETE' THEN
        IF key_col = 'processno' THEN
            doc_no := NEW.processno::text;
        ELSE
            doc_no := NEW.receiptno::text;
        END IF;
        IF NOT (doc_no = ANY (doc_nos)) THEN
            doc_nos := doc_nos || doc_no;
        END IF;
    END IF;
    FOREACH doc_no IN ARRAY doc_nos LOOP
        CONTINUE WHEN doc_no IS NULL;
        doc_date := NULL;
        CASE head_table
            WHEN 'inbound01t' THEN
                SELECT receptdate INTO doc_date FROM inbound01t WHERE companyid = cid AND receiptno = doc_no;
            WHEN 'outbound01t' THEN
                SELECT receptdate INTO doc_date FROM outbound01t WHERE companyid = cid AND receiptno = doc_no;
            WHEN 'receiptpayment01t' THEN
                SELECT receiptdate INTO doc_date FROM receiptpayment01t WHERE companyid = cid AND receiptno = doc_no;
            WHEN 'inoutmove01t' THEN
                SELECT receptdate INTO doc_date FROM inoutmove01t WHERE companyid = cid AND receiptno = doc_no;
            WHEN 'process01t' THEN
                SELECT processdate INTO doc_date FROM process01t WHERE companyid = cid AND processno = doc_no;
            WHEN 'inboundreturn01t' THEN
                SELECT receptdate INTO doc_date FROM inboundreturn01t WHERE companyid = cid AND receiptno = doc_no;
            WHEN 'outboundreturn01t' THEN
                SELECT receptdate INTO doc_date FROM outboundreturn01t WHERE companyid = cid AND receiptno = doc_no;
            ELSE
                EXECUTE format('SELECT %I::date FROM %I WHERE companyid = $1 AND %I = $2', date_col, head_table, key_col)
                    INTO doc_date USING cid, doc_no;
        END CASE;
        -- 헤더가 없으면(헤더를 지우며 함께 지워지는 줄) 헤더 쪽 트리거가 이미 검사했다
        IF doc_date IS NOT NULL AND doc_date <= through THEN
            RAISE EXCEPTION 'MOSCO:%월까지 마감되어 그 기간의 전표는 등록 · 수정 · 삭제할 수 없습니다. 월마감 관리에서 마감을 취소한 뒤 처리해 주세요.',
                to_char(through, 'YYYY-MM') USING ERRCODE = 'P0001';
        END IF;
    END LOOP;
    RETURN COALESCE(NEW, OLD);
END
$$;
