# Runbook: partner-api-gw Rate Limit Misconfiguration (HTTP 429 Surge)

## Symptom and Detection
`partner-api-gw` exhibits an abrupt jump in `error_rate_pct > 3.0%` (often 30%-45% HTTP 429 rejections) while `p95_latency_ms` and `db_pool_usage_pct` remain completely healthy and low.

## Root Cause Verification
Inspect `get_recent_deployments` for `config_diff` changes to `RATE_LIMIT_PER_MIN` or `RATE_LIMIT_BURST` (for example, `RATE_LIMIT_PER_MIN` accidentally lowered from `600` to `60`) and verify `ERR_RATE_LIMIT_429` entries in `query_error_logs` showing legitimate B2B enterprise partners being throttled.

## Remediation and Approval Action
Propose `RATE_LIMIT_ADJUST` (or `ROLLBACK_REQUEST` if part of an atomic config rollout) to restore `RATE_LIMIT_PER_MIN=600`, citing the offending `deploy_id` and `ERR_RATE_LIMIT_429` `log_id`s for on-call approval.
