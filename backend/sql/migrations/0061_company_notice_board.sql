-- 0061 사내게시판 › 공지사항 (12/12)
--   문의게시판 공지사항과 같은 글(board01t)을 회사마다 따로 쓴다: category = 'company', companyid = 쓴 회사.
--   지금 회사 글만 보이고(모스코 · 다른 회사 X), 공지사항 메뉴(NOTICE) 권한을 받은 사람이 쓴다. 답글 없음, 상단 고정 가능.
--   새 테이블 없음: 분류 제약 · 고정 제약만 넓힌다. 목록 인덱스는 이미 있는 ix_board01t_company_list (companyid, category, id DESC).
--   자료는 바꾸지 않는다 (제약만). 다시 실행해도 같다.
ALTER TABLE board01t DROP CONSTRAINT IF EXISTS board01t_category_check;
ALTER TABLE board01t ADD CONSTRAINT board01t_category_check
    CHECK (category IN ('notice', 'stock', 'system', 'company'));
ALTER TABLE board01t DROP CONSTRAINT IF EXISTS board01t_pinned_notice;
ALTER TABLE board01t ADD CONSTRAINT board01t_pinned_notice
    CHECK (NOT pinned OR category IN ('notice', 'company'));
COMMENT ON COLUMN board01t.category IS '게시판: notice 공지사항(운영사 작성 · 모든 고객사 열람), stock 재고문의, system 시스템문의, company 사내 공지사항(회사마다 · 메뉴 NOTICE)';
