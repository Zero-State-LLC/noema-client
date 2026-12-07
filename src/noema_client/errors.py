"""Client-local failures. Not world authority.

Adapted from Zero-State-LLC/Noema src/noema/harness/errors.py.
"""

from __future__ import annotations

from enum import Enum


class FailureClass(str, Enum):
    RETRYABLE_TRANSPORT = "RETRYABLE_TRANSPORT"
    RATE_LIMITED = "RATE_LIMITED"
    STORE_UNAVAILABLE = "STORE_UNAVAILABLE"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    WORLD_NOT_READY = "WORLD_NOT_READY"
    WORLD_PAUSED = "WORLD_PAUSED"
    WORLD_INCIDENT = "WORLD_INCIDENT"
    PLAYER_UNAVAILABLE = "PLAYER_UNAVAILABLE"
    WORLD_FORBIDDEN = "WORLD_FORBIDDEN"
    ACTION_REJECTED = "ACTION_REJECTED"
    INVALID_PROPOSAL = "INVALID_PROPOSAL"
    SETTLEMENT_FAILURE = "SETTLEMENT_FAILURE"
    SETTLEMENT_RESYNC = "SETTLEMENT_RESYNC"
    COMMAND_RECEIPT_MISSING = "COMMAND_RECEIPT_MISSING"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    PROTOCOL = "PROTOCOL"
    SEAL = "SEAL"


_RETRYABLE_FAILURES = frozenset(
    {
        FailureClass.RETRYABLE_TRANSPORT,
        FailureClass.RATE_LIMITED,
        FailureClass.STORE_UNAVAILABLE,
        FailureClass.SETTLEMENT_RESYNC,
    }
)


class NoemaError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        failure: FailureClass | None = None,
        retry_after: int | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.retryable = retryable
        self.failure = failure
        self.retry_after = retry_after
        super().__init__(message)

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.code})"

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


class NoemaAuthError(NoemaError):
    pass


class NoemaProtocolError(NoemaError):
    pass


class ObservationIdentityError(NoemaProtocolError):
    """Typed failure for missing, malformed, unsupported, or conflicting observation identity."""


class NoemaWorldPaused(NoemaError):
    pass


class NoemaWorldIncident(NoemaError):
    pass


class NoemaActionRejected(NoemaError):
    pass


class NoemaTransportError(NoemaError):
    pass


class NoemaSealError(NoemaError):
    pass


def raise_for_failure(failure: FailureClass | None, code: str, message: str) -> None:
    if failure is None:
        return
    mapping = {
        FailureClass.AUTH_REQUIRED: NoemaAuthError,
        FailureClass.WORLD_PAUSED: NoemaWorldPaused,
        FailureClass.WORLD_INCIDENT: NoemaWorldIncident,
        FailureClass.PLAYER_UNAVAILABLE: NoemaActionRejected,
        FailureClass.WORLD_FORBIDDEN: NoemaActionRejected,
        FailureClass.ACTION_REJECTED: NoemaActionRejected,
        FailureClass.INVALID_PROPOSAL: NoemaActionRejected,
        FailureClass.RETRYABLE_TRANSPORT: NoemaTransportError,
        FailureClass.RATE_LIMITED: NoemaTransportError,
        FailureClass.STORE_UNAVAILABLE: NoemaTransportError,
        FailureClass.PROTOCOL: NoemaProtocolError,
        FailureClass.SEAL: NoemaSealError,
        FailureClass.WORLD_NOT_READY: NoemaError,
        FailureClass.SETTLEMENT_FAILURE: NoemaActionRejected,
        FailureClass.SETTLEMENT_RESYNC: NoemaTransportError,
        FailureClass.COMMAND_RECEIPT_MISSING: NoemaActionRejected,
        FailureClass.IDEMPOTENCY_CONFLICT: NoemaActionRejected,
    }
    cls = mapping.get(failure, NoemaError)
    raise cls(code, message, retryable=failure in _RETRYABLE_FAILURES, failure=failure)
