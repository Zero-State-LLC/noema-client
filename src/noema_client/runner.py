"""Bounded autonomous loop. No infinite default.

Adapted from Zero-State-LLC/Noema src/noema/harness/loop.py.
"""

from __future__ import annotations

from typing import Any, Protocol

from noema_client.actions import validate_proposal
from noema_client.affordances import proposal_from_affordance
from noema_client.aliases import expand_proposal
from noema_client.errors import FailureClass, NoemaActionRejected
from noema_client.observations import prepare_context, to_observation
from noema_client.policy import ClientPolicy
from noema_client.transport import CommandTransport
from noema_client.types import ActionProposal, CommandResult, Observation, TurnResult
from noema_client.wait_outbox import OutboxBlocked, WaitCurrent, locked_outbox

# Rejections that will repeat for the same proposal against the same
# observation. Re-selecting one of these is what let a single bad harvest
# affordance walk a healthy session into the circuit breaker.
DETERMINISTIC_CODES = frozenset(
    {
        "INVALID_PROPOSAL",
        "AMBIGUOUS_TARGET",
        "POLICY_DENIED",
        "FORBIDDEN",
        "NOT_FOUND",
        "INVALID_REQUEST",
        "BUDGET_EXCEEDED",
        "NOT_OBSERVABLE",
        "FORM_FORBIDDEN",
        "CONFLICT",
    }
)

# Failures that are never a stale-affordance race and must not be retried.
NON_TRANSIENT_FAILURES = frozenset(
    {
        FailureClass.AUTH_REQUIRED,
        FailureClass.WORLD_PAUSED,
        FailureClass.WORLD_INCIDENT,
        FailureClass.PLAYER_UNAVAILABLE,
        FailureClass.WORLD_FORBIDDEN,
        FailureClass.SEAL,
    }
)

# Failures caused by transport/store/pacing/key issues, not by an invalid affordance.
_NO_AVOID_FAILURES = frozenset(
    {
        FailureClass.RETRYABLE_TRANSPORT,
        FailureClass.RATE_LIMITED,
        FailureClass.STORE_UNAVAILABLE,
        FailureClass.SETTLEMENT_RESYNC,
        FailureClass.COMMAND_RECEIPT_MISSING,
        FailureClass.IDEMPOTENCY_CONFLICT,
    }
)


def affordance_signature(row: dict[str, Any] | None) -> str:
    """What the server currently advertises about an affordance.

    A fingerprint stays avoided only while its signature is unchanged. When the
    Worker flips `available`/`reason` — stock regenerating past the executable
    minimum, budget recovering — the action becomes eligible again.
    """
    row = row or {}
    return "|".join(
        str(row.get(key))
        for key in ("available", "reason", "stock_amount", "amount", "requires")
    )


def proposal_fingerprint(proposal: ActionProposal | None) -> str:
    """Stable identity of an attempted action, used to avoid repeating it."""
    if proposal is None:
        return ""
    args = proposal.arguments if isinstance(proposal.arguments, dict) else {}
    operation = str(args.get("operation") or "").upper()
    target = (
        proposal.target_id
        or args.get("entity_id")
        or args.get("direction")
        or args.get("office_id")
        or ""
    )
    return f"{str(proposal.action or '').upper()}|{operation}|{target}"


