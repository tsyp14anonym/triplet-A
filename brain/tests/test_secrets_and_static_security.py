"""Threat 13 (a secret in the repository) and the code half of threat 15 (insecure code): `docs/SECURITY.md` names this file as their proof.

The dependency half is `make audit` (it needs the network, so it is not a unit test); its dated result is in `docs/security/`.
"""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
SECRET = re.compile(
    r"gsk_[A-Za-z0-9]{20,}"                 # Groq
    r"|sk-[A-Za-z0-9]{32,}"                 # OpenAI-style
    r"|AKIA[0-9A-Z]{16}"                    # AWS access key id
    r"|gh[pousr]_[A-Za-z0-9]{36,}"          # GitHub token
    r"|xox[baprs]-[A-Za-z0-9-]{20,}"        # Slack token
    r"|-----BEGIN (RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"
)  # no `(?:` and no `\d`: git's -G takes the same text as POSIX
git = pytest.mark.skipif(shutil.which("git") is None or not (REPO / ".git").exists(), reason="needs the repository's own git history")


def tracked(*paths: str) -> list[str]:
    done = subprocess.run(["git", "ls-files", "-z", *paths], cwd=REPO, capture_output=True, check=True)
    return [p for p in done.stdout.decode().split("\0") if p]


@git
def test_no_tracked_file_of_this_layer_or_the_root_holds_a_key():
    found = []
    for name in tracked("brain", "*.md", "*.yml", "*.yaml", ".github"):
        path = REPO / name
        if path.suffix in {".pdf", ".png", ".jpg", ".gz", ".woff2", ".sqlite"} or not path.is_file():
            continue
        found += [f"{name}: {m.group()[:12]}..." for m in SECRET.finditer(path.read_text(errors="ignore"))]

    assert not found, found


@git
def test_no_key_was_ever_committed_on_any_branch():
    """The history, not only the tree: a key removed from a file is still in the repository."""
    done = subprocess.run(["git", "log", "--all", "--oneline", "-G", SECRET.pattern, "--", "brain", "*.md", "*.yml", "*.yaml", ".github"],
                          cwd=REPO, capture_output=True, text=True, check=True)

    assert done.stdout == "", done.stdout


@git
def test_no_private_key_or_env_file_is_tracked():
    names = tracked()
    assert [n for n in names if re.search(r"\.(pem|key|p12|pfx)$", n) and not n.startswith("twin/") and "example" not in n] == []
    assert [n for n in names if Path(n).name == ".env"] == []


def test_the_static_analyser_finds_nothing_of_medium_or_high_severity_in_the_source():
    done = subprocess.run([sys.executable, "-m", "bandit", "-q", "-r", "src", "-ll", "-f", "json"], cwd=ROOT, capture_output=True, text=True)
    report = json.loads(done.stdout)

    assert [(r["test_id"], r["filename"], r["line_number"]) for r in report["results"]] == []
