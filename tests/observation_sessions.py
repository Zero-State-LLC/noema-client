"""Exercise the same two Controller sessions against synthetic or pinned Worker responses."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from fake_ws import FakeWsServer

from noema_client import NoemaClient
from noema_client.auth import StaticTokenProvider
from noema_client.protocol import WebSocketGateway
from noema_client.transport import HttpGateway

SCHEMA = "noema.hosted-observation/1"
UNSUPPORTED = "noema.hosted-observation/2"
ORIGIN = "https://noema.invalid"
# Exact projection in Noema's observation-negotiation.test.ts, scoped to this fixture.
EXTENSION = {"identity_schema", "world_id", "genesis_id", "controller_id", "profile", "protocol", "revision"}
ROUNDS = [
    ("selected", "legacy"),
    ("legacy", "selected"),
    ("unsupported", "selected"),
    ("selected", "unsupported"),
    # Reopen both transports. Neither first request opts in.
    ("legacy", "legacy"),
    ("selected", "selected"),
]


class Socket(FakeWsServer):
    """Use the existing in-memory handshake. Only OBSERVE goes to the comparison."""

    def __init__(self, scope, dispatch):
        super().__init__()
        self.scope = scope
        self.dispatch = dispatch

    def handle(self, msg, sock):
        if msg["type"] == "OBSERVE":
            assert msg["body"]["arguments"] == msg["body"]["action"]["parameters"]
            return self.dispatch(msg)
        assert msg["type"] in {"HELLO", "AUTH", "DISCONNECT"}
        reply = super().handle(msg, sock)
        if msg["type"] == "AUTH":
            for key in ("player_id", "controller_id"):
                reply["body"][key] = self.scope[key]
        return reply


def gateway(transport, scope, dispatch):
    provider = StaticTokenProvider("fixture")
    if transport == "http":
        def post(method, url, body, *_args, **_kwargs):
            assert (method, url) == ("POST", ORIGIN + "/v1/command")
            return dispatch(body)

        return HttpGateway(ORIGIN, provider, world_id=scope["world_id"], http=post)
    socket = Socket(scope, dispatch)
    return WebSocketGateway(
        "wss://noema.invalid/protocol/v1/ws", provider, seal=socket.accepted_seal,
        connect_factory=socket.connect,
    )


def run(transport, scopes, exchange, home):
    """Validate request-local selection, identity and the independent snapshot for each response."""
    assert transport in ("http", "websocket")
    assert len(scopes) == 2 and all(scopes[0][k] != scopes[1][k] for k in ("player_id", "controller_id"))
    clients = []
    seen = []

    def bind(slot, generation):
        scope = scopes[slot]
        client = clients[slot]

        def dispatch(packet):
            body = packet if transport == "http" else packet["body"]
            assert body["command"] == "OBSERVE"
            response, snapshot = exchange(slot, generation, packet)
            if not body["arguments"]:
                result = response if transport == "http" else response["body"]
                raw = result["observation"]
                assert raw["player_id"] == scope["player_id"], "legacy Player does not match the session"
                assert EXTENSION.isdisjoint(raw), "legacy projection contains negotiated fields"
            seen.append((slot, generation, body["arguments"], snapshot))
            return response

        client.session.connected = True
        client.session.player_id = scope["player_id"]
        client.session.controller_id = scope["controller_id"]
        client._gateway = gateway(transport, scope, dispatch)

    for slot, scope in enumerate(scopes):
        clients.append(NoemaClient(ORIGIN, config_home=home / str(slot), world_id=scope["world_id"]))
        bind(slot, 0)
    try:
        for index, modes in enumerate(ROUNDS):
            generation = int(index >= 4)
            for slot, mode in enumerate(modes):
                client, scope = clients[slot], scopes[slot]
                if index == 4:
                    client.close()
                    bind(slot, generation)
                other = clients[1 - slot]
                previous = other.observation
                count = len(seen)
                if mode == "unsupported":
                    args = {"observation_schema": UNSUPPORTED}
                    result = client._gateway.send_command("OBSERVE", dict(args), retries=0)
                    assert not result.ok and result.observation is None
                    assert result.error["code"] == "INVALID_REQUEST", "expected INVALID_REQUEST"
                elif mode == "selected":
                    args = {"observation_schema": SCHEMA}
                    obs = client.observe_readonly(require_identity=True, expected_genesis_id=scope["genesis_id"])
                    assert obs.identity and all(getattr(obs.identity, k) == v for k, v in scope.items())
                else:
                    args = {}
                    obs = client.observe()
                    assert obs.identity is None, "legacy observation retained a selector"
                assert other.observation is previous and len(seen) == count + 1
                assert seen[-1][:3] == (slot, generation, args)
                if mode != "unsupported":
                    expected = seen[-1][3]
                    assert (obs.cycle, obs.sequence) == (expected["cycle"], expected["sequence"])
                    assert client.session.cycle == obs.cycle
                    if obs.identity:
                        assert (obs.identity.cycle, obs.identity.sequence) == (obs.cycle, obs.sequence)
    finally:
        for client in clients:
            client.close()
    return len(seen)


def compare(worker, transport):
    script = Path(__file__).with_name("worker_observations.mjs")
    with tempfile.TemporaryDirectory() as home, subprocess.Popen(
        ["node", "--experimental-transform-types", str(script), str(worker), transport],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env={"PATH": os.environ["PATH"]},
    ) as process:
        def exchange(slot, generation, packet):
            print(json.dumps([slot, generation, packet]), file=process.stdin, flush=True)
            return json.loads(process.stdout.readline())

        scopes = json.loads(process.stdout.readline())
        count = run(transport, scopes, exchange, Path(home))
        process.stdin.close()
        if process.wait(timeout=10) != 0:
            raise RuntimeError("Worker comparison failed")
        print(f"OBSERVED {transport} matched {count} OBSERVE requests across two Controller sessions.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Observation comparison requires Python assertions")
    for name in ("http", "websocket"):
        compare(Path(sys.argv[1]).resolve(), name)
