import pytest

from noema_client import NoemaClient
from noema_client.config import StoredCredential, save_credential
from noema_client.errors import FailureClass, NoemaAuthError, NoemaError, NoemaProtocolError
from noema_client.observations import to_observation
from noema_client.transport import HttpGateway
from noema_client.auth import StaticTokenProvider
from test_observation_identity import payload


def make_client(tmp_path, data):
    save_credential(
        StoredCredential(
            access_token="opaque",
            server="https://fixture",
            player_id="player.one",
            controller_id="controller.one",
        ),
        tmp_path,
    )
    client = NoemaClient(server="https://fixture", config_home=tmp_path, world_id="world.one")
    calls = []

    def http(method, url, body, token, **kwargs):
        calls.append(body["command"])
        return {"ok": True, "observation": data}

    client._gateway = HttpGateway("https://fixture", StaticTokenProvider("opaque"), http=http)
    return client, calls


def test_readonly_success(tmp_path):
    client, calls = make_client(tmp_path, payload())
    obs = client.observe_readonly(require_identity=True, expected_genesis_id="genesis.one")
    assert obs.identity.world_id == "world.one"
    assert calls == ["OBSERVE"]


@pytest.mark.parametrize(
    "changes",
    [
        {"world_id": "wrong"},
        {"player_id": "wrong"},
        {"controller_id": "wrong"},
        {"genesis_id": "wrong"},
        {"identity_schema": "future"},
    ],
)
def test_mismatch_preserves_state(tmp_path, changes):
    data = payload()
    data.update(changes)
    client, calls = make_client(tmp_path, data)
    before = client.observation = to_observation({"cycle": 99})
    session_before = vars(client.session).copy()
    with pytest.raises(NoemaProtocolError):
        client.observe_readonly(require_identity=True, expected_genesis_id="genesis.one")
    assert client.observation is before
    assert vars(client.session) == session_before
    assert calls == ["OBSERVE"]


def test_missing_identity_strict_and_legacy(tmp_path):
    client, calls = make_client(tmp_path, {"world_name": "legacy"})
    with pytest.raises(NoemaProtocolError):
        client.observe_readonly(require_identity=True)
    assert client.observation is None
    assert client.observe_readonly().world == "legacy"
    assert calls == ["OBSERVE", "OBSERVE"]


def test_strict_needs_context(tmp_path):
    client = NoemaClient(server="https://fixture", config_home=tmp_path)
    with pytest.raises(NoemaError):
        client.observe_readonly(require_identity=True)


@pytest.mark.parametrize("code", ["NOT_IN_WORLD", "NOT_AUTHORIZED", "TOKEN_EXPIRED", "TOKEN_REVOKED"])
def test_http_failure_no_entry_or_retry(tmp_path, code):
    from fake_server import FakeNoema, serve_fake

    fake = FakeNoema()
    fake.fail_command = "OBSERVE"
    fake.fail_error = {"code": code, "message": "denied"}
    origin, server, _ = serve_fake(fake)
    try:
        save_credential(
            StoredCredential(
                access_token="opaque", server=origin, player_id="player.fixture", controller_id="ctrl.fixture"
            ),
            tmp_path,
        )
        client = NoemaClient(server=origin, config_home=tmp_path, transport="http")
        before = vars(client.session).copy()
        with pytest.raises(NoemaError):
            client.observe_readonly(require_identity=True)
        assert vars(client.session) == before
        assert client.observation is None
        assert [c["command"] for c in fake.commands] == ["OBSERVE"]
        assert not fake.in_world
        assert fake.device_starts == 0
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("transport", ["http", "websocket"])
def test_actual_transport_identity_and_loss(tmp_path, transport):
    from fake_server import FakeNoema, serve_fake
    from fake_ws import FakeWsServer

    data = payload()
    data.update(player_id="player.fixture", controller_id="ctrl.fixture")
    fake = FakeNoema()
    fake.observation = lambda: dict(data)
    ws = FakeWsServer()
    ws._observation = lambda: dict(data)
    origin, server, _ = serve_fake(fake)
    try:
        save_credential(
            StoredCredential(
                access_token="opaque", server=origin, player_id="player.fixture", controller_id="ctrl.fixture"
            ),
            tmp_path,
        )
        client = NoemaClient(
            server=origin,
            config_home=tmp_path,
            transport=transport,
            world_id="world.one",
            ws_connect=ws.connect,
        )
        first = client.observe_readonly(require_identity=True)
        assert first.identity.genesis_id == "genesis.one"
        session_before = vars(client.session).copy()
        data.pop("identity_schema")
        with pytest.raises(NoemaProtocolError):
            client.observe_readonly(require_identity=True)
        assert client.observation is first
        assert vars(client.session) == session_before
        if transport == "http":
            assert [c["command"] for c in fake.commands] == ["OBSERVE", "OBSERVE"]
        else:
            commands = [f for f in ws.frames if f["type"] not in {"HELLO", "AUTH"}]
            assert [f["body"]["command"] for f in commands] == ["OBSERVE", "OBSERVE"]
        assert not fake.in_world and not ws.in_world
    finally:
        client.close()
        server.shutdown()
        server.server_close()


