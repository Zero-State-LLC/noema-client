from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from noema_client import (
    ActionProposal,
    NoemaActionRejected,
    NoemaClient,
    NoemaProtocolError,
    PreparedHttpAction,
)
from noema_client.config import StoredCredential, save_credential
from noema_client.errors import FailureClass
from noema_client.observations import to_observation
from noema_client.policy import ClientPolicy
from noema_client.seal import sealed_prompt_hash
from noema_client.transport import HttpGateway

SERVER = "https://fixture.invalid"
WORLD = "world.fixture"
DIRECTION = "east"
MOVE = ActionProposal("MOVE", arguments={"direction": DIRECTION})


@pytest.fixture(autouse=True)
def credential_environment(monkeypatch):
    monkeypatch.delenv("NOEMA_TOKEN", raising=False)
    monkeypatch.delenv("NOEMA_WORLD_ID", raising=False)


class Writer:
    def __init__(self):
        self.commands = []
        self.receipts = {}
        self.lose_reply = False
        self.command_path = "/v1/command"

    def __call__(self, method, url, body, token, *, headers=None):
        if method == "GET":
            return {"command_uri": self.command_path, "accepted_seals": [sealed_prompt_hash()]}
        wire = json.dumps(body).encode()
        self.commands.append((url, wire, token, headers))
        key = body["idempotency_key"]
        stored_wire, outcome = self.receipts.setdefault(key, (wire, {
            "ok": True, "settled": True, "request_id": body["request_id"], "observation": {"cycle": 3},
        }))
        assert wire == stored_wire
        if self.lose_reply:
            self.lose_reply = False
            body["arguments"].clear()
            raise TimeoutError
        return outcome


def bound_client(
    directory, writer, *, player="player.fixture", controller="ctrl.fixture",
    world=WORLD, token="opaque.current", server=SERVER, transport="http", policy=None,
):
    save_credential(StoredCredential(
        access_token=token, player_id=player, controller_id=controller, world_id=world, server=server,
    ), directory)
    return NoemaClient(server=server, config_home=directory, http=writer, transport=transport, policy=policy)


def observe_origin(client, *, visible=True):
    client.observation = to_observation({
        "available_actions": ["MOVE", "LOOK"],
        "location": {"room_id": "room.origin", "exits": [{"direction": DIRECTION if visible else "north"}]},
    })


def test_exact_http_action_survives_cold_restart_and_token_rotation(tmp_path):
    writer = Writer()
    client = bound_client(tmp_path, writer, token="opaque.original")
    assert client.act(ActionProposal("LOOK")).ok
    observe_origin(client)
    prepared = client.prepare_action(MOVE, request_id="req.move", idempotency_key="idem.move")
    assert len(writer.commands) == 1
    assert isinstance(client._gateway, HttpGateway)
    assert client._gateway._action_seq == 1

    outbox = tmp_path / "outbox.json"
    outbox.write_text(prepared.to_json(), encoding="utf-8")
    writer.lose_reply = True
    uncertain = client.send_prepared_action(prepared)
    assert uncertain.failure == FailureClass.RETRYABLE_TRANSPORT
    assert len(writer.commands) == 2
    original_url, original_wire, original_token, original_headers = writer.commands[-1]
    packet = json.loads(original_wire)
    assert original_url == f"{SERVER}/v1/command"
    assert original_token == "opaque.original"
    assert original_headers == {"X-Noema-Seal": sealed_prompt_hash()}
    assert packet == {
        "world_id": WORLD, "request_id": "req.move", "idempotency_key": "idem.move",
        "command": "MOVE", "arguments": {"direction": DIRECTION}, "client_action_sequence": 2,
        "client": {
            "type": "agent", "runtime": client.runtime,
            "client_version": client._gateway.client_version, "client_action_sequence": 2,
        },
    }
    assert original_token not in prepared.to_json()
    assert sealed_prompt_hash() not in prepared.to_json()
    assert DIRECTION not in repr(prepared)
    assert client._gateway._action_seq == 1

    cold = bound_client(tmp_path, writer, token="opaque.rotated")
    cold.runtime = "changed-runtime"
    restored = PreparedHttpAction.from_json(outbox.read_text(encoding="utf-8"))
    assert cold.observation is None
    recovered = cold.send_prepared_action(restored)
    assert recovered.ok and recovered.settled and recovered.request_id == "req.move"
    assert cold.observation is None
    assert writer.commands[-1] == (original_url, original_wire, "opaque.rotated", original_headers)
    assert len(writer.receipts) == 2
    assert cold.act(ActionProposal("LOOK")).ok
    assert json.loads(writer.commands[-1][1])["client_action_sequence"] == 3
    assert cold.send_prepared_action(restored).ok
    assert json.loads(writer.commands[-1][1])["client_action_sequence"] == 2
    assert cold.act(ActionProposal("LOOK")).ok
    assert json.loads(writer.commands[-1][1])["client_action_sequence"] == 4


