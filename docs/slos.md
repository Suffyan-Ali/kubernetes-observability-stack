# Measuring service reliability

[Overview](../README.md) · [Design](design.md) · [Alert response](runbook.md) · [Prometheus rules](../stack/rules.yaml)

An SLI measures a user-visible outcome. An SLO is the target for that measurement over a named time window. The error budget is the allowed fraction of unsuccessful outcomes. The targets here are teaching choices for a short-lived lab. They do not describe a production service or contractual SLA.

## 1. Define the boundary

One valid checkout counts once, even though it calls inventory. The service emits two outcome series, HTTP 200 and HTTP 503. Health probes, metric scrapes and invalid fault parameters do not increment either series. Failures before the handler runs are outside the measurement boundary.

| Objective | Good events | Total events | Target and window |
| --- | --- | --- | --- |
| Availability | HTTP 200 | HTTP 200 plus 503 | At least 99% in a rolling hour |
| Latency | Completed in at most 300 ms | All valid completions including failures | At least 95% in a rolling hour |

A fast failure can meet the latency target while hurting availability. This is why the dashboard shows both. A production team may prefer a combined success-and-latency objective. That would require an outcome label on the histogram or a dedicated counter.

## 2. Inspect the SLIs

Availability uses the error counter complement.

```promql
1 - sum(increase(shop_requests_total{job="checkout",code="503"}[1h]))
  / sum(increase(shop_requests_total{job="checkout"}[1h]))
```

Latency uses the cumulative bucket at the actual target boundary. The 300 ms bucket is explicitly defined in the application.

```promql
sum(increase(shop_duration_seconds_bucket{job="checkout",le="0.3"}[1h]))
  / sum(increase(shop_duration_seconds_count{job="checkout"}[1h]))
```

For service latency analysis, estimate the 95th percentile independently.

```promql
histogram_quantile(0.95,
  sum by (job, le) (rate(shop_duration_seconds_bucket[2m]))
)
```

Always calculate the rate or increase per series before aggregating. This lets Prometheus handle counter resets. A new cluster has less than one hour of observations. The graph reflects available history. With no traffic, the ratio is undefined. Check the denominator and scrape health before calling the service healthy.

## 3. Read the budget

![A worked example with 1000 requests and 20 failures](budget.svg)

A 99% availability objective allows a 1% error fraction. For 1,000 checkouts this permits ten errors. Twenty failed checkouts give 98% availability. The service has spent 200% of the budget, leaving a balance of −100% on the dashboard.

```promql
1 - (1 - checkout:availability:1h) / 0.01
```

The remaining fraction can be negative. The measurement rolls forward with time and request volume. The example illustrates the formula and is independent of the live test results.

## 4. Understand the page

The rule `CheckoutFastBurn` divides the error fraction by the allowed 1% to interpret the rate of budget consumption. The equivalent threshold in the expression is 5% errors.

| Condition | Why it matters |
| --- | --- |
| One-minute error fraction above 5% | Recent traffic is affected. |
| Five-minute error fraction above 5% | The longer view also shows substantial impact. |
| Estimated one-minute volume at least 20 | Tiny denominators are less likely to cause a page. |
| All three conditions remain true for 10 seconds | The breach must persist across evaluations. |

Prometheus evaluates every five seconds. Alertmanager adds a two-second initial group wait and groups later changes. The actual timing also depends on scraping, scheduling and transport. The short, overlapping windows make the demonstration practical on a laptop. Production windows should reflect the real objective period, traffic and acceptable response time.

When the one-minute ratio falls below the threshold, the page can resolve while the hour still includes errors. A resolved alert means the immediate burn condition has stopped. Use the budget panel separately before deciding whether to continue a release.

## 5. Test the assumptions

```bash
bash lab.sh rules
```

The [rule fixtures](../stack/rules.test.yaml) test sustained errors, low traffic and a healthy service meeting the latency target exactly. The live drill separately verifies that a firing alert reaches the internal receiver and that a resolved notification follows recovery.

[Prometheus rule testing](https://prometheus.io/docs/prometheus/latest/configuration/unit_testing_rules/) · [Prometheus configuration](https://prometheus.io/docs/prometheus/latest/configuration/configuration/) · [Alertmanager routing](https://prometheus.io/docs/alerting/latest/configuration/)
