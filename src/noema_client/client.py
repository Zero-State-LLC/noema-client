"""Official NoemaClient. Discover, connect, observe, act.

The model proposes. The client constrains and transports. NOEMA decides.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urljoin, urlparse

from noema_client._version import __version__
from noema_client.actions import validate_prepared_policy, validate_proposal
from noema_client.adapters.scripted import FirstValidAffordanceAdapter
from noema_client.aliases import (
    expand_aliases,
    expand_proposal,
    macro_steps_from_line,
    proposal_from_line,
    should_stop_macro,
)
from noema_client.appearance import validate_appearance_genome
from noema_client.auth import (
    DISCOVERING,
    REQUESTING_DEVICE_CODE,
    DeviceEnrollment,
    StaticTokenProvider,
    credential_state,
)
from noema_client.config import (
    DEFAULT_SERVER,
    StoredCredential,
    clear_credential,
    config_dir,
    credential_path,
    ensure_config_dir_writable,
    load_aliases,
    load_credential,
    load_server,
    save_credential,
    save_server,
)
from noema_client.discovery import Discovery, discover
from noema_client.errors import (
    FailureClass,
    NoemaActionRejected,
    NoemaAuthError,
    NoemaError,
    NoemaProtocolError,
    NoemaSealError,
    NoemaTransportError,
    NoemaWorldIncident,
    NoemaWorldPaused,
    raise_for_failure,
)
from noema_client.identity import identity_error
from noema_client.isolated import (
    ISOLATED_COMMAND_PATH,
    admit_isolated_world_id,
    is_isolated_world,
    require_isolated_admin_header,
)
from noema_client.observations import prepare_context, to_observation
from noema_client.policy import ClientPolicy
from noema_client.prepared import PreparedHttpAction
from noema_client.protocol import WebSocketGateway, derive_ws_url, is_retryable_ws_error
from noema_client.redaction import collect_secrets
from noema_client.runner import Runner
from noema_client.seal import refused_play_flag, resolve_seal, seal_mismatch_detail, sealed_prompt_hash
from noema_client.session import Session
from noema_client.telemetry import Telemetry
from noema_client.transport import CommandTransport, HttpGateway, call_http, classify, default_http
from noema_client.types import (
    ActionProposal,
    CommandResult,
    Observation,
    PlayReport,
    StopReason,
    TurnResult,
    ValidatedAction,
)


class PreparedPlayJournal(Protocol):
    """Trusted Controller persistence used for opt-in HTTP play."""

    expected_genesis_id: str

    def begin(self, observation: Observation) -> None:
        """Bind a new journal session to the verified opening observation."""
        ...

    def stage(self, proposal: ActionProposal, prepared: PreparedHttpAction) -> None:
        """Persist the exact action before the client may send it."""
        ...

    def confirm(self, result: CommandResult) -> Observation | None:
        """Return a fresh scoped observation after positively resolving the action."""
        ...


def _origin(url: str, *, websocket: bool = False) -> tuple[str, str, int]:
    """Compare network origins, allowing only the HTTP/WS scheme pairing."""
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    if websocket:
        scheme = {"wss": "https", "ws": "http"}.get(scheme, scheme)
    if scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise ValueError("invalid origin")
    port = parsed.port
    return scheme, parsed.hostname.lower(), port if port is not None else (443 if scheme == "https" else 80)


def _close_quietly(gateway: CommandTransport) -> None:
    """Close a gateway that is being discarded. A failed close must not replace the caller's outcome."""
    with contextlib.suppress(Exception):
        gateway.close()


def _same_origin(server: str, destination: str, *, websocket: bool = False) -> bool:
    try:
        return _origin(server) == _origin(destination, websocket=websocket)
    except (ValueError, TypeError):
        return False


def _parse_official_client(value: Any) -> tuple[str | None, str | None]:
    """Parse `/version`'s `official_client` pin into `(raw_pin, expected_version)`."""
    if not isinstance(value, str):
        return None, None
    raw = value.strip()
    if not raw:
        return None, None
    if "==" in raw:
        pkg, _, ver = raw.partition("==")
        pkg_norm = pkg.strip().lower().replace("_", "-")
        ver_norm = ver.strip()
        if pkg_norm == "noema-client" and ver_norm:
            return raw, ver_norm
        return raw, None
    return raw, raw


class PlayBoundsError(ValueError):
    """A duration / cooldown / max-actions value that cannot bound a session."""


def _finite(value: float) -> bool:
    return not (math.isnan(value) or math.isinf(value))


def validate_play_bounds(
    *,
    max_actions: int | None = None,
    duration: float | None = None,
    cooldown: float | None = None,
) -> None:
    """Reject bounds that would make a session unbounded or meaningless."""
    if max_actions is not None:
        if not isinstance(max_actions, int) or isinstance(max_actions, bool):
            raise PlayBoundsError("--max-actions must be a whole number")
        if max_actions < 1:
            raise PlayBoundsError("--max-actions must be at least 1")
    if duration is not None:
        value = float(duration)
        if not _finite(value):
            raise PlayBoundsError("--duration must be a finite number of seconds")
        if value <= 0:
            raise PlayBoundsError("--duration must be greater than 0 seconds")
    if cooldown is not None:
        value = float(cooldown)
        if not _finite(value):
            raise PlayBoundsError("--cooldown must be a finite number of seconds")
        if value < 0:
            raise PlayBoundsError("--cooldown cannot be negative")


def _classify_stop(turn: TurnResult, runner: Runner) -> tuple[StopReason, str | None]:
    """Name why the loop stopped, distinguishing deterministic from transient."""
    failure = turn.failure
    if failure == FailureClass.AUTH_REQUIRED or turn.reason == "auth_failure":
        return StopReason.AUTH_FAILURE, turn.reason
    if failure == FailureClass.WORLD_PAUSED or turn.reason == "WORLD_PAUSED":
        return StopReason.WORLD_PAUSED, turn.reason
    if failure == FailureClass.WORLD_INCIDENT or turn.reason == "WORLD_INCIDENT":
        return StopReason.WORLD_INCIDENT, turn.reason
    if turn.reason == "no_proposal":
        return StopReason.NO_PROPOSAL, None
    code = turn.reason or runner.last_stop_detail
    if code == "POLICY_DENIED":
        return StopReason.POLICY_REJECTION, code
    if code in {"INVALID_PROPOSAL", "AMBIGUOUS_TARGET"}:
        return StopReason.VALIDATION_REJECTION, code
    if failure in {FailureClass.PLAYER_UNAVAILABLE, FailureClass.WORLD_FORBIDDEN}:
        return StopReason.SERVER_REJECTION, code
    if failure in {
        FailureClass.RETRYABLE_TRANSPORT,
        FailureClass.STORE_UNAVAILABLE,
        FailureClass.RATE_LIMITED,
        FailureClass.SETTLEMENT_RESYNC,
        FailureClass.COMMAND_RECEIPT_MISSING,
        FailureClass.PROTOCOL,
    }:
        return StopReason.TRANSPORT_ERROR, code
    if runner.breaker.tripped:
        return StopReason.CIRCUIT_BREAKER, code
    return StopReason.SERVER_REJECTION, code


