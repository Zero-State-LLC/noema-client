# NEXT: authenticated readonly observation candidate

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
