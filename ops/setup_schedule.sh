#!/usr/bin/env bash
# 자동 백업 · 점검 등록 (Ubuntu 서버에서 한 번 실행, 설정을 바꿔 다시 실행해도 안전). 시각은 서버 시간대와 상관없이 한국 시간.
#   sudo bash ops/setup_schedule.sh --s3 s3://버킷이름/mosco     # 서버 밖(S3 · Lightsail 버킷)에도 백업 보관
#   sudo bash ops/setup_schedule.sh --no-s3                     # 서버 안에만 (서버가 고장 나면 백업도 잃는다)
set -euo pipefail

fail() { echo "중단: $*" >&2; exit 1; }
[ "$(id -u)" = 0 ] || fail "sudo 로 실행하세요."
case "${1:-}" in
  --s3)
    s3="${2:-}"
    [[ "$s3" =~ ^s3://[A-Za-z0-9.-]+(/[A-Za-z0-9._/-]*)?$ ]] || fail "S3 주소 예: s3://버킷이름/mosco"
    ;;
  --no-s3) s3="" ;;
  *) fail "사용법: sudo bash ops/setup_schedule.sh --s3 s3://버킷이름/mosco   (또는 --no-s3)" ;;
esac

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ "$REPO" =~ ^[A-Za-z0-9._/-]+$ ]] || fail "저장소 경로에 공백이나 특수문자가 없어야 합니다: $REPO"
OWNER="$(stat -c %U "$REPO")"       # 백업 · 점검은 저장소 주인 계정으로 실행 (deploy.sh 와 같은 계정)
DIR=/var/backups/mosco
export PATH="$PATH:/usr/local/bin:/snap/bin"

if [ -n "$s3" ]; then
  command -v aws > /dev/null || fail "aws 명령이 없습니다. 먼저 설치하세요: sudo snap install aws-cli --classic"
  echo "mosco backup test" | runuser -l "$OWNER" -c "PATH=\$PATH:/usr/local/bin:/snap/bin aws s3 cp --only-show-errors - '${s3%/}/connection-test.txt'" \
    || fail "버킷에 저장하지 못했습니다. 버킷 이름과 권한을 확인하세요: $s3"
fi

install -d -m 700 -o "$OWNER" "$DIR"
cat > /etc/mosco-backup.conf <<CONF
# ops/setup_schedule.sh 가 만든 백업 설정
BACKUP_DIR=$DIR
RETENTION_DAYS=30
S3_URI=$s3
S3_RETENTION_DAYS=90
CONF
chmod 644 /etc/mosco-backup.conf

unit() {  # 이름, 설명, 실행 계정, 시각(한국), 명령
  cat > "/etc/systemd/system/mosco-$1.service" <<UNIT
[Unit]
Description=Mosco $2
After=network-online.target docker.service
Wants=network-online.target

[Service]
Type=oneshot
User=$3
WorkingDirectory=$REPO
Environment=PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin
ExecStart=$5
TimeoutStartSec=2h
UNIT
  cat > "/etc/systemd/system/mosco-$1.timer" <<UNIT
[Unit]
Description=Mosco $2 schedule

[Timer]
OnCalendar=$4 Asia/Seoul
Persistent=true

[Install]
WantedBy=timers.target
UNIT
}
unit backup       "DB backup"       "$OWNER" "*-*-* 02:30:00"  "/bin/bash $REPO/ops/db_backup.sh"
unit integrity    "data check"      "$OWNER" "*-*-* 03:30:00"  "/usr/bin/docker compose run --rm --no-deps -T backend python scripts/integrity_check.py"
unit restore-test "DB restore test" root     "*-*-01 04:30:00" "/bin/bash $REPO/ops/db_restore_test.sh"
# 기록 표 보관 기간 정리 (중복 저장 방지 키 30일 · 접속 기록 2년 · 변경 이력 5년, backend/.env 의 CLEANUP_*_DAYS 로 바꿈) — 안 하면 표가 끝없이 커진다
unit cleanup      "log cleanup"     "$OWNER" "Sun *-*-* 04:00:00" "/usr/bin/docker compose run --rm --no-deps -T backend python scripts/cleanup_logs.py"

echo "지금 한 번 백업해 봅니다..."
systemctl daemon-reload
if ! systemctl start mosco-backup.service; then
  journalctl -u mosco-backup.service -n 15 --no-pager -o cat || true
  fail "백업에 실패해 자동 실행을 등록하지 않았습니다. 위 내용을 확인하세요."
fi
tail -1 "$DIR/backup.log"
systemctl enable --now mosco-backup.timer mosco-integrity.timer mosco-restore-test.timer mosco-cleanup.timer
echo "등록 완료 (한국 시간): 매일 02:30 백업, 매일 03:30 데이터 점검, 매주 일요일 04:00 기록 정리, 매월 1일 04:30 복원 시험. 상태 보기: bash deploy.sh --status"
