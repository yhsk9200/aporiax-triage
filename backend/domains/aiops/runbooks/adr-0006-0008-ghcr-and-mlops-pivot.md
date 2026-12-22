# ADR-0006 and ADR-0008: Off-Cluster GHCR and MLOps Platform Pivot

## ADR-0006: Remove Harbor and Enforce arm64 GHCR Guard
Harbor v2.12.2 failed on OCI arm64 with `exec format error` (amd64-only upstream manifests) while consuming 7 pods and 500Gi PVC claims. `ADR-0006` removed Harbor, standardized on `ghcr.io/yhsk9200/*` with immutable `sha-<12>` tags, and mandated `docker buildx imagetools inspect` `linux/arm64` verification in CI.

## ADR-0008: MLOps Platform Pivot with MLflow and MinIO@NAS
`ADR-0008` superseded `ADR-0001`, establishing MLflow (`mlflow_db` in PostgreSQL, `--serve-artifacts` proxied artifacts) + MinIO on Synology DS920+ via Tailscale (`100.69.142.125:9000`). Model promotion uses image baking PRs so model deployments share the exact same GitOps audit and `git revert` rollback path as code.
