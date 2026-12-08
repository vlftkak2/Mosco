#!/usr/bin/env bash
# Mosco DB 백업 (리눅스 서버). 매일 새벽 자동 실행되고, deploy.sh --migrate 가 적용 직전에도 부른다.
#   bash ops/db_backup.sh
# 설정: /etc/mosco-backup.conf (ops/setup_schedule.sh 가 만든다), 기록: <백업 폴더>/backup.log
# 종료코드: 0 성공 / 1 실패 / 2 서버 안 백업은 성공, 외부(S3) 복사만 실패
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/mosco_lib.sh"
umask 077   # 백업에는 전체 자료가 들어 있으므로 실행 계정만 읽게 한다

partial=""
log() {
  local line
  line="$(date '+%F %T') [$1] $2"
  echo "$line"
  if [ -d "$BACKUP_DIR" ]; then echo "$line" >> "$BACKUP_DIR/backup.log" || true; fi
}
on_exit() {
  local code=$?
  if [ -n "$partial" ]; then rm -f -- "$partial"; fi
  if [ "$code" != 0 ] && [ "$code" != 2 ]; then
    log FAIL "백업 실패 (종료코드 $code)"
    exit 1
  fi
}
trap on_exit EXIT

[[ "$RETENTION_DAYS" =~ ^[1-9][0-9]*$ && "$S3_RETENTION_DAYS" =~ ^[1-9][0-9]*$ ]] || die "보관 일수 설정이 잘못됐습니다: $CONF_FILE"
load_db_settings
mkdir -p "$BACKUP_DIR"
[ -w "$BACKUP_DIR" ] || die "$BACKUP_DIR 에 쓸 수 없습니다."
exec 9> "$BACKUP_DIR/.lock"
flock -w 1800 9 || die "다른 백업이 30분 넘게 끝나지 않았습니다."

started=$SECONDS
target="$BACKUP_DIR/${DB_NAME}_$(date +%Y%m%d_%H%M%S).dump"
[ ! -e "$target" ] || die "같은 이름의 백업이 이미 있습니다: $target"
partial="$target.partial"
pg_dump -Fc --no-password -d "$DB_NAME" -f "$partial" || exit 1
# 파일을 끝까지 읽어 손상 · 잘림이 없는지 확인 (목차만 보면 뒤가 잘린 파일을 놓친다)
pg_restore -f /dev/null "$partial" || exit 1
sync "$partial"
mv -- "$partial" "$target"
partial=""

offsite="외부 복사 없음"
result=0
if [ -n "$S3_URI" ]; then
  if aws s3 cp --only-show-errors "$target" "${S3_URI%/}/$(basename "$target")"; then
    offsite="외부 복사 완료"
    # 오래된 외부 백업 정리: 이름이 정확히 이 DB 의 백업이고 날짜가 지난 것만
    limit="$(date -d "-$S3_RETENTION_DAYS days" +%Y%m%d)"
    { aws s3 ls "${S3_URI%/}/" || true; } | awk '{print $4}' | while read -r name; do
      if [[ "$name" =~ ^${DB_NAME}_([0-9]{8})_[0-9]{6}\.dump$ ]] && [ "${BASH_REMATCH[1]}" -lt "$limit" ]; then
        aws s3 rm --only-show-errors "${S3_URI%/}/$name" || true
      fi
    done
  else
    offsite="외부 복사 실패"
    result=2
  fi
fi

removed="$(find "$BACKUP_DIR" -maxdepth 1 -type f -name "${DB_NAME}_????????_??????.dump" -mtime "+$RETENTION_DAYS" -print -delete | wc -l)"
find "$BACKUP_DIR" -maxdepth 1 -type f -name "${DB_NAME}_????????_??????.dump.partial" -mtime +1 -delete
status=OK
if [ "$result" != 0 ]; then status=WARN; fi
log "$status" "$DB_NAME -> $target ($(du -h "$target" | cut -f1), $((SECONDS - started))초, 오래된 백업 ${removed}개 삭제, $offsite)"
exit "$result"
