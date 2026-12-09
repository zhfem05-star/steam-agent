#!/usr/bin/env bash
# 문서 검색 DB(docs-db) 비밀번호 생성 → .env 기록 → 컨테이너 기동 (3단계)
#
# 비밀번호는 셸 변수로만 다루고 화면·로그·명령줄 인자에 남기지 않는다.
# .env의 DOCS_DB_PASSWORD(compose가 읽음)·DOCS_DB_URL(앱이 읽음) 두 줄만 교체하고 다른 줄은 건드리지 않는다.
# 이미 DOCS_DB_URL이 있으면 비밀번호를 새로 만들지 않는다 (볼륨의 기존 비밀번호와 어긋나지 않게).
#
# 사용: bash scripts/setup_docs_db.sh [ENV_FILE]
#   ENV_FILE 기본값: 이 프로젝트 메인 체크아웃의 .env
set -euo pipefail

# 메인 체크아웃 = git 공통 디렉터리(.git)의 부모 (worktree에서 실행해도 같음)
MAIN_DIR="$(cd "$(dirname "$(git -C "$(dirname "$0")" rev-parse --path-format=absolute --git-common-dir)")" && pwd)"
ENV_FILE="${1:-$MAIN_DIR/.env}"
COMPOSE_FILE="$(cd "$(dirname "$0")/.." && pwd)/docker-compose.yml"

[ -f "$ENV_FILE" ] || { echo "ENV_FILE 없음: $ENV_FILE" >&2; exit 1; }

set_env_line() {
  local key="$1" value="$2"
  if grep -q "^${key}=" "$ENV_FILE"; then
    sed -i "s|^${key}=.*|${key}=${value}|" "$ENV_FILE"
  else
    if [ -n "$(tail -c1 "$ENV_FILE")" ]; then printf '\n' >> "$ENV_FILE"; fi
    printf '%s=%s\n' "$key" "$value" >> "$ENV_FILE"
  fi
}

if grep -q '^DOCS_DB_URL=.\+' "$ENV_FILE"; then
  echo "DOCS_DB_URL이 이미 있어 비밀번호를 새로 만들지 않음"
else
  set +o pipefail
  DOCS_PW="$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 32)"
  set -o pipefail
  [ "${#DOCS_PW}" -eq 32 ] || { echo "비밀번호 생성 실패" >&2; exit 1; }
  set_env_line DOCS_DB_PASSWORD "$DOCS_PW"
  set_env_line DOCS_DB_URL "postgresql://docs:${DOCS_PW}@127.0.0.1:5436/steam_docs"
  unset DOCS_PW
  echo "DOCS_DB_PASSWORD·DOCS_DB_URL 기록: $ENV_FILE"
fi

docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" up -d --wait docs-db
echo "docs-db 기동 완료 (127.0.0.1:5436)"
