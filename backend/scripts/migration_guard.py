"""migrate.py 의 운영 데이터 보호 검사 (12/08).

1) scan_sql : 실행 전에 SQL 글자를 읽어 기존 자료를 지우거나 바꾸는 문장을 찾는다 (DELETE · UPDATE · DROP · TRUNCATE ...).
              CREATE FUNCTION 본문은 저장만 되고 실행되지 않으므로 뺀다. DO 블록은 바로 실행되므로 본다.
2) Snapshot : 트랜잭션 안에서 실행 전과 후를 비교해 실제로 바뀐 것을 찾는다. 글자 검사가 놓친 것(함수 호출 · 동적 SQL ·
              연쇄 삭제 · 칸 형식 변환)도 여기서 잡히고, 승인되지 않았으면 migrate.py 가 확정(commit) 전에 모두 취소한다.

파일 안에서 새로 만든 테이블에 자료를 넣거나 고치는 것은 기존 자료가 아니므로 세지 않는다.
"""
import re

from psycopg2 import sql

_TOKEN = re.compile(r"'(?:[^']|'')*'|--[^\n]*|/\*.*?\*/", re.S)
_FUNCTION_BODY = re.compile(
    r"\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:FUNCTION|PROCEDURE)\b[^;]*?\bAS\s+(\$\w*\$)(.*?)\1", re.S | re.I)
_NAME = r"(?:\"[^\"]+\"|[^\s;()\"])+"
_CHANGES = re.compile(
    rf"""\bDELETE\s+FROM\b
       | \bUPDATE\s+(?:ONLY\s+)?{_NAME}(?:\s*\*)?\s+(?:(?:AS\s+)?{_NAME}\s+)?SET\b
       | \bDO\s+UPDATE\b
       | \bMERGE\s+INTO\b
       | \bTRUNCATE\b
       | \bDROP\s+(?:TABLE|COLUMN|SCHEMA|DATABASE|OWNED|SEQUENCE|MATERIALIZED\s+VIEW)\b""", re.S | re.I | re.X)


_DOLLAR_BODY = re.compile(r"(\$\w*\$).*?\1", re.S)
_ENDS_TRANSACTION = re.compile(r"(?:^|;)\s*(COMMIT|ROLLBACK|ABORT|END)\b(?!\s+(?:WORK\s+|TRANSACTION\s+)?TO\b)", re.I)


def _blank(text: str) -> str:
    return "\n" * text.count("\n") or " "


def _without_comments(text: str) -> str:
    return _TOKEN.sub(lambda m: m.group() if m.group().startswith("'") else _blank(m.group()), text)


def ends_transaction(text: str) -> bool:
    """파일이 COMMIT · ROLLBACK 을 직접 쓰는가 (쓰면 중간에 확정돼 실패해도 취소할 수 없다). 함수 · DO 본문은 뺀다."""
    code = re.sub(r"'(?:[^']|'')*'", "''", _DOLLAR_BODY.sub(" ", _without_comments(text)))
    return bool(_ENDS_TRANSACTION.search(code))


def scan_sql(text: str) -> list:
    """기존 자료를 지우거나 바꿀 수 있는 문장의 (줄 번호, 그 줄 내용) 목록."""
    text = text.replace("\r\n", "\n")
    code = _without_comments(text)
    code = _FUNCTION_BODY.sub(
        lambda m: code[m.start():m.start(2)] + _blank(m.group(2)) + m.group(1), code)
    lines, found = text.split("\n"), {}
    for match in _CHANGES.finditer(code):
        number = code.count("\n", 0, match.start()) + 1
        found.setdefault(number, lines[number - 1].strip()[:150])
    return sorted(found.items())


class Snapshot:
    """지금 트랜잭션에서 본 일반 테이블 상태. 실행 전 · 후에 하나씩 만들어 changes() 로 비교한다."""

    def __init__(self, cursor, only=None):
        cursor.execute("""
            SELECT c.oid, n.nspname, c.relname, pg_relation_filenode(c.oid),
                   COALESCE(pg_stat_get_xact_tuples_updated(c.oid), 0), COALESCE(pg_stat_get_xact_tuples_deleted(c.oid), 0)
              FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE c.relkind = 'r' AND c.relpersistence <> 't' AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
               AND NOT (n.nspname = 'public' AND c.relname = 'schema_migrations')""")
        self.tables = {row[0]: row[1:] for row in cursor.fetchall()}
        cursor.execute("""
            SELECT attrelid, attnum, attname FROM pg_attribute
             WHERE attrelid = ANY(%s::oid[]) AND attnum > 0 AND NOT attisdropped""", (list(self.tables),))
        self.columns = {(row[0], row[1]): row[2] for row in cursor.fetchall()}
        self.has_rows = set()
        if only is None:   # 빈 테이블을 지우거나 바꾸는 것은 잃을 자료가 없다
            for oid, (schema, name, *_rest) in self.tables.items():
                cursor.execute(sql.SQL("SELECT EXISTS (SELECT 1 FROM {})").format(sql.Identifier(schema, name)))
                if cursor.fetchone()[0]:
                    self.has_rows.add(oid)

    def changes(self, cursor) -> list:
        """이 상태 이후 기존 자료에 생긴 변화 설명 목록 (행 추가 · 칸 추가 · 새 테이블은 변화로 보지 않는다)."""
        after, result = Snapshot(cursor, only=self), []
        for oid, (_schema, name, filenode, updated, deleted) in sorted(self.tables.items(), key=lambda t: t[1][1]):
            now = after.tables.get(oid)
            if now is None:
                if oid in self.has_rows:
                    result.append(f"{name}: 자료가 있는 테이블 삭제")
                continue
            if now[4] > deleted:
                result.append(f"{name}: {now[4] - deleted:,}행 삭제")
            if now[3] > updated:
                result.append(f"{name}: {now[3] - updated:,}행 수정")
            if oid not in self.has_rows:
                continue
            dropped = [column for key, column in self.columns.items() if key[0] == oid and key not in after.columns]
            if dropped:
                result.append(f"{name}: 칸 삭제 ({', '.join(dropped)})")
            if now[2] != filenode:
                result.append(f"{name}: 테이블 전체를 비우거나 다시 씀 (TRUNCATE · 칸 형식 변환 등)")
        return result
