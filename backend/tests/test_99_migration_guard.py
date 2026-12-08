"""migrate.py 운영 데이터 보호 (12/08): 기존 자료를 지우거나 바꾸는 파일은 번호로 승인해야 적용된다.

Mosco_test 는 건드리지 않고 임시 DB(Mosco_test_migguard_번호)를 만들어 쓰고 지운다.
"""
import os
from pathlib import Path

import psycopg2
import pytest

from scripts import migrate
from scripts.migration_guard import ends_transaction, scan_sql

SCRATCH = f"Mosco_test_migguard_{os.getpid()}"   # 여러 세션이 동시에 돌려도 겹치지 않게


def connect(name):
    connection = psycopg2.connect(host=os.environ["DB_HOST"], user=os.environ["DB_USER"],
                                  password=os.environ["DB_PASSWORD"], dbname=name)
    connection.autocommit = True
    return connection


def run_sql(statement, name=SCRATCH):
    connection = connect(name)
    try:
        with connection.cursor() as cursor:
            cursor.execute(statement)
            return cursor.fetchall() if cursor.description else None
    finally:
        connection.close()


@pytest.fixture
def target(tmp_path, monkeypatch, capsys):
    """운영 모드 migrate.py + 자료가 있는 작은 DB. run(파일들, 옵션) -> (종료코드, 출력)"""
    run_sql(f'DROP DATABASE IF EXISTS "{SCRATCH}" WITH (FORCE)', "postgres")
    run_sql(f'CREATE DATABASE "{SCRATCH}" TEMPLATE template0', "postgres")
    monkeypatch.setattr(migrate, "APP_ENV", "production")
    run_sql("""
        CREATE TABLE company01t (companyid text PRIMARY KEY, amount numeric(12,2));
        CREATE TABLE child01t (id int PRIMARY KEY, companyid text REFERENCES company01t ON DELETE CASCADE);
        CREATE TABLE empty01t (id int, memo text);
        CREATE FUNCTION wipe() RETURNS void LANGUAGE sql AS $$ DELETE FROM child01t $$;""")
    (tmp_path / "0001_start.sql").write_text("SELECT 1;\n", encoding="utf-8")

    def run(files=None, *options):
        for name, text in (files or {}).items():
            (tmp_path / name).write_text(text, encoding="utf-8")
        code = migrate.main(["--dir", str(tmp_path), "--db-name", SCRATCH, *options])
        return code, capsys.readouterr().out

    run.dir = tmp_path
    assert run()[0] == 0
    run_sql("INSERT INTO company01t VALUES ('A', 1.25), ('B', 2); INSERT INTO child01t VALUES (1, 'A'), (2, 'B')")
    try:
        yield run
    finally:
        run_sql(f'DROP DATABASE IF EXISTS "{SCRATCH}" WITH (FORCE)', "postgres")


def rows():
    return run_sql("SELECT (SELECT string_agg(c::text, ',' ORDER BY c) FROM company01t c), (SELECT count(*) FROM child01t)")[0]


@pytest.mark.parametrize("text", [
    "DELETE FROM a;", "update a set b = 1;", "UPDATE ONLY a AS x\n   SET b = 1;", 'UPDATE public."A b" SET b = 1;',
    "DO $$ BEGIN EXECUTE format('UPDATE %I SET b = 1', t); END $$;", "DO $$ BEGIN DELETE\nFROM a; END $$;",
    "INSERT INTO a VALUES (1) ON CONFLICT (id) DO UPDATE SET b = 1;", "TRUNCATE a;", "DROP TABLE IF EXISTS a;",
    "ALTER TABLE a DROP COLUMN b;", "MERGE INTO a USING b ON true WHEN MATCHED THEN DELETE;",
    "INSERT INTO a VALUES ('it''s -- no comment'); DELETE FROM a;",
])
def test_scan_finds_data_changes(text):
    assert scan_sql(text)


@pytest.mark.parametrize("text", [
    "-- DELETE FROM a\n/* UPDATE a SET b = 1 */ SELECT 1;", "CREATE TABLE a (id int REFERENCES b ON UPDATE CASCADE ON DELETE CASCADE);",
    "ALTER TABLE a ADD CHECK (action IN ('CREATE', 'UPDATE', 'DELETE'));", "INSERT INTO a VALUES (1) ON CONFLICT DO NOTHING;",
    "CREATE TRIGGER t BEFORE UPDATE OR DELETE ON a FOR EACH ROW EXECUTE FUNCTION f();", "SELECT 1 FROM a FOR UPDATE;",
    "CREATE OR REPLACE FUNCTION f() RETURNS trigger LANGUAGE plpgsql AS $fn$ BEGIN DELETE FROM a; RETURN NEW; END $fn$;",
    "DROP INDEX IF EXISTS i; ALTER TABLE a DROP CONSTRAINT c;",
])
def test_scan_ignores_structure_only(text):
    assert scan_sql(text) == []


def test_scan_reports_original_line_number():
    assert scan_sql("-- 설명\r\nCREATE FUNCTION f() RETURNS void AS $$\r\nDELETE FROM x\r\n$$ LANGUAGE sql;\r\nDELETE FROM a;\r\n") == [(5, "DELETE FROM a;")]


