# Runbook: ServiceLatencySpike

## Description
This alert fires when the 95th percentile latency across any microservice exceeds 1500ms (`histogram_quantile(0.95, sum by (le, service_name) (rate(duration_milliseconds_bucket[5m]))) > 1500`). Elevated latency degrades user experience and threatens downstream timeouts and cascading queue backlog.

## Known Quirks & Architecture
* **Upstream Amplification:** Latency originating in leaf services (e.g., `adservice`, `quoteservice`, `currencyservice`) bubbles up to composite services like `frontend` and `checkoutservice`.
* **Common Root Causes:**
  1. JVM stop-the-world Full Garbage Collection pauses (often in `adservice`).
  2. Severe CPU throttling due to container CPU limits or runaway worker loops.
  3. Slow external dependencies or synthetic delay flags (e.g., `imageSlowLoad`).

## Investigation Steps
1. **Identify the affected service:** Check Prometheus metric `span_latency_p95_ms_by_service` or the alert labels (`service_name`) to pinpoint which service is experiencing high latency.
2. **Trace analysis:** Open Jaeger and inspect traces with high duration (`minDuration=1500ms`). Expand the trace spans to identify which span operation accounts for the bulk of execution time.
3. **Check GC & CPU metrics:**
   * If the service is Java-based (`adservice`), check `rate(jvm_gc_duration_seconds_count[2m])` and full GC pause times.
   * If CPU utilization is high, inspect `jvm_cpu_recent_utilization_ratio` or `process_runtime_cpython_cpu_utilization_ratio`.
4. **Inspect flagd configuration:** Check whether latency-inducing flags such as `adServiceManualGc` or `imageSlowLoad` have been toggled.

## Remediation
* **If JVM GC thrashing:** Check for forced manual GC flags (`adServiceManualGc`) and disable them, or restart the container to clear fragmented heap.
* **If CPU starvation:** Scale the container CPU quota or disable CPU-intensive flags (`adServiceHighCpu`).
* **If downstream dependency delay:** Implement or adjust client-side timeouts and fallback caching.

