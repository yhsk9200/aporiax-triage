# ADR-0009: Isolated ML/LLMOps Experiment Plane and Hybrid Gateway

## Production vs Experiment Plane Separation
`ADR-0009` keeps the 24/7 OCI production cluster (12GB) isolated from heavy LLM experiments by running an independent OrbStack VM k3s plane on the Mac workstation (Apple M5 Pro, 48GB RAM, tailnet `100.114.123.60`). Because macOS Linux VMs lack Metal GPU passthrough, Metal-accelerated inference (`Ollama gemma4`) runs natively on macOS while lightweight CPU pods call it over tailnet/localhost.

## Laptop Sleep as Normal State and Circuit Breaker
Mac sleep or offline transitions must NEVER trigger production paging alerts or block requests. In `aporiax-triage` (`ConcurrencyQueueGateway`), `OllamaProvider` uses a `1.5s` TCP healthcheck circuit breaker (`MAC_HOST_UNREACHABLE`) and `asyncio.Semaphore` + in-memory queue (`QUEUE_TIMEOUT`) to fall back seamlessly to Cloud Gemini (`gemini-2.5-flash`).
