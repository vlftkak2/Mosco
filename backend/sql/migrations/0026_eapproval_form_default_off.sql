-- 0026: 전자결재 양식은 결재선이 있어야 '사용' · 다시 실행해도 안전
--  기본 양식 3종이 처음부터 '사용'인데 결재선이 비어 있어, 작성 목록에는 보이지만 신청하면 '결재선이 없습니다'로 막혔다.
--  ① 새로 만드는 양식 행의 기본값을 '사용 안 함'으로 (코드도 'N' 으로 넣는다 — EApproval._ensure_forms)
--  ② 지금 '사용'인데 결재선이 하나도 없는 양식은 '사용 안 함'으로 (어차피 신청할 수 없던 양식 — 결재선을 정하고 켜면 된다)
ALTER TABLE eappr_form01t ALTER COLUMN useyn SET DEFAULT 'N';

UPDATE eappr_form01t f SET useyn = 'N', updatedat = CURRENT_TIMESTAMP, updated_by = 'eappr-default-off-20261203'
 WHERE f.useyn = 'Y'
   AND NOT EXISTS (SELECT 1 FROM eappr_line01t l WHERE l.companyid = f.companyid AND l.formcode = f.formcode);
