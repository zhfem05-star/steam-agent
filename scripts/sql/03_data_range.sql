-- 데이터 범위 확인: 테이블별 건수 · 최소/최대 시각 (0단계, evidence.md '데이터 범위' 표)
-- 실행: agent_ro로 접속. 마트 테이블 스키마는 dbt 기본 규칙상 public_marts로 추정 → search_path에 포함
-- 시각 기준 컬럼
--   dim_apps                       : first_seen_at ~ last_seen_at
--   fact_price_intervals           : valid_from ~ last_seen_at
--   fact_review_summary_intervals  : valid_from ~ last_seen_at
--   fact_player_counts             : collected_at
--   player_watchlist               : created_at ~ last_observed_at
--   mart_*                         : 각 마트의 날짜 컬럼

SET search_path = public, public_marts, marts;

-- 마트 테이블 위치 확인
SELECT table_schema, table_name
FROM information_schema.tables
WHERE table_name LIKE 'mart\_%'
ORDER BY 1, 2;

-- 원본 테이블
SELECT 'dim_apps' AS tbl, count(*) AS n,
       min(first_seen_at)::text AS min_ts, max(last_seen_at)::text AS max_ts
FROM dim_apps
UNION ALL
SELECT 'fact_price_intervals', count(*), min(valid_from)::text, max(last_seen_at)::text
FROM fact_price_intervals
UNION ALL
SELECT 'fact_review_summary_intervals', count(*), min(valid_from)::text, max(last_seen_at)::text
FROM fact_review_summary_intervals
UNION ALL
SELECT 'fact_player_counts', count(*), min(collected_at)::text, max(collected_at)::text
FROM fact_player_counts
UNION ALL
SELECT 'player_watchlist', count(*), min(created_at)::text, max(last_observed_at)::text
FROM player_watchlist;

-- 보조 지표: 도구 설계 판단용
SELECT 'dim_apps listed' AS item, count(*) FILTER (WHERE is_listed) AS n FROM dim_apps
UNION ALL
SELECT 'price apps', count(DISTINCT app_id) FROM fact_price_intervals
UNION ALL
SELECT 'price intervals with discount', count(*) FILTER (WHERE discount_pct > 0) FROM fact_price_intervals
UNION ALL
SELECT 'review summary apps', count(DISTINCT app_id) FROM fact_review_summary_intervals
UNION ALL
SELECT 'player_counts apps', count(DISTINCT app_id) FROM fact_player_counts
UNION ALL
SELECT 'player_counts status=ok', count(*) FILTER (WHERE status = 'ok') FROM fact_player_counts
UNION ALL
SELECT 'watchlist active', count(*) FILTER (WHERE is_active) FROM player_watchlist;

-- 동접자 수집 슬롯 연속성 (일별 슬롯 수): 결측 구간 확인
SELECT collected_at::date AS day, count(DISTINCT collected_at) AS slots, count(DISTINCT app_id) AS apps
FROM fact_player_counts
GROUP BY 1
ORDER BY 1;

-- 마트 테이블 (없으면 오류 → 해당 마트는 미생성으로 기록)
\set ON_ERROR_STOP off
SELECT 'mart_game_overview' AS tbl, count(*) AS n,
       min(price_collected_at)::text AS min_ts, max(price_collected_at)::text AS max_ts
FROM mart_game_overview;
SELECT 'mart_player_daily_avg', count(*), min(snapshot_date)::text, max(snapshot_date)::text
FROM mart_player_daily_avg;
SELECT 'mart_discount_analysis', count(*), min(first_seen_discount)::text, max(last_seen_discount)::text
FROM mart_discount_analysis;
SELECT 'mart_discount_player_trend', count(*), min(date)::text, max(date)::text
FROM mart_discount_player_trend;
SELECT 'mart_discount_review_trend', count(*), min(date)::text, max(date)::text
FROM mart_discount_review_trend;
SELECT 'mart_discount_playtime_trend', count(*), min(date)::text, max(date)::text
FROM mart_discount_playtime_trend;
