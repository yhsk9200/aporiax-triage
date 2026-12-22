# Tailnet and MinIO@NAS Operations Runbook (gitops-infra)

## Tailnet Node Inventory and MagicDNS
Verified Tailscale mesh endpoints: Mac workstation (`100.114.123.60`), OCI single node `aporiax-instance` (`100.69.52.25`), and Synology DS920+ NAS `yhs-ds920` (`100.69.142.125`). MagicDNS shortname `https://aporiax-instance:6443` matches the k3s serving certificate SAN without modifying node TLS SANs.

## MinIO Loopback Binding and Tailscale Troubleshooting
Because Synology DSM 7 runs Tailscale in userspace networking mode without `tailscale0`, MinIO binds to `127.0.0.1:9000` (API) and `127.0.0.1:9001` (console) and `tailscaled` proxies tailnet inbound traffic from `http://100.69.142.125:9000`. If `100.69.142.125:9000` times out (`dial tcp 100.69.142.125:9000: i/o timeout`), verify `tailscale ping 100.69.142.125`, ensure DSM Tailscale package did not stop after a DSM update, and check the `minio` Docker container on DS920+.