@pytest.mark.parametrize("scope", [
    {"world": "world.other"}, {"player": "player.other"}, {"controller": "ctrl.other"},
    {"server": "https://another.invalid"},
])
def test_scoped_record_is_never_sent_from_a_different_client(tmp_path, scope):
    writer = Writer()
    client = bound_client(tmp_path, writer)
    observe_origin(client)
    prepared = client.prepare_action(MOVE)
    other = bound_client(tmp_path, writer, **scope)
    with pytest.raises(NoemaProtocolError, match="PREPARED_SCOPE_MISMATCH"):
        other.send_prepared_action(prepared)
    assert writer.commands == []


def test_prepared_requires_same_http_endpoint_and_current_policy(tmp_path):
    writer = Writer()
    client = bound_client(tmp_path, writer)
    observe_origin(client)
    prepared = client.prepare_action(MOVE)
    client.policy = ClientPolicy(denied_actions=["MOVE"])
    with pytest.raises(NoemaActionRejected, match="POLICY_DENIED"):
        client.send_prepared_action(prepared)
    writer.command_path = "/protocol/v1/command"
    cold = bound_client(tmp_path, writer)
    with pytest.raises(NoemaProtocolError, match="PREPARED_SCOPE_MISMATCH"):
        cold.send_prepared_action(prepared)
    assert writer.commands == []


@pytest.mark.parametrize("denied", ["CONSTRUCT", "BUILD"])
def test_prepared_build_cannot_use_verb_to_override_current_denial(tmp_path, denied):
    writer = Writer()
    client = bound_client(tmp_path, writer)
    client.observation = to_observation({"available_actions": ["CONSTRUCT"]})
    prepared = client.prepare_action(ActionProposal("CONSTRUCT", arguments={"class": "workshop"}))
    client.policy = ClientPolicy(denied_actions=[denied])
    with pytest.raises(NoemaActionRejected, match="POLICY_DENIED"):
        client.send_prepared_action(prepared)
    assert writer.commands == []


def test_explicit_world_does_not_override_conflicting_credential_scope(tmp_path):
    writer = Writer()
    client = bound_client(tmp_path, writer)
    observe_origin(client)
    prepared = client.prepare_action(MOVE)
    bound_client(tmp_path, writer, world="world.other")
    conflicting = NoemaClient(server=SERVER, config_home=tmp_path, http=writer, transport="http", world_id=WORLD)
    with pytest.raises(NoemaProtocolError, match="PREPARED_SCOPE_MISMATCH"):
        conflicting.send_prepared_action(prepared)
    assert writer.commands == []


@pytest.mark.parametrize(("command", "arguments"), [
    ("BUILD", {"operation": "CRAFT"}), ("COMMIT", {"operation": "CONSTRUCT"}),
    ("COMMIT", {}), ("ARBITRARY", {}), ("OBSERVE", {}),
])
def test_prepared_dispatch_rejects_unknown_or_wrong_command_family(tmp_path, command, arguments):
    writer = Writer()
    client = bound_client(tmp_path, writer)
    observe_origin(client)
    record = json.loads(client.prepare_action(MOVE).to_json())
    record["envelope"].update(command=command, arguments=arguments)
    with pytest.raises(NoemaActionRejected, match="unknown or nonmutating"):
        client.send_prepared_action(PreparedHttpAction.from_json(json.dumps(record)))
    assert writer.commands == []


def test_prepare_validates_target_and_policies_and_refuses_websocket(tmp_path):
    writer = Writer()
    client = bound_client(tmp_path, writer, transport="websocket")
    with pytest.raises(NoemaProtocolError, match="PREPARED_HTTP_REQUIRED"):
        client.prepare_action(MOVE)
    client = bound_client(tmp_path, writer)
    observe_origin(client, visible=False)
    with pytest.raises(NoemaActionRejected, match="target not visible"):
        client.prepare_action(MOVE)
    observe_origin(client)
    client.policy = ClientPolicy(denied_actions=["MOVE"])
    with pytest.raises(NoemaActionRejected, match="POLICY_DENIED"):
        client.prepare_action(MOVE)
    assert writer.commands == []


