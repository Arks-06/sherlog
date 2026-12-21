# Runbook: RecommendationMemoryLeak

## Description
This runbook covers memory exhaustion and container degradation in `recommendationservice`, a Python microservice that generates personalized product recommendations.

## Known Quirks & Architecture
* **Python Runtime:** Python uses reference counting and a cyclic garbage collector. In-memory tensor caching or unevicted dictionary entries cause `process_runtime_cpython_memory_bytes` to climb indefinitely.
* **Flag Trigger:** Feature flag `recommendationServiceCacheFailure` simulates an unbounded dictionary growth bug where embedding vectors are cached without TTL or size limits.

## Investigation Steps
1. **Check Python memory metrics:** Query Prometheus:
   `process_runtime_cpython_memory_bytes{job=~".*recommendation.*"}`
   Observe whether the slope is monotonically positive over a 15–30 minute lookback.
2. **Check container logs:** Inspect `docker logs --since 15m recommendation-service` for warnings:
   `Cache size exceeding high-water mark; unbounded tensor retention detected`
3. **Check deploy history:** Review recent releases to `recommendationservice` for changes to cache policies, model weights, or candidate pre-fetch buffers.

## Remediation
* **Restart container:** Run `docker restart recommendation-service` to immediately reclaim freed RAM.
* **Disable feature flag:** Reset `recommendationServiceCacheFailure` to `"off"` in `demo.flagd.json`.
* **Roll back deploy:** If a new code release introduced the leak, roll back to the prior stable image.

