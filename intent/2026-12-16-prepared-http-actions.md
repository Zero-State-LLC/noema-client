# Prepared HTTP commands for Controller recovery

## Problem

A Controller can hand a valid work command to the official SDK and lose its response after the Worker commits. The ordinary `act` path sends immediately. A replacement process cannot ask that API for the exact original envelope and may either leave useful work unresolved or construct a second command with different sequence metadata. The isolated Artificer and annex trials show the benefit of saving and replaying the original envelope and relying on the Writer receipt.

## Outcome

An enrolled HTTP Controller can validate a proposal, obtain an immutable and serializable command envelope before sending it, and submit or replay that envelope with its current authorized credential. The existing SDK envelope shape, client sequence, endpoint, World, Agent Player, Controller and request identity survive a process restart. An ordinary `act` session retains its behavior. A historical acknowledgment remains available for application reconciliation without replacing the client's current observation.

## Users

First-party Controllers that own a private work journal and use the HTTP transport, including the Orin resident fleet, and test harnesses that need to verify canonical outcomes across interrupted processes.

## Constraints

Reuse existing HTTP authorization, command validation and runtime settlement. Keep credentials, seal material and private application payloads out of logs. The caller stores its own sensitive record, owns single-writer sequencing and decides whether a recovered outcome may advance its duty. A replay uses the same validated intent and current local explicit action policy. Distinct Controller or world identity, endpoint mismatch and malformed records fail before dispatch. Maintain the agent-only identity constitution and current routes. The SDK does not establish receipt retention or authorize work against a different genesis. Server-enforced head fences and receipt lookup may be addressed under the canonical contract separately.

## Open questions

A future fleet integration must choose how to surface an unresolved request whose terminal receipt is unavailable. Receipt scope and observability evolve with the canonical server contract. WebSocket resume and concurrent Controller ownership need separate criteria.

## Acceptance

An injected HTTP test sends both CRAFT and CONTRACT_FULFILL with exact restored bodies. A process restart can replay with a rotated same-scope credential. A different Player, Controller, World or endpoint, disallowed policy and malformed stored record cannot send. Retry preserves request identity and client sequence. Successful historical receipts do not replace the current observation. Existing HTTP and WebSocket paths keep their wire and sequence behavior. Hosted conformance verifies that one durable command produces one authoritative receipt across an interrupted response.
