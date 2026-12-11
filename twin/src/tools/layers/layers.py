#!/usr/bin/env python3
"""Runs the REAL City Brain and Guardian next to the twin (./run_control_room.sh without --mock). Everything it needs is in twin/layers.conf.

The two layers are the other teams' code, pulled read-only from the triplet repository; nothing in them is edited. This tool

  check        report what is missing (exit 1 when something is)
  prepare      pull the repository, generate the credentials and the configuration written for the other layers, build the Python environments
               and the Docker images (the first time this downloads several GB)
  docker-up    start the Guardian's Kafka cluster, its database and its stream services (Docker)
  docker-down  stop them again (the data stays)
  run NAME     run one host process in the foreground: 'orchestrator' (the Guardian's scoring service) or 'brain'
  wait         wait until the broker, the stream job, the Guardian's scoring service and the Brain all answer
  status       one line per part
  processes    the host processes the launcher starts (one name per line)

Standard library only; the launcher runs it with the twin's Python.
"""
from __future__ import annotations

import argparse
import configparser
import json
import os
import re
import secrets as token
import shlex
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
TWIN = HERE.parents[2]
CONF = TWIN / "layers.conf"
TWIN_CONF = TWIN / "twin.conf"
DEPLOY = TWIN / "deploy"

PASSWORDS = ["postgres_password", "postgres_grafana_password", "elastic_grafana_password", "kafka_broker_password", "kafka_admin_password", "kafka_client_password",
             "kafka_twin_password", "kafka_brain_password", "kafka_broadcast_password", "kafka_action_taker_password"]
SIGNING_KEY = "guardian_brain_private_key.pem"          # where the Guardian's scoring service looks for its Ed25519 signing key (<its repo>/secrets/)
BOOTSTRAP_HOST = "localhost:29094,localhost:29095,localhost:29096"


def say(text: str) -> None:
    print(f"  {text}", flush=True)


