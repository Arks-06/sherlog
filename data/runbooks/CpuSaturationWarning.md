# Runbook: CpuSaturationWarning

## Description
This alert fires when container CPU utilization reaches or exceeds 80% (`max by (job) (jvm_cpu_recent_utilization_ratio) > 0.80 or max by (job) (process_runtime_cpython_cpu_utilization_ratio) > 0.80`). Prolonged CPU saturation leads to thread starvation, dropped gRPC requests, and severe latency degradation.

## Known Quirks & Architecture
* **Container Cgroups vs Host:** Containers with tight cgroups CPU quotas (e.g., `--cpus=0.25` on `adservice`) saturate quickly under modest load.
* **Workload Spikes:** Feature flags like `adServiceHighCpu` simulate synthetic tight computational loops designed to exhaust container quotas.

## Investigation Steps
1. **Identify the container:** Check the `job` label in the firing alert (e.g., `opentelemetry-demo/adservice`).
2. **Verify CPU telemetry:**
   * Query `max by (job) (jvm_cpu_recent_utilization_ratio)` for Java services.
   * Query `max by (job) (process_runtime_cpython_cpu_utilization_ratio)` for Python services (`recommendationservice`, `loadgenerator`).
3. **Examine container logs:** Search the target service's logs for thread starvation, executor pool rejection, or CPU watchdog warnings.
4. **Check deploy and config history:** Query recent deployment events to see if container resource limits were recently lowered or if CPU-heavy features were enabled.

## Remediation
* **Scale Resources:** If legitimate traffic has grown, increase container CPU allocation (e.g., `docker update --cpus=2.0 <container>`).
* **Revert Flag/Workload:** If caused by chaos testing flags (`adServiceHighCpu`), set the flag variant back to `off` in `flagd`.
* **Restart:** If a worker thread is deadlocked in a runaway CPU spin, trigger a graceful container restart.

