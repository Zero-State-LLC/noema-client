"""Candidate observation identity syntax. Parsing never authenticates a payload."""

from __future__ import annotations

import unicodedata
from typing import Any

from noema_client.errors import FailureClass, ObservationIdentityError
from noema_client.types import ObservationIdentity


def identity_error(code: str, message: str) -> ObservationIdentityError:
    return ObservationIdentityError(code, message, failure=FailureClass.PROTOCOL)


def parse_identity(data: dict[str, Any]) -> ObservationIdentity | None:
    # player_id, world_id and protocol also occur in legacy observations. The
    # version marker alone opts into this additive, all-or-nothing contract.
    if "identity_schema" not in data:
        return None
    if data["identity_schema"] != "noema.observation-identity/1":
        raise identity_error("OBSERVATION_IDENTITY_UNSUPPORTED", "unsupported observation identity schema")
    for key in ("world_id", "genesis_id", "player_id", "controller_id"):
        value = data.get(key)
        if (
            not isinstance(value, str)
            or not 1 <= len(value) <= 256
            or value != value.strip()
            or any(unicodedata.category(c) == "Cc" for c in value)
        ):
            raise identity_error("OBSERVATION_IDENTITY_INVALID", f"invalid identity field {key}")
    if data.get("profile") != "hosted" or data.get("protocol") != "agent-protocol/v1":
        raise identity_error("OBSERVATION_IDENTITY_UNSUPPORTED", "unsupported identity profile or protocol")
    for key in ("cycle", "sequence", "revision"):
        if key == "revision" and key not in data:
            continue
        if type(data.get(key)) is not int or data[key] < 0:
            raise identity_error("OBSERVATION_IDENTITY_INVALID", f"invalid snapshot field {key}")
    for alias, canonical in (("world", "world_id"), ("self", "player_id"), ("self_id", "player_id")):
        if alias in data and data[alias] != data[canonical]:
            raise identity_error("OBSERVATION_IDENTITY_MISMATCH", f"conflicting identity alias {alias}")
    return ObservationIdentity(
        **{
            key: data[key]
            for key in (
                "identity_schema",
                "world_id",
                "genesis_id",
                "player_id",
                "controller_id",
                "profile",
                "protocol",
                "cycle",
                "sequence",
            )
        },
        revision=data.get("revision"),
    )