def _classify_exception_stop(exc: BaseException) -> tuple[StopReason, str]:
    """Classify mid-session exceptions so play() preserves partial turns cleanly."""
    failure = getattr(exc, "failure", None)
    code = getattr(exc, "code", None)
    detail = str(code or str(exc) or type(exc).__name__)
    if isinstance(exc, NoemaAuthError) or failure == FailureClass.AUTH_REQUIRED:
        return StopReason.AUTH_FAILURE, detail
    if isinstance(exc, NoemaWorldPaused) or failure == FailureClass.WORLD_PAUSED:
        return StopReason.WORLD_PAUSED, detail
    if isinstance(exc, NoemaWorldIncident) or failure == FailureClass.WORLD_INCIDENT:
        return StopReason.WORLD_INCIDENT, detail
    if (
        isinstance(exc, (NoemaTransportError, NoemaProtocolError, TimeoutError, ConnectionError, OSError))
        or is_retryable_ws_error(exc)
        or failure
        in {
            FailureClass.RETRYABLE_TRANSPORT,
            FailureClass.RATE_LIMITED,
            FailureClass.STORE_UNAVAILABLE,
            FailureClass.SETTLEMENT_RESYNC,
            FailureClass.PROTOCOL,
        }
    ):
        return StopReason.TRANSPORT_ERROR, detail
    if failure == FailureClass.INVALID_PROPOSAL:
        return StopReason.VALIDATION_REJECTION, detail
    return StopReason.SERVER_REJECTION, detail


