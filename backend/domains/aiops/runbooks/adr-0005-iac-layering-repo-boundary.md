# ADR-0005: IaC Layering and Product Repo Strategy

## Three-Layer IaC Model in Platform Monorepo
`gitops-infra` unifies three layers in one repository: Provisioning (`Terraform` for VCN/Security List and existing instance import), Configuration (`Ansible` for sysctl, k3s, ArgoCD bootstrap, excluding manual SealedSecret reseal), and Deployment (`ArgoCD` App-of-Apps). Trunk-based `main = production` is enforced with PR CI gates.

## Repo Boundary by Product Lifecycle
Boundaries are drawn by product lifecycle rather than technical layer: shared infrastructure stays in `gitops-infra`, while independent products (`aporiax-pulse`, `aporiax-forecast`, `aporiax-triage`) live in separate product repositories. Inside `aporiax-triage`, `backend/core/` (reusable engine) is strictly separated from `backend/domains/aiops/` (domain pack) for future `domains/b2b_support/` reuse.
