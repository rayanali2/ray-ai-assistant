from unittest.mock import Mock

import pytest

from ray.services.errors import ServiceError
from ray.skills.builtin.utility import _calculator_compute
from ray.tools.manager import ToolContext


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("15% of 80", 12),
        ("15 % of 80", 12),
        ("12.5% of 200", 25),
        ("10%of 12.5", 1.25),
        ("17 % 5", 2),
        ("17%5", 2),
        ("2 + 15% of (40 * 2)", 14),
    ],
)
async def test_calculator_percent(expression: str, expected: float) -> None:
    result = await _calculator_compute(Mock(spec=ToolContext), {"expression": expression})
    assert result == {"ok": True, "expression": expression, "value": expected}


@pytest.mark.parametrize("expression", ["% of 80", "15% of", "15%% of 80", "17 %"])
async def test_calculator_malformed_percent(expression: str) -> None:
    with pytest.raises(ServiceError, match="Could not parse expression"):
        await _calculator_compute(Mock(spec=ToolContext), {"expression": expression})


@pytest.mark.parametrize("expression", ["15% of x", "15% of abs(80)", "17 % 0"])
async def test_calculator_rejects_invalid_operands(expression: str) -> None:
    result = await _calculator_compute(Mock(spec=ToolContext), {"expression": expression})
    assert result["ok"] is False
