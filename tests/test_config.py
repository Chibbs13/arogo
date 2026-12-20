import json

import pytest
from pydantic import ValidationError

from arogo.models import AgentConfig


@pytest.mark.parametrize(
    "change",
    [
        {"id": "../escape"},
        {"name": " "},
        {"instructions": ""},
        {"provider": ""},
        {"model": "bad model"},
        {"extra": True},
        {"version": 2},
        {"allowed_tools": ["shell/execute"]},
        {"limits": {"max_steps": 0}},
        {"limits": {"max_steps": "3"}},
        {"limits": {"timeout_seconds": float("inf")}},
        {"limits": {"max_cost_usd": 1}},
        {"limits": {"max_tool_calls": -1}},
    ],
)
def test_invalid_profile_rejected(config, change):
    with pytest.raises(ValidationError):
        AgentConfig.model_validate_json(json.dumps({**config.model_dump(mode="json"), **change}))


def test_profile_round_trip_and_immutable(config):
    assert AgentConfig.model_validate_json(config.model_dump_json()) == config
    with pytest.raises(ValidationError):
        config.name = "Changed"
