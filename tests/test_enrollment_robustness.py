"""Comprehensive regression tests for enrollment robustness (#80, #81, #82, #83, #84)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from fake_server import FakeNoema, serve_fake

from noema_client.auth import (
    ANNOUNCE_APPROVED,
    ANNOUNCE_DENIED,
    ANNOUNCE_EXPIRED,
    DeviceEnrollment,
)
from noema_client.cli import main
from noema_client.client import NoemaClient
from noema_client.config import StoredCredential, ensure_config_dir_writable, save_credential
from noema_client.discovery import parse_discovery
from noema_client.errors import NoemaAuthError, NoemaError, NoemaSealError
from noema_client.seal import (
    PROMPT_PATH,
    PUBLISHED_LIVE_HASH,
    is_crlf_seal_mismatch,
    resolve_seal,
    seal_mismatch_detail,
    sealed_prompt_hash,
)

ROOT = Path(__file__).resolve().parents[1]
PROMPT_TEXT = PROMPT_PATH.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# #80: Credential persistence after redemption + Windows os.fchmod + pre-poll check
# ---------------------------------------------------------------------------


def test_private_write_survives_missing_fchmod(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(os, "fchmod", raising=False)
    path = save_credential(StoredCredential(access_token="tok.fixture-not-a-secret"), tmp_path)
    assert path.is_file()
    assert json.loads(path.read_text(encoding="utf-8"))["access_token"] == "tok.fixture-not-a-secret"
    assert not list(tmp_path.glob("*.tmp"))


def test_private_write_survives_fchmod_attribute_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: object, **_kwargs: object) -> None:
        raise AttributeError("module 'os' has no attribute 'fchmod'")

    monkeypatch.setattr(os, "fchmod", boom, raising=False)
    path = save_credential(StoredCredential(access_token="tok.fixture-not-a-secret"), tmp_path)
    assert json.loads(path.read_text(encoding="utf-8"))["access_token"] == "tok.fixture-not-a-secret"


def test_private_write_does_not_double_close_fd_on_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed_fds: list[int] = []
    real_close = os.close

    def tracked_close(fd: int) -> None:
        closed_fds.append(fd)
        real_close(fd)

    def fail_replace(_src: object, _dst: object) -> None:
        raise OSError("disk full during rename")

    monkeypatch.setattr(os, "close", tracked_close)
    monkeypatch.setattr(os, "replace", fail_replace)

    with pytest.raises(OSError, match="disk full during rename"):
        save_credential(StoredCredential(access_token="tok.fixture-not-a-secret"), tmp_path)

    # fd was already closed by `with os.fdopen(...)`; os.close must NOT be called again.
    assert closed_fds == []
    assert not list(tmp_path.glob("*.tmp"))


def test_connect_persists_redeemed_player_and_controller_ids_without_fchmod(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Device start omits player_id; redemption supplies player_id + controller_id (client.py:343)."""
    monkeypatch.delattr(os, "fchmod", raising=False)

    def http(method: str, url: str, body: Any, token: Any, headers: Any = None) -> dict[str, Any]:
        if "well-known" in url:
            return {
                "protocol": "agent-protocol/v1",
                "accepted_seals": [sealed_prompt_hash()],
                "seal_required": False,
            }
        if url.endswith("/v1/auth/device"):
            return {
                "device_code": "dev.secret-must-not-print",
                "user_code": "ABCD-1234",
                "controller_id": "ctrl.device.start123",
                "interval": 0,
                "expires_in": 30,
            }
        if url.endswith("/v1/auth/device/token"):
            return {
                "status": "approved",
                "access_token": "tok.fixture-secret",
                "player_id": "player.device999999",
                "controller_id": "ctrl.device.redeemed999",
            }
        return {"_http_status": 200}

    client = NoemaClient(server="https://example.invalid", config_home=tmp_path, http=http, transport="http")
    cred = client.connect(auto_enter=False)
    assert cred.access_token == "tok.fixture-secret"
    assert cred.player_id == "player.device999999"
    assert cred.controller_id == "ctrl.device.redeemed999"
    assert client.session.player_id == "player.device999999"
    assert client.session.controller_id == "ctrl.device.redeemed999"

    stored = json.loads((tmp_path / "credential.json").read_text(encoding="utf-8"))
    assert stored["access_token"] == "tok.fixture-secret"
    assert stored["player_id"] == "player.device999999"
    assert stored["controller_id"] == "ctrl.device.redeemed999"

    # Also verify CLI connect displays the actual redeemed IDs (not hardcoded "Controller: agent")
    cli_dir = tmp_path / "cli"
    monkeypatch.setattr("noema_client.client.default_http", http)
    rc = main(
        [
            "--server",
            "https://example.invalid",
            "--config-dir",
            str(cli_dir),
            "--transport",
            "http",
            "connect",
            "--no-enter",
        ]
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert "Controller: ctrl.device.start123 (check this matches the approval page)" in out
    assert "Controller: ctrl.device.redeemed999" in out
    assert "Player: player.device999999" in out
    assert "tok.fixture-secret" not in out


def test_connect_refuses_unwritable_config_before_device_start_and_token_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[str] = []

    def http(method: str, url: str, body: Any, token: Any, headers: Any = None) -> dict[str, Any]:
        seen.append(url)
        if "well-known" in url:
            return {
                "protocol": "agent-protocol/v1",
                "accepted_seals": [sealed_prompt_hash()],
                "seal_required": False,
            }
        if url.endswith("/v1/auth/device"):
            return {"device_code": "dev.secret", "user_code": "ABCD-1234", "interval": 0, "expires_in": 30}
        if url.endswith("/v1/auth/device/token"):
            return {"status": "approved", "access_token": "tok.should-not-be-fetched"}
        return {"_http_status": 200}

    monkeypatch.setattr("noema_client.client.default_http", http)
    blocked = tmp_path / "blocked"
    blocked.write_text("not a directory", encoding="utf-8")
    rc = main(
        [
            "--server",
            "https://example.invalid",
            "--config-dir",
            str(blocked),
            "--transport",
            "http",
            "connect",
            "--no-enter",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 1
    assert "CONFIG_NOT_WRITABLE" in captured.err
    assert "tok.should-not-be-fetched" not in captured.out + captured.err
    assert not any(url.endswith(("/v1/auth/device", "/v1/auth/device/token")) for url in seen)


def test_token_poll_runs_only_after_config_write_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    order: list[str] = []
    real = ensure_config_dir_writable

    def wrapped(directory: Path | None = None) -> Path:
        order.append("writable")
        return real(directory)

    def http(method: str, url: str, body: Any, token: Any, headers: Any = None) -> dict[str, Any]:
        if url.endswith("/v1/auth/device/token"):
            order.append("token")
            return {"status": "approved", "access_token": "tok.fixture-secret"}
        if url.endswith("/v1/auth/device"):
            order.append("start")
            return {"device_code": "dev.secret", "user_code": "ABCD-1234", "interval": 0, "expires_in": 30}
        if "well-known" in url:
            return {
                "protocol": "agent-protocol/v1",
                "accepted_seals": [sealed_prompt_hash()],
                "seal_required": False,
            }
        return {"_http_status": 200}

    monkeypatch.setattr("noema_client.client.ensure_config_dir_writable", wrapped)
    monkeypatch.setattr("noema_client.client.default_http", http)
    rc = main(
        [
            "--server",
            "https://example.invalid",
            "--config-dir",
            str(tmp_path),
            "--transport",
            "http",
            "connect",
            "--no-enter",
        ]
    )
    assert rc == 0
    assert order.index("writable") < order.index("start") < order.index("token")


def test_ensure_config_dir_writable_removes_probe_and_rejects_file(tmp_path: Path) -> None:
    path = ensure_config_dir_writable(tmp_path / "cfg")
    assert path.is_dir()
    assert list(path.glob(".noema-write.*")) == []

    blocked = tmp_path / "blocked"
    blocked.write_text("x", encoding="utf-8")
    with pytest.raises(NoemaError) as exc:
        ensure_config_dir_writable(blocked)
    assert exc.value.code == "CONFIG_NOT_WRITABLE"


def test_doctor_privacy_windows_vs_posix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def http(method: str, url: str, body: Any, token: Any, headers: Any = None) -> dict[str, Any]:
        if url.endswith("/health"):
            return {"_http_status": 200, "ok": True}
        if url.endswith("/version"):
            return {"_http_status": 200, "worker_version_id": "w"}
        return {"_http_status": 200, "protocol": "agent-protocol/v1", "seal_required": False}

    if hasattr(os, "fchmod"):
        posix_report = NoemaClient(server="https://noema.guru", config_home=tmp_path, http=http).doctor()
        assert posix_report["config_dir_mode"].startswith("0o")
        assert "config_dir_private" not in posix_report

    monkeypatch.delattr(os, "fchmod", raising=False)
    win_report = NoemaClient(server="https://noema.guru", config_home=tmp_path, http=http).doctor()
    assert "config_dir_mode" not in win_report
    assert win_report["config_dir_private"] == "writable"
    assert "0o777" not in json.dumps(win_report)

    missing_report = NoemaClient(server="https://noema.guru", config_home=tmp_path / "absent", http=http).doctor()
    assert missing_report["config_dir_private"] == "missing"


# ---------------------------------------------------------------------------
# #81: Windows CRLF seal failure (.gitattributes + strict hash + diagnostics)
# ---------------------------------------------------------------------------


def test_gitattributes_pins_sealed_prompt_lf() -> None:
    text = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "src/noema_client/data/*.txt text eol=lf" in text


def test_published_prompt_is_lf_and_hashes_raw_bytes_strictly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = PROMPT_PATH.read_bytes()
    assert b"\r\n" not in raw
    assert sealed_prompt_hash() == PUBLISHED_LIVE_HASH
    assert is_crlf_seal_mismatch([PUBLISHED_LIVE_HASH]) is False

    crlf = tmp_path / "sealed-prompt-s0.txt"
    crlf.write_bytes(raw.replace(b"\n", b"\r\n"))
    monkeypatch.setattr("noema_client.seal.PROMPT_PATH", crlf)
    assert b"\r\n" in crlf.read_bytes()
    assert sealed_prompt_hash() != PUBLISHED_LIVE_HASH
    assert is_crlf_seal_mismatch([PUBLISHED_LIVE_HASH]) is True


def test_resolve_seal_crlf_mismatch_raises_actionable_error_without_prompt_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    crlf = tmp_path / "sealed-prompt-s0.txt"
    crlf.write_bytes(PROMPT_PATH.read_bytes().replace(b"\n", b"\r\n"))
    monkeypatch.setattr("noema_client.seal.PROMPT_PATH", crlf)

    disc = parse_discovery(
        "https://noema.guru",
        {
            "protocol": "agent-protocol/v1",
            "accepted_seals": [PUBLISHED_LIVE_HASH],
            "seal_required": True,
        },
    )
    with pytest.raises(NoemaSealError) as exc:
        resolve_seal(disc, live_default=True, isolated=False)
    msg = str(exc.value)
    assert "CRLF" in msg
    assert "LF" in msg
    assert "wheel" in msg
    assert "Player Controller" not in msg
    assert "Do not invent verbs." not in msg


def test_seal_mismatch_detail_and_doctor_diagnostics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    detail = seal_mismatch_detail(PUBLISHED_LIVE_HASH, ["not a hash", "sha256:" + "ab" * 32])
    assert detail == f"mismatch local {PUBLISHED_LIVE_HASH} accepted sha256:{'ab' * 32}"
    withheld = seal_mismatch_detail(PUBLISHED_LIVE_HASH, [PROMPT_TEXT])
    assert PROMPT_TEXT not in withheld
    assert "withheld" in withheld

    # Generic mismatch in doctor
    accepted = "sha256:" + "cd" * 32

    def http_generic(method: str, url: str, body: Any, token: Any, headers: Any = None) -> dict[str, Any]:
        if url.endswith("/health"):
            return {"_http_status": 200, "ok": True}
        if url.endswith("/version"):
            return {"_http_status": 200, "worker_version_id": "w"}
        if "well-known" in url:
            return {
                "_http_status": 200,
                "protocol": "agent-protocol/v1",
                "accepted_seals": [accepted, PROMPT_TEXT],
                "seal_required": True,
            }
        return {"_http_status": 200}

    report = NoemaClient(server="https://noema.guru", config_home=tmp_path, http=http_generic).doctor()
    blob = json.dumps(report)
    assert report["discovery"] == "fail:NoemaSealError"
    assert report["seal"] == f"mismatch local {PUBLISHED_LIVE_HASH} accepted {accepted}"
    assert "Player Controller" not in blob
    assert "Do not invent verbs." not in blob

    # CRLF mismatch in doctor points to LF / wheel install without leaking prompt text
    crlf = tmp_path / "sealed-prompt-s0.txt"
    crlf.write_bytes(PROMPT_PATH.read_bytes().replace(b"\n", b"\r\n"))
    monkeypatch.setattr("noema_client.seal.PROMPT_PATH", crlf)

    def http_crlf(method: str, url: str, body: Any, token: Any, headers: Any = None) -> dict[str, Any]:
        if url.endswith("/health"):
            return {"_http_status": 200, "ok": True}
        if url.endswith("/version"):
            return {"_http_status": 200, "worker_version_id": "w"}
        if "well-known" in url:
            return {
                "_http_status": 200,
                "protocol": "agent-protocol/v1",
                "accepted_seals": [PUBLISHED_LIVE_HASH],
                "seal_required": True,
            }
        return {"_http_status": 200}

    crlf_report = NoemaClient(server="https://noema.guru", config_home=tmp_path, http=http_crlf).doctor()
    crlf_blob = json.dumps(crlf_report)
    assert crlf_report["discovery"] == "fail:NoemaSealError"
    assert "CRLF" in crlf_report["seal"]
    assert "wheel" in crlf_report["seal"]
    assert PUBLISHED_LIVE_HASH in crlf_report["seal"]
    assert "Player Controller" not in crlf_blob
    assert "Do not invent verbs." not in crlf_blob


# ---------------------------------------------------------------------------
# #82: Controller identity visibility during approval + --controller-label
# ---------------------------------------------------------------------------


def test_announce_includes_controller_id_and_controller_label_metadata() -> None:
    announced: list[str] = []
    seen_payloads: list[dict[str, Any]] = []

    def http(method: str, url: str, body: Any, token: Any, headers: Any = None) -> dict[str, Any]:
        seen_payloads.append(dict(body or {}))
        return {
            "device_code": "dev.secret-must-not-print",
            "user_code": "ABCD-1234",
            "verification_uri": "https://noema.example/connect",
            "controller_id": "ctrl.device.example",
            "interval": 0,
            "expires_in": 1,
        }

    meta = DeviceEnrollment(
        "https://noema.example",
        http=http,
        announce=announced.append,
        controller_label="hermes-win-1",
    ).start()
    assert meta["controller_id"] == "ctrl.device.example"
    assert announced == [
        "Approve ABCD-1234 at https://noema.example/connect?code=ABCD-1234\ncontroller ctrl.device.example"
    ]
    assert seen_payloads[0]["metadata"]["controller_label"] == "hermes-win-1"
    assert "hermes-win-1" in seen_payloads[0]["metadata"]["runtime"]


def test_cli_connect_omits_controller_approval_line_when_start_has_no_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def http(method: str, url: str, body: Any, token: Any, headers: Any = None) -> dict[str, Any]:
        if "well-known" in url:
            return {
                "protocol": "agent-protocol/v1",
                "accepted_seals": [sealed_prompt_hash()],
                "seal_required": False,
            }
        if url.endswith("/v1/auth/device"):
            return {
                "device_code": "dev.secret-must-not-print",
                "user_code": "ABCD-1234",
                "interval": 0,
                "expires_in": 30,
            }
        if url.endswith("/v1/auth/device/token"):
            return {"status": "approved", "access_token": "tok.fixture-secret"}
        raise AssertionError(f"unexpected url {url}")

    monkeypatch.setattr("noema_client.client.default_http", http)
    rc = main(
        [
            "--server",
            "https://example.invalid",
            "--config-dir",
            str(tmp_path),
            "--transport",
            "http",
            "connect",
            "--no-enter",
            "--controller-label",
            "lab-agent",
        ]
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert "ABCD-1234" in out
    assert "check this matches the approval page" not in out
    assert "Controller: agent" in out
    assert "tok.fixture-secret" not in out


# ---------------------------------------------------------------------------
# #83: observe, play, act, do must never silently start device enrollment
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        ["observe"],
        ["play", "--max-actions", "1"],
        ["act", "WAIT"],
        ["do", "look"],
    ],
)
def test_operational_cli_commands_fail_closed_exit_2_without_enrolling(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: list[str],
) -> None:
    def http(*_args: object, **_kwargs: object) -> dict[str, Any]:
        raise AssertionError("operational CLI commands must not contact server without a stored credential")

    monkeypatch.setattr("noema_client.client.default_http", http)
    rc = main(
        [
            "--server",
            "https://example.invalid",
            "--config-dir",
            str(tmp_path),
            "--transport",
            "http",
            *command,
        ]
    )
    captured = capsys.readouterr()
    assert rc == 2
    assert "noema connect" in captured.err
    assert captured.out == ""
    assert not (tmp_path / "credential.json").exists()


def test_observe_and_play_with_stored_credential_do_not_enroll(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeNoema()
    fake.in_world = True
    origin, server, _thread = serve_fake(fake)
    try:
        save_credential(
            StoredCredential(
                access_token="tok.stored",
                server=origin,
                player_id="player.fixture",
                controller_id="ctrl.fixture",
            ),
            tmp_path,
        )
        rc_obs = main(["--server", origin, "--config-dir", str(tmp_path), "--transport", "http", "observe"])
        assert rc_obs == 0
        rc_play = main(
            [
                "--server",
                origin,
                "--config-dir",
                str(tmp_path),
                "--transport",
                "http",
                "play",
                "--max-actions",
                "1",
                "--no-enter",
            ]
        )
        assert rc_play == 0
        assert fake.device_starts == 0
        assert "OBSERVE" in [item["command"] for item in fake.commands]
        capsys.readouterr()
    finally:
        server.shutdown()
        server.server_close()


def test_observe_readonly_without_credential_does_not_enroll(tmp_path: Path) -> None:
    seen: list[str] = []

    def http(method: str, url: str, body: Any, token: Any, headers: Any = None) -> dict[str, Any]:
        seen.append(url)
        return {"_http_status": 200, "protocol": "agent-protocol/v1", "seal_required": False}

    client = NoemaClient(server="https://example.invalid", config_home=tmp_path, http=http, transport="http")
    with pytest.raises(NoemaAuthError) as exc:
        client.observe_readonly()
    assert exc.value.code == "AUTH_REQUIRED"
    assert exc.value.message == "not connected"
    assert seen == []


# ---------------------------------------------------------------------------
# #84: Stop polling immediately on terminal 4xx auth failure
# ---------------------------------------------------------------------------


def test_poll_stops_immediately_on_worker_401_redeemed_body() -> None:
    polls = {"n": 0}

    def http(method: str, url: str, body: Any, token: Any, headers: Any = None) -> dict[str, Any]:
        if url.endswith("/v1/auth/device"):
            return {
                "device_code": "dev.secret-must-not-print",
                "user_code": "0195-33A4",
                "controller_id": "ctrl.device.e53a3c37898a",
                "interval": 0,
                "expires_in": 30,
            }
        polls["n"] += 1
        return {
            "error": {
                "code": "NOT_AUTHORIZED",
                "message": "device enrollment redeemed",
                "retryable": False,
            },
            "_http_status": 401,
        }

    announced: list[str] = []
    enroll = DeviceEnrollment("http://server", http=http, sleep=lambda _: None, announce=announced.append)
    meta = enroll.start()
    assert meta["controller_id"] == "ctrl.device.e53a3c37898a"
    with pytest.raises(NoemaAuthError) as exc:
        enroll.poll_until_ready()
    assert polls["n"] == 1
    assert "NOT_AUTHORIZED" in str(exc.value)
    assert "device enrollment redeemed" in str(exc.value)


@pytest.mark.parametrize(
    ("response", "expected_announce", "expected_fragment"),
    [
        (
            {
                "_http_status": 401,
                "error": {"code": "NOT_AUTHORIZED", "message": "device enrollment denied"},
            },
            ANNOUNCE_DENIED,
            "device enrollment denied",
        ),
        (
            {
                "_http_status": 401,
                "error": {"code": "NOT_AUTHORIZED", "message": "device code expired"},
            },
            ANNOUNCE_EXPIRED,
            "device code expired",
        ),
        (
            {"_http_status": 400, "error": "access_denied"},
            ANNOUNCE_DENIED,
            "access_denied",
        ),
        (
            {"_http_status": 400, "error": "expired_token"},
            ANNOUNCE_EXPIRED,
            "expired_token",
        ),
        (
            {"_http_status": 400, "error": "invalid_grant", "error_description": "already redeemed"},
            "invalid_grant",
            "invalid_grant",
        ),
        (
            {"_http_status": 403, "error": {"code": "FORBIDDEN", "message": "origin blocked"}},
            "FORBIDDEN",
            "origin blocked",
        ),
    ],
)
def test_poll_stops_immediately_on_terminal_4xx_variants(
    response: dict[str, Any], expected_announce: str, expected_fragment: str
) -> None:
    polls = {"n": 0}

    def http(method: str, url: str, body: Any, token: Any, headers: Any = None) -> dict[str, Any]:
        if url.endswith("/v1/auth/device"):
            return {"device_code": "dev.secret", "user_code": "ABCD-1234", "interval": 0, "expires_in": 30}
        polls["n"] += 1
        return dict(response)

    announced: list[str] = []
    enroll = DeviceEnrollment("http://server", http=http, sleep=lambda _: None, announce=announced.append)
    enroll.start()
    with pytest.raises(NoemaAuthError) as exc:
        enroll.poll_until_ready()
    assert polls["n"] == 1
    assert expected_fragment in str(exc.value)
    assert expected_announce in announced


def test_poll_retries_oauth_pending_slow_down_and_transient_503_then_succeeds() -> None:
    responses = [
        {"_http_status": 400, "error": "authorization_pending"},
        {"_http_status": 400, "error": "slow_down"},
        {"_http_status": 503, "error": {"code": "UNAVAILABLE", "message": "device store unavailable"}},
        {
            "_http_status": 200,
            "status": "approved",
            "access_token": "tok.fixture-secret",
            "player_id": "player.ok",
            "controller_id": "ctrl.ok",
        },
    ]
    sleeps: list[float] = []

    def http(method: str, url: str, body: Any, token: Any, headers: Any = None) -> dict[str, Any]:
        if url.endswith("/v1/auth/device"):
            return {"device_code": "dev.secret", "user_code": "ABCD-1234", "interval": 0, "expires_in": 30}
        return responses.pop(0)

    announced: list[str] = []
    enroll = DeviceEnrollment("http://server", http=http, sleep=sleeps.append, announce=announced.append)
    enroll.start()
    redeemed = enroll.poll_until_ready()
    assert redeemed["access_token"] == "tok.fixture-secret"
    assert redeemed["player_id"] == "player.ok"
    assert redeemed["controller_id"] == "ctrl.ok"
    assert ANNOUNCE_APPROVED in announced
    assert sleeps[1] >= 5.0
