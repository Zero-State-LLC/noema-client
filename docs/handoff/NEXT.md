# Worker contract handoff

**OBSERVED · 2026-12-12** — [The workflow](../../.github/workflows/worker-contract-drift.yml) records the exact Noema revision for the Controller's compatibility checks. The revision identifies the tested contract. Deployment evidence belongs to Noema. Historical receipts below describe earlier releases.

**OBSERVED** — From this repository, run `python scripts/sync_worker_contract.py --noema ../Noema` with the pinned object present locally. The check compares [the client fixture](../../tests/fixtures/wire-contract.json) byte for byte with the Git object. Uncommitted changes in the adjacent checkout have no effect.

**INFERRED · Review procedure** — To take a new contract, select a reviewed full Noema commit in a clean, detached checkout. Run `python scripts/sync_worker_contract.py --noema ../Noema --write "$(git -C ../Noema rev-parse HEAD)"`. Inspect the workflow and wire fixture diff. Run `python scripts/check_worker_contract.py --noema ../Noema` and `python -m pytest -q`. Classify any changed command templates separately, preserving the behavioral samples. The generator never changes the classifications or client behavior.

## Interleaved observations · RFC-0145

**OBSERVED** · The contract job runs the [Controller comparison](../../tests/observation_sessions.py) against the same Worker checkout as the wire fixture. The [fixture adapter](../../tests/worker_observations.mjs) uses Noema’s local transport harness. Each run creates two synthetic Agent Players with distinct Controllers in one test world. The SDK serializes OBSERVE through its HTTP and WebSocket gateways in separate runs. The harness passes the requests to the Worker in memory.

| Round | First Controller | Second Controller |
|---|---|---|
| 1 | OBSERVED · Explicit schema | Legacy |
| 2 | OBSERVED · Legacy | Explicit schema |
| 3 | OBSERVED · Unsupported schema | Explicit schema |
| 4 | OBSERVED · Explicit schema | Unsupported schema |
| 5 · Reopen both transports | OBSERVED · Legacy | Legacy |
| 6 | OBSERVED · Explicit schema | Explicit schema |

**OBSERVED** · Each explicit selection checks world, Genesis, Player and Controller against the fixture’s stored metadata and session. Cycle and sequence come from the snapshot before each request. The legacy check examines the original projection before SDK normalization. The low-level unsupported request must return INVALID_REQUEST. The [regression cases](../../tests/test_observation_sessions.py) include wrong-session responses, stale coordinates and extra legacy fields.

**OBSERVED** · With the client installed in its development environment, run the following checks locally. The second command executes code from the supplied checkout. Use Node 24 and a clean Noema checkout at the reviewed workflow revision for the pinned comparison.

```sh
python -m pytest -q tests/test_observation_sessions.py
python tests/observation_sessions.py ../Noema
```

**NOT_COMPUTABLE** · These serial interleavings cannot establish concurrent network scheduling, live socket resumption, deployment status or external enrollment. Reopening creates a fresh gateway. The comparison does not exercise a network outage.

---

## Historical · SDK release receipt

### Publication & handoff receipt (2026-12-02 14:55Z)

- **`noema-client==0.3.4` is live on PyPI:** Released from `57e885ec2afae60bd978c24e9e6b8857fa52a732` (PR `#78`, tag `v0.3.4`, publish workflow `46878164336` succeeded in 1m18s with digital attestations; `noema_client-0.3.4-py3-none-any.whl` and `noema_client-0.3.4.tar.gz` verified live on `https://pypi.org/pypi/noema-client/0.3.4/json`).
- **What `0.3.4` ships:** `#76` (pinned Worker contract drift CI workflow, readonly observation docs, fail-safe credential handling on failed WS bind), `#77` (`noema doctor --json` additive `official_client` live-pin match & upgrade remediation diagnostics + fail-closed `assert_zero_secrets()` in `examples/custom_http_ws_reference.py:emit_psr1_enrollment_receipt`), and `PINNED_WORKER_COMMIT` advanced to `Noema@b288d27139843234a246bc0787f17a85ce0c4335` (58/58 templates + `wire-contract.json` zero drift).
- **Live deployment & Orin boundaries (unchanged):** Live production Worker remains `d28b974a-ea19-470d-868a-020d5bbee5ac` (`official_client: noema-client==0.3.3`; `0.3.4` is wire-compatible). Physical Jetson Orin remains on the active `0.3.3` canary (`m01`/`m04`/`m05`, `Noema-Orin@ba83743`). Promoting `official_client` pin on Cloudflare or upgrading Orin to `0.3.4` requires separate explicit deploy/rollout approval.
- **Companion repos synced on `origin/main`:** `Noema@4e42b88` (`#1048–#1053`: full offline `PSR-2`, `N12` candidate packet, `v0.7 LEARN`, and `v1.0` dry-run spine), `Noema-Specs@78fc203` (Draft `#494@fda50ce` held per `#1040` deferral), `Noema-Orin@ba83743`.

