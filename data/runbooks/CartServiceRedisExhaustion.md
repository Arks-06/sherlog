# Runbook: CartServiceRedisExhaustion

## Description
`cartservice` is a .NET microservice that stores customer shopping cart items in Redis (or Valkey). Under excessive load or unthrottled retry storms, connection pool exhaustion causes cart operations to fail with HTTP 500 errors.

## Known Quirks & Architecture
* **.NET Runtime & Redis Connection Pool:** Connection pool exhaustion manifests as `System.InvalidOperationException: Redis connection pool exhausted` or timeout exceptions.
* **Cascading Upstream:** Frontend cart operations (`/cart`, `AddItem`, `EmptyCart`) fail, triggering user retries that exacerbate the storm.

## Investigation Steps
1. **Check .NET exception metrics:** Query Prometheus:
   `sum by (job) (rate(process_runtime_dotnet_exceptions_count_total[2m]))`
2. **Check active requests:** Compare frontend active request rates:
   `sum by (job) (http_server_active_requests)`
3. **Inspect cartservice logs:**
   `docker logs --since 15m cart-service | grep -i "exception"`
4. **Inspect Redis memory and connection stats:** Check `redis_memory_used_bytes` in Prometheus.

## Remediation
* **Rate limit traffic:** If frontend is flooding requests, apply rate limiting or circuit breaking.
* **Disable failure flags:** Check if `cartServiceFailure` or `loadgeneratorFloodHomepage` is active in `demo.flagd.json` and reset them to `"off"`.
* **Restart service:** Run `docker restart cart-service` to reset the .NET socket connections and Redis connection pool.

