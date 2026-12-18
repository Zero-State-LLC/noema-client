"""Offline checks of guarded Controller votes across retries."""
import json
from io import BytesIO
from types import SimpleNamespace

import pytest

from noema_client.actions import validate_proposal
from noema_client.client import NoemaClient
from noema_client.errors import NoemaActionRejected
from noema_client.observations import to_observation
from noema_client.policy import ClientPolicy
from noema_client.protocol import WebSocketGateway
from noema_client.runner import Runner
from noema_client.transport import HttpGateway
from noema_client.types import ActionProposal

GUARD = "WAIT_IF_CURRENT"
MAX = 2**53 - 1


def validated(proposal, cycle=7, **kwargs):
    return validate_proposal(proposal, to_observation({"cycle": cycle}), ClientPolicy(guard_wait=True, **kwargs))


@pytest.mark.parametrize("cycle", [0, 7, MAX])
def test_bind_wait(cycle):
    assert validate_proposal(ActionProposal("WAIT"), to_observation({}), ClientPolicy()).command == "WAIT"
    arguments = {"expected_cycle": cycle}
    explicit = ActionProposal(GUARD, arguments=arguments)
    vote = validated(ActionProposal("WAIT"), cycle)
    assert vote == validated(explicit, cycle)
    assert vote.command == GUARD and vote.arguments == arguments and vote.mutating


@pytest.mark.parametrize("value", [None, True, False, "7", -1, 7.0, MAX + 1])
def test_invalid_clock(value):
    with pytest.raises(NoemaActionRejected):
        validated(ActionProposal("WAIT"), value)
    with pytest.raises(NoemaActionRejected):
        validated(ActionProposal(GUARD, arguments={"expected_cycle": value}))


@pytest.mark.parametrize("proposal", [
    ActionProposal("WAIT", target_id="me"),
    ActionProposal("WAIT", arguments={"expected_cycle": 7}),
    ActionProposal("WAIT", arguments={"operation": "LOOK"}),
    ActionProposal(GUARD, arguments={"expected_cycle": 6}),
    ActionProposal(GUARD, arguments={"expected_cycle": 8}),
    ActionProposal(GUARD, arguments={"expected_cycle": 7, "line": "WAIT"}),
    ActionProposal(GUARD),
])
def test_reject_malformed_or_stale_proposals(proposal):
    with pytest.raises(NoemaActionRejected):
        validated(proposal)


@pytest.mark.parametrize("denied", ["WAIT", GUARD])
def test_policy_denial(denied):
    for proposal in [ActionProposal("WAIT"), ActionProposal(GUARD, arguments={"expected_cycle": 7})]:
        with pytest.raises(NoemaActionRejected, match="gated"):
            validated(proposal, denied_actions=[denied])


@pytest.mark.parametrize("code", ["INVALID_REQUEST", "STALE_HEAD", "FORBIDDEN", "NOT_IN_WORLD", "UNKNOWN_COMMAND"])
def test_http_rejection_never_replays_as_wait_or_reenters(monkeypatch, code):
    sent = []

    def respond(request, *, timeout):
        packet = json.loads(request.data)
        sent.append(packet)
        if packet["command"] == "OBSERVE":
            return BytesIO(b'{"ok":true,"observation":{"cycle":8}}')
        if len(sent) == 1:
            raise TimeoutError
        return BytesIO(json.dumps({"ok": False, "error": {"code": code}, "observation": {"cycle": 9}}).encode())

    def propose(context):
        context["canonical"]["cycle"] = 555
        return ActionProposal("WAIT")

    monkeypatch.setattr("noema_client.transport._OPENER.open", respond)
    gateway = HttpGateway("https://example.invalid", SimpleNamespace(reveal=lambda: None))
    runner = Runner(gateway, SimpleNamespace(decide=propose), ClientPolicy(guard_wait=True))
    runner.ingest({"cycle": 7})
    result = runner.turn()
    assert not result.ok and result.result.error["code"] == code
    assert [m["command"] for m in sent] == [GUARD, GUARD, "OBSERVE"]
    assert sent[0] == sent[1] and sent[0]["arguments"] == {"expected_cycle": 7}
    assert sent[0]["request_id"] and sent[0]["idempotency_key"]
    assert sent[2]["client_action_sequence"] == (1 if code in {"INVALID_REQUEST", "NOT_IN_WORLD", "UNKNOWN_COMMAND"} else 2)
    assert runner.observation.cycle == 8


def test_websocket_reconnect_preserves_guard_and_identity():
    attempts = []
    connections = []

    class Socket:
        def send(self, raw):
            self.frame = json.loads(raw)

        def recv(self):
            if self.frame["type"] == "HELLO":
                return json.dumps({"type": "HELLO_ACK", "body": {"resume_offered": True}})
            attempts.append(self.frame)
            if len(attempts) == 1:
                raise ConnectionResetError
            return json.dumps({"type": "ACT_RESULT", "body": {"ok": True, "observation": {"cycle": 8}}})

        def close(self):
            pass

    def connect(*args, **kwargs):
        connections.append(Socket())
        return connections[-1]

    gateway = WebSocketGateway("wss://example.invalid", None, connect_factory=connect, resume_token="test")
    runner = Runner(gateway, SimpleNamespace(decide=lambda _: ActionProposal("WAIT")), ClientPolicy(guard_wait=True))
    runner.ingest({"cycle": 7})
    assert runner.turn().ok and len(connections) == 2
    first, retry = attempts
    assert first == retry and first["request_id"] and first["idempotency_key"]
    assert first["type"] == "ACT" and first["client_action_sequence"] == 1
    body = first["body"]
    assert body["command"] == body["action"]["verb"] == GUARD
    assert body["arguments"] == body["action"]["parameters"] == {"expected_cycle": 7}


def test_explicit_stale_wait_cannot_be_replaced_by_alias():
    proposal = ActionProposal(GUARD, arguments={"expected_cycle": 6})
    runner = Runner(None, SimpleNamespace(decide=lambda _: proposal), ClientPolicy(guard_wait=True),
                    aliases={"wait_if_current": "wait"})
    runner.ingest({"cycle": 7})
    assert runner.turn().reason == "INVALID_PROPOSAL"


@pytest.mark.parametrize("setting", ["true", 1, "false", None])
def test_policy_requires_bool(setting):
    with pytest.raises(ValueError):
        ClientPolicy(guard_wait=setting)


def test_model_cannot_enable_guard():
    with pytest.raises(NoemaActionRejected):
        validate_proposal(ActionProposal(GUARD, arguments={"expected_cycle": 7}),
                          to_observation({"cycle": 7}), ClientPolicy())


def test_client_explicit_vote_keeps_supplied_identity(tmp_path):
    sent = []

    def submit(method, url, body, token, **kwargs):
        sent.append(body)
        return {"ok": True, "observation": {"cycle": 8}}

    client = NoemaClient("https://example.invalid", config_home=tmp_path, policy=ClientPolicy(guard_wait=True))
    client._gateway = HttpGateway(client.server, SimpleNamespace(reveal=lambda: None), http=submit)
    client.observation = to_observation({"cycle": 7})
    proposal = ActionProposal(GUARD, arguments={"expected_cycle": 7})
    result = client.act(proposal, request_id="req.test", idempotency_key="idem.test")
    assert result.ok and client.observation.cycle == 8
    with pytest.raises(NoemaActionRejected):
        client.act(proposal)
    packet, = sent
    assert packet["command"] == GUARD and packet["arguments"] == {"expected_cycle": 7}
    assert packet["request_id"] == "req.test" and packet["idempotency_key"] == "idem.test"
