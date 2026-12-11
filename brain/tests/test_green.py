"""The green watch's logic: what a check reports and when a sector is warned. Time is passed in, never read from a clock."""

from datetime import UTC, datetime, timedelta

from brain.config import GreenPolicy
from brain.contracts.models import AirQuality, TrafficCamera
from brain.green import GreenWatch

T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


class Run:
    """One watch and a clock that moves a minute per `minute()`; `air` and `road` feed the sensors, `minute` checks."""

    def __init__(self, **settings):
        self.watch, self.at, self.n = GreenWatch(GreenPolicy(**settings)), T0, 0

    def air(self, aqi, sensor="a1", zone="A"):
        self.n += 1
        self.watch.observe("air_quality", sensor, zone, f"r{self.n}", self.at, AirQuality(aqi=aqi))

    def road(self, congestion, speed, sensor="t1", zone="A"):
        self.n += 1
        self.watch.observe("traffic_camera", sensor, zone, f"r{self.n}", self.at, TrafficCamera(congestion_score=congestion, vehicle_count=0, avg_speed_kmh=speed))

    def minute(self, seconds=60):
        self.at += timedelta(seconds=seconds)
        return self.watch.check(self.at)

    def steps(self, *aqis, zone="A"):
        """Feed one air value per minute and check; the warnings of each check, flattened."""
        out = []
        for aqi in aqis:
            self.air(aqi, zone=zone)
            reports = self.minute()
            out += self.watch.warnings(reports, set())
        return out


def test_a_check_is_due_once_per_interval():
    run = Run()
    run.air(60)

    assert run.minute(0) == []
    assert len(run.minute(60)) == 1
    assert run.minute(30) == []


def test_the_sector_air_is_the_mean_of_its_fresh_sensors():
    run = Run()
    run.air(80, "a1", "A")
    run.air(100, "a2", "A")
    run.air(40, "b1", "B")

    reports = {r.zone_id: r for r in run.minute()}

    assert (reports["A"].aqi, reports["B"].aqi) == (90, 40)


def test_a_steady_sensor_on_a_change_only_feed_stays_in_the_report_for_ten_intervals():
    run = Run()
    run.air(120)  # the city adapter sends a reading only when the value moved, so a steady sensor says nothing for minutes

    seen = [bool(run.minute()) for _ in range(10)]  # checks at 1 to 10 minutes
    after = bool(run.minute())                      # 11 minutes: the sensor is taken to be gone

    assert seen == [True] * 10 and after is False


def test_a_steady_polluted_sector_is_warned_once_and_not_again_when_it_moves():
    run = Run()
    run.air(120)
    warned = []
    for _ in range(4):
        warned += run.watch.warnings(run.minute(), set())
    run.air(122)  # the same episode, a reading again
    warned += run.watch.warnings(run.minute(), set())

    assert [w.kind for w in warned] == ["level"]


def test_the_trend_needs_three_checks():
    run = Run()
    run.air(60)
    first = run.minute()[0]
    run.air(70)
    second = run.minute()[0]
    run.air(80)
    third = run.minute()[0]

    assert (first.trend_aqi_per_min, second.trend_aqi_per_min) == (None, None)
    assert third.trend_aqi_per_min == 10.0 and third.seconds_to_smog == 420


def test_the_co2_index():
    run = Run()
    run.air(50)
    run.road(0.8, 10)
    assert run.minute()[0].co2_index == 72  # 0.8 * (1 + 1 * (1 - 10/50)) / 2

    run.air(50)
    run.road(0.8, 10)
    run.road(0.4, 50, sensor="t2")
    assert run.minute()[0].co2_index == 46  # the mean of 0.72 and 0.2

    free = Run()
    free.air(50)
    free.road(0.5, 60)
    assert free.minute()[0].co2_index == 25  # above the free speed it counts as free flow

    none = Run()
    none.air(50)
    assert none.minute()[0].co2_index is None


def test_a_level_above_the_watch_line_warns_once():
    warned = Run().steps(105, 105, 105)

    assert [(w.kind, w.zone_id) for w in warned] == [("level", "A")]


def test_a_rising_trend_warns_before_the_line():
    warned = Run().steps(60, 70, 80)

    assert [(w.kind, w.seconds_to_smog, w.aqi) for w in warned] == [("rising", 420, 80)]


def test_it_rearms_after_three_quiet_checks_and_not_before():
    run = Run()
    assert len(run.steps(105)) == 1
    assert run.steps(95, 105, 95, 105) == []  # hovering around the line: still the same episode
    assert run.steps(40, 40, 40) == []
    assert len(run.steps(105)) == 1


def test_a_sector_in_smog_is_not_warned():
    run = Run()
    run.air(160)
    reports = run.minute()

    assert run.watch.warnings(reports, {"A"}) == []


def test_the_warning_names_the_reading_that_vouches_for_it():
    run = Run()
    run.air(120, "old")
    run.air(110, "new")  # the newest fresh air reading of the sector

    assert run.watch.warnings(run.minute(), set())[0].evidence == "r2"


def test_a_report_says_whether_the_sector_is_on_watch():
    level = Run()
    level.air(105)
    rising = Run()
    for aqi in (60, 70, 80):
        rising.air(aqi)
        last = rising.minute()[0]
    calm = Run()
    calm.air(60)

    assert (level.minute()[0].watch, last.watch, calm.minute()[0].watch) == (True, True, False)


def test_the_report_goes_by_the_number_it_shows():
    run = Run()
    run.air(99.96)

    report = run.minute()[0]

    assert (report.aqi, report.watch) == (100.0, True)  # shown as 100.0, so on watch


def test_a_hair_of_a_trend_names_no_time_to_smog():
    run = Run()
    for aqi in (60.0, 60.0, 60.000001):
        run.air(aqi)
        report = run.minute()[0]

    assert report.seconds_to_smog is None and not report.watch


def test_a_trend_further_off_than_the_horizon_names_no_time_to_smog():
    run = Run()
    for aqi in (60.0, 60.5, 61.0):  # +0.5 a minute: smog in three hours
        run.air(aqi)
        report = run.minute()[0]

    assert report.trend_aqi_per_min == 0.5 and report.seconds_to_smog is None


def test_each_episode_of_a_sector_has_its_own_number():
    run = Run()
    first = run.steps(105)
    run.steps(40, 40, 40)  # three quiet checks re-arm the sector
    second = run.steps(105)

    assert (first[0].episode, second[0].episode) == (1, 2)
