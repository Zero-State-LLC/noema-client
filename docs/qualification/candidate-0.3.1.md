# SDK 0.3.1 — unpublished candidate

Compared with `v0.3.0`, the only SDK behavior change is #68: preserve negotiated room-contract array presence in the Controller projection. The rest of the base delta is prior publication documentation and regression tests. The separate installed-verifier PR #69 was not included. No wire schema, token scope, permissions, package upload, or release tag changed.

Local wheel `noema_client-0.3.1-py3-none-any.whl`, SHA-256 `42e8dcbae6e7dd7a895d7b086ed1a29a111e840641c4c70eb42fc67e00f15081`, installed only into a disposable development venv. The exact wheel reports `0.3.1` and passed the paired Orin `ea308a5fef877c5e8dc3afc1cfe14f15b1e14913` suite (964 tests), Phase II scenarios (13), and negotiated Specs fixture variants (5). SDK suite: 339 tests. A later release-built wheel is a distinct artifact and must be verified again. No Jetson operation was performed.
