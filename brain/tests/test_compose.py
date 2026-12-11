"""The Compose file is the only deployment: keep its shape (profiles, loopback-only ports, the full config) from drifting."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text())


def test_both_stores_start_with_the_core_profile():
    services = COMPOSE["services"]
    assert set(services) >= {"brain", "twin", "guardian", "neo4j", "qdrant"}
    assert "core" in services["neo4j"]["profiles"] and "core" in services["qdrant"]["profiles"]
    assert "core" in services["brain"]["profiles"] and "full" in services["brain"]["profiles"]


def test_every_published_port_is_on_loopback():
    for name, service in COMPOSE["services"].items():
        for port in service.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), (name, port)


def test_the_full_config_reaches_both_stores_by_service_name():
    graph = yaml.safe_load((ROOT / "deploy/compose/partners.full.yaml").read_text())["graph"]
    assert graph["backend"] == "neo4j" and graph["uri"] == "bolt://neo4j:7687" and graph["qdrant_url"] == "http://qdrant:6333"


OBS = yaml.safe_load((ROOT / "deploy/compose/observability.yaml").read_text())
GRAFANA = ROOT / "deploy/grafana"


def test_the_observability_services_are_opt_in_and_on_loopback():
    assert set(OBS["services"]) == {"traefik", "prometheus", "loki", "promtail", "jaeger", "grafana"}
    for name, service in OBS["services"].items():
        assert service["profiles"] == ["obs"], name
        for port in service.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), (name, port)


def test_the_compose_file_includes_the_observability_stack():
    # The triplet's root compose file is shared by every team, so the Brain's tests do not assert what it contains.
    assert {"path": "deploy/compose/observability.yaml"} in COMPOSE["include"]


def test_prometheus_scrapes_the_brain_where_it_listens_and_every_target_is_a_service():
    scrape = yaml.safe_load((GRAFANA / "prometheus.yml").read_text())["scrape_configs"]
    targets = {job["job_name"]: job["static_configs"][0]["targets"][0] for job in scrape}
    services = set(OBS["services"]) | set(COMPOSE["services"]) | {"localhost"}

    assert targets["city-brain"] == "brain:8002"
    assert {t.split(":")[0] for t in targets.values()} <= services


def test_traefik_routes_every_screen_to_a_service_in_the_stack():
    dynamic = yaml.safe_load((ROOT / "deploy/traefik/dynamic.yml").read_text())["http"]
    hosts = {r["service"]: r["rule"] for r in dynamic["routers"].values()}
    known = set(OBS["services"]) | set(COMPOSE["services"])

    assert {"brain", "grafana", "prometheus", "jaeger", "neo4j", "qdrant"} <= set(dynamic["services"])
    assert all(url["url"].split("//")[1].split(":")[0] in known for s in dynamic["services"].values() for url in s["loadBalancer"]["servers"])
    assert all("localhost" in rule for rule in hosts.values())


def test_every_dashboard_panel_reads_a_provisioned_datasource():
    import json

    provisioned = {d["uid"] for d in yaml.safe_load((GRAFANA / "provisioning/datasources/prometheus.yml").read_text())["datasources"]}
    def panels(items):
        for panel in items:
            yield from panels(panel.get("panels", [])) if panel["type"] == "row" else [panel]

    dashboards = list((GRAFANA / "dashboards").glob("*.json"))
    assert [d.name for d in dashboards] == ["city-brain.json"]  # one dashboard: a status strip, then rows that open
    dashboard = json.loads(dashboards[0].read_text())
    found = list(panels(dashboard["panels"]))
    assert found and {p["datasource"]["uid"] for p in found} <= provisioned
    assert {"City Brain screen", "Traces", "City Graph: latest decision"} <= {link["title"] for link in dashboard["links"]}


# Metrics the Resilience row reads that observability.py does not export yet, and who adds each (plan steps).
PENDING_METRICS = {
    "brain_loop_lag_seconds",            # S1.4, the loop-lag gauge (another worker)
    "brain_invariant_violations_total",  # S4.1, the invariant checker (another worker)
    "brain_handling_seconds_bucket",     # a per-reading handling histogram for the p99: no plan step owns it yet
}


def test_the_resilience_row_reads_only_metrics_the_brain_exports_or_that_are_on_their_way():
    import json
    import re

    dashboard = json.loads((GRAFANA / "dashboards/city-brain.json").read_text())
    row = next(p for p in dashboard["panels"] if p["type"] == "row" and p["title"].startswith("Resilience"))
    titles = {p["title"] for p in row["panels"]}
    assert {"Invariant violations", "Call-answer SLI", "Handling p99 (s)", "Event-loop lag (s)", "Guardian breaker",
            "Twin inbox", "Actuator call time (s)", "Deferrals by design"} <= titles
    big = next(p for p in row["panels"] if p["title"] == "Invariant violations")
    assert big["type"] == "stat" and big["gridPos"]["h"] >= 8

    exported = set(re.findall(r"brain_[a-z_]+", (ROOT / "src/brain/observability.py").read_text()))
    used = {m for p in row["panels"] for t in p["targets"] for m in re.findall(r"brain_[a-z_]+", t["expr"])}
    assert used - exported <= PENDING_METRICS, used - exported - PENDING_METRICS
    assert 'brain_degraded{component=\\"guardian\\"}' in json.dumps(row)


def test_the_rows_below_the_status_strip_do_not_overlap():
    import json

    rows = [p for p in json.loads((GRAFANA / "dashboards/city-brain.json").read_text())["panels"] if p["type"] == "row"]
    assert [r["gridPos"]["y"] for r in rows] == list(range(4, 4 + len(rows)))
