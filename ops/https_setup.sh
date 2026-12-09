#!/usr/bin/env bash
# erp.steel119.com HTTPS 인증서 발급 + 자동 갱신 설정 (Ubuntu 운영 서버에서 한 번 실행, 다시 실행해도 안전)
#   sudo bash ops/https_setup.sh
# 먼저: 가비아 erp A 레코드 = 이 서버의 고정 IP, 방화벽 80 · 443 열기
set -euo pipefail

DOMAIN=erp.steel119.com
WEBROOT=/var/www/certbot
CHALLENGE="$WEBROOT/.well-known/acme-challenge"
HOOK=/etc/letsencrypt/renewal-hooks/deploy/mosco-nginx-reload.sh

[ "$(id -u)" = 0 ] || { echo "sudo 로 실행해 주세요."; exit 1; }

apt-get update -q
apt-get install -y -q certbot curl python3
mkdir -p "$CHALLENGE" "$(dirname "$HOOK")"

# 80 포트가 비어 있으면(첫 설치) 확인 파일만 보여 주는 임시 웹서버를 잠깐 켠다
TMP_PID=""
PROBE="$CHALLENGE/mosco-probe"
cleanup() { rm -f "$PROBE"; [ -z "$TMP_PID" ] || kill "$TMP_PID" 2>/dev/null || true; }
trap cleanup EXIT
if [ -z "$(ss -Hltn 'sport = :80')" ]; then
  python3 -m http.server 80 --directory "$WEBROOT" >/dev/null 2>&1 &
  TMP_PID=$!
  sleep 1
fi

# 도메인이 정말 이 서버로 오는지 먼저 확인 (틀린 채 발급을 되풀이하면 Let's Encrypt 가 한동안 막는다)
TOKEN="$(cat /proc/sys/kernel/random/uuid)"
echo "$TOKEN" > "$PROBE"
if [ "$(curl -fsS -m 10 "http://$DOMAIN/.well-known/acme-challenge/mosco-probe" || true)" != "$TOKEN" ]; then
  echo "중단: $DOMAIN 이 아직 이 서버로 연결되지 않습니다."
  echo "  - 지금 연결된 IP: $(getent ahostsv4 "$DOMAIN" | awk 'NR==1{print $1}')"
  echo "  - 가비아 A 레코드, 방화벽 80 포트, 80 포트를 쓰는 다른 프로그램을 확인해 주세요."
  exit 1
fi

certbot certonly --webroot -w "$WEBROOT" -d "$DOMAIN" \
  --non-interactive --agree-tos --register-unsafely-without-email --keep-until-expiring

# 갱신되면 nginx 컨테이너가 새 인증서를 읽게 한다
cat > "$HOOK" <<'EOF'
#!/bin/sh
docker ps -q --filter label=com.docker.compose.project=mosco --filter label=com.docker.compose.service=nginx | xargs -r -I{} docker exec {} nginx -s reload
EOF
chmod 755 "$HOOK"

systemctl enable --now certbot.timer
certbot renew --dry-run --cert-name "$DOMAIN"
certbot certificates --cert-name "$DOMAIN"
echo "완료: 인증서 발급과 자동 갱신 시험이 모두 성공했습니다."
