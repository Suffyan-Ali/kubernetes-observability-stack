# Kubernetes Observability & Monitoring Platform

[![Observability drill](https://github.com/Suffyan-Ali/kubernetes-observability-stack/actions/workflows/verify.yml/badge.svg)](https://github.com/Suffyan-Ali/kubernetes-observability-stack/actions/workflows/verify.yml)

**Checkout is failing. Is the problem in the application, a dependency or the cluster?**

This project runs a two-service shop on Kubernetes and follows one failed checkout from an alert to the exact log lines and trace spans. A repeatable drill injects latency and HTTP 503 responses, checks the evidence in three telemetry stores, then verifies that the on-call receiver gets a recovery notification.

[Run on Ubuntu](docs/quickstart.md) · [Architecture](docs/design.md) · [SLO calculations](docs/slos.md) · [On-call runbook](docs/runbook.md) · [Test evidence](docs/testing.md)

![Metrics flow from services and kubelet to Prometheus. The OpenTelemetry Collector sends logs to Loki and traces to Tempo. Grafana queries all three.](docs/architecture.svg)

## What to look for

| Question | Evidence |
| --- | --- |
| How many checkouts are failing? | Prometheus counts responses at the user-facing service and calculates error ratios over two windows. |
| Did inventory fail first? | Both applications record the same trace ID. In Tempo, the inventory span points to the checkout parent. |
| Was the node under pressure? | The resource dashboard compares node and namespace metrics with individual Pod usage. |
| Did the alert reach its destination? | Alertmanager posts firing and resolved messages to a local webhook. The test checks the receiver counters. |
| Has the service fully recovered? | A healthy request and a clear alert establish immediate recovery. The rolling error budget shows the remaining impact. |

## Run the demo

Use an x86-64 Ubuntu host with Go 1.23+, Python 3.10+, Docker Engine, Git, curl and OpenSSL. Review the [installation and teardown instructions](docs/quickstart.md) first.

```bash
git clone https://github.com/Suffyan-Ali/kubernetes-observability-stack.git
cd kubernetes-observability-stack
bash lab.sh tools
bash lab.sh rules
bash lab.sh up
python3 -u verify.py
cat build/evidence.md
```

The drill sends 45 deliberately failed checkouts to this local lab. It needs time for both alert delivery and the one-minute error window to clear. The result contains an example trace ID. Explore that ID while the cluster is still running.

```bash
bash lab.sh grafana
```

Open [Grafana](http://127.0.0.1:3000) as `admin` using the generated password in `.state/password`. In **Dashboards → Kubernetes lab**, open either dashboard below. In Explore, select Loki and run `{service_name="checkout"} |= "status=503"`. Expand a log line and follow **Open trace** to inspect inventory.

| Dashboard | Panels |
| --- | --- |
| [Checkout · Service reliability](stack/shop-slo.json) | Availability, latency compliance, request rate, p95, burn rate, remaining budget, failed requests and telemetry export failures |
| [Kubernetes · Node and workload resources](stack/cluster-resources.json) | Node CPU and memory, namespace CPU and memory, Pod CPU and memory, scrape health and duration |

Stop the tunnel with Ctrl+C. Remove the disposable cluster after capturing any observations you want to retain.

```bash
bash lab.sh down
```

## Reliability targets

The lab uses a rolling hour with **99% availability** and **95% of requests completing within 300 ms**. A fast-burn alert requires more than 5% errors in both the last minute and the last five minutes, a minimum request volume and a ten-second hold. [Review the math and assumptions](docs/slos.md).

![Example showing why a short-term recovery does not restore a rolling budget immediately](docs/budget.svg)

## Inspect the implementation

- [Go workload](main.go) and [application tests](main_test.go) implement HTTP instrumentation, trace propagation, background OTLP export, baseline traffic and a webhook inbox.
- [Cluster setup](lab.sh) and [resource renderer](render.py) provision a separate kind cluster, a node-specific metrics reader and internal Services.
- [Prometheus](stack/prometheus.yaml), [alert rules](stack/rules.yaml), [Alertmanager](stack/alertmanager.yaml) and [rule tests](stack/rules.test.yaml) define the monitoring and notification path.
- [OpenTelemetry Collector](stack/collector.yaml), [Loki](stack/loki.yaml), [Tempo](stack/tempo.yaml) and [Grafana data sources](stack/datasources.yaml) connect logs to traces.
- [GitHub Actions](.github/workflows/verify.yml) runs the [live verification](verify.py) on a new cluster. Open the [workflow history](https://github.com/Suffyan-Ali/kubernetes-observability-stack/actions/workflows/verify.yml) and select a successful run to see the observation table.

**Scope** — This is a single-node SRE lab with ephemeral storage, synthetic requests and centralized logs from the two demo services. Alerts stay inside the lab. No real customer traffic, production credentials or external incident channel is involved. The [design guide](docs/design.md) explains the changes needed for a durable deployment.

**Suffyan Ali** · [GitHub profile](https://github.com/Suffyan-Ali) · [01 · EKS infrastructure](https://github.com/Suffyan-Ali/aws-eks-terraform-platform) · [02 · CI/CD and GitOps](https://github.com/Suffyan-Ali/kubernetes-gitops-cicd) · [03 · Kubernetes troubleshooting](https://github.com/Suffyan-Ali/kubernetes-troubleshooting-labs)
