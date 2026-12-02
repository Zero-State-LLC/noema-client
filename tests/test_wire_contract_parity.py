"""Bidirectional wire-contract parity checks against tests/fixtures/wire-contract.json.

The Worker half lives in Zero-State-LLC/Noema
`workers/noema/test/fixtures/wire-contract.json` and `wire-contract.test.ts`.
This client half ensures every structured affordance argument key and every
observation / hosted-identity field emitted by the Worker is preserved by
`ARGUMENT_KEYS`, `to_observation()`, and `prepare_context()`.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from noema_client import AuthenticatedIdentity, ObservationIdentity
from noema_client.affordances import (
    ARGUMENT_KEYS,
    arguments_from_affordance,
    parse_affordances,
    proposal_from_affordance,
)
from noema_client.observations import prepare_context, to_observation
from noema_client.policy import ClientPolicy

WIRE_CONTRACT_PATH = Path(__file__).parent / "fixtures" / "wire-contract.json"
WIRE_CONTRACT = json.loads(WIRE_CONTRACT_PATH.read_text(encoding="utf-8"))

# Structured affordance keys handled outside ARGUMENT_KEYS by design:
# - target_id: extracted to ActionProposal.target_id and Affordance.target_id.
# - target_label: display-only label preserved on Affordance.raw for local entity
#   resolution; never copied as a wire command argument (RFC-0120).
NON_ARGUMENT_AFFORDANCE_KEYS = frozenset({"target_id", "target_label"})

# Wire observation keys mapped to differently named attributes / context slots.
OBSERVATION_ATTR_RENAMES = {
    "budgets": "resources",
    "consequence": "last_consequence",
    "player_id": "self_id",
    "world_name": "world",
}

CANONICAL_KEY_RENAMES = {
    "budgets": "resources",
    "consequence": "last_consequence",
    "player_id": "self",
    "world_name": "world_name",
}


def _sample_observation_payload(*, include_open_contracts: bool = True) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "identity_schema": "noema.observation-identity/1",
        "world_id": "world.wire-contract",
        "genesis_id": "genesis.wire-contract",
        "player_id": "player.wire-contract",
        "controller_id": "ctrl.wire-contract",
        "profile": "hosted",
        "protocol": "agent-protocol/v1",
        "cycle": 12,
        "sequence": 44,
        "revision": 7,
    }
    for key in WIRE_CONTRACT["observation_top_level_keys"]:
        if key in payload:
            continue
        if key == "open_contracts" and not include_open_contracts:
            continue
        if key == "in_world":
            payload[key] = True
        elif key in {
            "cascading_risk",
            "compositionality",
            "path_dependence_index",
            "protocol_strength",
            "signaling_quality",
        }:
            payload[key] = 0.75
        elif key == "pressure":
            payload[key] = "elevated"
        elif key == "world_name":
            payload[key] = "Wire Contract Chamber"
        elif key == "consequence":
            payload[key] = "Settled parity check."
        elif key in {
            "active_norms",
            "budgets",
            "equipment",
            "historical_context",
            "location",
            "reputation_summary",
            "situation",
        }:
            payload[key] = {f"field_{key}": 1}
        elif key == "affordances":
            payload[key] = [
                {
                    "action": "HARVEST",
                    "operation": "HARVEST",
                    "verb": "COMMIT",
                    "available": True,
                    "target_id": "entity.salvage-cache",
                    "target_label": "salvage-cache",
                }
            ]
        elif key == "messages":
            payload[key] = [{"from": "player.ally", "text": "Wire parity message."}]
        elif key.endswith("_lines") or key == "available_actions":
            payload[key] = [f"entry_{key}"]
        else:
            payload[key] = [{"id": f"item_{key}"}]
    return payload


def test_wire_contract_fixture_shape_and_consistency():
    assert WIRE_CONTRACT["schema_version"] == "noema-wire-contract/0.3.2"
    for section in (
        "observation_top_level_keys",
        "hosted_identity_keys",
        "affordance_keys",
        "affordance_structured_argument_keys",
    ):
        entries = WIRE_CONTRACT[section]
        assert isinstance(entries, list) and entries, f"empty or missing {section}"
        assert len(entries) == len(set(entries)), f"duplicate entries in {section}"
    assert set(WIRE_CONTRACT["affordance_structured_argument_keys"]) <= set(
        WIRE_CONTRACT["affordance_keys"]
    )


def test_every_wire_affordance_argument_key_is_supported():
    argument_keys = set(ARGUMENT_KEYS)
    expected_in_argument_keys = (
        set(WIRE_CONTRACT["affordance_structured_argument_keys"]) - NON_ARGUMENT_AFFORDANCE_KEYS
    )
    missing = sorted(expected_in_argument_keys - argument_keys)
    assert not missing, f"wire-contract affordance argument keys missing from ARGUMENT_KEYS: {missing}"

    # Verify every key in expected_in_argument_keys is actually copied by arguments_from_affordance.
    synthetic_row: dict[str, Any] = {
        "action": "COMMIT",
        "operation": "ORG_MEMBER_REMOVE",
        "available": True,
        "target_id": "entity.target",
        "target_label": "target-display-label",
    }
    for key in sorted(expected_in_argument_keys):
        synthetic_row.setdefault(key, f"val_{key}")

    copied = arguments_from_affordance(synthetic_row)
    for key in sorted(expected_in_argument_keys):
        assert copied.get(key) == synthetic_row[key], f"arguments_from_affordance dropped {key}"
    assert "target_label" not in copied

    proposal = proposal_from_affordance(synthetic_row)
    assert proposal is not None
    assert proposal.target_id == "entity.target"
    assert "target_label" not in proposal.arguments

    parsed = parse_affordances([synthetic_row])
    assert len(parsed) == 1
    assert parsed[0].target_id == "entity.target"
    assert parsed[0].raw["target_label"] == "target-display-label"


def test_every_wire_observation_and_identity_field_is_preserved():
    payload = _sample_observation_payload(include_open_contracts=True)
    obs = to_observation(payload)
    ctx = prepare_context(obs, [], ClientPolicy())
    canonical = ctx["canonical"]

    assert obs.identity is not None
    assert isinstance(obs.identity, ObservationIdentity)
    assert isinstance(obs.identity, AuthenticatedIdentity)

    for key in WIRE_CONTRACT["hosted_identity_keys"]:
        assert getattr(obs.identity, key) == payload[key], f"identity lost {key}"
        assert canonical[key] == payload[key], f"prepare_context canonical lost identity key {key}"

    assert canonical["world"] == payload["world_id"]
    assert canonical["world_name"] == payload["world_name"]
    assert canonical["open_contracts_observed"] is True

    for key in WIRE_CONTRACT["observation_top_level_keys"]:
        attr = OBSERVATION_ATTR_RENAMES.get(key, key)
        actual_attr = getattr(obs, attr)
        if key == "affordances":
            assert len(actual_attr) == 1
            assert actual_attr[0].raw == payload["affordances"][0]
            assert canonical["affordances"] == payload["affordances"]
        elif key == "messages":
            assert actual_attr == payload["messages"]
            assert "Wire parity message." in obs.world_text
            assert "Wire parity message." in ctx["world_text"]
            # Untrusted player messages stay out of canonical policy context.
            assert "messages" not in canonical
        else:
            assert actual_attr == payload[key], f"to_observation() lost {key} (attr {attr})"
            canonical_key = CANONICAL_KEY_RENAMES.get(key, key)
            assert canonical[canonical_key] == payload[key], (
                f"prepare_context() lost {key} (canonical.{canonical_key})"
            )


def test_wire_observation_open_contracts_absence_vs_explicit_empty():
    absent_payload = _sample_observation_payload(include_open_contracts=False)
    absent_ctx = prepare_context(to_observation(absent_payload), [], ClientPolicy())["canonical"]
    assert "open_contracts" not in absent_ctx
    assert "open_contracts_observed" not in absent_ctx

    empty_payload = _sample_observation_payload(include_open_contracts=False)
    empty_payload["open_contracts"] = []
    empty_ctx = prepare_context(to_observation(empty_payload), [], ClientPolicy())["canonical"]
    assert empty_ctx["open_contracts"] == []
    assert empty_ctx["open_contracts_observed"] is True


def test_worker_contract_drift_workflow_pins_commit_and_covers_wire_contract():
    repo_root = Path(__file__).resolve().parents[1]
    workflow_path = repo_root / ".github" / "workflows" / "worker-contract-drift.yml"
    text = workflow_path.read_text(encoding="utf-8")

    # Trigger paths must cover wire-contract.json and test_wire_contract_parity.py.
    paths_match = re.search(r"pull_request:\s*\n\s*paths:\s*\n((?:\s*-\s*.*\n)+)", text)
    assert paths_match is not None, "worker-contract-drift.yml missing pull_request.paths filter"
    paths_block = paths_match.group(1)
    assert "tests/fixtures/wire-contract.json" in paths_block
    assert "tests/test_wire_contract_parity.py" in paths_block
    assert "tests/fixtures/worker_affordance_cmds.json" in paths_block

    # Job steps must compare wire-contract.json and run test_wire_contract_parity.py.
    steps_index = text.index("steps:")
    steps_block = text[steps_index:]
    assert "tests/fixtures/wire-contract.json" in steps_block
    assert "tests/test_wire_contract_parity.py" in steps_block

    # Workflow must pin a 40-char Worker commit SHA, never moving `main` HEAD.
    pin_match = re.search(r'PINNED_WORKER_COMMIT:\s*"?([0-9a-f]{40})"?', text)
    assert pin_match is not None, "worker-contract-drift.yml must pin a 40-char Worker commit SHA"
    assert 'origin "${PINNED_WORKER_COMMIT}"' in steps_block
    assert "git clone" not in steps_block
    assert "origin/main" not in steps_block


def test_check_worker_contract_script_verifies_wire_contract_and_detects_drift(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    script_path = repo_root / "scripts" / "check_worker_contract.py"
    cmds_fixture = repo_root / "tests" / "fixtures" / "worker_affordance_cmds.json"
    wire_fixture = repo_root / "tests" / "fixtures" / "wire-contract.json"

    cmds_doc = json.loads(cmds_fixture.read_text(encoding="utf-8"))
    templates = [c["template"] for c in cmds_doc["parsed"]] + list(cmds_doc["structured_only"])

    fake_noema = tmp_path / "noema"
    actions_ts = fake_noema / "workers" / "noema" / "src" / "actions.ts"
    actions_ts.parent.mkdir(parents=True, exist_ok=True)
    actions_ts.write_text(
        "\n".join(f"  {{ cmd: `{tpl}` }}," for tpl in templates) + "\n",
        encoding="utf-8",
    )

    worker_wire = fake_noema / "workers" / "noema" / "test" / "fixtures" / "wire-contract.json"
    worker_wire.parent.mkdir(parents=True, exist_ok=True)
    worker_wire.write_text(wire_fixture.read_text(encoding="utf-8"), encoding="utf-8")

    ok_proc = subprocess.run(
        [
            sys.executable,
            str(script_path),
            "--noema",
            str(fake_noema),
            "--fixture",
            str(cmds_fixture),
            "--wire-contract",
            str(wire_fixture),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok_proc.returncode == 0, ok_proc.stdout + ok_proc.stderr

    # Introduce wire-contract drift and confirm the script exits non-zero.
    drifted = json.loads(wire_fixture.read_text(encoding="utf-8"))
    drifted["observation_top_level_keys"].append("unexpected_new_worker_field")
    worker_wire.write_text(json.dumps(drifted, indent=2) + "\n", encoding="utf-8")

    drift_proc = subprocess.run(
        [
            sys.executable,
            str(script_path),
            "--noema",
            str(fake_noema),
            "--fixture",
            str(cmds_fixture),
            "--wire-contract",
            str(wire_fixture),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert drift_proc.returncode == 1
    assert "unexpected_new_worker_field" in drift_proc.stdout
