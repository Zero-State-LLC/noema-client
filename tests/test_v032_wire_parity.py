"""Regression suite for noema-client 0.3.2 wire, observation, WS, error-taxonomy, and auth parity."""

from __future__ import annotations

import threading
import tomllib
from pathlib import Path
from typing import Any

import pytest

from noema_client import (
    ActionProposal,
    NoemaAuthError,
    NoemaClient,
    NoemaTransportError,
)
from noema_client.actions import _COMMIT, validate_proposal
from noema_client.adapters.scripted import ScriptedAdapter
from noema_client.affordances import ARGUMENT_KEYS, proposal_from_affordance
from noema_client.config import StoredCredential, load_credential
from noema_client.errors import FailureClass
from noema_client.observations import prepare_context, to_observation
from noema_client.policy import ClientPolicy
from noema_client.protocol import WebSocketGateway, is_retryable_ws_error
from noema_client.runner import Runner
from noema_client.transport import (
    USER_AGENT,
    HttpGateway,
    classify,
    extract_retry_after_ms,
    retry_delay_seconds,
)
from noema_client.types import CommandResult, StopReason
from tests.fake_server import FakeNoema


class _Token:
    def __init__(self, value: str = "tok.fixture-secret") -> None:
        self.value = value

    def reveal(self) -> str:
        return self.value


def test_http_client_action_sequence_top_level_and_only_advances_on_dispatch(monkeypatch):
    monkeypatch.setattr("noema_client.transport.time.sleep", lambda _s: None)
    sent: list[dict[str, Any]] = []
    outcomes: list[Any] = [
        TimeoutError("socket stalled"),
        TimeoutError("still stalled"),
        {"ok": False, "_http_status": 429, "error": {"code": "RATE_LIMITED", "message": "slow down", "retry_after_ms": 5}},
        {"ok": True, "observation": {"cycle": 1, "sequence": 1}},
        {"ok": False, "_http_status": 400, "error": {"code": "INVALID_REQUEST", "message": "bad args"}},
        {"ok": False, "_http_status": 200, "error": {"code": "FORBIDDEN", "message": "cannot do that"}},
        {"ok": True, "observation": {"cycle": 1, "sequence": 2}},
    ]

    def fake_http(method, url, body, token, headers=None):
        sent.append(body)
        nxt = outcomes.pop(0)
        if isinstance(nxt, BaseException):
            raise nxt
        return nxt

    gw = HttpGateway("https://example.invalid", _Token(), http=fake_http)

    # First call fails after 2 transport attempts -> seq stays at 1, never advances to 2.
    r1 = gw.send_command("LOOK", retries=1)
    assert r1.ok is False
    assert r1.failure == FailureClass.RETRYABLE_TRANSPORT
    assert sent[0]["client_action_sequence"] == 1
    assert sent[0]["client"]["client_action_sequence"] == 1
    assert sent[1]["client_action_sequence"] == 1
    assert sent[1]["idempotency_key"] == sent[0]["idempotency_key"]

    # Second call retries once on 429 then succeeds -> still uses seq 1, then advances.
    r2 = gw.send_command("LOOK", retries=1)
    assert r2.ok is True
    assert sent[2]["client_action_sequence"] == 1
    assert sent[3]["client_action_sequence"] == 1

    # Third call hits pre-admission HTTP 400 -> seq is 2 and must NOT advance on pre-admission error.
    r3 = gw.send_command("MOVE", {"direction": "east"}, retries=0)
    assert r3.ok is False
    assert sent[4]["client_action_sequence"] == 2

    # Fourth call hits DO domain rejection (HTTP 200) ->seq 2 WAS consumed/settled, so next seq becomes 3.
    r4 = gw.send_command("WAIT", retries=0)
    assert r4.ok is False
    assert sent[5]["client_action_sequence"] == 2

    r5 = gw.send_command("OBSERVE", retries=0)
    assert r5.ok is True
    assert sent[6]["client_action_sequence"] == 3


