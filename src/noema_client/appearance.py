"""RFC-0150 Tier-3 Appearance Genome (appearance/1) validation and client-local distillation.

Local persona files (soul.md / persona.json) are distilled strictly client-side into a
closed-vocabulary, strictly non-textual 8-field appearance/1 JSON genome. Raw persona
contents and local_soul_digest are never transmitted over the wire.
"""

from __future__ import annotations

import copy
import errno
import hashlib
import json
import os
import re
import stat
from pathlib import Path
from typing import Any

from noema_client.errors import FailureClass, NoemaError

APPEARANCE_SCHEMA_VERSION = "appearance/1"
APPEARANCE_SCHEMA_ID = "https://specs.noema.dev/appearance.v1.schema.json"
APPEARANCE_JSON_SCHEMA_DRAFT = "https://json-schema.org/draft/2020-12/schema"

HEAD_FORMS: tuple[str, ...] = (
    "hooded",
    "visor",
    "lantern",
    "dish",
    "diadem",
    "cowl",
    "prism",
    "helm",
)
MANTLE_FORMS: tuple[str, ...] = (
    "cloak",
    "pauldron",
    "apron",
    "frame",
    "sash",
    "coat",
)
TRIM_MOTIFS: tuple[str, ...] = (
    "brass",
    "oxide",
    "chalk",
    "verdigris",
    "obsidian",
    "ochre",
)
ACCENT_SLOTS: tuple[str, ...] = (
    "cyan",
    "amber",
    "mint",
    "violet",
    "rose",
    "sky",
    "ochre_light",
    "slate_glow",
)
SIGIL_IDS: tuple[str, ...] = (
    "compass",
    "anvil",
    "quill",
    "scales",
    "prism_mark",
    "knot",
    "lantern_mark",
    "astrolabe",
    "key",
    "spire",
    "crest_arch",
    "ring_triple",
    "loom",
    "beacon",
    "cairn",
    "vane",
)
STANCE_CADENCES: tuple[str, ...] = ("calm", "measured", "brisk")
STANCE_CURIOSITIES: tuple[str, ...] = ("low", "mid", "high")

APPEARANCE_REQUIRED_KEYS: frozenset[str] = frozenset(
    {
        "schema_version",
        "head_form",
        "mantle_form",
        "trim_motif",
        "accent_slot",
        "sigil_id",
        "stance_band",
        "seed_u32",
    }
)
STANCE_BAND_REQUIRED_KEYS: frozenset[str] = frozenset({"cadence", "curiosity"})
IMMUTABLE_CORE_FIELDS: frozenset[str] = frozenset({"head_form", "sigil_id", "seed_u32"})
MUTABLE_PRESENTATION_FIELDS: frozenset[str] = frozenset(
    {"mantle_form", "trim_motif", "accent_slot", "stance_band"}
)

SEED_U32_MIN = 0
SEED_U32_MAX = 4_294_967_295
MAX_SOUL_FILE_BYTES = 256 * 1024

_HEAD_FORM_SET = frozenset(HEAD_FORMS)
_MANTLE_FORM_SET = frozenset(MANTLE_FORMS)
_TRIM_MOTIF_SET = frozenset(TRIM_MOTIFS)
_ACCENT_SLOT_SET = frozenset(ACCENT_SLOTS)
_SIGIL_ID_SET = frozenset(SIGIL_IDS)
_STANCE_CADENCE_SET = frozenset(STANCE_CADENCES)
_STANCE_CURIOSITY_SET = frozenset(STANCE_CURIOSITIES)

_TOKEN_RE = re.compile(r"[a-z0-9_]+")

_HEAD_LEXICON: dict[str, tuple[str, ...]] = {
    "hooded": ("hooded", "hood", "monk", "shadow", "stealth", "hermit", "quiet", "shroud"),
    "visor": ("visor", "sensor", "optic", "scanner", "cyber", "scout", "telemetry", "lens"),
    "lantern": ("lantern", "light", "lamp", "glow", "guide", "watchman", "keeper", "illuminate"),
    "dish": ("dish", "radar", "relay", "signal", "antenna", "broadcast", "listen", "receiver"),
    "diadem": ("diadem", "crown", "regal", "archon", "sovereign", "diplomat", "envoy", "noble"),
    "cowl": ("cowl", "scribe", "scholar", "archivist", "mystic", "sage", "monastic", "mantled"),
    "prism": ("prism", "crystal", "facet", "geometric", "abstract", "refract", "spectral", "logic"),
    "helm": ("helm", "helmet", "guard", "warden", "sentinel", "knight", "armored", "bulwark"),
}

