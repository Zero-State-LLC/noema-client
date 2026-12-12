"""Offline checks for reproducible Worker pin and wire fixture updates."""

from pathlib import Path

import pytest

OLD = "1" * 40
NEW = "2" * 40
WIRE = b'{"schema_version":"fixture","keys":["x"]}\n'


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    workflow = tmp_path / ".github/workflows/worker-contract-drift.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(f'env:\n  PINNED_WORKER_COMMIT: "{OLD}"\njobs: {{}}\n', encoding="utf-8")
    wire = tmp_path / "tests/fixtures/wire-contract.json"
    wire.parent.mkdir(parents=True)
    wire.write_bytes(WIRE)
    monkeypatch.chdir(tmp_path)
    return workflow, wire


def invoke(monkeypatch, *args, blob=WIRE):
    from scripts import sync_worker_contract

    calls = []

    def read_blob(command):
        calls.append(command)
        return blob

    monkeypatch.setattr(sync_worker_contract.subprocess, "check_output", read_blob)
    status = sync_worker_contract.main(["--noema", "upstream", *args])
    return status, calls


def test_check_reads_exact_pinned_blob(checkout, monkeypatch):
    status, calls = invoke(monkeypatch)
    assert status == 0
    assert calls == [["git", "-C", "upstream", "show", f"{OLD}:workers/noema/test/fixtures/wire-contract.json"]]


def test_check_detects_stale_copy_without_writing(checkout, monkeypatch):
    workflow, wire = checkout
    wire.write_bytes(b"{}\n")
    status, _ = invoke(monkeypatch)
    assert status != 0
    assert wire.read_bytes() == b"{}\n"
    assert OLD in workflow.read_text()


def test_generate_updates_both_outputs_and_is_idempotent(checkout, monkeypatch):
    workflow, wire = checkout
    expected = workflow.read_text().replace(OLD, NEW)
    replacement = WIRE.replace(b'"x"', b'"y"')
    for _ in range(2):
        status, calls = invoke(monkeypatch, "--write", NEW, blob=replacement)
        assert status == 0
        assert calls[0][-1] == f"{NEW}:workers/noema/test/fixtures/wire-contract.json"
        assert workflow.read_text() == expected
        assert wire.read_bytes() == replacement


@pytest.mark.parametrize("invalid", ["main", OLD[:8], "z" * 40])
def test_generate_refuses_non_sha_before_reading(checkout, monkeypatch, invalid):
    workflow, wire = checkout
    status, calls = invoke(monkeypatch, "--write", invalid)
    assert status != 0
    assert not calls
    assert OLD in workflow.read_text()
    assert wire.read_bytes() == WIRE


@pytest.mark.parametrize("count", [0, 2])
def test_ambiguous_workflow_never_written(checkout, monkeypatch, count):
    workflow, wire = checkout
    original = workflow.read_text() * count
    workflow.write_text(original)
    status, calls = invoke(monkeypatch, "--write", NEW)
    assert status != 0
    assert not calls
    assert workflow.read_text() == original
    assert wire.read_bytes() == WIRE


@pytest.mark.parametrize("bad_blob", [b"broken", b"[]", b"{}"])
def test_invalid_wire_blob_leaves_pin_and_fixture_intact(checkout, monkeypatch, bad_blob):
    workflow, wire = checkout
    status, _ = invoke(monkeypatch, "--write", NEW, blob=bad_blob)
    assert status != 0
    assert OLD in workflow.read_text()
    assert wire.read_bytes() == WIRE


def test_drift_workflow_runs_generated_copy_check():
    workflow = Path(__file__).resolve().parents[1] / ".github/workflows/worker-contract-drift.yml"
    text = workflow.read_text()
    assert '- "scripts/sync_worker_contract.py"' in text
    assert '- "tests/test_worker_pin_generation.py"' in text
    assert 'python scripts/sync_worker_contract.py --noema "${RUNNER_TEMP}/noema"' in text
    assert 'test "$(git -C "${RUNNER_TEMP}/noema" rev-parse HEAD)" = "${PINNED_WORKER_COMMIT}"' in text
