-- 0055: 충전금 단순화 (2026-12-09) · 다시 실행해도 같은 결과
--  계산서와 AI 가 같은 잔액(원) 하나를 쓴다. AI 는 쓸 때마다 실제 원가(달러) × 환율 × 배수를 원 단위로 올려 뺀다.
--  AI 횟수 · 묶음 · 월 기본 제공은 없앤다. 새 칸을 붙이지 않고 쓰지 않게 된 칸의 이름을 바꿔 쓴다 (감사 칸은 맨 오른쪽 그대로).
--   billing_rate01t.ai_free       → usd_krw        환율 (원/달러, 기본값 행만)
--   billing_rate01t.ai_order_cost → ai_markup_pct  AI 원가 배수 % (200 = 2배, 기본값 행만 · 모스코 화면에만 보임)
--   prepaid_ledger01t.freeqty     → cost_krw       AI 사용 줄의 원가(원, 배수 전) · 모스코 화면에만 보임
--  billing_rate01t.ai_chat_cost · ai_packs 는 지운다. 장부 kind: AI = AI 사용, TAX = 그 밖의 모든 줄 (충전 · 환불 · 계산서).
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'billing_rate01t' AND column_name = 'ai_free') THEN
        ALTER TABLE billing_rate01t RENAME COLUMN ai_free TO usd_krw;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'billing_rate01t' AND column_name = 'ai_order_cost') THEN
        ALTER TABLE billing_rate01t RENAME COLUMN ai_order_cost TO ai_markup_pct;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'prepaid_ledger01t' AND column_name = 'freeqty') THEN
        ALTER TABLE prepaid_ledger01t RENAME COLUMN freeqty TO cost_krw;
    END IF;
END $$;
ALTER TABLE billing_rate01t DROP COLUMN IF EXISTS ai_chat_cost;
ALTER TABLE billing_rate01t DROP COLUMN IF EXISTS ai_packs;
-- 환율 · 배수는 기본값 행에만 둔다 (고객사 행의 예전 AI 기본 제공 값은 뜻이 달라 비운다)
UPDATE billing_rate01t SET usd_krw = NULL, ai_markup_pct = NULL WHERE companyid <> '*' AND (usd_krw IS NOT NULL OR ai_markup_pct IS NOT NULL);
UPDATE billing_rate01t SET usd_krw = 1400, ai_markup_pct = 200
 WHERE companyid = '*' AND (usd_krw IS DISTINCT FROM 1400 OR ai_markup_pct IS DISTINCT FROM 200) AND COALESCE(ai_markup_pct, 0) < 100;
COMMENT ON COLUMN billing_rate01t.usd_krw IS '환율 (원/달러) — 기본값 행만';
COMMENT ON COLUMN billing_rate01t.ai_markup_pct IS 'AI 원가 배수 % (200 = 2배) — 기본값 행만';
COMMENT ON COLUMN prepaid_ledger01t.cost_krw IS 'AI 사용 줄의 원가 (원, 배수 전)';