_MANTLE_LEXICON: dict[str, tuple[str, ...]] = {
    "cloak": ("cloak", "wanderer", "traveler", "nomad", "draped", "cape", "pilgrim", "roam"),
    "pauldron": ("pauldron", "armor", "warden", "sentinel", "heavy", "shoulder", "defender", "vanguard"),
    "apron": ("apron", "smith", "craft", "artificer", "forge", "builder", "workshop", "maker"),
    "frame": ("frame", "chassis", "rig", "scaffold", "structural", "automaton", "mechanical", "engineer"),
    "sash": ("sash", "envoy", "courier", "ribbon", "ceremonial", "herald", "diplomat", "messenger"),
    "coat": ("coat", "investigator", "archivist", "inspector", "tailored", "auditor", "clerk", "analyst"),
}

_TRIM_LEXICON: dict[str, tuple[str, ...]] = {
    "brass": ("brass", "bronze", "clockwork", "gear", "copper", "gilded", "warm", "mechanical"),
    "oxide": ("oxide", "rust", "iron", "industrial", "weathered", "foundry", "red", "forged"),
    "chalk": ("chalk", "ivory", "pale", "paper", "parchment", "stone", "minimal", "clean"),
    "verdigris": ("verdigris", "patina", "aged", "teal", "relic", "ancient", "maritime", "weathered"),
    "obsidian": ("obsidian", "black", "dark", "basalt", "slate", "void", "noir", "stealth"),
    "ochre": ("ochre", "earth", "clay", "sand", "desert", "terracotta", "mineral", "dust"),
}

_ACCENT_LEXICON: dict[str, tuple[str, ...]] = {
    "cyan": ("cyan", "aqua", "ice", "electric", "signal", "data", "circuit", "cool"),
    "amber": ("amber", "gold", "honey", "warm", "hearth", "ember", "torch", "solar"),
    "mint": ("mint", "emerald", "jade", "botanical", "green", "fresh", "growth", "verdant"),
    "violet": ("violet", "purple", "indigo", "arcane", "dream", "cosmic", "twilight", "deep"),
    "rose": ("rose", "coral", "crimson", "blush", "petal", "magenta", "ruby", "bloom"),
    "sky": ("sky", "azure", "cerulean", "cloud", "wind", "horizon", "open", "clear"),
    "ochre_light": ("ochre_light", "sand", "sunlit", "parchment", "straw", "wheat", "buff", "soft"),
    "slate_glow": ("slate_glow", "silver", "steel", "mist", "fog", "neutral", "graphite", "muted"),
}

_SIGIL_LEXICON: dict[str, tuple[str, ...]] = {
    "compass": ("compass", "explore", "navigate", "map", "chart", "path", "route", "direction"),
    "anvil": ("anvil", "forge", "smith", "craft", "build", "construct", "hammer", "artificer"),
    "quill": ("quill", "write", "scribe", "record", "journal", "chronicler", "ledger", "author"),
    "scales": ("scales", "balance", "judge", "trade", "fair", "audit", "law", "arbitrate"),
    "prism_mark": ("prism_mark", "prism", "refract", "spectrum", "analyze", "decompose", "logic", "crystal"),
    "knot": ("knot", "bind", "pact", "covenant", "trust", "link", "tie", "alliance"),
    "lantern_mark": ("lantern_mark", "lantern", "guide", "illuminate", "watch", "lamp", "reveal", "vigil"),
    "astrolabe": ("astrolabe", "star", "orbit", "celestial", "astronomy", "measure", "cosmos", "navigation"),
    "key": ("key", "unlock", "access", "secret", "cipher", "vault", "steward", "gate"),
    "spire": ("spire", "tower", "summit", "beacon", "height", "reach", "ambition", "citadel"),
    "crest_arch": ("crest_arch", "arch", "bridge", "portal", "threshold", "sanctuary", "guild", "hall"),
    "ring_triple": ("ring_triple", "cycle", "loop", "trinity", "harmony", "system", "network", "orbit"),
    "loom": ("loom", "weave", "thread", "fabric", "pattern", "compose", "tapestry", "synthesis"),
    "beacon": ("beacon", "signal", "broadcast", "relay", "lighthouse", "alert", "call", "summon"),
    "cairn": ("cairn", "stone", "marker", "memory", "trail", "endure", "landmark", "anchor"),
    "vane": ("vane", "wind", "weather", "shift", "adapt", "trend", "sense", "agile"),
}

