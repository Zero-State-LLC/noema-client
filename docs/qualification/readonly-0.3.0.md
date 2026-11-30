# Readonly SDK 0.3.0 artifact qualification

Recorded 2026-11-30. Local artifact qualification only, not publication, installation, deployment, or activation approval.

## Source and scope

- Checkout: `/Users/appliedalchemylabs/.jcode/scratch/noema-civilization-client`.
- Branch: `feat/readonly-release-0.3.0`, initially clean at `53d3df75528091e01c9781a56d3495ac44320eed`, equal to the local `origin/main` reference. No network fetch was performed.
- Runtime change: only `src/noema_client/_version.py`, `0.2.0` to `0.3.0`. No API, observation behavior, protocol, permissions, or Orin changes.
- This is a new candidate version because 0.2.0 is already published, per the assigned release work order. The registry was not contacted and publication is not claimed.
- Interpreter: `/Users/appliedalchemylabs/.jcode/scratch/civilization-sdk-venv/bin/python`, Python 3.14.5, setuptools 84.2.1. Existing environment only, no dependency installation.

## Commands and observed results

From the checkout, using `PY=/Users/appliedalchemylabs/.jcode/scratch/civilization-sdk-venv/bin/python` and `OUT=/Users/appliedalchemylabs/.jcode/scratch/readonly-sdk-0.3.0`:

```sh
"$PY" -c 'from setuptools.build_meta import build_wheel; print(build_wheel("/Users/appliedalchemylabs/.jcode/scratch/readonly-sdk-0.3.0"))'
"$PY" -m pytest -q
"$PY" -I "$OUT/verify_wheel.py"
"$PY" -m ruff check src/noema_client/_version.py tests/test_version.py tests/test_v020_actions_and_policy.py
git diff --check
```

- Offline setuptools wheel build passed, with no build isolation, dependency resolution, or installation. Generated build/egg-info files are ignored local metadata, not tracked source changes.
- Initial complete suite: **330 passed, 1 failed, 7 warnings in 46.26s**. The sole failure is `tests/test_v020_actions_and_policy.py:17`, an existing literal assertion `__version__ == "0.2.0"`, now receiving `0.3.0`. No tests were skipped or deselected. Scope expansion was requested from the coordinator before editing that file and granted at 2026-11-30T20:43:23.670Z. The historical test now compares the public version with the authoritative `_version` module. A candidate `0.3.0` assertion was added inside the existing version metadata test, retaining all 331 collected tests and functional assertions.
- Final complete suite after the authorized repair: **331 passed, 7 warnings in 45.57s**, exit 0, completed 2026-11-30T20:44:31Z. No skips, deselections, or functional behavior changes. Owned files are frozen at this receipt.
- Seven warnings concern pytest cleanup of an unrelated pre-existing Aspire ACL directory under the shared scratch pytest root. No permission changes or deletion were attempted.
- Isolated direct-wheel import passed. The verifier explicitly prepends the wheel to `sys.path` under Python `-I` and checks the imported module path is inside that wheel, not the editable source. Runtime and distribution metadata report `0.3.0`, CLI version and HTTP user agent agree, and readonly defaults remain `require_identity=False`, `expected_genesis_id=None`. No connection or live operation is invoked.
- Whitespace check passed. All 28 wheel Python members match the checkout byte-for-byte. Comparison with `git show HEAD:<path>` confirms every Python source file is unchanged from the baseline except the single version substitution.
- Scoped Ruff passed for `_version.py`, `tests/test_version.py`, and `tests/test_v020_actions_and_policy.py`. The wheel hash and isolated direct-wheel import were revalidated after the test-only repair without rebuilding the unchanged runtime artifact.

## Exact artifact and source receipts

Artifact directory: `/Users/appliedalchemylabs/.jcode/scratch/readonly-sdk-0.3.0`.

| Receipt | SHA-256 |
| --- | --- |
| `noema_client-0.3.0-py3-none-any.whl` | `1e4e3a4263165f669137433299412f04c424278db84558f8e8e3039d2197ac20` |
| `src/noema_client/_version.py` (also identical wheel member) | `0735ebd98c567076cbd88a22eb37416b1ab1763f6f276d078319f81f45104abe` |
| `pyproject.toml` | `c2b9f77141290ae731df605488e30efe8717796bd083bf45fca32df60cb2d688` |
| `source-python.sha256` | `a1fc7a53be9d7df1dc8687a5c69dad2ab0db1621ed273e80d9ee2a064aa885a7` |
| `tests/test_v020_actions_and_policy.py` | `c939679fb9ecfb37829fc494d9b55bb2f1b707888978e11f58f65ebd6fd5bf26` |
| `tests/test_version.py` | `8e9b99d033f7b80f1aff2dc712ece55b5dd88cdd123da335b29f8e7a4ff7fd44` |
| `build.log` | `38fdafbb8479e4b6aca74e787bac278d138d4f243ade610ef30a3d14606efaee` |
| `pytest.log` (initial failure receipt) | `b4b3464d33aaf4cfa7528033b99001c28db7960bb89af85b2e87c6d7643e65bb` |
| `pytest-final.log` (331 passing tests) | `f7b39b3d2ee98c5302eb1081bfd310618afeeebd7e0b5c89280951098d091b7b` |
| `verify_wheel.py` | `cbd74534a1761ccfc331dd74c204710b01a97228ba64d47c5ee8f770467ce3e7` |
| `wheel-import.log` | `c71c995eabd3988fd196a993f687fc997555019137a31b894a0a0496d2ec2c61` |

The source manifest contains sorted SHA-256 entries for all 28 `src/noema_client/**/*.py` files, with checkout-relative paths and a final newline. It is not a hash of the entire repository or this document. The exact wheel hash identifies this local build, not a reproducible-build guarantee or a future registry artifact.

## Separate gates

1. **Source integration and publication:** coordinator must obtain required review/integration and release approval. Local build/import does not prove a registry upload, signed provenance, or published package availability. No commit, push, merge, tag, release, or upload occurred in this lane.
2. **Installation:** installation into any consuming environment, including Orin, requires its own explicit authorization, artifact selection/hash verification, dependency compatibility checks, and rollback plan. This lane did not install even the scratch wheel.
3. **Activation:** readonly capability use requires independent deployed-server/contract compatibility and authenticated identity qualification plus explicit activation approval. Publication or installation does not authorize live observation, enrollment, entry, autonomous play, fleet widening, or mutations. No credentials, live commands, or server calls were used here.

Machine transitions remain owned by the coordinator. This receipt does not advance the machine or authorize any gate.
