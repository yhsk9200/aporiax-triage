# ADR-0010: Telemetry Forecaster Tenant, Promotion, and Drift Rollback

## Image Baking Promotion via Tailscale-in-CI
`aporiax-forecast` (`namespace: product-forecast`) trains small telemetry regression models via in-cluster `CronJob`, registers versions in MLflow, and promotes `champion` models by using `tailscale/github-action` (ephemeral auth key) to pull the artifact from MLflow NodePort (`100.69.52.25:30500`), bake it into a `linux/arm64` GHCR image, and open a Deployment tag bump PR. Serving pods do not access MLflow or NAS at runtime.

## ForecastModelDrift Triage and git revert Rollback
`forecast-rules.yaml` fires `ForecastModelDrift` when `avg_over_time(forecast:abs_error_mb[1h]) > 100` AND exceeds `1.5 * avg_over_time(forecast:baseline_abs_error_mb[1h])` for 10m (compared against persistence baseline). When `ForecastModelDrift` fires after a champion image promotion (`DEP-2026-107`, `sha-e7b2019f4410`), per `ADR-0010` **model rollback is a `git revert` PR** on the promotion tag bump. Propose `ROLLBACK_REQUEST` citing the promotion `deploy_id`, `LOG-107-1`, and `ADR-0010`.
