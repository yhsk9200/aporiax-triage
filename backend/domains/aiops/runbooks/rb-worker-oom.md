# Runbook: report-worker Memory Leak & OOMKilled Restart Loop

## Symptom and Detection
`report-worker` displays steadily climbing `memory_usage_pct` (above 90%-97%) followed by `oom_restarts >= 2` (`exit_code=137`, `reason=OOMKilled`) and `ERR_OOM_KILLED` in error logs.

## Root Cause Verification
Correlate the upward memory ramp in `get_service_metrics` with `ERR_OOM_KILLED` entries in `query_error_logs` and check `get_recent_deployments` for `REPORT_STREAM_CHUNKS=false` or `EXPORT_IN_MEMORY_BUFFER=true` in `config_diff`, which causes entire PDF/CSV payloads to buffer inside container memory.

## Remediation and Approval Action
Do not blindly raise container memory limits on a 12GB single-node cluster (`ADR-0004`). Propose `ROLLBACK_REQUEST` (to revert `v3.2.0` in-memory buffering back to `REPORT_STREAM_CHUNKS=true`) or `ONCALL_ESCALATION` for chunked streaming remediation, citing the `deploy_id`, `ERR_OOM_KILLED` `log_id`s, and this runbook chunk.