def test_expired_credential_does_not_send(tmp_path):
    import base64
    import json

    client, calls = make_client(tmp_path, payload())
    encoded = base64.urlsafe_b64encode(json.dumps({"exp": 1}).encode()).decode().rstrip("=")
    client._credential.access_token = f"header.{encoded}.signature"
    with pytest.raises(NoemaError, match="NOT_AUTHORIZED"):
        client.observe_readonly(require_identity=True)
    assert calls == []


def test_session_context_also_checked(tmp_path):
    client, calls = make_client(tmp_path, payload())
    client.session.player_id = "other"
    with pytest.raises(NoemaProtocolError, match="player_id mismatch"):
        client.observe_readonly(require_identity=True)
    assert calls == ["OBSERVE"]


def test_strict_context_not_inferred_from_response(tmp_path):
    client, calls = make_client(tmp_path, payload())
    client._credential.player_id = None
    client._credential.controller_id = None
    with pytest.raises(NoemaError, match="AUTH_REQUIRED"):
        client.observe_readonly(require_identity=True)
    assert calls == []


@pytest.mark.parametrize("change", [{"genesis_id": "new"}, {"identity_schema": None}])
def test_previously_bound_identity_cannot_rebind_even_when_not_strict(tmp_path, change):
    data = payload()
    client, _ = make_client(tmp_path, data)
    first = client.observe_readonly(require_identity=True)
    before = vars(client.session).copy()
    if "identity_schema" in change:
        data.pop("identity_schema")
    else:
        data.update(change)
    with pytest.raises(NoemaProtocolError):
        client.observe_readonly()
    assert client.observation is first
    assert vars(client.session) == before


@pytest.mark.parametrize("code", ["NOT_AUTHORIZED", "AUTH_REQUIRED", "TOKEN_EXPIRED", "TOKEN_REVOKED"])
def test_websocket_terminal_auth_no_reconnect(tmp_path, code):
    from fake_ws import FakeWsServer
    from noema_client.protocol import WebSocketGateway

    class Denied(FakeWsServer):
        def handle(self, msg, sock):
            if msg["type"] == "OBSERVE":
                self.frames.append(msg)
                return {
                    "protocol": "agent-protocol/v1",
                    "type": "ERROR",
                    "request_id": msg["request_id"],
                    "error": {"code": code, "message": "authorization denied"},
                }
            return super().handle(msg, sock)

    client, _ = make_client(tmp_path, payload())
    server = Denied()
    server.require_seal = False
    gateway = WebSocketGateway(
        "ws://fixture/protocol/v1/ws", StaticTokenProvider("opaque"), connect_factory=server.connect
    )
    gateway.connect_session()
    client._gateway = gateway
    before = vars(client.session).copy()
    with pytest.raises(NoemaAuthError):
        client.observe_readonly(require_identity=True)
    assert client.observation is None
    assert vars(client.session) == before
    assert server.connections == 1
    assert [f["type"] for f in server.frames] == ["HELLO", "AUTH", "OBSERVE"]
    gateway.close()


