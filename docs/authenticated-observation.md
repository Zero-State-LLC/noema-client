# Authenticated observation (candidate source only)

As of 2026-11-30T20:11Z, RFC-0145 and RFC-0147 are **Accepted** in the existing
Specs checkout `41f73d986f259af8184a134db10b9434572b89cb`, with the owner decision
at `2026-11-30T17:27:18.861Z`. This candidate implements the RFC-0145 identity
extension, but acceptance is not release, installation, activation or widening
approval. Current exact-source qualification and artifacts are recorded in
`docs/qualification/living-civilization-release.md`. Earlier proposed/Draft
wording and receipts below describe their historical source-lane context.

## Read without entering

```python
from noema_client import NoemaClient

client = NoemaClient(world_id="world.selected")
observation = client.observe_readonly(
    require_identity=True,
    expected_genesis_id="genesis.expected",
)
identity = observation.identity
assert identity is not None
# Bind persistence only after the method returns successfully.
scope = (identity.world_id, identity.genesis_id, identity.player_id)
```

`NoemaClient.observe_readonly(*, require_identity=False,
expected_genesis_id=None)` sends the existing `OBSERVE` command with `retries=0`
and `arguments.observation_schema="noema.hosted-observation/1"`. This explicit
versioned opt-in is always sent, including when `require_identity=False`. It
selects the proposed hosted observation wire schema without adding fields to the
closed generic legacy observation schema. The wire-schema selector is distinct
from the response's `identity_schema="noema.observation-identity/1"` marker.
It never enrolls, calls `ensure_in_world`, or submits
`ENTER_WORLD`. Missing membership and denied, expired or revoked authorization
are surfaced rather than repaired. Existing transport-level handshake and
normalization and OBSERVE resync handling still apply. HTTP and WebSocket
observations use the same parser.

**Compatibility risk:** existing `observe()` intentionally retains automatic
`ENTER_WORLD` on `NOT_IN_WORLD`. Do not use it as a non-mutating persistence probe.
The CLI is unchanged by this SDK lane. Existing `observe()` and mutating calls
do not send the new observation-schema selector. An old server that ignores the
selector may still return a legacy observation: a nonstrict read-only call can
accept it, while `require_identity=True` abstains. Unsupported-schema or schema
validation failures are surfaced without retrying a legacy request, entering the
world or replacing observation/session state.

## Metadata and validation

`Observation.identity` is either `None` for an unversioned legacy response or an
immutable `ObservationIdentity`, exported from `noema_client`. Its fields are
`identity_schema`, `world_id`, `genesis_id`, `player_id`, `controller_id`, `profile`,
`protocol`, `cycle`, `sequence`, and optional `revision`. Supported literals are
`noema.observation-identity/1`, `hosted`, and `agent-protocol/v1`. Identifiers are
1 through 256 characters, without boundary whitespace or control characters.
Snapshot coordinates are nonnegative integers, not booleans.

`to_observation(dictionary)` only parses syntax. It does not authenticate a
response, verify a signature, grant admission, or set an authenticated/trusted
boolean. Public readiness, configuration, expected genesis and world prose are
never fallback sources for metadata. The extension is all-or-nothing when its
version marker is present. Unknown versions, invalid fields and conflicting
`world`, `self`, or `self_id` aliases fail with `NoemaProtocolError`.

The client compares response identity with every available credential/session
Player and Controller ID, including the live WebSocket gateway's AUTH_ACK
principal independently of published session fields, the selected world and the
expected genesis when provided. Strict mode needs existing authorization and
authenticated Player and Controller context. Existing identity is pinned across
subsequent read-only observations: losing it or changing its scope fails rather
than silently rebinding. All validation occurs before replacing
`client.observation` or
publishing session world/cycle. Failed binding/validation restores session fields.
The live gateway retains its authenticated socket principal separately from that
rollback. Later read-only calls still validate against those AUTH_ACK IDs, even
if a credential lacks cached IDs. A corrected observation can recover on the
same socket. Only after successful validation are socket transport/principal
fields republished into the session. Observation dictionaries never supply this
authentication context.
Errors include `OBSERVATION_IDENTITY_REQUIRED`, `_INVALID`, `_UNSUPPORTED`, and
`_MISMATCH`, all protocol failures. Authorization failures retain their typed
authentication failure when supplied by the transport.

