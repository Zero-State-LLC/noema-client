"""RFC-0145 request selection across two in-memory Controller sessions."""

import pytest

SCOPE = [
    dict(world_id=f"world.{n}", genesis_id=f"genesis.{n}", player_id=f"player.{n}", controller_id=f"ctrl.{n}")
    for n in (1, 2)
]


def exercise(tmp_path, transport, corrupt=None):
    from observation_sessions import run

    calls = []

    def exchange(slot, generation, packet):
        body = packet if transport == "http" else packet["body"]
        args = body["arguments"]
        calls.append((slot, generation, args))
        snapshot = {"cycle": 20 + slot, "sequence": len(calls)}
        observation = {**snapshot, "player_id": SCOPE[slot]["player_id"]}
        result = {"ok": True, "observation": observation}
        if args == {"observation_schema": "noema.hosted-observation/1"}:
            observation.update(
                SCOPE[slot], identity_schema="noema.observation-identity/1",
                profile="hosted", protocol="agent-protocol/v1",
            )
        elif args:
            result = {"ok": False, "error": {"code": "INVALID_REQUEST"}}
        if corrupt:
            corrupt(slot, generation, args, result)
        if transport == "websocket":
            result = {"type": "OBSERVE", "request_id": packet["request_id"], "body": result}
        return result, snapshot

    run(transport, SCOPE, exchange, tmp_path)
    return calls


def test_same_interleaving_on_both_transports(tmp_path):
    calls = exercise(tmp_path, "http")
    assert calls == exercise(tmp_path, "websocket")
    selected = {"observation_schema": "noema.hosted-observation/1"}
    unsupported = {"observation_schema": "noema.hosted-observation/2"}
    for slot in (0, 1):
        expected = [selected, {}, unsupported, selected] if slot == 0 else [{}, selected, selected, unsupported]
        assert [args for who, gen, args in calls if who == slot and gen == 0] == expected
        assert [args for who, gen, args in calls if who == slot and gen == 1] == [{}, selected]
    assert [who for who, _, _ in calls] == [0, 1] * 6


@pytest.mark.parametrize("transport", ["http", "websocket"])
@pytest.mark.parametrize("field", ["world_id", "genesis_id", "player_id", "controller_id", "cycle", "sequence"])
def test_crossed_response_or_stale_snapshot_is_detected(tmp_path, transport, field):
    from noema_client.errors import NoemaProtocolError

    def swap(slot, generation, args, result):
        if slot == 1 and generation and args:
            result["observation"][field] = SCOPE[0].get(field, 0)

    with pytest.raises((AssertionError, NoemaProtocolError)):
        exercise(tmp_path, transport, swap)


@pytest.mark.parametrize("transport", ["http", "websocket"])
def test_reconnect_must_not_carry_the_previous_selector(tmp_path, transport):
    def sticky(slot, generation, args, result):
        if generation and not args:
            result["observation"].update(
                SCOPE[slot], identity_schema="noema.observation-identity/1",
                profile="hosted", protocol="agent-protocol/v1",
            )

    with pytest.raises(AssertionError, match="legacy"):
        exercise(tmp_path, transport, sticky)


@pytest.mark.parametrize("transport", ["http", "websocket"])
def test_wrong_refusal_code_is_detected(tmp_path, transport):
    def refused(slot, generation, args, result):
        if "error" in result:
            result["error"]["code"] = "OTHER"

    with pytest.raises(AssertionError, match="INVALID_REQUEST"):
        exercise(tmp_path, transport, refused)


@pytest.mark.parametrize("transport", ["http", "websocket"])
@pytest.mark.parametrize("field", ["player_id", "controller_id", "revision"])
def test_legacy_envelope_matches_the_worker_fixture(tmp_path, transport, field):
    def change_projection(slot, generation, args, result):
        if slot == 1 and not args:
            result["observation"][field] = SCOPE[0].get(field, 1)

    with pytest.raises(AssertionError, match="legacy"):
        exercise(tmp_path, transport, change_projection)