def _make_connection_closed_error() -> Exception:
    try:
        from websockets.exceptions import ConnectionClosedError
        from websockets.frames import Close

        return ConnectionClosedError(Close(1006, "gone"), None)
    except ModuleNotFoundError:
        class ConnectionClosedError(Exception):
            __module__ = "websockets.exceptions"

        return ConnectionClosedError("gone")


def test_ws_client_action_sequence_top_level_keepalive_and_connection_closed(monkeypatch):
    monkeypatch.setattr("noema_client.protocol.time.sleep", lambda _s: None)
    connect_calls: list[dict[str, Any]] = []
    sent_frames: list[dict[str, Any]] = []

    class FakeWs:
        def __init__(self, fail_first_act: bool) -> None:
            self.fail_first_act = fail_first_act
            self.sent: list[dict[str, Any]] = []
            self.closed = False
            self._queue: list[str] = []

        def send(self, raw: str) -> None:
            import json

            frame = json.loads(raw)
            self.sent.append(frame)
            typ = frame["type"]
            req_id = frame["request_id"]
            if typ == "HELLO":
                self._queue.append(json.dumps({"protocol": "agent-protocol/v1", "type": "HELLO_ACK", "request_id": req_id, "body": {}}))
            elif typ == "AUTH":
                self._queue.append(json.dumps({"protocol": "agent-protocol/v1", "type": "AUTH_ACK", "request_id": req_id, "body": {"player_id": "player.ws", "controller_id": "ctrl.ws", "resume_token": "r.1"}}))
            elif typ in {"ACT", "OBSERVE"}:
                sent_frames.append(frame)
                if self.fail_first_act:
                    self.fail_first_act = False
                    raise _make_connection_closed_error()
                self._queue.append(json.dumps({"protocol": "agent-protocol/v1", "type": "ACT_RESULT", "request_id": req_id, "body": {"ok": True, "observation": {"cycle": 2, "sequence": 9}}}))

        def recv(self) -> str:
            return self._queue.pop(0)

        def close(self) -> None:
            self.closed = True

    sessions = [FakeWs(fail_first_act=True), FakeWs(fail_first_act=False)]

    def fake_connect(url, **kwargs):
        connect_calls.append({"url": url, **kwargs})
        return sessions.pop(0)

    gw = WebSocketGateway("wss://example.invalid", _Token(), connect_factory=fake_connect)
    res = gw.send_command("WAIT", retries=1)
    assert res.ok is True
    assert connect_calls[0]["ping_interval"] == 20
    assert connect_calls[0]["ping_timeout"] == 20
    assert len(connect_calls) == 2
    assert len(sent_frames) == 2
    assert sent_frames[0]["client_action_sequence"] == 1
    assert sent_frames[0]["body"]["client_action_sequence"] == 1
    assert sent_frames[0]["body"]["client"]["client_action_sequence"] == 1
    assert sent_frames[1]["client_action_sequence"] == 1

    # Single-arg connect_factory compatibility check (graceful TypeError fallback)
    legacy_calls: list[str] = []

    def legacy_connect(url):
        legacy_calls.append(url)
        return FakeWs(fail_first_act=False)

    legacy_gw = WebSocketGateway("wss://example.invalid", _Token(), connect_factory=legacy_connect)
    assert legacy_gw.send_command("OBSERVE").ok is True
    assert legacy_calls == ["wss://example.invalid"]


def test_is_retryable_ws_error_handles_websockets_and_duck_typed_connection_closed():
    try:
        from websockets.exceptions import ConnectionClosedOK
        from websockets.frames import Close

        assert is_retryable_ws_error(ConnectionClosedOK(Close(1000, "bye"), None)) is True
    except ModuleNotFoundError:
        class ConnectionClosedOK(Exception):
            __module__ = "websockets.exceptions"

        assert is_retryable_ws_error(ConnectionClosedOK("bye")) is True

    class ConnectionClosed(Exception):
        pass

    assert is_retryable_ws_error(ConnectionClosed("closed")) is True
    assert is_retryable_ws_error(ValueError("local bug")) is False


