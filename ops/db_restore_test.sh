#!/usr/bin/env bash
# 복원 시험: 백업이 정말 복원되는지 임시 DB 에 넣어 보고 지운다 (매월 자동 실행). 운영 DB 는 읽기만 한다.
#   sudo bash ops/db_restore_test.sh [백업파일]      # 파일을 안 적으면 가장 최근 백업
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/mosco_lib.sh"
umask 077
use_db_admin

CREATED_DB=""
work="$(mktemp -d)"
dump="${1:-$(find "$BACKUP_DIR" -maxdepth 1 -type f -name "${DB_NAME}_????????_??????.dump" | sort | tail -1)}"
log() {
  local line
  line="$(date '+%F %T') [$1] $2"
  echo "$line"
  echo "$line" >> "$BACKUP_DIR/restore_test.log" || true
}
on_exit() {
  local code=$?
  rm -rf -- "$work"
  if [ -n "$CREATED_DB" ]; then as_admin dropdb --if-exists "$CREATED_DB" || echo "임시 DB $CREATED_DB 를 직접 지워 주세요." >&2; fi
  if [ "$code" != 0 ]; then log FAIL "복원 시험 실패: ${dump:-백업 파일 없음}"; fi
}
trap on_exit EXIT

if [ ! -r "$dump" ]; then die "백업 파일이 없습니다: ${dump:-$BACKUP_DIR}"; fi

restore_into_new_db "$dump" "${DB_NAME}_restore_check_$(date +%Y%m%d%H%M%S)"
admin_sql "$CREATED_DB" "$ROW_COUNT_SQL" | LC_ALL=C sort -t '|' -k 1,1 > "$work/restored"
[ -s "$work/restored" ] || die "복원한 DB 에 테이블이 없습니다."
admin_sql "$DB_NAME" "$ROW_COUNT_SQL" | LC_ALL=C sort -t '|' -k 1,1 > "$work/live"

echo "백업 이후 달라진 테이블 (백업 행수 / 지금 행수, 그동안 입력한 만큼 다른 것이 정상):"
LC_ALL=C join -t '|' -a 1 -a 2 -e 없음 -o 0,1.2,2.2 "$work/restored" "$work/live" | awk -F '|' '$2 != $3 { print "  " $1 ": " $2 " / " $3 }'
log OK "$(basename "$dump"): 테이블 $(wc -l < "$work/restored")개, 행 $(awk -F '|' '{ n += $2 } END { print n }' "$work/restored")개, $(admin_sql "$CREATED_DB" "$OBJECT_COUNT_SQL")"