def test_commit_inside_file_is_found():
    assert ends_transaction("BEGIN;\nSELECT 1;\nCOMMIT;") and ends_transaction("SELECT 1; end;")
    assert not ends_transaction("DO $$ BEGIN PERFORM 1; END; $$; -- COMMIT;\nSELECT 'a; COMMIT;'; ROLLBACK TO SAVEPOINT s;")


def test_additions_apply_without_approval(target):
    before = rows()
    code, out = target({"0002_add.sql": "ALTER TABLE company01t ADD COLUMN grade text NOT NULL DEFAULT 'A';"
                                        "CREATE TABLE new01t (id int); INSERT INTO new01t VALUES (1); UPDATE new01t SET id = 2;"
                                        "INSERT INTO company01t (companyid) VALUES ('C');"}, "--allow-data-change", "0002")
    assert code == 0 and "기존 자료 변경 -" not in out
    assert before[1] == rows()[1] and run_sql("SELECT count(*) FROM company01t")[0][0] == 3


def test_stops_before_anything_until_number_is_approved(target):
    files = {"0002_add.sql": "CREATE TABLE new01t (id int);", "0003_delete.sql": "DELETE FROM child01t WHERE id = 1;"}
    before = rows()
    assert target(files, "--check")[0] == 4
    code, out = target()
    assert code == 4 and "0003_delete.sql" in out and "Nothing was applied" in out
    assert rows() == before and run_sql("SELECT to_regclass('new01t')")[0][0] is None
    assert target(None, "--allow-data-change", "0002")[0] == 4          # 다른 번호 승인은 소용없다
    assert target(None, "--allow-data-change", "0033")[0] == 1          # 없는 번호
    assert target(None, "--check", "--allow-data-change", "0003")[0] == 3
    code, out = target(None, "--allow-data-change", "0002,0003")
    assert code == 0 and "child01t: 1행 삭제" in out and rows()[1] == 1


@pytest.mark.parametrize("text, message", [
    ("SELECT wipe();", "child01t: 2행 삭제"),                                             # 함수 안에서 삭제
    ("DO $$ BEGIN EXECUTE 'DEL' || 'ETE FROM company01t'; END $$;", "child01t: 2행 삭제"),   # 동적 SQL + 연쇄 삭제
    ("DO $$ BEGIN EXECUTE 'TRUN' || 'CATE child01t'; END $$;", "child01t: 테이블 전체를"),
    ("ALTER TABLE company01t ALTER amount TYPE numeric(12,0);", "company01t: 테이블 전체를"),  # 1.25 -> 1
    ("ALTER TABLE company01t DROP amount;", "company01t: 칸 삭제 (amount)"),
    ("DO $$ BEGIN EXECUTE 'DR' || 'OP TABLE child01t'; END $$;", "child01t: 자료가 있는 테이블 삭제"),
])
def test_hidden_change_is_rolled_back(target, text, message):
    before = rows()
    code, out = target({"0002_hidden.sql": text})
    assert scan_sql(text) == [] and code == 4 and message in out
    assert rows() == before and run_sql("SELECT count(*) FROM schema_migrations")[0][0] == 1
    assert target(None, "--allow-data-change", "0002")[0] == 0


def test_second_file_is_not_blamed_for_first(target):
    files = {"0002_change.sql": "UPDATE company01t SET amount = 9;", "0003_add.sql": "ALTER TABLE company01t ADD COLUMN x int;"}
    code, out = target(files, "--allow-data-change", "0002")
    assert code == 0 and out.count("기존 자료 변경 -") == 1


def test_empty_table_cleanup_needs_no_row_approval(target):
    code, out = target({"0002_empty.sql": "ALTER TABLE empty01t DROP memo;"})
    assert code == 0, out


def test_failure_and_inner_commit_leave_data(target):
    before = rows()
    assert target({"0002_bad.sql": "DELETE FROM child01t; SELECT * FROM no_such;"}, "--allow-data-change", "0002")[0] == 1
    assert rows() == before
    assert target({"0002_bad.sql": "BEGIN; CREATE TABLE z (id int); COMMIT;"})[0] == 1
    assert run_sql("SELECT to_regclass('z')")[0][0] is None


def test_stops_when_history_or_file_is_missing(target):
    (Path(target.dir) / "0001_start.sql").rename(Path(target.dir) / "0001_other.sql")
    code, out = target(None, "--check")
    assert code == 1 and "0001_start" in out
    run_sql("DROP TABLE schema_migrations")
    for options in ([], ["--check"]):
        code, out = target(None, *options)
        assert code == 1 and "적용 기록" in out


def test_development_on_local_db_only_reports(target, monkeypatch):
    monkeypatch.setattr(migrate, "APP_ENV", "development")
    code, out = target({"0002_delete.sql": "DELETE FROM child01t;"})
    assert code == 0 and "0002_delete.sql" in out and rows()[1] == 0


def test_marked_production_db_is_protected_even_through_localhost(target, monkeypatch):
    """SSH 터널로 운영 DB 에 붙으면 localhost 로 보인다 → DB 에 붙인 운영 표시로 구분한다."""
    run_sql(f"ALTER DATABASE \"{SCRATCH}\" SET mosco.protected = 'on'", "postgres")
    monkeypatch.setattr(migrate, "APP_ENV", "development")
    before = rows()
    assert target({"0002_delete.sql": "DELETE FROM child01t;"})[0] == 4
    assert rows() == before
