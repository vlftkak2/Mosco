-- 0027: 통제 승인요청 번호를 전자결재(EA-년도-00001)와 같은 모양으로: CA-년도-00001 · 다시 실행해도 안전
--  예전 번호(회사명-년도-00001)는 회사 · 년도(KST)별로 요청 순서대로 다시 매긴다. 다른 테이블이 요청번호를 들고 있지 않다.
--  (재고 예약 · 승인 실행은 요청 행 안의 값만 쓴다)
WITH old AS (
    SELECT companyid, requestno,
           'CA-' || TO_CHAR(createdat AT TIME ZONE 'Asia/Seoul', 'YYYY') || '-' AS prefix, createdat
      FROM approval_request01t
     WHERE requestno !~ '^CA-[0-9]{4}-[0-9]+$'
), numbered AS (
    SELECT o.companyid, o.requestno,
           o.prefix || LPAD((COALESCE((SELECT MAX(CAST(SUBSTRING(n.requestno FROM 9) AS integer))
                                         FROM approval_request01t n
                                        WHERE n.companyid = o.companyid AND LEFT(n.requestno, 8) = o.prefix
                                          AND n.requestno ~ '^CA-[0-9]{4}-[0-9]+$'), 0)
                             + ROW_NUMBER() OVER (PARTITION BY o.companyid, o.prefix ORDER BY o.createdat, o.requestno))::text, 5, '0') AS newno
      FROM old o
)
UPDATE approval_request01t q SET requestno = numbered.newno
  FROM numbered
 WHERE q.companyid = numbered.companyid AND q.requestno = numbered.requestno;

COMMENT ON COLUMN approval_request01t.requestno IS '요청번호: CA-년도(KST)-00001, 회사 · 년도별 일련번호 (전자결재 EA-년도-00001 과 같은 모양)';
