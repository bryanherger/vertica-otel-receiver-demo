-- Small query workload useful when testing the query collector.
-- Run as a user that can create a session-scoped table or use a scratch schema.
-- The queries are intentionally short; increase the loop for long-running events.

SELECT version();
SELECT current_database();

SELECT node_name, node_state FROM v_catalog.nodes ORDER BY node_name;
SELECT pool_name, running_query_count FROM v_monitor.resource_pool_status ORDER BY pool_name;

SELECT count(*) FROM v_monitor.query_requests;
SELECT count(*) FROM v_monitor.sessions;

-- A deliberately slower query for duration buckets (adjust to your data).
SELECT count(*) FROM v_monitor.query_requests WHERE request_duration_ms > 1000;
