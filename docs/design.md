# Architecture and engineering decisions

[Home](../README.md) · [Ubuntu setup](quickstart.md) · [SLIs and SLOs](slos.md) · [Response guide](runbook.md)

![Checkout and inventory emit three complementary signals](architecture.svg)

## Follow one request

1. The traffic process issues one checkout per second. Every fortieth request selects a controlled delay. The verification client can separately request a healthy, delayed or failed operation.
2. Checkout creates a trace ID and server span, then forwards a sampled W3C `traceparent` to inventory. The inventory server creates its own span and preserves the parent ID. Only the sampled version-00 format used by this demonstration is accepted. Invalid or all-zero IDs cause a fresh root to be generated.
3. Inventory either answers immediately, delays about 420 ms or returns HTTP 503. Checkout translates a failed dependency into a 503 and includes the shared ID in the response. A fixed client timeout bounds the upstream call.
4. Each service updates its own request counters and duration histogram. The HTTP handler queues one telemetry record for background export. No request URL, request body, customer ID or arbitrary header becomes a metric label.
5. The application sends a log and a span using OTLP/HTTP JSON. The [Collector](../stack/collector.yaml) batches each signal and forwards logs to Loki's native OTLP endpoint and spans to Tempo. Grafana's Loki derived field extracts the hexadecimal ID from the log line. The Tempo data source maps `service.name` to `service_name` for the return path.
6. [Prometheus](../stack/prometheus.yaml) independently pulls service metrics, its own metrics and kubelet resource samples every five seconds. The alert path remains separate from tracing. A trace export failure need not prevent the HTTP error counter from increasing.
7. Prometheus evaluates [recording and alert rules](../stack/rules.yaml). [Alertmanager](../stack/alertmanager.yaml) groups notifications and posts both firing and resolved messages to the internal inbox. The inbox counts checkout burn notifications and logs alert names and states. It never contacts a real on-call team.

## The trace boundary

```mermaid
sequenceDiagram
    participant C as Client
    participant A as Checkout
    participant B as Inventory
    participant O as Collector
    C->>A: GET /checkout?mode=fail
    A->>B: GET /stock with traceparent
    B-->>A: HTTP 503
    A-->>C: HTTP 503 and trace ID
    par Background export
        B->>O: Inventory log and child span
    and
        A->>O: Checkout log and root span
    end
```

The two server spans show the dependency relationship. The lab emits no separate client span. [The Go implementation](../main.go) encodes this small OTLP subset directly so it builds without external Go modules. A production service should use the supported language SDK for context propagation, retries, sampling and lifecycle management.

The queue holds at most 128 records per process. A full queue drops a record and increments `shop_export_failures_total`. A rejected export also increments that counter. A single queued record contains two signals, so the counter cannot be interpreted as an exact count of lost requests. An abrupt application restart can discard queued telemetry.

## Kubernetes layout

All ten Deployments have one replica in `observe`. Services are cluster-internal. The [renderer](../render.py) also generates configuration maps and a dedicated Prometheus service account with a narrow cluster role. Bootstrap creates the namespace and password Secret separately.

| Workload | Port | Purpose |
| --- | --- | --- |
| checkout, inventory | 8080 | Serve HTTP and expose Prometheus metrics |
| traffic | 8080 | Generate baseline traffic and expose a health check |
| inbox | 8080 | Receive webhooks and expose counters |
| collector | 4318, 13133 | Receive OTLP HTTP and expose health |
| prometheus | 9090 | Scrape, record and evaluate |
| alertmanager | 9093 | Group alerts and deliver webhooks |
| loki | 3100 | Accept and query application logs |
| tempo | 4318, 3200 | Receive traces and answer trace queries |
| grafana | 3000 | Query the stores through provisioned data sources |

The cluster runs a single kind node. Prometheus uses a short-lived mounted service account token and the public serving certificate of that node. The bootstrap reads the certificate from the new container and checks the node identity. Only `get` on that node's `nodes/metrics` subresource is requested. The other Pods disable service account token mounting. No hostPath, privileged logging agent or broad node proxy permission is required.

## What the dashboards answer

| Operator question | Signal | Important limit |
| --- | --- | --- |
| Are users receiving successful responses? | Checkout response counters | Requests that never reach the process require external probes. |
| Is latency degrading? | Per-service histogram and threshold fraction | p95 is estimated from bucket boundaries. |
| Where did this request fail? | Matching log ID, child status and time range | Correlation alone cannot identify every underlying infrastructure fault. |
| Is capacity tight? | CPU seconds per second and memory working set | Usage alone cannot prove throttling or an OOM kill. |
| Is monitoring itself degraded? | Scrape health, scrape duration and export failures | Independent external monitoring is required to detect a completely unavailable Prometheus server. |

## Before adapting this design to production

- Replace disposable volumes and single replicas with a failure-domain and retention design. Decide recovery targets, test backups and capacity-plan the stores.
- Use supported multi-node discovery, a verified kubelet CA and a rotation strategy. Static target addresses and per-node certificate pinning are appropriate only for this disposable exercise.
- Authenticate clients, encrypt internal traffic and scope network access. The default lab assumes a private, trusted node. Application telemetry, stores and inbox are reachable by other Pods.
- Replace synthetic fault parameters with controlled test infrastructure. Remove these routes before any external exposure.
- Use durable alert delivery, ownership routing and a monitored dead-man signal. Test notifications with an approved destination before enabling real paging.
- Add data classification, attribute filtering, sampling budgets and a log collection policy. This lab centralizes logs from the two applications. It does not collect every container's stdout or node journal.
- Separate dashboard editing and administrative access. Keep all secrets outside Git. Version-pinned images and a read-only CI token do not replace image scanning, patch reviews or admission controls.

## Technical references

[OTLP wire format](https://opentelemetry.io/docs/specs/otlp/) · [Collector pipelines](https://opentelemetry.io/docs/collector/configuration/) · [Loki OTLP ingestion](https://grafana.com/docs/loki/latest/send-data/otel/) · [Tempo APIs](https://grafana.com/docs/tempo/latest/api_docs/) · [Grafana provisioning](https://grafana.com/docs/grafana/latest/administration/provisioning/) · [Kubelet authorization](https://kubernetes.io/docs/reference/access-authn-authz/kubelet-authn-authz/)
