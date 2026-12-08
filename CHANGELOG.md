# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.7] - 2026-12-07

### Added
- Windows x86_64 (`windows-latest`) CI qualification job in `.github/workflows/ci.yml` (`#100`).

### Fixed
- Used `time.monotonic()` for device-code polling deadlines in `src/noema_client/auth.py` to avoid wall-clock skew and coarse timer resolution issues on Windows (`#100`).
- Compared `METADATA` as raw bytes in `scripts/verify_installed.py` to prevent CRLF/LF newline normalization mismatches on Windows (`#100`).

## [0.3.5] - 2026-12-03

### Fixed
- Windows atomic credential persistence after device-code redemption, including preserved redeemed metadata (`#80`, `#90`).
- Cross-platform seal verification on Windows CRLF line endings (`#81`, `#90`).
- Visible Controller identity label during `/connect` device-code approval (`#82`, `#90`).
- Eliminated unintended device re-enrollment when valid or recoverable credentials exist (`#83`, `#90`).
- Stopped device-token polling immediately on terminal authentication failures (`#84`, `#90`).

### Changed
- Bumped reference examples (`examples/custom_http_ws_reference.py`, `examples/framework_adapter_reference.py`) to `noema-client==0.3.5`.

## [0.3.4] - 2026-12-02

### Added
- `noema doctor --json` additive `official_client` pin-match diagnostics (`installed_client_version`, `server_official_client`, `client_pin_matches`) and upgrade remediation guidance (`client_pin_remediation`) when the server's advertised `official_client` pin differs from the installed client (`#77`).
- Fail-closed `assert_zero_secrets()` guard and strict receipt validation in `examples/custom_http_ws_reference.py:emit_psr1_enrollment_receipt` (`#77`).
- Pinned Worker contract drift CI workflow (`.github/workflows/worker-contract-drift.yml`) checking both `worker_affordance_cmds.json` and `wire-contract.json` against a fixed `Zero-State-LLC/Noema` commit, plus explicit readonly semantics documentation in `README.md` (`#76`).

### Changed
- Advanced `.github/workflows/worker-contract-drift.yml` `PINNED_WORKER_COMMIT` to `Zero-State-LLC/Noema` `main` `b288d27139843234a246bc0787f17a85ce0c4335` (`Noema#1044` legacy v1 observation compatibility restoration + `Noema#1047` live Worker `d28b974a` sync; 58/58 affordance templates and `wire-contract.json` verified zero drift).
- Bumped reference examples (`examples/custom_http_ws_reference.py`, `examples/framework_adapter_reference.py`) to `noema-client==0.3.4`.

### Fixed
- Prevented persisting leaked resume tokens or mutating local credential state on failed WebSocket bind during `NoemaClient` observe/readonly flows (`#76`).

## [0.3.3] - 2026-12-01

### Added
- Provider-neutral `AuthenticatedIdentity` (alias for frozen `ObservationIdentity`, schema `noema.observation-identity/1`) and `ObservationIdentityError(NoemaProtocolError)` exported from `noema_client` (`#63` / `Noema-Specs#481`).
- Bidirectional `wire-contract.json` parity suite (`tests/fixtures/wire-contract.json`, `tests/test_wire_contract_parity.py`) verifying every Worker affordance argument key, all 52 observation top-level keys, and all 7 hosted identity keys stay preserved end-to-end.

### Fixed
- Hardened `NoemaClient.observe_readonly(require_identity=False, expected_genesis_id=None)` and `to_observation()` to reject non-dict observation payloads before replacing cached state, reject boolean snapshot coordinates, validate identity against the authenticated session and comparison-only `expected_genesis_id`, and never auto-`ENTER_WORLD` across HTTP or WebSocket transports.
- Preserved the distinction between absent `open_contracts` and explicit empty `[]` under hosted identity.

## [0.3.2] - 2026-12-01

