-- 0029: 단가단위 계산 기준을 코드의 '계산 기준'(property1: 중량 · 톤 · 수량 · 길이)에 저장한다 · 한 번만 실행
--  예전: 금액 계산 기준을 단가단위 '이름 글자'로 추측했다 (이름이 "개" · "EA"면 중량으로 계산되는 문제, 화면마다 규칙도 달랐음).
--  지금: services/masterdata/PriceUnit.py 가 property1 로 정한다. 기본 4개(1 Kg · 2 Ton · 3 수량 · 4 길이)는 고정값,
--        그 밖의 코드는 지금까지 계산되던 이름 규칙(PriceUnit.guess_basis 와 같은 규칙)으로 채워, 저장된 금액 · 앞으로의 계산이 바뀌지 않게 한다.
--  property1 에 계산 기준이 아닌 값이 있던 단가단위는 계산 기준으로 덮어쓴다 (단가단위의 '속성'은 다른 용도로 쓰이지 않았다).

WITH unit AS (
    SELECT companyid, code,
           UPPER(BTRIM(COALESCE(code, '') || ' ' || COALESCE(code_name, ''))) AS token
      FROM CodeMaster01t
     WHERE groupcode = 'PRICE_UNIT'
       AND BTRIM(COALESCE(property1, '')) NOT IN ('중량', '톤', '수량', '길이')
)
UPDATE CodeMaster01t AS c
   SET property1 = CASE
           WHEN c.code = '1' AND UPPER(BTRIM(c.code_name)) = 'KG' THEN '중량'
           WHEN c.code = '2' AND UPPER(BTRIM(c.code_name)) = 'TON' THEN '톤'
           WHEN c.code = '3' AND BTRIM(c.code_name) = '수량' THEN '수량'
           WHEN c.code = '4' AND BTRIM(c.code_name) = '길이' THEN '길이'
           WHEN POSITION('수량' IN u.token) > 0 OR POSITION('QTY' IN u.token) > 0 OR POSITION('COUNT' IN u.token) > 0
                OR u.token ~ '(^|[ _-])(EA|PCS)([ _-]|$)' THEN '수량'
           WHEN POSITION('길이' IN u.token) > 0 OR POSITION('LENGTH' IN u.token) > 0 OR POSITION('METER' IN u.token) > 0
                OR u.token ~ '(^|[ _-])(M|MTR)([ _-]|$)' THEN '길이'
           WHEN POSITION('TON' IN u.token) > 0 OR POSITION('톤' IN u.token) > 0 THEN '톤'
           ELSE '중량'
       END
  FROM unit u
 WHERE c.companyid = u.companyid AND c.groupcode = 'PRICE_UNIT' AND c.code = u.code;
