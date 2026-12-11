"""The root docker-compose.yml starts the Twin and the Brain on this machine, with the Guardian's Kafka and Vault remote: it must notice when the other teams' files move under it."""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "docker-compose.yml"
pytestmark = pytest.mark.skipif(not (ROOT / "guardian").is_dir() or not (ROOT / "twin").is_dir(), reason="needs the whole repository")


class Loader(yaml.SafeLoader):
    pass


for tag in ("!reset", "!override"):  # Compose's own merge tags: the value is what matters here
    Loader.add_constructor(tag, lambda loader, node: loader.construct_object(yaml.ScalarNode("tag:yaml.org,2002:null", "null")) if isinstance(node, yaml.ScalarNode)
                           else (loader.construct_sequence(node) if isinstance(node, yaml.SequenceNode) else loader.construct_mapping(node, deep=True)))


def city() -> dict:
    return yaml.load(COMPOSE.read_text(encoding="utf-8"), Loader)  # noqa: S506 - our own file, with the safe loader's types only


def test_the_files_the_compose_mounts_from_the_other_teams_are_still_there():
    for name, service in city()["services"].items():
        for volume in service.get("volumes") or []:
            if isinstance(volume, str) and volume.startswith("./") and ":" in volume:
                source = volume.split(":", 1)[0]
                assert (ROOT / source).exists() or "brain-vault" in source or source in ("./logs", "./brain/state", "./brain/logs"), (name, source)
    assert (ROOT / "twin/deploy/vault/agent.hcl").is_file() and (ROOT / "deploy/brain-vault/agent.hcl").is_file()


def test_the_twin_script_still_finds_the_lines_it_rewrites_in_the_twins_conf_and_the_brains_config():
    import re

    conf = (ROOT / "twin/twin.conf").read_text(encoding="utf-8")
    for line in ("guardian_public_key = ", "role_id_file = ", "secret_id_file = ", "secrets_dir = ", "agent_name = "):
        assert re.search(rf"^{line}", conf, re.MULTILINE), line
    assert "[kafka]" in conf and "[vault]" in conf and "[encryption]" in conf and "[streams]" in conf and "[kafka_client]" in conf
    assert re.search(r"^    bootstrap: ", (ROOT / "brain/config/partners.prod.yaml").read_text(encoding="utf-8"), re.MULTILINE)


def test_what_the_setup_borrows_from_the_twins_launcher_is_still_there():
    launcher = (ROOT / "twin/src/tools/layers/layers.py").read_text(encoding="utf-8")

    for used in ("def credentials(", "def generate(", "def hmac(", "def run_process(", "self.brain_venv", "self.guardian_venv", "class Layers"):
        assert used in launcher, used
    assert (ROOT / "twin/src/tools/mcp/make_keys.py").is_file()


def test_no_secret_is_written_in_the_compose_file_and_every_published_port_stays_on_this_machine():
    text = COMPOSE.read_text(encoding="utf-8")

    assert "password:" not in text.lower().replace("postgres_password_file:", "") and "BEGIN " not in text
    for name, service in city()["services"].items():
        assert all(str(port).startswith("127.0.0.1:") for port in service.get("ports") or []), (name, service.get("ports"))


