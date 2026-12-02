"""Credential writes and doctor privacy on platforms without POSIX fchmod."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from noema_client.cli import main
from noema_client.client import NoemaClient
from noema_client.config import StoredCredential, ensure_config_dir_writable, save_credential
from noema_client.errors import NoemaError
from noema_client.seal import sealed_prompt_hash


def test_private_write_survives_missing_fchmod(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(os, "fchmod", raising=False)
    path = save_credential(StoredCredential(access_token="secret-token"), tmp_path)
    assert json.loads(path.read_text(encoding="utf-8"))["access_token"] == "secret-token"
    assert not list(tmp_path.glob("*.tmp"))


def test_private_write_survives_fchmod_attribute_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: object, **_kwargs: object) -> None:
        raise AttributeError("module 'os' has no attribute 'fchmod'")

    monkeypatch.setattr(os, "fchmod", boom)
    path = save_credential(StoredCredential(access_token="secret-token"), tmp_path)
    assert json.loads(path.read_text(encoding="utf-8"))["access_token"] == "secret-token"


def test_connect_stores_credential_when_fchmod_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: object, **_kwargs: object) -> None:
        raise AttributeError("module 'os' has no attribute 'fchmod'")

    monkeypatch.setattr(os, "fchmod", boom)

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
            return {"status": "approved", "access_token": "tok.fixture-secret", "player_id": "player.fixture"}
        return {"_http_status": 200}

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
    stored = json.loads((tmp_path / "credential.json").read_text(encoding="utf-8"))
    assert stored["access_token"] == "tok.fixture-secret"


def test_connect_refuses_unwritable_config_before_device_token(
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
    assert order.index("writable") < order.index("start")
    assert order.index("start") < order.index("token")


def test_doctor_without_posix_fchmod_reports_writability_not_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delattr(os, "fchmod", raising=False)

    def http(method: str, url: str, body: Any, token: Any, headers: Any = None) -> dict[str, Any]:
        if url.endswith("/health"):
            return {"_http_status": 200, "ok": True}
        if url.endswith("/version"):
            return {"_http_status": 200, "worker_version_id": "w"}
        return {"_http_status": 200, "protocol": "agent-protocol/v1", "seal_required": False}

    client = NoemaClient(server="https://noema.guru", config_home=tmp_path, http=http)
    report = client.doctor()
    assert "config_dir_mode" not in report
    assert report["config_dir_private"] == "writable"
    blob = json.dumps(report)
    assert "0o777" not in blob
    assert "0o700" not in blob

    missing = NoemaClient(server="https://noema.guru", config_home=tmp_path / "absent", http=http)
    assert missing.doctor()["config_dir_private"] == "missing"


def test_doctor_posix_still_reports_config_dir_mode(tmp_path: Path) -> None:
    if not hasattr(os, "fchmod"):
        pytest.skip("POSIX mode bits are absent on this platform")

    def http(method: str, url: str, body: Any, token: Any, headers: Any = None) -> dict[str, Any]:
        if url.endswith("/health"):
            return {"_http_status": 200, "ok": True}
        if url.endswith("/version"):
            return {"_http_status": 200}
        return {"_http_status": 200, "protocol": "agent-protocol/v1", "seal_required": False}

    report = NoemaClient(server="https://noema.guru", config_home=tmp_path, http=http).doctor()
    assert report["config_dir_mode"].startswith("0o")
    assert "config_dir_private" not in report


def test_ensure_config_dir_writable_removes_probe(tmp_path: Path) -> None:
    path = ensure_config_dir_writable(tmp_path / "cfg")
    assert path.is_dir()
    assert list(path.glob(".noema-write.*")) == []


def test_ensure_config_dir_writable_rejects_a_file(tmp_path: Path) -> None:
    blocked = tmp_path / "blocked"
    blocked.write_text("x", encoding="utf-8")
    with pytest.raises(NoemaError) as exc:
        ensure_config_dir_writable(blocked)
    assert exc.value.code == "CONFIG_NOT_WRITABLE"
