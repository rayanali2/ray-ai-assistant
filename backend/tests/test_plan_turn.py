import pytest


def test_where_is_my_plan_shows_it() -> None:
    from ray.core import plan_turn

    assert plan_turn.command("And where can I find the plan you just made?") == ("plans.show", {})
    assert plan_turn.command("where is my plan") == ("plans.show", {})


@pytest.mark.parametrize(
    ("said", "claims"),
    [
        ("I saved your plan for the exam.", True),
        ("I've created a plan with three tasks.", True),
        ("Your plan has been saved.", True),
        ("You can find it in your Planner, under Plans.", False),
        ("Here is my review of the plan: the exam comes first.", False),
    ],
)
def test_only_a_claim_of_saving_counts(said: str, claims: bool) -> None:
    from ray.core import plan_turn

    assert bool(plan_turn._RECEIPT.search(said)) is claims
