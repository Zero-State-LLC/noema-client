#!/usr/bin/env python3
"""Compare the pinned Worker affordance commands and wire contract against Noema.

`tests/fixtures/worker_affordance_cmds.json` pins every `cmd:` template the
hosted Worker emits, split into the ones this client's friendly parser handles
and the ones it only ever sends structured.
`tests/fixtures/wire-contract.json` pins the bidirectional wire-contract keys
shared with `workers/noema/test/fixtures/wire-contract.json`.

Run with a Noema checkout path at the pinned Worker commit. Exits non-zero on
drift and names both directions so each change can be reviewed explicitly.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

CMD = re.compile(r"cmd:\s*`([^`]*)`")
WIRE_CONTRACT_REL = Path("workers") / "noema" / "test" / "fixtures" / "wire-contract.json"


def worker_templates(noema: Path) -> set[str]:
    src = noema / "workers" / "noema" / "src" / "actions.ts"
    if not src.exists():
        sys.exit(f"not a Noema checkout: {src} missing")
    return set(CMD.findall(src.read_text(encoding="utf-8")))


def pinned(fixture: Path) -> tuple[set[str], set[str]]:
    doc = json.loads(fixture.read_text(encoding="utf-8"))
    parsed = {c["template"] for c in doc["parsed"]}
    structured = set(doc["structured_only"])
    return parsed, structured


def compare_wire_contract(noema: Path, client_fixture: Path) -> list[str]:
    worker_fixture = noema / WIRE_CONTRACT_REL
    if not worker_fixture.exists():
        return [f"worker wire-contract fixture missing in Noema checkout: {worker_fixture}"]
    if not client_fixture.exists():
        return [f"client wire-contract fixture missing: {client_fixture}"]

    worker_doc: dict[str, Any] = json.loads(worker_fixture.read_text(encoding="utf-8"))
    client_doc: dict[str, Any] = json.loads(client_fixture.read_text(encoding="utf-8"))

    problems: list[str] = []
    if worker_doc.get("schema_version") != client_doc.get("schema_version"):
        problems.append(
            "wire-contract.json schema_version mismatch: "
            f"worker={worker_doc.get('schema_version')!r} client={client_doc.get('schema_version')!r}"
        )

    worker_sections = set(worker_doc.keys()) - {"schema_version"}
    client_sections = set(client_doc.keys()) - {"schema_version"}
    if worker_sections != client_sections:
        added_sec = sorted(worker_sections - client_sections)
        removed_sec = sorted(client_sections - worker_sections)
        if added_sec:
            problems.append(f"wire-contract.json sections added in Worker: {', '.join(added_sec)}")
        if removed_sec:
            problems.append(f"wire-contract.json sections removed in Worker: {', '.join(removed_sec)}")

    for section in sorted(worker_sections & client_sections):
        worker_val = worker_doc[section]
        client_val = client_doc[section]
        if isinstance(worker_val, list) and isinstance(client_val, list):
            w_set = set(worker_val)
            c_set = set(client_val)
            added = sorted(w_set - c_set)
            removed = sorted(c_set - w_set)
            if added:
                problems.append(
                    f"wire-contract.json `{section}` keys added in Worker:\n  "
                    + "\n  ".join(str(x) for x in added)
                )
            if removed:
                problems.append(
                    f"wire-contract.json `{section}` keys removed in Worker:\n  "
                    + "\n  ".join(str(x) for x in removed)
                )
            if not added and not removed and worker_val != client_val:
                problems.append(f"wire-contract.json `{section}` ordering/duplicates differ from Worker")
        elif worker_val != client_val:
            problems.append(f"wire-contract.json `{section}` differs from Worker")

    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--noema", required=True, type=Path)
    ap.add_argument(
        "--fixture",
        type=Path,
        default=Path("tests/fixtures/worker_affordance_cmds.json"),
    )
    ap.add_argument(
        "--wire-contract",
        type=Path,
        default=Path("tests/fixtures/wire-contract.json"),
    )
    args = ap.parse_args(argv)

    emitted = worker_templates(args.noema)
    parsed, structured = pinned(args.fixture)
    both = parsed & structured
    known = parsed | structured

    added = sorted(emitted - known)
    removed = sorted(known - emitted)

    print(
        f"worker emits {len(emitted)} templates; fixture pins {len(known)} "
        f"({len(parsed)} parsed, {len(structured)} structured-only)"
    )

    problems = []
    if both:
        problems.append(
            "these are in BOTH parsed and structured_only, which is ambiguous:\n  "
            + "\n  ".join(sorted(both))
        )
    if added:
        problems.append(
            "the Worker emits these and the fixture does not pin them.\n"
            "Classify each: add to `parsed` with a sample and expected canonical\n"
            "action if the friendly parser handles it, else to `structured_only`:\n  "
            + "\n  ".join(added)
        )
    if removed:
        problems.append(
            "the fixture pins these and the Worker no longer emits them.\n"
            "Drop them, or the contract test is asserting against a command that\n"
            "cannot appear:\n  " + "\n  ".join(removed)
        )

    wire_problems = compare_wire_contract(args.noema, args.wire_contract)
    problems.extend(wire_problems)

    if problems:
        print("\nWORKER CONTRACT DRIFT\n")
        for p in problems:
            print(p + "\n")
        return 1

    print("no drift: every emitted command and wire-contract.json key matches the pinned Worker commit")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
