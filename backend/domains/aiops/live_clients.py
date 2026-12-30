"""Read-only Live Cluster Mode adapters with Out-of-Cluster Graceful Degradation.

Connects strictly via HTTP GET to:
- Prometheus (platform-monitoring)
- Alertmanager (platform-rules.yaml, forecast-rules.yaml)
- ArgoCD (Kubernetes API Server `applications.argoproj.io` via CA-verified SA RBAC,
  with out-of-cluster fallback)

No write operations (POST/PUT/PATCH/DELETE) exist anywhere in this adapter.
When running outside the cluster (local dev / CI), timeouts or DNS/connection
errors return structured status='Unavailable (Out-of-Cluster)'.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import os
from pathlib import Path
import ssl
from typing import Any
from urllib.parse import urlsplit

import httpx

UNAVAILABLE_STATUS = "Unavailable (Out-of-Cluster)"
K8S_SA_DIR = "/var/run/secrets/kubernetes.io/serviceaccount"
K8S_APPLICATIONS_PATH = "/apis/argoproj.io/v1alpha1/namespaces/argocd/applications"
META_ALERT_NAMES = frozenset({"Watchdog", "InfoInhibitor"})
_META_ALERT_NAMES_LOWER = frozenset(name.lower() for name in META_ALERT_NAMES)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _unavailable_payload(component: str, endpoint: str, reason: str) -> dict[str, Any]:
    return {
        "component": component,
        "endpoint": endpoint,
        "available": False,
        "status": UNAVAILABLE_STATUS,
        "reason": reason,
        "checked_at": _utc_now_iso(),
    }


def _promql_safe_label(value: str) -> str:
    """Restrict label values interpolated into PromQL selectors."""
    return "".join(ch for ch in value if ch.isalnum() or ch in ("-", "_", "."))


class PrometheusReadClient:
    """Read-only Prometheus HTTP API client."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout_sec: float = 1.5,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_sec = timeout_sec
        self._transport = transport

    async def _get_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        async with httpx.AsyncClient(
            base_url=self.base_url,
            timeout=self.timeout_sec,
            transport=self._transport,
        ) as client:
            resp = await client.get(path, params=params)
            resp.raise_for_status()
            return resp.json()

    async def check_health(self) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self.timeout_sec,
                transport=self._transport,
            ) as client:
                resp = await client.get("/-/ready")
                if resp.status_code == 200:
                    return {
                        "component": "prometheus",
                        "endpoint": self.base_url,
                        "available": True,
                        "status": "Connected",
                        "checked_at": _utc_now_iso(),
                    }
                return _unavailable_payload(
                    "prometheus", self.base_url, f"HTTP {resp.status_code}"
                )
        except (httpx.HTTPError, OSError) as exc:
            return _unavailable_payload("prometheus", self.base_url, f"{type(exc).__name__}: {exc}")

    async def get_service_metrics(
        self,
        service_id: str,
        window_minutes: int = 30,
    ) -> dict[str, Any]:
        safe_svc = _promql_safe_label(service_id)
        win = max(1, min(int(window_minutes), 1440))
        queries = {
            "avg_rps": f'sum(rate(http_requests_total{{service="{safe_svc}"}}[{win}m]))',
            "error_rate_pct": (
                f'100 * sum(rate(http_requests_total{{service="{safe_svc}",status=~"5.."}}[{win}m]))'
                f' / clamp_min(sum(rate(http_requests_total{{service="{safe_svc}"}}[{win}m])), 1)'
            ),
            "p95_latency_ms": (
                f'1000 * histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket{{service="{safe_svc}"}}[{win}m])) by (le))'
            ),
            "forecast_mae_mb": "avg_over_time(forecast:abs_error_mb[1h])",
        }
        try:
            values: dict[str, float | None] = {}
            for key, expr in queries.items():
                data = await self._get_json("/api/v1/query", params={"query": expr})
                result = data.get("data", {}).get("result", [])
                if result and isinstance(result[0].get("value"), list) and len(result[0]["value"]) >= 2:
                    values[key] = round(float(result[0]["value"][1]), 3)
                else:
                    values[key] = None
            return {
                "mode": "live",
                "status": "OK",
                "source": "prometheus",
                "service_id": service_id,
                "window_minutes": win,
                "summary": {
                    "avg_rps": values["avg_rps"],
                    "max_error_rate_pct": values["error_rate_pct"],
                    "max_p95_latency_ms": values["p95_latency_ms"],
                    "forecast_mae_mb": values["forecast_mae_mb"],
                },
            }
        except (httpx.HTTPError, OSError, ValueError) as exc:
            return {
                "mode": "live",
                "status": UNAVAILABLE_STATUS,
                "source": "prometheus",
                "service_id": service_id,
                "window_minutes": win,
                "reason": f"{type(exc).__name__}: {exc}",
                "summary": None,
            }


