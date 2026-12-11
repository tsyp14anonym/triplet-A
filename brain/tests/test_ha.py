"""The HA pair behind Traefik (plan step S3.3) and the Kubernetes manifests (S3.4): their shape, parsed, without Docker or a cluster."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
HA = yaml.safe_load((ROOT / "docker-compose.ha.yml").read_text())
ROUTES = yaml.safe_load((ROOT / "deploy/traefik/ha.yml").read_text())


def test_the_api_goes_only_to_the_leader_even_while_the_guardian_is_out():
    service = ROUTES["http"]["services"]["brain"]["loadBalancer"]
    assert [s["url"] for s in service["servers"]] == ["http://brain-a:8002", "http://brain-b:8002"]
    assert service["healthCheck"]["path"] == "/leader"  # /readyz is 503 on a leader with no Guardian too: Traefik would route nowhere
    assert ROUTES["http"]["routers"]["brain"]["service"] == "brain"


def test_the_push_listener_is_passed_through_so_the_brain_itself_checks_the_twins_certificate():
    router = ROUTES["tcp"]["routers"]["push"]
    assert router["tls"] == {"passthrough": True} and router["service"] == "push"
    service = ROUTES["tcp"]["services"]["push"]["loadBalancer"]
    assert [s["address"] for s in service["servers"]] == ["brain-a:8741", "brain-b:8741"]
    assert "healthCheck" in service  # connect-only: the S3.2 standby does not listen, so only the leader is healthy


def test_the_ha_stack_runs_two_brains_behind_one_traefik_on_loopback():
    services = HA["services"]
    assert {"traefik", "brain-a", "brain-b"} <= set(services)
    entrypoints = " ".join(services["traefik"]["command"])
    assert "--entrypoints.push.address=:8741" in entrypoints and "--entrypoints.web.address=:80" in entrypoints
    assert any(v.startswith("./deploy/traefik/ha.yml:") for v in services["traefik"]["volumes"])
    for name, service in services.items():
        for port in service.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), (name, port)
    assert not services["brain-a"].get("ports") and not services["brain-b"].get("ports")  # reached only through Traefik
    # Leader election (S3.2) on one Postgres store (S3.1): brain-b is a hot standby, started with brain-a.
    assert "profiles" not in services["brain-b"]
    for brain in ("brain-a", "brain-b"):
        dsn = services[brain]["environment"]["BRAIN_STATE_FILE"]
        assert dsn.startswith("postgresql://") and "@postgres:" in dsn and ":" not in dsn.split("//")[1].split("@")[0]  # no password in it
        assert "PGPASSWORD" in services[brain]["environment"]
        assert services[brain]["depends_on"]["postgres"] == {"condition": "service_healthy"}
    assert "healthcheck" in services["postgres"] and not services["postgres"].get("ports")


K8S = [d for f in sorted((ROOT / "deploy/k8s").glob("*.yaml")) for d in yaml.safe_load_all(f.read_text()) if d]


def test_kubernetes_runs_two_brains_probed_for_life_and_readiness_and_never_autoscales_them():
    kinds = {d["kind"]: d for d in K8S}
    assert set(kinds) == {"Deployment", "Service", "PodDisruptionBudget"}  # no HorizontalPodAutoscaler: the plan forbids scaling the decision core
    deployment = kinds["Deployment"]
    assert deployment["spec"]["replicas"] == 2
    labels = deployment["spec"]["template"]["metadata"]["labels"]
    assert deployment["spec"]["selector"]["matchLabels"] == labels
    assert kinds["Service"]["spec"]["selector"] == labels and kinds["PodDisruptionBudget"]["spec"]["selector"]["matchLabels"] == labels
    assert kinds["PodDisruptionBudget"]["spec"]["minAvailable"] == 1
    container = deployment["spec"]["template"]["spec"]["containers"][0]
    assert container["livenessProbe"]["httpGet"]["path"] == "/livez" and container["readinessProbe"]["httpGet"]["path"] == "/leader"  # /readyz is 503 on a leader with no Guardian: no pod would be ready
    ports = {p["name"]: p["containerPort"] for p in container["ports"]}
    assert {p["targetPort"] for p in kinds["Service"]["spec"]["ports"]} <= set(ports)
