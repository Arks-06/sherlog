# Runbook: CascadingTrafficSurge

## Description
A sudden, unexpected surge in inbound traffic (simulated by `loadgeneratorFloodHomepage` or real traffic spikes) can overwhelm fragile downstream services, creating a cascade of failures across the microservices mesh.

## Known Quirks & Architecture
* **Upstream Ingestion vs Downstream Bottlenecks:** Frontend proxy queues requests, while backend databases or internal services like `cartservice` collapse under concurrent socket pressure.
* **Thundering Herd Retries:** Clients configured with immediate retry policies magnify single downstream transient errors into total system collapse.

## Investigation Steps
1. **Analyze inbound request rate:** Query Prometheus:
   `sum by (job) (rate(http_server_request_duration_seconds_count[2m]))`
   Check if load generator or frontend requests increased by $>200\%$.
2. **Check active concurrent requests:**
   `sum by (job) (http_server_active_requests)`
3. **Identify first failing downstream service:** Inspect Jaeger traces to locate the earliest service in the call tree returning errors.
4. **Check load generator logs:**
   `docker logs --since 15m load-generator`

## Remediation
* **Enable client rate limiting:** Throttle incoming requests at `frontend-proxy`.
* **Disable traffic flood flag:** Reset `loadgeneratorFloodHomepage` to `"off"` in `demo.flagd.json`.
* **Restart overwhelmed downstream services:** Restart services that crashed or exhausted pools (e.g., `cart-service`).

