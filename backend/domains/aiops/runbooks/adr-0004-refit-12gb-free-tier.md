# ADR-0004: Refit Platform for 12GB Always-Free Tier

## Context and Resource Budget
Oracle OCI Always Free Ampere A1 allocation halved from 4 OCPU/24GB to 2 OCPU/12GB (`1500 OCPU-hours / 9000 GB-hours` monthly). Even if an existing node is grandfathered at 4/24, terminating it prevents recreation above 2/12, so 12GB is the permanent design baseline.

## Lean Core vs On-Demand Separation
Instead of deleting platform capabilities, `ADR-0004` right-sizes always-on workloads to ~6.0Gi/12GB (ArgoCD, SealedSecrets, cert-manager, PostgreSQL, Keycloak, Prometheus 5d retention / 1Gi limit / 20Gi storage, Grafana, Alertmanager) and moves bursty/heavy stacks (`Loki`, `Alloy`) into `apps-ondemand/`. Product tenants like `product-triage` must stay within `50m/128Mi` requests and `200m/256Mi` limits with zero local ML model weights.