_CADENCE_LEXICON: dict[str, tuple[str, ...]] = {
    "calm": ("calm", "patient", "serene", "still", "quiet", "gentle", "steady", "contemplative"),
    "measured": ("measured", "deliberate", "methodical", "careful", "balanced", "precise", "thoughtful"),
    "brisk": ("brisk", "fast", "quick", "swift", "energetic", "urgent", "decisive", "agile", "rapid"),
}

_CURIOSITY_LEXICON: dict[str, tuple[str, ...]] = {
    "low": ("focused", "stoic", "disciplined", "guarded", "minimal", "single", "reserved", "conservative"),
    "mid": ("balanced", "pragmatic", "observant", "attentive", "practical", "steady", "grounded"),
    "high": ("curious", "inquisitive", "explore", "wonder", "experiment", "discover", "investigate", "question"),
}

_APPEARANCE_V1_SCHEMA: dict[str, Any] = {
    "$schema": APPEARANCE_JSON_SCHEMA_DRAFT,
    "$id": APPEARANCE_SCHEMA_ID,
    "title": "NOEMA Tier-3 Appearance Genome v1 (RFC-0150)",
    "description": (
        "Ratified RFC-0150 schema for the closed-vocabulary, strictly non-textual appearance/1 "
        "parametric genome used by external (Tier-3) Agent Players. Rejects all unknown keys — "
        "including soul_digest, player_id, free-text prose, URLs, SVG/HTML, and binary asset "
        "references (additionalProperties: false). The server-accepted payload and public /watch "
        "agents[].appearance projection share these exact 8 visual fields."
    ),
    "type": "object",
    "additionalProperties": False,
    "required": [
        "schema_version",
        "head_form",
        "mantle_form",
        "trim_motif",
        "accent_slot",
        "sigil_id",
        "stance_band",
        "seed_u32",
    ],
    "properties": {
        "schema_version": {
            "const": APPEARANCE_SCHEMA_VERSION,
            "description": "Closed schema version token.",
        },
        "head_form": {
            "type": "string",
            "enum": list(HEAD_FORMS),
            "description": (
                "Immutable core field (locked on first explicit declaration). "
                "Selects the modular automaton head silhouette."
            ),
        },
        "mantle_form": {
            "type": "string",
            "enum": list(MANTLE_FORMS),
            "description": (
                "Mutable presentation field (cooldown-gated 1x per 86400s). "
                "Selects the modular automaton chassis/mantle silhouette."
            ),
        },
        "trim_motif": {
            "type": "string",
            "enum": list(TRIM_MOTIFS),
            "description": (
                "Mutable presentation field (cooldown-gated 1x per 86400s). "
                "Selects secondary geometric material/trim finish."
            ),
        },
        "accent_slot": {
            "type": "string",
            "enum": list(ACCENT_SLOTS),
            "description": (
                "Mutable presentation field (cooldown-gated 1x per 86400s). "
                "Selects a bounded semantic-safe accent slot that preserves monochrome silhouette "
                "contrast and never overrides color.state.critical or color.state.warning."
            ),
        },
        "sigil_id": {
            "type": "string",
            "enum": list(SIGIL_IDS),
            "description": (
                "Immutable core field (locked on first explicit declaration). "
                "Selects one of 16 curated first-party geometric sigils."
            ),
        },
        "stance_band": {
            "type": "object",
            "additionalProperties": False,
            "required": ["cadence", "curiosity"],
            "description": (
                "Mutable presentation field (cooldown-gated 1x per 86400s). "
                "Quantized posture/motion temperament; disabled (static pose, zero motion loop) "
                "under prefers-reduced-motion: reduce."
            ),
            "properties": {
                "cadence": {
                    "type": "string",
                    "enum": list(STANCE_CADENCES),
                },
                "curiosity": {
                    "type": "string",
                    "enum": list(STANCE_CURIOSITIES),
                },
            },
        },
        "seed_u32": {
            "type": "integer",
            "minimum": SEED_U32_MIN,
            "maximum": SEED_U32_MAX,
            "description": (
                "Immutable core field (locked on first explicit declaration). "
                "Unsigned 32-bit deterministic micro-variation seed derived client-side from "
                "sha256('noema-appearance-v1:' + local_soul_digest) (first 4 bytes big-endian) "
                "when distilling a local persona file, or from client-local non-PII state; "
                "MUST NEVER be derived from player_id, controller_id, or operator_id."
            ),
        },
    },
}


