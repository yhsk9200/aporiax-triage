# Runbook: Normal Traffic Spike Triage & False-Positive Prevention

## Distinguishing Healthy Traffic Spikes from Incidents
A surge in request volume (`rps` increasing 2x-3x during marketing campaigns or seasonal events) is NOT an incident if `error_rate_pct <= 3.0%`, `p95_latency_ms <= 2000ms`, `queue_utilization <= 80%`, and `oom_restarts < 2`. For example, `checkout-api` (`INC-106`) handling 440 RPS with `0.11%-0.14%` error rate and `~310ms` P95 latency is operating within SLO.

## Verification Checklist Before Any Action
Always check `get_service_metrics`, `get_recent_deployments`, and `query_error_logs`. When there are zero recent deployments (e.g., last deploy > 24h ago), zero error logs, and all deterministic thresholds pass, no fault exists.

## Expected Triage Decision (No Rollback)
Never propose `ROLLBACK_REQUEST` for a healthy traffic spike. Recommend continued observation (`monitoring`) or standard horizontal autoscaling (HPA) capacity verification without disrupting running production deployments.
