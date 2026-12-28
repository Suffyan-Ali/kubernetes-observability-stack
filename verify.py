"""Exercise real APIs. No external traffic or alert destinations are accepted."""
import argparse
import base64
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
events = []
ports = {"prometheus": 9090, "alertmanager": 9093, "checkout": 18080, "inbox": 18082,
         "loki": 3100, "tempo": 3200, "grafana": 3000}


def report(name, value):
    events.append((name, str(value)))
    print(f"PASS  {name}  {value}", flush=True)


def wait(label, fn, limit=90):
    deadline = time.monotonic() + limit
    last = None
    while time.monotonic() < deadline:
        try:
            last = fn()
            if last:
                report(label, last)
                return last
        except (URLError, TimeoutError, KeyError, ValueError, ConnectionError) as err:
            last = str(err)
        time.sleep(2)
    raise RuntimeError(f"{label} did not converge, last result {last}")


def forward(stack, name, remote):
    out = stack.enter_context(tempfile.TemporaryFile())
    proc = subprocess.Popen(["bash", "lab.sh", "k", "port-forward", "service/" + name,
                             f":{remote}", "--address=127.0.0.1"], cwd=ROOT, stdout=out,
                            stderr=subprocess.STDOUT)
    def stop():
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    stack.callback(stop)
    for _ in range(100):
        line = os.pread(out.fileno(), 4096, 0).decode()
        result = re.search(r"Forwarding from 127\.0\.0\.1:(\d+)", line)
        if result:
            return int(result.group(1))
        if proc.poll() is not None:
            break
        time.sleep(.15)
    raise RuntimeError(f"Cannot forward {name}: {line}")


def get(service, path, params=None, expected=200):
    url = f"http://127.0.0.1:{ports[service]}{path}"
    if params:
        url += "?" + urlencode(params)
    headers = {"Accept": "application/json"}
    if service == "grafana":
        password = (ROOT / ".state" / "password").read_text().strip()
        headers["Authorization"] = "Basic " + base64.b64encode(("admin:" + password).encode()).decode()
    try:
        result = urlopen(Request(url, headers=headers), timeout=7)
    except HTTPError as err:
        if err.code != expected:
            raise
        result = err
    with result:
        if result.status != expected:
            raise ValueError(f"{service} returned HTTP {result.status}, expected {expected}")
        return json.load(result)


def metric(expr):
    rows = get("prometheus", "/api/v1/query", {"query": expr})["data"]["result"]
    if len(rows) != 1:
        return None
    return float(rows[0]["value"][1])


def trace_proof(trace_id):
    data = get("tempo", "/api/traces/" + trace_id)
    spans = {}
    for group in data.get("batches", data.get("resourceSpans", [])):
        attrs = group["resource"]["attributes"]
        name = next((x["value"]["stringValue"] for x in attrs if x["key"] == "service.name"), "")
        for scope in group["scopeSpans"]:
            for span in scope["spans"]:
                actual = span["traceId"]
                if actual != trace_id and base64.b64decode(actual).hex() != trace_id:
                    return False
                if span["status"]["code"] not in ("STATUS_CODE_ERROR", 2):
                    return False
                spans[name] = span
    if set(spans) == {"inventory", "checkout"} and spans["inventory"].get("parentSpanId") == spans["checkout"]["spanId"]:
        return "checkout → inventory, both error spans share the request ID"
    return False


def log_proof(trace_id):
    query = '{service_name=~"checkout|inventory"} |= "' + trace_id + '"'
    data = get("loki", "/loki/api/v1/query_range", {"query": query, "since": "5m"})
    names = {row["stream"]["service_name"] for row in data["data"]["result"]
             if any(trace_id in line and "status=503" in line for _, line in row["values"])}
    return "503 from both services" if names == {"checkout", "inventory"} else False


