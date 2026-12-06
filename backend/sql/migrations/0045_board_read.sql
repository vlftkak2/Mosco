-- 0045: 상담게시판 알림 읽음 기록 (2026-12-06) · 다시 실행해도 같은 결과
--  헤더 알림(종)에 게시판 알림을 띄우고, 그 글을 열면 사라지게 한다.
--   운영사(모스코 · 모스코 사업장) = 답변대기 · 추가문의 문의 / 문의한 직원 = 내 문의에 달린 답변 / 고객사 직원 = 새 공지
--  사람 · 글마다 마지막으로 연 시각 한 줄. 글이 지워지면 함께 지운다.
CREATE TABLE IF NOT EXISTS board_read01t (
    board_id   BIGINT       NOT NULL REFERENCES board01t (id) ON DELETE CASCADE,
    useremail  VARCHAR(255) NOT NULL,
    read_at    TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    createdat  TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updatedat  TIMESTAMPTZ,
    PRIMARY KEY (board_id, useremail)
);
-- 알림 계산: 사람 기준으로 읽은 글을 찾는다
CREATE INDEX IF NOT EXISTS ix_board_read01t_user ON board_read01t (useremail, board_id);
