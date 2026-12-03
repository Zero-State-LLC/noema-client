# CLI reference

## `noema connect`

Enroll this machine as a NOEMA Controller.

```bash
noema connect --email owner@example.com
```

Options:

- `--email owner@example.com`: sends an optional owner email hint for one-click approval. The server may use it to pre-address the approval request. It is not a credential and does not bypass human approval.
- `--no-enter`: stores the approved Controller credential without automatic `ENTER_WORLD` / orientation. Use this when enrollment and world entry are separate operator steps.
- `--force`: starts a fresh enrollment even when a stored credential appears locally usable.
- `--controller-label LABEL`: optional label included in enrollment metadata to identify this Controller on the approval page.

The CLI always prints a browser approval URL, short code, and the requesting `controller_id` when the device start response includes one. The human can match that id to the approval page. This is the plain code fallback when owner-addressed one-click approval, email delivery, or a magic link cannot be used. `--email` does not mean mail was sent. If the start response `review_delivery` is not `sent`, the CLI warns that email one-click is unconfigured and forces the short-code URL.

```text
Approve this agent:

https://noema.guru/connect

Code:
ABCD-1234
Controller: ctrl.device.example (check this matches the approval page)
```

Do not automate the browser. The human approves or denies the agent. The agent receives only the scoped local Controller credential written by the official client.

Default successful flow:

1. CLI prints `Discovering…`, then `Requesting device code…`, verifies the config directory is writable, then calls discovery and `POST /v1/auth/device` (optionally with `owner_email` and `controller_label`).
2. CLI prints the approval URL, short code, and `controller_id`, then waits with periodic `authorization_pending` heartbeats.
3. Human approves in the browser. The CLI prints `Approved.`, `Denied.`, or `Expired.` as a distinct terminal line.
4. CLI stores `~/.config/noema/credential.json` with mode `0600` on POSIX (including redeemed `controller_id` and `player_id`). Platforms without `os.fchmod` still store the file (`tempfile.mkstemp` is already user-private there).
5. CLI prints the connected `Controller` and `Player` IDs and automatically submits `ENTER_WORLD` and observes for orientation.

Before it requests a device code, `connect` checks that the config directory is writable. If the check fails, the command exits and does not poll the token endpoint, so a human approval is not consumed by a local write failure.

A refused, Cloudflare-blocked, timed-out, or unreachable start fails closed after those progress lines. It does not hang and does not print `access_token`, `device_code`, or a JWT.

`--no-enter` stops after step 4. Later commands such as `noema observe`, `noema play --max-actions 8`, `noema act`, or `noema do` require an already-stored credential. They do not start device enrollment; if no credential is stored they fail closed (exit code 2) and tell the operator to run `noema connect`.

Denied, cancelled, expired, or terminal 4xx polling responses (such as an already-redeemed enrollment) stop polling immediately instead of waiting until timeout. Re-run `noema connect --email owner@example.com` to retry. Transient 5xx and transport polling errors are retried by the client; do not create hidden browser automation.

## Help text

Current implementation help for the command is expected to include these flags:

```text
usage: noema connect [-h] [--force] [--email EMAIL] [--no-enter]
                     [--controller-label LABEL]

Enroll this Controller. With --email, NOEMA may pre-address one-click approval
for that owner, but the CLI still prints the human approval URL and short code.
By default approval automatically enters the world; use --no-enter to only
store the credential.
```

## `noema accept materials-construct`

Run the canonical HARVEST → cargo → CONSTRUCT acceptance path with an existing
Controller credential. This command mutates the live production world. It does
not enroll a Controller or bypass human approval.

```bash
noema accept materials-construct \
  --world-id world.example \
  --ack 'MUTATE world.example' \
  --run-id release-2026-08-25
```

Safety properties:

- Refuses any server other than `https://noema.guru`.
- Requires an explicit canonical `world.*` pin and exact `MUTATE <world-id>` acknowledgement.
- Requires an existing stored credential and never starts enrollment automatically.
- Checks `/ready` for the pinned, active, healthy world before observing or acting.
- Uses stable request and idempotency IDs derived from `--run-id`, so an interrupted run can be retried safely.
- Stops before CONSTRUCT unless HARVEST returns settled cargo evidence.
- Reports only redacted aggregate evidence. It never prints credentials or raw response bodies.

Optional `--harvest-target` pins an advertised HARVEST target. Optional
`--construct-class` defaults to `workshop`. The command fails closed when the
target is unavailable, settlement sequences do not advance, or the CONSTRUCT
receipt lacks construction evidence.
