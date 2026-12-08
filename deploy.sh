#!/usr/bin/env bash
# Mosco 배포 / 롤백 (리눅스 운영 서버, 저장소 폴더에서 실행). Windows 배포 PC 는 deploy.ps1.
#   bash deploy.sh                       최신 소스 받기 -> 이미지 빌드 -> DB 변경 확인 -> 컨테이너 교체
#   bash deploy.sh --migrate             대기 중인 DB 변경이 있으면 백업하고 적용한 뒤 배포
#   bash deploy.sh --migrate --allow-data-change 0049,0050
#                                        기존 자료를 지우거나 바꾸는 파일을 사람이 확인하고 번호로 승인
#   bash deploy.sh --rollback 1a2b3c4    빌드 없이 이전 버전 컨테이너로 (DB 는 되돌리지 않음)
#   bash deploy.sh --status              배포 기록 · 백업 · 자동 작업 상태
#   --skip-pull                          소스를 새로 받지 않음
# DB 를 바꾸기 전에는 반드시 백업하고, 백업에 실패하면 적용하지 않는다 (백업을 건너뛰는 옵션은 없다).
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/ops/mosco_lib.sh"

IMAGES=(mosco-backend mosco-frontend mosco-proxy)
KEEP_TAGS=5
HISTORY="$REPO_DIR/.deploy/history.txt"

record() { printf '%s\t%s\t%s\n' "$(date '+%F %T')" "$1" "$2" >> "$HISTORY"; }
has_images() {
  local image
  for image in "${IMAGES[@]}"; do docker image inspect "$image:$1" > /dev/null 2>&1 || return 1; done
}
run_migrate() { docker compose run --rm --no-deps -T backend python scripts/migrate.py "$@" < /dev/null; }

start_containers() {
  local tag="$1" image previous=""
  export IMAGE_TAG="$tag"
  if ! docker compose up --detach --no-build --remove-orphans --wait; then
    echo "컨테이너가 정상 상태가 되지 않았습니다. 최근 백엔드 로그:" >&2
    docker compose logs --tail 60 backend >&2 || true
    if [ -f "$HISTORY" ]; then previous="$(awk -F '\t' -v t="$tag" '$2 != t { p = $2 } END { print p }' "$HISTORY")"; fi
    if [ -n "$previous" ]; then echo "이전 버전으로 되돌리려면: bash deploy.sh --rollback $previous" >&2; fi
    exit 1
  fi
  for image in "${IMAGES[@]}"; do docker tag "$image:$tag" "$image:latest"; done
}

remove_old_images() {  # 최근에 배포한 KEEP_TAGS 개만 남긴다 (git 해시 태그만 정리, latest 는 그대로)
  local keep image tag
  keep=" $(awk -F '\t' '$3 == "deploy" { last[$2] = NR } END { for (t in last) print last[t], t }' "$HISTORY" | sort -rn | awk -v n="$KEEP_TAGS" 'NR <= n { printf "%s ", $2 }')"
  for image in "${IMAGES[@]}"; do
    for tag in $(docker images "$image" --format '{{.Tag}}'); do
      if [[ "$tag" =~ ^[0-9a-f]{7,40}$ && "$keep" != *" $tag "* ]]; then docker image rm "$image:$tag" > /dev/null || true; fi
    done
  done
  # 2주 넘게 안 쓴 빌드 임시 파일 정리 (쌓이면 디스크가 찬다)
  docker builder prune --force --filter until=336h > /dev/null || true
}

