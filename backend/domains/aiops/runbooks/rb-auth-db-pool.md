# Runbook: auth-api DB Connection Pool Exhaustion

## Symptom and Detection
`auth-api` experiences rapid 5xx spikes (`error_rate_pct > 3.0%`), P95 latency surging past 2000ms, and `db_pool_usage_pct` saturating near 98%-100%. Application logs report `ERR_DB_POOL_EXHAUSTED` and `psycopg_pool.PoolTimeout` inside `batch_verify_tokens`.

## Root Cause Verification
Cross-check `get_recent_deployments` for `auth-api` within the last 6 hours. Inspect `config_diff` for SQL query changes (`SELECT ... FOR UPDATE`, N+1 or batch joins holding connections across external validation) or lowered `DB_POOL_ACQUIRE_TIMEOUT_MS` / `BATCH_VERIFY_HOLD_CONNECTION=true` flags.

## Remediation and Approval Action
Do not manually restart production database pods or alter schema directly. If a recent deployment introduced the query or pool regression (such as `v2.4.1`), propose `ROLLBACK_REQUEST` referencing the `deploy_id` and `ERR_DB_POOL_EXHAUSTED` `log_id`s so the on-call engineer can approve rollback to the previous stable version.
