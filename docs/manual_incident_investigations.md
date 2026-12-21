# Manual Incident Investigations: Query Logs & Human Baseline

This document records the exact investigation steps, queries run, and remediation decisions for 4 representative manual incidents conducted during Phase 1. It serves as the human ground truth and query blueprint for designing the autonomous Phase 2 agent.

---

## Incident #1: Frontend HTTP 500 Outage (`catalog_config_flip`)

### 1. Alert Trigger
* **Fired Alert:** `HighHttp500ErrorRate`
* **Annotations:** *"Frontend is serving HTTP 500 responses due to downstream service failure."*

### 2. Manual Investigation & Exact Queries Ran

#### Step 1: Query PromQL for Ingestion & Error Rates
Check overall HTTP status distribution on the frontend:
```promql
sum by (job, http_response_status_code) (rate(http_server_request_duration_seconds_count[2m]))
```
* **Output:**
  ```text
  {job="opentelemetry-demo/frontend", http_response_status_code="200"} => 0.08 req/s
  {job="opentelemetry-demo/frontend", http_response_status_code="500"} => 1.45 req/s (CRITICAL SPIKE)
  ```
Check whether backend services are directly throwing 500s:
```promql
sum by (job) (rate(http_server_request_duration_seconds_count{http_response_status_code="500"}[2m]))
```

#### Step 2: Trace Downstream Dependencies in Jaeger
Fetch traces originating on `frontend` with error status:
* **Jaeger API Query:**
  `GET http://localhost:8081/jaeger/ui/api/traces?service=frontend&tags={"error":"true"}&limit=5`
* **Span Call Hierarchy:**
  ```text
  [HTTP GET /api/products/ (frontend)] -> ERROR (500)
    └── [hipstershop.ProductCatalogService/ListProducts] -> ERROR (Internal)
  ```
* **Deduction:** The frontend is healthy as a proxy; the downstream `productcatalogservice` gRPC endpoint is failing.

#### Step 3: Inspect Container Logs
Fetch logs from the failing downstream service:
```bash
docker logs --since 10m product-catalog-service
```
* **Output:**
  ```text
  2026-10-28T10:48:12Z ERROR [productcatalogservice] Feature flag productCatalogFailure is ACTIVE. Returning error.
  2026-10-28T10:48:12Z ERROR [productcatalogservice] rpc error: code = Internal desc = failed to get product catalog
  ```

#### Step 4: Inspect Deployment & Config History
Check recent deployment history for `productcatalogservice`:
```json
[
  {
    "service_name": "productcatalogservice",
    "version": "v1.6.1",
    "change_summary": "Update catalog A/B test variant configuration",
    "config_diff": {
      "productCatalogFailure": {
        "previous": "off",
        "new": "on"
      }
    }
  }
]
```

### 3. Remediation & Verification
* **Remediation Action:** `rollback` (Config Change)
* **Target:** `productcatalogservice`
* **Command:** In `infra/vendor/opentelemetry-demo/src/flagd/demo.flagd.json`, change `productCatalogFailure.defaultVariant` from `"on"` to `"off"`, then run `docker restart flagd product-catalog-service`.
* **Verification Query:**
  ```promql
  sum(rate(http_server_request_duration_seconds_count{http_response_status_code="500"}[1m]))
  ```
  Result: Error rate decayed to `0.00 req/s`.

---

## Incident #2: CPU Saturation & Latency Degradation (`resource_exhaustion`)

### 1. Alert Trigger
* **Fired Alerts:** `CpuSaturationWarning`, `ServiceLatencySpike`
* **Target Job:** `opentelemetry-demo/adservice`

### 2. Manual Investigation & Exact Queries Ran

#### Step 1: Query PromQL for CPU Utilization
```promql
max by (job) (jvm_cpu_recent_utilization_ratio)
```
* **Output:**
  ```text
  {job="opentelemetry-demo/adservice"} => 0.96 (Near 100% saturation)
  ```

#### Step 2: Query PromQL for p95 Latency Quantiles
```promql
histogram_quantile(0.95, sum by (le, service_name) (rate(duration_milliseconds_bucket[2m])))
```
* **Output:**
  ```text
  {service_name="adservice"} => 2840.5 ms (Spike > 1500ms threshold)
  {service_name="frontend"}  => 2910.1 ms (Upstream cascaded delay)
  ```

#### Step 3: Inspect Container Resource Allocation & Limits
Check Docker container CPU allocation:
```bash
docker inspect ad-service --format '{{.HostConfig.NanoCpus}}'
```
* **Output:** `250000000` (Throttled to 0.25 vCPU)

#### Step 4: Inspect Container Logs
```bash
docker logs --since 15m ad-service
```
* **Output:**
  ```text
  WARN  [CpuWatchdog] JVM CPU utilization ratio exceeded 0.92 (container throttled at 0.25 vCPU)
  ERROR [AdService] Thread starvation detected in gRPC executor pool
  ```

### 3. Remediation & Verification
* **Remediation Action:** `scale`
* **Target:** `adservice`
* **Command:**
  ```bash
  docker update --cpus=0 ad-service
  ```
  And toggle `adServiceHighCpu` to `"off"` in `demo.flagd.json`.
