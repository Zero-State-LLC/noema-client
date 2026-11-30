import pytest

from noema_client.observations import prepare_context, to_observation
from noema_client.policy import ClientPolicy

HOSTED = {
    "identity_schema": "noema.observation-identity/1", "profile": "hosted",
    "world_id": "world.fixture", "genesis_id": "genesis.fixture", "player_id": "player.fixture",
    "controller_id": "controller.fixture", "protocol": "agent-protocol/v1", "cycle": 2, "sequence": 3,
}


def projection(raw):
    observation = to_observation(raw)
    return observation, prepare_context(observation, [], ClientPolicy())["canonical"]


@pytest.mark.parametrize("payload", [{}, {"open_contracts": None}, {"open_contracts": {}},
                                     {"open_contracts": "malformed"}, {"open_contracts": 3}])
def test_negotiated_context_does_not_turn_missing_or_nonlist_into_observed_empty(payload):
    observation, context = projection({**HOSTED, **payload})
    assert observation.open_contracts == []
    assert "open_contracts" not in context
    assert "open_contracts_observed" not in context


@pytest.mark.parametrize("rows", [[], [{"contract_id": "contract.fixture"}]])
def test_negotiated_context_preserves_explicit_list_without_synthesizing_wire_fields(rows):
    _, context = projection({**HOSTED, "open_contracts": rows})
    assert context["open_contracts"] == rows
    assert context["open_contracts_observed"] is True


def test_unnegotiated_empty_context_is_backward_compatible():
    _, context = projection({})
    assert context["open_contracts"] == []
    assert "open_contracts_observed" not in context
