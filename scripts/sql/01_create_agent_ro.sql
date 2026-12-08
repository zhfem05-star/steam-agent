-- 읽기 전용 role agent_ro 생성·권한 부여 (0단계)
--
-- 실행: 컨테이너 안 관리자 계정으로 (scripts/setup_agent_ro.sh 참고)
--   비밀번호는 psql 변수 agent_pw로 받는다. 표준 입력 첫 줄에 \set agent_pw '...'를 넣어 전달하고
--   명령줄 인자·화면·로그에 남기지 않는다.
-- 다시 실행해도 같은 결과가 되도록 작성 (role이 있으면 비밀번호·설정만 갱신)

\set ON_ERROR_STOP on

\if :{?agent_pw}
\else
  \echo 'agent_pw 변수가 없습니다. 표준 입력 첫 줄에 \\set agent_pw ... 를 넣어 실행하세요.'
  \quit
\endif

-- role 생성 (없을 때만)
SELECT 'CREATE ROLE agent_ro LOGIN'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_ro')
\gexec

-- 권한 최소화: 로그인만, 상속·생성·복제 권한 없음
ALTER ROLE agent_ro WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION
    PASSWORD :'agent_pw';
ALTER ROLE agent_ro SET statement_timeout = '5s';

SELECT format('GRANT CONNECT ON DATABASE %I TO agent_ro', current_database())
\gexec

-- 원본 테이블 (public)
GRANT USAGE ON SCHEMA public TO agent_ro;
GRANT SELECT ON
    public.dim_apps,
    public.fact_price_intervals,
    public.fact_review_summary_intervals,
    public.fact_player_counts,          -- 파티션 부모. 부모를 통한 조회는 파티션 권한 불필요
    public.player_watchlist
TO agent_ro;

-- dbt 마트 테이블: 스키마가 환경마다 다를 수 있어(public_marts 등) 카탈로그에서 찾아 부여
SELECT DISTINCT format('GRANT USAGE ON SCHEMA %I TO agent_ro', table_schema)
FROM information_schema.tables
WHERE table_name LIKE 'mart\_%'
  AND table_schema NOT IN ('pg_catalog', 'information_schema')
\gexec

SELECT format('GRANT SELECT ON %I.%I TO agent_ro', table_schema, table_name)
FROM information_schema.tables
WHERE table_name LIKE 'mart\_%'
  AND table_schema NOT IN ('pg_catalog', 'information_schema')
\gexec

-- 결과 확인 (비밀번호는 출력하지 않음)
SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolinherit, rolconfig
FROM pg_roles WHERE rolname = 'agent_ro';

SELECT table_schema, table_name, privilege_type
FROM information_schema.role_table_grants
WHERE grantee = 'agent_ro'
ORDER BY table_schema, table_name;
