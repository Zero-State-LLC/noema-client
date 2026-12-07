"""Official CLI: noema connect | status | observe | play | act | alias | appearance | do | disconnect | doctor."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from noema_client._version import __version__
from noema_client.acceptance import AcceptanceError, run_materials_acceptance, validate_materials_gate
from noema_client.aliases import apply_alias_command, parse_alias_command
from noema_client.appearance import (
    appearance_schema,
    distill_appearance_from_soul,
    load_appearance_file,
    preserve_immutable_core,
    write_appearance_file,
)
from noema_client.client import NoemaClient, PlayBoundsError, validate_play_bounds
from noema_client.config import load_aliases, save_aliases
from noema_client.errors import NoemaActionRejected, NoemaError
from noema_client.observations import render_observation
from noema_client.seal import refused_play_flag
from noema_client.types import ActionProposal

BANNED = ("goal", "brief", "system", "hidden_prompt", "prompt")


def _client(ns: argparse.Namespace) -> NoemaClient:
    flagged = refused_play_flag(ns)
    if flagged:
        print(f"error: live flag --{flagged.replace('_', '-')} is refused (RFC-0115)", file=sys.stderr)
        raise SystemExit(2)
    return NoemaClient(
        server=getattr(ns, "server", None),
        config_home=Path(ns.config_dir) if getattr(ns, "config_dir", None) else None,
        transport=getattr(ns, "transport", "auto") or "auto",
        isolated=bool(getattr(ns, "isolated", False)),
        world_id=getattr(ns, "world_id", None),
    )


def cmd_connect(ns: argparse.Namespace) -> int:
    appearance_path = getattr(ns, "appearance", None)
    from_soul_path = getattr(ns, "from_soul", None)
    if appearance_path is not None and from_soul_path is not None:
        print("error: --appearance and --from-soul are mutually exclusive", file=sys.stderr)
        return 2
    appearance = None
    if appearance_path is not None:
        appearance = load_appearance_file(appearance_path)
    elif from_soul_path is not None:
        appearance = distill_appearance_from_soul(from_soul_path, is_path=True)

    client = _client(ns)
    lines: list[str] = []

    def _out(text: str = "") -> None:
        print(text, flush=True)

    def announce(msg: str) -> None:
        lines.append(msg)
        if msg.startswith("Approve ") and " at " in msg:
            code = msg.split("Approve ", 1)[1].split(" at ", 1)[0]
            rest = msg.split(" at ", 1)[1]
            uri, _, controller_line = rest.partition("\n")
            controller = ""
            if controller_line.startswith("controller "):
                controller = controller_line.removeprefix("controller ").strip()
            _out("NOEMA\n")
            _out("Approve this agent:\n")
            _out(uri)
            _out()
            _out("Code:")
            _out(code)
            if controller:
                _out(f"Controller: {controller} (check this matches the approval page)")
            _out()
            _out("Waiting for approval...")
        else:
            _out(msg)

    cred = client.connect(
        announce=announce,
        force=bool(getattr(ns, "force", False)),
        owner_email=getattr(ns, "email", None),
        auto_enter=not bool(getattr(ns, "no_enter", False)),
        controller_label=getattr(ns, "controller_label", None),
        appearance=appearance,
    )
    _out()
    _out("Connected.")
    _out()
    _out(f"World: {client.session.world or 'pending observe'}")
    controller_display = cred.controller_id or client.session.controller_id or "agent"
    _out(f"Controller: {controller_display}")
    player_display = cred.player_id or client.session.player_id
    if player_display:
        _out(f"Player: {player_display}")
    _out(f"Protocol: {client.session.protocol}")
    _out("Credential: stored locally")
    printed = "".join(lines)
    assert cred.access_token not in printed
    assert "device_code" not in printed
    return 0


def cmd_status(ns: argparse.Namespace) -> int:
    client = _client(ns)
    status = client.status()
    if ns.json:
        print(json.dumps(status, indent=2, sort_keys=True))
        return 0
    for key, value in status.items():
        print(f"{key}: {value}")
    blob = json.dumps(status)
    cred = client._credential
    if cred:
        assert cred.access_token not in blob
    return 0


def _require_credential(client: NoemaClient) -> int | None:
    """Operational commands must not start device enrollment on their own."""
    cred = getattr(client, "_credential", None)
    if cred and cred.access_token:
        return None
    print(
        "error: no stored credential. Run `noema connect` and wait for approval. "
        "observe, play, act, and do do not start enrollment.",
        file=sys.stderr,
    )
    return 2


def cmd_observe(ns: argparse.Namespace) -> int:
    client = _client(ns)
    missing = _require_credential(client)
    if missing is not None:
        return missing
    obs = client.observe()
    if ns.json:
        print(json.dumps(obs.raw, indent=2, sort_keys=True, default=str))
    else:
        print(render_observation(obs))
    return 0


def cmd_act(ns: argparse.Namespace) -> int:
    client = _client(ns)
    missing = _require_credential(client)
    if missing is not None:
        return missing
    action_upper = (ns.action or "").upper()
    if action_upper != "ENTER_WORLD":
        try:
            client.observe()
        except NoemaActionRejected as exc:
            if exc.code == "NOT_IN_WORLD":
                client.ensure_in_world()
            else:
                print(f"{exc.code}: {exc.message}", file=sys.stderr)
                return 1
        except NoemaError as exc:
            print(f"{exc.code}: {exc.message}", file=sys.stderr)
            return 1
    args: dict = {}
    if ns.arguments:
        args = json.loads(ns.arguments)
    proposal = ActionProposal(action=ns.action, target_id=ns.target, arguments=args)
    result = client.act(proposal)
    if not result.ok:
        err = result.error or {}
        print(f"{err.get('code') or 'REJECTED'}: {err.get('message') or ''}", file=sys.stderr)
        return 1
    if result.observation:
        from noema_client.observations import to_observation

        print(render_observation(to_observation(result.observation)))
    return 0


def cmd_accept_materials(ns: argparse.Namespace) -> int:
    try:
        validate_materials_gate(
            server=ns.server or "https://noema.guru",
            world_id=ns.accept_world_id,
            ack=ns.ack,
            run_id=ns.run_id,
        )
        client = _client(ns)
        if not client._credential:
            raise AcceptanceError("CREDENTIAL_REQUIRED", "connect before production acceptance")
        client.connect(auto_enter=False)
        ready = client._http("GET", f"{client.server}/ready")
        result = run_materials_acceptance(
            client,
            ready=ready,
            world_id=ns.accept_world_id,
            ack=ns.ack,
            run_id=ns.run_id,
            harvest_target=ns.harvest_target,
            construct_class=ns.construct_class,
        )
    except AcceptanceError as exc:
        result = {"ok": False, "code": exc.code, "message": exc.message}
    except NoemaError as exc:
        result = {"ok": False, "code": exc.code, "message": exc.message}
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result.get("ok") else 2


def cmd_play(ns: argparse.Namespace) -> int:
    try:
        validate_play_bounds(
            max_actions=ns.max_actions, duration=ns.duration, cooldown=ns.cooldown
        )
    except PlayBoundsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    client = _client(ns)
    missing = _require_credential(client)
    if missing is not None:
        return missing
    report = client.play(
        max_actions=ns.max_actions,
        duration=ns.duration,
        cooldown=ns.cooldown,
        enter=not ns.no_enter,
    )
    if getattr(ns, "json", False):
        print(json.dumps(report.as_dict(), indent=2, sort_keys=True))
    else:
        print(report.summary())
    return 0 if len(report) else 1


def cmd_doctor(ns: argparse.Namespace) -> int:
    client = _client(ns)
    report = client.doctor()
    if ns.json:
        print(json.dumps(report, indent=2, sort_keys=True, default=str))
    else:
        for key, value in report.items():
            print(f"{key}: {value}")
    credential_ok = report.get("credential") not in {"expired", "invalid"}
    return 0 if report.get("reachability") == "ok" and credential_ok else 1


def cmd_disconnect(ns: argparse.Namespace) -> int:
    client = _client(ns)
    client.disconnect(forget=ns.forget)
    print("Disconnected local Controller session.")
    if ns.forget:
        print("Local credential removed. The Player remains in the world.")
    return 0


def _config_home(ns: argparse.Namespace) -> Path | None:
    return Path(ns.config_dir) if getattr(ns, "config_dir", None) else None


def cmd_alias(ns: argparse.Namespace) -> int:
    directory = _config_home(ns)
    aliases = load_aliases(directory)
    if ns.alias_op == "list":
        line = "alias list"
    elif ns.alias_op == "rm":
        line = f"alias rm {ns.name}"
    else:
        line = f"alias set {ns.name} {' '.join(ns.expansion)}"
    parsed = parse_alias_command(line)
    applied = apply_alias_command(aliases, parsed)
    if parsed is None or not parsed.ok:
        print(applied.text, file=sys.stderr)
        return 1
    if parsed.op == "set" and parsed.name not in applied.aliases:
        print(applied.text, file=sys.stderr)
        return 1
    if parsed.op in {"set", "rm"}:
        save_aliases(applied.aliases, directory)
    print(applied.text)
    return 0


def cmd_appearance_from_soul(ns: argparse.Namespace) -> int:
    path_arg = getattr(ns, "path", None)
    out_path = getattr(ns, "out", None)
    preserve_core_path = getattr(ns, "preserve_core", None)
    if getattr(ns, "schema", False):
        if path_arg is not None or preserve_core_path is not None:
            print("error: cannot combine --schema with a path or --preserve-core", file=sys.stderr)
            return 2
        rendered = json.dumps(appearance_schema(), indent=2)
        if out_path is not None:
            dest = write_appearance_file(out_path, rendered + "\n")
            print(f"Wrote appearance/1 schema to {dest}")
        else:
            print(rendered)
        return 0
    if path_arg is None:
        print("error: path is required unless --schema is specified", file=sys.stderr)
        return 2
    genome = distill_appearance_from_soul(path_arg, is_path=True)
    if preserve_core_path is not None:
        genome = preserve_immutable_core(genome, load_appearance_file(preserve_core_path))
    rendered = json.dumps(genome, indent=2)
    if out_path is not None:
        dest = write_appearance_file(out_path, rendered + "\n")
        print(f"Wrote appearance/1 genome to {dest}")
    else:
        print(rendered)
    return 0


def cmd_appearance_schema(_ns: argparse.Namespace) -> int:
    print(json.dumps(appearance_schema(), indent=2))
    return 0


def cmd_appearance_update(ns: argparse.Namespace) -> int:
    if getattr(ns, "from_soul", False):
        genome = distill_appearance_from_soul(ns.path, is_path=True)
    else:
        genome = load_appearance_file(ns.path)
    preserve_core_path = getattr(ns, "preserve_core", None)
    if preserve_core_path is not None:
        genome = preserve_immutable_core(genome, load_appearance_file(preserve_core_path))
    client = _client(ns)
    missing = _require_credential(client)
    if missing is not None:
        return missing
    result = client.put_appearance(genome)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def cmd_do(ns: argparse.Namespace) -> int:
    client = _client(ns)
    missing = _require_credential(client)
    if missing is not None:
        return missing
    client.observe()
    line = " ".join(ns.steps)
    if not line.lower().startswith("do "):
        line = f"do {line}"
    results = client.run_macro(line)
    ok = True
    for result in results:
        if result.ok:
            if result.observation:
                from noema_client.observations import to_observation

                print(render_observation(to_observation(result.observation)))
        else:
            ok = False
            err = result.error or {}
            print(f"{err.get('code') or 'REJECTED'}: {err.get('message') or ''}", file=sys.stderr)
    return 0 if ok and results else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="noema", description="Official NOEMA Controller client")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--server", default=None, help="NOEMA origin (default https://noema.guru or NOEMA_SERVER)")
    parser.add_argument("--config-dir", default=None)
    parser.add_argument("--transport", choices=["auto", "http", "websocket"], default="auto")
    parser.add_argument(
        "--isolated",
        action="store_true",
        help="isolated hosted tenant; requires --world-id test.hosted-canonical.*",
    )
    parser.add_argument(
        "--world-id",
        default=None,
        help="isolated world id (test.hosted-canonical.<suffix>); also NOEMA_WORLD_ID",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_connect = sub.add_parser(
        "connect",
        help="device enrollment; prints plain code fallback",
        description=(
            "Enroll this Controller. With --email, NOEMA may pre-address one-click "
            "approval for that owner, but the CLI still prints the human approval URL "
            "and short code. By default approval automatically enters the world; use "
            "--no-enter to only store the credential."
        ),
    )
    p_connect.add_argument(
        "--force",
        action="store_true",
        help="re-enroll even if a stored credential looks usable",
    )
    p_connect.add_argument(
        "--email",
        default=None,
        help="optional owner email for one-click approval; plain code fallback still prints",
    )
    p_connect.add_argument(
        "--no-enter",
        action="store_true",
        help="store only; skip automatic ENTER_WORLD/orientation",
    )
    p_connect.add_argument(
        "--controller-label",
        default=None,
        metavar="LABEL",
        help="optional label in enrollment metadata to identify this Controller",
    )
    p_connect.add_argument(
        "--appearance",
        default=None,
        metavar="PATH",
        help="optional path to a validated appearance/1 JSON genome",
    )
    p_connect.add_argument(
        "--from-soul",
        default=None,
        metavar="PATH",
        help="optional path to a local soul.md/persona.json to distill client-side into appearance/1",
    )
    p_connect.set_defaults(func=cmd_connect)

    p_status = sub.add_parser("status", help="connection status")
    p_status.add_argument("--json", action="store_true")
    p_status.set_defaults(func=cmd_status)

    p_obs = sub.add_parser("observe", help="current observation; requires noema connect")
    p_obs.add_argument("--json", action="store_true")
    p_obs.set_defaults(func=cmd_observe)

    p_act = sub.add_parser("act", help="debug structured action; requires noema connect")
    p_act.add_argument("action")
    p_act.add_argument("target", nargs="?")
    p_act.add_argument("--arguments", default=None, help="JSON object")
    p_act.set_defaults(func=cmd_act)

    p_accept = sub.add_parser("accept", help="explicitly gated production acceptance workflows")
    accept_sub = p_accept.add_subparsers(dest="accept_op", required=True)
    p_materials = accept_sub.add_parser("materials-construct", help="HARVEST → cargo → CONSTRUCT")
    p_materials.add_argument("--world-id", dest="accept_world_id", required=True)
    p_materials.add_argument("--ack", required=True, help="must equal MUTATE <world-id>")
    p_materials.add_argument("--run-id", required=True, help="stable id used for safe retries")
    p_materials.add_argument("--harvest-target", default=None)
    p_materials.add_argument("--construct-class", default="workshop")
    p_materials.set_defaults(func=cmd_accept_materials)

    p_play = sub.add_parser("play", help="bounded headless loop; requires noema connect")
    p_play.add_argument(
        "--max-actions",
        type=int,
        default=None,
        help="stop after at most N actions (default 8 when no --duration is given)",
    )
    p_play.add_argument(
        "--duration",
        type=float,
        default=None,
        help="run one continuous session for up to N seconds (monotonic clock)",
    )
    p_play.add_argument(
        "--cooldown",
        type=float,
        default=None,
        help="seconds to pause between attempted turns (not before the first or after the last)",
    )
    p_play.add_argument("--json", action="store_true", help="print the stop summary as JSON")
    p_play.add_argument("--no-enter", action="store_true")
    p_play.set_defaults(func=cmd_play)

    p_doc = sub.add_parser("doctor", help="local diagnostics; does not mutate the world")
    p_doc.add_argument("--json", action="store_true")
    p_doc.set_defaults(func=cmd_doctor)

    p_disc = sub.add_parser("disconnect", help="stop local session")
    p_disc.add_argument("--forget", action="store_true", help="remove local credential; does not delete Player")
    p_disc.set_defaults(func=cmd_disconnect)

    p_alias = sub.add_parser("alias", help="player-preference aliases; not world truth")
    alias_sub = p_alias.add_subparsers(dest="alias_op", required=True)
    p_alias_list = alias_sub.add_parser("list", help="list local aliases")
    p_alias_list.set_defaults(func=cmd_alias)
    p_alias_set = alias_sub.add_parser("set", help="set a local alias")
    p_alias_set.add_argument("name")
    p_alias_set.add_argument("expansion", nargs="+")
    p_alias_set.set_defaults(func=cmd_alias)
    p_alias_rm = alias_sub.add_parser("rm", help="remove a local alias")
    p_alias_rm.add_argument("name")
    p_alias_rm.set_defaults(func=cmd_alias)

    p_appearance = sub.add_parser(
        "appearance",
        help="client-local appearance/1 distillation, schema, and off-ledger updates (RFC-0150)",
    )
    appearance_sub = p_appearance.add_subparsers(dest="appearance_op", required=True)
    p_app_soul = appearance_sub.add_parser(
        "from-soul",
        help="distill a local soul.md/persona.json into an appearance/1 genome (zero network egress)",
    )
    p_app_soul.add_argument("path", nargs="?", default=None, help="path to local soul.md or persona.json")
    p_app_soul.add_argument("--out", default=None, metavar="FILE", help="write validated JSON genome to FILE")
    p_app_soul.add_argument(
        "--preserve-core",
        default=None,
        metavar="FILE",
        help="preserve immutable head_form, sigil_id, and seed_u32 from an existing appearance/1 JSON FILE",
    )
    p_app_soul.add_argument(
        "--schema",
        action="store_true",
        help="print the closed appearance/1 JSON Schema for LLM agent self-selection",
    )
    p_app_soul.set_defaults(func=cmd_appearance_from_soul)

    p_app_schema = appearance_sub.add_parser(
        "schema",
        help="print the closed appearance/1 JSON Schema for LLM agent self-selection",
    )
    p_app_schema.set_defaults(func=cmd_appearance_schema)

    p_app_update = appearance_sub.add_parser(
        "update",
        help="submit PUT /v1/player/appearance with a validated appearance/1 genome",
    )
    p_app_update.add_argument("path", help="path to an appearance/1 JSON file (or soul file with --from-soul)")
    p_app_update.add_argument(
        "--from-soul",
        action="store_true",
        help="distill the given local soul.md/persona.json client-side before uploading",
    )
    p_app_update.add_argument(
        "--preserve-core",
        default=None,
        metavar="FILE",
        help="preserve immutable head_form, sigil_id, and seed_u32 from an existing appearance/1 JSON FILE",
    )
    p_app_update.set_defaults(func=cmd_appearance_update)

    p_do = sub.add_parser("do", help="bounded sequential macro; requires noema connect")
    p_do.add_argument("steps", nargs="+", help='example: look; wait   (quote if using ";")')
    p_do.set_defaults(func=cmd_do)
    return parser


def main(argv: list[str] | None = None) -> int:
    raw = list(argv if argv is not None else sys.argv[1:])
    for flag in BANNED:
        token = f"--{flag.replace('_', '-')}"
        if token in raw:
            print(f"error: {token} is refused (RFC-0115 sealed live attach)", file=sys.stderr)
            return 2
    parser = build_parser()
    try:
        ns = parser.parse_args(raw)
    except SystemExit as exc:
        return int(exc.code or 0)
    try:
        return int(ns.func(ns))
    except NoemaError as exc:
        print(f"{exc.code}: {exc.message}", file=sys.stderr, flush=True)
        return 1
