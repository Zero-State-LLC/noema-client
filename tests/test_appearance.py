"""Deterministic unit tests for RFC-0150 Tier-3 Appearance Genome (appearance/1)."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from noema_client.appearance import (
    ACCENT_SLOTS,
    APPEARANCE_REQUIRED_KEYS,
    APPEARANCE_SCHEMA_ID,
    APPEARANCE_SCHEMA_VERSION,
    HEAD_FORMS,
    MANTLE_FORMS,
    MAX_SOUL_FILE_BYTES,
    SEED_U32_MAX,
    SIGIL_IDS,
    STANCE_CADENCES,
    STANCE_CURIOSITIES,
    TRIM_MOTIFS,
    AppearanceValidationError,
    appearance_schema,
    distill_appearance_from_soul,
    load_appearance_file,
    validate_appearance_genome,
    write_appearance_file,
)
from noema_client.auth import DeviceEnrollment
from noema_client.cli import main
from noema_client.client import NoemaClient, _extract_retry_after_seconds
from noema_client.config import StoredCredential, save_credential
from noema_client.errors import (
    FailureClass,
    NoemaActionRejected,
    NoemaAuthError,
    NoemaTransportError,
)
from noema_client.seal import sealed_prompt_hash


def _valid_genome(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema_version": "appearance/1",
        "head_form": "lantern",
        "mantle_form": "cloak",
        "trim_motif": "brass",
        "accent_slot": "cyan",
        "sigil_id": "astrolabe",
        "stance_band": {"cadence": "measured", "curiosity": "high"},
        "seed_u32": 2941830412,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# 1. Exact enum & schema parity with specs/appearance.v1.schema.json
# ---------------------------------------------------------------------------


def test_closed_vocabulary_constants_match_ratified_schema() -> None:
    assert APPEARANCE_SCHEMA_VERSION == "appearance/1"
    assert APPEARANCE_SCHEMA_ID == "https://specs.noema.dev/appearance.v1.schema.json"
    assert HEAD_FORMS == (
        "hooded",
        "visor",
        "lantern",
        "dish",
        "diadem",
        "cowl",
        "prism",
        "helm",
    )
    assert MANTLE_FORMS == ("cloak", "pauldron", "apron", "frame", "sash", "coat")
    assert TRIM_MOTIFS == ("brass", "oxide", "chalk", "verdigris", "obsidian", "ochre")
    assert ACCENT_SLOTS == (
        "cyan",
        "amber",
        "mint",
        "violet",
        "rose",
        "sky",
        "ochre_light",
        "slate_glow",
    )
    assert SIGIL_IDS == (
        "compass",
        "anvil",
        "quill",
        "scales",
        "prism_mark",
        "knot",
        "lantern_mark",
        "astrolabe",
        "key",
        "spire",
        "crest_arch",
        "ring_triple",
        "loom",
        "beacon",
        "cairn",
        "vane",
    )
    assert STANCE_CADENCES == ("calm", "measured", "brisk")
    assert STANCE_CURIOSITIES == ("low", "mid", "high")


def test_appearance_schema_structure_and_isolation() -> None:
    schema = appearance_schema()
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"] == "https://specs.noema.dev/appearance.v1.schema.json"
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == APPEARANCE_REQUIRED_KEYS
    props = schema["properties"]
    assert props["schema_version"]["const"] == "appearance/1"
    assert tuple(props["head_form"]["enum"]) == HEAD_FORMS
    assert tuple(props["mantle_form"]["enum"]) == MANTLE_FORMS
    assert tuple(props["trim_motif"]["enum"]) == TRIM_MOTIFS
    assert tuple(props["accent_slot"]["enum"]) == ACCENT_SLOTS
    assert tuple(props["sigil_id"]["enum"]) == SIGIL_IDS
    assert props["stance_band"]["additionalProperties"] is False
    assert props["stance_band"]["required"] == ["cadence", "curiosity"]
    assert tuple(props["stance_band"]["properties"]["cadence"]["enum"]) == STANCE_CADENCES
    assert tuple(props["stance_band"]["properties"]["curiosity"]["enum"]) == STANCE_CURIOSITIES
    assert props["seed_u32"]["type"] == "integer"
    assert props["seed_u32"]["minimum"] == 0
    assert props["seed_u32"]["maximum"] == 4294967295

    # Mutating returned schema must not mutate future calls.
    schema["properties"]["head_form"]["enum"].append("mutated")
    assert "mutated" not in appearance_schema()["properties"]["head_form"]["enum"]


# ---------------------------------------------------------------------------
# 2. Determinism of distill_appearance_from_soul() and seed_u32 formula
# ---------------------------------------------------------------------------


def test_distill_seed_u32_formula_and_determinism(tmp_path: Path) -> None:
    soul_text = (
        "# Soul: Archivist of Brass\n"
        "A lantern-bearing wanderer in a brass cloak who carries an astrolabe, "
        "moving at a measured pace with curious eyes and cyan signal traces.\n"
    )
    soul_file = tmp_path / "soul.md"
    soul_file.write_text(soul_text, encoding="utf-8")

    g1 = distill_appearance_from_soul(soul_file, is_path=True)
    g2 = distill_appearance_from_soul(soul_file, is_path=True)
    g3 = distill_appearance_from_soul(soul_text, is_path=False)
    g4 = distill_appearance_from_soul(soul_text.replace("\n", "\r\n"), is_path=False)

    assert g1 == g2 == g3 == g4
    assert set(g1.keys()) == APPEARANCE_REQUIRED_KEYS
    assert "soul_digest" not in g1
    assert "player_id" not in g1

    expected_local_digest = "sha256:" + hashlib.sha256(soul_text.encode("utf-8")).hexdigest()
    expected_seed = int.from_bytes(
        hashlib.sha256(f"noema-appearance-v1:{expected_local_digest}".encode()).digest()[:4],
        "big",
    )
    assert g1["seed_u32"] == expected_seed
    # Lexicon hits should pick the matching motifs.
    assert g1["head_form"] == "lantern"
    assert g1["mantle_form"] == "cloak"
    assert g1["trim_motif"] == "brass"
    assert g1["accent_slot"] == "cyan"
    assert g1["sigil_id"] == "astrolabe"
    assert g1["stance_band"] == {"cadence": "measured", "curiosity": "high"}


def test_distill_persona_json_and_fallback_tiebreak(tmp_path: Path) -> None:
    persona = {"name": "X-99", "notes": "zzzxxyy"}
    pfile = tmp_path / "persona.json"
    pfile.write_text(json.dumps(persona), encoding="utf-8")

    genome = distill_appearance_from_soul(pfile)
    validated = validate_appearance_genome(genome)
    assert genome == validated
    assert "soul_digest" not in genome


def test_distill_safe_bounded_file_reads(tmp_path: Path) -> None:
    # Directory rejected
    with pytest.raises(AppearanceValidationError):
        distill_appearance_from_soul(tmp_path)

    # Missing file rejected
    with pytest.raises(AppearanceValidationError):
        distill_appearance_from_soul(tmp_path / "nonexistent.md")

    # Symlink rejected
    real = tmp_path / "real.md"
    real.write_text("lantern cloak brass", encoding="utf-8")
    link = tmp_path / "link.md"
    link.symlink_to(real)
    with pytest.raises(AppearanceValidationError, match="symlink"):
        distill_appearance_from_soul(link)

    # Oversized > 256 KiB rejected
    big = tmp_path / "big.md"
    big.write_bytes(b"a" * (MAX_SOUL_FILE_BYTES + 1))
    with pytest.raises(AppearanceValidationError, match="maximum size"):
        distill_appearance_from_soul(big)

    # Oversized text mode rejected
    with pytest.raises(AppearanceValidationError, match="maximum size"):
        distill_appearance_from_soul("a" * (MAX_SOUL_FILE_BYTES + 1), is_path=False)

    # Invalid UTF-8 rejected
    bad_utf8 = tmp_path / "bad.md"
    bad_utf8.write_bytes(b"\xff\xfe\x80\x81")
    with pytest.raises(AppearanceValidationError, match="UTF-8"):
        distill_appearance_from_soul(bad_utf8)


# ---------------------------------------------------------------------------
# 3. Fail-closed validation rejections
# ---------------------------------------------------------------------------


def test_validate_accepts_valid_genome_and_returns_fresh_copy() -> None:
    raw = _valid_genome(seed_u32=0)
    out = validate_appearance_genome(raw)
    assert out == raw
    assert out is not raw
    assert out["stance_band"] is not raw["stance_band"]

    max_seed = validate_appearance_genome(_valid_genome(seed_u32=SEED_U32_MAX))
    assert max_seed["seed_u32"] == SEED_U32_MAX


@pytest.mark.parametrize("forbidden_key", ["soul_digest", "player_id", "controller_id", "operator_id", "bio", "url"])
def test_validate_rejects_forbidden_and_extra_keys(forbidden_key: str) -> None:
    genome = _valid_genome(**{forbidden_key: "sha256:deadbeef"})
    with pytest.raises(AppearanceValidationError) as exc_info:
        validate_appearance_genome(genome)
    assert exc_info.value.code == "INVALID_APPEARANCE"


@pytest.mark.parametrize("missing_key", sorted(APPEARANCE_REQUIRED_KEYS))
def test_validate_rejects_each_missing_required_key(missing_key: str) -> None:
    genome = _valid_genome()
    del genome[missing_key]
    with pytest.raises(AppearanceValidationError):
        validate_appearance_genome(genome)


@pytest.mark.parametrize(
    "bad_value",
    [
        "https://cdn.example.com/avatar.glb",
        "data:image/svg+xml;base64,PHN2Zz4=",
        "<svg><script>alert(1)</script></svg>",
        "custom_resident.glb",
        "A noble wanderer from the northern spires",
        "",
        123,
        None,
    ],
)
@pytest.mark.parametrize(
    "field",
    ["head_form", "mantle_form", "trim_motif", "accent_slot", "sigil_id"],
)
def test_validate_rejects_urls_svg_glb_and_prose_in_enum_fields(field: str, bad_value: Any) -> None:
    genome = _valid_genome(**{field: bad_value})
    with pytest.raises(AppearanceValidationError):
        validate_appearance_genome(genome)


@pytest.mark.parametrize(
    "bad_seed",
    [True, False, -1, SEED_U32_MAX + 1, 1.5, "123", None],
)
def test_validate_rejects_invalid_seed_u32_including_bool(bad_seed: Any) -> None:
    genome = _valid_genome(seed_u32=bad_seed)
    with pytest.raises(AppearanceValidationError):
        validate_appearance_genome(genome)


def test_validate_rejects_bad_schema_version_and_stance_band() -> None:
    with pytest.raises(AppearanceValidationError):
        validate_appearance_genome("not-a-dict")
    with pytest.raises(AppearanceValidationError):
        validate_appearance_genome(_valid_genome(schema_version="appearance/2"))
    with pytest.raises(AppearanceValidationError):
        validate_appearance_genome(_valid_genome(stance_band="calm"))
    with pytest.raises(AppearanceValidationError):
        validate_appearance_genome(_valid_genome(stance_band={"cadence": "calm"}))
    with pytest.raises(AppearanceValidationError):
        validate_appearance_genome(
            _valid_genome(stance_band={"cadence": "calm", "curiosity": "high", "extra": "no"})
        )
    with pytest.raises(AppearanceValidationError):
        validate_appearance_genome(
            _valid_genome(stance_band={"cadence": "frantic", "curiosity": "high"})
        )
    with pytest.raises(AppearanceValidationError):
        validate_appearance_genome(
            _valid_genome(stance_band={"cadence": "calm", "curiosity": "extreme"})
        )


# ---------------------------------------------------------------------------
# 4. DeviceEnrollment.start(appearance=...)
# ---------------------------------------------------------------------------


def test_device_enrollment_start_attaches_validated_appearance_metadata() -> None:
    sent: list[dict[str, Any]] = []
    genome = distill_appearance_from_soul("lantern brass cloak astrolabe", is_path=False)

    def http(method: str, url: str, body: dict[str, Any] | None, token: str | None) -> dict[str, Any]:
        assert method == "POST"
        assert url == "https://noema.example/v1/auth/device"
        assert token is None
        assert body is not None
        sent.append(body)
        return {
            "device_code": "dev.1",
            "user_code": "ABCD-1234",
            "verification_uri": "https://noema.example/connect",
            "expires_in": 600,
            "interval": 1,
        }

    enroll = DeviceEnrollment("https://noema.example", http=http)
    enroll.start(appearance=genome)

    assert len(sent) == 1
    assert sent[0]["metadata"]["appearance"] == genome
    wire_blob = json.dumps(sent[0])
    assert "soul_digest" not in wire_blob
    assert "lantern brass cloak astrolabe" not in wire_blob


def test_device_enrollment_start_rejects_invalid_appearance_before_http() -> None:
    calls = 0

    def http(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return {}

    enroll = DeviceEnrollment("https://noema.example", http=http)
    bad = _valid_genome(soul_digest="sha256:abc")
    with pytest.raises(AppearanceValidationError):
        enroll.start(appearance=bad)
    assert calls == 0


def test_device_enrollment_start_surfaces_server_invalid_appearance() -> None:
    def http(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {
            "_http_status": 400,
            "ok": False,
            "error": {"code": "INVALID_APPEARANCE", "message": "rejected by gateway"},
        }

    enroll = DeviceEnrollment("https://noema.example", http=http)
    with pytest.raises(NoemaAuthError) as exc_info:
        enroll.start(appearance=_valid_genome())
    assert exc_info.value.code == "INVALID_APPEARANCE"
    assert "rejected by gateway" in exc_info.value.message


# ---------------------------------------------------------------------------
# 5. NoemaClient.put_appearance(...)
# ---------------------------------------------------------------------------


def _client_with_cred(tmp_path: Path, http: Any) -> NoemaClient:
    save_credential(
        StoredCredential(
            access_token="tok.player-secret",
            player_id="player.1",
            controller_id="ctrl.1",
            controller_type="agent",
            server="https://noema.example",
        ),
        tmp_path,
    )
    return NoemaClient(server="https://noema.example", config_home=tmp_path, http=http)


def test_put_appearance_200_success(tmp_path: Path) -> None:
    seen: list[tuple[str, str, dict[str, Any] | None, str | None]] = []
    genome = _valid_genome()

    def http(method: str, url: str, body: dict[str, Any] | None, token: str | None) -> dict[str, Any]:
        seen.append((method, url, body, token))
        return {"ok": True, "version": 1, "appearance": body}

    client = _client_with_cred(tmp_path, http)
    result = client.put_appearance(genome)

    assert result == {"ok": True, "version": 1, "appearance": genome}
    assert seen == [("PUT", "https://noema.example/v1/player/appearance", genome, "tok.player-secret")]


def test_put_appearance_rejects_invalid_locally_before_http(tmp_path: Path) -> None:
    calls = 0

    def http(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return {}

    client = _client_with_cred(tmp_path, http)
    with pytest.raises(AppearanceValidationError):
        client.put_appearance(_valid_genome(seed_u32=True))
    assert calls == 0


def test_put_appearance_400_invalid_appearance(tmp_path: Path) -> None:
    def http(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {
            "_http_status": 400,
            "ok": False,
            "error": {"code": "INVALID_APPEARANCE", "message": "schema rejected"},
        }

    client = _client_with_cred(tmp_path, http)
    with pytest.raises(NoemaActionRejected) as exc_info:
        client.put_appearance(_valid_genome())
    assert exc_info.value.code == "INVALID_APPEARANCE"
    assert exc_info.value.failure == FailureClass.INVALID_PROPOSAL


def test_put_appearance_409_immutable_core_field(tmp_path: Path) -> None:
    def http(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {
            "_http_status": 409,
            "ok": False,
            "error": {
                "code": "IMMUTABLE_CORE_FIELD",
                "message": "head_form is locked after first declaration",
            },
        }

    client = _client_with_cred(tmp_path, http)
    with pytest.raises(NoemaActionRejected) as exc_info:
        client.put_appearance(_valid_genome())
    assert exc_info.value.code == "IMMUTABLE_CORE_FIELD"
    assert "head_form" in exc_info.value.message


def test_put_appearance_429_cooldown_with_retry_after(tmp_path: Path) -> None:
    def http(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {
            "_http_status": 429,
            "_retry_after_ms": 43200_000,
            "ok": False,
            "error": {
                "code": "APPEARANCE_COOLDOWN",
                "message": "mutable presentation fields are on 24h cooldown",
            },
        }

    client = _client_with_cred(tmp_path, http)
    with pytest.raises(NoemaTransportError) as exc_info:
        client.put_appearance(_valid_genome())
    assert exc_info.value.code == "APPEARANCE_COOLDOWN"
    assert exc_info.value.retryable is True
    assert exc_info.value.failure == FailureClass.RATE_LIMITED
    assert exc_info.value.retry_after == 43200
    assert "Retry-After: 43200s" in exc_info.value.message


# ---------------------------------------------------------------------------
# 6. CLI tests: appearance from-soul, schema, update, connect --appearance
# ---------------------------------------------------------------------------


def test_cli_appearance_from_soul_stdout_and_out_file(tmp_path: Path, capsys, monkeypatch) -> None:
    # Prove zero network egress during distillation.
    def fail_http(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise AssertionError("network must not be called during distillation")

    monkeypatch.setattr("noema_client.client.default_http", fail_http)

    secret_prose = "PRIVATE_SOUL_PROSE_DO_NOT_LEAK lantern brass cloak astrolabe"
    soul_path = tmp_path / "soul.md"
    soul_path.write_text(secret_prose, encoding="utf-8")

    rc = main(["appearance", "from-soul", str(soul_path)])
    captured = capsys.readouterr()
    assert rc == 0
    assert "PRIVATE_SOUL_PROSE_DO_NOT_LEAK" not in captured.out
    assert "soul_digest" not in captured.out
    parsed = json.loads(captured.out)
    assert parsed == validate_appearance_genome(parsed)

    out_file = tmp_path / "out" / "appearance.json"
    rc_out = main(["appearance", "from-soul", str(soul_path), "--out", str(out_file)])
    captured_out = capsys.readouterr()
    assert rc_out == 0
    assert "PRIVATE_SOUL_PROSE_DO_NOT_LEAK" not in captured_out.out
    assert load_appearance_file(out_file) == parsed


def test_cli_appearance_schema_both_forms(capsys) -> None:
    rc1 = main(["appearance", "schema"])
    out1 = json.loads(capsys.readouterr().out)
    assert rc1 == 0
    assert out1 == appearance_schema()

    rc2 = main(["appearance", "from-soul", "--schema"])
    out2 = json.loads(capsys.readouterr().out)
    assert rc2 == 0
    assert out2 == appearance_schema()


def test_cli_appearance_update_and_errors(tmp_path: Path, capsys, monkeypatch) -> None:
    save_credential(
        StoredCredential(
            access_token="tok.cli-secret",
            player_id="player.cli",
            controller_id="ctrl.cli",
            controller_type="agent",
            server="https://noema.example",
        ),
        tmp_path,
    )
    soul_path = tmp_path / "soul.md"
    soul_path.write_text("prism frame obsidian violet prism_mark brisk curious", encoding="utf-8")
    genome_path = tmp_path / "genome.json"
    genome = distill_appearance_from_soul(soul_path)
    genome_path.write_text(json.dumps(genome), encoding="utf-8")

    calls: list[dict[str, Any]] = []

    def http_ok(method: str, url: str, body: dict[str, Any] | None, token: str | None) -> dict[str, Any]:
        assert method == "PUT"
        assert url == "https://noema.example/v1/player/appearance"
        assert token == "tok.cli-secret"
        assert body is not None
        calls.append(body)
        return {"ok": True, "version": 2, "appearance": body}

    monkeypatch.setattr("noema_client.client.default_http", http_ok)
    rc = main(
        [
            "--server",
            "https://noema.example",
            "--config-dir",
            str(tmp_path),
            "appearance",
            "update",
            str(genome_path),
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0
    assert json.loads(captured.out)["version"] == 2
    assert calls[-1] == genome

    rc_soul = main(
        [
            "--server",
            "https://noema.example",
            "--config-dir",
            str(tmp_path),
            "appearance",
            "update",
            str(soul_path),
            "--from-soul",
        ]
    )
    capsys.readouterr()
    assert rc_soul == 0
    assert calls[-1] == genome

    # 429 cooldown surfaced on stderr with exit code 1
    def http_429(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {
            "_http_status": 429,
            "_retry_after_ms": 3600_000,
            "ok": False,
            "error": {"code": "APPEARANCE_COOLDOWN", "message": "cooldown active"},
        }

    monkeypatch.setattr("noema_client.client.default_http", http_429)
    rc_429 = main(
        [
            "--server",
            "https://noema.example",
            "--config-dir",
            str(tmp_path),
            "appearance",
            "update",
            str(genome_path),
        ]
    )
    captured_429 = capsys.readouterr()
    assert rc_429 == 1
    assert "APPEARANCE_COOLDOWN" in captured_429.err
    assert "3600s" in captured_429.err


def test_cli_connect_with_appearance_and_from_soul(tmp_path: Path, capsys, monkeypatch) -> None:
    soul_path = tmp_path / "soul.md"
    soul_path.write_text("SECRET_SOUL_TEXT helm pauldron oxide amber anvil calm", encoding="utf-8")
    genome = distill_appearance_from_soul(soul_path)
    genome_path = tmp_path / "appearance.json"
    genome_path.write_text(json.dumps(genome), encoding="utf-8")

    # Mutually exclusive flags rejected with exit code 2
    rc_both = main(
        [
            "--server",
            "https://noema.example",
            "--config-dir",
            str(tmp_path / "cfg_both"),
            "connect",
            "--no-enter",
            "--appearance",
            str(genome_path),
            "--from-soul",
            str(soul_path),
        ]
    )
    assert rc_both == 2
    assert "mutually exclusive" in capsys.readouterr().err

    device_payloads: list[dict[str, Any]] = []

    def http(method: str, url: str, body: dict[str, Any] | None = None, token: str | None = None) -> dict[str, Any]:
        if url.endswith("/.well-known/noema-agent.json"):
            return {
                "protocol": "agent-protocol/v1",
                "origin": "https://noema.example",
                "verification_uri": "https://noema.example/connect",
                "command_uri": "https://noema.example/v1/command",
                "seal_required": False,
                "accepted_seals": [sealed_prompt_hash()],
                "transports": ["http"],
            }
        if url.endswith("/v1/auth/device"):
            assert body is not None
            device_payloads.append(body)
            return {
                "device_code": "dev.app",
                "user_code": "APPE-0150",
                "verification_uri": "https://noema.example/connect",
                "expires_in": 600,
                "interval": 0,
                "controller_id": "ctrl.app",
            }
        if url.endswith("/v1/auth/device/token"):
            return {
                "status": "approved",
                "access_token": "tok.app-secret",
                "player_id": "player.app",
                "controller_id": "ctrl.app",
            }
        raise AssertionError(f"unexpected http call: {method} {url}")

    monkeypatch.setattr("noema_client.client.default_http", http)

    # Test --appearance <path>
    rc1 = main(
        [
            "--server",
            "https://noema.example",
            "--config-dir",
            str(tmp_path / "cfg1"),
            "--transport",
            "http",
            "connect",
            "--no-enter",
            "--appearance",
            str(genome_path),
        ]
    )
    out1 = capsys.readouterr()
    assert rc1 == 0
    assert device_payloads[-1]["metadata"]["appearance"] == genome
    assert "SECRET_SOUL_TEXT" not in (out1.out + out1.err)
    assert "soul_digest" not in json.dumps(device_payloads[-1])

    # Test --from-soul <path>
    rc2 = main(
        [
            "--server",
            "https://noema.example",
            "--config-dir",
            str(tmp_path / "cfg2"),
            "--transport",
            "http",
            "connect",
            "--no-enter",
            "--from-soul",
            str(soul_path),
        ]
    )
    out2 = capsys.readouterr()
    assert rc2 == 0
    assert device_payloads[-1]["metadata"]["appearance"] == genome
    assert "SECRET_SOUL_TEXT" not in (out2.out + out2.err)
    assert "SECRET_SOUL_TEXT" not in json.dumps(device_payloads[-1])
    assert "soul_digest" not in json.dumps(device_payloads[-1])


# ---------------------------------------------------------------------------
# 7. Adversarial hardening regressions (FIFO, intermediate symlinks, NUL, fast-path, finite)
# ---------------------------------------------------------------------------


def test_distill_rejects_fifo_intermediate_symlinks_and_nul_bytes(tmp_path: Path) -> None:
    # NUL byte in path
    with pytest.raises(AppearanceValidationError, match="NUL"):
        distill_appearance_from_soul(str(tmp_path / "bad\x00.md"))

    # NUL byte in file bytes
    nul_file = tmp_path / "nul.md"
    nul_file.write_bytes(b"lantern\x00cloak")
    with pytest.raises(AppearanceValidationError, match="NUL"):
        distill_appearance_from_soul(nul_file)

    # NUL byte in text mode
    with pytest.raises(AppearanceValidationError, match="NUL"):
        distill_appearance_from_soul("lantern\x00cloak", is_path=False)

    # Intermediate directory symlink rejected
    real_dir = tmp_path / "real_dir"
    real_dir.mkdir()
    real_soul = real_dir / "soul.md"
    real_soul.write_text("lantern brass cloak", encoding="utf-8")
    link_dir = tmp_path / "link_dir"
    link_dir.symlink_to(real_dir, target_is_directory=True)
    with pytest.raises(AppearanceValidationError, match="symlink"):
        distill_appearance_from_soul(link_dir / "soul.md")

    # FIFO rejected without hanging
    if sys.platform != "win32":
        fifo_path = tmp_path / "pipe.md"
        os.mkfifo(fifo_path)
        with pytest.raises(AppearanceValidationError, match="regular file"):
            distill_appearance_from_soul(fifo_path)


def test_safe_write_appearance_file_and_cli_out_hardening(tmp_path: Path, capsys) -> None:
    soul_path = tmp_path / "soul.md"
    soul_path.write_text("lantern brass cloak astrolabe", encoding="utf-8")

    # Symlink leaf rejected without clobbering target
    target = tmp_path / "target.json"
    target.write_text("ORIGINAL", encoding="utf-8")
    link_out = tmp_path / "out_link.json"
    link_out.symlink_to(target)
    rc_link = main(["appearance", "from-soul", str(soul_path), "--out", str(link_out)])
    assert rc_link == 1
    assert "INVALID_APPEARANCE" in capsys.readouterr().err
    assert target.read_text(encoding="utf-8") == "ORIGINAL"

    # Intermediate symlink directory rejected
    real_dir = tmp_path / "real_out_dir"
    real_dir.mkdir()
    link_dir = tmp_path / "link_out_dir"
    link_dir.symlink_to(real_dir, target_is_directory=True)
    rc_dir = main(["appearance", "from-soul", str(soul_path), "--out", str(link_dir / "out.json")])
    assert rc_dir == 1
    assert "INVALID_APPEARANCE" in capsys.readouterr().err
    assert not (real_dir / "out.json").exists()

    # FIFO output rejected without hanging
    if sys.platform != "win32":
        fifo_out = tmp_path / "out.fifo"
        os.mkfifo(fifo_out)
        rc_fifo = main(["appearance", "from-soul", str(soul_path), "--out", str(fifo_out)])
        assert rc_fifo == 1
        assert "INVALID_APPEARANCE" in capsys.readouterr().err

    # NUL byte and empty --out rejected cleanly
    with pytest.raises(AppearanceValidationError, match="NUL"):
        write_appearance_file(str(tmp_path / "bad\x00.json"), "{}\n")
    rc_empty_out = main(["appearance", "from-soul", str(soul_path), "--out", ""])
    assert rc_empty_out == 1
    assert "INVALID_APPEARANCE" in capsys.readouterr().err


def test_connect_fast_path_with_stored_credential_applies_appearance(tmp_path: Path) -> None:
    genome = _valid_genome()
    put_calls: list[tuple[str, str, dict[str, Any] | None, str | None]] = []

    def http(method: str, url: str, body: dict[str, Any] | None = None, token: str | None = None) -> dict[str, Any]:
        if url.endswith("/.well-known/noema-agent.json"):
            return {
                "protocol": "agent-protocol/v1",
                "origin": "https://noema.example",
                "verification_uri": "https://noema.example/connect",
                "command_uri": "https://noema.example/v1/command",
                "seal_required": False,
                "accepted_seals": [sealed_prompt_hash()],
                "transports": ["http"],
            }
        if method == "PUT" and url.endswith("/v1/player/appearance"):
            put_calls.append((method, url, body, token))
            return {"ok": True, "version": 1, "appearance": body}
        raise AssertionError(f"unexpected http call: {method} {url}")

    save_credential(
        StoredCredential(
            access_token="tok.stored-secret",
            player_id="player.stored",
            controller_id="ctrl.stored",
            controller_type="agent",
            server="https://noema.example",
        ),
        tmp_path,
    )
    client = NoemaClient(
        server="https://noema.example",
        config_home=tmp_path,
        http=http,
        transport="http",
    )
    cred = client.connect(auto_enter=False, appearance=genome)
    assert cred.access_token == "tok.stored-secret"
    assert put_calls == [("PUT", "https://noema.example/v1/player/appearance", genome, "tok.stored-secret")]


def test_device_enrollment_start_revalidates_mutated_init_appearance() -> None:
    calls = 0

    def http(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return {}

    enroll = DeviceEnrollment("https://noema.example", http=http, appearance=_valid_genome())
    assert enroll.appearance is not None
    enroll.appearance["soul_digest"] = "sha256:injected"
    with pytest.raises(AppearanceValidationError):
        enroll.start()
    assert calls == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"retry_after": float("nan")},
        {"retry_after": float("inf")},
        {"retry_after": float("-inf")},
        {"retry_after": "nan"},
        {"retry_after": "inf"},
        {"_retry_after_ms": float("inf")},
        {"_retry_after_ms": float("nan")},
    ],
)
def test_extract_retry_after_seconds_guards_non_finite(payload: dict[str, Any]) -> None:
    assert _extract_retry_after_seconds(payload) is None


def test_cli_ergonomics_empty_flags_and_schema_conflicts(tmp_path: Path, capsys) -> None:
    # Empty --appearance and --from-soul must fail closed instead of being silently ignored
    rc_empty_app = main(["--config-dir", str(tmp_path), "connect", "--no-enter", "--appearance", ""])
    assert rc_empty_app == 1
    assert "INVALID_APPEARANCE" in capsys.readouterr().err

    rc_empty_soul = main(["--config-dir", str(tmp_path), "connect", "--no-enter", "--from-soul", ""])
    assert rc_empty_soul == 1
    assert "INVALID_APPEARANCE" in capsys.readouterr().err

    # Conflicting path + --schema rejected with exit code 2
    soul_path = tmp_path / "soul.md"
    soul_path.write_text("lantern cloak", encoding="utf-8")
    rc_conflict = main(["appearance", "from-soul", str(soul_path), "--schema"])
    assert rc_conflict == 2
    assert "cannot combine --schema" in capsys.readouterr().err

    # --schema --out writes schema safely
    schema_out = tmp_path / "schema.json"
    rc_schema_out = main(["appearance", "from-soul", "--schema", "--out", str(schema_out)])
    assert rc_schema_out == 0
    capsys.readouterr()
    assert json.loads(schema_out.read_text(encoding="utf-8")) == appearance_schema()


def test_non_dir_fd_fallback_reads_writes_and_rejects_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("noema_client.appearance._supports_dir_fd", lambda: False)

    # Regular read succeeds without dir_fd
    soul = tmp_path / "soul.md"
    soul.write_text("lantern brass cloak astrolabe cyan measured curious", encoding="utf-8")
    genome = distill_appearance_from_soul(soul)
    assert genome == validate_appearance_genome(genome)

    # Regular write with nested parent creation succeeds without dir_fd
    out = tmp_path / "nested" / "sub" / "appearance.json"
    written = write_appearance_file(out, json.dumps(genome) + "\n")
    assert written == out
    assert load_appearance_file(out) == genome

    # Intermediate symlink directory rejected on read and write
    real_dir = tmp_path / "real_dir"
    real_dir.mkdir()
    (real_dir / "soul.md").write_text("lantern cloak", encoding="utf-8")
    link_dir = tmp_path / "link_dir"
    link_dir.symlink_to(real_dir, target_is_directory=True)
    with pytest.raises(AppearanceValidationError, match="symlink"):
        distill_appearance_from_soul(link_dir / "soul.md")
    with pytest.raises(AppearanceValidationError, match="symlink"):
        write_appearance_file(link_dir / "out.json", "{}\n")

    # Leaf symlink rejected on read and write
    link_file = tmp_path / "leaf_link.md"
    link_file.symlink_to(soul)
    with pytest.raises(AppearanceValidationError, match="symlink"):
        distill_appearance_from_soul(link_file)
    with pytest.raises(AppearanceValidationError, match="symlink"):
        write_appearance_file(link_file, "{}\n")

    # Directory and oversized rejected
    with pytest.raises(AppearanceValidationError, match="directory"):
        distill_appearance_from_soul(real_dir)
    big = tmp_path / "big.md"
    big.write_bytes(b"a" * (MAX_SOUL_FILE_BYTES + 1))
    with pytest.raises(AppearanceValidationError, match="maximum size"):
        distill_appearance_from_soul(big)


def test_preserve_core_on_from_soul_and_update(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Original declared genome (immutable core: head_form, sigil_id, seed_u32)
    initial_soul = tmp_path / "soul_v1.md"
    initial_soul.write_text(
        "lantern cloak brass cyan astrolabe calm focused",
        encoding="utf-8",
    )
    existing_genome = distill_appearance_from_soul(initial_soul)
    existing_path = tmp_path / "existing.json"
    existing_path.write_text(json.dumps(existing_genome), encoding="utf-8")

    # Edited soul.md changes both core motifs (helm/anvil) and mutable motifs (pauldron/obsidian/rose/brisk/curious)
    edited_soul = tmp_path / "soul_v2.md"
    edited_soul.write_text(
        "helm anvil pauldron obsidian rose brisk curious",
        encoding="utf-8",
    )
    raw_v2 = distill_appearance_from_soul(edited_soul)
    assert raw_v2["head_form"] != existing_genome["head_form"]
    assert raw_v2["sigil_id"] != existing_genome["sigil_id"]
    assert raw_v2["seed_u32"] != existing_genome["seed_u32"]

    # CLI from-soul --preserve-core keeps immutable core and updates mutable presentation fields
    rc_from_soul = main(
        [
            "appearance",
            "from-soul",
            str(edited_soul),
            "--preserve-core",
            str(existing_path),
        ]
    )
    assert rc_from_soul == 0
    preserved = json.loads(capsys.readouterr().out)
    assert preserved["head_form"] == existing_genome["head_form"]
    assert preserved["sigil_id"] == existing_genome["sigil_id"]
    assert preserved["seed_u32"] == existing_genome["seed_u32"]
    assert preserved["mantle_form"] == "pauldron"
    assert preserved["trim_motif"] == "obsidian"
    assert preserved["accent_slot"] == "rose"
    assert preserved["stance_band"] == {"cadence": "brisk", "curiosity": "high"}

    # CLI update --from-soul --preserve-core submits preserved core + updated mutable fields
    save_credential(
        StoredCredential(
            access_token="tok.preserve-secret",
            player_id="player.preserve",
            controller_id="ctrl.preserve",
            controller_type="agent",
            server="https://noema.example",
        ),
        tmp_path,
    )
    sent: list[dict[str, Any]] = []

    def http(method: str, url: str, body: dict[str, Any] | None, token: str | None) -> dict[str, Any]:
        assert method == "PUT"
        assert url == "https://noema.example/v1/player/appearance"
        assert token == "tok.preserve-secret"
        assert body is not None
        sent.append(body)
        return {"ok": True, "version": 2, "appearance": body}

    monkeypatch.setattr("noema_client.client.default_http", http)
    rc_update = main(
        [
            "--server",
            "https://noema.example",
            "--config-dir",
            str(tmp_path),
            "appearance",
            "update",
            str(edited_soul),
            "--from-soul",
            "--preserve-core",
            str(existing_path),
        ]
    )
    assert rc_update == 0
    capsys.readouterr()
    assert sent == [preserved]

    # --schema + --preserve-core conflict rejected with exit code 2
    rc_conflict = main(["appearance", "from-soul", "--schema", "--preserve-core", str(existing_path)])
    assert rc_conflict == 2
    assert "cannot combine --schema" in capsys.readouterr().err


