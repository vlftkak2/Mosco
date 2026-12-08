#!/usr/bin/env bash
# 백업 복원 (처음 서버에 DB 를 넣을 때 · 장애 때). 항상 새 DB 에 복원하고, 기존 DB 는 덮어쓰거나 지우지 않는다.
#   sudo bash ops/db_restore.sh 파일.dump            # 새 이름의 DB 로 복원만 (운영 DB 는 그대로)
#   sudo bash ops/db_restore.sh 파일.dump --swap     # 복원한 DB 로 운영을 바꾼다. 쓰던 DB 는 <이름>_old_<시각> 으로 남는다
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/mosco_lib.sh"

dump="${1:-}"
mode="${2:-}"
if [ ! -f "$dump" ] || { [ -n "$mode" ] && [ "$mode" != --swap ]; }; then die "사용법: sudo bash ops/db_restore.sh 파일.dump [--swap]"; fi
dump="$(realpath "$dump")"
use_db_admin
cd "$REPO_DIR"

stamp="$(date +%Y%m%d_%H%M%S)"
new="${DB_NAME}_restored_$stamp"
old="${DB_NAME}_old_$stamp"
CREATED_DB=""
stopped=()
on_exit() {
  local code=$?
  if [ "$code" = 0 ]; then return; fi
  if [ -n "$CREATED_DB" ]; then as_admin dropdb --if-exists "$CREATED_DB" || true; fi
  if [ "${#stopped[@]}" -gt 0 ]; then docker start "${stopped[@]}" > /dev/null || echo "서비스를 다시 켜지 못했습니다: docker compose up -d --no-build" >&2; fi
  echo "복원하지 못했습니다. 운영 DB '$DB_NAME' 은 바뀌지 않았습니다." >&2
}
trap on_exit EXIT

pg_restore -f /dev/null "$dump" || die "백업 파일이 손상됐습니다: $dump"
echo "새 DB '$new' 에 복원합니다..."
restore_into_new_db "$dump" "$new"
as_admin psql -X -q -v ON_ERROR_STOP=1 -d "$new" < ops/postgres_settings.sql > /dev/null
# 운영 표시: 어디서 접속하든(SSH 터널로 localhost 처럼 보여도) migrate.py 의 자료 보호가 켜진다
admin_sql postgres "ALTER DATABASE \"$new\" SET mosco.protected = 'on'"
echo "복원 완료: $(admin_sql "$new" "$ROW_COUNT_SQL" | awk -F '|' '{ n += $2 } END { print "테이블 " NR "개, 행 " n "개" }'), $(admin_sql "$new" "$OBJECT_COUNT_SQL")"

if [ "$mode" != --swap ]; then
  echo "운영 DB '$DB_NAME' 은 그대로입니다. 복원한 DB 이름: $new"
  exit 0
fi

live=""
if db_exists "$DB_NAME"; then
  live=1
  echo
  echo "운영 DB '$DB_NAME' 을 이 백업으로 바꿉니다. 백업 이후에 입력한 자료는 화면에서 보이지 않게 됩니다."
  echo "(쓰던 DB 는 '$old' 로 남습니다)"
  read -r -p "계속하려면 DB 이름($DB_NAME)을 입력하세요: " answer || true
  [ "${answer:-}" = "$DB_NAME" ] || die "입력한 이름이 다릅니다."
  mapfile -t stopped < <(docker compose ps -q --status running backend nginx)
  if [ "${#stopped[@]}" -gt 0 ]; then docker stop "${stopped[@]}" > /dev/null; fi
fi

# 두 이름을 한 트랜잭션에서 바꾼다: 중간에 실패하면 둘 다 원래대로
{
  echo "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('$DB_NAME', '$new') AND pid <> pg_backend_pid();"
  echo "BEGIN;"
  if [ -n "$live" ]; then echo "ALTER DATABASE \"$DB_NAME\" RENAME TO \"$old\";"; fi
  echo "ALTER DATABASE \"$new\" RENAME TO \"$DB_NAME\";"
  echo "COMMIT;"
} | as_admin psql -X -q -v ON_ERROR_STOP=1 -d postgres > /dev/null
trap - EXIT

echo "교체 완료: '$DB_NAME' 이 복원한 DB 입니다.${live:+ 쓰던 DB 는 '$old' 로 남아 있습니다.}"
if [ "${#stopped[@]}" -gt 0 ]; then
  docker start "${stopped[@]}" > /dev/null
  echo "서비스를 다시 켰습니다. 화면을 확인하세요."
fi
echo "백업이 지금 코드보다 예전 것이면 bash deploy.sh --skip-pull --migrate 로 DB 구조를 맞추세요."
