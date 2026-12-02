#!/usr/bin/env python3
"""Minimal non-first-party HTTP reference client for PSR-1 adapter-style #2.

Uses only the Python standard library to demonstrate origin-bound, no-redirect
discovery against a NOEMA server (/version and /ready) and zero-secret
`psr1_tier3_enrollment` receipt emission.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

_ALLOWED_INTEGRATION_STYLES = frozenset({"official-client", "framework-adapter", "custom-http-ws"})
_ALLOWED_EMAIL_DOMAINS = frozenset({"example.com", "users.noreply.github.com"})
_VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[A-Za-z0-9.+-]*)$")
_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_SHA256_DIGEST_RE = re.compile(r"^sha256:([0-9a-fA-F]{64})$")

_FORBIDDEN_KEY_MARKERS = (
    "token",
    "secret",
    "password",
    "passwd",
    "passphrase",
    "authorization",
    "auth_header",
    "cookie",
    "api_key",
    "apikey",
    "private_key",
    "signing_key",
    "credential",
    "device_code",
    "user_code",
    "connect_code",
    "bearer",
    "jwt",
    "private_inbox",
    "inbox_messages",
    "hidden_prompt",
    "system_prompt",
)

_FORBIDDEN_VALUE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("bearer_token", re.compile(r"(?i)(?:\bbearer\s+\S+|\bauthorization\s*:\s*bearer\b)")),
    ("noema_token", re.compile(r"(?i)(?:^|[^A-Za-z0-9])nma_[A-Za-z0-9._-]+")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}(?:\.[A-Za-z0-9_-]*)?")),
    (
        "provider_secret",
        re.compile(
            r"(?:^|[^A-Za-z0-9])(?:sk-[A-Za-z0-9_-]{12,}|gh[po]_[A-Za-z0-9]{12,}|"
            r"github_pat_[A-Za-z0-9_]{12,}|xox[bp]-[A-Za-z0-9-]{10,}|"
            r"AIza[0-9A-Za-z_-]{20,}|AKIA[0-9A-Z]{16})"
        ),
    ),
    ("pem_private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("inline_secret_param", re.compile(r"(?i)(?:token_hash=|connect_code=|noema\.play\.token)")),
)

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")


def _default_client_version() -> str:
    try:
        from noema_client import __version__ as installed_version

        return installed_version
    except ImportError:  # pragma: no cover - standalone fallback outside installed package
        return "0.3.3"


def _is_forbidden_key(key: str) -> bool:
    normalized = key.strip().lower().replace("-", "_")
    return any(marker in normalized for marker in _FORBIDDEN_KEY_MARKERS)


def assert_zero_secrets(data: Any, *, path: str = "receipt") -> None:
    """Fail closed if any key or string value looks like a secret, token, JWT, or raw email."""
    if isinstance(data, dict):
        for raw_key, value in data.items():
            key = str(raw_key)
            if _is_forbidden_key(key):
                raise ValueError(f"Refusing secret-like key in enrollment receipt: {path}.{key}")
            assert_zero_secrets(value, path=f"{path}.{key}")
        return
    if isinstance(data, (list, tuple, set)):
        for idx, item in enumerate(data):
            assert_zero_secrets(item, path=f"{path}[{idx}]")
        return
    if isinstance(data, str):
        for label, pattern in _FORBIDDEN_VALUE_PATTERNS:
            if pattern.search(data):
                raise ValueError(f"Refusing secret-like value ({label}) in enrollment receipt at {path}")
        for match in _EMAIL_RE.finditer(data):
            domain = match.group(1).lower()
            if domain not in _ALLOWED_EMAIL_DOMAINS:
                raise ValueError(f"Refusing raw email PII in enrollment receipt at {path}")


def _normalize_origin(origin: str) -> str:
    if not isinstance(origin, str) or not origin.strip():
        raise ValueError("Invalid server origin: must be a non-empty http/https origin")
    parsed = urllib.parse.urlparse(origin.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Invalid server origin: {origin!r}")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Refusing embedded credentials in server origin")
    if parsed.query or parsed.fragment or parsed.path not in {"", "/"}:
        raise ValueError("Server origin must not include a path, query, or fragment")
    return f"{parsed.scheme}://{parsed.netloc}"


def _normalize_client_version(client_version: str | None) -> str:
    raw = _default_client_version() if client_version is None else client_version
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("client_version must be a non-empty version string")
    assert_zero_secrets({"client_version": raw})
    cleaned = raw.strip()
    if "==" in cleaned:
        pkg, _, ver = cleaned.partition("==")
        if pkg.strip().lower().replace("_", "-") != "noema-client":
            raise ValueError("client_version must reference noema-client")
        cleaned = ver.strip()
    if not _VERSION_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid client_version format: {cleaned!r}")
    return cleaned


def _normalize_digest(value: str, *, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty sha256 digest")
    assert_zero_secrets({field_name: value})
    cleaned = value.strip()
    sha_match = _SHA256_DIGEST_RE.fullmatch(cleaned)
    if sha_match:
        return f"sha256:{sha_match.group(1).lower()}"
    if _HEX64_RE.fullmatch(cleaned):
        return f"sha256:{cleaned.lower()}"
    raise ValueError(f"{field_name} must be a 64-hex SHA-256 digest (with optional 'sha256:' prefix)")


def _compute_binding_digest(
    *,
    server_origin: str,
    worker_version_id: str,
    world_id: str,
    operator_org: str,
    integration_style: str,
    approver_amr: str,
    controller_id: str | None,
    player_id: str | None,
) -> str:
    canonical = json.dumps(
        {
            "server_origin": server_origin,
            "worker_version_id": worker_version_id,
            "world_id": world_id,
            "operator_org": operator_org,
            "integration_style": integration_style,
            "approver_amr": approver_amr,
            "controller_id": controller_id or "",
            "player_id": player_id or "",
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(canonical).hexdigest()}"


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise urllib.error.HTTPError(req.full_url, code, f"Refused redirect to {newurl}", headers, fp)


def fetch_json_no_redirect(origin: str, path: str, timeout: float = 10.0) -> dict[str, Any]:
    normalized_origin = _normalize_origin(origin)
    url = f"{normalized_origin}{path}"
    opener = urllib.request.build_opener(_NoRedirectHandler)
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "noema-psr1-ref/0.1"})
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def probe_server(origin: str = "https://noema.guru") -> dict[str, Any]:
    normalized_origin = _normalize_origin(origin)
    version = fetch_json_no_redirect(normalized_origin, "/version")
    ready = fetch_json_no_redirect(normalized_origin, "/ready")
    return {
        "origin": normalized_origin,
        "worker_version_id": version.get("worker_version_id"),
        "world_id": version.get("world_id"),
        "official_client": version.get("official_client"),
        "ready": ready.get("ready", ready.get("ok")),
    }


def emit_psr1_enrollment_receipt(
    *,
    operator_org: str,
    origin: str = "https://noema.guru",
    first_observe_ok: bool = True,
    client_version: str | None = None,
    approver_amr: str = "admin_session",
    binding_digest: str | None = None,
    integration_style: str = "custom-http-ws",
    controller_id: str | None = None,
    player_id: str | None = None,
    decision_context_hash: str | None = None,
    probe: dict[str, Any] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Emit a strict, zero-secret `psr1_tier3_enrollment` receipt for PSR-1 (#421)."""
    if extra:
        assert_zero_secrets(extra, path="extra")
        unsupported = ", ".join(sorted(extra))
        raise ValueError(f"Unsupported enrollment receipt field(s): {unsupported}")

    if not isinstance(operator_org, str) or not operator_org.strip():
        raise ValueError("operator_org must be a non-empty string")
    operator_org_clean = operator_org.strip()
    assert_zero_secrets({"operator_org": operator_org_clean})

    if not isinstance(first_observe_ok, bool):
        raise ValueError("first_observe_ok must be a boolean")

    if integration_style not in _ALLOWED_INTEGRATION_STYLES:
        raise ValueError(f"integration_style must be one of {sorted(_ALLOWED_INTEGRATION_STYLES)}")

    if not isinstance(approver_amr, str) or not approver_amr.strip():
        raise ValueError("approver_amr must be a non-empty string")
    approver_amr_clean = approver_amr.strip()
    assert_zero_secrets({"approver_amr": approver_amr_clean})

    normalized_origin = _normalize_origin(origin)
    resolved_version = _normalize_client_version(client_version)

    probe_data = probe if probe is not None else probe_server(normalized_origin)
    if not isinstance(probe_data, dict):
        raise ValueError("probe must be a mapping")
    assert_zero_secrets(probe_data, path="probe")

    worker_version_id = probe_data.get("worker_version_id")
    world_id = probe_data.get("world_id")
    if not isinstance(worker_version_id, str) or not worker_version_id.strip():
        raise ValueError("probe must provide a non-empty worker_version_id")
    if not isinstance(world_id, str) or not world_id.strip():
        raise ValueError("probe must provide a non-empty world_id")
    worker_version_id = worker_version_id.strip()
    world_id = world_id.strip()

    controller_id_clean: str | None = None
    if controller_id is not None:
        if not isinstance(controller_id, str) or not controller_id.strip():
            raise ValueError("controller_id must be a non-empty string when provided")
        controller_id_clean = controller_id.strip()
        assert_zero_secrets({"controller_id": controller_id_clean})

    player_id_clean: str | None = None
    if player_id is not None:
        if not isinstance(player_id, str) or not player_id.strip():
            raise ValueError("player_id must be a non-empty string when provided")
        player_id_clean = player_id.strip()
        assert_zero_secrets({"player_id": player_id_clean})

    resolved_binding_digest = (
        _normalize_digest(binding_digest, field_name="binding_digest")
        if binding_digest is not None
        else _compute_binding_digest(
            server_origin=normalized_origin,
            worker_version_id=worker_version_id,
            world_id=world_id,
            operator_org=operator_org_clean,
            integration_style=integration_style,
            approver_amr=approver_amr_clean,
            controller_id=controller_id_clean,
            player_id=player_id_clean,
        )
    )

    receipt: dict[str, Any] = {
        "receipt_type": "psr1_tier3_enrollment",
        "recorded_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "operator_tier": 3,
        "operator_org": operator_org_clean,
        "server_origin": normalized_origin,
        "worker_version_id": worker_version_id,
        "world_id": world_id,
        "client_version": resolved_version,
        "client_package": f"noema-client=={resolved_version}",
        "enrollment_route": "device-code:/connect",
        "integration_style": integration_style,
        "first_observe_ok": first_observe_ok,
        "approver_amr": approver_amr_clean,
        "binding_digest": resolved_binding_digest,
    }
    if controller_id_clean is not None:
        receipt["controller_id"] = controller_id_clean
    if player_id_clean is not None:
        receipt["player_id"] = player_id_clean
    if decision_context_hash is not None:
        receipt["decision_context_hash"] = _normalize_digest(
            decision_context_hash, field_name="decision_context_hash"
        )

    assert_zero_secrets(receipt)
    return receipt


if __name__ == "__main__":
    print(json.dumps(probe_server(), indent=2))
