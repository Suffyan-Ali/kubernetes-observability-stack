#!/usr/bin/env bash
# One local kind cluster per checkout. Never modify the default kubeconfig.
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$PWD/.tools:$PATH"
export KUBECONFIG="$PWD/.state/config"
umask 077
name_file=.state/name
read_name() {
  name=$(cat "$name_file")
  [[ $name =~ ^observe-[0-9a-f]{12}$ ]] || { echo "Invalid cluster name"; exit 1; }
}
case ${1:-} in
  tools)
    [[ $(uname -sm) == 'Linux x86_64' ]] || { echo "Use upstream binaries for your platform"; exit 1; }
    mkdir -p .tools
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    curl -fsSL --retry 3 --max-time 180 https://github.com/kubernetes-sigs/kind/releases/download/v0.33.0/kind-linux-amd64 -o "$tmp/kind"
    echo "aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d  $tmp/kind" | sha256sum -c -
    install -m 0755 "$tmp/kind" .tools/kind
    curl -fsSL --retry 3 --max-time 180 https://dl.k8s.io/release/v1.37.0/bin/linux/amd64/kubectl -o "$tmp/kubectl"
    echo "6129359f4e1f3848a5572ccb0b26cf28b8ca08cef38c95a765b2f64a2c961a2f  $tmp/kubectl" | sha256sum -c -
    install -m 0755 "$tmp/kubectl" .tools/kubectl
    curl -fsSL --retry 3 --max-time 240 https://github.com/prometheus/prometheus/releases/download/v3.17.0/prometheus-3.17.0.linux-amd64.tar.gz -o "$tmp/prom.tgz"
    echo "9a73a05033c76ccec9dba2285eabdd897d347186908fa79417356f915fdb9427  $tmp/prom.tgz" | sha256sum -c -
    tar -xzf "$tmp/prom.tgz" --strip-components=1 -C .tools prometheus-3.17.0.linux-amd64/promtool
    ;;
  rules)
    (cd stack && promtool check rules rules.yaml && promtool test rules rules.test.yaml)
    ;;
  up)
    for dep in docker go kind kubectl python3 openssl; do command -v "$dep" >/dev/null || { echo "Missing $dep"; exit 1; }; done
    docker info >/dev/null
    mkdir -p build
    CGO_ENABLED=0 GOOS=linux go build -trimpath -o build/shop .
    docker build -t observe.local/shop:v1 .
    mkdir .state || { echo "Existing cluster state. Inspect .state/name first."; exit 1; }
    name="observe-$(python3 -c 'import secrets; print(secrets.token_hex(6))')"
    echo "$name" > "$name_file"
    kind create cluster --name "$name" --kubeconfig "$KUBECONFIG" --wait 150s \
      --image kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5
    kind load docker-image observe.local/shop:v1 --name "$name"
    k() { kubectl --context "kind-$name" "$@"; }
    k -n kube-system rollout status deployment/coredns --timeout=150s
    k create namespace observe
    openssl rand -hex 24 | tr -d '\n' > .state/password
    k -n observe create secret generic grafana-login --from-file=password=.state/password
    node="$name-control-plane"
    ip=$(k get node "$node" -o jsonpath='{.status.addresses[?(@.type=="InternalIP")].address}')
    # Read only the public serving certificate from the node we just created.
    docker exec "$node" cat /var/lib/kubelet/pki/kubelet.crt | openssl x509 -out .state/kubelet.crt
    if openssl x509 -in .state/kubelet.crt -noout -checkhost "$node" | grep -q 'does match'; then
      tls_name="$node"
    elif openssl x509 -in .state/kubelet.crt -noout -checkip "$ip" | grep -q 'does match'; then
      tls_name="$ip"
    else
      echo "Unexpected kubelet certificate identity"; exit 1
    fi
    python3 render.py "$node" "$ip" "$tls_name" .state/kubelet.crt > build/stack.json
    k apply -f build/stack.json
    k -n observe wait --for=condition=Available deployments --all --timeout=390s
    echo "Ready on kind-$name. Run python3 verify.py"
    ;;
  k)
    read_name
    shift
    exec kubectl --context "kind-$name" -n observe "$@"
    ;;
  grafana)
    read_name
    exec kubectl --context "kind-$name" -n observe port-forward --address=127.0.0.1 svc/grafana 3000:3000
    ;;
  down)
    if [[ ! -f $name_file ]]; then echo "No recorded lab cluster"; exit 0; fi
    read_name
    kind delete cluster --name "$name" --kubeconfig "$KUBECONFIG"
    rm -f "$KUBECONFIG" "$name_file" .state/password .state/kubelet.crt
    rmdir .state
    ;;
  *) echo "Usage: bash lab.sh tools|rules|up|k|grafana|down"; exit 2 ;;
esac
