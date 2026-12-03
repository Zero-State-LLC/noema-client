from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import examples.custom_http_ws_reference as ref_mod
from examples.custom_http_ws_reference import assert_zero_secrets, emit_psr1_enrollment_receipt
from noema_client import __version__

_SIBLING_SPECS_CHECKER = (
    Path(__file__).resolve().parents[2] / "Noema-Specs" / "tools" / "check_psr1_readiness.py"
)
_LEGACY_SPECS_CHECKER = Path("/home/myslef/projects/noema-suite/Noema-Specs/tools/check_psr1_readiness.py")
SPECS_CHECKER = _SIBLING_SPECS_CHECKER if _SIBLING_SPECS_CHECKER.is_file() else _LEGACY_SPECS_CHECKER

SAMPLE_PROBE: dict[str, Any] = {
    "origin": "https://noema.guru",
    "worker_version_id": "43ac5b4e-134b-4857-932c-b9090b4b673d",
    "world_id": "world.perihelion-reach-3",
    "official_client": f"noema-client=={__version__}",
    "ready": True,
}


def test_emit_psr1_enrollment_receipt_defaults_and_zero_secrets() -> None:
    receipt = emit_psr1_enrollment_receipt(
        operator_org="external-lab",
        origin="https://noema.guru",
        probe=SAMPLE_PROBE,
    )
    assert receipt["receipt_type"] == "psr1_tier3_enrollment"
    assert receipt["operator_tier"] == 3
    assert receipt["operator_org"] == "external-lab"
    assert receipt["server_origin"] == "https://noema.guru"
    assert receipt["worker_version_id"] == "43ac5b4e-134b-4857-932c-b9090b4b673d"
    assert receipt["world_id"] == "world.perihelion-reach-3"
    assert receipt["client_version"] == __version__
    assert receipt["client_package"] == f"noema-client=={__version__}"
    assert receipt["enrollment_route"] == "device-code:/connect"
    assert receipt["integration_style"] == "custom-http-ws"
    assert receipt["first_observe_ok"] is True
    assert receipt["approver_amr"] == "admin_session"
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", receipt["binding_digest"])
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", receipt["recorded_at"])

    assert_zero_secrets(receipt)
    serialized = json.dumps(receipt, sort_keys=True)
    for forbidden in ("Bearer ", "nma_", "eyJ", "access_token", "device_code", "Authorization"):
        assert forbidden not in serialized


def test_emit_psr1_enrollment_receipt_uses_probe_server_without_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str]] = []

    def fake_fetch(origin: str, path: str, timeout: float = 10.0) -> dict[str, Any]:
        calls.append((origin, path))
        if path == "/version":
            return {
                "worker_version_id": "43ac5b4e-134b-4857-932c-b9090b4b673d",
                "world_id": "world.perihelion-reach-3",
                "official_client": f"noema-client=={__version__}",
            }
        if path == "/ready":
            return {"ready": True}
        raise AssertionError(f"unexpected path: {path}")

    monkeypatch.setattr(ref_mod, "fetch_json_no_redirect", fake_fetch)

    digest_hex = "A" * 64
    receipt = emit_psr1_enrollment_receipt(
        operator_org="external-lab-2",
        origin="https://noema.guru/",
        client_version=f"noema-client=={__version__}",
        approver_amr="admin_session",
        binding_digest=digest_hex,
        controller_id="ctrl-ext-01",
        player_id="player.ext01",
        decision_context_hash="b" * 64,
    )
    assert calls == [("https://noema.guru", "/version"), ("https://noema.guru", "/ready")]
    assert receipt["server_origin"] == "https://noema.guru"
    assert receipt["client_version"] == __version__
    assert receipt["client_package"] == f"noema-client=={__version__}"
    assert receipt["binding_digest"] == f"sha256:{'a' * 64}"
    assert receipt["controller_id"] == "ctrl-ext-01"
    assert receipt["player_id"] == "player.ext01"
    assert receipt["decision_context_hash"] == f"sha256:{'b' * 64}"


@pytest.mark.parametrize(
    "secret_value",
    [
        "nma_live_supersecret123456",
        "Bearer super-secret-token-value",
        "Authorization: Bearer another-secret",
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJjdHJsLTEifQ.signaturepart",
        "sk-1234567890abcdef1234567890",
        "ghp_1234567890abcdef1234567890",
        "token_hash=deadbeef1234",
        "connect_code=ABCD-1234",
        "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----",
        "operator@private-corp.org",
    ],
)
@pytest.mark.parametrize("field_name", ["operator_org", "approver_amr", "controller_id", "player_id"])
def test_emit_psr1_enrollment_receipt_rejects_secret_values_fail_closed(
    field_name: str, secret_value: str
) -> None:
    kwargs: dict[str, Any] = {
        "operator_org": "external-lab",
        "origin": "https://noema.guru",
        "probe": SAMPLE_PROBE,
    }
    kwargs[field_name] = secret_value
    with pytest.raises(ValueError) as exc_info:
        emit_psr1_enrollment_receipt(**kwargs)
    assert secret_value not in str(exc_info.value)


