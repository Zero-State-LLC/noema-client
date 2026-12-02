"""Sealed prompt bytes stay raw. Doctor explains a mismatch without the prompt."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from noema_client.client import NoemaClient
from noema_client.seal import (
    PROMPT_PATH,
    PUBLISHED_LIVE_HASH,
    seal_mismatch_detail,
    sealed_prompt_hash,
)

ROOT = Path(__file__).resolve().parents[1]
PROMPT_TEXT = PROMPT_PATH.read_text(encoding="utf-8")


def test_gitattributes_pins_sealed_prompt_lf() -> None:
    text = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "src/noema_client/data/*.txt text eol=lf" in text


def test_published_prompt_is_lf_and_hashes_raw_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    raw = PROMPT_PATH.read_bytes()
    assert b"\r\n" not in raw
    assert sealed_prompt_hash() == PUBLISHED_LIVE_HASH

    crlf = tmp_path / "sealed-prompt-s0.txt"
    crlf.write_bytes(raw.replace(b"\n", b"\r\n"))
    monkeypatch.setattr("noema_client.seal.PROMPT_PATH", crlf)
    assert b"\r\n" in crlf.read_bytes()
    assert sealed_prompt_hash() != PUBLISHED_LIVE_HASH


def test_seal_mismatch_detail_omits_prompt_text() -> None:
    detail = seal_mismatch_detail(
        PUBLISHED_LIVE_HASH,
        ["not a hash", "sha256:" + "ab" * 32],
    )
    assert detail == f"mismatch local {PUBLISHED_LIVE_HASH} accepted sha256:{'ab' * 32}"
    assert "Player Controller" not in detail
    withheld = seal_mismatch_detail(PUBLISHED_LIVE_HASH, [PROMPT_TEXT])
    assert PROMPT_TEXT not in withheld
    assert "withheld" in withheld
    assert "Player Controller" not in withheld


def test_doctor_reports_seal_mismatch_hashes(tmp_path: Path) -> None:
    accepted = "sha256:" + "cd" * 32

    def http(method: str, url: str, body: Any, token: Any, headers: Any = None) -> dict[str, Any]:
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

    report = NoemaClient(server="https://noema.guru", config_home=tmp_path, http=http).doctor()
    blob = json.dumps(report)
    assert report["discovery"] == "fail:NoemaSealError"
    assert report["seal"] == f"mismatch local {PUBLISHED_LIVE_HASH} accepted {accepted}"
    assert "Player Controller" not in blob
    assert "Do not invent verbs." not in blob
