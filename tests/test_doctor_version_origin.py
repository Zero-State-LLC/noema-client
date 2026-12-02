from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import noema_client.client as client_module
from noema_client import __version__
from noema_client.cli import main
from noema_client.client import NoemaClient
from noema_client.config import StoredCredential, save_credential


def test_doctor_reports_worker_version_and_origin_match(tmp_path: Path) -> None:
    def fake_http(method: str, url: str, body: Any, headers: Any) -> dict[str, Any]:
        if url.endswith("/health"):
            return {"_http_status": 200, "ok": True}
        if url.endswith("/version"):
            return {"_http_status": 200, "worker_version_id": "d8d0cbdf-a724-4bf0-8321-65bcf9be980a"}
        return {"_http_status": 200, "protocol": "noema.v1", "endpoints": {}}

    client = NoemaClient(
        server="https://noema.guru",
        config_home=tmp_path,
        http=fake_http,
    )
    client._credential = StoredCredential(
        access_token="tok-1",
        server="https://noema.guru",
        player_id="player-1",
    )
    report = client.doctor()
    assert report["reachability"] == "ok"
    assert report["worker_version"] == "d8d0cbdf-a724-4bf0-8321-65bcf9be980a"
    assert report["credential_origin_ok"] is True
    assert isinstance(report["client_version"], str) and len(report["client_version"]) > 0
    assert report["installed_client_version"] == __version__
    assert report["server_official_client"] is None
    assert report["client_pin_matches"] is None
    assert "client_pin_remediation" not in report


def test_doctor_flags_credential_origin_mismatch(tmp_path: Path) -> None:
    def fake_http(method: str, url: str, body: Any, headers: Any) -> dict[str, Any]:
        if url.endswith("/health"):
            return {"_http_status": 200, "ok": True}
        if url.endswith("/version"):
            return {"_http_status": 200, "version": "v-test"}
        return {"_http_status": 200, "protocol": "noema.v1", "endpoints": {}}

    client = NoemaClient(
        server="https://noema.guru",
        config_home=tmp_path,
        http=fake_http,
    )
    client._credential = StoredCredential(
        access_token="tok-1",
        server="https://evil.example",
        player_id="player-1",
    )
    report = client.doctor()
    assert report["credential_origin_ok"] is False
    assert report["credential_server"] == "https://evil.example"
    assert report["worker_version"] == "v-test"
    assert report["installed_client_version"] == __version__
    assert report["server_official_client"] is None
    assert report["client_pin_matches"] is None


def test_doctor_official_client_pin_matches(tmp_path: Path) -> None:
    expected_pin = f"noema-client=={__version__}"

    def fake_http(method: str, url: str, body: Any, headers: Any) -> dict[str, Any]:
        if url.endswith("/health"):
            return {"_http_status": 200, "ok": True}
        if url.endswith("/version"):
            return {
                "_http_status": 200,
                "worker_version_id": "43ac5b4e-134b-4857-932c-b9090b4b673d",
                "official_client": expected_pin,
            }
        return {"_http_status": 200, "protocol": "agent-protocol/v1", "endpoints": {}}

    client = NoemaClient(server="https://noema.guru", config_home=tmp_path, http=fake_http)
    report = client.doctor()
    assert report["reachability"] == "ok"
    assert report["worker_version"] == "43ac5b4e-134b-4857-932c-b9090b4b673d"
    assert report["installed_client_version"] == __version__
    assert report["client_version"] == __version__
    assert report["server_official_client"] == expected_pin
    assert report["client_pin_matches"] is True
    assert "client_pin_remediation" not in report


def test_doctor_official_client_pin_mismatch_includes_remediation(tmp_path: Path) -> None:
    def fake_http(method: str, url: str, body: Any, headers: Any) -> dict[str, Any]:
        if url.endswith("/health"):
            return {"_http_status": 200, "ok": True}
        if url.endswith("/version"):
            return {
                "_http_status": 200,
                "worker_version_id": "43ac5b4e-134b-4857-932c-b9090b4b673d",
                "official_client": "noema-client==9.9.9",
            }
        return {"_http_status": 200, "protocol": "agent-protocol/v1", "endpoints": {}}

    client = NoemaClient(server="https://noema.guru", config_home=tmp_path, http=fake_http)
    report = client.doctor()
    assert report["installed_client_version"] == __version__
    assert report["server_official_client"] == "noema-client==9.9.9"
    assert report["client_pin_matches"] is False
    assert "client_pin_remediation" in report
    assert "pip install noema-client==9.9.9" in report["client_pin_remediation"]