`observation.world` preserves the display name. `observation.raw` preserves the
server dictionary without injecting metadata. With identity,
`prepare_context(...)["canonical"]` carries canonical `world` and `world_id`,
separate `world_name`, and the identity fields. Without identity, legacy display
`world` behavior is unchanged. No private cognition or persistence dependency is
introduced.

For negotiated observations, the Controller projection includes `open_contracts`
and the local `open_contracts_observed: true` marker only if the server supplied
an array. A supplied empty array is distinct from an omitted or non-array field.
The marker says only that the array was present; consumers must still validate
its rows and room scope. It is not a wire field, authority to act, or evidence
of why a contract disappeared. The typed `Observation.open_contracts` remains
a list and the unnegotiated projection is unchanged.

## Verification boundaries

Tests exercise syntax, legacy compatibility, selected-world/Player/Controller/
genesis mismatches, state preservation and identity loss. Actual HTTP loopback
requests and WebSocketGateway serialized frames exercise the normalization
boundaries. They are local deterministic fixtures, not live-world qualification
or proof of runtime publication. Terminal WebSocket authorization regressions
are also checked at the frame boundary. Full-suite and Ruff results are reported
with the handoff, including pre-existing baseline findings.

### Initial source-lane evidence, 2026-11-30 (before terminal-auth repair)

- Assertion RED before implementation: identity tests 11 failed (missing typed
  identity and no rejection), read-only tests 8 failed (missing method).
- Focused owned-lane verification: 43 passed, 4 deselected in 5.02s. The four
  deselections are terminal WebSocket authorization cases, checked separately.
- Terminal WebSocket regression: `TOKEN_EXPIRED` and `TOKEN_REVOKED` pass.
  `NOT_AUTHORIZED` and `AUTH_REQUIRED` expose existing reconnect behavior even
  with `retries=0`. Transport integration belongs to the coordinator, not this
  source lane initially. These failures were the RED for the scoped repair below.
- Full current suite using
  `/Library/Frameworks/Python.framework/Versions/3.14/bin/python3 -m pytest -q`:
  **301 passed, 7 failed in 52.10s**. In addition to the two transport regressions,
  four existing skill-recipe cases require GNU `stat -c` on macOS, and the version
  metadata test lacks an installed `noema-client` distribution in this interpreter.
- Focused Ruff on all seven owned Python files: **All checks passed!** Repository
  Ruff baseline has two unrelated findings: unused `os` in `.agents/machine.py`
  and E402 in `tests/test_skill_install.py`. `git diff --check` passed.

No CLI changes, release, version promotion, deployment, live Player command,
commit, push or shared-machine transition was performed by this lane. Local
fixture evidence does not remove protocol acceptance or rollout gates.

### Scoped terminal-authorization repair

The coordinator expanded this lane to `src/noema_client/protocol.py` only.
Terminal command authorization denials now surface immediately instead of
reauthenticating or reconnecting with the same credential. The existing transient
exception retry/reconnect loop, resync handling, idempotency and legacy policy
configuration are unchanged. No new transport was introduced.

WebSocket errors with `NOT_AUTHORIZED`, `AUTH_REQUIRED`, `TOKEN_EXPIRED` or
`TOKEN_REVOKED` are classified as `FailureClass.AUTH_REQUIRED` even without an
HTTP status hint. Both ERROR frames and rejected command-result bodies are
covered. The read-only SDK surfaces these as `NoemaAuthError` without replacing
observation/session state. Default retry budgets do not turn these terminal
denials into repeated authentication attempts.