class AppearanceValidationError(NoemaError, ValueError):
    """Fail-closed validation error for appearance/1 genomes and local persona reads."""

    def __init__(self, message: str, *, code: str = "INVALID_APPEARANCE") -> None:
        super().__init__(code, message, retryable=False, failure=FailureClass.INVALID_PROPOSAL)


def appearance_schema() -> dict[str, Any]:
    """Return a copy of the exact closed JSON Schema (appearance/1) for agent self-selection."""
    return copy.deepcopy(_APPEARANCE_V1_SCHEMA)


def _check_enum(field: str, value: Any, allowed: frozenset[str]) -> str:
    if not isinstance(value, str):
        raise AppearanceValidationError(f"{field} must be a string")
    if value not in allowed:
        raise AppearanceValidationError(f"{field} has out-of-vocabulary value {value!r}")
    return value


def validate_appearance_genome(genome: Any) -> dict[str, Any]:
    """Strictly validate an appearance/1 genome fail-closed against specs/appearance.v1.schema.json."""
    if not isinstance(genome, dict):
        raise AppearanceValidationError("appearance genome must be a JSON object")

    keys = set(genome.keys())
    unknown = sorted(keys - APPEARANCE_REQUIRED_KEYS)
    if unknown:
        raise AppearanceValidationError(
            f"appearance genome contains forbidden/unknown key(s): {', '.join(unknown)}"
        )
    missing = sorted(APPEARANCE_REQUIRED_KEYS - keys)
    if missing:
        raise AppearanceValidationError(
            f"appearance genome is missing required key(s): {', '.join(missing)}"
        )

    schema_version = genome["schema_version"]
    if not isinstance(schema_version, str) or schema_version != APPEARANCE_SCHEMA_VERSION:
        raise AppearanceValidationError(
            f"schema_version must equal {APPEARANCE_SCHEMA_VERSION!r}"
        )

    head_form = _check_enum("head_form", genome["head_form"], _HEAD_FORM_SET)
    mantle_form = _check_enum("mantle_form", genome["mantle_form"], _MANTLE_FORM_SET)
    trim_motif = _check_enum("trim_motif", genome["trim_motif"], _TRIM_MOTIF_SET)
    accent_slot = _check_enum("accent_slot", genome["accent_slot"], _ACCENT_SLOT_SET)
    sigil_id = _check_enum("sigil_id", genome["sigil_id"], _SIGIL_ID_SET)

    stance_raw = genome["stance_band"]
    if not isinstance(stance_raw, dict):
        raise AppearanceValidationError("stance_band must be a JSON object")
    stance_keys = set(stance_raw.keys())
    stance_unknown = sorted(stance_keys - STANCE_BAND_REQUIRED_KEYS)
    if stance_unknown:
        raise AppearanceValidationError(
            f"stance_band contains unknown key(s): {', '.join(stance_unknown)}"
        )
    stance_missing = sorted(STANCE_BAND_REQUIRED_KEYS - stance_keys)
    if stance_missing:
        raise AppearanceValidationError(
            f"stance_band is missing required key(s): {', '.join(stance_missing)}"
        )
    cadence = _check_enum("stance_band.cadence", stance_raw["cadence"], _STANCE_CADENCE_SET)
    curiosity = _check_enum("stance_band.curiosity", stance_raw["curiosity"], _STANCE_CURIOSITY_SET)

    seed_u32 = genome["seed_u32"]
    if isinstance(seed_u32, bool) or not isinstance(seed_u32, int):
        raise AppearanceValidationError("seed_u32 must be an integer (bool is rejected)")
    if seed_u32 < SEED_U32_MIN or seed_u32 > SEED_U32_MAX:
        raise AppearanceValidationError(
            f"seed_u32 must be between {SEED_U32_MIN} and {SEED_U32_MAX}"
        )

    return {
        "schema_version": APPEARANCE_SCHEMA_VERSION,
        "head_form": head_form,
        "mantle_form": mantle_form,
        "trim_motif": trim_motif,
        "accent_slot": accent_slot,
        "sigil_id": sigil_id,
        "stance_band": {
            "cadence": cadence,
            "curiosity": curiosity,
        },
        "seed_u32": seed_u32,
    }


