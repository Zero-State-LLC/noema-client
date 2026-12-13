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

A transport retry keeps the command, cycle, request ID, idempotency key and action sequence. After a process restart the application must reconcile its pending command before deciding again. The SDK has no durable outbox. Never replace a failed guarded vote with ordinary WAIT. The Runner may refresh its observation but does not re-enter and replay a guarded vote on NOT_IN_WORLD.

A server can reject a stale or duplicate vote with STALE_HEAD, invalid input with INVALID_REQUEST, or an unsupported tempo with FORBIDDEN. An older gateway may reject the command outright. Check the returned error before choosing a new action. Only the server decides whether a vote settled.
