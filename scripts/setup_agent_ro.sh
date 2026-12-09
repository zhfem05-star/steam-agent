#!/usr/bin/env bash
# agent_ro 생성 → .env에 비밀번호 기록 (0단계)
#
# 전제: Docker Desktop 기동, steam_analysis의 analytics-postgres 컨테이너만 실행 중
#   (cd <steam_analysis 체크아웃> && docker compose -f docker-compose-local.yml up -d analytics-postgres)
# 관리자 계정은 컨테이너 환경 변수(POSTGRES_USER/POSTGRES_DB)를 컨테이너 안에서만 사용한다.
# 비밀번호는 셸 변수로만 다루고 화면·로그·명령줄 인자에 남기지 않는다.
#
# 사용: bash scripts/setup_agent_ro.sh [ENV_FILE]
#   ENV_FILE 기본값: 이 프로젝트 메인 체크아웃의 .env
set -euo pipefail

CONTAINER=analytics-postgres
# 메인 체크아웃 = git 공통 디렉터리(.git)의 부모 (worktree에서 실행해도 같음)
MAIN_DIR="$(cd "$(dirname "$(git -C "$(dirname "$0")" rev-parse --path-format=absolute --git-common-dir)")" && pwd)"
ENV_FILE="${1:-$MAIN_DIR/.env}"
SQL_DIR="$(cd "$(dirname "$0")/sql" && pwd)"

[ -f "$ENV_FILE" ] || { echo "ENV_FILE 없음: $ENV_FILE" >&2; exit 1; }

# 영숫자만 사용 (psql·URL 이스케이프 문제 방지), 32자
# (tr | head는 head가 먼저 닫혀 SIGPIPE가 나므로 이 줄만 pipefail을 끈다)
set +o pipefail
AGENT_PW="$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 32)"
set -o pipefail
[ "${#AGENT_PW}" -eq 32 ] || { echo "비밀번호 생성 실패" >&2; exit 1; }

# 비밀번호는 표준 입력 첫 줄의 \set으로 전달 (docker exec 인자에 남지 않음)
{ printf "\\\\set agent_pw '%s'\n" "$AGENT_PW"; cat "$SQL_DIR/01_create_agent_ro.sql"; } \
  | MSYS_NO_PATHCONV=1 docker exec -i "$CONTAINER" \
      sh -c 'psql -X -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'

# .env의 지정한 키 줄만 교체 (없으면 추가). 다른 줄은 건드리지 않고, 파일 내용은 출력하지 않는다.
set_env_line() {
  local key="$1" value="$2"
  if grep -q "^${key}=" "$ENV_FILE"; then
    sed -i "s|^${key}=.*|${key}=${value}|" "$ENV_FILE"
  else
    # 마지막 줄에 개행이 없을 때를 대비
    if [ -n "$(tail -c1 "$ENV_FILE")" ]; then printf '\n' >> "$ENV_FILE"; fi
    printf '%s=%s\n' "$key" "$value" >> "$ENV_FILE"
  fi
}
set_env_line ANALYTICS_DB_PASSWORD "$AGENT_PW"
set_env_line ANALYTICS_DB_PORT 5434
unset AGENT_PW
echo "agent_ro 생성 완료, ANALYTICS_DB_PASSWORD·ANALYTICS_DB_PORT 기록: $ENV_FILE"
