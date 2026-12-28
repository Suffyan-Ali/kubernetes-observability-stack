"""Generate standard Kubernetes JSON from reviewed config files and a kind node identity."""
import ipaddress
import json
from pathlib import Path
import re
import sys

STACK = Path(__file__).resolve().parent / "stack"
NAMESPACE = "observe"
IMAGES = json.loads((STACK / "images.json").read_text())
SHOP = "observe.local/shop:v1"
# Port, readiness path, memory limit (MiB), command arguments.
COMPONENTS = {
    "checkout": (8080, "/health", 96, []),
    "inventory": (8080, "/health", 96, []),
    "traffic": (8080, "/health", 64, []),
    "inbox": (8080, "/health", 64, []),
    "prometheus": (9090, "/-/ready", 640, [
        "--config.file=/config/prometheus.yaml", "--storage.tsdb.path=/data/tsdb",
        "--storage.tsdb.retention.time=3h", "--storage.tsdb.retention.size=500MB"]),
    "alertmanager": (9093, "/-/ready", 160, [
        "--config.file=/config/alertmanager.yaml", "--storage.path=/data/alerts", "--cluster.listen-address="]),
    "collector": (13133, "/", 256, ["--config=/config/collector.yaml"]),
    "loki": (3100, "/ready", 768, ["-config.file=/config/loki.yaml"]),
    "tempo": (3200, "/ready", 768, ["-config.file=/config/tempo.yaml"]),
    "grafana": (3000, "/api/health", 640, []),
}


def obj(kind, name, **fields):
    version = "v1"
    meta = {"name": name, "namespace": NAMESPACE}
    if kind == "Deployment":
        version = "apps/v1"
    if kind.startswith("ClusterRole"):
        version = "rbac.authorization.k8s.io/v1"
        del meta["namespace"]
    return dict(apiVersion=version, kind=kind, metadata=meta, **fields)


def component(name, files):
    port, path, mem, args = COMPONENTS[name]
    labels = {"app": name}
    ports = {"http": port}
    if name in ("collector", "tempo"):
        ports["otlp"] = 4318
    resources = []
    volumes, mounts = [], []

    def mount(volume, location, source, ro=False):
        volumes.append({"name": volume, **source})
        mounts.append({"name": volume, "mountPath": location, "readOnly": ro})

    def config(key, location, names):
        cm = name + "-" + key
        resources.append(obj("ConfigMap", cm, data={k: files[k] for k in names}))
        mount(key, location, {"configMap": {"name": cm}}, True)

    env = {"GOMAXPROCS": "2"}
    if name not in IMAGES:
        env["ROLE"] = name
    elif name == "grafana":
        config("sources", "/etc/grafana/provisioning/datasources", ["datasources.yaml"])
        config("provider", "/etc/grafana/provisioning/dashboards", ["provider.yaml"])
        config("boards", "/dashboards", ["shop-slo.json", "cluster-resources.json"])
        env.update(GF_ANALYTICS_REPORTING_ENABLED="false", GF_ANALYTICS_CHECK_FOR_UPDATES="false",
                   GF_NEWS_NEWS_FEED_ENABLED="false", GF_PLUGINS_PREINSTALL_DISABLED="true",
                   GF_USERS_ALLOW_SIGN_UP="false", GF_AUTH_ANONYMOUS_ENABLED="false")
    else:
        names = [name + ".yaml"]
        if name == "prometheus":
            names += ["rules.yaml", "kubelet.crt"]
        config("settings", "/config", names)
    if name in IMAGES:
        mount("scratch", "/tmp", {"emptyDir": {"sizeLimit": "128Mi"}})
        mount("data", "/var/lib/grafana" if name == "grafana" else "/data",
              {"emptyDir": {"sizeLimit": "2Gi"}})
    variables = [{"name": key, "value": val} for key, val in env.items()]
    if name == "grafana":
        variables.append({"name": "GF_SECURITY_ADMIN_PASSWORD", "valueFrom": {
            "secretKeyRef": {"name": "grafana-login", "key": "password"}}})
    container = {
        "name": name, "image": IMAGES.get(name, SHOP),
        "imagePullPolicy": "IfNotPresent" if name in IMAGES else "Never",
        "args": args, "env": variables, "volumeMounts": mounts,
        "ports": [{"name": key, "containerPort": n} for key, n in ports.items()],
        "resources": {"requests": {"cpu": "40m", "memory": f"{min(128, mem // 3)}Mi"},
                      "limits": {"memory": f"{mem}Mi", "cpu": "1200m"}},
        "readinessProbe": {"httpGet": {"path": path, "port": "http"}, "periodSeconds": 3, "timeoutSeconds": 2},
        "securityContext": {"allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]},
                            "readOnlyRootFilesystem": name not in IMAGES},
    }
    uid = 472 if name == "grafana" else 10001
    pod = {
        "securityContext": {"runAsNonRoot": True, "runAsUser": uid, "runAsGroup": uid, "fsGroup": uid,
                            "seccompProfile": {"type": "RuntimeDefault"}},
        "automountServiceAccountToken": name == "prometheus",
        "serviceAccountName": "metrics-reader" if name == "prometheus" else "default",
        "volumes": volumes, "containers": [container],
    }
    resources.append(obj("Service", name, spec={"selector": labels,
                         "ports": [{"name": k, "port": n, "targetPort": k} for k, n in ports.items()]}))
    resources.append(obj("Deployment", name, spec={
        "replicas": 1, "strategy": {"type": "Recreate"}, "selector": {"matchLabels": labels},
        "template": {"metadata": {"labels": labels}, "spec": pod}}))
    return resources


def render(node, address, tls_name, cert):
    if not re.fullmatch("observe-[a-f0-9]{12}-control-plane", node):
        raise ValueError("expected the isolated observe cluster")
    ipaddress.IPv4Address(address)
    if tls_name not in (address, node) or not cert.startswith("-----BEGIN CERTIFICATE-----"):
        raise ValueError("expected the known node certificate and SAN")
    files = {p.name: p.read_text() for p in STACK.iterdir() if p.is_file()}
    files["kubelet.crt"] = cert
    for key, value in (("NODE_ADDRESS", address), ("NODE_NAME", node), ("NODE_TLS_NAME", tls_name)):
        files["prometheus.yaml"] = files["prometheus.yaml"].replace(key, value)
    reader = "observe-kubelet-metrics"
    group = "rbac.authorization.k8s.io"
    result = [
        obj("ServiceAccount", "metrics-reader"),
        obj("ClusterRole", reader, rules=[dict(apiGroups=[""], resources=["nodes/metrics"],
                                               resourceNames=[node], verbs=["get"])]),
        obj("ClusterRoleBinding", reader, roleRef={"apiGroup": group, "kind": "ClusterRole", "name": reader},
            subjects=[dict(kind="ServiceAccount", name="metrics-reader", namespace=NAMESPACE)]),
    ]
    for name in COMPONENTS:
        result.extend(component(name, files))
    return {"apiVersion": "v1", "kind": "List", "items": result}


if __name__ == "__main__":
    if len(sys.argv) == 1:
        host = "observe-000000000000-control-plane"
        result = render(host, "192.0.2.1", host, "-----BEGIN CERTIFICATE-----\npreview only")
    else:
        node, address, tls_name, file = sys.argv[1:]
        result = render(node, address, tls_name, Path(file).read_text())
    print(json.dumps(result, indent=2))