@pytest.mark.parametrize("code", ["NOT_AUTHORIZED", "AUTH_REQUIRED", "TOKEN_EXPIRED", "TOKEN_REVOKED"])
@pytest.mark.parametrize("envelope", ["ERROR", "OBSERVE"])
def test_websocket_auth_failure_classified_without_retry(tmp_path, code, envelope):
    from fake_ws import FakeWsServer
    from noema_client.protocol import WebSocketGateway

    class Denied(FakeWsServer):
        def handle(self, msg, sock):
            if msg["type"] == "OBSERVE":
                self.frames.append(msg)
                failure = {"code": code, "message": "authorization denied"}
                response = {
                    "protocol": "agent-protocol/v1",
                    "type": envelope,
                    "request_id": msg["request_id"],
                }
                if envelope == "ERROR":
                    response["error"] = failure
                else:
                    response["body"] = {"ok": False, "error": failure}
                return response
            return super().handle(msg, sock)

    server = Denied()
    server.require_seal = False
    gateway = WebSocketGateway(
        "ws://fixture/protocol/v1/ws", StaticTokenProvider("opaque"), connect_factory=server.connect
    )
    gateway.connect_session()
    result = gateway.send_command("OBSERVE", retries=2)
    assert not result.ok
    assert result.failure == FailureClass.AUTH_REQUIRED
    assert result.error["code"] == code
    assert server.connections == 1
    assert [f["type"] for f in server.frames] == ["HELLO", "AUTH", "OBSERVE"]
    gateway.close()


@pytest.fixture(params=["http", "websocket"])
def serialized_client(request, tmp_path):
    from fake_server import FakeNoema, serve_fake
    from fake_ws import FakeWsServer

    data = payload()
    data.update(player_id="player.fixture", controller_id="ctrl.fixture", available_actions=["WAIT"])
    fake = FakeNoema()
    fake.observation = lambda: dict(data)
    ws = FakeWsServer()
    ws._observation = lambda: dict(data)
    origin, server, _ = serve_fake(fake)
    save_credential(
        StoredCredential(
            access_token="opaque", server=origin, player_id="player.fixture", controller_id="ctrl.fixture"
        ),
        tmp_path,
    )
    client = NoemaClient(
        server=origin,
        config_home=tmp_path,
        transport=request.param,
        world_id="world.one",
        ws_connect=ws.connect,
    )

    def commands():
        if request.param == "http":
            return fake.commands
        return [f["body"] for f in ws.frames if f["type"] in {"OBSERVE", "ACT"}]

    try:
        yield client, fake, ws, data, commands
    finally:
        client.close()
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("require_identity", [False, True])
def test_readonly_serialized_hosted_schema_opt_in(serialized_client, require_identity):
    client, fake, ws, _, commands = serialized_client
    client.observe_readonly(require_identity=require_identity)
    sent = commands()
    assert [body["command"] for body in sent] == ["OBSERVE"]
    assert sent[0]["arguments"] == {"observation_schema": "noema.hosted-observation/1"}
    if client.transport_pref == "websocket":
        assert sent[0]["action"]["parameters"] == sent[0]["arguments"]
    assert not fake.in_world and not ws.in_world


def test_legacy_observe_and_action_do_not_opt_in(serialized_client):
    from noema_client import ActionProposal

    client, fake, ws, _, commands = serialized_client
    client.observe()
    assert client.act(ActionProposal(action="WAIT")).ok
    assert [body["command"] for body in commands()] == ["OBSERVE", "WAIT"]
    assert all("observation_schema" not in body["arguments"] for body in commands())
    assert not fake.in_world and not ws.in_world


