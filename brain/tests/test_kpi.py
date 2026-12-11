"""`brain kpi`: the run's numbers from its log, and the Twin's 10 s timeouts by cause."""

from datetime import UTC, datetime, timedelta

from brain import kpi
from brain.config import ModelsConfig
from brain.scenario import inproc_partners, load_scenario, run_scenario

MODELS = ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}})
T0 = datetime(2026, 12, 2, 21, 0, 0, tzinfo=UTC)


def rec(seconds, kind, subject=None, traceid=None, timing=None, **data):
    record = {"type": kind, "time": (T0 + timedelta(seconds=seconds)).isoformat(), "subject": subject, "traceid": traceid, "data": data}
    if timing:
        record["timing"] = timing
    return record


def lone_hold(seconds, subject, reading):
    return rec(seconds, "brain.action.blocked", subject, traceid=reading.replace("#", ":"), check="evidence", would_have="dispatch_unit",
               evidence=[reading], gate={"needed_sources": 2, "witnesses": [reading.split("#")[0]]})


# A Brain log from a city run, one story per Twin incident:
LOG = [
    rec(0, "brain.started"),
    # INC-0002: two callers; the Brain sends one engine for two requests.
    rec(0.0, "brain.reading.received", traceid="call-INC-0002-R1:1", type="emergency_call"),
    rec(0.1, "brain.incident.opened", "inc-0001", traceid="call-INC-0002-R1:1", evidence=["call-INC-0002-R1#1"], case_ids=["INC-0002"], request_ids=["INC-0002-R1"]),
    rec(0.2, "brain.reading.received", traceid="call-INC-0002-R2:1", type="emergency_call"),
    rec(1.0, "brain.decision.made", "inc-0001", traceid="call-INC-0002-R2:1", decision_id="dec-0001", action="dispatch_unit",
        evidence=["call-INC-0002-R1#1", "call-INC-0002-R2#1"], case_ids=["INC-0002"], request_ids=["INC-0002-R1", "INC-0002-R2"]),
    rec(1.0, "brain.action.requested", "inc-0001", decision_id="dec-0001"),
    rec(1.3, "brain.action.result", "inc-0001", timing={"elapsed_ms": 300.0}, decision_id="dec-0001", status="dispatched", units=["F1"]),
    rec(14.0, "brain.reading.received", traceid="cam-1:9", type="traffic_camera"),
    # INC-0003: a lone caller, in a log from before case ids were written.
    rec(20.0, "brain.reading.received", traceid="call-INC-0003-R1:1", type="emergency_call"),
    rec(20.1, "brain.incident.opened", "inc-0002", evidence=["call-INC-0003-R1#1"]),
    lone_hold(20.2, "inc-0002", "call-INC-0003-R1#1"),
    # INC-0004: dispatched, but the Twin's answer came back after its 10 s.
    rec(40.0, "brain.incident.opened", "inc-0003", evidence=["call-INC-0004-R1#1"], case_ids=["INC-0004"], request_ids=["INC-0004-R1"]),
    rec(41.0, "brain.decision.made", "inc-0003", decision_id="dec-0002", action="dispatch_unit", case_ids=["INC-0004"], request_ids=["INC-0004-R1"]),
    rec(41.0, "brain.action.requested", "inc-0003", decision_id="dec-0002"),
    rec(52.0, "brain.action.result", "inc-0003", timing={"elapsed_ms": 11000.0}, decision_id="dec-0002", status="dispatched", unit_id="P2"),
    # a jam that never got a decision
    rec(55.0, "brain.incident.opened", "inc-0004", evidence=["cam-1#20"]),
    rec(60.0, "brain.started"),
]


def timeout(incident, seconds):
    return kpi.Timeout(incident, T0 + timedelta(seconds=seconds), "twin.log")


def test_each_twin_timeout_gets_its_cause():
    report = kpi.measure(LOG, [timeout("INC-0002", 10.5), timeout("INC-0003", 30.2), timeout("INC-0004", 51.0),
                               timeout("INC-0009", 62.0), timeout("INC-0010", 15.0), timeout("INC-0011", 200.0)])

    assert [(t.incident, t.cause) for t in report.timeouts] == [
        ("INC-0002", "multi_call"), ("INC-0003", "single_witness"), ("INC-0004", "slow_outbound"),
        ("INC-0009", "restart"), ("INC-0010", "unknown"), ("INC-0011", "restart"),  # nothing logged then: the Brain was not running
    ]