def _move_refusal_feedback(result: CommandResult, before: Observation, after: Observation) -> str | None:
    """Recover a refusal cue without adopting the partial failure observation."""
    if result.failure != FailureClass.ACTION_REJECTED or (result.error or {}).get("code") != "MOVE_REJECTED":
        return None
    rejected = result.observation or {}
    location = rejected.get("location")
    if rejected.get("in_world") is not True or not isinstance(location, dict):
        return None
    room = (before.location or {}).get("room_id")
    if not room or room != location.get("room_id") or room != (after.location or {}).get("room_id"):
        return None
    if after.in_world is False:
        return None

    # The Gateway's partial failure observation has a Player and world name.
    # Match those to this session and check any additional identity it supplies.
    scope = (
        ("player_id", before.self_id, after.self_id),
        ("world_name", before.world, after.world),
    )
    for key, expected, current in scope:
        if not expected or rejected.get(key) != expected or current != expected:
            return None
    for key in ("identity_schema", "world_id", "genesis_id", "controller_id", "profile", "protocol"):
        if (key in rejected and rejected[key] != before.raw.get(key)) or before.raw.get(key) != after.raw.get(key):
            return None
    failed_cycle = rejected.get("cycle")
    failed_sequence = rejected.get("sequence")
    if (
        type(failed_cycle) is not int or type(failed_sequence) is not int
        or (before.cycle is not None and before.cycle > failed_cycle)
        or (before.sequence is not None and before.sequence > failed_sequence)
        # Other Players can advance the sequence while the room and cycle stay the same.
        or (after.cycle is not None and after.cycle > failed_cycle)
    ):
        return None

    detail = rejected.get("consequence")
    if detail == "That route is restricted.":
        return detail
    if isinstance(detail, str) and (detail == "That route is unavailable." or detail.startswith("There is no exit ")):
        return "That route is unavailable."
    return None


class Adapter(Protocol):
    def decide(self, context: dict[str, Any]) -> ActionProposal | None: ...


class CircuitBreaker:
    def __init__(self, max_consecutive_failures: int) -> None:
        self.max_consecutive_failures = max_consecutive_failures
        self.consecutive = 0
        self.tripped = False
        self.reason: str | None = None

    def record_success(self) -> None:
        self.consecutive = 0

    def record_failure(self, reason: str) -> None:
        self.consecutive += 1
        if self.consecutive >= self.max_consecutive_failures:
            self.tripped = True
            self.reason = reason

    def trip(self, reason: str) -> None:
        self.tripped = True
        self.reason = reason

    def reset(self) -> None:
        self.consecutive = 0
        self.tripped = False
        self.reason = None


