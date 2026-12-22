# Cluster Rebuild Runbook: Single-Node OCI Clean Install (gitops-infra)

## Node Baseline and k3s Topology
OCI single-node clean install targets 2 OCPU / 12GB ARM64 Ampere A1 (`158.179.169.201`, `ADR-0002`, `ADR-0004`). Set `fs.inotify.max_user_instances=512` and `fs.inotify.max_user_watches=524288`, then install k3s v1.32 keeping built-in Traefik, ServiceLB, and `local-path` provisioner.

## ArgoCD Bootstrap and SealedSecrets Reseal
Install ArgoCD via `kubectl apply --server-side` (required for large ApplicationSet CRDs). Use scheme-less `registry-1.docker.io/bitnamicharts` with `chart:` fields instead of `oci://` to avoid ArgoCD 3.x 401 errors. After `sealed-secrets-controller` starts in `platform-system`, fetch `pub-cert.pem` via `kubeseal --fetch-cert` and reseal `postgres-db-secret`, `keycloak-db-secret`, `keycloak-admin-secret`, and `grafana-admin-secret`.