def dashboards():
    for uid in ("shop-slo", "cluster-resources"):
        dash = get("grafana", "/api/dashboards/uid/" + uid)["dashboard"]
        if dash["uid"] != uid or len(dash["panels"]) < 6:
            return False
    sources = {d["uid"] for d in get("grafana", "/api/datasources")}
    if {"loki", "prom", "tempo"} <= sources:
        return "2 dashboards and 3 data sources"


def active():
    return any(a["labels"].get("alertname") == "CheckoutFastBurn"
               for a in get("alertmanager", "/api/v2/alerts"))


def query_panels():
    """Use the actual provisioned dashboard definitions through the Grafana proxy."""
    count = 0
    missing = []
    for uid in ("shop-slo", "cluster-resources"):
        board = get("grafana", "/api/dashboards/uid/" + uid)["dashboard"]
        for panel in board["panels"]:
            query = panel["targets"][0]["expr"]
            proxy = "/api/datasources/proxy/uid/" + panel["datasource"]["uid"]
            rows = get("grafana", proxy + "/api/v1/query", {"query": query})["data"]["result"]
            if not any(math.isfinite(float(row["value"][1])) for row in rows):
                missing.append(panel["title"])
            else:
                count += 1
    if missing:
        print("Waiting for panel data:", ", ".join(missing), flush=True)
        return False
    return f"{count} panels returned finite samples" if count == 16 else False


def drill(local):
    for job in ("checkout", "inventory", "prometheus") + (() if local else ("kubelet",)):
        wait(job + " scrape", lambda: metric(f'up{{job="{job}"}}') == 1)
    if not local:
        wait("Kubernetes CPU series", lambda: metric('count(rate(node_cpu_usage_seconds_total[1m]))'))
        wait("Workload memory series", lambda: metric('count(container_memory_working_set_bytes{namespace="observe"})'))
        wait("Grafana provisioning", dashboards)
    wait("Healthy baseline", lambda: metric('sum(rate(shop_requests_total{job="checkout",code="200"}[1m])) > 0'))
    start = time.monotonic()
    get("checkout", "/checkout", {"mode": "slow"})
    if time.monotonic() - start < .4:
        raise RuntimeError("delay was not observed")
    report("Latency injection", "slow request exceeded 400 ms")
    wait("Baseline alert state", lambda: not active())
    before = get("inbox", "/alerts")
    trace_id = None
    for _ in range(45):
        failed = get("checkout", "/checkout", {"mode": "fail"}, expected=503)
        if failed["status"] != 503:
            raise RuntimeError("invalid failure fixture")
        trace_id = failed["trace_id"]
        time.sleep(.12)
    report("45 controlled failures, sample trace", trace_id)
    wait("Correlated Loki logs", lambda: log_proof(trace_id))
    wait("Tempo parent and child", lambda: trace_proof(trace_id))
    wait("Fast burn firing", lambda: active() and get("inbox", "/alerts")["firing"] > before["firing"])
    wait("Availability below 99%", lambda: metric("checkout:availability:1h < 0.99"))
    good = get("checkout", "/checkout")
    report("Successful checkout", good["status"])
    wait("Recovery notification", lambda: not active() and get("inbox", "/alerts")["resolved"] > before["resolved"], 130)
    wait("Short window recovered", lambda: metric("checkout:error_ratio:1m") == 0)
    if not local:
        wait("Grafana dashboard queries", query_panels, 55)
    report("Important", "Alert resolution does not reset the rolling one-hour budget.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--local", action="store_true", help="developer mode for a loopback process harness")
    args = parser.parse_args()
    with ExitStack() as stack:
        if not args.local:
            for key, port in ports.items():
                ports[key] = forward(stack, key, 8080 if key in ("inbox", "checkout") else port)
        drill(args.local)
    dest = ROOT / "build" / "evidence.md"
    dest.parent.mkdir(exist_ok=True)
    dest.write_text("## Observability drill\n\n| Check | Observation |\n| --- | --- |\n" +
                    "".join(f"| {key} | {value} |\n" for key, value in events))


if __name__ == "__main__":
    main()
