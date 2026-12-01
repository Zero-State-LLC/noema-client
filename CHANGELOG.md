# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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

[Unreleased]: https://github.com/Zero-State-LLC/noema-client/compare/v0.3.2...HEAD
[0.3.2]: https://github.com/Zero-State-LLC/noema-client/releases/tag/v0.3.2
