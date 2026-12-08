-- 데이터 범위 세부 지표 (0단계 도구별 충분성 판단용). agent_ro로 실행
-- 스냅샷 시점 수·변경 구간 분포·할인 구간·동접자 슬롯
SELECT 'price snapshots (distinct valid_from)' AS item, count(DISTINCT valid_from)::text AS v FROM fact_price_intervals
UNION ALL SELECT 'price distinct last_seen_at', count(DISTINCT last_seen_at)::text FROM fact_price_intervals
UNION ALL SELECT 'price apps with >1 interval', count(*)::text FROM (SELECT app_id FROM fact_price_intervals GROUP BY app_id HAVING count(*) > 1) t
UNION ALL SELECT 'price apps ever discounted', count(DISTINCT app_id)::text FROM fact_price_intervals WHERE discount_pct > 0
UNION ALL SELECT 'price has_price apps', count(DISTINCT app_id)::text FROM fact_price_intervals WHERE has_price
UNION ALL SELECT 'price closed intervals', count(*)::text FROM fact_price_intervals WHERE valid_to IS NOT NULL
UNION ALL SELECT 'discount_end_at range', min(discount_end_at)::text || ' ~ ' || max(discount_end_at)::text FROM fact_price_intervals
UNION ALL SELECT 'review snapshots (distinct valid_from)', count(DISTINCT valid_from)::text FROM fact_review_summary_intervals
UNION ALL SELECT 'review apps with >1 interval', count(*)::text FROM (SELECT app_id FROM fact_review_summary_intervals GROUP BY app_id HAVING count(*) > 1) t
UNION ALL SELECT 'review apps review_count>0', count(DISTINCT app_id)::text FROM fact_review_summary_intervals WHERE review_count > 0
UNION ALL SELECT 'dim_apps delisted', count(*)::text FROM dim_apps WHERE NOT is_listed
UNION ALL SELECT 'watchlist observed (last_observed_at not null)', count(*)::text FROM player_watchlist WHERE last_observed_at IS NOT NULL
UNION ALL SELECT 'watchlist source=top100', count(*)::text FROM player_watchlist WHERE source = 'top100'
UNION ALL SELECT 'watchlist last_observed_at range', min(last_observed_at)::text || ' ~ ' || max(last_observed_at)::text FROM player_watchlist;

-- 가격·리뷰 구간 시작 시각 분포 (스냅샷 시점)
SELECT 'price' AS src, valid_from, count(*) FROM fact_price_intervals GROUP BY 2
UNION ALL
SELECT 'review', valid_from, count(*) FROM fact_review_summary_intervals GROUP BY 2
ORDER BY 1, 2;

-- 동접자 수집 슬롯별 건수
SELECT collected_at, source, count(*) AS n, count(player_count) AS non_null
FROM fact_player_counts GROUP BY 1, 2 ORDER BY 1, 2;