show_status() {
  local time tag kind last age
  echo "[배포 기록]"
  if [ -f "$HISTORY" ]; then
    tail -10 "$HISTORY" | while IFS=$'\t' read -r time tag kind; do
      if has_images "$tag"; then echo "  $time  $tag  $kind  되돌리기 가능"; else echo "  $time  $tag  $kind  이미지 없음"; fi
    done
  else
    echo "  없음"
  fi
  echo "[백업]"
  last="$(find "$BACKUP_DIR" -maxdepth 1 -name '*_????????_??????.dump' -printf '%T@ %p\n' 2>/dev/null | sort -n | tail -1 || true)"
  if [ -n "$last" ]; then
    age=$(( ($(date +%s) - ${last%%.*}) / 3600 ))
    echo "  마지막 백업: ${last#* } (${age}시간 전)"
    if [ "$age" -ge 26 ]; then echo "  [주의] 하루 넘게 백업이 없습니다. $BACKUP_DIR/backup.log 를 확인하세요."; fi
    tail -3 "$BACKUP_DIR/backup.log" | sed 's/^/  /' || true
  else
    echo "  [주의] 백업이 없습니다. sudo bash ops/setup_schedule.sh 로 자동 백업을 등록하세요."
  fi
  if [ -z "$S3_URI" ]; then echo "  [주의] 서버 밖(S3) 백업이 꺼져 있습니다. 서버가 고장 나면 백업도 함께 잃습니다."; fi
  echo "[자동 작업]"
  systemctl list-timers 'mosco-*' --all --no-pager 2>/dev/null || true
  systemctl list-units 'mosco-*' --state=failed --no-legend --plain --no-pager 2>/dev/null | sed 's/^/  [실패] /' || true
  echo "[컨테이너]"
  docker compose ps
}

migrate_database() {  # 승인 인자("--allow-data-change 번호")를 그대로 migrate.py 에 넘긴다
  local target live backup code=0
  # 백업하는 DB 와 변경할 DB 가 같은지 확인 (다른 DB 를 백업해 놓고 안심하는 일이 없게)
  target="$(run_migrate --identity | sed -n 's/^IDENTITY=//p' | tr -d '\r')"
  live="$(db_identity)" || die "백업용 DB 접속에 실패했습니다."
  if [ -z "$target" ] || [ "$target" != "$live" ]; then die "백업할 DB 와 변경할 DB 가 다릅니다. backend/.env 의 DB 설정을 확인하세요."; fi

  echo "DB 백업..."
  bash ops/db_backup.sh || code=$?
  case "$code" in
    0) ;;
    2) echo "[주의] 서버 안 백업은 됐지만 외부(S3) 복사에 실패했습니다. 계속 진행합니다." ;;
    *) die "백업에 실패해 DB 변경을 하지 않았습니다." ;;
  esac
  backup="$(find "$BACKUP_DIR" -maxdepth 1 -name "${DB_NAME}_????????_??????.dump" | sort | tail -1)"
  echo "DB 변경 적용... (적용 전 백업: $backup)"
  run_migrate "$@" || die "DB 변경에 실패했습니다. 서비스는 이전 버전 그대로입니다. 실패한 파일은 위 안내를 확인하세요. 그 앞 파일은 적용됐을 수 있습니다. 적용 전 백업: $backup"
}

