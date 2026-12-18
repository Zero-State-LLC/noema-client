"""Idempotent HTTP /v1/command. Token is header-only.

Adapted from Zero-State-LLC/Noema src/noema/harness/transport.py.
"""

from __future__ import annotations

import json
import random
import re
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from typing import Any, Protocol

from noema_client._version import __version__
from noema_client.errors import FailureClass
from noema_client.types import CommandResult

USER_AGENT = f"noema-client/{__version__} (+https://github.com/Zero-State-LLC/noema-client)"

_HTTP_5XX_RE = re.compile(r"HTTP_5\d\d")
_PRE_ADMISSION_REJECT_CODES = frozenset(
    {
        "CONFLICT",
        "PACE_LIMITED",
        "RATE_LIMITED",
        "ACTION_SLOT_FILLED",
        "COMMAND_RECEIPT_MISSING",
        "IDEMPOTENCY_CONFLICT",
        "INVALID_REQUEST",
        "NOT_IN_WORLD",
        "UNKNOWN_COMMAND",
    }
)


def cloudflare_challenge_code(text: str) -> str | None:
    """Return a Cloudflare challenge code when the body names one. Never returns secrets."""
    raw = str(text or "")
    lowered = raw.lower()
    if "1010" not in raw:
        return None
    if "cloudflare" in lowered or "error 1010" in lowered or "error code: 1010" in lowered:
        return "1010"
    return None


class TokenProvider(Protocol):
    def reveal(self) -> str: ...


class CommandTransport(Protocol):
    def send_command(
        self,
        command: str,
        arguments: dict[str, Any] | None = None,
        *,
        idempotency_key: str | None = None,
        request_id: str | None = None,
        retries: int = 1,
    ) -> CommandResult: ...

    def close(self) -> None: ...


