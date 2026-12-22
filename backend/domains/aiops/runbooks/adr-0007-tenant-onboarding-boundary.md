# ADR-0007: Product Tenant Onboarding Security Boundary

## Structural Tenant Isolation
`ADR-0007` defined the onboarding contract using `aporiax-pulse`. Product repositories must NEVER run nested ArgoCD App-of-Apps. Leaving `namespaceResourceWhitelist` empty in ArgoCD means "allow all", enabling privilege escalation via `argoproj.io/Application` creation. Therefore `AppProject` must explicitly set `clusterResourceWhitelist: []` and enumerate allowed namespaced kinds (`ServiceAccount`, `Service`, `Deployment`, `Ingress`, and `bitnami.com/SealedSecret` when secrets are needed), strictly excluding `argoproj.io/Application`.

## Platform-Owned Cross-Namespace RBAC
Cross-namespace Read-Only access (e.g., `product-triage-read-access` reading ArgoCD/Prometheus/Alertmanager state in Live Cluster Mode) is authored and reviewed strictly inside `gitops-infra`, never inside the product repository.