---

## Historical: SDK 0.3.0 published and installed inactive, activation gated

### Inactive installation receipt (2026-11-30 22:47Z)

- Operator separately approved a reversible isolated inactive m03 installation at `2026-11-30T22:01:57.303Z`, explicitly no service restart or activation. Exact published SDK wheel `9cb416d0` plus reviewed Orin wheel `cb14c852` are installed in new private `~/noema-inactive-m03-THY3CMwG/.venv`, not the running production environment.
- Actual physical aarch64/Python 3.12.3 acceptance passed: installed Orin CLI/default/Phase II safety at 22:07:36Z, and this SDK's exact 29 package members/METADATA/credential-free refusals/sandbox preservation at 22:08:42Z. Details and boundaries: [installed-path-harness.md](../qualification/installed-path-harness.md).
- Two rounds of independent review found unchecked-hash and sourceless bytecode and actual-metadata-path gaps in the initial verifier. Each was reproduced with assertion REDs and repaired without changing any package artifact. Startup-hook refusal was added the same way. 24 focused tests pass with all original 13 retained. Final actual-host SDK and Orin acceptance both passed at **22:47:27Z**, and the production-preservation comparison passed again at 22:47:28Z. Final helper hashes and bounded evidence are in the qualification document.
- Production SDK remains 0.2.0. All six resident PIDs, restart counts, start metadata and public installed package bytes were identical before/after. No unit/configuration, private state, dashboard selection, live observation, migration, restart or world action occurred. Rollback is leaving the disjoint candidate unselected.
- SDK **0.3.1** was released at 22:34:06Z from `d7e0886` (publish workflow succeeded; wheel and sdist on PyPI). Its only behavior change is #68, room-contract array presence. The inactive candidate stays pinned to the approved 0.3.0 wheel. Moving it to 0.3.1 needs its own approval and fresh verification of the release-built wheel.
- Parent Orin #310 stays open. Bounded live entrypoint, trusted hardware/backend controls, authenticated private charter/migration/stop preflight and **separate single-resident activation approval** remain gates. Installation is not activation authority or live effectiveness. Historical publication-only statements below are superseded by this receipt.

## Historical publication receipt (2026-11-30 21:45Z)

- Publication explicitly approved at `2026-11-30T21:42:09.781Z`. Official release `v0.3.0` published at `21:43:11Z`, exact SDK source `9a8ba2818407082376ebeee7156318972cc7bfe9`. Workflow **46519675021** succeeded, including **331 tests passed in 40.53s**.
- Public wheel and sdist downloaded without installation. Registry sizes/hashes, wheel RECORD and all 29 package members match qualified source. Isolated public-wheel metadata, CLI/user-agent and readonly API import pass. Exact public artifact hashes, evidence and boundaries: [published-0.3.0.md](../qualification/published-0.3.0.md). Earlier local artifact hashes below are historical, not registry artifacts.
- Orin source prerequisites normally merged in PR #314 as `4103fef9e27aacd22be866435d712fc6ab71b5cc`, all 13 post-merge CI jobs passed. No production installation, service restart, private migration, activation or fleet widening occurred. Live dashboard remains unchanged by publication.
- **Next decision:** separately approve reversible isolated inactive m03 installation. Preserve the existing production SDK 0.2.0 environment and private state. Bounded live entrypoint, trusted hardware/private authenticated preflight, installation rollback/default verification and explicit canary activation remain later gates. No enrollment, new Player, live world commands, maintenance-role changes or activation are authorized by this publication. Rollout parent `Zero-State-LLC/Noema-Orin#310` remains open.

## Historical pre-publication qualification

## Current SDK release qualification (2026-11-30 20:11Z)