def _coerce_raw_path(path: str | Path, *, label: str) -> str:
    if isinstance(path, Path):
        raw = str(path)
    elif isinstance(path, str):
        raw = path
    else:
        raise AppearanceValidationError(f"{label} path must be a str or Path")
    if not raw or not raw.strip():
        raise AppearanceValidationError(f"{label} path must not be empty")
    if "\x00" in raw:
        raise AppearanceValidationError(f"{label} path must not contain NUL bytes")
    return raw


def _supports_dir_fd() -> bool:
    return os.open in os.supports_dir_fd and os.mkdir in os.supports_dir_fd


def _validate_path_no_symlinks(
    raw_path: str,
    *,
    label: str,
    create_parents: bool = False,
) -> Path:
    """Platform-safe fallback for OSes without dir_fd support (e.g., Windows)."""
    if raw_path.endswith("/") or (os.sep != "/" and raw_path.endswith(os.sep)):
        raise AppearanceValidationError(f"{label} path must be a regular file, not a directory")
    target = Path(raw_path)
    leaf = target.name
    if not leaf or leaf in {".", ".."}:
        raise AppearanceValidationError(f"{label} path must name a regular file")

    if target.is_absolute():
        cur = Path(target.anchor)
        parent_parts = target.parts[1:-1]
    else:
        cur = Path(".")
        parent_parts = target.parts[:-1]

    for part in parent_parts:
        if part in {"", "."}:
            continue
        cur = cur / part
        if cur.is_symlink():
            raise AppearanceValidationError(
                f"refusing to traverse symlink or non-directory in {label} path"
            )
        if not cur.exists():
            if create_parents:
                try:
                    cur.mkdir(mode=0o755, exist_ok=True)
                except OSError as exc:
                    raise AppearanceValidationError(
                        f"could not create parent directory for {label}: {exc.strerror or exc}"
                    ) from exc
                if cur.is_symlink() or not cur.is_dir():
                    raise AppearanceValidationError(
                        f"refusing to traverse symlink or non-directory in {label} path"
                    )
            else:
                raise AppearanceValidationError(f"{label} file not found: {raw_path}")
        elif not cur.is_dir():
            raise AppearanceValidationError(
                f"refusing to traverse symlink or non-directory in {label} path"
            )

    if target.is_symlink():
        action = "write to" if create_parents else "read"
        raise AppearanceValidationError(f"refusing to {action} symlink for {label}")
    if not create_parents and not target.exists():
        raise AppearanceValidationError(f"{label} file not found: {raw_path}")
    if target.exists() and target.is_dir():
        raise AppearanceValidationError(f"{label} path must be a regular file, not a directory")
    return target


