"""Locally persisted HTTP command envelopes."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

_MAX_RECORD_BYTES = 256 * 1024
_MAX_ARGUMENT_DEPTH = 32


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate prepared action field")
        result[key] = value
    return result


def _reject_constant(_value: str) -> None:
    raise ValueError("prepared action requires finite JSON")


def _name(value: Any, limit: int = 256) -> bool:
    return (
        isinstance(value, str) and 0 < len(value) <= limit and value == value.strip()
        and all(ord(char) >= 32 and not 127 <= ord(char) <= 159 for char in value)
    )


def _check_depth(arguments: dict) -> None:
    stack = [(arguments, 0)]
    while stack:
        item, depth = stack.pop()
        if depth > _MAX_ARGUMENT_DEPTH:
            raise ValueError("prepared action arguments are nested too deeply")
        if isinstance(item, dict):
            stack.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            stack.extend((child, depth + 1) for child in item)


@dataclass(frozen=True)
class PreparedHttpAction:
    """An immutable local outbox record that must be kept as trusted application data.

    Credentials and seal headers come from the current client at send time.
    The envelope can contain private action arguments.
    """

    _json: str = field(repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self._json, str) or len(self._json) > _MAX_RECORD_BYTES or len(self._json.encode()) > _MAX_RECORD_BYTES:
            raise ValueError("invalid prepared action record size or type")
        try:
            data = json.loads(self._json, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
        except RecursionError as error:
            raise ValueError("prepared action arguments are nested too deeply") from error
        if not isinstance(data, dict) or set(data) != {"version", "url", "player_id", "controller_id", "envelope"}:
            raise ValueError("invalid prepared action record")
        if type(data["version"]) is not int or data["version"] != 1:
            raise ValueError("unsupported prepared action version")
        if not _name(data["url"], 4096) or not all(_name(data[key]) for key in ("player_id", "controller_id")):
            raise ValueError("invalid prepared action scope")
        url = urlparse(data["url"])
        if url.scheme not in {"http", "https"} or not url.hostname or not url.path or any(
            part is not None for part in (url.username, url.password)
        ) or url.params or url.query or url.fragment:
            raise ValueError("invalid prepared action endpoint")
        envelope = data["envelope"]
        fields = {"request_id", "idempotency_key", "command", "arguments", "client_action_sequence", "client", "world_id"}
        if not isinstance(envelope, dict) or set(envelope) != fields:
            raise ValueError("invalid prepared action envelope")
        if not all(_name(envelope[key]) for key in ("request_id", "idempotency_key", "command", "world_id")):
            raise ValueError("invalid prepared action identifiers")
        sequence = envelope["client_action_sequence"]
        client = envelope["client"]
        if (
            type(sequence) is not int or not 1 <= sequence <= (1 << 53) - 1
            or not isinstance(envelope["arguments"], dict)
            or not isinstance(client, dict)
            or set(client) != {"type", "runtime", "client_version", "client_action_sequence"}
            or client["type"] != "agent"
            or not _name(client["runtime"])
            or not _name(client["client_version"])
            or type(client["client_action_sequence"]) is not int
            or client["client_action_sequence"] != sequence
        ):
            raise ValueError("invalid prepared action client metadata")
        _check_depth(envelope["arguments"])
        # Reject float overflow on restore, and preserve mapping order for the
        # default HTTP transport's JSON encoding across the round trip.
        encoded = json.dumps(data, allow_nan=False)
        if len(encoded) > _MAX_RECORD_BYTES:
            raise ValueError("prepared action record exceeds its byte limit")
        object.__setattr__(self, "_json", encoded)

    def to_json(self) -> str:
        """Return the versioned record for a local durable outbox."""
        return self._json

    @classmethod
    def from_json(cls, value: str) -> PreparedHttpAction:
        """Restore a record written by this SDK."""
        return cls(value)

    def _record(self) -> dict[str, Any]:
        return json.loads(self._json)
