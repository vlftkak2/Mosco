# 리눅스 운영 서버 (Ubuntu 24.04) 설치 · 배포 · 백업

Windows 배포 PC 는 `DOCKER.md` 의 `deploy.ps1` 을 씁니다. 아래는 AWS 리눅스 서버용입니다.
`deploy.sh` 는 일반 계정(ubuntu)으로, `sudo` 가 적힌 명령만 관리자 권한으로 실행합니다.

## 처음 한 번 설치

```bash
# 1) 프로그램
sudo apt-get update
sudo apt-get install -y git docker.io docker-compose-v2 docker-buildx postgresql-common
sudo /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y -v 18
sudo apt-get install -y postgresql-18
sudo usermod -aG docker ubuntu          # 로그아웃 후 다시 접속

# 2) 빌드할 때 메모리가 모자라지 않게 스왑 2GB
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab

# 3) 소스 (폴더 이름은 mosco). 저장소가 비공개면 먼저 ssh-keygen 으로 키를 만들어 GitHub 저장소
#    Settings > Deploy keys 에 읽기 전용으로 등록하고, 주소는 git@github.com:vlftkak2/Mosco.git 를 씁니다
git clone --branch mosco --single-branch https://github.com/vlftkak2/Mosco.git ~/mosco
cd ~/mosco

# 4) DB 계정 (비밀번호는 영문 · 숫자 · - _ 만. 명령을 치면 두 번 물어봅니다)
sudo -u postgres createuser --login --pwprompt mosco_app
# 컨테이너에서 오는 접속만 허용 (클라우드 방화벽에서 5432 포트는 열지 않습니다)
sudo -u postgres psql -c "ALTER SYSTEM SET listen_addresses = '*'"
echo 'host all mosco_app 172.16.0.0/12 scram-sha-256' | sudo tee -a /etc/postgresql/18/main/pg_hba.conf
# 메모리 설정: Lightsail 8GB 기준 (DB와 앱이 한 서버). 서버 크기를 바꾸면 ops/postgres_settings.sql 의 표와 함께 고칩니다
sudo -u postgres psql -c "ALTER SYSTEM SET shared_buffers = '2GB'" -c "ALTER SYSTEM SET effective_cache_size = '5GB'" \
     -c "ALTER SYSTEM SET maintenance_work_mem = '256MB'" -c "ALTER SYSTEM SET random_page_cost = 1.1"
sudo systemctl restart postgresql
sudo -u postgres psql -Atc "SHOW shared_buffers"      # 2GB 가 나오면 적용된 것

# 5) 설정 파일: 운영 틀을 복사해 <...> 칸만 채운다 (JWT 키 · DB 비밀번호 · 볼타 live 키 · OpenAI 키).
#    볼타 웹훅 서명키는 7) HTTPS 뒤에 받아 넣고 bash deploy.sh 로 다시 띄운다
cp ops/env.production.example backend/.env && chmod 600 backend/.env && nano backend/.env

# 6) 개발 PC 에서 만든 덤프(pg_dump -Fc)를 서버로 복사한 뒤 DB 만들기
sudo bash ops/db_restore.sh ~/mosco_release.dump --swap

# 7) HTTPS: DOCKER.md "운영 구성" 의 HTTPS 순서 → 첫 배포
bash deploy.sh

# 8) 자동 백업 등록 (버킷은 공개되지 않게 만들고, 서버에 쓰기 권한을 줍니다)
sudo snap install aws-cli --classic
sudo bash ops/setup_schedule.sh --s3 s3://버킷이름/mosco
```

## 배포

```bash
bash deploy.sh                                        # 일반 배포
bash deploy.sh --migrate                              # DB 변경이 있을 때: 백업 → 적용 → 배포
bash deploy.sh --migrate --allow-data-change 0049     # 기존 자료를 지우거나 바꾸는 파일을 확인하고 승인
bash deploy.sh --rollback 1a2b3c4                     # 이전 버전 코드로 (DB 는 되돌리지 않음)
bash deploy.sh --status                               # 배포 기록 · 백업 · 자동 작업 상태
```

운영 자료를 지키는 장치:

- 적용 안 된 DB 변경이 있으면 `--migrate` 없이는 멈춥니다. 백업에 실패하면 적용하지 않습니다 (건너뛰는 옵션 없음).
- `DELETE` · `UPDATE` · `DROP` · `TRUNCATE` 등이 든 파일은 문장을 보여 주고 멈춥니다. 파일 번호로 승인해야 적용됩니다.
- 글자로 안 보이는 변경(함수 안의 삭제, 연쇄 삭제, 칸 형식 변환)도 확정 직전에 실제로 바뀐 행을 세어, 승인이 없으면 그 파일을 모두 취소합니다.
  단, 첫 줄이 `-- migrate:no-transaction` 인 파일은 취소할 수 없어 글자 검사만 합니다.
- 서버의 DB 에는 운영 표시(`mosco.protected`)가 붙어, 개발 PC 에서 SSH 터널로 연결해 `migrate.py` 를 실행해도 같은 보호가 켜집니다.
- 백업한 DB 와 변경할 DB 가 다르거나, 적용 기록이 없거나, DB 에 적용된 파일이 코드에 없으면 멈춥니다.

## 백업

| 시각 (한국) | 작업 | 기록 |
|---|---|---|
| 매일 02:30 | DB 백업 → `/var/backups/mosco` 30일, S3 90일 | `/var/backups/mosco/backup.log` |
| 매일 03:30 | 데이터 정합성 점검 | `journalctl -u mosco-integrity` |
| 매월 1일 04:30 | 최근 백업을 임시 DB 에 복원해 보고 삭제 | `/var/backups/mosco/restore_test.log` |

실패해도 문자나 메일은 오지 않습니다. `bash deploy.sh --status` 로 일주일에 한 번은 확인하세요.

## 백업으로 되돌리기

```bash
sudo bash ops/db_restore.sh /var/backups/mosco/Mosco_날짜_시각.dump           # 새 DB 로 복원만 (운영 DB 그대로)
sudo bash ops/db_restore.sh /var/backups/mosco/Mosco_날짜_시각.dump --swap    # 운영을 복원한 DB 로 교체
```

- 기존 DB 를 덮어쓰지 않습니다. `--swap` 은 DB 이름을 직접 입력해야 진행되고, 쓰던 DB 는 `Mosco_old_시각` 으로 남습니다.
- 백업 뒤에 입력한 자료는 `Mosco_old_시각` 에만 있습니다. 확인이 끝나 필요 없으면 `sudo -u postgres dropdb 이름` 으로 지웁니다.
- 운영 서버에서 `pg_restore --clean` 은 쓰지 마세요. 운영 자료를 지우고 덮어씁니다.
