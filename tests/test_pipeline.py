import pytest

from jev_router.config import Settings
from jev_router.decision import DecisionUnavailable, DemoDecider
from jev_router.generation import DemoGenerator
from jev_router.guards import Budget
from jev_router.metrics import Metrics
from jev_router.models import Decision
from jev_router.pipeline import CLARIFY, Pipeline


def decision(route="local_llm", **values):
    probabilities = {"local_llm": 0.0, "retrieve": 0.0, "clarify": 0.0} | {route: 1.0}
    base = dict(selected_route=route, probabilities=probabilities, confidence=1, needs_context=0)
    return Decision(**(base | {"model": "jev-test"} | values))


class Decider(DemoDecider):
    """Gives one decision, or raises one exception, and counts how often it was asked."""

    def __init__(self, result):
        self.result, self.calls = result, 0

    async def decide(self, question, documents, reverse=False):
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def pipeline(result, **settings):
    return Pipeline(Settings(**settings), Decider(result), DemoGenerator(), Metrics())


@pytest.mark.asyncio
async def test_a_clarification_asks_for_what_is_missing():
    unsure = await pipeline(decision(confidence=0.4)).plan("Explain Linux")
    vague = await pipeline(decision(needs_context=0.9)).plan("Explain Linux")
    no_document = await pipeline(decision("retrieve")).plan("How do I set up this router?")
    texts = [unsure.text, vague.text, no_document.text]
    assert vague.text == CLARIFY and len(set(texts)) == 3
    assert "what kind of question" in unsure.text and "none of its documents" in no_document.text


@pytest.mark.asyncio
async def test_without_jev_the_rules_route_only_when_the_settings_say_so():
    down = DecisionUnavailable("timeout")
    plan = await pipeline(down).plan("Explain Linux")
    assert (plan.route, plan.reason) == ("clarify", "decision_unavailable")

    rules = pipeline(down, fallback="rules")
    general = await rules.plan("Explain Linux")
    project = await rules.plan("How do I set up this router?")
    vague = await rules.plan("Fix the broken deployment")
    assert [p.route for p in (general, project, vague)] == ["local_llm", "retrieve", "clarify"]
    for plan in (general, project, vague):
        described = rules.describe(plan)
        assert described["policy_reason"] == "fallback_rules" and described["decision"] is None
        assert described["estimated_jev_cost_usd"] is None, "the failed call may be billed"
    assert [s["relevance"] for s in rules.describe(project)["sources"]] == [None] * 3


@pytest.mark.asyncio
async def test_how_often_the_free_rules_agree_with_jev_is_counted():
    jev = pipeline(decision("local_llm"))
    await jev.plan("Explain Linux")
    await jev.plan("What does it mean when a cable is broken?")
    demo = pipeline(decision("local_llm", source="demo"))
    await demo.plan("Explain Linux")
    counted = [
        line
        for p in (jev, demo)
        for line in p.metrics.render().decode().splitlines()
        if line.startswith("router_rules_agreement_total{")
    ]
    name = "router_rules_agreement_total"
    assert counted == [
        f'{name}{{agree="yes"}} 1.0',
        f'{name}{{agree="no"}} 1.0',
        f'{name}{{agree="yes"}} 0.0',
        f'{name}{{agree="no"}} 0.0',
    ]


@pytest.mark.asyncio
async def test_a_spent_budget_is_not_called_an_outage():
    plan = await pipeline(DecisionUnavailable("budget")).plan("Explain Linux")
    assert "budget" in plan.text and "00:00 UTC" in plan.text
    free = pipeline(DecisionUnavailable("budget"))
    blocked = free.describe(await free.plan("Explain Linux"))
    assert blocked["estimated_jev_cost_usd"] == 0, "no call was made"


@pytest.mark.asyncio
async def test_the_fixed_answers_follow_the_settings():
    fixed = pipeline(decision(), port=9000)
    assert "127.0.0.1:9000" in (await fixed.plan("What port does this router use?")).text
    assert "demo mode" in (await fixed.plan("What is the router mode?")).text
    assert fixed.decider.calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "question",
    ["What is  the router mode?", "What is the\nrouter mode", "what\tis the router mode"],
)
async def test_the_fixed_answers_do_not_depend_on_the_spacing(question):
    fixed = pipeline(decision())
    assert "demo mode" in ((await fixed.plan(question)).text or "")
    assert fixed.decider.calls == 0, "a question with a fixed answer is not paid for"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("question", "route"),
    [
        ("How do I set up this\nrouter?", "retrieve"),
        ("What does the router  API accept?", "retrieve"),
        ("Fix  the deployment", "clarify"),
        ("Please help\tme with it", "clarify"),
    ],
)
async def test_the_keyword_rules_do_not_depend_on_the_spacing(question, route):
    """A line break inside "this router" sent a question about the project to the model alone."""
    rules = pipeline(DecisionUnavailable("timeout"), fallback="rules")
    assert (await rules.plan(question)).route == route
    assert (await rules.plan(" ".join(question.split()))).route == route


@pytest.mark.asyncio
@pytest.mark.parametrize("apostrophe", ["\u2019", "\u2018", "\u02bc"])
async def test_the_apostrophe_a_phone_types_is_an_apostrophe(apostrophe):
    """Phones and word processors turn ' into \u2019: the fixed answer was then paid for at Jev."""
    fixed = pipeline(decision())
    plan = await fixed.plan(f"What is this router{apostrophe}s output token limit?")
    assert "512" in (plan.text or "") and fixed.decider.calls == 0
    rules = pipeline(DecisionUnavailable("timeout"), fallback="rules")
    assert (await rules.plan(f"What does the router{apostrophe}s cache keep?")).route == "retrieve"


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", DecisionUnavailable.REASONS)
async def test_the_cost_of_a_failed_call_agrees_with_the_budget(reason):
    """The answer and the budget count the same failure the same way: free, or unknown."""
    failing = pipeline(DecisionUnavailable(reason))
    shown = failing.describe(await failing.plan("Explain Linux"))["estimated_jev_cost_usd"]
    budget = Budget(Decider(DecisionUnavailable(reason)), Metrics(), usd=1.0)
    budget.dearest = 0.5
    with pytest.raises(DecisionUnavailable):
        await budget.decide("Explain Linux", [])
    counted = budget.spent
    if reason in DecisionUnavailable.UNBILLED:
        assert (shown, counted) == (0, 0)
    else:
        assert (shown, counted) == (None, 0.5)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("question", "route"),
    [
        ("How do I prefix the names of my Kubernetes labels?", "local_llm"),
        ("Why does Go suffix the package path with v2?", "local_llm"),
        ("Fix the deployment", "clarify"),
        ("Please (fix it)", "clarify"),
        ("It fails again: fix them", "clarify"),
    ],
)
async def test_a_word_that_only_ends_in_fix_is_no_request_to_fix_something(question, route):
    rules = pipeline(DecisionUnavailable("timeout"), fallback="rules")
    assert (await rules.plan(question)).route == route
