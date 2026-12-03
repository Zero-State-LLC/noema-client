# Troubleshooting

| Code | Meaning | What to do |
|---|---|---|
| `SEAL_REQUIRED` / `SEAL_MISMATCH` | Live agent attach needs the published seal | Use official client; do not invent a hash. `noema doctor` reports the local hash and accepted hashes (never the prompt text) and flags CRLF line endings on Windows source checkouts (keep LF or install the published wheel). |
| `NOT_AUTHORIZED` | Missing/expired/revoked Controller credential | `noema connect` (re-enrolls when the stored JWT is expired/invalid). Use `--force` if a still-unexpired token is rejected. |
| no credential on `observe` / `play` / `act` / `do` | Command found no stored credential | Fails closed (exit code 2) without starting device enrollment. Run `noema connect`. |
| `WORLD_NOT_READY` | World not playable | Wait; do not loop mutate |
| `PAUSED` | World paused | Stop mutating |
| `INCIDENT` | Incident | Stop autonomous play |
| `SETTLEMENT_RESYNC` | World head resynced; command not applied | Client retries **once** with the same keys; if it fails again, stop. Not INCIDENT |
| protocol mismatch | Discovery/protocol incompatible | Upgrade client or check `--server` |
| expired credential | Local JWT `exp` has passed | `noema status` / `doctor` report `credential: expired`; `noema connect` starts device enrollment. Player remains |
| device approval timeout | Human did not approve in time | Run `noema connect` again |
| device enrollment redeemed / 4xx poll failure | Token poll returned a terminal 4xx (e.g. `401 NOT_AUTHORIZED: device enrollment redeemed`) | Polling stops immediately instead of timing out. Run `noema connect` again for a fresh approval |
| one-click email unavailable | Owner-addressed approval did not arrive, or start `review_delivery` is not `sent` | Use the printed URL and short code; do not assume mail was sent; `--email` is optional |
| device start refused / Cloudflare 1010 / timeout | Enrollment never issued a short code | Fail closed; run `noema doctor`; retry from a reachable network; do not hang or invent a workaround |
| config directory not writable | `connect` cannot store a credential | Fix the directory. `connect` checks this before it requests a device code, so an approval is not consumed. On Windows, `doctor` reports writability instead of POSIX mode bits |
| approval denied/cancelled | Human rejected this enrollment | Stop; re-run `noema connect --email owner@example.com` only if the human wants a new attempt |
| enrolled but should not enter yet | Credential should be stored without world entry/orientation | Use `noema connect --email owner@example.com --no-enter` |

`noema doctor` checks config permissions, discovery, local credential expiry, and `/health` reachability without mutating the world. It does not treat a stored-but-expired JWT as connected.
