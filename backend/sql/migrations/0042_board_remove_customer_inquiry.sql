-- 상담게시판 정리 (2026-12-06) · 여러 번 실행해도 같은 결과
--  1) 고객문의 탭(category 'ai') 삭제: 글과 답글(boardreply01t, ON DELETE CASCADE)을 지우고 분류 제약에서 뺀다.
--  2) 공지사항 작성 회사 제약(001만) 삭제: 운영사 = 모스코(001) + 모스코와 같은 법인 그룹 고객사(모스코 사업장).
--     법인 그룹은 고객사등록에서 바뀌므로 DB 제약 대신 서버(services/system/Board.py)가 판단한다.
DELETE FROM board01t WHERE category = 'ai';

ALTER TABLE board01t DROP CONSTRAINT IF EXISTS board01t_category_check;
ALTER TABLE board01t ADD CONSTRAINT board01t_category_check
    CHECK (category IN ('notice', 'stock', 'system'));

ALTER TABLE board01t DROP CONSTRAINT IF EXISTS board01t_notice_owner;

COMMENT ON COLUMN board01t.category IS '게시판 탭: notice 공지사항(운영사 작성 · 모든 고객사 열람), stock 재고문의, system 시스템문의';