class Layers:
    def __init__(self) -> None:
        self.parser = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=("#", ";"))
        if not CONF.is_file():
            raise SystemExit(f"layers.conf not found: {CONF}")
        self.parser.read(CONF, encoding="utf-8")
        self.twin_parser = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=("#", ";"))
        self.twin_parser.read(TWIN_CONF, encoding="utf-8")
        self.remote = (TWIN / self.parser["remote"].get("directory", ".runtime/remote")).resolve()
        self.runtime = (TWIN / self.parser["runtime"].get("directory", ".runtime/layers")).resolve()
        self.secrets = self.runtime / "secrets"
        self.guardian = self.remote / "guardian"
        self.brain = self.remote / "brain"
        self.python = self.parser["runtime"].get("python", "3.12")
        self.network = self.parser["docker"].get("network", "shared-backend")
        self.compose_cmd = shlex.split(self.parser["docker"].get("compose", "docker compose"))
        self.brain_venv = self.runtime / "brain-venv"
        self.guardian_venv = self.runtime / "guardian-venv"

    # ------------------------------------------------------------------ helpers

    def conf(self, section: str, key: str, default: str = "") -> str:
        return self.parser.get(section, key, fallback=default).strip()

    def list(self, section: str, key: str) -> list[str]:
        return [item.strip() for item in self.conf(section, key).replace("\n", ",").split(",") if item.strip()]

    def secret(self, name: str) -> str:
        return (self.secrets / f"{name}.txt").read_text(encoding="utf-8").strip()

    def run(self, command: list[str], cwd: Path | None = None, env: dict | None = None, check: bool = True, quiet: bool = False, timeout: float | None = None) -> subprocess.CompletedProcess:
        merged = {**os.environ, **(env or {})}
        return subprocess.run(command, cwd=cwd, env=merged, check=check, timeout=timeout, **({"capture_output": True, "text": True} if quiet else {}))

    def uv(self) -> str | None:
        local = TWIN / ".runtime" / "uv" / "uv"
        return shutil.which("uv") or (str(local) if local.is_file() else None)

    def compose(self, *arguments: str, check: bool = True, quiet: bool = False, timeout: float | None = None) -> subprocess.CompletedProcess:
        base = self.compose_cmd + ["--project-directory", str(self.guardian), "--env-file", str(self.runtime / "guardian.env"), "-f", str(self.guardian / "docker-compose.yml"),
                                   "-f", str(self.runtime / "guardian.override.yml")]
        return self.run(base + list(arguments), cwd=self.guardian, check=check, quiet=quiet, timeout=timeout)

    def mcp_port(self) -> int:
        return int(self.twin_parser.get("guardian_mcp", "port", fallback="8002"))

    # ------------------------------------------------------------------ check

    def problems(self) -> list[str]:
        found: list[str] = []
        if not shutil.which("git"):
            found.append("git is not installed")
        if not shutil.which(self.compose_cmd[0]):
            found.append(f"'{self.compose_cmd[0]}' is not installed (Docker runs the Guardian's broker and stream job)")
        elif self.run(self.compose_cmd + ["version"], check=False, quiet=True).returncode != 0:
            found.append(f"'{' '.join(self.compose_cmd)}' does not work (is Docker running, and is your user allowed to use it?)")
        if not (self.remote / ".git").is_dir() or not (self.brain / "pyproject.toml").is_file() or not (self.guardian / "pyproject.toml").is_file():
            found.append(f"the Brain and the Guardian are not pulled yet ({self.conf('remote', 'url')})")
        missing = [name for name in PASSWORDS if not (self.secrets / f"{name}.txt").is_file()]
        if missing or not (self.secrets / SIGNING_KEY).is_file() or not (self.secrets / "guardian_signing.pub").is_file():
            found.append("the generated credentials are missing")
        if not (self.runtime / "guardian.override.yml").is_file() or not (self.runtime / "brain.partners.yaml").is_file():
            found.append("the configuration for the other layers has not been generated")
        try:
            import confluent_kafka  # noqa: F401
        except ImportError:
            found.append("the Kafka client (confluent-kafka) is not installed in the twin's Python environment")
        if not (self.brain_venv / "bin" / "brain").is_file() and not (self.brain_venv / "Scripts" / "brain.exe").is_file():
            found.append("the Brain's Python environment is not built")
        if self.conf("guardian", "orchestrator", "yes") == "yes" and not (self.guardian_venv / "bin" / "python").is_file() and not (self.guardian_venv / "Scripts" / "python.exe").is_file():
            found.append("the Guardian's Python environment is not built")
        guardian_python = self.guardian_venv / "bin" / "python"
        if guardian_python.is_file() and self.run([str(guardian_python), "-c", "import sklearn"], check=False, quiet=True).returncode != 0:
            found.append("the Guardian's Python environment lacks scikit-learn (its models need it)")
        if shutil.which(self.compose_cmd[0]) and self.run(["docker", "image", "inspect", "sensor-flink:1.20"], check=False, quiet=True).returncode != 0:
            found.append("the Guardian's stream-job image (sensor-flink:1.20) is not built")
        return found

    def check(self) -> int:
        found = self.problems()
        for problem in found:
            print(f"  ✖ {problem}")
        if not found:
            say(f"✔ the Brain and the Guardian are in place ({self.remote.relative_to(TWIN)}, {self.runtime.relative_to(TWIN)})")
        return 1 if found else 0

    # ------------------------------------------------------------------ prepare

    def prepare(self, update: bool = False) -> int:
        self.runtime.mkdir(parents=True, exist_ok=True)
        self.pull(update)
        self.credentials()
        self.generate()
        self.environments()
        self.images()
        say("✔ prepared")
        return 0

    def pull(self, update: bool) -> None:
        url, branch = self.conf("remote", "url"), self.conf("remote", "branch", "main")
        folders = self.list("remote", "folders") or ["brain", "guardian"]
        if not (self.remote / ".git").is_dir():
            say(f"pulling {folders} from {url} ({branch}) into {self.remote.relative_to(TWIN)}")
            self.remote.parent.mkdir(parents=True, exist_ok=True)
            self.run(["git", "clone", "--quiet", "--filter=blob:none", "--depth", "1", "--no-checkout", "--branch", branch, url, str(self.remote)])
        elif update or self.conf("remote", "update", "no") == "yes":
            say(f"updating {self.remote.relative_to(TWIN)} from {url}")
            self.run(["git", "fetch", "--quiet", "--depth", "1", "origin", branch], cwd=self.remote)
            self.run(["git", "reset", "--quiet", "--hard", "FETCH_HEAD"], cwd=self.remote, check=False)
        self.run(["git", "sparse-checkout", "set", "--cone", *folders], cwd=self.remote)
        self.fetch_blobs(folders)
        self.run(["git", "checkout", "--quiet", branch], cwd=self.remote, check=False)
        self.run(["git", "checkout", "--quiet", "FETCH_HEAD" if update else "HEAD", "--", *folders], cwd=self.remote, check=False)
        if not (self.brain / "pyproject.toml").is_file():
            raise SystemExit(f"{url} has no brain/pyproject.toml on branch {branch}: is this the triplet repository?")
        say(f"✔ {', '.join(folders)} at {self.run(['git', 'rev-parse', '--short', 'HEAD'], cwd=self.remote, quiet=True).stdout.strip()}")

    def fetch_blobs(self, folders: list[str]) -> None:
        """Download the folders' files in batches of 150 (one big request over a slow link can stall; a blobless clone does not know sizes up front)."""
        env = {"GIT_NO_LAZY_FETCH": "1"}
        listing = self.run(["git", "ls-tree", "-r", "-z", "HEAD", "--", *folders], cwd=self.remote, quiet=True, env=env).stdout
        wanted = []
        for entry in listing.split("\0"):
            if entry:
                meta, _path = entry.split("\t", 1)
                _mode, kind, sha = meta.split()
                if kind == "blob":
                    wanted.append(sha)
        for attempt in range(40):
            check = subprocess.run(["git", "cat-file", "--batch-check"], cwd=self.remote, input="\n".join(wanted), capture_output=True, text=True, env={**os.environ, **env}).stdout
            missing = [line.split()[0] for line in check.splitlines() if line.endswith(" missing")]
            if not missing:
                return
            if attempt == 0:
                say(f"downloading {len(missing)} files")
            try:
                subprocess.run(["git", "-c", "fetch.negotiationAlgorithm=noop", "fetch", "-q", "origin", "--no-tags", "--no-write-fetch-head", "--recurse-submodules=no", "--filter=blob:none", "--stdin"],
                               cwd=self.remote, input="\n".join(missing[:150]), text=True, timeout=240, check=False)
            except subprocess.TimeoutExpired:
                say("a download stalled; trying again")
        raise SystemExit("could not download the Brain and the Guardian (the connection kept stalling)")

    def credentials(self) -> None:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        self.secrets.mkdir(parents=True, exist_ok=True)
        os.chmod(self.secrets, 0o700)
        made = []
        for name in PASSWORDS:
            path = self.secrets / f"{name}.txt"
            if not path.is_file():
                path.write_text(token.token_hex(32) + "\n", encoding="utf-8")
                os.chmod(path, 0o600)
                made.append(name)
        # Compose mounts these as plain files, so a container's own user needs read access: the Guardian's stream job runs as the non-root user 'flink'. Only this one
        # (the 'guardian' broker user's) is opened up, on this machine's own generated credentials; everything else stays private to you.
        os.chmod(self.secrets / "kafka_client_password.txt", 0o644)
        key = self.secrets / SIGNING_KEY
        if not key.is_file():
            key.write_bytes(Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            os.chmod(key, 0o600)
            made.append(SIGNING_KEY)
        public = serialization.load_pem_private_key(key.read_bytes(), password=None).public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        (self.secrets / "guardian_signing.pub").write_bytes(public)
        (self.secrets / "kafka-ui-config.yml").touch()
        link = self.guardian / "secrets"
        if link.is_symlink() or not link.exists():
            if link.is_symlink():
                link.unlink()
            link.symlink_to(self.secrets, target_is_directory=True)
        say(f"✔ credentials ({len(made)} generated, {len(PASSWORDS) + 1 - len(made)} kept) in {self.secrets.relative_to(TWIN)}")

    def generate(self) -> None:
        """The configuration written for the other layers; their own files stay as they are."""
        twin_host = self.conf("docker", "twin_host", "host.docker.internal")
        mcp_url = f"http://{twin_host}:{self.mcp_port()}/sse"
        (self.runtime / "guardian.env").write_text("\n".join([
            "# generated by twin/src/tools/layers/layers.py; do not edit", "ENVIRONMENT=dev", "KEY_SOURCE=mcp", "JWE_DECRYPT=false", f"TWIN_MCP_URL={mcp_url}",
            f"LAYERS_DIR={self.runtime}", "POSTGRES_USER=guardian", "POSTGRES_DB=guardian",
            # their root Compose file includes the monitoring stack, whose services insist on these even though none of them is started here
            f"ELASTIC_PASSWORD={self.hmac('elastic')}", f"ELASTICSEARCH_PASSWORD={self.hmac('elastic')}", f"GF_SECURITY_ADMIN_PASSWORD={self.hmac('grafana')}", ""]), encoding="utf-8")
        override = (DEPLOY / "guardian.override.yml").read_text(encoding="utf-8")
        (self.runtime / "guardian.override.yml").write_text(override, encoding="utf-8")
        action = (self.guardian / "src/guardian_layer/consumer_producer/action_taker/utils/settings.yaml").read_text(encoding="utf-8")
        action, count = re.subn(r'(?m)^(\s*url:\s*)".*"', rf'\1"{mcp_url}"', action)
        if count != 1:
            raise SystemExit("the Guardian's action_taker settings.yaml has changed shape: update twin/src/tools/layers/layers.py (generate)")
        (self.runtime / "action_taker.yaml").write_text(action, encoding="utf-8")
        self.generate_patches()
        self.generate_brain()
        say(f"✔ configuration written to {self.runtime.relative_to(TWIN)} (the twin's MCP for the Guardian: {mcp_url})")

    def generate_patches(self) -> None:
        """The Guardian's stream job (PyFlink) runs on Python 3.11, but models/dataset.py uses Python 3.12's `type X = ...` statement, so the job cannot even import it.
        A copy with that alias written lazily (a quoted assignment) is mounted over the file inside their containers; their repository is not touched. It is made again
        from their current file on every start, so it stops being different as soon as they fix it."""
        source = (self.guardian / "src/guardian_layer/models/dataset.py").read_text(encoding="utf-8")
        patched, count = re.subn(r"(?m)^type (\w+) = (.*?)(?=\n\n|\Z)", lambda m: f'{m.group(1)} = "{" ".join(m.group(2).split())}"', source, flags=re.S)
        (self.runtime / "patches").mkdir(parents=True, exist_ok=True)
        (self.runtime / "patches" / "dataset.py").write_text(patched, encoding="utf-8")
        if count:
            say("! the Guardian's stream job cannot import models/dataset.py: it uses Python 3.12's `type X = ...` but runs on Python 3.11 (PyFlink). "
                "A copy with the alias written lazily is mounted into its containers; their file is untouched. The Guardian team should fix it.")

    def generate_brain(self) -> None:
        """The Brain's own twin-adapter settings (config/partners.city.yaml), with absolute certificate paths, its Guardian read over Kafka and its state kept here."""
        code = (
            "import json,sys,yaml\n"
            "city=yaml.safe_load(open(sys.argv[1]))\n"
            "print(json.dumps(city))\n")
        python = self.brain_python()
        if python is None:
            return                                        # written again once the Brain's environment exists
        city = json.loads(self.run([python, "-c", code, str(self.brain / "config/partners.city.yaml")], quiet=True).stdout)
        keys = TWIN / "keys"
        twin_conf = self.twin_parser
        brain_port = int(twin_conf.get("partner:brain", "url", fallback="https://127.0.0.1:8741/mcp").rsplit(":", 1)[1].split("/")[0])
        city["twin"]["url"] = f"https://127.0.0.1:{twin_conf.get('twin', 'listen_port', fallback='8740')}{twin_conf.get('twin', 'endpoint', fallback='/mcp')}"
        city["twin"]["tls"] = {"ca": str(keys / "triplet-ca.cert.pem"), "cert": str(keys / "city-brain.cert.pem"), "key": str(keys / "city-brain.key.pem")}
        city["twin"].setdefault("city", {})["listen_port"] = brain_port
        state = self.runtime / "brain-state"
        city["guardian"] = {"adapter": "kafka", "verdict_deadline_ms": 4000,
                            "kafka": {"bootstrap": BOOTSTRAP_HOST, "security_protocol": "SASL_PLAINTEXT", "username_env": "KAFKA_BRAIN_USERNAME", "password_env": "KAFKA_BRAIN_PASSWORD",
                                      "group_id": "brain-processor", "confirmation_topic": "telemetry-confirmation", "public_key_file": str(self.secrets / "guardian_signing.pub"),
                                      "standing_trust_s": 60}}
        city["brain"] = {"log_dir": str(state / "logs"), "state_file": str(state / "brain.sqlite")}
        city["approval"] = {"path": str(state / "approvals.sqlite")}
        city["graph"] = {"backend": self.conf("brain", "graph", "memory"), "qdrant_location": str(state / "qdrant")}
        city["mcp"] = {"enabled": True}
        state.mkdir(parents=True, exist_ok=True)
        (self.runtime / "brain.partners.yaml").write_text("# generated by twin/src/tools/layers/layers.py from the Brain team's config/partners.city.yaml; do not edit\n" + json.dumps(city, indent=2), encoding="utf-8")

    def brain_python(self) -> str | None:
        for candidate in (self.brain_venv / "bin" / "python", self.brain_venv / "Scripts" / "python.exe"):
            if candidate.is_file():
                return str(candidate)
        return None

    def environments(self) -> None:
        uv = self.uv()
        if uv is None:
            raise SystemExit("uv is not installed (the launcher installs it when you let it; see run_control_room.sh --setup)")
        if self.run([sys.executable, "-c", "import confluent_kafka"], check=False, quiet=True).returncode != 0:
            say("installing the Kafka client into the twin's Python environment")
            self.run([uv, "pip", "install", "--quiet", "--python", sys.executable, "--only-binary", ":all:", "confluent-kafka>=2.16"])
        if self.brain_python() is None:
            say("building the Brain's Python environment (about 400 MB)")
            self.run([uv, "sync", "--quiet", "--frozen", "--no-dev", "--extra", "kafka", "--python", self.python], cwd=self.brain, env={"UV_PROJECT_ENVIRONMENT": str(self.brain_venv)})
        self.generate_brain()
        if self.conf("guardian", "orchestrator", "yes") == "yes" and not (self.guardian_venv / "bin" / "python").is_file():
            say("building the Guardian's Python environment (scoring service)")
            self.run([uv, "venv", "--quiet", "--python", self.python, str(self.guardian_venv)])
            packages = self.guardian_requirements()
            self.run([uv, "pip", "install", "--quiet", "--python", str(self.guardian_venv / "bin" / "python"), *packages])
        guardian_python = self.guardian_venv / "bin" / "python"
        if self.conf("guardian", "orchestrator", "yes") == "yes" and guardian_python.is_file() and self.run([str(guardian_python), "-c", "import sklearn"], check=False, quiet=True).returncode != 0:
            say("adding scikit-learn to the Guardian's Python environment (its models need it)")
            self.run([uv, "pip", "install", "--quiet", "--python", str(guardian_python), "scikit-learn"])
        say("✔ Python environments")

    def guardian_requirements(self) -> list[str]:
        """The Guardian's runtime dependencies (its pyproject) without Apache Flink: the stream job runs in Docker, the scoring service does not need it."""
        text = (self.guardian / "pyproject.toml").read_text(encoding="utf-8")
        block = re.search(r"(?s)^dependencies = \[(.*?)^\]", text, re.M)
        names = re.findall(r'"([^"]+)"', block.group(1)) if block else []
        # scikit-learn is only in their dev group, but xgboost's scikit-learn interface (which their models use) needs it to run
        return [name for name in names if not name.startswith("apache-flink")] + ["scikit-learn"]

    def images(self) -> None:
        if self.run(["docker", "image", "inspect", "sensor-flink:1.20"], check=False, quiet=True).returncode == 0:
            say("✔ Docker images already built")
            return
        say("building the Guardian's stream-job image and pulling the broker, database and Flink images (several GB; the first time only)")
        self.run(self.compose_cmd + ["version"], quiet=True)
        self.docker_network()
        self.compose("pull", "--quiet", *self.list("docker", "broker_services")[:1], *self.list("docker", "database_services"), check=False)
        for service in ("jobmanager", "device-metadata-producer", "action-taker"):          # one at a time: three parallel apt-get runs over a slow link return truncated files
            for attempt in (1, 2, 3):
                if self.compose("build", service, check=False).returncode == 0:
                    break
                if attempt == 3:
                    raise SystemExit(f"could not build the Guardian's {service} image (see above; a package mirror that returned bad files is retried, so run again)")
                say(f"the {service} image did not build (attempt {attempt} of 3); trying again")
                time.sleep(5)
        say("✔ Docker images")

    # ------------------------------------------------------------------ docker

    def docker_network(self) -> None:
        if self.run(["docker", "network", "inspect", self.network], check=False, quiet=True).returncode != 0:
            self.run(["docker", "network", "create", self.network], quiet=True)

    def docker_up(self) -> int:
        self.generate()
        self.docker_network()
        broker = self.list("docker", "broker_services")
        say("starting the Guardian's Kafka cluster")
        self.compose("up", "-d", *broker)
        self.patch_acls()
        self.provision_streams()
        say("starting the Guardian's database and stream services")
        self.compose("up", "-d", *self.list("docker", "database_services"), *self.list("docker", "stream_services"))
        return 0

    def patch_acls(self) -> None:
        """The Guardian's kafka-init.sh gives the Brain Read on one topic named 'telemetry-confirmation,guardian-events' (a comma), so the Brain cannot read
        its verdicts. That file is theirs; this grants the one missing permission on this machine's cluster and leaves their file alone."""
        deadline = time.time() + 240
        while time.time() < deadline:
            container = self.compose("ps", "-a", "-q", "kafka-init", check=False, quiet=True).stdout.strip()
            done = self.run(["docker", "inspect", "-f", "{{.State.Status}} {{.State.ExitCode}}", container], check=False, quiet=True).stdout.strip() if container else ""
            if done == "exited 0":
                break
            time.sleep(3)
        else:
            raise SystemExit("the Guardian's kafka-init did not finish: docker compose logs kafka-init (in the Guardian's folder)")
        script = ("printf 'security.protocol=SASL_PLAINTEXT\\nsasl.mechanism=PLAIN\\nsasl.jaas.config=org.apache.kafka.common.security.plain.PlainLoginModule required "
                  "username=\"admin\" password=\"%s\";\\n' \"$(cat /run/secrets/kafka_admin_password)\" > /tmp/admin.properties && "
                  "/opt/kafka/bin/kafka-acls.sh --bootstrap-server kafka-1:19094 --command-config /tmp/admin.properties --add --allow-principal User:brain "
                  "--operation Read --operation Describe --topic telemetry-confirmation")
        result = self.compose("exec", "-T", "kafka-1", "sh", "-c", script, check=False, quiet=True)
        say("✔ granted the Brain Read on telemetry-confirmation (missing from the Guardian's kafka-init.sh)" if result.returncode == 0 else f"! could not grant the Brain's read permission: {result.stderr.strip()[:200]}")

    def provision_streams(self) -> None:
        """The twin's Kafka data streams (twin.conf [streams]) need topics and permissions the Guardian's kafka-init.sh does not give: its brokers create no topic by
        themselves and the twin user may only write telemetry-ingest. This creates the configured stream topics (twin.stream.*) and grants the twin Write and the Brain
        and Guardian Read on that prefix, on this machine's cluster, and leaves their files alone."""
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
        try:
            import city_stream
            conf = city_stream.load_conf(TWIN_CONF, "real")
            hub = city_stream.StreamHub(city_stream.Sink(), conf)
            topics = sorted({hub.topic_for(spec["tool"], spec.get("arguments") or {}, spec.get("topic")) for spec in conf.auto if "{" not in (spec.get("topic") or "")})
        except Exception as error:
            say(f"! Kafka data streams not provisioned ({error})")
            return
        if not conf.active("real"):
            return
        prefix = conf.topic_prefix
        admin = ("printf 'security.protocol=SASL_PLAINTEXT\\nsasl.mechanism=PLAIN\\nsasl.jaas.config=org.apache.kafka.common.security.plain.PlainLoginModule required "
                 "username=\"admin\" password=\"%s\";\\n' \"$(cat /run/secrets/kafka_admin_password)\" > /tmp/admin.properties")
        broker = "--bootstrap-server kafka-1:19094 --command-config /tmp/admin.properties"
        steps = [admin, f"/opt/kafka/bin/kafka-acls.sh {broker} --add --allow-principal User:twin --operation Write --operation Describe --topic {prefix} --resource-pattern-type prefixed"]
        steps += [f"/opt/kafka/bin/kafka-acls.sh {broker} --add --allow-principal User:{reader} --operation Read --operation Describe --topic {prefix} --resource-pattern-type prefixed"
                  for reader in ("brain", "guardian")]
        steps += [f"/opt/kafka/bin/kafka-topics.sh {broker} --create --if-not-exists --topic {topic} --partitions 3 --replication-factor 3 --config max.message.bytes=8388608"
                  for topic in topics if topic.startswith(prefix)]
        result = self.compose("exec", "-T", "kafka-1", "sh", "-c", " && ".join(steps), check=False, quiet=True)
        say(f"✔ Kafka data streams: {len(topics)} topics {prefix}* created, the twin may write them, the Brain and Guardian read them (twin/deploy/streams.md)" if result.returncode == 0
            else f"! could not provision the Kafka data streams: {result.stderr.strip()[:200]}")

    def docker_down(self) -> int:
        services = self.list("docker", "stream_services") + self.list("docker", "database_services") + self.list("docker", "broker_services")
        if (self.runtime / "guardian.env").is_file():
            self.compose("stop", *services, check=False, quiet=True, timeout=180)
        return 0

    # ------------------------------------------------------------------ host processes

    def run_process(self, name: str) -> int:
        if name == "brain":
            return self.run_brain()
        if name == "orchestrator":
            return self.run_orchestrator()
        raise SystemExit(f"unknown process {name!r} (brain or orchestrator)")

    def run_brain(self) -> int:
        executable = self.brain_venv / "bin" / "brain"
        if not executable.is_file():
            raise SystemExit("the Brain's environment is not built: run ./run_control_room.sh --setup")
        if not (self.runtime / "brain.partners.yaml").is_file():
            self.generate_brain()
        env = {"KAFKA_BRAIN_USERNAME": self.conf("brain", "kafka_username", "brain"), "KAFKA_BRAIN_PASSWORD": self.secret("kafka_brain_password"),
               "BRAIN_HMAC_SECRET": self.hmac("brain"), "TWIN_HMAC_SECRET": self.hmac("twin"), "NEO4J_PASSWORD": self.hmac("neo4j"), "FASTEMBED_CACHE_PATH": str(self.runtime / "models"),
               "PYTHONUNBUFFERED": "1"}
        command = [str(executable), "serve", "--live", "--config", str(self.runtime / "brain.partners.yaml"), "--host", self.conf("brain", "host", "127.0.0.1"),
                   "--port", self.conf("brain", "port", "8090"), "--graph", self.conf("brain", "graph", "memory"), "--fresh"]
        os.chdir(self.brain)
        os.execvpe(command[0], command, {**os.environ, **env})
        return 1

    def run_orchestrator(self) -> int:
        python = self.guardian_venv / "bin" / "python"
        if not python.is_file():
            raise SystemExit("the Guardian's environment is not built: run ./run_control_room.sh --setup")
        password = self.secret("postgres_password")
        env = {"KAFKA_BOOTSTRAP": BOOTSTRAP_HOST, "KAFKA_USERNAME": self.conf("guardian", "kafka_username", "guardian"), "KAFKA_PASSWORD": self.secret("kafka_client_password"),
               "GUARDIAN_DATABASE_URL": f"postgresql://guardian:{password}@localhost:{self.conf('guardian', 'database_port', '5432')}/guardian",
               "KAFKA_INPUT_TOPIC": "telemetry-validated", "PYTHONPATH": str(self.guardian / "src"), "PYTHONUNBUFFERED": "1", "ENVIRONMENT": "dev"}
        os.chdir(self.guardian)
        os.execvpe(str(python), [str(python), "-m", "guardian_layer.orchestrator"], {**os.environ, **env})
        return 1

    def hmac(self, name: str) -> str:
        path = self.secrets / f"hmac_{name}.txt"
        if not path.is_file():
            path.write_text(token.token_hex(32) + "\n", encoding="utf-8")
            os.chmod(path, 0o600)
        return path.read_text(encoding="utf-8").strip()

    # ------------------------------------------------------------------ status / wait

    def probes(self) -> list[tuple[str, bool, str]]:
        results = []
        host, port = "127.0.0.1", 29094
        try:
            socket.create_connection((host, port), timeout=2).close()
            results.append(("Kafka broker", True, f"{host}:{port}"))
        except OSError:
            results.append(("Kafka broker", False, f"nothing at {host}:{port}"))
        results.append(self.flink_probe())
        results.append(self.http_probe("Brain", f"http://{self.conf('brain', 'host', '127.0.0.1')}:{self.conf('brain', 'port', '8090')}/health"))
        return results

    def flink_probe(self) -> tuple[str, bool, str]:
        url = f"http://127.0.0.1:{self.conf('guardian', 'flink_port', '8081')}/jobs/overview"
        try:
            jobs = json.load(urllib.request.urlopen(url, timeout=3)).get("jobs", [])
        except (OSError, ValueError):
            return ("Guardian stream job", False, "Flink does not answer")
        running = [job for job in jobs if job.get("state") == "RUNNING"]
        return ("Guardian stream job", bool(running), f"{len(running)} job running" if running else "no job running yet")

    def http_probe(self, label: str, url: str) -> tuple[str, bool, str]:
        try:
            urllib.request.urlopen(url, timeout=3).read()
            return (label, True, url)
        except urllib.error.HTTPError as error:
            return (label, error.code < 500, f"{url} answered {error.code}")
        except OSError:
            return (label, False, f"{url} does not answer")

    def processes(self) -> int:
        if self.conf("guardian", "orchestrator", "yes") == "yes":
            print("orchestrator")
        print("brain")
        return 0

    def status(self) -> int:
        bad = 0
        for label, ok, detail in self.probes():
            print(f"  {'✔' if ok else '✖'} {label}: {detail}")
            bad += not ok
        return 1 if bad else 0

    def wait(self, timeout: float) -> int:
        deadline, last = time.time() + timeout, ""
        while time.time() < deadline:
            probes = self.probes()
            waiting = [f"{label} ({detail})" for label, ok, detail in probes if not ok]
            text = ", ".join(waiting)
            if not waiting:
                say("✔ the Guardian's broker and stream job and the Brain all answer")
                return 0
            if text != last:
                say(f"waiting for: {text}")
                last = text
            time.sleep(3)
        print(f"  ✖ not ready after {timeout:.0f} s: {last}")
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "docker-up", "docker-down", "status", "processes"):
        sub.add_parser(name)
    prepare = sub.add_parser("prepare")
    prepare.add_argument("--update", action="store_true", help="bring the pulled repository up to date")
    run = sub.add_parser("run")
    run.add_argument("name", choices=("brain", "orchestrator"))
    wait = sub.add_parser("wait")
    wait.add_argument("--timeout", type=float, default=None)
    args = parser.parse_args()
    layers = Layers()
    if args.command == "check":
        return layers.check()
    if args.command == "prepare":
        return layers.prepare(args.update)
    if args.command == "docker-up":
        return layers.docker_up()
    if args.command == "docker-down":
        return layers.docker_down()
    if args.command == "status":
        return layers.status()
    if args.command == "processes":
        return layers.processes()
    if args.command == "wait":
        return layers.wait(args.timeout or float(layers.conf("brain", "ready_timeout_s", "420")))
    return layers.run_process(args.name)


if __name__ == "__main__":
    sys.exit(main())
