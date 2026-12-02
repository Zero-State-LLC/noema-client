"""observe and play must not start device enrollment when no credential is stored."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fake_server import FakeNoema, serve_fake

from noema_client.cli import main
from noema_client.client import NoemaClient
from noema_client.config import StoredCredential, save_credential
from noema_client.errors import NoemaAuthError


def test_observe_and_play_exit_without_enrolling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def http(*_args: object, **_kwargs: object) -> dict[str, Any]:
        raise AssertionError("observe/play must not contact the server without a credential")

    monkeypatch.setattr("noema_client.client.default_http", http)
    for command in (["observe"], ["play", "--max-actions", "1"]):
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
        assert rc == 1
        assert "No credential found. Run `noema connect`." in captured.err
        assert captured.out == ""


def test_observe_with_stored_credential_does_not_enroll(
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
        rc = main(["--server", origin, "--config-dir", str(tmp_path), "--transport", "http", "observe"])
        captured = capsys.readouterr()
        assert rc == 0
        assert fake.device_starts == 0
        assert "No credential found" not in captured.err
        assert [item["command"] for item in fake.commands] == ["OBSERVE"]
    finally:
        server.shutdown()
        server.server_close()


def test_play_with_stored_credential_does_not_enroll(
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
        rc = main(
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
        captured = capsys.readouterr()
        assert rc == 0
        assert fake.device_starts == 0
        assert "No credential found" not in captured.err
        assert "OBSERVE" in [item["command"] for item in fake.commands]
        assert not any(item["command"] == "ENTER_WORLD" for item in fake.commands)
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
