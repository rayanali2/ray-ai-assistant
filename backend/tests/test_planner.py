"""The planner's brain dump suggests, and only repeats dates the person gave."""

import json
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient

from ray.api.routes import planner
from ray.llm.base import Completion

ZONE = ZoneInfo("America/Toronto")
TEXT = "Econ essay is due Friday at 3, and call the dentist sometime."


def _raw(**item: object) -> str:
    return json.dumps({"proposals": [{"kind": "task", "title": "Econ essay", **item}]})


@pytest.mark.parametrize(
    ("when", "start", "kept"),
    [
        ("Friday at 3", "2026-12-25T15:00:00", "2026-12-25T15:00:00-05:00"),
        ("friday at 3,", "2026-12-25T15:00:00", "2026-12-25T15:00:00-05:00"),
        ("Friday at 3", "2026-12-24T15:00:00", None),  # A Thursday.
        ("next Tuesday", "2026-12-29T15:00:00", None),  # Never said.
        ("", "2026-12-25T15:00:00", None),
    ],
)
def test_a_date_is_kept_only_when_the_text_gives_it(
    when: str, start: str, kept: str | None
) -> None:
    item = planner.checked(_raw(when=when, start=start), TEXT, ZONE).proposals[0]
    assert (item.start.isoformat() if item.start else None) == kept


async def test_suggesting_saves_nothing(
    auth_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    answer = Completion(text=f"```json\n{_raw()}\n```", provider="mock", model="mock")
    monkeypatch.setattr(planner.get_registry(), "complete", AsyncMock(return_value=answer))
    body = {"text": TEXT, "timezone": "America/Toronto"}
    response = await auth_client.post("/planner/extract", json=body)
    assert [item["title"] for item in response.json()["proposals"]] == ["Econ essay"]
    assert (await auth_client.get("/tasks?include_done=true")).json() == []
    assert (await auth_client.get("/calendar")).json() == []


async def test_it_needs_the_token(client: AsyncClient) -> None:
    assert (await client.post("/planner/extract", json={"text": "x"})).status_code == 401