class AlertmanagerReadClient:
    """Read-only Alertmanager v2 API client."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout_sec: float = 1.5,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_sec = timeout_sec
        self._transport = transport

    async def check_health(self) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self.timeout_sec,
                transport=self._transport,
            ) as client:
                resp = await client.get("/-/ready")
                if resp.status_code == 200:
                    return {
                        "component": "alertmanager",
                        "endpoint": self.base_url,
                        "available": True,
                        "status": "Connected",
                        "checked_at": _utc_now_iso(),
                    }
                return _unavailable_payload(
                    "alertmanager", self.base_url, f"HTTP {resp.status_code}"
                )
        except (httpx.HTTPError, OSError) as exc:
            return _unavailable_payload("alertmanager", self.base_url, f"{type(exc).__name__}: {exc}")

    async def get_active_alerts(
        self,
        *,
        service_id: str | None = None,
        error_code_filter: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self.timeout_sec,
                transport=self._transport,
            ) as client:
                resp = await client.get("/api/v2/alerts", params={"active": "true"})
                resp.raise_for_status()
                raw_alerts = resp.json()

            watchdog_ok = False
            suppressed_meta_count = 0
            logs: list[dict[str, Any]] = []
            for idx, alert in enumerate(raw_alerts if isinstance(raw_alerts, list) else []):
                if not isinstance(alert, dict):
                    continue
                labels = alert.get("labels") if isinstance(alert.get("labels"), dict) else {}
                annotations = (
                    alert.get("annotations") if isinstance(alert.get("annotations"), dict) else {}
                )
                status_dict = alert.get("status") if isinstance(alert.get("status"), dict) else {}
                alert_name = str(labels.get("alertname") or "Alert")
                alert_name_lower = alert_name.strip().lower()
                alert_state = str(status_dict.get("state") or "active").strip().lower()

                if alert_name_lower == "watchdog":
                    if alert_state != "suppressed":
                        watchdog_ok = True
                    suppressed_meta_count += 1
                    continue
                if alert_name_lower in _META_ALERT_NAMES_LOWER:
                    suppressed_meta_count += 1
                    continue

                svc = str(
                    labels.get("service") or labels.get("job") or labels.get("container") or ""
                )
                if (
                    service_id
                    and service_id.lower() not in svc.lower()
                    and service_id.lower() not in alert_name.lower()
                ):
                    continue
                if error_code_filter and error_code_filter.lower() not in alert_name.lower():
                    continue
                if len(logs) >= limit:
                    continue

                severity = str(labels.get("severity") or "warning").lower()
                summary = str(
                    annotations.get("summary") or annotations.get("message") or alert_name
                )
                description = str(annotations.get("description") or "")
                fingerprint = str(alert.get("fingerprint") or idx)
                logs.append(
                    {
                        "log_id": f"AM-{fingerprint[:10]}",
                        "service_id": svc or service_id or "cluster",
                        "timestamp": alert.get("startsAt") or _utc_now_iso(),
                        "level": severity.upper(),
                        "error_code": alert_name,
                        "message": str(
                            annotations.get("summary")
                            or annotations.get("description")
                            or alert_name
                        ),
                        "trace_sample": description,
                        "alertname": alert_name,
                        "severity": severity,
                        "namespace": str(labels.get("namespace") or "") or None,
                        "pod": str(labels.get("pod") or "") or None,
                        "container": str(labels.get("container") or "") or None,
                        "summary": summary,
                        "description": description,
                    }
                )

            return {
                "mode": "live",
                "status": "OK",
                "source": "alertmanager",
                "service_id": service_id,
                "count": len(logs),
                "watchdog_ok": watchdog_ok,
                "suppressed_meta_count": suppressed_meta_count,
                "logs": logs,
            }
        except (httpx.HTTPError, OSError, ValueError) as exc:
            return {
                "mode": "live",
                "status": UNAVAILABLE_STATUS,
                "source": "alertmanager",
                "service_id": service_id,
                "count": 0,
                "watchdog_ok": False,
                "suppressed_meta_count": 0,
                "logs": [],
                "reason": f"{type(exc).__name__}: {exc}",
            }


class ArgoCDReadClient:
    """Read-only ArgoCD Application client.

    In-cluster: queries `applications.argoproj.io` CRs via the Kubernetes API Server
    using the Pod ServiceAccount token and cluster CA (`ssl.create_default_context`).
    Out-of-cluster: falls back to `base_url` (`/healthz`, `/api/v1/applications`).
    """

    def __init__(
        self,
        base_url: str = "https://argocd-server.argocd.svc.cluster.local",
        *,
        token: str | None = None,
        timeout_sec: float = 1.5,
        verify_tls: bool = True,
        sa_dir: Path | str = K8S_SA_DIR,
        k8s_api_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token.strip() if isinstance(token, str) and token.strip() else None
        self.timeout_sec = timeout_sec
        self.verify_tls = verify_tls
        self.sa_dir = Path(sa_dir)
        self.k8s_api_url = (
            k8s_api_url.rstrip("/")
            if isinstance(k8s_api_url, str) and k8s_api_url.strip()
            else None
        )
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        if self.token:
            return {"Authorization": f"Bearer {self.token}"}
        return {}

    def _resolve_k8s_target(self) -> tuple[str, str, Path, Path] | None:
        """Return `(api_base, display_endpoint, token_path, ca_path)` if SA files & API host exist."""
        token_path = self.sa_dir / "token"
        ca_path = self.sa_dir / "ca.crt"
        if not (token_path.is_file() and ca_path.is_file()):
            return None

        if self.k8s_api_url:
            parsed = urlsplit(self.k8s_api_url)
            host_port = parsed.netloc or self.k8s_api_url.removeprefix("https://").removeprefix("http://")
            endpoint = f"k8s-api://{host_port}{K8S_APPLICATIONS_PATH}"
            return self.k8s_api_url, endpoint, token_path, ca_path

        k8s_host = os.environ.get("KUBERNETES_SERVICE_HOST", "").strip()
        if not k8s_host:
            return None
        k8s_port = os.environ.get("KUBERNETES_SERVICE_PORT", "443").strip() or "443"
        host_fmt = f"[{k8s_host}]" if ":" in k8s_host and not k8s_host.startswith("[") else k8s_host
        api_base = f"https://{host_fmt}:{k8s_port}"
        endpoint = f"k8s-api://{host_fmt}:{k8s_port}{K8S_APPLICATIONS_PATH}"
        return api_base, endpoint, token_path, ca_path

    def _build_k8s_client_kwargs(
        self, api_base: str, token_path: Path, ca_path: Path
    ) -> dict[str, Any]:
        # Re-read the projected SA token on every call because Kubernetes rotates it automatically.
        fresh_token = token_path.read_text(encoding="utf-8").strip()
        if not fresh_token:
            raise ValueError("Kubernetes service account token file is empty")
        ssl_ctx = ssl.create_default_context(cafile=str(ca_path))
        return {
            "base_url": api_base,
            "timeout": self.timeout_sec,
            "verify": ssl_ctx,
            "headers": {"Authorization": f"Bearer {fresh_token}"},
            "transport": self._transport,
        }

    @staticmethod
    def _extract_revision(sync: dict[str, Any], history: list[dict[str, Any]]) -> tuple[str, str]:
        latest_rev = str(sync.get("revision") or "")
        if not latest_rev and isinstance(sync.get("revisions"), list) and sync["revisions"]:
            latest_rev = str(sync["revisions"][0] or "")
        if not latest_rev and history:
            last_hist = history[-1] if isinstance(history[-1], dict) else {}
            latest_rev = str(last_hist.get("revision") or "")
            if not latest_rev and isinstance(last_hist.get("revisions"), list) and last_hist["revisions"]:
                latest_rev = str(last_hist["revisions"][0] or "")

        prev_rev = "unknown"
        if len(history) >= 2:
            prev_hist = history[-2] if isinstance(history[-2], dict) else {}
            candidate = str(prev_hist.get("revision") or "")
            if not candidate and isinstance(prev_hist.get("revisions"), list) and prev_hist["revisions"]:
                candidate = str(prev_hist["revisions"][0] or "")
            if candidate:
                prev_rev = candidate
        return latest_rev, prev_rev

    async def check_health(self) -> dict[str, Any]:
        k8s_target = self._resolve_k8s_target()
        if k8s_target is not None:
            api_base, endpoint, token_path, ca_path = k8s_target
            try:
                client_kwargs = self._build_k8s_client_kwargs(api_base, token_path, ca_path)
                async with httpx.AsyncClient(**client_kwargs) as client:
                    resp = await client.get(K8S_APPLICATIONS_PATH, params={"limit": 1})
                    if resp.status_code == 200:
                        return {
                            "component": "argocd",
                            "endpoint": endpoint,
                            "available": True,
                            "status": "Connected",
                            "checked_at": _utc_now_iso(),
                        }
                    return _unavailable_payload("argocd", endpoint, f"HTTP {resp.status_code}")
            except (httpx.HTTPError, OSError, ValueError) as exc:
                return _unavailable_payload("argocd", endpoint, f"{type(exc).__name__}: {exc}")

        try:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self.timeout_sec,
                verify=self.verify_tls,
                headers=self._headers(),
                transport=self._transport,
            ) as client:
                resp = await client.get("/healthz")
                if resp.status_code == 200:
                    return {
                        "component": "argocd",
                        "endpoint": self.base_url,
                        "available": True,
                        "status": "Connected",
                        "checked_at": _utc_now_iso(),
                    }
                return _unavailable_payload("argocd", self.base_url, f"HTTP {resp.status_code}")
        except (httpx.HTTPError, OSError) as exc:
            return _unavailable_payload("argocd", self.base_url, f"{type(exc).__name__}: {exc}")

    async def get_recent_deployments(
        self,
        service_id: str = "",
        lookback_hours: int = 6,
    ) -> dict[str, Any]:
        k8s_target = self._resolve_k8s_target()
        try:
            if k8s_target is not None:
                api_base, _, token_path, ca_path = k8s_target
                client_kwargs = self._build_k8s_client_kwargs(api_base, token_path, ca_path)
                request_path = K8S_APPLICATIONS_PATH
            else:
                client_kwargs = {
                    "base_url": self.base_url,
                    "timeout": self.timeout_sec,
                    "verify": self.verify_tls,
                    "headers": self._headers(),
                    "transport": self._transport,
                }
                request_path = "/api/v1/applications"

            async with httpx.AsyncClient(**client_kwargs) as client:
                resp = await client.get(request_path)
                resp.raise_for_status()
                data = resp.json()

            raw_items = data.get("items") if isinstance(data, dict) else []
            items = [item for item in (raw_items or []) if isinstance(item, dict)]
            needle = service_id.strip().lower()
            if needle:
                matched_items = [
                    item
                    for item in items
                    if needle in str((item.get("metadata") or {}).get("name") or "").lower()
                ]
                target_items = matched_items if matched_items else items
            else:
                target_items = items

            deployments: list[dict[str, Any]] = []
            for app_item in target_items:
                meta = app_item.get("metadata") or {}
                app_name = str(meta.get("name") or "")
                status = app_item.get("status") or {}
                sync = status.get("sync") or {}
                health = status.get("health") or {}
                history = status.get("history") or []
                latest_rev, prev_rev = self._extract_revision(sync, history)
                deployed_at = (
                    str(history[-1].get("deployedAt") or _utc_now_iso())
                    if history and isinstance(history[-1], dict)
                    else _utc_now_iso()
                )
                deployments.append(
                    {
                        "deploy_id": f"ARGO-{app_name}-{latest_rev[:8]}",
                        "service_id": service_id or app_name,
                        "app_name": app_name,
                        "version": latest_rev[:12],
                        "previous_version": prev_rev[:12],
                        "deployed_at": deployed_at,
                        "author": "argocd",
                        "change_summary": (
                            f"ArgoCD app={app_name} sync={sync.get('status')} "
                            f"health={health.get('status', 'Unknown')}"
                        ),
                        "config_diff": "",
                    }
                )

            return {
                "mode": "live",
                "status": "OK",
                "source": "argocd",
                "service_id": service_id,
                "lookback_hours": lookback_hours,
                "count": len(deployments),
                "deployments": deployments,
            }
        except (httpx.HTTPError, OSError, ValueError) as exc:
            return {
                "mode": "live",
                "status": UNAVAILABLE_STATUS,
                "source": "argocd",
                "service_id": service_id,
                "lookback_hours": lookback_hours,
                "count": 0,
                "deployments": [],
                "reason": f"{type(exc).__name__}: {exc}",
            }


class LiveClusterClients:
    """Facade combining Prometheus, Alertmanager, and ArgoCD read-only adapters."""

    def __init__(
        self,
        *,
        prometheus_url: str,
        alertmanager_url: str,
        argocd_url: str = "https://argocd-server.argocd.svc.cluster.local",
        argocd_token: str | None = None,
        timeout_sec: float = 1.5,
        verify_argocd_tls: bool = True,
        k8s_sa_dir: Path | str = K8S_SA_DIR,
        k8s_api_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.prometheus = PrometheusReadClient(
            prometheus_url, timeout_sec=timeout_sec, transport=transport
        )
        self.alertmanager = AlertmanagerReadClient(
            alertmanager_url, timeout_sec=timeout_sec, transport=transport
        )
        self.argocd = ArgoCDReadClient(
            argocd_url,
            token=argocd_token,
            timeout_sec=timeout_sec,
            verify_tls=verify_argocd_tls,
            sa_dir=k8s_sa_dir,
            k8s_api_url=k8s_api_url,
            transport=transport,
        )

    async def get_cluster_status(self) -> dict[str, Any]:
        """Probe all three cluster integrations concurrently without failing."""
        prom, am, argo = await asyncio.gather(
            self.prometheus.check_health(),
            self.alertmanager.check_health(),
            self.argocd.check_health(),
        )
        components = {
            "prometheus": prom,
            "alertmanager": am,
            "argocd": argo,
        }
        up_count = sum(1 for c in components.values() if c.get("available"))
        if up_count == len(components):
            overall = "Connected"
            badge = "Live Cluster Connected"
        elif up_count > 0:
            overall = "Degraded"
            badge = "Degraded (Partial Cluster Access)"
        else:
            overall = UNAVAILABLE_STATUS
            badge = UNAVAILABLE_STATUS
        return {
            "overall_status": overall,
            "badge": badge,
            "available_components": up_count,
            "total_components": len(components),
            "checked_at": _utc_now_iso(),
            "components": components,
        }