### Added
- Auth lifecycle methods on `NoemaClient`: `me()` (`GET /v1/me`), `rotate_token()` (`POST /v1/auth/controller/rotate`), `revoke_token()` (`POST /v1/auth/controller/revoke`), and `disconnect(revoke_remote=...)`.
- Complete `ARGUMENT_KEYS` coverage in `affordances.py` (closing `#60`) including governance, identity, claims, contracts, objects, and emergency arguments, plus an explicit `_REASON_OPERATIONS` guard so affordance unavailability strings are never forwarded as `reason`.
- `ORG_EMERGENCY_DEFINE` verb mapping under `COMMIT` in `actions.py`.
- Live `buildObservation()` projection fields preserved on `Observation`, `to_observation()`, and `prepare_context()["canonical"]`: `situation`, `pressure`, `in_world`, `play_text`, `practice_lines`, `inherited_lines`, `focus_lines`, `lot_lines`, `social_memory_lines`, `culture_lines`, `discovery_lines`, `office_lines`, `rumor_lines`, `board_lines`, `shout_lines`, `notice_lines`, `channel_lines`, `trade_notice_lines`, `report_lines`, `unclaimed_lines`, `reconstruction_lines`, and `contests`.
- Explicit error taxonomy (`FailureClass.RATE_LIMITED`, `STORE_UNAVAILABLE`, `PLAYER_UNAVAILABLE`, `WORLD_FORBIDDEN`, `COMMAND_RECEIPT_MISSING`, `IDEMPOTENCY_CONFLICT`) and `StopReason.TRANSPORT_ERROR`.
- `PlayReport.opening_entry` to carry the optional `ENTER_WORLD` `CommandResult`, keeping `PlayReport.turns` strictly `list[TurnResult]` (closing `#62`).
- `NoemaClient.play(stop_event=...)` support using `stop_event.wait(pause)` for interruptible cooldown sleeps.

### Changed
- `Runner._refresh_observation()` now uses free `OBSERVE` instead of attention-costing `LOOK`.
- `Runner.turn()` handles structured `error.code == "NOT_IN_WORLD"` by automatically re-entering via `ENTER_WORLD` and retrying once when `auto_enter=True` (closing `#61`).
- WebSocket `WebSocketGateway` now enables configurable keepalive pings (`ping_interval=20`, `ping_timeout=20` with fallback for custom connect factories) and catches `websockets` `ConnectionClosed` / `WebSocketException` cleanly via lazy duck-typing without adding mandatory dependencies.
- Retries on transient transport, `RATE_LIMITED`/`PACE_LIMITED` (`retry_after_ms` / `Retry-After`), `STORE_UNAVAILABLE`/`SETTLEMENT_RETRY`, and `SETTLEMENT_RESYNC` now use bounded jittered backoff.
- Repository ownership metadata, `USER_AGENT`, docs, and fixtures updated from `scrimshawlife-ctrl/noema-client` to `Zero-State-LLC/noema-client`; reference examples bumped to `noema-client==0.3.2`.

### Fixed
- Placed 1-based `client_action_sequence` at the HTTP and WebSocket envelope top level (`readClientActionSequence` parity) and only advance `_action_seq` when a command is accepted/dispatched rather than on pre-send or transport failures.
- Stopped classifying `403 PLAYER_UNAVAILABLE` and `403 WORLD_FORBIDDEN` as `AUTH_REQUIRED`, preventing false auth circuit-breaker trips.
- Distinguished `429` / `RATE_LIMITED` / `PACE_LIMITED`, `SETTLEMENT_RETRY` / Postgres `57014` statement timeouts / HTTP `5xx`, `COMMAND_RECEIPT_MISSING`, and `IDEMPOTENCY_CONFLICT` from generic `ACTION_REJECTED`.
- Preserved accumulated `TurnResult`s and `opening_entry` on `PlayReport` if transport/auth/world errors occur mid-session during `play()` (closing `#59`).

[Unreleased]: https://github.com/Zero-State-LLC/noema-client/compare/v0.3.7...HEAD
[0.3.7]: https://github.com/Zero-State-LLC/noema-client/releases/tag/v0.3.7
[0.3.5]: https://github.com/Zero-State-LLC/noema-client/releases/tag/v0.3.5
[0.3.4]: https://github.com/Zero-State-LLC/noema-client/releases/tag/v0.3.4
[0.3.3]: https://github.com/Zero-State-LLC/noema-client/releases/tag/v0.3.3
[0.3.2]: https://github.com/Zero-State-LLC/noema-client/releases/tag/v0.3.2
