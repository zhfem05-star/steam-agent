-- 참고: 구 구조 테이블 데이터 범위 (agent_ro 권한 밖 → 관리자 계정, 읽기 전용 트랜잭션으로만 실행)
-- 목적: 새 구조 테이블 기간이 짧을 때 도구 원본 대안이 있는지 판단
BEGIN READ ONLY;
SELECT 'fact_price_history' AS tbl, count(*) AS n, count(DISTINCT app_id) AS apps,
       count(DISTINCT collected_at) AS days, min(collected_at)::text AS min_ts, max(collected_at)::text AS max_ts
FROM fact_price_history
UNION ALL
SELECT 'fact_concurrent_players', count(*), count(DISTINCT app_id), count(DISTINCT collected_at::date),
       min(collected_at)::text, max(collected_at)::text
FROM fact_concurrent_players
UNION ALL
SELECT 'fact_review_daily', count(*), count(DISTINCT app_id), count(DISTINCT review_date),
       min(review_date)::text, max(review_date)::text
FROM fact_review_daily
UNION ALL
SELECT 'dim_games', count(*), count(DISTINCT app_id), NULL, min(created_at)::text, max(updated_at)::text
FROM dim_games;
ROLLBACK;
