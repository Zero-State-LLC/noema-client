import pytest

from noema_client.errors import NoemaProtocolError
from noema_client.observations import prepare_context, to_observation
from noema_client.policy import ClientPolicy


def payload(**changes):
    return dict(
        identity_schema="noema.observation-identity/1",
        world_id="world.one",
        genesis_id="genesis.one",
        player_id="player.one",
        controller_id="controller.one",
        profile="hosted",
        protocol="agent-protocol/v1",
        cycle=2,
        sequence=3,
        world_name="Orin",
        **changes,
    )


def test_identity_metadata_and_canonical_context():
    obs = to_observation(payload())
    assert obs.identity.world_id == "world.one"
    assert obs.world == "Orin"
    canonical = prepare_context(obs, [], ClientPolicy())["canonical"]
    assert canonical["world"] == canonical["world_id"] == obs.identity.world_id
    assert canonical["world_name"] == "Orin"
    assert canonical["genesis_id"] == obs.identity.genesis_id
    assert not hasattr(obs.identity, "authenticated")


@pytest.mark.parametrize(
    "field,value",
    [
        ("cycle", True),
        ("sequence", -1),
        ("genesis_id", " bad"),
        ("world_id", ""),
        ("controller_id", "x\n"),
        ("identity_schema", "future"),
        ("profile", "offline"),
        ("protocol", "v2"),
    ],
)
def test_invalid_identity_rejected(field, value):
    data = payload()
    data[field] = value
    with pytest.raises(NoemaProtocolError):
        to_observation(data)


def test_conflicting_alias_rejected():
    with pytest.raises(NoemaProtocolError):
        to_observation(payload(world="other"))


def test_legacy_compatible():
    obs = to_observation({"world": "Orin", "player_id": "old"})
    assert obs.identity is None
    assert prepare_context(obs, [], ClientPolicy())["canonical"]["world"] == "Orin"


@pytest.mark.parametrize(
    "field",
    ["world_id", "genesis_id", "player_id", "controller_id", "profile", "protocol", "cycle", "sequence"],
)
def test_incomplete_extension_rejected(field):
    data = payload()
    del data[field]
    with pytest.raises(NoemaProtocolError):
        to_observation(data)


@pytest.mark.parametrize("value", ["x" * 257, "x\x7f", "x\x85", "x\u2003"])
def test_identifier_bounds_and_controls(value):
    data = payload()
    data["genesis_id"] = value
    with pytest.raises(NoemaProtocolError):
        to_observation(data)


def test_revision_and_consistent_aliases_are_preserved():
    data = payload(world="world.one", self="player.one", revision=4)
    obs = to_observation(data)
    assert obs.identity.revision == 4
    assert obs.raw == data
    assert prepare_context(obs, [], ClientPolicy())["canonical"]["revision"] == 4


def test_authenticated_identity_and_typed_error_exports():
    from noema_client import (
        AuthenticatedIdentity,
        NoemaError,
        ObservationIdentity,
        ObservationIdentityError,
    )

    assert AuthenticatedIdentity is ObservationIdentity
    assert issubclass(ObservationIdentityError, NoemaProtocolError)
    assert issubclass(ObservationIdentityError, NoemaError)

    obs = to_observation(payload(revision=0))
    assert isinstance(obs.identity, AuthenticatedIdentity)
    assert obs.identity.revision == 0

    bad_schema = payload()
    bad_schema["identity_schema"] = "noema.observation-identity/99"
    with pytest.raises(ObservationIdentityError) as exc_info:
        to_observation(bad_schema)
    assert exc_info.value.code == "OBSERVATION_IDENTITY_UNSUPPORTED"


@pytest.mark.parametrize("alias", ["world", "self", "self_id"])
def test_all_conflicting_identity_aliases_raise_typed_error(alias):
    from noema_client import ObservationIdentityError

    with pytest.raises(ObservationIdentityError) as exc_info:
        to_observation(payload(**{alias: "conflicting.value"}))
    assert exc_info.value.code == "OBSERVATION_IDENTITY_MISMATCH"


@pytest.mark.parametrize("bad_revision", [True, False, -1, None, "4", 1.5])
def test_invalid_revision_rejected_with_typed_error(bad_revision):
    from noema_client import ObservationIdentityError

    with pytest.raises(ObservationIdentityError) as exc_info:
        to_observation(payload(revision=bad_revision))
    assert exc_info.value.code == "OBSERVATION_IDENTITY_INVALID"


def test_legacy_boolean_snapshot_coordinates_not_coerced_to_int():
    obs = to_observation(
        {"world_name": "Legacy", "cycle": True, "sequence": False, "signaling_quality": True}
    )
    assert obs.identity is None
    assert obs.cycle is None
    assert obs.sequence is None
    assert obs.signaling_quality is None


@pytest.mark.parametrize("bad_payload", [["not", "a", "dict"], "plain string", 42])
def test_non_dict_observation_payload_raises_protocol_error(bad_payload):
    with pytest.raises(NoemaProtocolError) as exc_info:
        to_observation(bad_payload)  # type: ignore[arg-type]
    assert exc_info.value.code == "PROTOCOL_MISMATCH"
