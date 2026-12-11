"""The green watch's settings: on by default, the same in policy.yaml, and the smog line is the Utilities pack's own."""

from pathlib import Path

from brain import config
from brain.config import GreenPolicy, Policy
from brain.departments import discover_manifests

ROOT = Path(__file__).resolve().parents[1]


def test_green_is_on_by_default_with_the_designs_values():
    green = Policy().green

    assert (green.watch, green.interval_s, green.watch_aqi, green.smog_aqi) == ("on", 60, 100, 150)
    assert green.horizon_s == 900
    assert set(GreenPolicy.model_fields) == {"watch", "interval_s", "watch_aqi", "smog_aqi", "horizon_s"}  # how the trend is fitted is not a setting


def test_policy_yaml_says_the_same_as_the_defaults():
    assert config.load(Policy, "policy", ROOT / "config/policy.yaml").green == Policy().green


def test_the_smog_line_is_the_utilities_packs_own():
    detector = next(d for d in discover_manifests()[0]["UTILITIES"].detectors if d.reading == "air_quality")

    assert detector.when[0].value == Policy().green.smog_aqi  # drift guard: two places say 150


def test_the_wording_takes_a_zone_and_a_time():
    desks = Policy().desks
    said = [desks.air_rising.format(zone="Harbour", when="7 minutes"), desks.air_watch.format(zone="Harbour")]

    assert all("Harbour" in s and "{" not in s for s in said)
