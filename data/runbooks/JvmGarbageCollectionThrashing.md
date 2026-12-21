# Runbook: JvmGarbageCollectionThrashing

## Description
This runbook addresses severe latency spikes and throughput degradation in Java-based services (such as `adservice`) caused by repeated, stop-the-world Garbage Collection cycles.

## Known Quirks & Architecture
* **Full GC Pauses:** Unlike incremental minor GCs, full GC pauses freeze all application threads. Latency jumps to 1.5s–3s per request while memory compaction runs.
* **Flag Trigger:** Feature flag `adServiceManualGc` triggers programmatic `System.gc()` invocations on request paths, bypassing standard G1GC ergonomics.

## Investigation Steps
1. **Check GC count rate:** Query Prometheus:
   `sum by (job) (rate(jvm_gc_duration_seconds_count[2m]))`
2. **Examine latency distribution:** Check `span_latency_p95_ms_by_service{service_name="adservice"}`.
3. **Examine JVM logs:** Look for `GcPauseMonitor` warnings:
   `docker logs --since 15m ad-service | grep -i "GC"`
   Look for lines like `Detected stop-the-world Full GC pause of ...ms`.
4. **Inspect flagd config:** Check if `adServiceManualGc` is set to `"on"`.

## Remediation
* **Disable manual GC flag:** In `demo.flagd.json`, change `adServiceManualGc.defaultVariant` to `"off"`.
* **Restart service:** Run `docker restart ad-service` to reinitialize the JVM heap with normal ergonomics.
* **Heap tuning:** If real memory pressure caused the thrashing, scale container memory limits.

