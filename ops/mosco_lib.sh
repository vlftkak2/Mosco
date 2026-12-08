# 리눅스 운영 스크립트 공통 함수 (deploy.sh · ops/db_*.sh 가 source 로 사용). 비밀번호는 화면과 기록에 남기지 않는다.
# shellcheck shell=bash
export TZ=Asia/Seoul

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$REPO_DIR/backend/.env"

# 서버별 백업 설정 (ops/setup_schedule.sh 가 만든다)
BACKUP_DIR=/var/backups/mosco
RETENTION_DAYS=30
S3_URI=
S3_RETENTION_DAYS=90
CONF_FILE=/etc/mosco-backup.conf
# shellcheck disable=SC1090
if [ -f "$CONF_FILE" ]; then . "$CONF_FILE"; fi

die() { echo "중단: $*" >&2; exit 1; }

# backend/.env 값 읽기: backend/config.py 와 같은 규칙 (처음 나온 값, 앞뒤 공백 · 따옴표 제거)
env_value() {
  awk -v key="$1" '
    { sub(/\r$/, ""); sub(/^[ \t]+/, ""); sub(/[ \t]+$/, "") }
    /^#/ || !index($0, "=") { next }
    { i = index($0, "="); k = substr($0, 1, i - 1); sub(/[ \t]+$/, "", k) }
    k == key { v = substr($0, i + 1); sub(/^[ \t]+/, "", v); gsub(/^"+|"+$/, "", v); gsub(/^\047+|\047+$/, "", v); print v; exit }
  ' "$ENV_FILE"
}

load_db_settings() {
  [ -r "$ENV_FILE" ] || die "$ENV_FILE 을 읽을 수 없습니다."
  DB_HOST="$(env_value DB_HOST)"; DB_PORT="$(env_value DB_PORT)"; DB_NAME="$(env_value DB_NAME)"
  DB_USER="$(env_value DB_USER)"; DB_PASSWORD="$(env_value DB_PASSWORD)"
  DB_PORT="${DB_PORT:-5432}"
  local name
  for name in DB_HOST DB_NAME DB_USER DB_PASSWORD; do
    [ -n "${!name}" ] || die "backend/.env 의 $name 값이 비어 있습니다."
  done
  for name in DB_NAME DB_USER; do
    [[ "${!name}" =~ ^[A-Za-z0-9_]+$ ]] || die "$name 은 영문 · 숫자 · 밑줄만 쓸 수 있습니다."
  done
  # 컨테이너용 주소는 서버(호스트)에서는 localhost
  if [ "$DB_HOST" = host.docker.internal ]; then DB_HOST=localhost; fi
  export PGHOST="$DB_HOST" PGPORT="$DB_PORT" PGUSER="$DB_USER" PGPASSWORD="$DB_PASSWORD" PGCLIENTENCODING=UTF8 PGCONNECT_TIMEOUT=10
  # 설치된 것 중 가장 새 PostgreSQL 도구 (pg_dump 는 DB 서버보다 낮은 버전이면 실패한다)
  local bin
  bin="$(find /usr/lib/postgresql -mindepth 2 -maxdepth 2 -name bin 2>/dev/null | sort -V | tail -1 || true)"
  if [ -n "$bin" ]; then PATH="$bin:$PATH"; fi
  command -v pg_dump >/dev/null || die "pg_dump 가 없습니다. postgresql-client 를 설치하세요."
}

# 서버 안의 DB 를 관리자(postgres)로 다룬다: 새 DB 만들기 · 이름 바꾸기는 앱 계정 권한으로 할 수 없다
use_db_admin() {
  [ "$(id -u)" = 0 ] || die "sudo 로 실행하세요: sudo bash $0 ..."
  load_db_settings
  case "$DB_HOST" in
    localhost|127.0.0.1|::1) ;;
    *) die "이 스크립트는 DB 가 이 서버에 설치된 경우에만 씁니다 (DB_HOST=$DB_HOST)." ;;
  esac
  unset PGHOST PGUSER PGPASSWORD
}
as_admin() { (cd / && runuser -u postgres -- env PATH="$PATH" PGPORT="$PGPORT" PGCLIENTENCODING=UTF8 "$@"); }
admin_sql() { as_admin psql -X -q -At -v ON_ERROR_STOP=1 -d "$1" -c "$2" < /dev/null; }
db_exists() {
  local count
  count="$(admin_sql postgres "SELECT count(*) FROM pg_database WHERE datname = '$1'")" || die "DB 목록을 읽지 못했습니다."
  [ "$count" = 1 ]
}

# 어느 DB 인지 나타내는 값 (backend/scripts/migrate.py --identity 와 같은 SQL)
db_identity() {
  psql -X -q -At --no-password -v ON_ERROR_STOP=1 -d "$DB_NAME" -c \
    "SELECT (SELECT system_identifier FROM pg_control_system()) || '-' || oid FROM pg_database WHERE datname = current_database()"
}

# 테이블마다 실제 행 수: "테이블|행수"
ROW_COUNT_SQL="SELECT table_name || '|' || (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM %I.%I', table_schema, table_name), false, true, '')))[1]::text
FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name"
OBJECT_COUNT_SQL="SELECT format('함수 %s개, 트리거 %s개, 인덱스 %s개',
  (SELECT count(*) FROM pg_proc WHERE pronamespace = 'public'::regnamespace),
  (SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal),
  (SELECT count(*) FROM pg_indexes WHERE schemaname = 'public'))"

# 새 DB 를 만들어 백업을 복원한다. 이미 있는 이름이면 거부하므로 기존 DB 를 덮어쓸 수 없다.
restore_into_new_db() {
  local dump="$1" name="$2"
  if db_exists "$name"; then die "DB '$name' 이 이미 있습니다. 기존 DB 에는 복원하지 않습니다."; fi
  [ "$(admin_sql postgres "SELECT count(*) FROM pg_roles WHERE rolname = '$DB_USER'")" = 1 ] || die "DB 계정 '$DB_USER' 이 없습니다. 먼저 계정을 만드세요."
  as_admin createdb -T template0 -E UTF8 -O "$DB_USER" "$name"
  CREATED_DB="$name"
  as_admin pg_restore --no-owner --no-privileges --role="$DB_USER" --exit-on-error -d "$name" < "$dump"
}
