# Runbook: local-llm-gateway Queue Saturation & TTFT Degradation

## Symptom and Detection
`local-llm-gateway` reports `queue_utilization > 80%` (e.g., 18-19/20 queued requests), `p95_latency_ms > 2000`, and elevated TTFT due to concurrent long-context batch requests saturating the Mac Metal GPU (`gemma4`) concurrency slots (`asyncio.Semaphore`). Logs show `ERR_LLM_QUEUE_SATURATED` and `ERR_QUEUE_WAIT_TIMEOUT`.

## Root Cause Verification
Check `get_service_metrics` for `queue_depth` and `p95_latency_ms`, `query_error_logs` for `ERR_LLM_QUEUE_SATURATED` / `ERR_QUEUE_WAIT_TIMEOUT`, and `get_recent_deployments` for `BATCH_MAX_CONTEXT_TOKENS` increases without matching `MAX_CONCURRENT_SLOTS` or batch throttling.

## Remediation and Approval Action
Per `ADR-0009` and the hybrid gateway circuit-breaker design, never force-increase `MAX_CONCURRENT` beyond Mac GPU memory safety limits (risk of Metal GPU OOM). Instead, propose `FALLBACK_ROUTING` to route overflow or long-context batch traffic to Cloud Gemini (`gemini-2.5-flash`) while keeping `cited_ids` grounded in logs and runbook chunks.