@pytest.mark.parametrize(
    "secret_digest",
    [
        "nma_live_supersecret123456",
        "Bearer token-value",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig",
        "not-a-sha256-digest",
    ],
)
def test_emit_psr1_enrollment_receipt_rejects_secret_or_invalid_binding_digest(secret_digest: str) -> None:
    with pytest.raises(ValueError) as exc_info:
        emit_psr1_enrollment_receipt(
            operator_org="external-lab",
            origin="https://noema.guru",
            binding_digest=secret_digest,
            probe=SAMPLE_PROBE,
        )
    assert secret_digest not in str(exc_info.value)


@pytest.mark.parametrize(
    ("secret_key", "secret_val"),
    [
        ("access_token", "opaque-value"),
        ("bearer_token", "Bearer abc123"),
        ("authorization", "Bearer abc123"),
        ("client_secret", "top-secret"),
        ("jwt", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig"),
        ("api_key", "key-12345"),
        ("device_code", "dev-123"),
        ("credential", {"token": "nma_live_abc"}),
        ("extra_note", "nma_live_leaked_in_extra"),
        ("extra_header", "Bearer leaked_in_extra"),
    ],
)
def test_emit_psr1_enrollment_receipt_rejects_secret_kwargs_and_probe_keys(
    secret_key: str, secret_val: Any
) -> None:
    with pytest.raises(ValueError) as exc_info:
        emit_psr1_enrollment_receipt(
            operator_org="external-lab",
            origin="https://noema.guru",
            probe=SAMPLE_PROBE,
            **{secret_key: secret_val},
        )
    if isinstance(secret_val, str):
        assert secret_val not in str(exc_info.value)

    tainted_probe = {**SAMPLE_PROBE, secret_key: secret_val}
    with pytest.raises(ValueError):
        emit_psr1_enrollment_receipt(
            operator_org="external-lab",
            origin="https://noema.guru",
            probe=tainted_probe,
        )


def test_emit_psr1_enrollment_receipt_rejects_bad_origin_and_missing_probe_fields() -> None:
    with pytest.raises(ValueError, match="credentials"):
        emit_psr1_enrollment_receipt(
            operator_org="external-lab",
            origin="https://user:pass@noema.guru",
            probe=SAMPLE_PROBE,
        )

    with pytest.raises(ValueError, match="worker_version_id"):
        emit_psr1_enrollment_receipt(
            operator_org="external-lab",
            origin="https://noema.guru",
            probe={"world_id": "world.perihelion-reach-3"},
        )

    with pytest.raises(ValueError, match="world_id"):
        emit_psr1_enrollment_receipt(
            operator_org="external-lab",
            origin="https://noema.guru",
            probe={"worker_version_id": "v1"},
        )

    with pytest.raises(ValueError, match="Unsupported enrollment receipt field"):
        emit_psr1_enrollment_receipt(
            operator_org="external-lab",
            origin="https://noema.guru",
            probe=SAMPLE_PROBE,
            unknown_field="value",
        )


def test_emitted_receipt_cross_validates_with_specs_checker(tmp_path: Path) -> None:
    if not SPECS_CHECKER.is_file():
        pytest.skip("Noema-Specs sibling repo not present")

    receipt = emit_psr1_enrollment_receipt(
        operator_org="external-lab",
        origin="https://noema.guru",
        controller_id="ctrl-ext-01",
        player_id="player.ext01",
        decision_context_hash="c" * 64,
        probe=SAMPLE_PROBE,
    )
    receipt_path = tmp_path / "psr1_tier3_enrollment.json"
    receipt_path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, str(SPECS_CHECKER), "--enrollment", str(receipt_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        assert "[PASS] #421 (enrollment)" in proc.stdout
        return

    # If the sibling Specs repo still pins a legacy client_package in validate_locked_contracts.py,
    # assert that pin mismatch is the SOLE finding and verify exit 0 when matching that pin.
    legacy_match = re.search(
        r"\[FAIL\] #421 \(enrollment\): client_package must be 'noema-client==([0-9]+\.[0-9]+\.[0-9]+)'\s*$",
        proc.stdout,
        re.MULTILINE,
    )
    assert legacy_match is not None, f"Unexpected check_psr1_readiness.py failure:\n{proc.stdout}\n{proc.stderr}"

    pinned_receipt = emit_psr1_enrollment_receipt(
        operator_org="external-lab",
        origin="https://noema.guru",
        client_version=legacy_match.group(1),
        controller_id="ctrl-ext-01",
        player_id="player.ext01",
        decision_context_hash="c" * 64,
        probe=SAMPLE_PROBE,
    )
    pinned_path = tmp_path / "psr1_tier3_enrollment_pinned.json"
    pinned_path.write_text(json.dumps(pinned_receipt, indent=2), encoding="utf-8")
    pinned_proc = subprocess.run(
        [sys.executable, str(SPECS_CHECKER), "--enrollment", str(pinned_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert pinned_proc.returncode == 0, f"{pinned_proc.stdout}\n{pinned_proc.stderr}"
    assert "[PASS] #421 (enrollment)" in pinned_proc.stdout