main() {
  local args=("$@") migrate="" approve="" rollback="" skip_pull="" status="" tag before owner code=0 approve_args=()
  while [ $# -gt 0 ]; do
    case "$1" in
      --migrate) migrate=1 ;;
      --allow-data-change) approve="${2:?뒤에 파일 번호를 적으세요 (예: 0049)}"; shift ;;
      --rollback) rollback="${2:?뒤에 버전을 적으세요 (목록: bash deploy.sh --status)}"; shift ;;
      --skip-pull) skip_pull=1 ;;
      --status) status=1 ;;
      *) die "모르는 옵션입니다: $1 (사용법은 deploy.sh 첫 부분)" ;;
    esac
    shift
  done
  cd "$REPO_DIR"
  if [ -n "$status" ]; then show_status; return; fi

  owner="$(stat -c %U "$REPO_DIR")"
  [ "$(id -un)" = "$owner" ] || die "저장소 주인 계정($owner)으로 실행하세요."
  mkdir -p .deploy
  exec 8>> .deploy/lock        # 새 deploy.sh 로 다시 시작할 때도 잠금을 새로 잡는다
  flock -n 8 || die "다른 배포가 진행 중입니다."
  docker info > /dev/null 2>&1 || die "Docker 에 연결할 수 없습니다 (Docker 실행 여부, 계정의 docker 그룹을 확인하세요)."
  load_db_settings
  [ "$(env_value JWT_SECRET_KEY | tr -d '\n' | wc -c)" -ge 32 ] || die "backend/.env 의 JWT_SECRET_KEY 는 32자 이상이어야 합니다."
  [[ "$DB_PASSWORD" =~ ^[A-Za-z0-9._@%+=:,/!*-]+$ ]] || die "DB 비밀번호에 컨테이너가 다르게 읽는 문자(\$ # 따옴표 공백 등)가 있습니다. 영문 · 숫자 · - _ 로 바꾸세요."
  docker compose config --quiet || die "docker-compose 설정을 해석하지 못했습니다."

  if [ -n "$rollback" ]; then
    has_images "$rollback" || die "버전 $rollback 의 이미지가 없습니다. 목록: bash deploy.sh --status"
    echo "롤백: $rollback (DB 는 되돌리지 않습니다)"
    start_containers "$rollback"
    record "$rollback" rollback
    docker compose ps
    return
  fi

  [ "$(git branch --show-current)" = mosco ] || die "현재 브랜치가 mosco 가 아닙니다."
  if [ -z "$skip_pull" ]; then
    before="$(git rev-parse HEAD)"
    git pull --ff-only || die "GitHub 에서 소스를 받지 못했습니다."
    # 배포 스크립트 자신이 바뀌었으면 새 버전으로 다시 시작
    if ! git diff --quiet "$before" HEAD -- deploy.sh ops; then
      exec 8>&-
      exec bash "$REPO_DIR/deploy.sh" --skip-pull "${args[@]}"
    fi
  fi
  if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    echo "[주의] 서버에서 직접 고친 파일이 있습니다. 배포 내용이 커밋과 다를 수 있습니다."
    git status --short --untracked-files=no
  fi

  tag="$(git rev-parse --short HEAD)"
  export IMAGE_TAG="$tag"
  [ "$(df --output=avail -k / | tail -1)" -ge 3000000 ] || die "디스크 여유가 3GB 보다 적습니다. docker system df 로 확인하세요."
  echo "이미지 빌드: $tag"
  docker compose build || die "이미지를 빌드하지 못했습니다. (DB 와 현재 서비스는 그대로입니다)"

  echo "DB 변경 확인..."
  if [ -n "$approve" ]; then approve_args=(--allow-data-change "$approve"); fi
  run_migrate --check "${approve_args[@]}" || code=$?
  case "$code" in
    0) ;;
    3)
      [ -n "$migrate" ] || die "대기 중인 DB 변경이 있습니다. 확인한 뒤 bash deploy.sh --migrate 로 다시 실행하세요. (DB 와 현재 서비스는 그대로입니다)"
      migrate_database "${approve_args[@]}"
      ;;
    4) die "기존 자료를 지우거나 바꾸는 파일이 있습니다. 위 문장을 확인한 뒤 bash deploy.sh --migrate --allow-data-change <번호> 로 다시 실행하세요. (DB 와 현재 서비스는 그대로입니다)" ;;
    *) die "DB 변경 확인에 실패했습니다. 위 오류를 확인하세요. (DB 와 현재 서비스는 그대로입니다)" ;;
  esac

  echo "컨테이너 교체..."
  start_containers "$tag"
  record "$tag" deploy
  remove_old_images "$tag"
  docker compose ps
  echo "배포 완료: $tag"
}

# 한 줄로 읽혀야 git pull 이 이 파일을 바꿔도 실행 중인 내용이 섞이지 않는다
main "$@"; exit
