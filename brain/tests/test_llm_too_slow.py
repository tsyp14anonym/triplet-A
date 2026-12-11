"""A model that stops answering (a provider outage, a hung connection) must not cost the plan: the deliberation is run again by the scripted team, at once,
and the model is left alone for a while, with no restart."""

from brain.llm_health import LLMHealth
from brain.scenario import inproc_partners, load_scenario, run_scenario
from tests.test_team import FakeCrew, models, modes


async def hang(brief, tools):
    import asyncio

    await asyncio.sleep(1000)


async def play(crew, health=None, **team):
    team.setdefault("budget_s", 0.3)
    team.setdefault("head_start_s", 0)
    kwargs = {"llm_health": health} if health is not None else {}
    return await run_scenario(load_scenario("t14"), inproc_partners(), speed=0, timeout_s=20, llm_crew=crew, models=models(**team), deterministic=True, **kwargs)


async def test_a_model_that_hangs_is_replaced_by_the_scripted_team_and_the_plan_is_not_lost():
    scripted = await play(None)
    crew = FakeCrew(analyst=hang)

    result = await play(crew)

    assert modes(result) == modes(scripted), "the same perimeter the scripted team makes, not just the pursuit"
    finished = result.sink.of("brain.deliberation.finished")[0].data
    assert finished["status"] == "completed" and "scripted" in finished["note"]
    status = [e.data for e in result.sink.of("brain.llm.status")]
    assert status and status[0]["state"] == "down" and status[0]["reason"] == "too_slow"
    fallback = result.sink.of("brain.agent.fallback")
    assert fallback and "budget" in fallback[0].data["error"]


async def test_after_it_the_model_is_not_called_again_until_the_cool_down_is_over():
    health = LLMHealth()
    crew = FakeCrew(analyst=hang)
    await play(crew, health)

    assert health.state == "down" and health.reason == "too_slow"
    calls = len(crew.briefs["analyst"])
    try:
        health.gate()
    except Exception as error:  # noqa: BLE001
        assert "slowly" in str(error)
    else:
        raise AssertionError("the model should be left alone")
    assert calls == 1, "one hung call, not one for every role"


async def test_a_model_that_answers_in_time_is_not_marked_slow():
    health = LLMHealth()
    result = await play(FakeCrew(), health, budget_s=5.0)

    assert health.state == "live" and not result.sink.of("brain.llm.status")


async def test_the_models_state_is_a_metric_so_an_outage_can_be_alerted_on():
    from brain.observability import Metrics

    result = await play(FakeCrew(analyst=hang))
    metrics = Metrics()
    for event in result.sink.events:
        metrics.write(event)

    text = metrics.render({})
    assert "brain_llm_up 0" in text and 'brain_llm_state{state="down",reason="too_slow"} 1' in text
    assert "brain_llm_up" not in Metrics().render({}), "nothing is said before the model's state changes"
