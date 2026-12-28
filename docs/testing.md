# Test strategy and evidence

[Overview](../README.md) · [Ubuntu setup](quickstart.md) · [Workflow](../.github/workflows/verify.yml) · [GitHub Actions history](https://github.com/Suffyan-Ali/kubernetes-observability-stack/actions/workflows/verify.yml)

## Reproduce the checks

Run from the repository root on the [documented Ubuntu environment](quickstart.md). The full integration test needs a local Docker daemon. Offline checks use local source code, the Go toolchain, Python standard library and downloaded promtool.

```bash
bash -n lab.sh
go vet ./...
go test -race -v ./...
python3 -m unittest -v
bash lab.sh tools
bash lab.sh rules
bash lab.sh up
python3 -u verify.py
cat build/evidence.md
bash lab.sh down
```

Run the teardown separately even if an earlier command fails. CI uses an unconditional cleanup step. Each complete drill writes a Markdown evidence table. For a failed run, inspect the step log and diagnostic output. A local evidence file could be left over from an earlier success.

## What is checked

| Layer | Test | Failure it can catch |
| --- | --- | --- |
| Application | [Go tests](../main_test.go) exercise successful, delayed, failed and invalid requests, malformed trace context, queue pressure, partial exports and webhook counting. | Broken parent propagation, uncontrolled metric cardinality or silent export errors |
| Configuration | [Python tests](../test_stack.py) inspect selectors, Service ports, config mounts, token access, label bindings, digest pins, dashboard queries and correlation checks. | A misrouted Service, overly broad metrics reader or empty dashboard response |
| Alert rules | [promtool fixtures](../stack/rules.test.yaml) exercise recording rules, two error windows and the low-volume gate. | Arithmetic mistakes and erroneous pages at low volume |
| Live deployment | [Bootstrap](../lab.sh) waits for CoreDNS and ten available Deployments on an isolated kind cluster. | Image pull, configuration, certificate and startup problems |
| Resource monitoring | [Verification](../verify.py) requires the kubelet scrape, a node CPU rate and a workload memory series. | Missing permissions, untrusted serving certificate or absent data |
| Grafana | Check dashboard and data source UIDs. Run all 16 stored panel queries through Grafana's Prometheus proxy and require a finite value from each. | Broken provisioning, incompatible metric names or panels that have no data |
| Evidence correlation | Look up the sample ID in both application log streams and retrieve the matching error spans from Tempo. Check the child points to the parent. | Partial tracing, wrong correlation IDs or a missing service |
| Recovery | Assert both a live Alertmanager alert and an incremented firing count in the inbox. Require a subsequent HTTP 200, resolved notification and zero one-minute error ratio. | An alert that fires but never reaches its receiver or never recovers |

The runner checks provisioning and HTTP APIs. It does not perform browser pixel comparisons. Loki and Tempo evidence is checked directly at their query endpoints. The dashboard query check covers the 16 Prometheus panels. The Grafana Explore links can be inspected manually using the [response guide](runbook.md).

## Worked example from the Kubernetes run

[Initial integration job](https://github.com/Suffyan-Ali/kubernetes-observability-stack/actions/runs/52391607765/job/162057310498) · [Latest checks](https://github.com/Suffyan-Ali/kubernetes-observability-stack/actions/workflows/verify.yml)

The initial integration job observed a CPU rate for the node and ten memory series in the lab namespace. It registered two dashboards and three data sources. The controlled error burst produced this sample.

| Observation | Evidence from that run |
| --- | --- |
| Request trace ID | `9a8d0c1d178aa1dafaf8cb28a3dcc083` |
| Application logs | Both checkout and inventory logged HTTP 503 with that ID. |
| Trace relationship | The inventory span identified checkout as its parent. Both spans recorded an error. |
| Alert delivery | The live fast-burn alert reached the local webhook. |
| Rolling availability during injection | Approximately 42.52% in the available history of that newly created cluster |
| Recovery request | HTTP 200 |
| Closure | The one-minute error ratio reached zero, the inbox received a resolved notification and the runner removed the test cluster. |

The percentage is a synthetic observation during a short disruptive test. It provides no estimate of customer uptime or a complete hour of real traffic. Each run uses fresh Pods, different IDs and a different warm-up time. The linked workflow log is the durable record after deletion of the cluster. The original trace can no longer be queried once the temporary data volume is gone.

## Operational limits

This project checks functionality on one node. It does not demonstrate failover, network isolation between tenants, external paging, end-user availability from the public internet, or performance under production traffic. A passing run means the listed checks succeeded for the specific commit and environment. It is not a production certification.