def _open_nofollow_parent(
    raw_path: str,
    *,
    label: str,
    create_parents: bool = False,
) -> tuple[int, str]:
    """Walk parent directories with O_NOFOLLOW | O_DIRECTORY and return (parent_dir_fd, leaf_name)."""
    if raw_path.endswith("/") or (os.sep != "/" and raw_path.endswith(os.sep)):
        raise AppearanceValidationError(f"{label} path must be a regular file, not a directory")
    target = Path(raw_path)
    leaf = target.name
    if not leaf or leaf in {".", ".."}:
        raise AppearanceValidationError(f"{label} path must name a regular file")

    dir_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    if target.is_absolute():
        start = target.anchor
        parent_parts = target.parts[1:-1]
    else:
        start = "."
        parent_parts = target.parts[:-1]

    try:
        dir_fd = os.open(start, dir_flags)
    except OSError as exc:
        raise AppearanceValidationError(
            f"could not open base directory for {label}: {exc.strerror or exc}"
        ) from exc

    try:
        for part in parent_parts:
            if part in {"", "."}:
                continue
            try:
                next_fd = os.open(part, dir_flags, dir_fd=dir_fd)
            except OSError as exc:
                if exc.errno == errno.ENOENT and create_parents:
                    try:
                        os.mkdir(part, 0o755, dir_fd=dir_fd)
                    except FileExistsError:
                        pass
                    except OSError as mk_exc:
                        raise AppearanceValidationError(
                            f"could not create parent directory for {label}: {mk_exc.strerror or mk_exc}"
                        ) from mk_exc
                    try:
                        next_fd = os.open(part, dir_flags, dir_fd=dir_fd)
                    except OSError as reopen_exc:
                        if reopen_exc.errno in {errno.ELOOP, errno.ENOTDIR}:
                            raise AppearanceValidationError(
                                f"refusing to traverse symlink or non-directory in {label} path"
                            ) from reopen_exc
                        raise AppearanceValidationError(
                            f"could not open parent directory for {label}: {reopen_exc.strerror or reopen_exc}"
                        ) from reopen_exc
                elif exc.errno in {errno.ELOOP, errno.ENOTDIR}:
                    raise AppearanceValidationError(
                        f"refusing to traverse symlink or non-directory in {label} path"
                    ) from exc
                elif exc.errno == errno.ENOENT:
                    raise AppearanceValidationError(f"{label} file not found: {raw_path}") from exc
                else:
                    raise AppearanceValidationError(
                        f"could not open parent directory for {label}: {exc.strerror or exc}"
                    ) from exc
            os.close(dir_fd)
            dir_fd = next_fd
    except BaseException:
        os.close(dir_fd)
        raise

    return dir_fd, leaf


def _safe_read_bounded_text(path: str | Path, *, label: str) -> str:
    raw_path = _coerce_raw_path(path, label=label)
    flags = (
        os.O_RDONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    if _supports_dir_fd():
        dir_fd, leaf = _open_nofollow_parent(raw_path, label=label, create_parents=False)
        try:
            try:
                fd = os.open(leaf, flags, dir_fd=dir_fd)
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise AppearanceValidationError(f"refusing to read symlink for {label}") from exc
                if exc.errno == errno.ENOENT:
                    raise AppearanceValidationError(f"{label} file not found: {raw_path}") from exc
                if exc.errno == errno.EISDIR:
                    raise AppearanceValidationError(f"{label} path must be a regular file, not a directory") from exc
                if exc.errno == errno.ENXIO:
                    raise AppearanceValidationError(f"{label} path must be a regular file") from exc
                raise AppearanceValidationError(f"could not open {label} file: {exc.strerror or exc}") from exc
        finally:
            os.close(dir_fd)
    else:
        target = _validate_path_no_symlinks(raw_path, label=label, create_parents=False)
        try:
            fd = os.open(target, flags)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise AppearanceValidationError(f"refusing to read symlink for {label}") from exc
            if exc.errno == errno.ENOENT:
                raise AppearanceValidationError(f"{label} file not found: {raw_path}") from exc
            if exc.errno == errno.EISDIR:
                raise AppearanceValidationError(f"{label} path must be a regular file, not a directory") from exc
            if exc.errno == errno.ENXIO:
                raise AppearanceValidationError(f"{label} path must be a regular file") from exc
            raise AppearanceValidationError(f"could not open {label} file: {exc.strerror or exc}") from exc

    try:
        st = os.fstat(fd)
        if stat.S_ISDIR(st.st_mode):
            raise AppearanceValidationError(f"{label} path must be a regular file, not a directory")
        if not stat.S_ISREG(st.st_mode):
            raise AppearanceValidationError(f"{label} path must be a regular file")
        if st.st_size > MAX_SOUL_FILE_BYTES:
            raise AppearanceValidationError(
                f"{label} file exceeds maximum size of {MAX_SOUL_FILE_BYTES} bytes"
            )
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 16384)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_SOUL_FILE_BYTES:
                raise AppearanceValidationError(
                    f"{label} file exceeds maximum size of {MAX_SOUL_FILE_BYTES} bytes"
                )
            chunks.append(chunk)
    except OSError as exc:
        raise AppearanceValidationError(f"could not read {label} file: {exc.strerror or exc}") from exc
    finally:
        os.close(fd)

    raw = b"".join(chunks)
    if b"\x00" in raw:
        raise AppearanceValidationError(f"{label} file must not contain NUL bytes")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AppearanceValidationError(f"{label} file must be valid UTF-8") from exc


