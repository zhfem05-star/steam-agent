-- agent_ro 권한 검증 (0단계 완료 기준: SELECT 성공 · INSERT 거부)
-- 실행: agent_ro로 접속해서 실행. INSERT는 실패해야 정상이므로 ON_ERROR_STOP을 끈다.

\set ON_ERROR_STOP off

SELECT current_user, current_setting('statement_timeout') AS statement_timeout;

-- 1) SELECT 성공 기대
SELECT 'select_ok' AS check, count(*) AS dim_apps_rows FROM public.dim_apps;

-- 2) INSERT 거부 기대 (permission denied). 혹시 성공해도 남지 않도록 트랜잭션 안에서 롤백
BEGIN;
INSERT INTO public.dim_apps (app_id, name, first_seen_at, last_seen_at)
VALUES (-1, 'agent_ro_write_test', now(), now());
ROLLBACK;

-- 3) 권한 없는 테이블 조회 거부 기대 (구 구조 테이블)
SELECT count(*) FROM public.fact_price_history;
