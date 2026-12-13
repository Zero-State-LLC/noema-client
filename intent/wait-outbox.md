# Recover one guarded HTTP wait

## Problem

Process death between dispatch and acknowledgement loses the request identity.

## Outcome

An optional private outbox reconciles the original request before another decision.

## Users

Controllers with a dedicated per-resident directory and a compatible HTTP gateway.

## Constraints

No stored token, no replay through another endpoint and no new world rules. Retain unresolved requests on ambiguous responses.

## Open questions

How long does each deployment retain receipts? Never infer settlement from elapsed time.
