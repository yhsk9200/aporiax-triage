# Platform Backup and Restore Runbook (gitops-infra)

## Backup Scope and Stateful Assets
After Harbor removal (`ADR-0006`), the only non-reconstructible stateful assets in the `gitops-infra` platform are `keycloak_db` and `mlflow_db` inside `platform-db-postgres` (`ADR-0008`). Stateless product tenants such as `product-pulse` and `product-triage` have no PVCs and are excluded from backup scope. Prometheus/Grafana use 5-day retention and provisioned dashboards.

## Backup Policy and PlatformBackupStale Troubleshooting
Routine backups run via `scripts/platform-backup.sh` (`pg_dump -Fc`, `pg_restore --list` validation, `git rev-parse HEAD`, `manifest.yaml`, `checksums.sha256`), retaining 7 local sets in `/opt/platform-backups` with manual export to the Synology NAS (`yhs-ds920`, tailnet `100.69.142.125:9000`, `/volume1/platform-backups/platform-infra/`). If `PlatformBackupStale` fires (e.g., 36h without successful export) with `ERR_PLATFORM_BACKUP_STALE`, check Tailscale connectivity to `100.69.142.125:9000`, verify the DSM Tailscale package is running, and propose an `ONCALL_ESCALATION` ticket referencing `platform-backup-restore-runbook.md` and `tailnet-minio-runbook.md`.

## SealedSecret Key and Restore Rules
Do not include `sealed-secrets-controller-keys.yaml` in routine NAS backups or Git. Standard cluster recovery uses the reseal path (new controller keypair + resealing from password manager).