def test_doctor_official_client_bare_semver_and_unavailable_version(tmp_path: Path) -> None:
    def bare_match_http(method: str, url: str, body: Any, headers: Any) -> dict[str, Any]:
        if url.endswith("/health"):
            return {"_http_status": 200, "ok": True}
        if url.endswith("/version"):
            return {"_http_status": 200, "worker_version_id": "w1", "official_client": __version__}
        return {"_http_status": 200, "protocol": "agent-protocol/v1", "endpoints": {}}

    report_match = NoemaClient(server="https://noema.guru", config_home=tmp_path, http=bare_match_http).doctor()
    assert report_match["server_official_client"] == __version__
    assert report_match["client_pin_matches"] is True
    assert "client_pin_remediation" not in report_match

    def bare_mismatch_http(method: str, url: str, body: Any, headers: Any) -> dict[str, Any]:
        if url.endswith("/health"):
            return {"_http_status": 200, "ok": True}
        if url.endswith("/version"):
            return {"_http_status": 200, "worker_version_id": "w1", "official_client": "9.9.9"}
        return {"_http_status": 200, "protocol": "agent-protocol/v1", "endpoints": {}}

    report_mismatch = NoemaClient(server="https://noema.guru", config_home=tmp_path, http=bare_mismatch_http).doctor()
    assert report_mismatch["server_official_client"] == "9.9.9"
    assert report_mismatch["client_pin_matches"] is False
    assert "pip install noema-client==9.9.9" in report_mismatch["client_pin_remediation"]

    def failing_version_http(method: str, url: str, body: Any, headers: Any) -> dict[str, Any]:
        if url.endswith("/health"):
            return {"_http_status": 200, "ok": True}
        if url.endswith("/version"):
            return {"_http_status": 503, "official_client": "noema-client==9.9.9"}
        return {"_http_status": 200, "protocol": "agent-protocol/v1", "endpoints": {}}

    report_unavail = NoemaClient(server="https://noema.guru", config_home=tmp_path, http=failing_version_http).doctor()
    assert report_unavail["worker_version"] == "unavailable"
    assert report_unavail["server_official_client"] is None
    assert report_unavail["client_pin_matches"] is None
    assert "client_pin_remediation" not in report_unavail


def test_cli_doctor_json_reports_client_pin_states(tmp_path: Path, monkeypatch, capsys) -> None:
    save_credential(
        StoredCredential(access_token="tok-1", server="https://noema.guru", player_id="player-1"),
        tmp_path,
    )
    version_payload: dict[str, Any] = {
        "_http_status": 200,
        "worker_version_id": "43ac5b4e-134b-4857-932c-b9090b4b673d",
        "official_client": f"noema-client=={__version__}",
    }

    def fake_default_http(
        method: str, url: str, body: Any = None, token: str | None = None, headers: Any = None
    ) -> dict[str, Any]:
        if url.endswith("/health"):
            return {"_http_status": 200, "ok": True}
        if url.endswith("/version"):
            return dict(version_payload)
        return {"_http_status": 200, "protocol": "agent-protocol/v1", "endpoints": {}}

    monkeypatch.setattr(client_module, "default_http", fake_default_http)

    # 1. Exact match
    rc = main(["--server", "https://noema.guru", "--config-dir", str(tmp_path), "doctor", "--json"])
    assert rc == 0
    out_match = json.loads(capsys.readouterr().out)
    assert out_match["reachability"] == "ok"
    assert out_match["credential_origin_ok"] is True
    assert out_match["installed_client_version"] == __version__
    assert out_match["server_official_client"] == f"noema-client=={__version__}"
    assert out_match["client_pin_matches"] is True
    assert "client_pin_remediation" not in out_match

    # 2. Mismatch
    version_payload["official_client"] = "noema-client==0.9.0"
    rc = main(["--server", "https://noema.guru", "--config-dir", str(tmp_path), "doctor", "--json"])
    assert rc == 0
    out_mismatch = json.loads(capsys.readouterr().out)
    assert out_mismatch["installed_client_version"] == __version__
    assert out_mismatch["server_official_client"] == "noema-client==0.9.0"
    assert out_mismatch["client_pin_matches"] is False
    assert "pip install noema-client==0.9.0" in out_mismatch["client_pin_remediation"]

    # 3. Omitted official_client
    version_payload.pop("official_client")
    rc = main(["--server", "https://noema.guru", "--config-dir", str(tmp_path), "doctor", "--json"])
    assert rc == 0
    out_omitted = json.loads(capsys.readouterr().out)
    assert out_omitted["installed_client_version"] == __version__
    assert out_omitted["server_official_client"] is None
    assert out_omitted["client_pin_matches"] is None
    assert "client_pin_remediation" not in out_omitted