class _RejectRedirects(urllib.request.HTTPRedirectHandler):
    """Protocol requests must never forward credentials or bodies to another URL."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# Preserve the standard resolver and its IPv4/IPv6 behavior process-wide.
_OPENER = urllib.request.build_opener(_RejectRedirects())


def default_http(
    method: str,
    url: str,
    body: dict | None = None,
    token: str | None = None,
    headers: dict[str, str] | None = None,
) -> dict:
    data = None if body is None else json.dumps(body).encode()
    hdrs = {
        "content-type": "application/json",
        "accept": "application/json",
        "user-agent": USER_AGENT,
    }
    if token:
        hdrs["authorization"] = f"Bearer {token}"
    if headers:
        hdrs.update({k: v for k, v in headers.items() if v})
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with _OPENER.open(req, timeout=30) as resp:
            raw = resp.read().decode()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        if 300 <= e.code < 400:
            # Ignore redirect bodies and locations, which can contain secrets or
            # claim success despite the protocol request never completing.
            e.close()
            return {
                "ok": False,
                "error": {
                    "code": "HTTP_REDIRECT_REJECTED",
                    "message": "Protocol HTTP redirects are not allowed",
                },
                "_http_status": e.code,
            }
        raw = e.read().decode()
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"error": {"message": raw or str(e)}}
        if not isinstance(payload, dict):
            payload = {"error": {"message": raw or str(e)}}
        payload["_http_status"] = e.code
        retry_after = e.headers.get("Retry-After") if e.headers else None
        if retry_after is not None:
            try:
                payload.setdefault("_retry_after_ms", int(max(0.0, float(retry_after)) * 1000))
            except (TypeError, ValueError):
                pass
        challenge = cloudflare_challenge_code(raw)
        if challenge:
            payload["_cloudflare_code"] = challenge
        return payload


def _error_info(payload: dict[str, Any]) -> tuple[str, str, str]:
    status = str(payload.get("world_status") or "").upper()
    err = payload.get("error")
    code = ""
    message = ""
    if isinstance(err, dict):
        code = str(err.get("code") or "").upper()
        message = str(err.get("message") or "")
        status = status or str(err.get("world_status") or "").upper()
    elif isinstance(err, str):
        message = err
    return code, message, status


def _error_code(payload: dict[str, Any]) -> str:
    return _error_info(payload)[0]


def extract_retry_after_ms(payload: dict[str, Any] | None) -> float | None:
    """Read server retry_after_ms hint from error body, envelope, or HTTP Retry-After."""
    if not isinstance(payload, dict):
        return None
    candidates: list[Any] = []
    err = payload.get("error")
    if isinstance(err, dict):
        candidates.append(err.get("retry_after_ms"))
    body = payload.get("body")
    if isinstance(body, dict):
        body_err = body.get("error")
        if isinstance(body_err, dict):
            candidates.append(body_err.get("retry_after_ms"))
        candidates.append(body.get("retry_after_ms"))
    candidates.append(payload.get("retry_after_ms"))
    candidates.append(payload.get("_retry_after_ms"))
    for raw in candidates:
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw >= 0:
            return float(raw)
    return None


def retry_delay_seconds(
    attempt: int,
    *,
    retry_after_ms: float | int | None = None,
    base_seconds: float = 0.05,
    cap_seconds: float = 2.0,
    max_retry_after_seconds: float = 10.0,
) -> float:
    """Bounded jittered backoff; honors server retry_after_ms within a safe cap."""
    if isinstance(retry_after_ms, (int, float)) and not isinstance(retry_after_ms, bool) and retry_after_ms > 0:
        server_wait = min(float(retry_after_ms) / 1000.0, max_retry_after_seconds)
        jitter = random.uniform(0.0, min(0.05, server_wait * 0.1))
        return server_wait + jitter
    exp = min(cap_seconds, base_seconds * (2 ** max(0, attempt)))
    return random.uniform(exp * 0.5, exp)


def payload_is_resync(payload: dict[str, Any]) -> bool:
    if _error_code(payload) == "SETTLEMENT_RESYNC":
        return True
    body = payload.get("body")
    if isinstance(body, dict) and _error_code(body) == "SETTLEMENT_RESYNC":
        return True
    return False


def _is_transient_store_failure(code: str, message: str, http_status: int | None) -> bool:
    if http_status is not None and http_status >= 500:
        return True
    if code in {"SETTLEMENT_RETRY", "STORE_UNAVAILABLE", "UNAVAILABLE", "SETTLEMENT_UNCERTAIN", "57014"}:
        return True
    if "57014" in code or _HTTP_5XX_RE.fullmatch(code):
        return True
    low_code = code.lower()
    low_msg = message.lower()
    return (
        "canceling statement due to statement timeout" in low_code
        or "canceling statement due to statement timeout" in low_msg
    )


def classify(payload: dict[str, Any], http_status: int | None) -> FailureClass | None:
    code, message, status = _error_info(payload)
    if code in {"SEAL_REQUIRED", "SEAL_MISMATCH"}:
        return FailureClass.SEAL
    if code in {"PLAYER_UNAVAILABLE", "PLAYER_DEAD"}:
        return FailureClass.PLAYER_UNAVAILABLE
    if code == "WORLD_FORBIDDEN":
        return FailureClass.WORLD_FORBIDDEN
    if code in {"NOT_AUTHORIZED", "AUTH_REQUIRED", "TOKEN_EXPIRED", "TOKEN_REVOKED"}:
        return FailureClass.AUTH_REQUIRED
    if http_status == 401:
        return FailureClass.AUTH_REQUIRED
    if http_status == 403 and (payload.get("_cloudflare_code") == "1010" or not code):
        return FailureClass.AUTH_REQUIRED
    if http_status == 429 or code in {"RATE_LIMITED", "PACE_LIMITED"}:
        return FailureClass.RATE_LIMITED
    if status == "PAUSED" or code in {"WORLD_PAUSED", "PAUSED"}:
        return FailureClass.WORLD_PAUSED
    if status == "INCIDENT" or code in {"WORLD_INCIDENT", "INCIDENT"}:
        return FailureClass.WORLD_INCIDENT
    if status in {"PREVIEW", "ARCHIVED"} or code in {"WORLD_NOT_READY", "NOT_ACTIVE"}:
        return FailureClass.WORLD_NOT_READY
    if code == "SETTLEMENT_RESYNC":
        return FailureClass.SETTLEMENT_RESYNC
    if code == "COMMAND_RECEIPT_MISSING":
        return FailureClass.COMMAND_RECEIPT_MISSING
    if code == "IDEMPOTENCY_CONFLICT":
        return FailureClass.IDEMPOTENCY_CONFLICT
    if _is_transient_store_failure(code, message, http_status):
        return FailureClass.STORE_UNAVAILABLE
    if payload.get("ok") is False or (http_status and http_status >= 400):
        if code in {"CONFLICT", "INVALID_SCHEMA", "NONCONTIGUOUS_SEQUENCE", "DUPLICATE_EVENT_CONFLICT"}:
            return FailureClass.SETTLEMENT_FAILURE
        return FailureClass.ACTION_REJECTED
    return None


def should_advance_action_sequence(result: CommandResult) -> bool:
    """Only advance client_action_sequence when a command was actually accepted/dispatched."""
    if result.ok:
        return True
    if result.failure == FailureClass.ACTION_REJECTED and (result.http_status is None or result.http_status == 200):
        code = str((result.error or {}).get("code") or "").upper()
        return code not in _PRE_ADMISSION_REJECT_CODES
    return False


def call_http(
    fn: Callable[..., dict[str, Any]],
    method: str,
    url: str,
    body: dict | None,
    token: str | None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    try:
        return fn(method, url, body, token, headers=headers)
    except TypeError:
        return fn(method, url, body, token)


class HttpGateway:
    def __init__(
        self,
        base_url: str,
        token_provider: TokenProvider,
        *,
        http: Callable[..., dict[str, Any]] | None = None,
        runtime: str = "noema-client",
        client_version: str = __version__,
        command_path: str = "/v1/command",
        world_id: str | None = None,
        configured_world: str | None = None,
        seal: str | None = None,
        admin_token: str | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._tokens = token_provider
        self._http = http or default_http
        self.runtime = runtime
        self.client_version = client_version
        self.command_path = command_path or "/v1/command"
        if self.command_path.startswith("http"):
            self.command_url = self.command_path
        else:
            self.command_url = f"{self.base_url}{self.command_path}"
        self.world_id = world_id
        self.configured_world = configured_world
        self.seal = seal
        self._admin_token = admin_token
        self.last_fallback_note: str | None = None
        self._action_seq = 0

    def send_command(
        self,
        command: str,
        arguments: dict[str, Any] | None = None,
        *,
        idempotency_key: str | None = None,
        request_id: str | None = None,
        retries: int = 1,
    ) -> CommandResult:
        key = idempotency_key or f"idem.{uuid.uuid4().hex[:12]}"
        req_id = request_id or f"req.{uuid.uuid4().hex[:10]}"
        action_seq = self._action_seq + 1
        return self._send_envelope(
            lambda: self._command_envelope(command, arguments or {}, key, req_id, action_seq, self.world_id),
            key, req_id, action_seq, retries=retries,
        )

    def _command_envelope(
        self, command: str, arguments: dict[str, Any], key: str, req_id: str,
        action_seq: int, world_id: str | None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "request_id": req_id,
            "idempotency_key": key,
            "command": command,
            "arguments": arguments,
            "client_action_sequence": action_seq,
            "client": {
                "type": "agent",
                "runtime": self.runtime,
                "client_version": self.client_version,
                "client_action_sequence": action_seq,
            },
        }
        if world_id:
            body["world_id"] = world_id
        return body

    def _prepare_envelope(
        self, command: str, arguments: dict[str, Any], world_id: str,
        idempotency_key: str | None, request_id: str | None,
    ) -> dict[str, Any]:
        return self._command_envelope(
            command, arguments,
            f"idem.{uuid.uuid4().hex}" if idempotency_key is None else idempotency_key,
            f"req.{uuid.uuid4().hex}" if request_id is None else request_id,
            self._action_seq + 1, world_id,
        )

    def _send_prepared_envelope(self, envelope: dict[str, Any], *, retries: int) -> CommandResult:
        # Preserve the exact envelope even if an injected HTTP transport mutates
        # its input before a retry. No sequence or identifier is allocated here.
        wire = json.dumps(envelope, allow_nan=False)
        return self._send_envelope(
            lambda: json.loads(wire), envelope["idempotency_key"], envelope["request_id"],
            envelope["client_action_sequence"], retries=retries, prepared=True,
        )

    def _send_envelope(
        self, body_factory: Callable[[], dict[str, Any]], key: str, req_id: str, action_seq: int,
        *, retries: int, prepared: bool = False, outbox_token: str | None = None,
    ) -> CommandResult:
        # An outbox dispatch uses the same identity that was just verified against the record.
        token = self._tokens.reveal() if outbox_token is None else outbox_token
        last_timeout: Exception | None = None
        payload: dict[str, Any] = {}
        max_attempts = max(1, retries + 1)
        resync_left = 1 if retries > 0 else 0
        for attempt in range(max_attempts):
            try:
                body = body_factory()
                extra: dict[str, str] = {}
                if self.seal:
                    extra["X-Noema-Seal"] = self.seal
                if self._admin_token:
                    extra["X-Noema-Admin-Token"] = self._admin_token
                payload = {}
                if outbox_token is not None:
                    # A TypeError after delivery must never trigger a second HTTP call.
                    payload = self._http("POST", self.command_url, body, token, **({"headers": extra} if extra else {}))
                elif prepared:
                    payload = self._http("POST", self.command_url, body, token, headers=extra)
                else:
                    payload = call_http(self._http, "POST", self.command_url, body, token, extra)
                last_timeout = None
                if payload_is_resync(payload) and resync_left > 0 and attempt + 1 < max_attempts:
                    resync_left -= 1
                    time.sleep(retry_delay_seconds(attempt))
                    continue
                status_hint = payload.get("_http_status") if isinstance(payload, dict) else None
                failure_hint = classify(payload, status_hint if isinstance(status_hint, int) else None)
                if (
                    not payload.get("ok")
                    and failure_hint in {FailureClass.RATE_LIMITED, FailureClass.STORE_UNAVAILABLE}
                    and attempt + 1 < max_attempts
                ):
                    time.sleep(
                        retry_delay_seconds(
                            attempt,
                            retry_after_ms=extract_retry_after_ms(payload),
                        )
                    )
                    continue
                break
            except (TimeoutError, urllib.error.URLError, ConnectionError, OSError) as exc:
                payload = {}
                last_timeout = exc
                if attempt + 1 < max_attempts:
                    time.sleep(retry_delay_seconds(attempt))
                    continue
        if last_timeout is not None and not payload:
            return CommandResult(
                ok=False,
                observation=None,
                error={"code": "RETRYABLE_TRANSPORT", "message": "transport failed"},
                settled=None,
                http_status=None,
                failure=FailureClass.RETRYABLE_TRANSPORT,
                idempotency_key=key,
                request_id=req_id,
            )
        http_status = payload.get("_http_status") if isinstance(payload, dict) else None
        failure = classify(payload, http_status if isinstance(http_status, int) else None)
        result = CommandResult(
            ok=bool(payload.get("ok")),
            observation=payload.get("observation") if isinstance(payload.get("observation"), dict) else None,
            error=payload.get("error") if isinstance(payload.get("error"), dict) else None,
            settled=payload.get("settled") if isinstance(payload.get("settled"), bool) else None,
            http_status=http_status if isinstance(http_status, int) else None,
            failure=None if payload.get("ok") else (failure or FailureClass.ACTION_REJECTED),
            idempotency_key=key,
            request_id=req_id,
            world_status=payload.get("world_status") if isinstance(payload.get("world_status"), str) else None,
            raw=payload,
        )
        if should_advance_action_sequence(result):
            self._action_seq = max(self._action_seq, action_seq)
        return result

    def close(self) -> None:
        return
