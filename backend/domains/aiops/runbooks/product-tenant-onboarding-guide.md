# Product Tenant Onboarding Guide (gitops-infra)

## Hard Constraints for Product Tenants
All product tenants (`product-pulse`, `product-forecast`, `product-triage`) must obey platform hard constraints: `linux/arm64` container images (OCI Ampere A1), no plaintext secrets in Git (`bitnami.com/SealedSecret` only), `replicas: 1`, explicit resource bounds (`requests: 50m/128Mi, limits: 200m/256Mi`), stateless execution (no PVC/DB; use `emptyDir` for scratch runtime copies), and immutable GHCR image tags (`ghcr.io/yhsk9200/<app>:sha-<12chars>`, never `latest`).

## Repo Boundary Contract (Part A vs Part B)
App repos own application code, `Dockerfile`, CI (`kubeconform` + `docker buildx imagetools inspect` arm64 guard), and `deploy/manifests/web/app.yaml`. `gitops-infra` owns `apps/appproject-product-<name>.yaml`, `apps/product-<name>-web.yaml` (sync-wave 5), `manifests/namespaces/product-tenants.yaml`, and any cross-namespace Read-Only RBAC.