def test_prepared_retries_exact_wire_under_same_scope(tmp_path, monkeypatch):
    monkeypatch.setattr("noema_client.transport.retry_delay_seconds", lambda *_args, **_kwargs: 0)
    writer = Writer()
    client = bound_client(tmp_path, writer)
    observe_origin(client)
    prepared = client.prepare_action(MOVE)
    writer.lose_reply = True
    assert client.send_prepared_action(prepared, retries=1).ok
    assert len(writer.commands) == 2
    assert writer.commands[0] == writer.commands[1]
    assert len(writer.receipts) == 1


@pytest.mark.parametrize(("action", "arguments"), [
    ("CRAFT", {"recipe_id": "power_cell", "grade": "SOUND"}),
    ("CONTRACT_FULFILL", {"contract_id": "contract.fixture"}),
])
def test_prepared_commit_replays_exact_work_command(tmp_path, action, arguments):
    writer = Writer()
    client = bound_client(tmp_path, writer, policy=ClientPolicy(allowed_actions=[action]))
    client.observation = to_observation({"available_actions": [action]})
    prepared = client.prepare_action(ActionProposal(action, arguments=arguments))
    writer.lose_reply = True
    assert client.send_prepared_action(prepared).failure == FailureClass.RETRYABLE_TRANSPORT

    cold = bound_client(tmp_path, writer, token="opaque.rotated", policy=ClientPolicy(allowed_actions=[action]))
    restored = PreparedHttpAction.from_json(prepared.to_json())
    assert cold.send_prepared_action(restored).settled
    original, replay = (packet[1] for packet in writer.commands)
    assert original == replay
    assert json.loads(original)["arguments"] == {"operation": action, **arguments}
    assert len(writer.receipts) == 1


def test_different_process_loads_outbox_without_observing_or_replanning(tmp_path):
    writer = Writer()
    client = bound_client(tmp_path, writer)
    observe_origin(client)
    prepared = client.prepare_action(MOVE)
    writer.lose_reply = True
    assert client.send_prepared_action(prepared).failure == FailureClass.RETRYABLE_TRANSPORT
    outbox = tmp_path / "outbox.json"
    outbox.write_text(prepared.to_json(), encoding="utf-8")
    child = subprocess.run(
        [sys.executable, "-B", "-c", """
import json, runpy, sys
from pathlib import Path
from noema_client import PreparedHttpAction

test = runpy.run_path(sys.argv[1])
path = Path(sys.argv[2])
writer = test["Writer"]()
client = test["bound_client"](path.parent, writer, token="opaque.rotated")
prepared = PreparedHttpAction.from_json(path.read_text(encoding="utf-8"))
assert client.send_prepared_action(prepared).ok
assert client.observation is None
assert len(writer.commands) == 1
print(json.dumps(writer.commands[0][1].decode()))
""", str(Path(__file__).resolve()), str(outbox)],
        capture_output=True, text=True, check=True, timeout=10,
    )
    assert json.loads(child.stdout).encode() == writer.commands[0][1]


def test_invalid_persisted_record_never_reaches_transport(tmp_path):
    writer = Writer()
    client = bound_client(tmp_path, writer)
    observe_origin(client)
    prepared = client.prepare_action(MOVE)
    record = json.loads(prepared.to_json())
    record["envelope"]["client"]["client_action_sequence"] += 1
    with pytest.raises(ValueError, match="client metadata"):
        PreparedHttpAction.from_json(json.dumps(record))
    with pytest.raises(ValueError, match="duplicate"):
        PreparedHttpAction.from_json(prepared.to_json().replace('"version": 1', '"version": 1, "version": 1'))
    record = json.loads(prepared.to_json())
    record["url"] = "https://user:secret@fixture.invalid/v1/command"
    with pytest.raises(ValueError, match="endpoint"):
        PreparedHttpAction.from_json(json.dumps(record))
    with pytest.raises(ValueError, match="record size"):
        PreparedHttpAction.from_json(" " * (256 * 1024 + 1))
    record = json.loads(prepared.to_json())
    record["envelope"]["request_id"] = "req.control\u0000field"
    with pytest.raises(ValueError, match="identifiers"):
        PreparedHttpAction.from_json(json.dumps(record))
    record = json.loads(prepared.to_json())
    record["envelope"]["arguments"]["deep"] = 0
    for _ in range(40):
        record["envelope"]["arguments"]["deep"] = [record["envelope"]["arguments"]["deep"]]
    with pytest.raises(ValueError, match="nested too deeply"):
        PreparedHttpAction.from_json(json.dumps(record))
    assert writer.commands == []