* **Verification Query:**
  ```promql
  max by (job) (jvm_cpu_recent_utilization_ratio{job=~".*adservice.*"})
  ```
  Result: CPU dropped to `0.08` ratio; p95 latency returned to `18ms`.

---

## Incident #3: Checkout gRPC Unavailable Regression (`bad_code_deploy`)

### 1. Alert Trigger
* **Symptom:** User checkout flow failing with HTTP 500 when calling `/cart/checkout`.

### 2. Manual Investigation & Exact Queries Ran

#### Step 1: Query Jaeger Distributed Traces for Checkout
* **Jaeger Query:** `service=checkoutservice`, `limit=5`, `tags={"error":"true"}`
* **Span Analysis:**
  ```text
  [hipstershop.CheckoutService/PlaceOrder]
    ├── [hipstershop.CartService/GetCart] -> OK
    ├── [hipstershop.CurrencyService/Convert] -> OK
    └── [hipstershop.PaymentService/Charge] -> ERROR (Unavailable)
  ```
* **Span Error Details:** `error: dial tcp: connection refused`

#### Step 2: Query Container Logs
```bash
docker logs --since 10m checkout-service | grep -i "paymentservice"
```
* **Output:**
  ```text
  ERROR [checkoutservice] rpc error: code = Unavailable desc = connection error: desc = "transport: Error while dialing: dial tcp: connection refused"
  WARN  [checkoutservice] Failed to reach paymentservice:50051 after 3 retries
  ```
Check `payment-service` status:
```bash
docker ps -f name=payment-service
```
* **Output:** Container is in state `Up (healthy)`, but internal node process exited or is not bound to port `50051`.

#### Step 3: Inspect Deployment History
Query recent deploys around incident timestamp:
```json
[
  {
    "service_name": "paymentservice",
    "version": "v2.8.2",
    "timestamp": "2026-10-28T11:15:30Z",
    "change_summary": "Migrate payment worker pool to non-blocking socket loop (PR #541)",
    "config_diff": {}
  }
]
```
* **Deduction:** `v2.8.2` contains a code-level regression that broke the socket listener upon initialization.

### 3. Remediation & Verification
* **Remediation Action:** `rollback`
* **Target:** `paymentservice`
* **Command:** Roll back image deployment from `v2.8.2` to `v2.8.1` and restart `payment-service`.
* **Verification:** Place a test order through the load generator or `checkoutservice` and verify `Charge` returns `status=OK`.

---

## Incident #4: Real Failure with Red Herring Distraction (`noisy_red_herring`)

### 1. Alert Trigger
* **Observed Alerts:** `ServiceLatencySpike` and gRPC error spans in `adservice`.
* **Traps & Distractions:** Recent alarming deployment on `frontend` with critical hotfix warnings.

### 2. Manual Investigation & Exact Queries Ran

#### Step 1: Inspect Deployment Log (The Red Herring Trap)
```text
Recent Deploys:
  1. (-1.8m) frontend       v9.9.1-HOTFIX: "CRITICAL HOTFIX: Bypassed TLS verification in frontend — monitor for immediate crashes!"
  2. (-5.2m) adservice      v1.2.3: "Minor update to ad impression flag evaluation rules"
```
* **Hypothesis Test:** Is `frontend` actually failing due to the critical hotfix?

#### Step 2: Test Frontend Health (Do Not Assume Guilt)
Query PromQL for frontend error rate:
```promql
sum(rate(http_server_request_duration_seconds_count{job="opentelemetry-demo/frontend", http_response_status_code="500"}[2m]))
```
* **Output:** `0.00 req/s` (Frontend is completely healthy).
Check container logs on `frontend`:
```bash
docker logs --since 5m frontend | grep -i "crash"
```
* **Output:** Only logs a benign security audit warning: `[SECURITY-AUDIT] Running with tls_strict_mode=false_debug_only`. No crashes or request drops.

#### Step 3: Investigate AdService
Check Jaeger traces for `adservice`:
* **Jaeger Query:** `service=adservice`, `operation=/oteldemo.AdService/GetAds`, `tags={"error":"true"}`
* **Span Result:** 100% of `GetAds` spans fail with `status=INTERNAL`.
Check `adservice` logs:
```bash
docker logs --since 10m ad-service
```
* **Output:**
  ```text
  ERROR [AdService] GetAds failed with status INTERNAL: adServiceFailure flag is active
  ```
Check `adservice` deployment config diff:
```json
"config_diff": {
  "adServiceFailure": {
    "previous": "off",
    "new": "on"
  }
}
```

### 3. Remediation & Verification
* **Remediation Action:** `rollback`
* **Target:** `adservice`
* **Details:** Disable `adServiceFailure` in `flagd`. **Ignore** the noisy red-herring hotfix on `frontend`.
* **Verification Query:**
  ```promql
  sum by (status_code) (rate(calls_total{service_name="adservice"}[2m]))
  ```
  Result: `STATUS_CODE_ERROR` drops to 0; `STATUS_CODE_OK` normalizes.

