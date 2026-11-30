# Living-civilization SDK release qualification

## Qualification boundary, 2026-11-30

Source-only qualification following the owner's source-execution approval. Release,
installation, activation and widening each still require separate approval. No
source or version changes, commit, push, merge, release, installation or live calls
were made by this lane. Tests use local loopback HTTP and serialized WebSocket
fixtures, not production credentials or live worlds.

## Exact pins and authority

- Client checkout: `noema-civilization-client`, branch
  `feat/authenticated-observation`, HEAD
  `d172ded94e3fd67229ccb97b8a386a8a15b878be`.
- Implementation repair ancestor:
  `5ee1dc4cc59243e6dc50f4ce21d0c1e759bf3bd6`.
- Existing Specs checkout: `../noema-civilization-specs`, HEAD
  `41f73d986f259af8184a134db10b9434572b89cb`, commit timestamp
  `2026-11-30T09:34:38-08:00`. Both RFC-0145 and RFC-0147 explicitly say
  **Accepted**, owner decision `2026-11-30T17:27:18.861Z`.
- RFC-0145 file SHA-256:
  `72ab6690c31100f8271d10628dee223c833446499cd7efcc6685befe5266dcda`.
- RFC-0147 file SHA-256:
  `961daecc4d530ea23ee9b5d57e3736e2ab48034faae3b7b50c8aaee753eb4185`.

These are read receipts of the existing checkout, not a claim that remote main,
protected source landing, deployed runtime or installed consumers match it.
Acceptance supersedes earlier Draft status statements, not their historical test
receipts. RFC-0147 permits admitted PAUSED deterministic completion, rejects new
mutations during PAUSED, and requires generic INCIDENT to hold without explicit
applicable completion policy plus unambiguous canonical authority. It adds no SDK
wire field, action permission or version domain. SDK tests do not prove runtime
alarm, writer-fence, canonical storage or recovery behavior.

## Observed qualification

Interpreter: existing scratch
`/Users/appliedalchemylabs/.jcode/scratch/civilization-sdk-venv/bin/python`,
Python **3.14.5**, pip **26.1.1**. Its editable import resolves to this exact
checkout. Declared package support remains Python `>=3.11`, with no runtime
mandatory dependencies and optional `websockets>=13.0`. This run is not a
multi-Python or multi-WebSocket-version matrix.

Artifact root:
`/Users/appliedalchemylabs/.jcode/scratch/civilization-sdk-qualification-20261130/`.

| Artifact | Actual result |
| --- | --- |
| `full-pytest.log` | `python -m pytest -q`: **331 passed, 7 warnings in 48.31s**, no skips or deselections |
| `focused-pytest.log` | **163 passed, 7 warnings in 35.62s**, no skips or deselections |
| `scoped-checks.log` | agent-machine check passes, 14 states / 7 actions, core `sha256:0cd970aa2533`; scoped Ruff says `All checks passed!`; whitespace check passes |
| `packaging.log` | `python -m pip wheel --no-deps --no-build-isolation --wheel-dir "$ARTIFACT_ROOT/dist" .` succeeds without installation |
| `wheel-import.log` | isolated `python -I` imports directly from the wheel, exported `NoemaClient` and `ObservationIdentity` import, exact keyword-only readonly defaults verified |
| `dist/noema_client-0.2.0-py3-none-any.whl` | 67,606 bytes, SHA-256 `93d89e236a528c0f2e3ce6af43c8fa4c2ef587cb0da8453d31231a16181dffa5`, 35 archive members |

Focused command selects `test_observation_identity.py`,
`test_observe_readonly.py`, `test_client.py`, `test_act_result_rejection.py`,
`test_transport_security.py`, `test_credential_expiry.py`,
`test_credential_origin.py` and `test_play_stop_reasons.py` under `tests/`.
Scoped Ruff selects `client.py`, `observations.py`, `identity.py`, `protocol.py`
under `src/noema_client/` and the two observation test files. Full-suite coverage
count remains 331, matching the prior repair receipt rather than adding tests.
Seven pytest cleanup warnings concern the shared scratch pytest garbage tree,
not assertion failures. No unrelated cleanup or permission changes were made.

Direct wheel import was rerun successfully after an initial shell quoting error
in the diagnostic command. The wheel has no `py.typed` marker, matching the
absence of a tracked marker in this source. No claim of PEP 561 qualification is
made. No package was installed, and version `0.2.0` is existing metadata, not a
new release designation. The wheel is a scratch candidate artifact, not a signed,
published or reproducibly rebuilt release.

## Accepted-contract and compatibility check

The existing API matches RFC-0145's exact opt-in:
`NoemaClient.observe_readonly(*, require_identity=False, expected_genesis_id=None)`.
It always sends `OBSERVE` with
`arguments.observation_schema="noema.hosted-observation/1"`, including nonstrict
calls, with `retries=0`. It does not enroll, repair membership, call
`ensure_in_world` or submit `ENTER_WORLD`. Strict binding compares authenticated
credential/session/socket Player and Controller IDs, selected world and expected
genesis before publishing state. Failed binding restores session fields while
retaining live socket AUTH_ACK principal constraints. Repeated mismatch stays
denied and corrected metadata can recover on the same socket.

HTTP loopback and serialized WebSocket tests cover explicit selection, legacy
fallback, schema rejection without fallback mutation, identity mismatch and state
preservation, terminal authorization failure and legacy reconnect/resume.
Existing `observe()` and mutating commands do not send the selector. Existing
`observe()` may auto-enter on `NOT_IN_WORLD`, so it is not a no-entry probe. Old
servers may ignore selection and return legacy data. Nonstrict readonly calls
can parse that data without claiming authenticated persistence scope, whereas
strict calls abstain. Terminal authorization denials do not trigger reconnect
with the same credential. This is SDK consumer qualification, not proof that an
actual server publishes or fully validates the complete hosted wire schema.

## Release gate and limitations

**Qualified for source evidence only.** Root must retain separate approvals for
release, install, activation and widening. Before any approved release, bind the
reviewed source, owning CI, accepted Specs revision and actual runtime/consumer
compatibility receipts to the intended artifact. Before activation, separately
qualify deployment authentication, recovery dependencies, staged health and
stop checks. No production compatibility, mounted runtime HTTP/WebSocket parity,
canonical recovery, live freshness or sustained civilization effectiveness can
be inferred from these local tests or RFC acceptance. Preserve all earlier
receipts in `docs/authenticated-observation.md` and `docs/handoff/NEXT.md`.