Additional assertion RED: **12 failed** before this repair, checking typed auth
failures and both response envelopes with a nonzero retry budget. After repair,
all new tests plus the relevant legacy suites passed: **125 passed in 27.93s**,
with no deselection. That command covered `test_observation_identity.py`,
`test_observe_readonly.py`, `test_client.py`, `test_act_result_rejection.py`,
`test_transport_security.py`, `test_credential_expiry.py` and
`test_play_stop_reasons.py`. In particular, the existing dropped-connection
reconnect/resume test still passes. GNU-stat recipes and version metadata were
not modified. The earlier full-suite result above is historical, not a claim
that the repaired source was full-suite verified.

The final isolated new-test run passed **55 tests in 3.67s**, with no deselection.
Ruff on all eight owned Python files reported **All checks passed!**, and
`git diff --check` passed. All owned files are frozen for coordinator integration.

### Coordinator integration receipt and explicit wire-schema opt-in

On 2026-11-30 the coordinator reported a full integration run of **316 passed in
40.10s** under the root virtual environment after the coordinator's portable
macOS skill-check recipe fix and editable `egg_info` environment setup. This is
an attributed coordinator receipt for the pre-opt-in source, not a rerun by this
SDK lane. The earlier 301-pass/7-failure result above remains historical evidence
of the original environment and terminal-auth defects. This SDK lane did not
modify the recipes or version metadata.

The closed generic wire-schema compatibility finding led to an explicit
`OBSERVE` argument selecting `noema.hosted-observation/1`. Assertion RED before
the send change: **10 failed, 2 passed, 31 deselected in 6.66s**. The failures
compared actual serialized HTTP and WebSocket arguments `{}` with the required
selector, in strict and nonstrict calls, old-server legacy responses and schema
rejections. The two already-passing tests verified legacy `observe()` and `WAIT`
do not opt in. All cases assert no `ENTER_WORLD`; schema failures preserve state
without a fallback request. Candidate source remains unreleased and unaccepted.

After the readonly-send-only change, all **67 new tests passed in 10.17s** with
no deselection. All new tests plus relevant legacy transport, reconnect, client,
credential and policy suites passed: **137 passed in 34.13s**. Ruff for the two
Python files changed in this revision reported **All checks passed!** and
`git diff --check` passed. Only `client.py`'s read-only send,
`tests/test_observe_readonly.py` and this document changed in this revision.
All owned files are frozen again for coordinator integration.

### Socket principal lifetime repair, 2026-11-30

Independent review found that an initial read-only call could lazily authenticate
a socket, reject its observation and restore old session fields while retaining
the socket. The next call lost the AUTH_ACK comparison: credential IDs matching
the observation but conflicting with AUTH_ACK could then be accepted, or a
credential without cached IDs could remain stuck at `AUTH_REQUIRED` even after
the response was corrected.

Actual serialized-frame repeated-call tests captured **3 assertion failures in
2.36s** before production edits. Both Player and Controller mismatch tests lost
the rejection on the second identical call; the missing-credential-ID recovery
test failed on the corrected second response. The repair uses the existing live
`WebSocketGateway` principal as an independent comparison/strict-context source.
No gateway reset, new trust flag, response-derived authentication or transport
retry change is introduced. Failed observations still leave the published
observation and every session field unchanged. Successful recovery republishes
the authenticated socket's transport/principal metadata only after validation.

All candidate observation tests plus legacy client, action-result, transport
security, credential expiry/origin and stop-policy suites passed: **163 passed in
37.57s**. This includes existing socket drop/reconnect and resume coverage. Scoped
Ruff reported **All checks passed!** and `git diff --check` passed. Full guards,
handoff and commits remain coordinator-owned. Only `client.py`,
`tests/test_observe_readonly.py` and this document changed for this repair.