def test_complete_argument_keys_org_emergency_define_and_reason_guard():
    expected_new_keys = (
        "convert_mode",
        "swap_id",
        "residue_id",
        "governance_rule",
        "rule_decision",
        "agent_id",
        "display_name",
        "name",
        "profile",
        "authority_profile",
        "role",
        "reason",
        "surface",
        "as_claim",
        "parent_claim_id",
        "signal",
        "asset",
        "room_id",
        "candidate_id",
        "defender_id",
        "expires_cycle",
        "contract_kind",
        "target_condition",
        "reward_resource",
        "reward_amount",
        "prefer_refined",
        "object_set",
        "office_precedence",
        "requires_track",
        "duration_cycles",
    )
    for key in expected_new_keys:
        assert key in ARGUMENT_KEYS, f"missing affordance argument key {key}"

    assert _COMMIT["ORG_EMERGENCY_DEFINE"] == "ORG_EMERGENCY_DEFINE"
    obs = to_observation({"world_status": "ACTIVE", "available_actions": ["ORG_EMERGENCY_DEFINE"]})
    validated = validate_proposal(
        ActionProposal(
            action="ORG_EMERGENCY_DEFINE",
            arguments={"org_id": "org.harbor", "emergency_scope_id": "emergency.breach"},
        ),
        obs,
        ClientPolicy(),
    )
    assert validated.command == "COMMIT"
    assert validated.mutating is True
    assert validated.arguments["operation"] == "ORG_EMERGENCY_DEFINE"

    aff = {
        "action": "COMMIT",
        "operation": "ORG_EMERGENCY_DEFINE",
        "org_id": "org.harbor",
        "emergency_scope_id": "emergency.breach",
        "governance_rule": "rule.curfew",
        "rule_decision": "suspend",
        "expires_cycle": 42,
        "duration_cycles": 5,
        "available": True,
    }
    proposal = proposal_from_affordance(aff)
    assert proposal is not None
    assert proposal.arguments["org_id"] == "org.harbor"
    assert proposal.arguments["emergency_scope_id"] == "emergency.breach"
    assert proposal.arguments["governance_rule"] == "rule.curfew"
    assert proposal.arguments["rule_decision"] == "suspend"
    assert proposal.arguments["expires_cycle"] == 42
    assert proposal.arguments["duration_cycles"] == 5

    # Affordance unavailability `reason` must NOT leak into MOVE/HARVEST proposals.
    unavail = {
        "action": "HARVEST",
        "operation": "HARVEST",
        "target_id": "entity.node",
        "available": False,
        "reason": "Out of stock.",
    }
    p_unavail = proposal_from_affordance(unavail)
    assert p_unavail is not None
    assert "reason" not in p_unavail.arguments

    # Agreement / sanction operations preserve `reason`.
    term_aff = {
        "action": "COMMIT",
        "operation": "AGREEMENT_TERMINATE",
        "agreement_id": "agr.1",
        "reason": "breach of quorum",
        "available": True,
    }
    p_term = proposal_from_affordance(term_aff)
    assert p_term is not None
    assert p_term.arguments["reason"] == "breach of quorum"


def test_observation_and_prepare_context_preserve_all_live_projection_fields():
    live_fields = {
        "situation": {"place": "Harbor Gate", "strain": "high"},
        "pressure": "high",
        "in_world": True,
        "play_text": "Wind shears across the catwalk.",
        "practice_lines": ["relay repair streak: 2"],
        "inherited_lines": ["elder charter"],
        "focus_lines": ["north conduit"],
        "lot_lines": ["salvage iron x4"],
        "social_memory_lines": ["aided player.b"],
        "culture_lines": ["mutual watch"],
        "discovery_lines": ["Found hatch"],
        "office_lines": ["Steward seat vacant"],
        "rumor_lines": ["Caravan due cycle 12"],
        "board_lines": ["NOTICE: Keep beacon lit"],
        "shout_lines": ["Anyone near anchor?"],
        "notice_lines": ["Harbor toll suspended"],
        "channel_lines": ["#harbor: clear"],
        "trade_notice_lines": ["Listing #4 filled"],
        "report_lines": ["Survey complete"],
        "unclaimed_lines": ["Salvage crate in Bay 2"],
        "reconstruction_lines": ["Pier restoration 60%"],
        "contests": [{"contest_id": "contest.1", "status": "open"}],
    }
    raw = {"cycle": 7, "sequence": 22, "world_name": "Perihelion", **live_fields}
    obs = to_observation(raw)
    for key, expected in live_fields.items():
        assert getattr(obs, key) == expected, f"Observation.{key} lost live field"

    ctx = prepare_context(obs, [], ClientPolicy())
    for key, expected in live_fields.items():
        assert ctx["canonical"][key] == expected, f"prepare_context canonical.{key} lost live field"


