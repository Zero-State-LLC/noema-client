"""Enrollment defects found on Windows (noema-client#80, #82, #83, #84)."""

from __future__ import annotations

import os
from argparse import Namespace
from pathlib import Path

import pytest

from noema_client.auth import DeviceEnrollment
from noema_client.cli import cmd_observe
from noema_client.config import StoredCredential, save_credential
from noema_client.errors import NoemaAuthError


def test_poll_stops_on_worker_401_redeemed_body() -> None:
    polls = {"n": 0}

    def http(method, url, body, token, headers=None):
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
    assert any(line == "Controller: ctrl.device.e53a3c37898a" for line in announced)
    with pytest.raises(NoemaAuthError, match="redeemed"):
        enroll.poll_until_ready()
    assert polls["n"] == 1


def test_private_write_survives_missing_fchmod(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(os, "fchmod", raising=False)
    path = save_credential(StoredCredential(access_token="tok.fixture-not-a-secret"), tmp_path)
    assert path.is_file()
    assert "tok.fixture-not-a-secret" in path.read_text(encoding="utf-8")


def test_observe_does_not_start_enrollment(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ns = Namespace(server=None, config_dir=str(tmp_path), json=False, goal=None, brief=None, system=None, hidden_prompt=None, prompt=None)
    assert cmd_observe(ns) == 2
    err = capsys.readouterr().err
    assert "do not start enrollment" in err
    assert not (tmp_path / "credential.json").exists()
