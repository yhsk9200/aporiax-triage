# Keycloak Operations Guide (gitops-infra)

## Production Topology and Resources
Keycloak runs as `platform-iam-keycloak` StatefulSet in namespace `platform-iam` (`helm-values/iam/keycloak-values-prod.yaml`), exposed externally at `https://aporiax-auth.duckdns.org` behind Traefik TLS termination (`letsencrypt-prod`, `hostnameStrict: true`, `proxyHeaders: xforwarded`). It uses external PostgreSQL `platform-db-postgres-postgresql.platform-db.svc.cluster.local` database `keycloak_db` owned by `keycloak_admin`.

## Troubleshooting Pod, DB, and JWKS Failures
Check `kubectl get pods -n platform-iam`, `kubectl logs -n platform-iam statefulset/platform-iam-keycloak --tail=200`, and verify `keycloak-db-secret` matches `postgres-db-secret` (`keycloak-password`). For `sso-gateway` JWKS expiry or timeout (`ERR_JWKS_CACHE_EXPIRED`, `ERR_IDP_UPSTREAM_TIMEOUT`), verify Keycloak readiness probes, PostgreSQL `keycloak_db` latency, and OIDC client redirect URI alignment.
