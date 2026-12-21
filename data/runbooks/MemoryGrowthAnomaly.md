# Runbook: MemoryGrowthAnomaly

## Description
This alert fires when a service displays rapid, monotonic memory growth over a 5-minute window (`delta(process_runtime_cpython_memory_bytes[5m]) > 50000000 or delta(jvm_memory_used_bytes[5m]) > 100000000`). This is a classic symptom of an unconstrained cache, memory leak, or buffer retention bug.

## Known Quirks & Architecture
* **Python vs JVM:** In Python services (`recommendationservice`), memory leaks often manifest as steady growth in `process_runtime_cpython_memory_bytes` because the runtime does not immediately release freed heap back to the OS.
* **OOM Danger:** If unmitigated, memory growth eventually triggers the Linux kernel Out-Of-Memory (OOM) killer (`Exit Code 137`).

## Investigation Steps
1. **Identify the leaking service:** Query Prometheus:
   * `delta(process_runtime_cpython_memory_bytes[5m])`
   * `delta(jvm_memory_used_bytes[5m])`
   * `process_runtime_dotnet_gc_heap_size_bytes`
2. **Review service logs:** Look for cache eviction warnings, out-of-memory warnings, or repeated garbage collector compaction messages.
3. **Correlate with deploy history:** Check if a recent release modified cache sizing, embedding storage, or tensor allocations.

## Remediation
* **Immediate Mitigation:** Restart the affected container (`docker restart <container>`) to instantly reclaim system RAM and prevent an ungraceful OOM crash.
* **Config/Flag Reversion:** Check if cache failure flags like `recommendationServiceCacheFailure` are active in `flagd` and disable them.
* **Permanent Fix:** Roll back any recent code deployment that introduced unbounded collections or faulty eviction policies.