class Runner:
    def __init__(
        self,
        gateway: CommandTransport,
        adapter: Adapter,
        policy: ClientPolicy | None = None,
        aliases: dict[str, str] | None = None,
        *,
        auto_enter: bool = True,
    ) -> None:
        self.gateway = gateway  # CommandTransport: HTTP or WebSocket
        self.adapter = adapter
        self.policy = policy or ClientPolicy()
        self.aliases = dict(aliases or {})
        self.auto_enter = auto_enter
        self.breaker = CircuitBreaker(self.policy.max_consecutive_failures)
        self.observation: Observation | None = None
        self.memory: list[dict[str, Any]] = []
        self.world_status: str | None = None
        # fingerprint -> affordance signature at the moment it failed. The
        # action is skipped only while the server still advertises it the same
        # way, so a genuinely recovered affordance becomes eligible again.
        self.avoid: dict[str, str] = {}
        self._refreshed: set[str] = set()
        self.last_stop_detail: str | None = None
        self._pending_move_refusal: str | None = None
        self.wait_dispatched = False

    def ingest(self, payload: dict[str, Any] | None, *, consequence: Any = None, world_status: str | None = None) -> Observation:
        self._pending_move_refusal = None
        if world_status:
            self.world_status = world_status
        elif payload and isinstance(payload.get("world_status"), str):
            self.world_status = str(payload.get("world_status"))
        self.observation = to_observation(payload, last_consequence=consequence, world_status=self.world_status)
        return self.observation

    def _resume_if_active(self) -> bool:
        look = self.gateway.send_command("LOOK", {})
        status = (look.world_status or "").upper()
        if look.ok and status == "ACTIVE":
            self.breaker.reset()
            self.ingest(
                look.observation,
                consequence=(look.observation or {}).get("consequence"),
                world_status=look.world_status,
            )
            return True
        if look.world_status:
            self.world_status = look.world_status
            if self.observation:
                self.observation.world_status = look.world_status
        return False

    def _mark_avoided(self, proposal: ActionProposal | None) -> None:
        """Remember this action as failed, together with what was advertised."""
        fingerprint = proposal_fingerprint(proposal)
        if not fingerprint:
            return
        signature = ""
        for aff in (self.observation.affordances if self.observation else []) or []:
            raw = aff.raw or {}
            if proposal_fingerprint(proposal_from_affordance(raw)) == fingerprint:
                signature = affordance_signature(raw)
                break
        self.avoid[fingerprint] = signature

    def _refresh_observation(self) -> None:
        """Re-OBSERVE once (attention-free) so a stale affordance is not retried against old state."""
        try:
            obs = self.gateway.send_command("OBSERVE", {})
        except Exception:  # noqa: BLE001 - a failed refresh must not mask the rejection
            return
        if obs.ok and obs.observation:
            self.ingest(
                obs.observation,
                consequence=(obs.observation or {}).get("consequence"),
                world_status=obs.world_status,
            )

    def recover_wait(self) -> TurnResult | None:
        """Run only pending HTTP recovery before opening a new play session."""
        if self.policy.wait_outbox is None:
            return None
        return self._outbox_turn(recovery_only=True)

    def _outbox_turn(self, *, recovery_only: bool) -> TurnResult | None:
        box = None
        self.wait_dispatched = False
        if self.breaker.tripped and self.breaker.reason == "WAIT_OUTBOX_BLOCKED":
            return TurnResult(ok=False, stopped=True, reason=self.breaker.reason, failure=FailureClass.PROTOCOL)
        try:
            with locked_outbox(self.policy, self.gateway) as box:
                if not box.pending:
                    return None if recovery_only else self._turn(box)
                if not self.policy.permits("WAIT_IF_CURRENT"):
                    raise OutboxBlocked
                result = box.dispatch(self.observation)
                previous = self.observation
                seen = to_observation(result.observation)
                if previous is None or previous.cycle is None or seen.cycle > previous.cycle or (
                    seen.cycle == previous.cycle and previous.sequence is not None
                    and seen.sequence is not None and seen.sequence > previous.sequence
                ):
                    self.ingest(result.observation, world_status=result.world_status)
                return TurnResult(ok=True, stopped=True, reason="WAIT_OUTBOX_RECOVERED", result=result)
        except WaitCurrent:
            return TurnResult(ok=False, stopped=True, reason="WAIT_OUTBOX_CURRENT")
        except OutboxBlocked:
            self.breaker.trip("WAIT_OUTBOX_BLOCKED")
            return TurnResult(ok=False, stopped=True, reason=self.breaker.reason, failure=FailureClass.PROTOCOL)
        finally:
            self.wait_dispatched = box is not None and box.dispatched

    def turn(self) -> TurnResult:
        if self.policy.wait_outbox is not None:
            return self._outbox_turn(recovery_only=False)
        return self._turn()

    def _turn(self, box=None) -> TurnResult:
        if self.breaker.tripped:
            if self.breaker.reason != "WORLD_INCIDENT" or not self._resume_if_active():
                return TurnResult(ok=False, stopped=True, reason=self.breaker.reason)
        obs = self.observation or to_observation({}, world_status=self.world_status)
        context = prepare_context(obs, self.memory, self.policy, avoid=dict(self.avoid))
        if self._pending_move_refusal is not None:
            context["canonical"]["last_consequence"] = self._pending_move_refusal
            self._pending_move_refusal = None
        assert "access_token" not in json_blob(context)
        proposal = self.adapter.decide(context)
        if proposal is None:
            return TurnResult(ok=False, stopped=True, reason="no_proposal")
        try:
            proposal = expand_proposal(proposal, self.aliases)
            validated = validate_proposal(proposal, obs, self.policy)
        except NoemaActionRejected as exc:
            self.breaker.record_failure(exc.code)
            self._mark_avoided(proposal)
            self.last_stop_detail = exc.code
            return TurnResult(ok=False, stopped=self.breaker.tripped, reason=exc.code, failure=exc.failure, proposal=proposal)
        if validated.mutating and (obs.world_status or self.world_status or "").upper() == "PAUSED":
            self.breaker.trip("WORLD_PAUSED")
            return TurnResult(ok=False, stopped=True, failure=FailureClass.WORLD_PAUSED, proposal=proposal)
        if validated.mutating and (obs.world_status or self.world_status or "").upper() == "INCIDENT":
            if not self._resume_if_active():
                self.breaker.trip("WORLD_INCIDENT")
                return TurnResult(ok=False, stopped=True, failure=FailureClass.WORLD_INCIDENT, proposal=proposal)
        if box is not None and validated.command == "WAIT_IF_CURRENT":
            result = box.vote(obs, validated.arguments)
        else:
            result = self.gateway.send_command(validated.command, validated.arguments)
        err_code = str((result.error or {}).get("code") or "").upper()
        if (
            not result.ok
            and self.auto_enter
            and validated.command not in {"ENTER_WORLD", "WAIT_IF_CURRENT"}
            and err_code == "NOT_IN_WORLD"
        ):
            entered = self.gateway.send_command("ENTER_WORLD", {})
            if entered.ok:
                if entered.observation:
                    self.ingest(
                        entered.observation,
                        consequence=(entered.observation or {}).get("consequence"),
                        world_status=entered.world_status,
                    )
                else:
                    self._refresh_observation()
                result = self.gateway.send_command(validated.command, validated.arguments)
            else:
                result = entered
        if result.failure == FailureClass.AUTH_REQUIRED and self.policy.stop_on_auth_failure:
            self.breaker.trip("auth_failure")
        elif result.failure in {FailureClass.PLAYER_UNAVAILABLE, FailureClass.WORLD_FORBIDDEN}:
            code = str((result.error or {}).get("code") or result.failure.value)
            self.last_stop_detail = code
            self.breaker.trip(code)
        elif result.failure == FailureClass.WORLD_INCIDENT:
            if not self._resume_if_active():
                self.breaker.trip("WORLD_INCIDENT")
        elif not result.ok:
            code = (result.error or {}).get("code") or "rejected"
            before_refresh = self.observation
            self.breaker.record_failure(code)
            self.last_stop_detail = code
            fingerprint = proposal_fingerprint(proposal)
            if (
                (code in DETERMINISTIC_CODES or result.failure not in NON_TRANSIENT_FAILURES)
                and result.failure not in _NO_AVOID_FAILURES
            ):
                self._mark_avoided(proposal)
            # One refresh per fingerprint: the affordance may simply be stale
            # (stock depleted after the observation). Never a retry loop.
            if (
                fingerprint not in self._refreshed
                and result.failure not in NON_TRANSIENT_FAILURES
            ):
                self._refreshed.add(fingerprint)
                self._refresh_observation()
            if validated.command == "MOVE" and before_refresh is not None and self.observation is not None:
                self._pending_move_refusal = _move_refusal_feedback(result, before_refresh, self.observation)
        else:
            self.breaker.record_success()
            self._refreshed.clear()
            self.last_stop_detail = None
            self.ingest(result.observation, consequence=(result.observation or {}).get("consequence"), world_status=result.world_status)
            if self.observation and self.observation.last_consequence:
                self.memory.append({"fact": str(self.observation.last_consequence), "source_sequence": self.observation.sequence})
                self.memory = self.memory[-8:]
        return TurnResult(
            ok=result.ok,
            stopped=self.breaker.tripped,
            reason=self.breaker.reason,
            failure=None if result.ok else result.failure,
            proposal=proposal,
            result=result,
        )


def json_blob(value: Any) -> str:
    import json

    return json.dumps(value, default=str)