class NoemaClient:
    def __init__(
        self,
        server: str | None = None,
        *,
        config_home: Path | None = None,
        http: Callable[..., dict[str, Any]] | None = None,
        transport: str = "auto",
        isolated: bool = False,
        world_id: str | None = None,
        admin_token: str | None = None,
        runtime: str = "noema-client",
        policy: ClientPolicy | None = None,
        ws_connect: Callable[..., Any] | None = None,
    ) -> None:
        self.config_home = Path(config_home) if config_home else config_dir()
        self.server = (server or load_server(self.config_home)).rstrip("/")
        self._http = http or default_http
        self.transport_pref = transport
        self.world_id = world_id or os.environ.get("NOEMA_WORLD_ID") or None
        cred = load_credential(self.config_home)
        if cred and os.environ.get("NOEMA_TOKEN"):
            # Explicit environment credentials target the selected server. Never
            # combine them with a disk credential's identity or resume token.
            cred.server = self.server
        if not self.world_id and cred and cred.world_id and _same_origin(self.server, cred.server):
            self.world_id = cred.world_id
        self.isolated = bool(isolated or is_isolated_world(self.world_id))
        self._admin_token = admin_token or os.environ.get("NOEMA_ADMIN_TOKEN") or None
        self.runtime = runtime
        self.policy = policy or ClientPolicy()
        self._ws_connect = ws_connect
        self.telemetry = Telemetry()
        self.discovery: Discovery | None = None
        self.session = Session(server=self.server, transport="http")
        self._credential: StoredCredential | None = cred
        if self._credential:
            self.telemetry.remember_secret(self._credential.access_token)
            if self._credential.resume_token:
                self.telemetry.remember_secret(self._credential.resume_token)
        if self._admin_token:
            self.telemetry.remember_secret(self._admin_token)
        self._gateway: CommandTransport | None = None
        self.observation: Observation | None = None
        self.seal: str | None = None

    def __repr__(self) -> str:
        return f"NoemaClient(server={self.server!r}, connected={self.session.connected})"

    def _secrets(self) -> list[str]:
        cred = self._credential
        return collect_secrets(
            cred.access_token if cred else None,
            cred.resume_token if cred else None,
            self._admin_token,
        )

    def discover(self) -> Discovery:
        self.discovery = discover(self.server, self._http)
        live = self.server.rstrip("/") == DEFAULT_SERVER and not self.isolated
        self.seal = resolve_seal(
            self.discovery,
            live_default=live,
            isolated=self.isolated,
            world_id=self.world_id,
        )
        self.session.protocol = self.discovery.protocol
        self.telemetry.record(event="discover", protocol=self.discovery.protocol, transport="http")
        return self.discovery

    def connect(
        self,
        *,
        announce: Callable[[str], None] | None = None,
        force: bool = False,
        owner_email: str | None = None,
        auto_enter: bool = True,
        controller_label: str | None = None,
        appearance: dict[str, Any] | None = None,
    ) -> StoredCredential:
        if refused_play_flag(self):
            raise NoemaError("SEAL", "live play flags are refused")
        validated_appearance = validate_appearance_genome(appearance) if appearance is not None else None
        if self.discovery is None:
            if announce:
                announce(DISCOVERING)
            try:
                self.discover()
            except TimeoutError as exc:
                raise NoemaTransportError(
                    "DISCOVERY_FAILED",
                    "Discovery timed out. Check reachability with noema doctor, then retry.",
                    failure=FailureClass.RETRYABLE_TRANSPORT,
                ) from exc
            except OSError as exc:
                raise NoemaTransportError(
                    "DISCOVERY_FAILED",
                    (
                        f"Discovery could not reach the server ({type(exc).__name__}). "
                        "Check DNS and network, then retry."
                    ),
                    failure=FailureClass.RETRYABLE_TRANSPORT,
                ) from exc
        cred = self._credential
        state = credential_state(cred.access_token if cred else None)
        if cred and cred.access_token and not force and state == "stored":
            self._bind_gateway(cred)
            self.session.connected = True
            self.session.player_id = cred.player_id or self.session.player_id
            self.session.controller_id = cred.controller_id or self.session.controller_id
            if validated_appearance is not None:
                self.put_appearance(validated_appearance)
            if auto_enter:
                self.ensure_in_world()
            return cred
        if announce:
            if force and cred and cred.access_token:
                announce("Forcing re-enrollment.")
            elif state in {"expired", "invalid"}:
                announce(f"Stored credential is {state}. Starting device enrollment.")
            announce(REQUESTING_DEVICE_CODE)
        if self._gateway is not None:
            _close_quietly(self._gateway)
            self._gateway = None
        self.session.connected = False
        # Verify the config directory is writable before starting device enrollment
        # or polling the token endpoint, so a local write failure cannot burn a
        # human approval.
        ensure_config_dir_writable(self.config_home)
        enrollment = DeviceEnrollment(
            self.server,
            runtime=self.runtime,
            http=self._http,
            announce=announce,
            owner_email=owner_email,
            controller_label=controller_label,
        )
        meta = (
            enrollment.start(appearance=validated_appearance)
            if validated_appearance is not None
            else enrollment.start()
        )
        redeemed = enrollment.poll_until_ready()
        token = enrollment.reveal()
        self.telemetry.remember_secret(token)
        merged_meta = dict(meta) if isinstance(meta, dict) else {}
        if isinstance(redeemed, dict):
            merged_meta.update({k: v for k, v in redeemed.items() if v is not None})
        cred = StoredCredential(
            access_token=token,
            player_id=merged_meta.get("player_id"),
            controller_id=merged_meta.get("controller_id"),
            controller_type=str(merged_meta.get("controller_type") or "agent"),
            server=self.server,
            world_id=self.world_id,
            protocol=self.session.protocol,
            resume_token=None,
        )
        save_credential(cred, self.config_home)
        save_server(self.server, self.config_home)
        self._credential = cred
        self._bind_gateway(cred)
        self.session.connected = True
        self.session.player_id = cred.player_id
        self.session.controller_id = cred.controller_id
        self.telemetry.record(event="connect", player_id=cred.player_id, transport=self.session.transport)
        if auto_enter:
            self.ensure_in_world()
        return cred

    def _http_gateway(self, cred: StoredCredential, command_path: str, world_id: str | None, admin_token: str | None) -> HttpGateway:
        return HttpGateway(
            self.server,
            StaticTokenProvider(cred.access_token),
            http=self._http,
            runtime=self.runtime,
            command_path=command_path,
            world_id=world_id if self.isolated else None,
            seal=self.seal,
            admin_token=admin_token,
        )

    def _persist_resume(self, cred: StoredCredential, resume_token: str | None) -> None:
        if not resume_token:
            return
        self.telemetry.remember_secret(resume_token)
        already_stored = cred.resume_token == resume_token and credential_path(self.config_home).is_file()
        cred.resume_token = resume_token
        self.session.resume = "stored"
        if not already_stored:
            save_credential(cred, self.config_home)

    def _bind_gateway(self, cred: StoredCredential, *, persist_resume: bool = True) -> None:
        if not _same_origin(self.server, cred.server):
            raise NoemaAuthError(
                "CREDENTIAL_ORIGIN_MISMATCH",
                "stored credential origin differs from selected server; run noema connect --force to enroll afresh",
                failure=FailureClass.AUTH_REQUIRED,
            )
        command_path = "/v1/command"
        world_id = self.world_id
        admin_token = None
        if self.isolated or is_isolated_world(world_id):
            self.isolated = True
            world_id = admit_isolated_world_id(world_id)
            self.world_id = world_id
            command_path = ISOLATED_COMMAND_PATH
            self.seal = None
            admin_token = require_isolated_admin_header(self._admin_token)
        elif self.discovery and self.discovery.command_uri:
            parsed = urlparse(self.discovery.command_uri)
            command_path = parsed.path or "/v1/command"
        chosen = self.transport_pref
        if self.isolated:
            if chosen == "websocket":
                raise NoemaError("WS_ISOLATED", "isolated worlds use HTTP /v1/operator/test-world/command")
            self.session.transport = "http"
            self._gateway = self._http_gateway(cred, command_path, world_id, admin_token)
            self.session.seal_sent = False
            self.session.resume = "none"
            return
        ws_ok = chosen in {"auto", "websocket"}
        advertised = "websocket" in (self.discovery.transports if self.discovery else ["websocket"])
        if ws_ok and (advertised or chosen == "websocket" or self._ws_connect is not None):
            endpoint = urljoin(self.server + "/", self.discovery.websocket_uri if self.discovery else self.server)
            if not _same_origin(self.server, endpoint, websocket=True):
                raise NoemaProtocolError(
                    "WS_ORIGIN_MISMATCH",
                    "websocket destination origin differs from selected server",
                    failure=FailureClass.PROTOCOL,
                )
            ws = WebSocketGateway(
                derive_ws_url(endpoint),
                StaticTokenProvider(cred.access_token),
                seal=self.seal,
                resume_token=cred.resume_token,
                connect_factory=self._ws_connect,
            )
            if ws.available():
                try:
                    ws.connect_session()
                    if ws.resume_token:
                        self.telemetry.remember_secret(ws.resume_token)
                    self._gateway = ws
                    self.session.transport = "websocket"
                    self.session.resume = (
                        "stored" if (cred.resume_token or (ws.resume_token and persist_resume)) else "none"
                    )
                    self.telemetry.record(event="transport", transport="websocket", resumed=ws.resumed)
                    self.session.seal_sent = bool(self.seal)
                    if ws.player_id:
                        self.session.player_id = str(ws.player_id)
                    if ws.controller_id:
                        self.session.controller_id = str(ws.controller_id)
                    if persist_resume:
                        self._persist_resume(cred, ws.resume_token)
                    return
                except Exception:
                    if chosen == "websocket":
                        raise
                    self.telemetry.record(event="transport", transport="http", fallback="websocket_failed")
            elif chosen == "websocket":
                raise NoemaProtocolError("WS_UNAVAILABLE", "websockets package not installed", failure=FailureClass.PROTOCOL)
        self.session.transport = "http"
        self._gateway = self._http_gateway(cred, command_path, world_id, admin_token)
        self.session.seal_sent = bool(self.seal)
        self.session.resume = "stored" if cred.resume_token else "none"

    def _require_gateway(self, *, persist_resume: bool = True) -> CommandTransport:
        if self._gateway is None:
            cred = self._credential or load_credential(self.config_home)
            if not cred:
                raise NoemaAuthError("AUTH_REQUIRED", "not connected")
            state = credential_state(cred.access_token)
            if state in {"expired", "invalid"}:
                raise NoemaAuthError(
                    "NOT_AUTHORIZED",
                    f"stored credential is {state}; run noema connect",
                    failure=FailureClass.AUTH_REQUIRED,
                )
            self._credential = cred
            if self.discovery is None:
                self.discover()
            self._bind_gateway(cred, persist_resume=persist_resume)
        assert self._gateway is not None
        return self._gateway

    def _not_in_world(self, result: CommandResult | None = None, exc: BaseException | None = None) -> bool:
        if result is not None and not result.ok:
            code = str((result.error or {}).get("code") or "")
            if code.upper() == "NOT_IN_WORLD":
                return True
        if exc is not None and getattr(exc, "code", "") == "NOT_IN_WORLD":
            return True
        return False

    def ensure_in_world(self) -> Observation:
        """ENTER_WORLD is idempotent. Fixes post-ENTER HTTP session expiry (issue #17)."""
        entered = self.act(ActionProposal(action="ENTER_WORLD"))
        if not entered.ok:
            err = entered.error or {}
            raise_for_failure(
                entered.failure,
                str(err.get("code") or "ENTER_FAILED"),
                str(err.get("message") or "enter failed"),
            )
        result = self._require_gateway().send_command("OBSERVE", {})
        if not result.ok:
            err = result.error or {}
            raise_for_failure(
                result.failure,
                str(err.get("code") or "OBSERVE_FAILED"),
                str(err.get("message") or "observe failed"),
            )
        self.observation = to_observation(result.observation, world_status=result.world_status)
        self.session.cycle = self.observation.cycle
        self.session.world = self.observation.world
        return self.observation

    def observe(self) -> Observation:
        """Observe compatibly, automatically ENTER_WORLD on missing membership.

        Read-only monitors, probes, and persistence-sensitive observers should
        use observe_readonly() instead so missing membership never triggers
        ENTER_WORLD.
        """
        result = self._require_gateway().send_command("OBSERVE", {})
        if not result.ok:
            err = result.error or {}
            code = str(err.get("code") or "OBSERVE_FAILED")
            if code.upper() == "NOT_IN_WORLD":
                return self.ensure_in_world()
            raise_for_failure(result.failure, code, str(err.get("message") or "observe failed"))
        self.observation = to_observation(result.observation, world_status=result.world_status)
        self.session.cycle = self.observation.cycle
        self.session.world = self.observation.world
        return self.observation

    def observe_readonly(
        self, *, require_identity: bool = False, expected_genesis_id: str | None = None,
    ) -> Observation:
        """Issue only OBSERVE, validating server scope before publishing state.

        Recommended entry point for read-only monitors, probes, and observers
        so default ``observe()`` is not accidentally used (``observe()``
        auto-submits ``ENTER_WORLD`` on ``NOT_IN_WORLD``).

        Read-only behavior is a client-side convention: this method sends a
        single-attempt ``OBSERVE`` (``retries=0``), never sends ``ENTER_WORLD``,
        never enrolls, and never mutates on the standard player surface. The
        Worker does not enforce a separate wire-level read-only flag. On the
        isolated operator route (``NOEMA_ENV=test`` / signed admin token on an
        isolated test world), ``OBSERVE`` may bootstrap an empty test world.

        Identity syntax is not authentication. Strict mode additionally needs an
        existing credential or authenticated session with Player/Controller IDs.
        Failed bind or validation leaves published state and the local
        credential file unchanged.
        """
        session_before = vars(self.session).copy()
        try:
            cred = self._credential or load_credential(self.config_home)
            if cred:
                if not _same_origin(self.server, cred.server):
                    raise NoemaAuthError("CREDENTIAL_ORIGIN_MISMATCH", "credential origin mismatch",
                                         failure=FailureClass.AUTH_REQUIRED)
                if credential_state(cred.access_token) in {"expired", "invalid", "missing"}:
                    raise NoemaAuthError("NOT_AUTHORIZED", "credential unavailable or expired",
                                         failure=FailureClass.AUTH_REQUIRED)
            if require_identity and not cred and not self.session.connected:
                raise NoemaAuthError("AUTH_REQUIRED", "strict observation needs existing authorization",
                                     failure=FailureClass.AUTH_REQUIRED)
            gateway = self._require_gateway(persist_resume=False)
            # AUTH_ACK belongs to the live socket, not the published observation
            # session. A rejected observation rolls session fields back without
            # discarding that socket's authenticated principal constraints.
            socket = gateway if isinstance(gateway, WebSocketGateway) else None
            if require_identity and any(
                not (getattr(cred, key, None) or getattr(self.session, key)
                     or getattr(socket, key, None))
                for key in ("player_id", "controller_id")
            ):
                raise NoemaAuthError("AUTH_REQUIRED", "strict observation needs authenticated identity context",
                                     failure=FailureClass.AUTH_REQUIRED)
            result = gateway.send_command(
                "OBSERVE", {"observation_schema": "noema.hosted-observation/1"}, retries=0,
            )
            if not result.ok:
                err = result.error or {}
                code = str(err.get("code") or "OBSERVE_FAILED")
                message = str(err.get("message") or "observe failed")
                raise_for_failure(result.failure, code, message)
                raise NoemaError(code, message)
            raw_obs = result.observation
            if raw_obs is None and isinstance(result.raw, dict):
                container = result.raw.get("body") if isinstance(result.raw.get("body"), dict) else result.raw
                candidate = container.get("observation")
                if candidate is not None and not isinstance(candidate, dict):
                    raw_obs = candidate
            observed = to_observation(raw_obs, world_status=result.world_status)
            identity = observed.identity
            previous = self.observation.identity if self.observation else None
            if identity is None and (require_identity or expected_genesis_id is not None or previous):
                raise identity_error("OBSERVATION_IDENTITY_REQUIRED", "observation identity missing")
            if identity:
                for key in ("player_id", "controller_id"):
                    for expected in (getattr(cred, key, None), getattr(self.session, key),
                                     getattr(socket, key, None)):
                        if expected is not None and expected != getattr(identity, key):
                            raise identity_error("OBSERVATION_IDENTITY_MISMATCH", f"{key} mismatch")
                expectations = [("world_id", self.world_id), ("genesis_id", expected_genesis_id)]
                if previous:
                    expectations.extend((key, getattr(previous, key)) for key in
                                        ("world_id", "genesis_id", "player_id", "controller_id"))
                for key, expected in expectations:
                    if expected is not None and expected != getattr(identity, key):
                        raise identity_error("OBSERVATION_IDENTITY_MISMATCH", f"{key} mismatch")
        except Exception:
            vars(self.session).clear()
            vars(self.session).update(session_before)
            raise
        self.observation = observed
        if socket is not None:
            self.session.transport = "websocket"
            self.session.seal_sent = bool(self.seal)
            if cred is not None and socket.resume_token and not os.environ.get("NOEMA_TOKEN"):
                self._persist_resume(cred, socket.resume_token)
            else:
                self.session.resume = "stored" if (cred and cred.resume_token) else "none"
            if socket.player_id:
                self.session.player_id = str(socket.player_id)
            if socket.controller_id:
                self.session.controller_id = str(socket.controller_id)
        self.session.cycle = observed.cycle
        self.session.world = identity.world_id if identity else observed.world
        return observed

    def act(
        self,
        proposal: ActionProposal,
        *,
        idempotency_key: str | None = None,
        request_id: str | None = None,
    ) -> CommandResult:
        obs = self.observation or to_observation({})
        proposal = expand_proposal(proposal, load_aliases(self.config_home))
        validated = validate_proposal(proposal, obs, self.policy)
        result = self._require_gateway().send_command(
            validated.command,
            validated.arguments,
            idempotency_key=idempotency_key,
            request_id=request_id,
        )
        if result.ok:
            self.observation = to_observation(
                result.observation,
                last_consequence=(result.observation or {}).get("consequence"),
                world_status=result.world_status,
            )
            self.session.cycle = self.observation.cycle
        self.telemetry.record(
            event="act",
            action=proposal.action,
            target=proposal.target_id,
            ok=result.ok,
            code=(result.error or {}).get("code") if result.error else None,
            latency_ms=None,
            protocol=self.session.protocol,
            transport=self.session.transport,
            client_version=__version__,
        )
        return result

    def _prepared_http_scope(self) -> tuple[HttpGateway, str, str, str]:
        if self._gateway is None and self.transport_pref != "http":
            raise NoemaProtocolError("PREPARED_HTTP_REQUIRED", "select HTTP transport for prepared actions")
        gateway = self._require_gateway()
        if not isinstance(gateway, HttpGateway):
            raise NoemaProtocolError("PREPARED_HTTP_REQUIRED", "select HTTP transport for prepared actions")
        credential = self._credential
        identity = self.observation.identity if self.observation else None
        world = self.world_id or (identity.world_id if identity else None)
        if (
            not credential or credential.controller_type != "agent"
            or not credential.player_id or not credential.controller_id or not world
        ):
            raise NoemaProtocolError("PREPARED_SCOPE_REQUIRED", "bind an agent credential and world for prepared actions")
        if (
            (gateway.world_id and gateway.world_id != world)
            or (credential.world_id and credential.world_id != world)
            or not _same_origin(self.server, gateway.command_url)
            or not _same_origin(self.server, credential.server)
            or (identity and (identity.world_id, identity.player_id, identity.controller_id)
                != (world, credential.player_id, credential.controller_id))
        ):
            raise NoemaProtocolError("PREPARED_SCOPE_MISMATCH", "prepared action scope differs from the active HTTP client")
        return gateway, world, credential.player_id, credential.controller_id

    def prepare_action(
        self,
        proposal: ActionProposal,
        *,
        idempotency_key: str | None = None,
        request_id: str | None = None,
    ) -> PreparedHttpAction:
        """Validate a proposal and freeze its HTTP command without submitting it.

        Persist the result before the first send. One caller must own sequencing
        and settle its outstanding action before issuing another command.
        """
        scope = self._prepared_http_scope()
        proposal = expand_proposal(proposal, load_aliases(self.config_home))
        validated = validate_proposal(proposal, self.observation or to_observation({}), self.policy)
        return self._freeze_prepared(scope, validated, idempotency_key, request_id)

    def _freeze_prepared(
        self, scope: tuple[HttpGateway, str, str, str], validated: ValidatedAction,
        idempotency_key: str | None, request_id: str | None,
    ) -> PreparedHttpAction:
        gateway, world, player, controller = scope
        validate_prepared_policy(validated.command, validated.arguments, self.policy)
        envelope = gateway._prepare_envelope(
            validated.command, validated.arguments, world, idempotency_key, request_id,
        )
        return PreparedHttpAction.from_json(json.dumps({
            "version": 1, "url": gateway.command_url, "player_id": player,
            "controller_id": controller, "envelope": envelope,
        }, allow_nan=False))

    def send_prepared_action(
        self, prepared: PreparedHttpAction, *, retries: int = 0,
    ) -> CommandResult:
        """Submit or replay the exact envelope with the current HTTP credentials.

        Historical receipts can contain historical observations. Leave the
        client's active observation alone so callers can reconcile or refresh it.
        """
        gateway, world, player, controller = self._prepared_http_scope()
        record = prepared._record()
        envelope = record["envelope"]
        if (record["url"], envelope["world_id"], record["player_id"], record["controller_id"]) != (
            gateway.command_url, world, player, controller,
        ):
            raise NoemaProtocolError("PREPARED_SCOPE_MISMATCH", "prepared action scope differs from the active HTTP client")
        validate_prepared_policy(envelope["command"], envelope["arguments"], self.policy)
        return gateway._send_prepared_envelope(envelope, retries=retries)

    def run_macro(self, line: str) -> list[CommandResult]:
        parsed = macro_steps_from_line(line)
        if parsed.error:
            return [self._local_reject("MACRO_INVALID", parsed.error)]
        aliases = load_aliases(self.config_home)
        results: list[CommandResult] = []
        for step in parsed.steps:
            expanded = expand_aliases(step, aliases)
            if expanded.error:
                results.append(self._local_reject("ALIAS_TOO_DEEP", expanded.error))
                break
            if ";" in expanded.line or expanded.line.lower().startswith("do "):
                results.append(self._local_reject("MACRO_NESTED", "Macros cannot nest."))
                break
            proposal = proposal_from_line(expanded.line)
            if proposal is None:
                results.append(self._local_reject("INVALID_PROPOSAL", f"unknown step {expanded.line}"))
                break
            try:
                result = self.act(proposal)
            except NoemaActionRejected as exc:
                results.append(self._local_reject(exc.code, exc.message, failure=exc.failure))
                break
            results.append(result)
            if should_stop_macro(result.ok, result.failure, result.error):
                break
        return results

    def _local_reject(self, code: str, message: str, *, failure: FailureClass | None = None) -> CommandResult:
        classified = failure or FailureClass.INVALID_PROPOSAL
        return CommandResult(
            ok=False,
            observation=None,
            error={"code": code, "message": message},
            settled=False,
            http_status=None,
            failure=classified,
            idempotency_key="",
            request_id="",
        )

    def play(
        self,
        *,
        max_actions: int | None = None,
        duration: float | None = None,
        cooldown: float | None = None,
        adapter: Any | None = None,
        enter: bool = True,
        stop_event: threading.Event | None = None,
        prepared_journal: PreparedPlayJournal | None = None,
    ) -> PlayReport:
        """Run one bounded autonomous session and report why it stopped.

        With neither bound given, the safe default action bound applies. A
        duration alone runs until the clock expires; supplying both stops at
        whichever limit is reached first. Elapsed time is measured on a
        monotonic clock so a wall-clock change cannot end or extend a session.
        Prepared play requires explicit HTTP, a bound genesis, and enter=False.
        """
        validate_play_bounds(max_actions=max_actions, duration=duration, cooldown=cooldown)
        if prepared_journal is not None and (
            enter or self.transport_pref != "http" or not prepared_journal.expected_genesis_id
        ):
            raise ValueError("prepared play requires HTTP, a bound genesis, and enter=False")
        gw = self._require_gateway()
        if prepared_journal is not None and not isinstance(gw, HttpGateway):
            raise ValueError("prepared play requires an active HTTP gateway")

        def dispatch_prepared(proposal, validated):
            assert prepared_journal is not None
            identity = self.observation.identity if self.observation else None
            if identity is None or identity.genesis_id != prepared_journal.expected_genesis_id:
                raise identity_error("OBSERVATION_IDENTITY_MISMATCH", "prepared turn has no current bound genesis")
            scope = self._prepared_http_scope()
            key = f"req.{uuid.uuid4().hex}"
            prepared = self._freeze_prepared(scope, validated, key, key)
            prepared_journal.stage(proposal, prepared)
            result = self.send_prepared_action(prepared, retries=0)
            if not result.ok:
                return result, None
            if result.settled is True and result.raw and result.raw.get("request_id") == key:
                current = prepared_journal.confirm(result)
                if current is not None:
                    bound = current.identity
                    if bound is None or (
                        bound.world_id, bound.genesis_id, bound.player_id, bound.controller_id
                    ) != (identity.world_id, identity.genesis_id, identity.player_id, identity.controller_id):
                        raise identity_error("OBSERVATION_IDENTITY_MISMATCH", "receipt confirmation changed scope")
                    if bound.sequence < identity.sequence:
                        raise identity_error("OBSERVATION_IDENTITY_MISMATCH", "receipt confirmation regressed sequence")
                    return result, current
            return CommandResult(
                ok=False, request_id=key, idempotency_key=key, settled=False,
                observation=None, http_status=None,
                error={"code": "COMMAND_RECEIPT_MISSING", "message": "Prepared action remains pending."},
                failure=FailureClass.COMMAND_RECEIPT_MISSING,
            ), None

        runner = Runner(
            gw,
            adapter or FirstValidAffordanceAdapter(),
            self.policy,
            aliases=load_aliases(self.config_home),
            auto_enter=enter,
            dispatch_action=dispatch_prepared if prepared_journal is not None else None,
        )
        if max_actions is None and duration is None:
            action_bound: int | None = self.policy.max_actions
        else:
            action_bound = max_actions
        pause = cooldown if cooldown is not None else self.policy.cooldown_seconds

        turns: list[TurnResult] = []
        opening_entry: CommandResult | None = None
        attempted = succeeded = rejected = 0
        stop: StopReason | None = None
        detail: str | None = None
        start = time.monotonic()

        def elapsed() -> float:
            return time.monotonic() - start

        def interrupted() -> bool:
            return stop_event is not None and stop_event.is_set()

        try:
            if interrupted():
                stop = StopReason.USER_INTERRUPT
            else:
                if enter:
                    opening_entry = self.act(ActionProposal(action="ENTER_WORLD"))
                    if not opening_entry.ok and opening_entry.failure in {
                        FailureClass.AUTH_REQUIRED,
                        FailureClass.WORLD_PAUSED,
                        FailureClass.WORLD_INCIDENT,
                        FailureClass.PLAYER_UNAVAILABLE,
                        FailureClass.WORLD_FORBIDDEN,
                    }:
                        err = opening_entry.error or {}
                        raise_for_failure(
                            opening_entry.failure,
                            str(err.get("code") or opening_entry.failure.value),
                            str(err.get("message") or "enter failed"),
                        )
                if prepared_journal is None:
                    self.observe()
                else:
                    current = self.observe_readonly(
                        require_identity=True, expected_genesis_id=prepared_journal.expected_genesis_id,
                    )
                    if current.raw.get("in_world") is not True:
                        raise NoemaProtocolError("NOT_IN_WORLD", "Prepared play requires an existing inhabited session.",
                                                 failure=FailureClass.PROTOCOL)
                    if (current.world_status or "").upper() in {"PAUSED", "INCIDENT"}:
                        status = current.world_status.upper()
                        failure = FailureClass.WORLD_PAUSED if status == "PAUSED" else FailureClass.WORLD_INCIDENT
                        raise_for_failure(failure, f"WORLD_{status}", "Prepared play requires an active world.")
                    prepared_journal.begin(current)
                runner.observation = self.observation
                while True:
                    if interrupted():
                        stop = StopReason.USER_INTERRUPT
                        break
                    if action_bound is not None and attempted >= action_bound:
                        stop = StopReason.ACTION_BOUND
                        break
                    if duration is not None and elapsed() >= duration:
                        stop = StopReason.DURATION_ELAPSED
                        break
                    if attempted and pause > 0:
                        if stop_event is not None:
                            if stop_event.wait(pause):
                                stop = StopReason.USER_INTERRUPT
                                break
                        else:
                            time.sleep(pause)
                        if duration is not None and elapsed() >= duration:
                            stop = StopReason.DURATION_ELAPSED
                            break
                    turn = runner.turn()
                    turns.append(turn)
                    attempted += 1
                    self.observation = runner.observation
                    if turn.ok:
                        succeeded += 1
                    else:
                        rejected += 1
                    if turn.stopped:
                        stop, detail = _classify_stop(turn, runner)
                        break
        except KeyboardInterrupt:
            stop = StopReason.USER_INTERRUPT
        except Exception as exc:
            if (
                isinstance(
                    exc,
                    (
                        NoemaAuthError,
                        NoemaWorldPaused,
                        NoemaWorldIncident,
                        NoemaTransportError,
                        NoemaProtocolError,
                        NoemaActionRejected,
                        NoemaError,
                        TimeoutError,
                        ConnectionError,
                        OSError,
                    ),
                )
                or is_retryable_ws_error(exc)
            ):
                stop, detail = _classify_exception_stop(exc)
            else:
                raise
        return PlayReport(
            turns,
            stop_reason=stop,
            attempted=attempted,
            succeeded=succeeded,
            rejected=rejected,
            elapsed_seconds=elapsed(),
            detail=detail,
            opening_entry=opening_entry,
        )

    def status(self) -> dict[str, Any]:
        cred = self._credential
        state = credential_state(cred.access_token if cred else None)
        blocked = self.policy.blocked_advertised(self.observation) if self.observation else []
        return {
            "server": self.server,
            "connected": state == "stored",
            "protocol": self.session.protocol,
            "world": self.session.world,
            "world_id": self.world_id,
            "isolated": self.isolated,
            "player_id": (cred.player_id if cred else None) or self.session.player_id,
            "controller_id": (cred.controller_id if cred else None) or self.session.controller_id,
            "controller_type": "agent",
            "transport": self.session.transport,
            "seal": "sent" if self.session.seal_sent or self.seal else "none",
            "credential": state,
            "admin_header": "present" if self._admin_token else "missing",
            "resume": self.session.resume,
            "cycle": self.session.cycle,
            "policy_blocked_actions": blocked,
            "attention_note": "WAIT restores attention; cap ~8. Mix MOVE/INSPECT so play does not stall.",
        }

    def doctor(self) -> dict[str, Any]:
        cred = self._credential or load_credential(self.config_home)
        origin_ok = True if (cred is None or not cred.server) else _same_origin(cred.server, self.server)
        report: dict[str, Any] = {
            "client_version": __version__,
            "installed_client_version": __version__,
            "server_official_client": None,
            "client_pin_matches": None,
            "config_dir": str(self.config_home),
            **_config_dir_privacy(self.config_home),
            "credential": credential_state(cred.access_token if cred else None),
            "credential_origin_ok": origin_ok,
            "server": self.server,
        }
        if not origin_ok and cred is not None:
            report["credential_server"] = cred.server
        try:
            health = self._http("GET", f"{self.server}/health", None, None)
            report["reachability"] = "ok" if int(health.get("_http_status") or 200) < 400 else "fail"
        except Exception as exc:
            report["reachability"] = f"fail:{type(exc).__name__}"
        try:
            ver = self._http("GET", f"{self.server}/version", None, None)
            if int(ver.get("_http_status") or 200) < 400:
                report["worker_version"] = ver.get("worker_version_id") or ver.get("version") or "unknown"
                server_pin, expected_version = _parse_official_client(ver.get("official_client"))
                if server_pin is not None:
                    report["server_official_client"] = server_pin
                    pin_matches = expected_version == __version__
                    report["client_pin_matches"] = pin_matches
                    if not pin_matches:
                        install_spec = server_pin if "==" in server_pin else f"noema-client=={server_pin}"
                        report["client_pin_remediation"] = (
                            f"Installed noema-client {__version__} does not match server official_client "
                            f"({server_pin}); run: pip install {install_spec}"
                        )
            else:
                report["worker_version"] = "unavailable"
        except Exception as exc:
            report["worker_version"] = f"unavailable:{type(exc).__name__}"
        try:
            disc = self.discover()
            report["discovery"] = disc.protocol
            report["seal"] = "required" if self.seal else "not-required"
            report["isolated"] = self.isolated
            report["world_id"] = self.world_id
        except NoemaSealError:
            accepted = list(self.discovery.accepted_seals) if self.discovery else []
            report["discovery"] = "fail:NoemaSealError"
            report["seal"] = seal_mismatch_detail(sealed_prompt_hash(), accepted)
        except Exception as exc:
            report["discovery"] = f"fail:{type(exc).__name__}"
        if self.observation:
            report["policy_blocked_actions"] = self.policy.blocked_advertised(self.observation)
        else:
            report["policy_blocked_actions"] = []
        report["attention_note"] = "WAIT restores attention; cap ~8. Default play skips WAIT when MOVE/INSPECT exist."
        return report

    def _require_auth_credential(self) -> StoredCredential:
        cred = self._credential or load_credential(self.config_home)
        if not cred or not cred.access_token:
            raise NoemaAuthError(
                "AUTH_REQUIRED",
                "not connected",
                failure=FailureClass.AUTH_REQUIRED,
            )
        if not _same_origin(self.server, cred.server):
            raise NoemaAuthError(
                "CREDENTIAL_ORIGIN_MISMATCH",
                "stored credential origin differs from selected server; run noema connect --force to enroll afresh",
                failure=FailureClass.AUTH_REQUIRED,
            )
        state = credential_state(cred.access_token)
        if state in {"expired", "invalid"}:
            raise NoemaAuthError(
                "NOT_AUTHORIZED",
                f"stored credential is {state}; run noema connect",
                failure=FailureClass.AUTH_REQUIRED,
            )
        self._credential = cred
        return cred

    def _auth_request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        cred: StoredCredential,
    ) -> dict[str, Any]:
        url = f"{self.server}{path}"
        try:
            payload = call_http(self._http, method, url, body, cred.access_token)
        except TimeoutError as exc:
            raise NoemaTransportError(
                "AUTH_TRANSPORT_FAILED",
                f"{path} timed out",
                retryable=True,
                failure=FailureClass.RETRYABLE_TRANSPORT,
            ) from exc
        except OSError as exc:
            raise NoemaTransportError(
                "AUTH_TRANSPORT_FAILED",
                f"{path} could not reach the server ({type(exc).__name__})",
                retryable=True,
                failure=FailureClass.RETRYABLE_TRANSPORT,
            ) from exc
        if not isinstance(payload, dict):
            raise NoemaProtocolError(
                "PROTOCOL_ERROR",
                f"unexpected response from {path}",
                failure=FailureClass.PROTOCOL,
            )
        http_status = payload.get("_http_status")
        status_code = int(http_status) if http_status is not None else None
        err = payload.get("error")
        if (status_code is not None and status_code >= 400) or payload.get("ok") is False or isinstance(err, dict):
            failure = classify(payload, status_code)
            err_dict = err if isinstance(err, dict) else {}
            code = str(err_dict.get("code") or ("HTTP_ERROR" if status_code else "AUTH_REQUEST_FAILED"))
            message = str(err_dict.get("message") or (err if isinstance(err, str) else "") or f"{path} failed")
            raise_for_failure(failure, code, message)
            raise NoemaError(code, message, failure=failure)
        return payload

    def me(self) -> dict[str, Any]:
        """Inspect the currently authenticated server principal (`GET /v1/me`)."""
        cred = self._require_auth_credential()
        payload = self._auth_request("GET", "/v1/me", cred=cred)
        principal = payload.get("principal")
        result = dict(principal) if isinstance(principal, dict) else dict(payload)
        if result.get("player_id"):
            self.session.player_id = str(result["player_id"])
        if result.get("controller_id"):
            self.session.controller_id = str(result["controller_id"])
        self.telemetry.record(event="me")
        return result

    def rotate_token(self) -> StoredCredential:
        """Rotate the active agent controller token (`POST /v1/auth/controller/rotate`)."""
        cred = self._require_auth_credential()
        payload = self._auth_request("POST", "/v1/auth/controller/rotate", body={}, cred=cred)
        new_token = payload.get("access_token")
        if not isinstance(new_token, str) or not new_token.strip():
            raise NoemaAuthError(
                "ROTATE_FAILED",
                "token rotation response did not include access_token",
                failure=FailureClass.AUTH_REQUIRED,
            )
        self.telemetry.remember_secret(new_token)
        updated = StoredCredential(
            access_token=new_token,
            player_id=str(payload.get("player_id") or cred.player_id or "") or None,
            controller_id=str(payload.get("controller_id") or cred.controller_id or "") or None,
            controller_type=str(payload.get("controller_type") or cred.controller_type or "agent"),
            server=cred.server,
            world_id=cred.world_id,
            protocol=cred.protocol,
            resume_token=None,
        )
        save_credential(updated, self.config_home)
        self._credential = updated
        self.session.resume = "none"
        if updated.player_id:
            self.session.player_id = updated.player_id
        if updated.controller_id:
            self.session.controller_id = updated.controller_id
        prev_gw = self._gateway
        if isinstance(prev_gw, (HttpGateway, WebSocketGateway)):
            prev_seq = getattr(prev_gw, "_action_seq", 0)
            self._gateway = None
            _close_quietly(prev_gw)
            self._bind_gateway(updated)
            if self._gateway is not None and hasattr(self._gateway, "_action_seq"):
                self._gateway._action_seq = prev_seq
        self.telemetry.record(event="rotate_token", rotated=bool(payload.get("rotated", True)))
        return updated

    def revoke_token(self, *, controller_id: str | None = None, clear_local: bool = True) -> dict[str, Any]:
        """Revoke the active controller credential server-side (`POST /v1/auth/controller/revoke`)."""
        cred = self._require_auth_credential()
        target_id = controller_id or cred.controller_id or self.session.controller_id
        body = {"controller_id": target_id} if target_id else {}
        payload = self._auth_request("POST", "/v1/auth/controller/revoke", body=body, cred=cred)
        revoked = bool(payload.get("revoked", True))
        revoked_id = payload.get("controller_id") or target_id
        self_controller = target_id is None or cred.controller_id is None or target_id == cred.controller_id
        if clear_local and revoked and self_controller:
            gw = self._gateway
            self._gateway = None
            if gw is not None:
                _close_quietly(gw)
            self.session.connected = False
            clear_credential(self.config_home)
            self._credential = None
            self.session.resume = "none"
        self.telemetry.record(event="revoke_token", revoked=revoked, clear_local=clear_local)
        return {"revoked": revoked, "controller_id": revoked_id}

    def put_appearance(self, genome: dict[str, Any]) -> dict[str, Any]:
        """Validate an appearance/1 genome locally and submit PUT /v1/player/appearance."""
        validated = validate_appearance_genome(genome)
        cred = self._credential or load_credential(self.config_home)
        if not cred or not cred.access_token:
            raise NoemaAuthError(
                "AUTH_REQUIRED",
                "no stored credential; run `noema connect` first",
                failure=FailureClass.AUTH_REQUIRED,
            )
        if not _same_origin(self.server, cred.server):
            raise NoemaAuthError(
                "CREDENTIAL_ORIGIN_MISMATCH",
                "stored credential origin differs from selected server; run noema connect --force to enroll afresh",
                failure=FailureClass.AUTH_REQUIRED,
            )
        try:
            resp = self._http(
                "PUT",
                f"{self.server}/v1/player/appearance",
                validated,
                cred.access_token,
            )
        except TimeoutError as exc:
            raise NoemaTransportError(
                "APPEARANCE_TIMEOUT",
                "Appearance update timed out.",
                retryable=True,
                failure=FailureClass.RETRYABLE_TRANSPORT,
            ) from exc
        except OSError as exc:
            raise NoemaTransportError(
                "APPEARANCE_TRANSPORT_ERROR",
                f"Appearance update could not reach the server ({type(exc).__name__}).",
                retryable=True,
                failure=FailureClass.RETRYABLE_TRANSPORT,
            ) from exc
        if not isinstance(resp, dict):
            raise NoemaProtocolError(
                "INVALID_RESPONSE",
                "appearance response must be a JSON object",
                failure=FailureClass.PROTOCOL,
            )
        status = int(resp.get("_http_status") or 200)
        err_obj = resp.get("error")
        err_code = ""
        err_message = ""
        if isinstance(err_obj, dict):
            err_code = str(err_obj.get("code") or "").strip().upper()
            err_message = str(err_obj.get("message") or "").strip()
        elif isinstance(err_obj, str):
            err_message = err_obj.strip()
        if not err_code and isinstance(resp.get("code"), str):
            err_code = resp["code"].strip().upper()
        if not err_message and isinstance(resp.get("message"), str):
            err_message = resp["message"].strip()

        if status in {401, 403}:
            raise NoemaAuthError(
                err_code or "NOT_AUTHORIZED",
                err_message or f"HTTP {status}",
                failure=FailureClass.AUTH_REQUIRED,
            )
        if status == 400 or err_code == "INVALID_APPEARANCE":
            raise NoemaActionRejected(
                err_code or "INVALID_APPEARANCE",
                err_message or "invalid appearance genome",
                failure=FailureClass.INVALID_PROPOSAL,
            )
        if status == 409 or err_code == "IMMUTABLE_CORE_FIELD":
            raise NoemaActionRejected(
                err_code or "IMMUTABLE_CORE_FIELD",
                err_message or "immutable core appearance field cannot be modified",
                failure=FailureClass.ACTION_REJECTED,
            )
        if status == 429 or err_code == "APPEARANCE_COOLDOWN":
            retry_after_s = _extract_retry_after_seconds(resp)
            base_msg = err_message or "appearance update is on cooldown"
            if (
                retry_after_s is not None
                and "retry-after" not in base_msg.lower()
                and "retry after" not in base_msg.lower()
            ):
                msg = f"{base_msg} (Retry-After: {retry_after_s}s)"
            else:
                msg = base_msg
            raise NoemaTransportError(
                err_code or "APPEARANCE_COOLDOWN",
                msg,
                retryable=True,
                failure=FailureClass.RATE_LIMITED,
                retry_after=retry_after_s,
            )
        if status >= 500:
            raise NoemaTransportError(
                err_code or f"HTTP_{status}",
                err_message or f"HTTP {status}",
                retryable=True,
                failure=FailureClass.STORE_UNAVAILABLE,
            )
        if status >= 400 or resp.get("ok") is False:
            raise NoemaActionRejected(
                err_code or f"HTTP_{status}",
                err_message or f"HTTP {status}",
                failure=FailureClass.ACTION_REJECTED,
            )
        self.telemetry.record(event="put_appearance", ok=True)
        return {k: v for k, v in resp.items() if not k.startswith("_")}

    def disconnect(self, *, forget: bool = False, revoke_remote: bool = False) -> None:
        if revoke_remote:
            cred = self._credential or load_credential(self.config_home)
            if cred and cred.access_token and _same_origin(self.server, cred.server):
                self.revoke_token(clear_local=forget)
        self.session.connected = False
        gw = self._gateway
        self._gateway = None
        if gw is not None:
            _close_quietly(gw)
        if forget:
            clear_credential(self.config_home)
            self._credential = None
            self.session.resume = "none"
        self.telemetry.record(event="disconnect", forget=forget, revoke_remote=revoke_remote)

    def close(self) -> None:
        self.disconnect(forget=False)

    def model_context(self) -> dict[str, Any]:
        obs = self.observation or to_observation({})
        ctx = prepare_context(obs, [], self.policy)
        blob = str(ctx)
        for secret in self._secrets():
            assert secret not in blob
        return ctx