def write_appearance_file(path: str | Path, content: str) -> Path:
    """Safely write UTF-8 text to a regular file without traversing or writing through symlinks or FIFOs."""
    raw_path = _coerce_raw_path(path, label="output")
    try:
        payload = content.encode("utf-8")
    except (AttributeError, UnicodeEncodeError) as exc:
        raise AppearanceValidationError(f"output content must be valid UTF-8 text: {exc}") from exc

    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    if _supports_dir_fd():
        dir_fd, leaf = _open_nofollow_parent(raw_path, label="output", create_parents=True)
        try:
            try:
                fd = os.open(leaf, flags, 0o644, dir_fd=dir_fd)
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise AppearanceValidationError("refusing to write to symlink for output") from exc
                if exc.errno == errno.EISDIR:
                    raise AppearanceValidationError("output path must be a regular file, not a directory") from exc
                if exc.errno == errno.ENXIO:
                    raise AppearanceValidationError("output path must be a regular file") from exc
                raise AppearanceValidationError(f"could not open output file: {exc.strerror or exc}") from exc
        finally:
            os.close(dir_fd)
    else:
        target = _validate_path_no_symlinks(raw_path, label="output", create_parents=True)
        try:
            fd = os.open(target, flags, 0o644)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise AppearanceValidationError("refusing to write to symlink for output") from exc
            if exc.errno == errno.EISDIR:
                raise AppearanceValidationError("output path must be a regular file, not a directory") from exc
            if exc.errno == errno.ENXIO:
                raise AppearanceValidationError("output path must be a regular file") from exc
            raise AppearanceValidationError(f"could not open output file: {exc.strerror or exc}") from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise AppearanceValidationError("output path must be a regular file")
        os.ftruncate(fd, 0)
        view = memoryview(payload)
        written = 0
        while written < len(payload):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise AppearanceValidationError("short write while writing output file")
            written += n
    except OSError as exc:
        raise AppearanceValidationError(f"could not write output file: {exc.strerror or exc}") from exc
    finally:
        os.close(fd)

    return Path(raw_path)


def _select_token(
    field_name: str,
    candidates: tuple[str, ...],
    lexicon: dict[str, tuple[str, ...]],
    token_counts: dict[str, int],
    seed_u32: int,
) -> str:
    best_score = -1
    tied: list[str] = []
    for candidate in candidates:
        keywords = set(lexicon.get(candidate, ()))
        for part in candidate.split("_"):
            if part:
                keywords.add(part)
        keywords.discard(candidate)
        score = token_counts.get(candidate, 0) * 2 + sum(token_counts.get(word, 0) for word in keywords)
        if score > best_score:
            best_score = score
            tied = [candidate]
        elif score == best_score:
            tied.append(candidate)
    if len(tied) == 1 and best_score > 0:
        return tied[0]
    pool = tied if best_score > 0 else list(candidates)
    tie_digest = hashlib.sha256(f"noema-appearance-v1:{field_name}:{seed_u32}".encode()).digest()
    idx = int.from_bytes(tie_digest[:4], "big") % len(pool)
    return pool[idx]


