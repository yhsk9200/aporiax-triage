# Runbook: sso-gateway Keycloak JWKS Cache Expiry & IdP Timeout

## Symptom and Detection
`sso-gateway` shows surging `p95_latency_ms > 2000` and `error_rate_pct > 3.0%` without a recent code deployment regression. Error logs contain `ERR_JWKS_CACHE_EXPIRED` and `ERR_IDP_UPSTREAM_TIMEOUT` when fetching `https://aporiax-auth.duckdns.org/realms/aporiax/protocol/openid-connect/certs`.

## Root Cause Verification
Verify `get_recent_deployments` to confirm no immediate faulty code push, then inspect `query_error_logs` for `ERR_JWKS_CACHE_EXPIRED` and `ERR_IDP_UPSTREAM_TIMEOUT`. Cross-reference `keycloak-operations.md` to check `platform-iam-keycloak` StatefulSet health, `keycloak_db` connectivity on `platform-db-postgres`, and `JWKS_STALE_WHILE_REVALIDATE` settings.

## Remediation and Approval Action
Propose `ONCALL_ESCALATION` to the Identity Platform / `platform-iam` on-call team to inspect `platform-iam-keycloak` logs (`kubectl logs -n platform-iam statefulset/platform-iam-keycloak`) and enable `JWKS_STALE_WHILE_REVALIDATE=true` or extend `JWKS_CACHE_TTL_SEC` once Keycloak health is restored.
