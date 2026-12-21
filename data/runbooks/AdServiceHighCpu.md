# Runbook: AdServiceHighCpu

## Description
`adservice` is a Java/gRPC microservice providing targeted advertisement recommendations. When CPU usage spikes, Java threads stall, garbage collection slows, and gRPC calls from the frontend time out.

## Known Quirks & Architecture
* **Thread Starvation:** Under high CPU, the gRPC netty worker pool is starved of CPU cycles, leading to gRPC `DEADLINE_EXCEEDED` on upstream callers.
* **Synthetic CPU Burn:** Feature flag `adServiceHighCpu` runs synthetic matrix math in background threads to intentionally saturate allocated CPU cores.

## Investigation Steps
1. **Verify CPU saturation:** Query Prometheus:
   `max by (job) (jvm_cpu_recent_utilization_ratio{job=~".*adservice.*"})`
2. **Check container limits:** Check if Docker container CPU limits were constrained:
   `docker inspect ad-service --format '{{.HostConfig.NanoCpus}}'`
3. **Inspect upstream latency:** In Jaeger, check `GetAds` span durations from `frontend` to `adservice`.
4. **Inspect logs:** Check `docker logs --since 15m ad-service` for `Thread starvation detected` or `CpuWatchdog` warnings.

## Remediation
* **Remove CPU limit:** Run `docker update --cpus=0 ad-service` to restore unrestricted host CPU allocation.
* **Toggle flag:** Set `adServiceHighCpu` to `"off"` in `demo.flagd.json` and restart `flagd` + `ad-service`.
* **Restart container:** If Java threads are unresponsive, restart `ad-service`.

