"""Mosco DB migration runner.

Applies backend/sql/migrations/NNNN_description.sql files in filename order and
records each one in the table ``schema_migrations``.

    python scripts/migrate.py --status          # list applied / pending files
    python scripts/migrate.py --dry-run         # show what would run, change nothing
    python scripts/migrate.py                   # apply all pending files
    python scripts/migrate.py --check           # exit code 3 if anything is pending
    python scripts/migrate.py --mark-applied 0003_x   # record without running (already applied by hand)
    python scripts/migrate.py --allow-data-change 0049   # approve a file that deletes / changes existing data

Connection settings come from config.DB_CONFIG (backend/.env / environment);
--host/--port/--db-name/--user override them. The password is taken from
config (DB_PASSWORD) or the PGPASSWORD environment variable, never from the
command line, so it does not show up in process lists or shell history.

File rules
- Normal files run inside ONE transaction together with their
  schema_migrations row: either everything is applied or nothing is.
- Files whose FIRST line contains ``-- migrate:no-transaction`` run in
  autocommit mode, statement by statement (needed for CREATE INDEX
  CONCURRENTLY). Statements are split on ``;`` at the end of a line, so such
  files must not contain $$ function bodies. Write them idempotently
  (IF NOT EXISTS ...): if one statement fails, the earlier ones stay applied
  and the file is NOT recorded, so it can be fixed and re-run.
- Every session uses ``SET lock_timeout = '5s'`` (change with
  --lock-timeout) so a migration waits at most 5 seconds for a busy table
  instead of blocking the whole ERP behind it.
- The SHA-256 checksum of each applied file is stored. If an applied file is
  edited later, the runner stops with an error: add a new file instead.
  Line endings do not count as an edit: the checksum is taken with LF line
  endings, and older CRLF / raw-byte checksums are still accepted.

운영 데이터 보호 (12/08, scripts/migration_guard.py)
- 기존 자료를 지우거나 바꾸는 파일(DELETE · UPDATE · DROP · TRUNCATE ...)은 --allow-data-change 로 그 파일 번호를
  적어야 적용된다. 하나라도 승인이 없으면 아무 파일도 적용하지 않고 종료코드 4 로 멈춘다 (--check 도 같다).
- 일반 파일은 확정 직전에 실제로 바뀐 행 · 칸 · 테이블을 다시 확인하고, 승인되지 않은 변경이 있으면 모두 취소한다.
- 적용 기록이 없는데 자료가 있는 DB, DB에는 적용됐는데 코드에 파일이 없는 경우도 멈춘다.
- 개발 PC(APP_ENV 가 production 이 아니고 DB 가 localhost)에서는 알려 주기만 하고 그대로 적용한다.
  단, 운영 표시(mosco.protected = on, ops/db_restore.sh 가 붙임)가 있는 DB 는 SSH 터널처럼 localhost 로 보여도 보호한다.
"""
import argparse
import hashlib
import os
import re
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import psycopg2  # noqa: E402

from config import APP_ENV, DB_CONFIG  # noqa: E402
from scripts.migration_guard import Snapshot, ends_transaction, scan_sql  # noqa: E402

