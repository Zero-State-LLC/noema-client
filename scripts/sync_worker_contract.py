#!/usr/bin/env python3
"""Check the generated wire fixture, or refresh both outputs at a reviewed Noema commit.

Run from the client repository root. The workflow holds the sole Worker pin.
Read the Git object directly so local changes in Noema cannot enter the fixture.
The independent contract checker reviews template classification and key parity.
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

WORKFLOW = Path(".github/workflows/worker-contract-drift.yml")
FIXTURE = Path("tests/fixtures/wire-contract.json")
UPSTREAM = "workers/noema/test/fixtures/wire-contract.json"
PIN = re.compile(r'^  PINNED_WORKER_COMMIT: "([0-9a-f]{40})"$', re.MULTILINE)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--noema", required=True, help="Local path to Zero-State-LLC/Noema")
    parser.add_argument("--write", metavar="SHA", help="Refresh from this exact commit")
    args = parser.parse_args(argv)

    workflow = WORKFLOW.read_text(encoding="utf-8")
    pins = PIN.findall(workflow)
    if len(pins) != 1 or workflow.count("PINNED_WORKER_COMMIT:") != 1:
        print("Expected one quoted 40-character Worker commit in the workflow.", file=sys.stderr)
        return 1
    revision = pins[0] if args.write is None else args.write
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        print("Supply the full lowercase Noema commit SHA.", file=sys.stderr)
        return 1

    try:
        blob = subprocess.check_output(["git", "-C", args.noema, "show", f"{revision}:{UPSTREAM}"])
        wire = json.loads(blob)
        if not isinstance(wire, dict) or not wire.get("schema_version"):
            raise ValueError("expected a wire contract with a schema version")
    except (subprocess.CalledProcessError, ValueError) as exc:
        print(f"Cannot read Worker wire contract at {revision}: {exc}", file=sys.stderr)
        return 1

    if args.write is not None:
        FIXTURE.write_bytes(blob)
        updated = PIN.sub(f'  PINNED_WORKER_COMMIT: "{revision}"', workflow)
        WORKFLOW.write_text(updated, encoding="utf-8")
    elif not FIXTURE.is_file() or FIXTURE.read_bytes() != blob:
        print(f"{FIXTURE} differs from Noema {revision}. Review the diff before using --write.", file=sys.stderr)
        return 1
    print(f"Worker wire contract matches Noema {revision}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