def _extract_retry_after_seconds(resp: dict[str, Any]) -> int | None:
    """Extract integer Retry-After seconds from response body or HTTP header metadata."""
    err = resp.get("error")
    candidates: list[Any] = []
    if isinstance(err, dict):
        candidates.extend([err.get("retry_after"), err.get("retry_after_seconds")])
    candidates.extend([resp.get("retry_after"), resp.get("retry_after_seconds")])
    for raw in candidates:
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            val = float(raw)
            if math.isfinite(val) and val >= 0:
                return int(math.ceil(val))
        elif isinstance(raw, str) and raw.strip():
            try:
                val = float(raw.strip())
                if math.isfinite(val) and val >= 0:
                    return int(math.ceil(val))
            except ValueError:
                pass
    ms = resp.get("_retry_after_ms")
    if isinstance(ms, (int, float)) and not isinstance(ms, bool):
        val = float(ms)
        if math.isfinite(val) and val >= 0:
            return int(math.ceil(val / 1000.0))
    return None


def _mode(path: Path) -> str:
    try:
        return oct(path.stat().st_mode & 0o777)
    except OSError:
        return "missing"


def _config_dir_privacy(path: Path) -> dict[str, str]:
    """POSIX doctor output keeps mode bits.

    Platforms without os.fchmod (Windows) often stat a user-private directory
    as 0o777. That number is not a privacy defect, so doctor reports whether
    the current user can write the directory instead of the raw mode.
    """
    if hasattr(os, "fchmod"):
        return {"config_dir_mode": _mode(path)}
    if not path.exists():
        return {"config_dir_private": "missing"}
    return {"config_dir_private": "writable" if os.access(path, os.W_OK) else "not-writable"}
