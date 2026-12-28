# On-call runbook · CheckoutFastBurn

[Home](../README.md) · [Install the lab](quickstart.md) · [SLO calculations](slos.md) · [Test details](testing.md)

**Trigger** — Both the one-minute and five-minute error ratios exceed 5% for ten seconds, with at least 20 estimated requests in the last minute. The lab generates only synthetic traffic. Do not treat a simulation as a customer incident.

## 1. Confirm impact and monitoring health

Open **Checkout | Service reliability** in Grafana. Set a time range covering the drill and record UTC timestamps. In Explore, select Prometheus.

```promql
up{job=~"checkout|inventory|kubelet"}
```

Each expected target should be present and equal to one. A zero or missing series needs investigation. A disappearing application can produce fewer error samples. Check the scrape graph before using an apparent fall in errors as recovery evidence.

```promql
sum by (job, code) (rate(shop_requests_total[1m]))
```

Compare the HTTP 503 rates at checkout and inventory. The two services handle the same logical request. Adding both failure counts would overstate user impact. Record the one-hour availability and the recent error ratios from the dashboard.

## 2. Find a failed request

Select Loki in Explore and use this LogQL expression.

```logql
{service_name="checkout"} |= "status=503"
```

Expand one line and copy its hexadecimal `trace_id`. Use **Open trace** on the derived field, or paste the ID into the Tempo data source's trace lookup. To view the related log lines, replace the placeholder below.

```logql
{service_name=~"checkout|inventory"} |= "REPLACE_WITH_TRACE_ID"
```

Both lines must refer to the same ID. Confirm their status values, durations and service names. The ID belongs in the log record and trace, never as a per-request Prometheus label.

## 3. Inspect the dependency

| Observed evidence | Next decision |
| --- | --- |
| Inventory child returns 503 and checkout returns 503 | Inspect inventory behavior and its dependencies. The lab intentionally selects `mode=fail`. |
| Inventory takes about 420 ms, both operations return 200 | Compare the child duration with the checkout duration. This is the controlled latency path. |
| Checkout fails and there is no inventory span | Check Service discovery, endpoints and client timeouts. Rule out telemetry loss before concluding the request never arrived. |
| Both services appear healthy but a client reports failures | Check the client path and any intermediary outside the measured handler. |
| Application metrics exist but traces or logs are missing | Inspect the Collector and exporters separately from the request path. |

```bash
bash lab.sh k get pods,svc,endpointslices -o wide
bash lab.sh k describe deployment inventory
bash lab.sh k get events --sort-by=.metadata.creationTimestamp
bash lab.sh k logs deploy/collector --since=10m --tail=50
bash lab.sh k logs deploy/inbox --since=10m
```

The application exports operational request logs over OTLP. The application container's stdout alone will not contain the full request history.

## 4. Evaluate CPU and memory

Open **Kubernetes | Node and workload resources**. Align the time range with the error wave. The following queries identify the largest observed consumers in this namespace.

```promql
topk(5, sum by (pod) (rate(container_cpu_usage_seconds_total{namespace="observe"}[1m])))
```

```promql
topk(5, sum by (pod) (container_memory_working_set_bytes{namespace="observe"}))
```

A rate of 0.25 CPU-seconds per second means an average of 250 millicores. The memory working set is in bytes. Compare it with the actual Pod specification.

```bash
bash lab.sh k get deploy inventory -o jsonpath='{.spec.template.spec.containers[0].resources}'
bash lab.sh k get pods -l app=inventory -o jsonpath='{.items[0].status.containerStatuses}'
bash lab.sh k describe nodes
```

For example, a 48 MiB working set against a 96 MiB limit uses half that configured limit. This numerical example is illustrative. Examine a longer representative period before changing requests or limits. Look for restart counts, `OOMKilled`, scheduling pressure and simultaneous usage by other Pods. A high CPU sample alone does not establish throttling. The resource endpoint does not supply a complete throttling analysis.

## 5. Restore service and verify recovery

The test stops sending failure requests after 45 attempts. The baseline generator continues. There is no persistent fault flag or rollback command required for this exercise. For a real rollout, compare the failing revision with the prior version, confirm rollback compatibility and change the reviewed source of truth.

1. Confirm another checkout returns HTTP 200.
2. Check the one-minute ratio falls to zero while successful traffic continues.
3. Confirm Alertmanager clears `CheckoutFastBurn` and the inbox receives a resolved notification.
4. Check that scrape health and both telemetry pipelines remain available.
5. Revisit the rolling error budget. Record any budget deficit separately from immediate recovery.

## 6. Diagnose the monitoring platform

| Symptom | Checks and action |
| --- | --- |
| No kubelet samples | Inspect Prometheus targets, the kubelet certificate SAN, node address, service account and `get nodes/metrics` permission. Recreate an out-of-date lab. Do not disable certificate validation. |
| Grafana shows no panels | Verify named data source UIDs, current UTC range and Grafana provisioning logs. Wait for the first two scrape intervals. |
| No log results | Confirm the source is Loki, the label is `service_name` and the time range includes the test. Check Loki readiness and Collector HTTP errors. |
| No trace | Check the exact trace ID. Confirm Tempo is ready, the Collector exports to port 4318 and the data source queries port 3200. |
| No alert | Inspect both ratios, the volume condition, the pending timer and Prometheus rule errors. Verify the Alertmanager target and inbox logs. |
| Pod cannot start | Read Pod Events, check available memory, image pull errors, volume permissions and container logs. Do not remove a digest pin to hide a pull failure. |
| Blank history after restart | Check whether a Pod was replaced. The lab uses `emptyDir` and does not retain data across replacements. |

Use a loopback tunnel to inspect Prometheus target errors. Run these commands in two terminals.

```bash
bash lab.sh k port-forward --address=127.0.0.1 svc/prometheus 9090:9090
```

```bash
curl -fsS http://127.0.0.1:9090/api/v1/targets | jq '.data.activeTargets[] | {job: .labels.job, health, lastError}'
```

## 7. Record the outcome

Capture the UTC interval, affected request fraction, example trace ID, dependency status, resource evidence, action taken and post-recovery checks. Include a specific prevention or instrumentation improvement. Exclude credentials and private payloads. A trace ID from a deleted test cluster can document which request was checked, but the underlying trace is no longer queryable.