- Exact existing candidate `d172ded94e3fd67229ccb97b8a386a8a15b878be` qualified using the existing scratch `civilization-sdk-venv` Python 3.14.5: **331 passed, 7 cleanup warnings in 48.31s**, no skips/deselections. Focused HTTP/WebSocket and legacy regressions: **163 passed, 7 cleanup warnings in 35.62s**. Scoped Ruff, agent-machine and whitespace checks pass.
- Existing Specs checkout `41f73d986f259af8184a134db10b9434572b89cb` records RFC-0145 and RFC-0147 **Accepted** by owner decision `2026-11-30T17:27:18.861Z`. Earlier Draft statements below are historical, not the current contract status. Acceptance does not prove landing or deployed compatibility.
- Scratch wheel `noema_client-0.2.0-py3-none-any.whl` builds with no dependency installation. SHA-256 `93d89e236a528c0f2e3ce6af43c8fa4c2ef587cb0da8453d31231a16181dffa5`; isolated direct-wheel imports and exact readonly API defaults pass. No `py.typed` marker exists in the source/wheel, so no PEP 561 qualification is claimed.
- Full exact pins, commands, artifacts, compatibility boundaries and remaining gates: `docs/qualification/living-civilization-release.md`. Source only: no source/version edits, commits, push, merge, release, install or live calls. Separate release/install/activation/widen approvals remain mandatory. The three owned documentation files are frozen for root integration.

## Current repair and qualification (2026-11-30 16:13Z)

- PR #64 source `5ee1dc4cc59243e6dc50f4ce21d0c1e759bf3bd6` repairs independent finding4741806257 after three assertion RED failures. Authenticated WebSocket Player/Controller constraints survive rejected-observation session rollback. Repeated mismatches remain denied; credentials lacking cached IDs recover when a later response is corrected on the same socket. No API, permissions or reconnect-policy expansion.
- OBSERVED exact repair: **331 tests passed**,50.19 s, owning REVIEW guard and scoped Ruff/diff checks pass.163 focused tests include repeated identity mismatch/recovery and legacy reconnect/resume. Full exact-head CI passed and fresh independent receipt7284318287 found no major issues on5ee1dc4. These are source receipts, not release approval.
- Actual runtime/SDK/Orin HTTP campaign validates selected raw response against complete Draft Specs hosted schema. Isolated archived physical Orin qualification paired SDK5ee1dc4 with Orin e688e97:892 tests passed, zero skips,135.162 s, no installation or live world calls. Foundation48 and PhaseII13 retain both-host evaluator evidence, not live effectiveness.
- Owning contract Specs PR483 complete schema25ee4ae has green build and independent no-major-issues receipt7284193058, but remains Draft/unaccepted. Runtime PR1008 and Orin PR308 are source-only candidates. Do not release, deploy, install or activate on these source receipts. Preserve legacy default observations, no-entry readonly semantics and independent recovery gates.

## Historical initial qualification

2026-11-30 15:57Z. Source-only continuation, not a release or approval.

## Exact candidate

- Branch `feat/authenticated-observation`, base main `2dbe95394631b2eefb9a84fc10549f249d9a2ee3`.
- Qualified source `dcb9f0a7ef811db92562cc81e1ccaddbb661cb3b`, issue #63. Owning Draft contract: Noema-Specs#481/#482, PR #483, RFC-0145.
- `observe_readonly()` explicitly selects `arguments.observation_schema: noema.hosted-observation/1`, uses only OBSERVE with zero retries, and never auto-enters. Strict identity binds server evidence to credential/session identity and expected scope before publishing state. Legacy observe and mutating requests do not opt in.
- Terminal WebSocket authorization denial does not reconnect with the same credential. Existing transient reconnect/resume semantics remain covered.

## OBSERVED qualification

Repository state machine reached REVIEW at 15:56:23Z after **328 tests passed in 47.00 s**, plus the agent-machine check. No deselection or skipped SDK tests. Seven pytest cleanup warnings concerned a pre-existing unrelated Aspire ACL test directory under the shared scratch pytest root, not failing SDK assertions. No permission changes or cleanup of that unrelated directory were attempted. Scoped Ruff and whitespace checks pass.

The earlier 316-pass receipt predates explicit negotiation and is historical. New negotiation tests captured ten assertion failures before repair; 67 new and 137 combined transport/client regression tests then passed. Details and exact commands: `docs/authenticated-observation.md`.

Local verification uses an isolated scratch venv with this checkout editable-installed and generated ignored `egg_info` metadata. No global or production installation. The private temporary-directory verification recipe now works on GNU and BSD systems while retaining the exact 0700 check and cleanup assertions.

## Next actions and gates

Fetch current candidate PR CI and independent review, repair findings tests-first, and keep the owning full hosted schema/actual runtime campaign synchronized. Default package version 0.2.0 is not evidence of released support for this new capability. Do not publish a client release, accept a Draft RFC, merge without the applicable grant, deploy a runtime or activate Orin based on local tests. Runtime recovery, authenticated deployment qualification and explicit fleet rollout remain separate dependencies.