def test_old_server_legacy_response_allowed_only_nonstrict(serialized_client):
    client, fake, ws, data, commands = serialized_client
    data.pop("identity_schema")
    first = client.observe_readonly()
    assert first.identity is None
    before = vars(client.session).copy()
    with pytest.raises(NoemaProtocolError, match="OBSERVATION_IDENTITY_REQUIRED"):
        client.observe_readonly(require_identity=True)
    assert client.observation is first
    assert vars(client.session) == before
    assert [body["command"] for body in commands()] == ["OBSERVE", "OBSERVE"]
    assert all(
        body["arguments"] == {"observation_schema": "noema.hosted-observation/1"} for body in commands()
    )
    assert not fake.in_world and not ws.in_world


@pytest.mark.parametrize("code", ["UNSUPPORTED_OBSERVATION_SCHEMA", "INVALID_SCHEMA"])
def test_schema_failure_preserves_state_without_fallback(serialized_client, code):
    client, fake, ws, _, commands = serialized_client
    fake.fail_command = "OBSERVE"
    fake.fail_error = {"code": code, "message": "schema refused"}
    handle = ws.handle

    def reject(msg, sock):
        if msg["type"] == "OBSERVE":
            ws.frames.append(msg)
            return {
                "protocol": "agent-protocol/v1",
                "type": "ERROR",
                "request_id": msg["request_id"],
                "error": fake.fail_error,
            }
        return handle(msg, sock)

    ws.handle = reject
    previous = client.observation = to_observation({"world_name": "previous", "cycle": 9})
    before = vars(client.session).copy()
    with pytest.raises(NoemaError, match=code):
        client.observe_readonly(require_identity=True)
    assert client.observation is previous
    assert vars(client.session) == before
    assert [body["command"] for body in commands()] == ["OBSERVE"]
    assert commands()[0]["arguments"] == {"observation_schema": "noema.hosted-observation/1"}
    assert not fake.in_world and not ws.in_world


@pytest.mark.parametrize("field", ["player_id", "controller_id"])
def test_repeated_readonly_keeps_auth_ack_constraints(tmp_path, field):
    from fake_server import FakeNoema, serve_fake
    from fake_ws import FakeWsServer

    ws = FakeWsServer()
    original = ws.handle

    def substitute_ack(msg, sock):
        reply = original(msg, sock)
        if msg["type"] == "AUTH":
            reply["body"][field] = "authenticated.other"
        return reply

    ws.handle = substitute_ack
    data = payload()
    data.update(player_id="player.fixture", controller_id="ctrl.fixture")
    ws._observation = lambda: dict(data)
    origin, server, _ = serve_fake(FakeNoema())
    save_credential(
        StoredCredential(
            access_token="opaque", server=origin, player_id="player.fixture", controller_id="ctrl.fixture"
        ),
        tmp_path,
    )
    client = NoemaClient(
        server=origin,
        config_home=tmp_path,
        transport="websocket",
        ws_connect=ws.connect,
        world_id="world.one",
    )
    before_obs = client.observation = to_observation({"world_name": "previous", "cycle": 99})
    before_session = vars(client.session).copy()
    try:
        for _ in range(2):
            with pytest.raises(NoemaProtocolError, match=f"{field} mismatch"):
                client.observe_readonly(require_identity=True)
            assert client.observation is before_obs
            assert vars(client.session) == before_session
        assert ws.connections == 1
        assert not ws.in_world
    finally:
        client.close()
        server.shutdown()
        server.server_close()


def test_readonly_without_credential_ids_recovers_after_corrected_response(tmp_path):
    from fake_server import FakeNoema, serve_fake
    from fake_ws import FakeWsServer

    ws = FakeWsServer()
    data = payload()
    data.update(player_id="player.wrong", controller_id="ctrl.fixture")
    ws._observation = lambda: dict(data)
    origin, server, _ = serve_fake(FakeNoema())
    save_credential(StoredCredential(access_token="opaque", server=origin), tmp_path)
    client = NoemaClient(
        server=origin,
        config_home=tmp_path,
        transport="websocket",
        ws_connect=ws.connect,
        world_id="world.one",
    )
    before_session = vars(client.session).copy()
    try:
        with pytest.raises(NoemaProtocolError, match="player_id mismatch"):
            client.observe_readonly(require_identity=True)
        assert client.observation is None
        assert vars(client.session) == before_session
        data["player_id"] = "player.fixture"
        observed = client.observe_readonly(require_identity=True)
        assert observed.identity.player_id == "player.fixture"
        assert client.session.player_id == "player.fixture"
        assert client.session.controller_id == "ctrl.fixture"
        assert client.session.transport == "websocket"
        assert ws.connections == 1
        assert not ws.in_world
    finally:
        client.close()
        server.shutdown()
        server.server_close()


