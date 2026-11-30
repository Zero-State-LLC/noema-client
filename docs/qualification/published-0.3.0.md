# SDK 0.3.0 publication receipt

Recorded 2026-11-30. Publication complete, not production installation or activation.

## Authority and exact release

The user explicitly approved SDK publication at `2026-11-30T21:42:09.781Z`, following the publication-only question. Installation, private migration, activation and fleet widening retain separate approval gates.

GitHub release `v0.3.0` was published at `2026-11-30T21:43:11Z`, targeting exact merged source `9a8ba2818407082376ebeee7156318972cc7bfe9` from PRs #64 and #65. The tag resolves directly to that commit. Its tree equals qualified candidate `91dc935b17bc4676c1383ec8840539f86ed10973`.

Official existing `.github/workflows/publish.yml` run **46519675021**, job **142204712950**, completed successfully. It ran **331 tests passed in 40.53s**, built wheel and source distribution, and published through the existing trusted `pypi` environment. No secret was read into chat or written to this repository. No workflow, protection or publisher configuration changed.

## Public artifacts verified

Both files were downloaded from the public version-specific PyPI JSON metadata, without installation. Download sizes and SHA-256 match that metadata. All **29 package members, including 28 Python modules**, in both archives match the exact qualified checkout byte-for-byte. Wheel RECORD hashes and sizes also pass. Archive inspection did not extract paths into the filesystem.

| Public artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| `noema_client-0.3.0-py3-none-any.whl` | 67605 | `9cb416d074d110c553777d912ccbe9a6b80cafe23d7150c2fa5efafca873232e` |
| `noema_client-0.3.0.tar.gz` | 98837 | `a8ddefe088529769817bf8271d35f3388c52814a2859dd64b3c34a501d41efa9` |

An isolated Python `-I` process imported directly from the downloaded public wheel, not the editable checkout. Runtime/distribution/CLI version, HTTP user agent and `observe_readonly()` defaults pass. Python requirement remains `>=3.11`. The earlier locally built wheel hash in [readonly-0.3.0.md](readonly-0.3.0.md) is historical and is not the published artifact hash. Build-byte reproducibility is not claimed.

The complete unchanged SDK suite also passed against the downloaded public wheel: **331 passed, 7 warnings in 43.87s**, no skips or deselections. The harness used Python `-I`, prepended the wheel, disabled pytest's source `pythonpath`, and asserted every loaded `noema_client` module came from that wheel. The repository root was appended only to expose the test suite's source `examples` namespace. The first attempt omitted that examples path and stopped during collection with `ModuleNotFoundError: examples`; it did not execute tests or reveal a package defect. Only harness path visibility changed, not source, assertions or artifacts. The seven passing-run warnings are the previously recorded unrelated pytest ACL cleanup warnings.

| Local evidence log | SHA-256 |
| --- | --- |
| Initial `sdk030-public-wheel-full-tests.log` (collection error retained) | `2640f6e7974243e51c50f4c245cc7cfe7bd5e39883ba70f7eb4bac4bbb912d81` |
| `sdk030-public-wheel-full-tests-with-examples.log` (331 pass) | `b7f9e51354b56973d9a32279d9a8fc625b5c43d325e8512cf4cdad0ea8288acc` |
| `sdk030-official-publish-full.log` | `2978bd4c7ac9af967dab0ce178c65e11a0941b0c8ddf9a0b825f3b58e471bcf4` |
| `sdk030-published-artifacts/verification.json` | `f7a17110a750a82555a79e26e40fd1066ba1fcc5c86f636da90d3b26da7d1820` |

Scratch verification script: `.jcode/scratch/verify-published-sdk030.py`. Downloaded distributions, registry metadata and machine-readable receipt: `.jcode/scratch/sdk030-published-artifacts/`. Official full publication log: `.jcode/scratch/sdk030-official-publish-full.log`. These paths are local evidence locations, not tracked deliverables or production paths.

## Next work and boundaries

1. Obtain separate approval for reversible **isolated inactive m03 installation**, using the public wheel hash above and the reviewed Orin artifact. Do not replace a running environment or restart services under publication authority.
2. Preserve the existing SDK 0.2.0 production environment and private state. Installation verification and rollback/default correctness must precede any activation decision.
3. Keep the Phase II resident CLI fail closed. Bounded live entrypoint, trusted hardware preflight, authenticated private scope/charter review and explicit canary approval remain gates. No new Player, enrollment, live observation, world action, charter migration, maintenance-role change or fleet widening occurred.
4. Live dashboard deployment and useful live outcomes remain unverified. Publication alone does not repair the running dashboard or establish server-side inference cancellation. Canonical world actions cannot be rolled back by restoring client files.

Orin rollout parent: `Zero-State-LLC/Noema-Orin#310`. Source prerequisites are merged via Orin PR #314; publication does not expand that source-only acceptance into live activation.
