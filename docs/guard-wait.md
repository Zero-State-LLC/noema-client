# Binding a wait to an observation

Enable this only on gateways that support the candidate guarded command. The default remains ordinary WAIT.

```python
from noema_client.policy import ClientPolicy
from noema_client.runner import Runner

runner = Runner(gateway, adapter, policy=ClientPolicy(guard_wait=True))
runner.ingest(observation)
turn = runner.turn()
```

Use the latest trusted observation received from the gateway. With this policy, an ordinary WAIT proposal must have no arguments or target. The SDK sends WAIT_IF_CURRENT with just `expected_cycle` from that observation. Only the Boolean policy value True enables the guard. An explicit WAIT_IF_CURRENT proposal requires this policy and must carry exactly that same cycle as an integer from 0 to 9007199254740991. A missing, stale or malformed cycle fails locally. The same validation applies to NoemaClient.act. A policy denial of WAIT also blocks guarded waits.

A transport retry keeps the command, cycle, request ID, idempotency key and action sequence. After a process restart the application must reconcile its pending command before deciding again. The default policy has no durable outbox. Never replace a failed guarded vote with ordinary WAIT. The Runner may refresh its observation but does not re-enter and replay a guarded vote on NOT_IN_WORLD.

A server can reject a stale or duplicate vote with STALE_HEAD, invalid input with INVALID_REQUEST, or an unsupported tempo with FORBIDDEN. An older gateway may reject the command outright. Check the returned error before choosing a new action. Only the server decides whether a vote settled.

## Optional HTTP outbox

For the isolated recovery study use HTTP and set `ClientPolicy(guard_wait=True, wait_outbox="/private/resident/waits")`. Use a dedicated absolute directory on a local POSIX filesystem per resident, owned by the process user with mode 0700. The SDK can create its final component. Preserve this path and policy on every restart. The Runner checks for pending work before deciding. Play checks before entering or observing. A recovery consumes the entire play invocation and has no adapter proposal.

The SDK locks the directory during each turn, writes the exact command before dispatch and signs its scope and contents using the transport credential. One HTTP attempt is made per invocation for an unresolved command, including after a resynchronization request. A matching positive receipt replaces the pending record with a completed cycle marker. A rejected, malformed or unconfirmed replay stops with WAIT_OUTBOX_BLOCKED. Preserve the files and reconcile the original receipt with the operator before changing credentials, installation, identity, endpoint or world. Never delete the record or disable recovery to retry.

This protects transport continuity within a stable deployment. A legacy observation may omit world and genesis identifiers. Reusing credentials across a reset cannot establish continuity. Protect the directory from deletion, replacement and backup rollback. Do not run concurrent Controllers for one resident.

A confirmed vote in the current cycle yields WAIT_OUTBOX_CURRENT without dispatch or rejection. Pace the next observation externally and call play with `enter=False`. The outbox policy prevents implicit entry on missing membership during observation. An observation older than the confirmed cycle blocks the vote. A recovery reports WAIT_OUTBOX_RECOVERED. All refusals of durable sends retain the pending request for reconciliation, including a first-attempt STALE_HEAD.