DEFAULT_DIR = BACKEND_DIR / "sql" / "migrations"
FILE_PATTERN = re.compile(r"^\d{4}_[A-Za-z0-9_\-]+\.sql$")
NO_TRANSACTION_MARK = "-- migrate:no-transaction"
# Any constant works; it only has to be the same for every runner instance.
ADVISORY_LOCK_KEY = 74_210_001
EXIT_PENDING = 3
EXIT_NEEDS_APPROVAL = 4
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    varchar(255) PRIMARY KEY,
    checksum   varchar(64)  NOT NULL,
    applied_at timestamptz  NOT NULL DEFAULT now()
)
"""


class MigrationError(Exception):
    pass


class ApprovalError(MigrationError):
    """승인되지 않은 파일이 기존 자료를 바꿨다 (확정 전에 취소됨)."""


class Migration:
    def __init__(self, path: Path):
        self.path = path
        self.version = path.stem
        raw = path.read_bytes()
        # 줄 끝(Windows CRLF / 리눅스 LF)은 내용 변경으로 보지 않는다 (12/06).
        # git 은 리눅스 형식으로 보관하고 Windows 에서 받으면 CRLF 로 바뀌므로, 같은 파일이 PC 마다 다른 값이 되면 안 된다.
        # 새로 기록하는 값은 리눅스 형식 기준. 예전에 Windows 형식 · 원본 그대로 기록된 값도 같은 파일로 인정한다.
        lf = raw.replace(b"\r\n", b"\n")
        self.checksum = hashlib.sha256(lf).hexdigest()
        self.accepted_checksums = {
            self.checksum,
            hashlib.sha256(lf.replace(b"\n", b"\r\n")).hexdigest(),
            hashlib.sha256(raw).hexdigest(),
        }
        self.text = raw.decode("utf-8-sig")
        first_line = self.text.splitlines()[0] if self.text else ""
        self.no_transaction = NO_TRANSACTION_MARK in first_line
        self.data_changes = scan_sql(self.text)


def load_migrations(directory: Path) -> list:
    if not directory.is_dir():
        raise MigrationError(f"Migration folder not found: {directory}")
    migrations = []
    for path in sorted(directory.glob("*.sql"), key=lambda p: p.name):
        if not FILE_PATTERN.match(path.name):
            print(f"  [skip] {path.name}: name must look like NNNN_description.sql")
            continue
        migrations.append(Migration(path))
    versions = [m.version[:4] for m in migrations]
    duplicates = sorted({v for v in versions if versions.count(v) > 1})
    if duplicates:
        raise MigrationError("Duplicate migration numbers: " + ", ".join(duplicates))
    return migrations


def split_statements(sql_text: str) -> list:
    """Split a no-transaction file on ';' at line ends (no $$ bodies allowed)."""
    statements, current = [], []
    for line in sql_text.splitlines():
        current.append(line)
        stripped = line.strip()
        if stripped.endswith(";") and not stripped.startswith("--"):
            statements.append("\n".join(current))
            current = []
    if current:
        statements.append("\n".join(current))

    def has_code(statement: str) -> bool:
        return any(l.strip() and not l.strip().startswith("--") for l in statement.splitlines())

    return [s.strip() for s in statements if has_code(s)]


def connect(args):
    settings = dict(DB_CONFIG)
    for key, value in (("host", args.host), ("port", args.port), ("database", args.db_name), ("user", args.user)):
        if value:
            settings[key] = value
    password = settings.get("password") or os.getenv("PGPASSWORD", "")
    print(f"Database: {settings['user']}@{settings['host']}:{settings['port']}/{settings['database']}")
    return psycopg2.connect(
        host=settings["host"],
        port=settings["port"],
        dbname=settings["database"],
        user=settings["user"],
        password=password,
        connect_timeout=10,
        application_name="mosco-migrate",
        options="-c TimeZone=Asia/Seoul",   # 앱(db.py)과 같은 한국 시간 (마이그레이션의 now() · 날짜 계산)
    )


def table_exists(connection) -> bool:
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL")
        return bool(cursor.fetchone()[0])


def applied_versions(connection) -> dict:
    if not table_exists(connection):
        return {}
    with connection.cursor() as cursor:
        cursor.execute("SELECT version, checksum, applied_at FROM schema_migrations ORDER BY version")
        return {row[0]: (row[1], row[2]) for row in cursor.fetchall()}


def set_session_limits(cursor, lock_timeout: str) -> None:
    cursor.execute("SET lock_timeout = %s", (lock_timeout,))
    # Migrations may legitimately run long (big UPDATE / index build).
    cursor.execute("SET statement_timeout = 0")


def apply_transactional(connection, migration: Migration, lock_timeout: str, approved: bool) -> None:
    connection.autocommit = False
    try:
        with connection.cursor() as cursor:
            set_session_limits(cursor, lock_timeout)
            before = Snapshot(cursor)
            cursor.execute(migration.text)
            # 지연 검사(DEFERRABLE 트리거 · FK)까지 지금 돌려서 그 결과도 함께 확인한다
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            changes = before.changes(cursor)
            for change in changes:
                print(f"    기존 자료 변경 - {change}")
            if changes and not approved:
                raise ApprovalError("승인되지 않은 기존 자료 변경이 있어 이 파일을 취소했습니다. "
                                    f"내용이 맞으면 --allow-data-change {migration.version[:4]} 을 붙여 다시 실행하세요.")
            cursor.execute(
                "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                (migration.version, migration.checksum),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def apply_no_transaction(connection, migration: Migration, lock_timeout: str) -> None:
    if "$$" in migration.text:
        raise MigrationError(f"{migration.path.name}: no-transaction files must not contain $$ bodies")
    connection.autocommit = True
    statements = split_statements(migration.text)
    with connection.cursor() as cursor:
        set_session_limits(cursor, lock_timeout)
        for index, statement in enumerate(statements, start=1):
            print(f"    statement {index}/{len(statements)}")
            cursor.execute(statement)
        cursor.execute(
            "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
            (migration.version, migration.checksum),
        )


def ensure_table(connection) -> None:
    connection.autocommit = True
    with connection.cursor() as cursor:
        cursor.execute(CREATE_TABLE_SQL)


# 서버 고유 번호 + DB 번호: 백업한 DB와 마이그레이션할 DB가 같은지 비교하는 값 (ops/mosco_lib.sh 와 같은 SQL)
IDENTITY_SQL = ("SELECT (SELECT system_identifier FROM pg_control_system()) || '-' || oid "
                "FROM pg_database WHERE datname = current_database()")


def has_data_without_history(connection) -> bool:
    if applied_versions(connection):
        return False
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regclass('public.company01t') IS NOT NULL")
        if not cursor.fetchone()[0]:
            return False
        cursor.execute("SELECT EXISTS (SELECT 1 FROM public.company01t)")
        return bool(cursor.fetchone()[0])


def report_data_changes(pending: list, is_approved) -> bool:
    """기존 자료를 지우거나 바꾸는 대기 파일을 보여 준다. 모두 승인됐으면 True."""
    waiting = []
    for m in pending:
        if not m.data_changes:
            continue
        approved = is_approved(m)
        print(f"  [기존 자료 변경{'' if approved else ' - 승인 필요'}] {m.path.name}")
        for number, line in m.data_changes:
            print(f"      {number}번째 줄: {line}")
        if not approved:
            waiting.append(m.version[:4])
    if waiting:
        print("기존 자료를 지우거나 바꾸는 파일이 있어 멈췄습니다. 위 문장을 확인하고, 맞으면 파일 번호를 적어 승인하세요: "
              + ",".join(waiting))
    return not waiting


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Apply pending Mosco SQL migrations.")
    parser.add_argument("--dir", default=str(DEFAULT_DIR), help="migration folder (default: backend/sql/migrations)")
    parser.add_argument("--host")
    parser.add_argument("--port")
    parser.add_argument("--db-name")
    parser.add_argument("--user")
    parser.add_argument("--lock-timeout", default="5s", help="lock_timeout for migration sessions (default 5s)")
    parser.add_argument("--allow-data-change", metavar="NNNN", action="append", default=[],
                        help="approve a pending file that deletes / changes existing data (comma separated or repeated)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true", help="list applied and pending migrations")
    mode.add_argument("--dry-run", action="store_true", help="show pending migrations without applying")
    mode.add_argument("--check", action="store_true", help="exit 3 if migrations are pending")
    mode.add_argument("--identity", action="store_true", help="print which database this is (used by deploy.sh)")
    mode.add_argument("--mark-applied", metavar="VERSION", action="append",
                      help="record VERSION as applied without running it (repeatable)")
    args = parser.parse_args(argv)

    try:
        migrations = load_migrations(Path(args.dir).resolve())
        connection = connect(args)
        connection.autocommit = True   # 파일을 적용할 때만 트랜잭션을 연다 (apply_transactional)
    except (MigrationError, psycopg2.Error) as error:
        print(f"ERROR: {error}")
        return 1

    try:
        if args.identity:
            with connection.cursor() as cursor:
                cursor.execute(IDENTITY_SQL)
                print(f"IDENTITY={cursor.fetchone()[0]}")
            return 0

        with connection.cursor() as cursor:
            cursor.execute("SELECT current_setting('mosco.protected', true)")
            marked = cursor.fetchone()[0] == "on"
        protected = marked or APP_ENV != "development" or connection.info.host not in LOCAL_HOSTS
        if protected and not (args.status or args.mark_applied) and has_data_without_history(connection):
            print("ERROR: 자료가 있는 DB인데 적용 기록(schema_migrations)이 없습니다. 다른 DB에 연결했거나 복원이 덜 된 상태일 수 있어 멈췄습니다.")
            return 1

        read_only = args.status or args.dry_run or args.check
        if not read_only:
            ensure_table(connection)
            connection.autocommit = True
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_try_advisory_lock(%s)", (ADVISORY_LOCK_KEY,))
                if not cursor.fetchone()[0]:
                    print("ERROR: another migration run is in progress")
                    return 1

        applied = applied_versions(connection)
        by_version = {m.version: m for m in migrations}

        changed = [m for m in migrations if m.version in applied and applied[m.version][0] not in m.accepted_checksums]
        if changed:
            for m in changed:
                print(f"ERROR: {m.path.name} was changed after it was applied (checksum mismatch). "
                      "Do not edit applied migrations; add a new file instead.")
            return 1

        pending = [m for m in migrations if m.version not in applied]
        unknown = sorted(v for v in applied if v not in by_version)

        if unknown and protected and not args.status:
            print("ERROR: DB에는 적용됐는데 코드에 없는 파일이 있습니다: " + ", ".join(unknown))
            print("  커밋 · 푸시가 빠졌거나 예전 코드입니다. 파일을 커밋해 받은 뒤 다시 실행하세요.")
            return 1

        for m in pending:
            if not m.no_transaction and ends_transaction(m.text):
                print(f"ERROR: {m.path.name}: 파일 안에 COMMIT · ROLLBACK 을 쓰면 실패했을 때 취소되지 않습니다. 그 줄을 빼세요.")
                return 1

        approvals = {Path(v.strip()).stem for value in args.allow_data_change for v in value.split(",") if v.strip()}
        wrong = sorted(a for a in approvals if not any(a in (m.version, m.version[:4]) for m in migrations))
        if wrong:
            print("ERROR: --allow-data-change 에 없는 번호입니다: " + ", ".join(wrong))
            return 1

        def is_approved(m: Migration) -> bool:
            return not protected or m.version in approvals or m.version[:4] in approvals

        if args.status:
            for m in migrations:
                if m.version in applied:
                    print(f"  [applied {applied[m.version][1]:%Y-%m-%d %H:%M}] {m.path.name}")
                else:
                    flag = " (no-transaction)" if m.no_transaction else ""
                    print(f"  [pending] {m.path.name}{flag}")
            for v in unknown:
                print(f"  [applied, file missing] {v}")
            print(f"{len(applied)} applied, {len(pending)} pending")
            return 0

        if args.check:
            print(f"{len(pending)} pending migration(s)")
            for m in pending:
                print(f"  - {m.path.name}")
            if not report_data_changes(pending, is_approved):
                return EXIT_NEEDS_APPROVAL
            return EXIT_PENDING if pending else 0

        if args.mark_applied:
            for version in args.mark_applied:
                version = Path(version).stem
                if version not in by_version:
                    print(f"ERROR: no migration file named {version}.sql")
                    return 1
                if version in applied:
                    print(f"  already recorded: {version}")
                    continue
                with connection.cursor() as cursor:
                    cursor.execute(
                        "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                        (version, by_version[version].checksum),
                    )
                print(f"  recorded without running: {version}")
            return 0

        if not pending:
            print("Nothing to apply: database is up to date.")
            return 0

        if not report_data_changes(pending, is_approved) and not args.dry_run:
            print("Nothing was applied.")
            return EXIT_NEEDS_APPROVAL

        for m in pending:
            kind = "no-transaction" if m.no_transaction else "transaction"
            if args.dry_run:
                print(f"  would apply ({kind}): {m.path.name}")
                continue
            print(f"  applying ({kind}): {m.path.name}")
            try:
                if m.no_transaction:
                    apply_no_transaction(connection, m, args.lock_timeout)
                else:
                    apply_transactional(connection, m, args.lock_timeout, is_approved(m))
            except (psycopg2.Error, MigrationError) as error:
                print(f"ERROR in {m.path.name}: {error}".rstrip())
                if m.no_transaction:
                    print("  Note: statements before the failing one stay applied (no transaction).")
                else:
                    print("  Rolled back: nothing from this file was applied.")
                return EXIT_NEEDS_APPROVAL if isinstance(error, ApprovalError) else 1
        if args.dry_run:
            print(f"{len(pending)} migration(s) would be applied (dry run, nothing changed).")
        else:
            print(f"Applied {len(pending)} migration(s).")
        return 0
    finally:
        connection.close()


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    sys.exit(main())