def test_error_taxonomy_429_5xx_timeouts_403_and_terminal_receipts(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr("noema_client.transport.time.sleep", lambda s: sleeps.append(s))

    # 429 / RATE_LIMITED / PACE_LIMITED -> RATE_LIMITED + retry_after_ms honored
    p429 = {"ok": False, "error": {"code": "RATE_LIMITED", "retry_after_ms": 250}}
    assert classify(p429, 429) == FailureClass.RATE_LIMITED
    assert classify({"ok": False, "error": {"code": "PACE_LIMITED", "retry_after_ms": 1200}}, 200) == FailureClass.RATE_LIMITED
    assert extract_retry_after_ms(p429) == 250.0
    delay = retry_delay_seconds(0, retry_after_ms=250.0)
    assert 0.25 <= delay <= 0.30

    # Transient store failures -> STORE_UNAVAILABLE
    assert classify({"ok": False, "error": {"code": "SETTLEMENT_RETRY"}}, 503) == FailureClass.STORE_UNAVAILABLE
    assert classify({"ok": False, "error": {"code": "POSTGRES_ERROR", "message": "canceling statement due to statement timeout"}}, 500) == FailureClass.STORE_UNAVAILABLE
    assert classify({"ok": False, "error": {"code": "57014"}}, 200) == FailureClass.STORE_UNAVAILABLE
    assert classify({"ok": False, "error": {"code": "HTTP_502"}}, 502) == FailureClass.STORE_UNAVAILABLE

    # Terminal receipt/idempotency errors -> distinct classes, not ACTION_REJECTED
    assert classify({"ok": False, "error": {"code": "COMMAND_RECEIPT_MISSING"}}, 409) == FailureClass.COMMAND_RECEIPT_MISSING
    assert classify({"ok": False, "error": {"code": "IDEMPOTENCY_CONFLICT"}}, 409) == FailureClass.IDEMPOTENCY_CONFLICT

    # 403 PLAYER_UNAVAILABLE and WORLD_FORBIDDEN must NEVER be AUTH_REQUIRED
    assert classify({"ok": False, "error": {"code": "PLAYER_UNAVAILABLE"}}, 403) == FailureClass.PLAYER_UNAVAILABLE
    assert classify({"ok": False, "error": {"code": "WORLD_FORBIDDEN"}}, 403) == FailureClass.WORLD_FORBIDDEN
    # Bare CF 1010 / empty-code 403 still maps to AUTH_REQUIRED
    assert classify({"_cloudflare_code": "1010", "error": {"message": "blocked"}}, 403) == FailureClass.AUTH_REQUIRED

    # Bounded jittered backoff called on retries (never tight zero-sleep loop)
    responses = [
        {"ok": False, "_http_status": 429, "error": {"code": "RATE_LIMITED", "retry_after_ms": 150}},
        {"ok": True, "observation": {"cycle": 1, "sequence": 1}},
    ]
    gw = HttpGateway("https://example.invalid", _Token(), http=lambda *_a, **_k: responses.pop(0))
    res = gw.send_command("LOOK", retries=1)
    assert res.ok is True
    assert len(sleeps) == 1 and sleeps[0] >= 0.15


def test_player_unavailable_and_world_forbidden_do_not_trip_auth_failure():
    for code, expected_failure in [
        ("PLAYER_UNAVAILABLE", FailureClass.PLAYER_UNAVAILABLE),
        ("WORLD_FORBIDDEN", FailureClass.WORLD_FORBIDDEN),
    ]:
        def _gw(c=code, f=expected_failure):
            class Gw:
                def send_command(self, *_a, **_k) -> CommandResult:
                    return CommandResult(False, None, {"code": c, "message": "blocked"}, False, 403, f, "k", "r")
                def close(self) -> None:
                    return None
            return Gw()

        runner = Runner(_gw(), ScriptedAdapter([ActionProposal("WAIT")]), ClientPolicy())
        runner.ingest({"world_status": "ACTIVE", "affordances": [{"action": "WAIT", "available": True}]})
        turn = runner.turn()
        assert turn.stopped is True
        assert turn.failure == expected_failure
        assert runner.breaker.reason != "auth_failure"


def test_runner_not_in_world_auto_reentry_and_opt_out():
    class NotInWorldOnce:
        def __init__(self) -> None:
            self.calls: list[str] = []
            self.in_world = False

        def send_command(self, command: str, arguments=None, **_kwargs) -> CommandResult:
            cmd = command.upper()
            self.calls.append(cmd)
            if cmd == "ENTER_WORLD":
                self.in_world = True
                return CommandResult(True, {"world_status": "ACTIVE", "in_world": True}, None, True, 200, None, "k", "r", "ACTIVE")
            if not self.in_world:
                return CommandResult(False, None, {"code": "NOT_IN_WORLD", "message": "enter first"}, False, 200, FailureClass.ACTION_REJECTED, "k", "r", "ACTIVE")
            return CommandResult(True, {"world_status": "ACTIVE", "cycle": 3, "sequence": 5}, None, True, 200, None, "k", "r", "ACTIVE")

        def close(self) -> None:
            return None

    gw1 = NotInWorldOnce()
    r1 = Runner(gw1, ScriptedAdapter([ActionProposal("WAIT")]), ClientPolicy(), auto_enter=True)
    r1.ingest({"world_status": "ACTIVE"})
    t1 = r1.turn()
    assert t1.ok is True
    assert gw1.calls == ["WAIT", "ENTER_WORLD", "WAIT"]

    gw2 = NotInWorldOnce()
    r2 = Runner(gw2, ScriptedAdapter([ActionProposal("WAIT")]), ClientPolicy(), auto_enter=False)
    r2.ingest({"world_status": "ACTIVE"})
    t2 = r2.turn()
    assert t2.ok is False
    assert "ENTER_WORLD" not in gw2.calls
    assert gw2.calls == ["WAIT", "OBSERVE"]


def test_play_stop_event_partial_turns_and_turns_type_purity(tmp_path):
    # #62: PlayReport.turns strictly holds TurnResult even when enter=True, with opening_entry separate.
    fake = FakeNoema()

    def _http(method, url, body, token, headers=None):
        path = "/" + url.split("://", 1)[1].split("/", 1)[1] if "://" in url else url
        hdrs = dict(headers or {})
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        status, payload = fake.handle(method, path, body or {}, hdrs)
        payload = dict(payload)
        payload["_http_status"] = status
        return payload

    fake.tokens["tok.fixture-secret"] = {"player_id": "player.fixture", "controller_id": "ctrl.fixture"}
    c = NoemaClient("http://fixture", config_home=tmp_path, http=_http, transport="http")
    c.seal = fake.accepted_seals[0]
    c._credential = StoredCredential("tok.fixture-secret", player_id="player.fixture", controller_id="ctrl.fixture", server="http://fixture")

    # Test stop_event waking cooldown immediately + #62 turns purity
    stop_event = threading.Event()

    class StopAfterOne:
        def __init__(self) -> None:
            self.n = 0

        def decide(self, _ctx):
            self.n += 1
            if self.n == 1:
                threading.Timer(0.05, stop_event.set).start()
            return ActionProposal("WAIT")

    report = c.play(max_actions=5, cooldown=30.0, adapter=StopAfterOne(), enter=True, stop_event=stop_event)
    assert report.stop_reason == StopReason.USER_INTERRUPT
    assert report.opening_entry is not None
    assert isinstance(report.opening_entry, CommandResult)
    assert report.opening_entry.ok is True
    assert len(report.turns) == 1
    assert all(hasattr(t, "stopped") and hasattr(t, "proposal") for t in report.turns)
    assert report.elapsed_seconds < 5.0

    # #59: Preserve partial TurnResult history if mid-session transport error raises
    class DropOnSecond:
        def __init__(self) -> None:
            self.count = 0

        def send_command(self, command: str, arguments=None, **_kwargs) -> CommandResult:
            self.count += 1
            if command.upper() == "WAIT" and self.count >= 3:
                raise NoemaTransportError("WS_GONE", "socket dropped mid-play", retryable=True, failure=FailureClass.RETRYABLE_TRANSPORT)
            return CommandResult(True, {"world_status": "ACTIVE", "cycle": self.count, "sequence": self.count}, None, True, 200, None, "k", "r", "ACTIVE")

        def close(self) -> None:
            return None

    c2 = NoemaClient("http://fixture", config_home=tmp_path, transport="http")
    c2._gateway = DropOnSecond()
    partial = c2.play(
        max_actions=5,
        adapter=ScriptedAdapter([ActionProposal("WAIT"), ActionProposal("WAIT"), ActionProposal("WAIT")]),
        enter=False,
    )
    assert partial.stop_reason == StopReason.TRANSPORT_ERROR
    assert partial.detail == "WS_GONE"
    assert len(partial.turns) == 1
    assert partial.succeeded == 1


def test_auth_lifecycle_me_rotate_revoke_and_disconnect(tmp_path):
    fake = FakeNoema()
    fake.tokens["tok.fixture-secret"] = {"player_id": "player.fixture", "controller_id": "ctrl.fixture"}

    def _http(method, url, body, token, headers=None):
        path = "/" + url.split("://", 1)[1].split("/", 1)[1] if "://" in url else url
        hdrs = dict(headers or {})
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        status, payload = fake.handle(method, path, body or {}, hdrs)
        payload = dict(payload)
        payload["_http_status"] = status
        return payload

    c = NoemaClient("http://fixture", config_home=tmp_path, http=_http, transport="http")
    c.seal = fake.accepted_seals[0]
    c._credential = StoredCredential(
        access_token="tok.fixture-secret",
        player_id="player.fixture",
        controller_id="ctrl.fixture",
        server="http://fixture",
        resume_token="resume.old",
    )
    c._bind_gateway(c._credential)
    assert c.act(ActionProposal("OBSERVE")).ok is True
    assert c._gateway._action_seq == 1

    principal = c.me()
    assert principal["player_id"] == "player.fixture"
    assert principal["controller_id"] == "ctrl.fixture"

    rotated = c.rotate_token()
    assert rotated.access_token == "tok.fixture-rotated-1"
    assert rotated.resume_token is None
    assert load_credential(tmp_path).access_token == "tok.fixture-rotated-1"
    # Active gateway rebound with new token & preserved monotonic action sequence
    assert c._gateway._action_seq == 1
    assert c.act(ActionProposal("OBSERVE")).ok is True
    assert c._gateway._action_seq == 2

    # Disconnect with remote revocation
    c.disconnect(forget=True, revoke_remote=True)
    assert load_credential(tmp_path) is None
    assert "ctrl.fixture" in fake.revoked_controllers

    # Old/revoked token rejected cleanly
    c2 = NoemaClient("http://fixture", config_home=tmp_path, http=_http, transport="http")
    c2._credential = rotated
    with pytest.raises(NoemaAuthError):
        c2.me()


def test_no_scrimshaw_ctrl_refs_and_zero_mandatory_dependencies():
    root = Path(__file__).parents[1]
    pyproject = tomllib.loads((root / "pyproject.toml").read_text())
    assert pyproject["project"]["dependencies"] == []
    assert "Zero-State-LLC/noema-client" in pyproject["project"]["urls"]["Repository"]
    assert "scrimshawlife-ctrl" not in (root / "pyproject.toml").read_text()
    assert "Zero-State-LLC/noema-client" in USER_AGENT

    for py in (root / "src").rglob("*.py"):
        text = py.read_text()
        assert "scrimshawlife-ctrl" not in text, f"stale scrimshawlife-ctrl ref in {py}"
