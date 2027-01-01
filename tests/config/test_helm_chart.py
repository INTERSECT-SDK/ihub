"""Helm chart regressions; run with unittest discover -s tests/config -v."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

try:
    import yaml
except ImportError:  # PyYAML is optional; the tests skip without it.
    yaml = None

ROOT = Path(__file__).resolve().parents[2]
CHART = ROOT / "charts" / "ihub"
DEV_VALUES = CHART / "examples" / "values-dev-bypass.yaml"
UMBRELLA_VALUES = CHART / "examples" / "values-umbrella-existing-secret.yaml"
RELEASE = "staging"
# Nginx locations the chart does not route: Ollama and the LOTF MCP servers are
# host-specific extras in the production Compose stack.
UNROUTED_NGINX_LOCATIONS = {
    "/ihub_ollama/",
    "/lotf_mcp_damara/",
    "/lotf_mcp_mbe_dev/",
    "/lotf_mcp_mbe_prod/",
}


def helm(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["helm", *arguments], capture_output=True, text=True, timeout=60, check=False
    )


def render(values: Path = DEV_VALUES, *overrides: str) -> list[dict]:
    """Render the chart with an example values file and --set overrides."""
    arguments = ["template", RELEASE, str(CHART), "-f", str(values)]
    for override in overrides:
        arguments += ["--set", override]
    result = helm(*arguments)
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def find(docs: list[dict], kind: str, component: str) -> dict:
    matches = [
        doc
        for doc in docs
        if doc["kind"] == kind
        and doc["metadata"]["labels"].get("app.kubernetes.io/component") == component
    ]
    if len(matches) != 1:
        raise AssertionError(f"expected one {kind} for {component}, found {len(matches)}")
    return matches[0]


def routed_nginx_locations() -> set[str]:
    """Production Nginx locations the chart routes, without trailing slashes."""
    nginx = (ROOT / "apps" / "backend" / "nginx" / "default.conf").read_text()
    locations = set(re.findall(r"^\s*location\s+(\S+)\s*\{", nginx, re.MULTILINE))
    # Nested editor-save location shares the /api backend.
    locations.discard("/api/v1/contents/save/")
    return {location.rstrip("/") or "/" for location in locations - UNROUTED_NGINX_LOCATIONS}


def container(workload: dict) -> dict:
    return workload["spec"]["template"]["spec"]["containers"][0]


def env(workload: dict) -> dict[str, dict]:
    """Map each environment variable to its value or valueFrom entry."""
    return {item["name"]: item for item in container(workload)["env"]}


def value(workload: dict, name: str) -> str:
    return env(workload)[name]["value"]


@unittest.skipUnless(shutil.which("helm") and yaml, "Helm and PyYAML are required")
class HelmChartTests(unittest.TestCase):
    def test_examples_pass_helm_lint(self) -> None:
        for values in (DEV_VALUES, UMBRELLA_VALUES):
            with self.subTest(values=values.name):
                result = helm("lint", str(CHART), "-f", str(values))
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_app_version_tracks_the_release_version(self) -> None:
        chart = yaml.safe_load((CHART / "Chart.yaml").read_text())
        package = json.loads((ROOT / "package.json").read_text())
        self.assertEqual(chart["appVersion"], package["version"])

        server = find(render(), "Deployment", "server")
        self.assertEqual(
            container(server)["image"],
            f"ghcr.io/intersect-sdk/ihub-server:{package['version']}",
        )

    def test_deploys_ihub_services_but_not_umbrella_services(self) -> None:
        docs = render()
        workloads = {
            (doc["kind"], doc["metadata"]["labels"]["app.kubernetes.io/component"])
            for doc in docs
            if doc["kind"] in {"Deployment", "StatefulSet"}
        }
        self.assertEqual(
            workloads,
            {
                ("Deployment", "server"),
                ("Deployment", "ui"),
                ("Deployment", "marketplace"),
                ("Deployment", "docs"),
                ("Deployment", "mcp"),
                ("Deployment", "jupyterhub"),
                ("StatefulSet", "postgresql"),
                ("StatefulSet", "redis"),
                ("StatefulSet", "rustfs"),
            },
        )

    def test_image_pull_secrets_apply_to_every_workload(self) -> None:
        docs = render(DEV_VALUES, "imagePullSecrets[0].name=registry-auth")
        workloads = [doc for doc in docs if doc["kind"] in {"Deployment", "StatefulSet"}]
        for workload in workloads:
            with self.subTest(workload=workload["metadata"]["name"]):
                pod = workload["spec"]["template"]["spec"]
                self.assertEqual(pod.get("imagePullSecrets"), [{"name": "registry-auth"}])

    def test_release_named_after_the_chart_does_not_repeat_it(self) -> None:
        result = helm("template", "ihub", str(CHART), "-f", str(DEV_VALUES))
        self.assertEqual(result.returncode, 0, result.stderr)
        names = {doc["metadata"]["name"] for doc in yaml.safe_load_all(result.stdout) if doc}
        self.assertIn("ihub-server", names)
        self.assertNotIn("ihub-ihub-server", names)

    def test_server_and_hub_run_one_replica_replaced_on_upgrade(self) -> None:
        docs = render()
        for component in ("server", "jupyterhub"):
            with self.subTest(component=component):
                deployment = find(docs, "Deployment", component)
                self.assertEqual(deployment["spec"]["replicas"], 1)
                self.assertEqual(deployment["spec"]["strategy"], {"type": "Recreate"})

    def test_server_probes_use_liveness_and_readiness_endpoints(self) -> None:
        server = container(find(render(), "Deployment", "server"))
        self.assertEqual(server["livenessProbe"]["httpGet"]["path"], "/api/v1/healthcheck/live")
        self.assertEqual(server["readinessProbe"]["httpGet"]["path"], "/api/v1/healthcheck")

    def test_server_connects_to_in_release_services(self) -> None:
        server = find(render(), "Deployment", "server")
        self.assertEqual(value(server, "POSTGRESQL_HOST"), f"{RELEASE}-ihub-postgresql")
        self.assertEqual(value(server, "REDIS_HOST"), f"{RELEASE}-ihub-redis")
        self.assertEqual(
            value(server, "PROJECT_STORE_S3_ENDPOINT_URL"), f"http://{RELEASE}-ihub-rustfs:9000"
        )
        self.assertEqual(
            value(server, "JH_HOST"), f"http://{RELEASE}-ihub-jupyterhub:8000/ijupyterhub"
        )
        self.assertEqual(
            value(server, "OAUTH_CALLBACK_URL"), "http://localhost:8080/api/v1/auth/callback"
        )
        # Helm reads large numbers as floats; the server needs a plain integer.
        self.assertEqual(value(server, "PROJECT_FILE_UPLOAD_MAX_BYTES"), "10485760")

    def test_data_services_can_be_external(self) -> None:
        docs = render(
            DEV_VALUES,
            "postgresql.enabled=false",
            "postgresql.external.host=db.example.com",
            "redis.enabled=false",
            "redis.external.host=redis.example.com",
            "rustfs.enabled=false",
            "projectStore.endpointUrl=https://s3.example.com",
        )
        self.assertFalse([doc for doc in docs if doc["kind"] == "StatefulSet"])
        server = find(docs, "Deployment", "server")
        self.assertEqual(value(server, "POSTGRESQL_HOST"), "db.example.com")
        self.assertEqual(value(server, "REDIS_HOST"), "redis.example.com")
        self.assertEqual(value(server, "PROJECT_STORE_S3_ENDPOINT_URL"), "https://s3.example.com")

    def test_jupyterhub_spawns_notebooks_with_kubespawner(self) -> None:
        docs = render()
        hub = find(docs, "Deployment", "jupyterhub")
        version = yaml.safe_load((CHART / "Chart.yaml").read_text())["appVersion"]
        self.assertEqual(value(hub, "JUPYTERHUB_SPAWNER"), "kubernetes")
        self.assertEqual(
            value(hub, "KUBESPAWNER_IMAGE"), f"ghcr.io/intersect-sdk/ihub-notebook:{version}"
        )
        self.assertEqual(
            value(hub, "JUPYTERHUB_HUB_CONNECT_URL"), f"http://{RELEASE}-ihub-jupyterhub:8081"
        )
        self.assertEqual(value(hub, "IHUB_API_URL"), f"http://{RELEASE}-ihub-server:8000")

        pod = hub["spec"]["template"]["spec"]
        self.assertEqual(pod["serviceAccountName"], f"{RELEASE}-ihub-jupyterhub")
        # The image runs as 1000:100; the group must be able to write /data.
        self.assertEqual(pod["securityContext"]["fsGroup"], 100)

        role = find(docs, "Role", "jupyterhub")
        granted = {
            resource
            for rule in role["rules"]
            if {"create", "delete"} <= set(rule["verbs"])
            for resource in rule["resources"]
        }
        self.assertLessEqual({"pods", "persistentvolumeclaims"}, granted)
        binding = find(docs, "RoleBinding", "jupyterhub")
        self.assertEqual(binding["subjects"][0]["name"], pod["serviceAccountName"])

    def test_secrets_come_from_existing_secrets(self) -> None:
        docs = render(UMBRELLA_VALUES)
        server = env(find(docs, "Deployment", "server"))
        for name in ("POSTGRESQL_PASSWORD", "SESSION_SECRET", "CLIENT_SECRET", "JH_ADMIN_TOKEN"):
            with self.subTest(name=name):
                self.assertIn("secretKeyRef", server[name]["valueFrom"])
                self.assertNotIn("value", server[name])

    def test_required_credentials_fail_the_render(self) -> None:
        result = helm(
            "template", RELEASE, str(CHART), "-f", str(DEV_VALUES),
            "--set", "jupyterhub.adminToken.hardcoded=",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("jupyterhub.adminToken is required", result.stderr)

    def test_oauth_uses_browser_and_in_cluster_keycloak_urls(self) -> None:
        docs = render(UMBRELLA_VALUES)
        server = find(docs, "Deployment", "server")
        hub = find(docs, "Deployment", "jupyterhub")
        public = "https://keycloak.example.com/realms/intersect/protocol/openid-connect"
        internal = "http://intersect-keycloak/realms/intersect/protocol/openid-connect"
        self.assertEqual(value(server, "AUTH_MODE"), "oauth")
        self.assertEqual(value(server, "KEYCLOAK_AUTHORIZE_URL"), f"{public}/auth")
        self.assertEqual(value(server, "KEYCLOAK_TOKEN_URL"), f"{internal}/token")
        self.assertEqual(value(server, "KEYCLOAK_JWKS_URL"), f"{internal}/certs")
        self.assertEqual(value(hub, "OAUTH_AUTHORIZE_URL"), f"{public}/auth")
        self.assertEqual(value(hub, "OAUTH_USERDATA_URL"), f"{internal}/userinfo")
        self.assertEqual(
            value(hub, "JUPYTER_OAUTH_CALLBACK_URL"),
            "https://ihub.example.com/ijupyterhub/hub/oauth_callback",
        )
        self.assertEqual(value(hub, "JUPYTERHUB_SECURE_COOKIES"), "true")

    def test_only_read_write_once_volumes(self) -> None:
        rendered = yaml.safe_dump_all(render())
        self.assertNotIn("ReadWriteMany", rendered)
        hub = find(render(), "Deployment", "jupyterhub")
        self.assertNotIn("KUBESPAWNER_STORAGE_ACCESS_MODES", env(hub))

    def test_http_route_mirrors_the_production_nginx_locations(self) -> None:
        docs = render(UMBRELLA_VALUES)
        route = next(doc for doc in docs if doc["kind"] == "HTTPRoute")
        self.assertEqual(route["spec"]["hostnames"], ["ihub.example.com"])
        routed = {
            match["path"]["value"]: rule
            for rule in route["spec"]["rules"]
            for match in rule["matches"]
        }
        self.assertEqual(set(routed), routed_nginx_locations())

        # Nginx strips these prefixes before proxying.
        for prefix, replacement in (("/docs", "/"), ("/ihub_mcp", "/"), ("/api-docs", "/docs")):
            with self.subTest(prefix=prefix):
                rewrite = routed[prefix]["filters"][0]["urlRewrite"]["path"]
                self.assertEqual(rewrite["replacePrefixMatch"], replacement)
        # WebSockets and long-running requests, like Nginx's 86400s.
        for prefix in ("/api", "/ijupyterhub"):
            with self.subTest(prefix=prefix):
                self.assertEqual(routed[prefix]["timeouts"]["request"], "86400s")

    def test_http_route_is_off_by_default(self) -> None:
        self.assertFalse([doc for doc in render() if doc["kind"] == "HTTPRoute"])

    def test_ingress_mirrors_the_production_nginx_locations(self) -> None:
        docs = render(UMBRELLA_VALUES, "ingress.enabled=true", "ingress.className=nginx")
        ingresses = [doc for doc in docs if doc["kind"] == "Ingress"]
        # Path -> (annotations, backend service) across the Ingresses.
        routed = {}
        for ingress in ingresses:
            self.assertEqual(ingress["spec"]["ingressClassName"], "nginx")
            (rule,) = ingress["spec"]["rules"]
            self.assertEqual(rule["host"], "ihub.example.com")
            for path in rule["http"]["paths"]:
                prefix = path["path"].split("(")[0]
                routed[prefix] = (ingress["metadata"].get("annotations", {}), path["backend"]["service"])
        self.assertEqual(set(routed), routed_nginx_locations())
        self.assertEqual(routed["/api"][1], {"name": f"{RELEASE}-ihub-server", "port": {"number": 8000}})

        # ingress-nginx strips these prefixes, like Nginx and the HTTPRoute.
        for prefix, target in (("/docs", "/$2"), ("/ihub_mcp", "/$2"), ("/api-docs", "/docs$1")):
            with self.subTest(prefix=prefix):
                annotations = routed[prefix][0]
                self.assertEqual(annotations["nginx.ingress.kubernetes.io/rewrite-target"], target)
        # WebSockets and long-running requests, and the editor's save body
        # limit (2 * upload limit + 1070 bytes), like the Compose Nginx.
        for prefix in ("/api", "/ijupyterhub"):
            with self.subTest(prefix=prefix):
                annotations = routed[prefix][0]
                self.assertEqual(annotations["nginx.ingress.kubernetes.io/proxy-read-timeout"], "86400")
                self.assertEqual(annotations["nginx.ingress.kubernetes.io/proxy-send-timeout"], "86400")
                self.assertEqual(annotations["nginx.ingress.kubernetes.io/proxy-body-size"], "20972590")
                self.assertNotIn("nginx.ingress.kubernetes.io/rewrite-target", annotations)

    def test_ingress_is_off_by_default(self) -> None:
        self.assertFalse([doc for doc in render() if doc["kind"] == "Ingress"])


if __name__ == "__main__":
    unittest.main()
