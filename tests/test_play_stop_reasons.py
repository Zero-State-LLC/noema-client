"""Defect 2: autonomous play stopped after exactly 3 or 6 turns with no reason.

The live 20-minute playtest saw a healthy authenticated session end after
exactly 3 or 6 turns while `cmd_play` printed only `play finished turns=N`.
These tests pin the mechanism and prove the repaired loop either makes
progress or stops with an explicit, correct reason.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from fake_server import FakeNoema, serve_fake
from fake_ws import FakeWsServer

from noema_client import NoemaClient
from noema_client.adapters.scripted import FirstValidAffordanceAdapter
from noema_client.config import StoredCredential, save_credential
from noema_client.errors import FailureClass
from noema_client.policy import ClientPolicy
from noema_client.protocol import WebSocketGateway
from noema_client.runner import Runner, proposal_fingerprint
from noema_client.transport import HttpGateway, default_http
from noema_client.types import ActionProposal, CommandResult, StopReason

BAD_HARVEST = {
    "action": "HARVEST",
    "verb": "COMMIT",
    "operation": "HARVEST",
    "label": "Harvest Salvage Cache",
    "cmd": "harvest salvage-cache 1",
    "target_id": "entity.salvage-cache",
    "target_label": "salvage-cache",
    "available": True,
}
GOOD_MOVE = {
    "action": "MOVE",
    "verb": "MOVE",
    "label": "Move east",
    "cmd": "move east",
    "target_id": "east",
    "direction": "east",
    "available": True,
}


def _observation() -> dict:
    return {
        "world_status": "ACTIVE",
        "available_actions": ["HARVEST", "MOVE", "LOOK", "WAIT"],
        "affordances": [BAD_HARVEST, GOOD_MOVE],
        "location": {
            "entities": [{"entity_id": "entity.salvage-cache", "label": "salvage-cache"}],
            "exits": [{"direction": "east", "to_room_id": "room.spoke"}],
        },
        "entities": [{"entity_id": "entity.salvage-cache", "label": "salvage-cache"}],
        "consequence": "ok",
    }


class HarvestAlwaysRejects:
    """The live shape: an advertised harvest the server always refuses."""

    def __init__(self) -> None:
        self.commands: list[tuple[str, dict]] = []

    def send_command(self, command: str, arguments=None, **kwargs) -> CommandResult:
        args = dict(arguments or {})
        self.commands.append((command.upper(), args))
        operation = str(args.get("operation") or "").upper()
        if operation == "HARVEST":
            return CommandResult(
                ok=False,
                observation=None,
                error={"code": "FORBIDDEN", "message": "Not enough stock available."},
                settled=False,
                http_status=403,
                failure=FailureClass.ACTION_REJECTED,
                idempotency_key="k",
                request_id="r",
                world_status="ACTIVE",
            )
        return CommandResult(
            ok=True,
            observation=_observation(),
            error=None,
            settled=True,
            http_status=200,
            failure=None,
            idempotency_key="k",
            request_id="r",
            world_status="ACTIVE",
        )

    def close(self) -> None:
        return None


def _runner(gateway) -> Runner:
    runner = Runner(gateway, FirstValidAffordanceAdapter(), ClientPolicy())
    runner.ingest(_observation(), world_status="ACTIVE")
    return runner


def test_one_bad_affordance_no_longer_collapses_the_session():
    """Defect 2 root cause: the adapter re-picked the identical failing action.

    HARVEST outranks MOVE, so before the fix every turn proposed the same
    rejected harvest and three consecutive failures tripped the breaker at
    turn 3. The runner must now move on to the next valid candidate.
    """
    gw = HarvestAlwaysRejects()
    runner = _runner(gw)

    first = runner.turn()
    assert first.ok is False
    assert first.proposal.arguments.get("operation") == "HARVEST"
    assert first.stopped is False

    # Every subsequent turn must stop choosing the known-bad harvest.
    for _ in range(6):
        turn = runner.turn()
        assert turn.ok is True, "a healthy alternative affordance was available"
        assert turn.proposal.action == "MOVE"
    assert runner.breaker.tripped is False


def test_avoidance_survives_an_unrelated_success():
    """A later success elsewhere must not resurrect a known-bad affordance.

    Clearing the avoid set on any success made the loop alternate
    harvest-fail / move-ok forever, burning half of every session.
    """
    gw = HarvestAlwaysRejects()
    runner = _runner(gw)
    runner.turn()
    fingerprint = "HARVEST|HARVEST|entity.salvage-cache"
    assert fingerprint in runner.avoid
    runner.turn()  # succeeds via MOVE
    assert fingerprint in runner.avoid


def test_recovered_affordance_becomes_eligible_again():
    """Avoidance is keyed to what the server advertises, not to the session.

    When the Worker stops advertising the harvest the same way — stock
    regenerated past the executable minimum — it must be retried.
    """
    gw = HarvestAlwaysRejects()
    runner = _runner(gw)
    runner.turn()
    fingerprint = "HARVEST|HARVEST|entity.salvage-cache"
    assert fingerprint in runner.avoid

    recovered = _observation()
    recovered["affordances"] = [
        {**BAD_HARVEST, "available": True, "reason": None, "stock_amount": 9},
        GOOD_MOVE,
    ]
    runner.ingest(recovered, world_status="ACTIVE")
    context = {
        "canonical": {
            "affordances": recovered["affordances"],
            "available_actions": recovered["available_actions"],
            "entities": recovered["entities"],
        },
        "system": {"permits": {}, "avoid": dict(runner.avoid)},
    }
    choice = FirstValidAffordanceAdapter().decide(context)
    assert choice is not None
    assert choice.arguments.get("operation") == "HARVEST"


def test_stale_affordance_is_refreshed_at_most_once():
    """A rejected affordance may simply be stale; refresh once via free OBSERVE, never loop."""
    gw = HarvestAlwaysRejects()
    runner = _runner(gw)
    runner.turn()
    refreshes = [c for c in gw.commands if c[0] == "OBSERVE"]
    assert len(refreshes) == 1, "exactly one bounded refresh after the rejection"
    assert [c for c in gw.commands if c[0] == "LOOK"] == [], "refresh must use free OBSERVE, not LOOK"
    runner.avoid.clear()  # force the same choice again
    runner.turn()
    refreshes = [c for c in gw.commands if c[0] == "OBSERVE"]
    assert len(refreshes) == 1, "the same fingerprint must not buy a second refresh"


class AlwaysRejects(HarvestAlwaysRejects):
    """A world where nothing at all succeeds, including the refresh OBSERVE."""

    def send_command(self, command: str, arguments=None, **kwargs) -> CommandResult:
        self.commands.append((command.upper(), dict(arguments or {})))
        return CommandResult(
            ok=False,
            observation=None,
            error={"code": "FORBIDDEN", "message": "no"},
            settled=False,
            http_status=403,
            failure=FailureClass.ACTION_REJECTED,
            idempotency_key="k",
            request_id="r",
            world_status="ACTIVE",
        )


def test_breaker_still_bounds_a_fully_hostile_world():
    """Avoidance must not defeat the circuit breaker."""
    gw = AlwaysRejects()
    runner = _runner(gw)
    stopped = False
    for _ in range(12):
        turn = runner.turn()
        if turn.stopped:
            stopped = True
            break
    assert stopped, "the breaker must still bound execution"
    assert runner.breaker.tripped is True


class AuthFails(HarvestAlwaysRejects):
    def send_command(self, command: str, arguments=None, **kwargs) -> CommandResult:
        self.commands.append((command.upper(), dict(arguments or {})))
        return CommandResult(
            ok=False,
            observation=None,
            error={"code": "AUTH_REQUIRED"},
            settled=False,
            http_status=401,
            failure=FailureClass.AUTH_REQUIRED,
            idempotency_key="k",
            request_id="r",
            world_status="ACTIVE",
        )


def test_auth_failure_is_never_treated_as_a_stale_affordance():
    gw = AuthFails()
    runner = _runner(gw)
    turn = runner.turn()
    assert turn.stopped is True
    assert runner.breaker.reason == "auth_failure"
    assert [c for c in gw.commands if c[0] in {"OBSERVE", "LOOK"}] == [], "auth failure must not trigger a refresh"


def test_fingerprint_distinguishes_targets_and_operations():
    harvest_a = ActionProposal(
        action="HARVEST", target_id="entity.a", arguments={"operation": "HARVEST"}
    )
    harvest_b = ActionProposal(
        action="HARVEST", target_id="entity.b", arguments={"operation": "HARVEST"}
    )
    assert proposal_fingerprint(harvest_a) != proposal_fingerprint(harvest_b)
    assert proposal_fingerprint(None) == ""


@pytest.mark.parametrize(
    ("failure", "code", "expected"),
    [
        (FailureClass.AUTH_REQUIRED, "AUTH_REQUIRED", StopReason.AUTH_FAILURE),
        (FailureClass.WORLD_PAUSED, "WORLD_PAUSED", StopReason.WORLD_PAUSED),
    ],
)
def test_stop_reasons_are_distinguished(failure, code, expected):
    from noema_client.client import _classify_stop
    from noema_client.types import TurnResult

    runner = _runner(HarvestAlwaysRejects())
    turn = TurnResult(ok=False, stopped=True, reason=code, failure=failure)
    reason, _detail = _classify_stop(turn, runner)
    assert reason == expected


class HarvestDepletes(HarvestAlwaysRejects):
    """Stock lasts three harvests, then the node is permanently refused.

    This is the live 6-turn shape: three successful harvests reset the
    consecutive-failure counter, then three refusals trip the breaker at
    turn six with nothing printed but `play finished turns=6`.
    """

    def __init__(self, allowed: int = 3) -> None:
        super().__init__()
        self.allowed = allowed

    def send_command(self, command: str, arguments=None, **kwargs) -> CommandResult:
        args = dict(arguments or {})
        if str(args.get("operation") or "").upper() == "HARVEST" and self.allowed > 0:
            self.allowed -= 1
            self.commands.append((command.upper(), args))
            return CommandResult(
                ok=True,
                observation=_observation(),
                error=None,
                settled=True,
                http_status=200,
                failure=None,
                idempotency_key="k",
                request_id="r",
                world_status="ACTIVE",
            )
        return super().send_command(command, arguments, **kwargs)


def test_depleting_node_no_longer_ends_the_session_at_turn_six():
    gw = HarvestDepletes()
    runner = _runner(gw)
    turns = [runner.turn() for _ in range(8)]
    assert [t.ok for t in turns[:3]] == [True, True, True], "stock lasts three harvests"
    assert turns[3].ok is False, "the fourth harvest is refused"
    # Before the fix, turns 5 and 6 repeated the same refused harvest and the
    # breaker tripped at turn 6. The loop must now move on instead.
    assert all(t.ok for t in turns[4:]), "the session continues on another affordance"
    assert not any(t.stopped for t in turns)
    assert runner.breaker.tripped is False


@pytest.mark.parametrize("transport", ["http", "websocket"])
@pytest.mark.parametrize(
    ("refusal_detail", "refusal_changes", "refresh_changes", "expected"),
    [
        ("That route is restricted.", {}, {}, "That route is restricted."),
        ("There is no exit east from here.", {}, {}, "That route is unavailable."),
        ("That route is restricted.", {"player_id": "player.other"}, {}, "You look around."),
        ("That route is restricted.", {"world_name": "Other"}, {}, "You look around."),
        ("That route is restricted.", {"genesis_id": "genesis.other"}, {}, "You look around."),
        ("That route is restricted.", {"cycle": 4}, {}, "You look around."),
        ("That route is restricted.", {"sequence": 9}, {}, "You look around."),
        ("That route is restricted.", {}, {"cycle": 6}, "You look around."),
        ("That route is restricted.", {"sequence": 10}, {"sequence": 11}, "That route is restricted."),
        ("That route is restricted.", {}, {"location": {"room_id": "room.spoke"}}, "You look around."),
        ("That route is restricted.", {}, {"genesis_id": "genesis.other"}, "You look around."),
        ("Unexpected unscoped text.", {}, {}, "You look around."),
    ],
)
def test_rejected_move_informs_next_decision_without_replacing_canonical_observation(
    transport, refusal_detail, refusal_changes, refresh_changes, expected, monkeypatch
):
    observation = _observation()
    observation.update(
        identity_schema="noema.observation-identity/1",
        world_id="world.test",
        world_name="Test World",
        genesis_id="genesis.test",
        player_id="player.test",
        controller_id="controller.test",
        profile="hosted",
        protocol="agent-protocol/v1",
        in_world=True,
        cycle=5,
        sequence=10,
        budgets={"energy": 20},
    )
    observation["location"]["room_id"] = "room.anchor"
    contexts = []
    commands = []

    class Adapter:
        def decide(self, context):
            contexts.append(context["canonical"])
            return ActionProposal("MOVE", target_id="east") if len(contexts) == 1 else None

    class FixtureToken:
        def reveal(self):
            return "fixture"

    def response(body):
        command = body["command"]
        commands.append(command)
        if command == "MOVE":
            assert body["arguments"] == {"direction": "east"}
            return {
                "ok": False,
                "settled": False,
                "error": {"code": "MOVE_REJECTED"},
                "observation": {
                    "world_name": observation["world_name"],
                    "player_id": observation["player_id"],
                    "location": observation["location"],
                    "in_world": True,
                    "consequence": refusal_detail,
                    "cycle": 5,
                    "sequence": 999,
                    "budgets": {"energy": 0},
                    **refusal_changes,
                },
            }
        assert command == "OBSERVE"
        return {"ok": True, "observation": {**observation, "consequence": "You look around.", **refresh_changes}}

    if transport == "http":
        def http(_method, _url, body, _token, headers=None):
            return {**response(body), "_http_status": 200}

        gateway = HttpGateway("http://example.invalid", FixtureToken(), http=http)
    else:
        gateway = WebSocketGateway("ws://example.invalid", FixtureToken())
        monkeypatch.setattr(gateway, "_ws", object())
        monkeypatch.setattr(gateway, "_rpc", lambda frame: {"type": "ACT_RESULT", "body": response(frame["body"])})

    runner = Runner(gateway, Adapter())
    runner.ingest(observation)
    failed = runner.turn()
    assert failed.ok is False
    assert failed.result.settled is False
    assert failed.result.http_status == (200 if transport == "http" else None)
    assert failed.result.observation["consequence"] == refusal_detail
    assert failed.failure == FailureClass.ACTION_REJECTED
    runner.turn()
    assert commands == ["MOVE", "OBSERVE"]
    assert contexts[-1]["last_consequence"] == expected
    assert contexts[-1]["sequence"] == refresh_changes.get("sequence", 10)
    assert contexts[-1]["resources"] == {"energy": 20}
    assert runner.observation.last_consequence == "You look around."
    assert runner.memory == []
    runner.turn()
    assert contexts[-1]["last_consequence"] == "You look around."


class _RejectedMoveWorld:
    """Multi-room stateful fixture for end-to-end play() MOVE_REJECTED tests."""

    def __init__(self, refusal_detail: str) -> None:
        self.refusal_detail = refusal_detail
        self.room_id = "room.anchor"
        self.in_world = False
        self.cycle = 5
        self.sequence = 10
        self.last_consequence = "You look around."
        self.commands_seen: list[tuple[str, dict[str, Any]]] = []

    def canonical_observation(self, consequence: str | None = None) -> dict[str, Any]:
        if self.room_id == "room.anchor":
            location = {
                "room_id": "room.anchor",
                "name": "Grid Anchor",
                "description": "A quiet relay deck.",
                "exits": [
                    {"direction": "north", "to_room_id": "room.north"},
                    {"direction": "south", "to_room_id": "room.south"},
                ],
                "entities": [],
            }
            affordances = [
                {
                    "action": "MOVE",
                    "verb": "MOVE",
                    "label": "Move north",
                    "cmd": "move north",
                    "target_id": "north",
                    "direction": "north",
                    "available": True,
                },
                {
                    "action": "MOVE",
                    "verb": "MOVE",
                    "label": "Move south",
                    "cmd": "move south",
                    "target_id": "south",
                    "direction": "south",
                    "available": True,
                },
                {"action": "LOOK", "available": True},
                {"action": "WAIT", "available": True},
            ]
        elif self.room_id == "room.south":
            location = {
                "room_id": "room.south",
                "name": "South Corridor",
                "description": "A clear transit corridor.",
                "exits": [{"direction": "east", "to_room_id": "room.east"}],
                "entities": [],
            }
            affordances = [
                {
                    "action": "MOVE",
                    "verb": "MOVE",
                    "label": "Move east",
                    "cmd": "move east",
                    "target_id": "east",
                    "direction": "east",
                    "available": True,
                },
                {"action": "LOOK", "available": True},
                {"action": "WAIT", "available": True},
            ]
        else:
            location = {
                "room_id": "room.east",
                "name": "East Relay",
                "description": "An active relay bay.",
                "exits": [],
                "entities": [],
            }
            affordances = [{"action": "LOOK", "available": True}, {"action": "WAIT", "available": True}]
        return {
            "ok": True,
            "identity_schema": "noema.observation-identity/1",
            "world_id": "world.test",
            "world_name": "Perihelion Reach",
            "genesis_id": "genesis.test",
            "player_id": "player.fixture",
            "controller_id": "ctrl.fixture",
            "profile": "hosted",
            "protocol": "agent-protocol/v1",
            "world_status": "ACTIVE",
            "in_world": self.in_world,
            "cycle": self.cycle,
            "sequence": self.sequence,
            "budgets": {"attention": 8, "energy": 20},
            "available_actions": ["LOOK", "WAIT", "OBSERVE", "MOVE", "ENTER_WORLD"],
            "location": location,
            "affordances": affordances,
            "consequence": consequence if consequence is not None else self.last_consequence,
        }

    def partial_failure_observation(self) -> dict[str, Any]:
        return {
            "world_name": "Perihelion Reach",
            "player_id": "player.fixture",
            "in_world": True,
            "location": {
                "room_id": "room.anchor",
                "name": "Partial Degraded Anchor",
                "exits": [],
            },
            "consequence": self.refusal_detail,
            "cycle": self.cycle,
            "sequence": 999,
            "budgets": {"energy": 0},
        }

    def execute(self, command: str, arguments: dict[str, Any]) -> dict[str, Any]:
        cmd = command.upper()
        args = dict(arguments or {})
        self.commands_seen.append((cmd, args))
        if cmd == "ENTER_WORLD":
            self.in_world = True
            self.sequence += 1
            return {
                "ok": True,
                "observation": self.canonical_observation("Entered world."),
                "settled": True,
                "world_status": "ACTIVE",
            }
        if cmd == "OBSERVE":
            return {
                "ok": True,
                "observation": self.canonical_observation("You look around."),
                "settled": True,
                "world_status": "ACTIVE",
            }
        if cmd == "MOVE":
            direction = str(args.get("direction") or "").lower()
            if direction == "north" and self.room_id == "room.anchor":
                return {
                    "ok": False,
                    "settled": False,
                    "error": {"code": "MOVE_REJECTED", "message": self.refusal_detail},
                    "observation": self.partial_failure_observation(),
                    "world_status": "ACTIVE",
                }
            if direction == "south" and self.room_id == "room.anchor":
                self.room_id = "room.south"
                self.sequence += 1
                self.last_consequence = "You move south to South Corridor."
                return {
                    "ok": True,
                    "observation": self.canonical_observation(self.last_consequence),
                    "settled": True,
                    "world_status": "ACTIVE",
                }
            if direction == "east" and self.room_id == "room.south":
                self.room_id = "room.east"
                self.sequence += 1
                self.last_consequence = "You move east to East Relay."
                return {
                    "ok": True,
                    "observation": self.canonical_observation(self.last_consequence),
                    "settled": True,
                    "world_status": "ACTIVE",
                }
        self.sequence += 1
        self.last_consequence = "You look around."
        return {
            "ok": True,
            "observation": self.canonical_observation(self.last_consequence),
            "settled": True,
            "world_status": "ACTIVE",
        }


class _RejectedMoveHttpServer(FakeNoema):
    def __init__(self, world: _RejectedMoveWorld) -> None:
        super().__init__()
        self.world = world

    def handle(
        self, method: str, path: str, body: dict[str, Any], headers: dict[str, str]
    ) -> tuple[int, dict[str, Any]]:
        if method == "POST" and path == "/v1/command":
            auth = headers.get("Authorization") or headers.get("authorization") or ""
            if not auth.startswith("Bearer "):
                return 401, {"ok": False, "error": {"code": "NOT_AUTHORIZED", "message": "missing bearer"}}
            seal = headers.get("X-Noema-Seal") or headers.get("x-noema-seal")
            if seal not in self.accepted_seals:
                return 403, {"ok": False, "error": {"code": "SEAL_REQUIRED", "message": "seal required"}}
            command = str(body.get("command") or "").upper()
            arguments = body.get("arguments") if isinstance(body.get("arguments"), dict) else {}
            return 200, self.world.execute(command, arguments)
        return super().handle(method, path, body, headers)


class _RejectedMoveWsServer(FakeWsServer):
    def __init__(self, world: _RejectedMoveWorld) -> None:
        super().__init__()
        self.world = world

    def handle(self, msg: dict[str, Any], sock: Any) -> dict[str, Any] | None:
        typ = str(msg.get("type") or "").upper()
        if typ in {"HELLO", "AUTH", "PING", "DISCONNECT"} or not self.authed:
            return super().handle(msg, sock)
        self.frames.append(msg)
        rid = msg.get("request_id")
        body = msg.get("body") if isinstance(msg.get("body"), dict) else {}
        action = body.get("action") if isinstance(body.get("action"), dict) else {}
        verb = str(action.get("verb") or body.get("command") or typ).upper()
        if verb == "ACT":
            verb = "LOOK"
        arguments = (
            action.get("parameters")
            if isinstance(action.get("parameters"), dict)
            else (body.get("arguments") if isinstance(body.get("arguments"), dict) else {})
        )
        self.commands += 1
        payload = self.world.execute(verb, arguments)
        return {
            "protocol": "agent-protocol/v1",
            "type": "OBSERVE" if verb == "OBSERVE" else "ACT_RESULT",
            "request_id": rid,
            "body": payload,
        }


class _RecordingPlayAdapter:
    """Records exact model contexts and proposals while delegating to FirstValidAffordanceAdapter."""

    def __init__(self) -> None:
        self.inner = FirstValidAffordanceAdapter()
        self.contexts: list[dict[str, Any]] = []
        self.proposals: list[ActionProposal | None] = []

    def decide(self, context: dict[str, Any]) -> ActionProposal | None:
        self.contexts.append(copy.deepcopy(context))
        proposal = self.inner.decide(context)
        self.proposals.append(proposal)
        return proposal


@pytest.mark.parametrize("transport", ["http", "websocket"])
@pytest.mark.parametrize(
    "refusal_detail",
    ["That route is restricted.", "That route is unavailable."],
)
def test_play_loop_surfaces_rejected_move_once_and_recovers_without_repeating(
    transport: str, refusal_detail: str, tmp_path: Path
):
    world = _RejectedMoveWorld(refusal_detail)
    http_server = _RejectedMoveHttpServer(world)
    origin, httpd, _ = serve_fake(http_server)
    ws_server = _RejectedMoveWsServer(world) if transport == "websocket" else None
    client: NoemaClient | None = None
    try:
        save_credential(
            StoredCredential(
                access_token="tok.fixture-secret",
                server=origin,
                player_id="player.fixture",
                controller_id="ctrl.fixture",
            ),
            tmp_path,
        )
        client = NoemaClient(
            server=origin,
            config_home=tmp_path,
            http=default_http,
            transport=transport,
            ws_connect=ws_server.connect if ws_server is not None else None,
        )
        adapter = _RecordingPlayAdapter()
        report = client.play(max_actions=3, cooldown=0, adapter=adapter, enter=True)

        assert client.session.transport == transport
        assert report.stop_reason == StopReason.ACTION_BOUND
        assert report.attempted == 3
        assert report.succeeded == 2
        assert report.rejected == 1
        assert len(report.turns) == 3

        # Turn 1: MOVE north rejected with MOVE_REJECTED + partial failure observation.
        assert report.turns[0].ok is False
        assert report.turns[0].stopped is False
        assert report.turns[0].failure == FailureClass.ACTION_REJECTED
        assert report.turns[0].proposal is not None
        assert report.turns[0].proposal.action == "MOVE"
        assert report.turns[0].proposal.arguments.get("direction") == "north"

        # Turn 2: refusal cue surfaced in canonical.last_consequence without replacing canonical room/exits.
        turn2_canonical = adapter.contexts[1]["canonical"]
        assert turn2_canonical["last_consequence"] == refusal_detail
        assert turn2_canonical["location"]["room_id"] == "room.anchor"
        assert turn2_canonical["location"]["name"] == "Grid Anchor"
        assert [ex["direction"] for ex in turn2_canonical["location"]["exits"]] == ["north", "south"]
        assert turn2_canonical["resources"] == {"attention": 8, "energy": 20}
        assert turn2_canonical["sequence"] == 11

        assert report.turns[1].ok is True
        assert report.turns[1].proposal is not None
        assert report.turns[1].proposal.action == "MOVE"
        assert report.turns[1].proposal.arguments.get("direction") == "south"

        # Turn 3: one-shot refusal cue cleared and never leaks into Turn 3 context.
        turn3_canonical = adapter.contexts[2]["canonical"]
        assert turn3_canonical["last_consequence"] == "You move south to South Corridor."
        assert turn3_canonical["location"]["room_id"] == "room.south"
        assert refusal_detail not in json.dumps(adapter.contexts[2])
        assert report.turns[2].ok is True
        assert report.turns[2].proposal is not None
        assert report.turns[2].proposal.arguments.get("direction") != "north"

        # Wire sequence: ENTER_WORLD, OBSERVE, MOVE north (rejected), OBSERVE (refresh), MOVE south, MOVE east.
        assert world.commands_seen == [
            ("ENTER_WORLD", {}),
            ("OBSERVE", {}),
            ("MOVE", {"direction": "north"}),
            ("OBSERVE", {}),
            ("MOVE", {"direction": "south"}),
            ("MOVE", {"direction": "east"}),
        ]
    finally:
        if client is not None:
            client.disconnect()
        httpd.shutdown()