def test_expected_genesis_id_comparison_only_when_nonstrict(tmp_path):
    from noema_client import ObservationIdentityError

    # Missing identity when expected_genesis_id is provided -> never falls back to expected_genesis_id.
    legacy_client, legacy_calls = make_client(tmp_path, {"world_name": "legacy"})
    with pytest.raises(ObservationIdentityError) as missing_exc:
        legacy_client.observe_readonly(require_identity=False, expected_genesis_id="genesis.one")
    assert missing_exc.value.code == "OBSERVATION_IDENTITY_REQUIRED"
    assert legacy_client.observation is None
    assert legacy_calls == ["OBSERVE"]

    # Mismatched genesis_id when require_identity=False -> typed mismatch error, no state update.
    mismatch_data = payload()
    mismatch_data["genesis_id"] = "genesis.other"
    client, calls = make_client(tmp_path, mismatch_data)
    before = client.observation = to_observation({"cycle": 5})
    session_before = vars(client.session).copy()
    with pytest.raises(ObservationIdentityError) as mismatch_exc:
        client.observe_readonly(require_identity=False, expected_genesis_id="genesis.one")
    assert mismatch_exc.value.code == "OBSERVATION_IDENTITY_MISMATCH"
    assert client.observation is before
    assert vars(client.session) == session_before
    assert calls == ["OBSERVE"]


@pytest.mark.parametrize("envelope", ["ERROR", "OBSERVE"])
def test_websocket_not_in_world_no_entry_or_reconnect(tmp_path, envelope):
    from fake_ws import FakeWsServer

    from noema_client.errors import NoemaActionRejected
    from noema_client.protocol import WebSocketGateway

    class NotInWorldWs(FakeWsServer):
        def handle(self, msg, sock):
            if msg["type"] == "OBSERVE":
                self.frames.append(msg)
                failure = {"code": "NOT_IN_WORLD", "message": "player has not entered world"}
                response = {
                    "protocol": "agent-protocol/v1",
                    "type": envelope,
                    "request_id": msg["request_id"],
                }
                if envelope == "ERROR":
                    response["error"] = failure
                else:
                    response["body"] = {"ok": False, "error": failure}
                return response
            return super().handle(msg, sock)

    client, _ = make_client(tmp_path, payload())
    server = NotInWorldWs()
    server.require_seal = False
    gateway = WebSocketGateway(
        "ws://fixture/protocol/v1/ws", StaticTokenProvider("opaque"), connect_factory=server.connect
    )
    gateway.connect_session()
    client._gateway = gateway
    before = vars(client.session).copy()
    with pytest.raises(NoemaActionRejected) as exc_info:
        client.observe_readonly(require_identity=True)
    assert exc_info.value.code == "NOT_IN_WORLD"
    assert client.observation is None
    assert vars(client.session) == before
    assert server.connections == 1
    assert not server.in_world
    assert [f["type"] for f in server.frames] == ["HELLO", "AUTH", "OBSERVE"]
    gateway.close()


def test_readonly_malformed_non_dict_observation_preserves_state(tmp_path):
    client, calls = make_client(tmp_path, ["malformed"])
    before = client.observation = to_observation({"cycle": 7})
    session_before = vars(client.session).copy()
    with pytest.raises(NoemaProtocolError) as exc_info:
        client.observe_readonly(require_identity=True)
    assert exc_info.value.code == "PROTOCOL_MISMATCH"
    assert client.observation is before
    assert vars(client.session) == session_before
    assert calls == ["OBSERVE"]