def test_the_numbers_of_a_run():
    report = kpi.measure(LOG)

    assert report.counts["calls"] == 3 and report.counts["incidents_opened"] == 4 and report.counts["incidents_acted_on"] == 2
    assert report.call_to_decision_ms["count"] == 2 and report.calls_without_own_decision == 1
    assert report.first_action_ms == {"count": 2, "p50": 6600.0, "p95": 12000.0, "max": 12000.0}
    assert report.actions == {"dispatched": 2} and report.action_success == 1.0
    assert report.nuisance == 2 and report.holds == {"evidence": 1} and report.deferrals == 1
    assert report.cases["INC-0002"] == {"requests": 2, "units": 1, "mutual_aid": 0, "deferred": False,
                                        "under_dispatched": True, "over_dispatched": False, "missed": False}
    assert not report.cases["INC-0004"]["under_dispatched"]
    assert "K10 lone callers left to the Twin by design: 1" in kpi.render(report)


def test_the_twins_run_logs_are_read_at_their_utc_time_past_midnight_and_once(tmp_path):
    header = ["City Ground Zero · Digital Twin run log", "Run:     Crash · INC-0004 (collision)",
              "Started: 2026-12-02 23:59:50 (local time, UTC+01:00)", "-" * 20]
    lines = ["23:59:58.500  TWIN                INC-0004: No answer from the City Brain in 10 s: the twin's own dispatcher answers this call",
             "23:59:59.000  TWIN → BRAIN        Asked the Brain about R2",
             "00:00:03.000  TWIN                INC-0004: No answer from the City Brain in 10 s: the twin's own dispatcher answers this call"]
    (tmp_path / "2026-12-02_23-59-50_INC-0004_collision.log").write_text("\n".join(header + lines) + "\n", encoding="utf-8")
    (tmp_path / "2026-12-02_23-59-50_session.log").write_text("\n".join(header + lines[:1]) + "\n", encoding="utf-8")

    found = kpi.twin_timeouts(tmp_path)

    assert [(t.incident, t.at) for t in found] == [("INC-0004", datetime(2026, 12, 2, 22, 59, 58, 500000, tzinfo=UTC)),
                                                    ("INC-0004", datetime(2026, 12, 2, 23, 0, 3, tzinfo=UTC))]


async def test_a_scenario_log_measures_without_twin_cases():
    result = await run_scenario(load_scenario("t14"), inproc_partners(), models=MODELS, speed=0, timeout_s=30)

    report = kpi.measure([e.model_dump(mode="json") for e in result.sink.events])

    assert report.counts["incidents_opened"] == 1 and report.counts["decisions"] == 6 and report.nuisance == 0
    assert report.first_action_ms["count"] == 1 and report.cases == {}
    assert "Twin cases: none in this log" in kpi.render(report)


def test_a_blip_that_cleared_at_once_is_not_a_nuisance_but_one_that_lasted_without_a_decision_is():
    log = [
        rec(0, "brain.started"),
        rec(10.0, "brain.incident.opened", "inc-0001", evidence=["cam-1#1"]),
        rec(18.0, "brain.incident.closed", "inc-0001", outcome="cleared"),    # 8 s: a blip
        rec(30.0, "brain.incident.opened", "inc-0002", evidence=["cam-1#9"]),
        rec(150.0, "brain.incident.closed", "inc-0002", outcome="cleared"),   # 120 s: it lasted, and nothing was done
        rec(160.0, "brain.incident.opened", "inc-0003", evidence=["cam-2#1"]),
        rec(165.0, "brain.incident.closed", "inc-0003", outcome="cleared"),
        rec(165.5, "brain.decision.made", "inc-0003", decision_id="dec-1", action="broadcast_alert"),  # decided, so neither
    ]

    report = kpi.measure(log)

    assert (report.transient, report.nuisance) == (1, 1)
    assert "K8 nuisance incidents (no decision, and they lasted): 1" in kpi.render(report) and "transient: 1" in kpi.render(report)