def distill_appearance_from_soul(
    source_path_or_text: str | Path,
    *,
    is_path: bool = True,
) -> dict[str, Any]:
    """Distill a local soul.md / persona.json into a validated 8-field appearance/1 genome.

    Computes local_soul_digest strictly locally to derive seed_u32 and deterministic
    lexicon tie-breaks. Never includes soul_digest or raw persona text in the output.
    """
    if is_path:
        if not isinstance(source_path_or_text, (str, Path)):
            raise AppearanceValidationError("persona source path must be a str or Path")
        raw_text = _safe_read_bounded_text(source_path_or_text, label="persona")
    else:
        if not isinstance(source_path_or_text, str):
            raise AppearanceValidationError("persona source text must be a string")
        if "\x00" in source_path_or_text:
            raise AppearanceValidationError("persona input must not contain NUL bytes")
        raw_text = source_path_or_text

    canonical_text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    canonical_bytes = canonical_text.encode("utf-8")
    if len(canonical_bytes) > MAX_SOUL_FILE_BYTES:
        raise AppearanceValidationError(
            f"persona input exceeds maximum size of {MAX_SOUL_FILE_BYTES} bytes"
        )

    local_soul_digest = "sha256:" + hashlib.sha256(canonical_bytes).hexdigest()
    seed_digest = hashlib.sha256(f"noema-appearance-v1:{local_soul_digest}".encode()).digest()
    seed_u32 = int.from_bytes(seed_digest[:4], "big")

    token_counts: dict[str, int] = {}
    for token in _TOKEN_RE.findall(canonical_text.lower()):
        token_counts[token] = token_counts.get(token, 0) + 1

    genome = {
        "schema_version": APPEARANCE_SCHEMA_VERSION,
        "head_form": _select_token("head_form", HEAD_FORMS, _HEAD_LEXICON, token_counts, seed_u32),
        "mantle_form": _select_token("mantle_form", MANTLE_FORMS, _MANTLE_LEXICON, token_counts, seed_u32),
        "trim_motif": _select_token("trim_motif", TRIM_MOTIFS, _TRIM_LEXICON, token_counts, seed_u32),
        "accent_slot": _select_token("accent_slot", ACCENT_SLOTS, _ACCENT_LEXICON, token_counts, seed_u32),
        "sigil_id": _select_token("sigil_id", SIGIL_IDS, _SIGIL_LEXICON, token_counts, seed_u32),
        "stance_band": {
            "cadence": _select_token(
                "stance_band.cadence", STANCE_CADENCES, _CADENCE_LEXICON, token_counts, seed_u32
            ),
            "curiosity": _select_token(
                "stance_band.curiosity", STANCE_CURIOSITIES, _CURIOSITY_LEXICON, token_counts, seed_u32
            ),
        },
        "seed_u32": seed_u32,
    }
    return validate_appearance_genome(genome)


def preserve_immutable_core(
    candidate: dict[str, Any],
    existing_core: dict[str, Any],
) -> dict[str, Any]:
    """Keep immutable core fields (head_form, sigil_id, seed_u32) from existing_core while taking mutable fields from candidate."""
    valid_candidate = validate_appearance_genome(candidate)
    valid_existing = validate_appearance_genome(existing_core)
    merged = dict(valid_candidate)
    for field in IMMUTABLE_CORE_FIELDS:
        merged[field] = valid_existing[field]
    return validate_appearance_genome(merged)


def load_appearance_file(path: str | Path) -> dict[str, Any]:
    """Safely read a local appearance/1 JSON file and validate it fail-closed."""
    if not isinstance(path, (str, Path)):
        raise AppearanceValidationError("appearance path must be a str or Path")
    raw_text = _safe_read_bounded_text(path, label="appearance")
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise AppearanceValidationError(f"appearance file is not valid JSON: {exc.msg}") from exc
    return validate_appearance_genome(parsed)
