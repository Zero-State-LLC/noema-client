# Offline installed-path acceptance harness

The root operator alone may install the approved wheel into a new inactive environment.
This harness does not install, enroll, discover, call a server, or inspect any existing
credential/private-state location. It is not live connectivity or canary qualification.

After the separately approved inactive installation, run from outside the source checkout:

```sh
CANDIDATE/bin/python -I -B /absolute/path/scripts/verify_installed.py \
  --wheel /absolute/path/noema_client-0.3.0-py3-none-any.whl \
  --sha256 APPROVED_PUBLIC_WHEEL_SHA256 \
  --prefix /absolute/path/CANDIDATE
```

Use the exact published wheel hash from `published-0.3.0.md`, not a locally rebuilt wheel.
The command requires isolated Python and disabled bytecode, clears inherited environment
variables, and blocks socket audit events before SDK import. SDK import and distribution
metadata must resolve under the supplied interpreter prefix. All installed package members
must equal the wheel's exact member set and bytes. Only caches inside `__pycache__` are
exempt, because a private cache prefix means they are never read. Sourceless `.pyc` files
elsewhere are importable, so they count as drift. Distribution
METADATA must also equal the wheel. The wheel itself must match the explicitly pinned hash.

A fresh disposable HOME/XDG/config sandbox contains only a sentinel and empty config.
The harness verifies the installed CLI rejects a forbidden `--hidden-prompt` attach flag
with exit status 2, strict readonly observation fails with `AUTH_REQUIRED` without any
credential, and isolated gateway binding fails with `ADMIN_REQUIRED` using an in-memory
synthetic noncredential. It verifies sandbox file bytes, modes, symlink targets and directory
membership remain unchanged. No real credential is supplied or read. The CLI probe checks
local forbidden-flag rejection, not network discovery or authenticated CLI attach.

A successful command emits JSON with `ok: true`, the member count, version, approved hash,
and four fail-closed/sandbox booleans. Failure returns status 1. These receipts prove local
installed-package equivalence and the enumerated offline paths only. They do not prove
production defaults, rollback, service wiring, live identity, deployment compatibility,
private migration safety, or permission to activate a canary.

Worker validation on 2026-11-30: `tests/test_verify_installed.py` has 13 passing offline
regressions, including changed/extra/missing/symlink package members, duplicate wheel members,
sandbox drift, socket audit denials and rejection of nonisolated verifier invocation.

Root's complete SDK suite also passed **344 tests, zero skips, 7 existing cleanup
warnings in 47.02 s**. Scoped Ruff, machine and whitespace checks passed. Runtime
package source and release version were not changed by this harness/handoff work.

## Independent-review repair

The initial 22:08:42Z receipt above is preserved as a historical checkpoint.
PR #69 review `6121596397` demonstrated that `-B` disables bytecode writes but
still reads unchecked-hash caches, and that checking `dist.locate_file('')`
checks the site root rather than the actual metadata anchor. Neither initial
check alone established the intended installed-byte equivalence.

Three assertion REDs were captured against unchanged verifier source before the
repair. The repaired script chooses a new empty private bytecode lookup directory
before SDK import and rejects symlink components in the concrete metadata
anchor and METADATA file before reading them. The original 13 tests remain
unchanged. The focused suite now has **20 passing tests**, including an actual
unchecked-hash cache containing version 9.9.9 with restored wheel-identical
source, external and internal metadata-directory/file symlinks, clean installed
candidate and unchanged candidate bytes. The real import reports the source version,
never the cached 9.9.9. Source package files and published wheels are not changed.

A second review on `a8bd950` (finding `4746419061`) showed a distinct gap. A sourceless
package `noema_client/_version/__init__.pyc` shadows the verified `_version.py`, and the
cache prefix does not affect sourceless imports. The old filter skipped every `.pyc`, so
acceptance passed while the imported SDK reported 9.9.9. One assertion RED was captured
before the repair. The verifier now locates the package with `find_spec` without running
it, compares every importable member before any SDK code runs, and exempts only
`__pycache__` caches. It also refuses `.pth`, `sitecustomize` and `usercustomize` entries
in candidate site directories, after three assertion REDs. That check detects drift only:
such a hook would already have run in the verifier's own interpreter.

Final verifier SHA-256:
`fc1c8adbefe701aa7a81671e78debfa3048a167b73ad7700f827cc8e74af532d`.
The focused suite has **24 passing tests**, with all original 13 unchanged. The installed
fixture reads its version from the checked-out source, so the tests stay valid across
releases (they first hard-coded 0.3.0 and failed CI once main moved to 0.3.1). Root reran
this exact helper against the already installed physical candidate at **22:47:27Z**:
exit 0, all 29 package members, version 0.3.0 and all four fail-closed/sandbox booleans
true. The production comparison at 22:47:28Z again confirmed unchanged public package
bytes, all six resident processes/restarts, and no executable using the candidate. The
22:24:16Z run of intermediate helper `b3fae57e` is superseded. Complete owning-guard and
fresh review receipts belong on the PR. No reinstall, service selection, private
migration or activation is authorized or performed by these repairs.

## Root physical installed-candidate acceptance, 2026-11-30

The operator separately approved reversible isolated inactive m03 installation at
`2026-11-30T22:01:57.303Z`, explicitly without restart or activation. Root created
`~/noema-inactive-m03-THY3CMwG/.venv` on the physical Linux aarch64 Orin, using
Python 3.12.3, the exact published SDK wheel and reviewed Orin wheel. Installation
was offline with a cleared environment and `--no-index --no-deps --no-cache-dir`.
The existing production venv was neither replaced nor selected away.

At **22:08:42Z**, the actual candidate interpreter ran this script with `-I -B`
from the private candidate directory, using the local public-wheel copy and exact
SHA-256 `9cb416d074d110c553777d912ccbe9a6b80cafe23d7150c2fa5efafca873232e`.
It returned exit 0 and:

```json
{"cli_unsafe_flag_refused":true,"isolated_admin_required":true,"ok":true,"package_members":29,"readonly_auth_required":true,"sandbox_unchanged":true,"version":"0.3.0","wheel_sha256":"9cb416d074d110c553777d912ccbe9a6b80cafe23d7150c2fa5efafca873232e"}
```

The separate Orin installed verifier passed at 22:07:36Z, including safe defaults,
synthetic CLI and Phase II exit 4 before official-client/private-root access.
Public installed production package bytes and all six resident PIDs, restart
counts, start times and unit path metadata were identical before/after. Production
SDK remains **0.2.0**. These are bounded local installation checks, not live
connectivity or effectiveness. No private state, credentials, unit/configuration,
service selection, restart, dashboard deployment, migration or world action was
involved. Rollback is leaving the disjoint candidate unselected. Operational
receipt: Orin `docs/agency/rollout/INACTIVE-INSTALLATION.md`, issue #322; parent
Orin #310 remains open. Bounded live entrypoint, hardware/backend controls,
authenticated private preflight and separate canary activation approval remain.
