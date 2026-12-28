import json
import unittest
from unittest.mock import patch

from render import COMPONENTS, IMAGES, STACK, render
from verify import log_proof, trace_proof, query_panels


class Stack(unittest.TestCase):
    def setUp(self):
        self.node = "observe-112233445566-control-plane"
        self.items = render(self.node, "192.0.2.2", self.node, "-----BEGIN CERTIFICATE-----")["items"]

    def objects(self, kind):
        return {x["metadata"]["name"]: x for x in self.items if x["kind"] == kind}

    def test_bindings(self):
        services = self.objects("Service")
        deployments = self.objects("Deployment")
        self.assertEqual(set(services), set(deployments))
        self.assertEqual(set(services), set(COMPONENTS))
        for name, service in services.items():
            template = deployments[name]["spec"]["template"]
            self.assertEqual(service["spec"]["selector"], template["metadata"]["labels"])
            spec = template["spec"]
            c = spec["containers"][0]
            ports = {x["name"]: x["containerPort"] for x in c["ports"]}
            for p in service["spec"]["ports"]:
                self.assertEqual(ports[p["targetPort"]], p["port"])
            self.assertTrue(spec["securityContext"]["runAsNonRoot"])
            self.assertEqual(spec["automountServiceAccountToken"], name == "prometheus")
            for vol in spec["volumes"]:
                if "configMap" in vol:
                    self.assertIn(vol["configMap"]["name"], self.objects("ConfigMap"))

    def test_reader(self):
        rules = self.objects("ClusterRole")["observe-kubelet-metrics"]["rules"]
        self.assertEqual(rules, [{"apiGroups": [""], "resources": ["nodes/metrics"],
                                  "resourceNames": [self.node], "verbs": ["get"]}])
        cfg = self.objects("ConfigMap")["prometheus-settings"]["data"]["prometheus.yaml"]
        self.assertNotIn("insecure_skip_verify", cfg)
        self.assertNotIn("NODE_", cfg)
        self.assertIn("192.0.2.2:10250", cfg)

    def test_reject_other_node(self):
        with self.assertRaises(ValueError):
            render("prod", "192.0.2.9", "prod", "")

    def test_dashboard_contract(self):
        for uid in ("shop-slo", "cluster-resources"):
            board = json.loads((STACK / (uid + ".json")).read_text())
            self.assertEqual(board["uid"], uid)
            self.assertEqual(len({p["id"] for p in board["panels"]}), 8)
            for p in board["panels"]:
                self.assertEqual(p["datasource"]["uid"], "prom")
                self.assertTrue(p["targets"][0]["expr"])

    def test_image_pins(self):
        for ref in IMAGES.values():
            self.assertRegex(ref, r"@sha256:[0-9a-f]{64}$")

    @patch("verify.get")
    def test_panel_query_validation(self, get):
        rows = [{"value": [0, "0"]}]

        def proxy(service, endpoint, params=None):
            self.assertEqual(service, "grafana")
            if endpoint.startswith("/api/dashboards/uid/"):
                uid = endpoint.split("/")[-1]
                return {"dashboard": json.loads((STACK / (uid + ".json")).read_text())}
            self.assertEqual(endpoint, "/api/datasources/proxy/uid/prom/api/v1/query")
            self.assertTrue(params["query"])
            return {"data": {"result": rows}}

        get.side_effect = proxy
        self.assertIn("16 panels", query_panels())
        with patch("builtins.print"):
            rows[0]["value"][1] = "NaN"
            self.assertFalse(query_panels())
            rows.clear()
            self.assertFalse(query_panels())

    @patch("verify.get")
    def test_both_services_required(self, get):
        get.return_value = {"data": {"result": [{"stream": {"service_name": "checkout"},
                                               "values": [["0", "trace_id=abc status=503"]]}]}}
        self.assertFalse(log_proof("abc"))
        get.return_value = {"batches": []}
        self.assertFalse(trace_proof("abc"))


if __name__ == "__main__":
    unittest.main()
