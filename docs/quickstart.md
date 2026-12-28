# Hands-on guide for Ubuntu

[Overview](../README.md) · [Design](design.md) · [Objectives](slos.md) · [On-call runbook](runbook.md) · [Tests](testing.md)

## 1. Prepare a disposable machine

Use Ubuntu on x86-64, a local Linux Docker Engine, Python 3.10+, Go 1.23+ and Bash. CI uses Ubuntu 24.04 and Go 1.27.5. Four available CPU cores, 8 GiB of available memory and 15 GiB of free disk are practical starting estimates. The first run downloads several container images.

Install [Docker Engine](https://docs.docker.com/engine/install/ubuntu/) and [Go](https://go.dev/doc/install) from their official distributions if needed. Use a trusted machine where you have Docker access. Avoid a remote daemon or shared production workstation. Run the project commands as an ordinary user.

```bash
sudo apt-get update
sudo apt-get install -y git curl ca-certificates openssl python3 jq build-essential
docker context show
docker version
go version
python3 --version
```

Check that Docker reports both client and server. The Go race detector uses a C compiler. No cloud subscription, existing Kubernetes context or externally hosted alert receiver is required.

## 2. Get the project and verify it

```bash
mkdir -p "$HOME/projects"
cd "$HOME/projects"
git clone https://github.com/Suffyan-Ali/kubernetes-observability-stack.git
cd kubernetes-observability-stack
go test -race -v ./...
go vet ./...
python3 -m unittest -v
bash lab.sh tools
bash lab.sh rules
```

The tools step downloads kind, kubectl and promtool to `.tools` and checks their SHA-256 digests. The rule tests cover a sustained error wave, low request volume and healthy traffic with a latency objective. To inspect the object model before deployment, run the following.

```bash
python3 render.py | jq -r '.items[] | [.kind, .metadata.name] | @tsv'
```

This preview has a documentation IP and placeholder certificate. Do not apply it. The setup command renders the actual resources after learning the new node identity.

## 3. Deploy into a new cluster

```bash
bash lab.sh up
bash lab.sh k get nodes
bash lab.sh k get deploy,svc
bash lab.sh k get pods -o wide
```

The installer compiles a static application, builds a local image and creates a single-node kind cluster named `observe-<random>`. It loads the shop image, creates the `observe` namespace and generates a unique Grafana password. The kubelet's public certificate and address are used for the Prometheus target. Inspect `build/stack.json` for the deployed object definitions.

The ten Deployments should become available. A background client requests checkout every second. Every fortieth request takes a slower inventory path. Initial graphs need at least two scrapes before rates appear.

`bash lab.sh k` pins kubectl to the lab context and namespace. Use it for every command below. Keep `.state` private. It contains the temporary administrator kubeconfig and password. Never attach it to issues or commit it.

## 4. Open Grafana

In the current terminal, start a loopback-only tunnel.

```bash
bash lab.sh grafana
```

Open [Grafana on localhost](http://127.0.0.1:3000) and use the username `admin`. In a second private terminal, from the project root, retrieve the generated password. Do not share the output.

```bash
cat .state/password
printf '\n'
```

Open **Dashboards → Kubernetes lab**. Start with **Checkout | Service reliability**. It displays availability, latency compliance, throughput, p95 latency, burn rate, remaining budget, failed requests and export errors. Then open **Kubernetes | Node and workload resources** to compare CPU, memory and scrape health. Both dashboards use UTC and refresh every ten seconds.

## 5. Run the incident drill

Leave Grafana open and execute this command in the second terminal.

```bash
python3 -u verify.py
cat build/evidence.md
```

The drill opens temporary loopback tunnels. It checks the scrape targets, CPU and memory samples, provisioned dashboards and sources. It then makes a deliberately slow request and sends 45 controlled HTTP 503 requests. Copy the sample trace ID printed by the script. The last phase waits for live recovery and a resolved notification. The short error window needs time to clear.

Use the [runbook](runbook.md) to investigate the same request while the lab is running. Confirm that both services logged the ID and that the inventory span is a child of checkout. A successful drill leaves the cluster available for inspection. Rerun only after the earlier alert has cleared.

## 6. Inspect one request by hand

Use a separate terminal for the checkout tunnel.

```bash
bash lab.sh k port-forward --address=127.0.0.1 svc/checkout 8080:8080
```

From another terminal, compare the three modes. The third call deliberately returns HTTP 503.

```bash
curl -sS 'http://127.0.0.1:8080/checkout' | jq .
curl -sS 'http://127.0.0.1:8080/checkout?mode=slow' | jq .
curl -i 'http://127.0.0.1:8080/checkout?mode=fail'
curl -fsS 'http://127.0.0.1:8080/metrics' | grep '^shop_'
```

One failure can be visible in the logs without meeting the alert thresholds. The automated drill sends a bounded burst to exercise the full route. The endpoints are lab fixtures. Do not expose them through an internet-facing Service.

## 7. Remove the lab

Stop manual port forwards with Ctrl+C. Save any sanitized observations you want to retain before deletion.

```bash
cat .state/name
bash lab.sh down
.tools/kind get clusters
```

Only the recorded cluster is targeted. Local binaries, Docker cache and `build/evidence.md` may remain. The cluster's time series, logs, traces and Grafana database use disposable volumes. Rebuilding the lab creates a different password and node certificate. After an interrupted setup, inspect the saved name and use the same teardown command.