def test_the_extra_units_fit_the_twins_depot_file_as_it_is_now():
    import copy
    import importlib.util
    import json

    spec = importlib.util.spec_from_file_location("more_units", ROOT / "deploy/city/more_units.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    depots = copy.deepcopy(json.loads((ROOT / "twin/src/sumo/emergency_depots.json").read_text(encoding="utf-8"))["depots"])
    taken = {u["unit"] for d in depots for u in (d.get("bays") or []) + (d.get("patrol_units") or [])}

    assert module.add(depots) == 8
    assert not taken & {u for units in module.EXTRA.values() for u in units}  # no name the Twin already uses


def test_the_workaround_for_the_twins_thread_crash_still_applies_to_their_file():
    import importlib.util

    spec = importlib.util.spec_from_file_location("steady_city", ROOT / "deploy/city/steady_city.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    fixed = module.steady((ROOT / "twin/src/scripts/sim_api.gd").read_text(encoding="utf-8"))

    assert "WorkerThreadPool.add_task" not in fixed and "(func() -> void:" in fixed and '"result": result})).call()' in fixed


def _load(path: str, name: str):
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # a dataclass looks its module up by name
    spec.loader.exec_module(module)
    return module


def test_a_call_the_twin_raises_reaches_the_guardian_signed_as_it_checks_readings(tmp_path, monkeypatch):
    import base64
    import json
    from types import SimpleNamespace

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    monkeypatch.syspath_prepend(str(ROOT / "twin/src/tools/guardian"))
    feed_module = _load("twin/src/tools/guardian/guardian_feed.py", "twins_feed")
    calls = _load("deploy/city/calls_to_guardian.py", "calls_to_guardian")
    sent, reported = [], []

    class Feed(feed_module.Feed):
        pass

    class Gateway:
        def _report(self, incident, requests):
            reported.append(len(sent))  # how many had gone to the Guardian when the Brain was told

    calls.install(Gateway, Feed, lambda link: SimpleNamespace(produce=lambda topic, key, value: sent.append((topic, key, json.loads(value))), poll=lambda timeout: 0))
    feed = Feed(SimpleNamespace(key_seed=tmp_path / "seed", origin_lat=36.8, origin_lon=10.2))
    gateway = Gateway()
    gateway.guardian_link = SimpleNamespace(feed=feed, conf=SimpleNamespace(kafka=SimpleNamespace(ingest_topic="telemetry-ingest")))
    assert feed.public_key("call-INC-0001-R1") is None  # only a call that was raised has a key

    gateway._report({"id": "INC-0001"}, [{"id": "INC-0001-R1", "location": {"x": 10.0, "z": 5.0}}, {"id": "INC-0001-R2"}])

    assert reported == [2] and [(t, k) for t, k, _ in sent] == [("telemetry-ingest", "call-INC-0001-R1"), ("telemetry-ingest", "call-INC-0001-R2")]
    body = dict(sent[0][2])
    key = Ed25519PublicKey.from_public_bytes(base64.b64decode(feed.public_key("call-INC-0001-R1")))
    key.verify(base64.b64decode(body.pop("sig")), json.dumps(body, sort_keys=True, separators=(",", ":")).encode())  # their verifier's bytes
    # and it has what their stream job asks of a reading
    theirs = (ROOT / "guardian/src/guardian_layer/models/telemetry.py").read_text(encoding="utf-8")
    required = [line.split(":")[0].strip() for line in theirs.split("class TwinSensorReading(BaseModel):")[1].split("\n\n")[0].splitlines() if ":" in line and "=" not in line]
    assert required and set(required) <= set(body) | {"status"}


def test_the_hooks_into_the_twins_gateway_are_still_there():
    gateway = (ROOT / "twin/src/tools/mcp/twin_gateway.py").read_text(encoding="utf-8")
    assert "def _report(self, incident: dict, requests: list[dict])" in gateway and "self.guardian_link" in gateway
    assert "def public_key(self, device_id: str)" in (ROOT / "twin/src/tools/guardian/guardian_feed.py").read_text(encoding="utf-8")
    assert "/city/calls_to_guardian.py" in (ROOT / "deploy/city/twin.sh").read_text(encoding="utf-8")
    assert "deploy/city/calls_to_guardian.py" in (ROOT / "deploy/city/Dockerfile.twin").read_text(encoding="utf-8")


def test_the_brain_container_runs_the_production_config_with_this_machines_keys(monkeypatch):
    run = _load("deploy/city/run.py", "city_run")
    monkeypatch.setattr(run, "APP", ROOT / "brain")

    partners = run.production()

    assert partners["twin"]["tls"]["ca"] == "/city/twin/keys/triplet-ca.cert.pem"  # not the Twin team's, valid for their machine only
    guardian = partners["guardian"]
    assert guardian["adapter"] == "kafka" and "emergency_call" not in guardian["unjudged_types"] and "unit_status" in guardian["unjudged_types"]
    assert 4000 < guardian["verdict_deadline_ms"] < 10000  # past the stream job's delay, inside the Twin's wait
    assert run.mock_guardian(partners)["guardian"]["adapter"] == "rest"


class _Lights:
    """Two approaches, lane `n` green and lane `e` red, with a queue on each."""

    def __init__(self, green=0, red=0, state="Gr", program="0"):
        from types import SimpleNamespace

        self.halting, self.set, self.phase, self.now = {"n_0": green, "e_0": red}, [], 0, 0.0
        self.simulation = SimpleNamespace(getTime=lambda: self.now)
        self.lane = SimpleNamespace(getLastStepHaltingNumber=lambda lane: self.halting[lane])
        self.trafficlight = SimpleNamespace(getPhase=lambda tls: self.phase, getProgram=lambda tls: program, getRedYellowGreenState=lambda tls: state,
                                            getControlledLinks=lambda tls: [[("n_0", "x", "")], [("e_0", "y", "")]], setPhaseDuration=lambda tls, s: self.set.append(s))


def test_a_favoured_signal_stretches_a_queued_green_cuts_an_empty_one_and_leaves_amber_and_emergencies_alone():
    signals = _load("deploy/city/signal_control.py", "signal_control")

    def run(lights, seconds=120):
        favour = signals.Favour()
        favour.ask(["J1"], seconds, now=0.0)
        favour.step(lights)
        favour.step(lights)  # the same phase again: nothing more
        return lights.set

    assert run(_Lights(green=5, red=1)) == [signals.GREEN_S]
    assert run(_Lights(green=1, red=6)) == [signals.CUT_S]
    assert run(_Lights(green=0, red=0)) == []
    assert run(_Lights(green=5, state="yr")) == []        # the programme's own amber is kept
    assert run(_Lights(green=5, program="online")) == []  # held for an emergency unit
    over = _Lights(green=5)
    over.now = 500.0
    assert run(over) == []


def test_only_the_signals_of_the_asked_sector_are_favoured():
    signals = _load("deploy/city/signal_control.py", "signal_control_sectors")
    junctions = [{"controller": "J1", "x": 10.0, "y": 10.0}, {"controller": "J2", "x": 190.0, "y": 10.0}]

    assert signals.controllers_in(junctions, lambda x, y: (x - 100, y), {"A": [-90, 10], "B": [90, 10]}, "B") == ["J2"]


def test_the_signal_command_is_the_brains_alone_and_reaches_sumo():
    from types import SimpleNamespace

    signals = _load("deploy/city/signal_control.py", "signal_control_gateway")
    sent = []

    class Server:
        def _build_tools(self):
            return []

    class Gateway:
        def _allow_list(self, identity):
            return ["read_only"] if identity in ("city-brain", "guardian") else None

        def role_of(self, identity):
            return {"city-brain": "brain"}.get(identity, identity)

    signals.install_gateway(Gateway, Server, lambda name, description, schema, handler, read_only: SimpleNamespace(name=name, handler=handler, read_only=read_only), sent.append)
    tool = Server()._build_tools()[0]
    server = SimpleNamespace(sim=SimpleNamespace(request=lambda name: {"sectors": [{"sector": "B", "centre": {"x": 1, "z": 2}}]}))

    assert (tool.name, tool.read_only) == ("favour_signals", False)
    assert "favour_signals" in Gateway()._allow_list("city-brain") and "favour_signals" not in Gateway()._allow_list("guardian") and Gateway()._allow_list("stranger") is None
    assert "applied" in tool.handler(server, {"sector": "B", "seconds": 9999})
    assert sent == [{"command": "favour_signals", "sector": "B", "centres": {"B": [1, 2]}, "seconds": 600}]


def test_the_hooks_for_the_signal_command_are_still_in_the_twins_files():
    bridge = (ROOT / "twin/src/scripts/sumo_bridge.py").read_text(encoding="utf-8")
    for hook in ("def apply_operator_command(command: dict, traci_module", "def poll_operator_commands(receiver", "def main()", "NET"):
        assert hook in bridge, hook
    assert "def to_world(self, x: float, y: float)" in (ROOT / "twin/src/scripts/netmap.py").read_text(encoding="utf-8")
    server = (ROOT / "twin/src/tools/mcp/city_mcp_server.py").read_text(encoding="utf-8")
    assert "def _build_tools(self)" in server and "def _allow_list(self, identity: str)" in (ROOT / "twin/src/tools/mcp/twin_gateway.py").read_text(encoding="utf-8")
    assert "/city/signal_control.py" in (ROOT / "deploy/city/twin.sh").read_text(encoding="utf-8")
    assert "deploy/city/signal_control.py" in (ROOT / "deploy/city/Dockerfile.twin").read_text(encoding="utf-8")


def test_the_simulated_sensors_get_instrument_noise_and_counts_and_states_do_not():
    noise = _load("deploy/city/instrument_noise.py", "instrument_noise")

    fixed = noise.noisy((ROOT / "twin/src/scripts/environment_system.gd").read_text(encoding="utf-8"))

    assert "randfn(0.0, 0.1)" in fixed and 'not metric in ["vehicle_count", "supply_status", "wind_direction"]' in fixed
    assert "snappedf(value, 0.01)" in fixed and 'return {"value":snappedf(value, 0.1), "unit":unit}' not in fixed
    assert "deploy/city/instrument_noise.py" in (ROOT / "deploy/city/Dockerfile.twin").read_text(encoding="utf-8")
