"""Single-resident crash recovery for one guarded HTTP wait."""
from __future__ import annotations

import hmac
import json
import os
import re
import stat
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from noema_client.observations import to_observation
from noema_client.transport import HttpGateway


class OutboxBlocked(Exception):
    """Keep the record intact. No other action may be substituted."""


class WaitCurrent(Exception):
    """This cycle already has a confirmed vote."""


def _check(ok):
    if not ok:
        raise OutboxBlocked


def _encode(value):
    return json.dumps(value, allow_nan=False, separators=(",", ":")).encode()


def _private_directory(path):
    import fcntl

    parts = Path(path).parts
    _check(len(parts) > 1 and parts[0] == "/" and ".." not in parts)
    flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    root_uid = os.fstat(fd).st_uid
    try:
        for index, component in enumerate(parts[1:], 1):
            final = index == len(parts)-1
            if final:
                try:
                    os.mkdir(component, 0o700, dir_fd=fd)
                    os.fsync(fd)
                except FileExistsError:
                    pass
            child = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            st = os.fstat(fd)
            if final:
                _check(st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) == 0o700)
            else:
                _check(st.st_uid in (0, root_uid, os.getuid()) and (not st.st_mode & 0o022 or st.st_mode & stat.S_ISVTX))
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BaseException:
        os.close(fd)
        raise


@contextmanager
def locked_outbox(policy, gateway):
    fd = None
    try:
        _check(os.name == "posix" and policy.guard_wait is True and isinstance(gateway, HttpGateway))
        fd = _private_directory(policy.wait_outbox)
        box = WaitOutbox(fd, gateway, policy.wait_outbox)
    except Exception:
        if fd is not None:
            os.close(fd)
        raise OutboxBlocked from None
    try:
        yield box
    finally:
        os.close(fd)


_FIELDS = ("player_id", "world_name", "world_id", "genesis_id", "controller_id", "session_id")


def _identity(raw):
    values = {k: raw[k] for k in _FIELDS if raw.get(k) is not None}
    _check("player_id" in values and all(isinstance(v, str) and v for v in values.values()))
    return values


class WaitOutbox:
    def __init__(self, fd, gateway, path):
        self.dispatched = False
        self.fd = fd
        self.gateway = gateway
        self.path = path
        self.token = gateway._tokens.reveal()
        _check(isinstance(self.token, str) and self.token)
        self.key = self._scope_key()
        self.record = None
        files = set(os.listdir(fd))
        _check(files <= {"wait.json"})
        if files:
            flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
            with os.fdopen(os.open("wait.json", flags, dir_fd=fd), "rb") as source:
                st = os.fstat(source.fileno())
                _check(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid()
                       and st.st_nlink == 1 and stat.S_IMODE(st.st_mode) == 0o600)
                data = source.read(16385)
            _check(len(data) <= 16384)
            record = json.loads(data)["record"]
            _check(hmac.compare_digest(data, self._signed(record)))
            self._validate(record)
            self.record = record
            if not self.pending:
                gateway._action_seq = max(gateway._action_seq, record["body"]["client_action_sequence"])

    def _scope_key(self):
        g = self.gateway
        url = urlsplit(g.command_url)
        _check(url.scheme in ("http", "https") and url.netloc and url.username is None
               and not url.query and not url.fragment)
        base = urlsplit(g.base_url)
        _check((url.scheme, url.netloc) == (base.scheme, base.netloc))
        _check(url.scheme == "https" or url.hostname in ("localhost", "127.0.0.1", "::1"))
        scope = ["noema-client/wait/1", self.path, g.base_url, g.command_url, g.world_id, g.configured_world,
                 g.runtime, g.client_version, g.seal, g._admin_token]
        return hmac.digest(self.token.encode(), _encode(scope), "sha256")

    def _signed(self, record):
        tag = hmac.digest(self.key, _encode(record), "sha256").hex()
        return _encode({"record": record, "tag": tag})

    def _validate(self, record):
        _check(set(record) == {"pending", "identity", "body", "confirmed_cycle"} and type(record["pending"]) is bool)
        _check(_identity(record["identity"]) == record["identity"])
        body = record["body"]
        seq, cycle = body["client_action_sequence"], body["arguments"]["expected_cycle"]
        _check(type(seq) is int and 0 < seq < 2**53 and type(cycle) is int and 0 <= cycle < 2**53)
        confirmed = record["confirmed_cycle"]
        if record["pending"]:
            _check(confirmed is None)
        else:
            _check(type(confirmed) is int and confirmed in (cycle, cycle+1))
        request, key = body["request_id"], body["idempotency_key"]
        _check(all(re.fullmatch(r"[A-Za-z0-9.:_-]{1,128}", v) for v in (request, key)))
        expected = self.gateway._command_envelope("WAIT_IF_CURRENT", {"expected_cycle": cycle}, key, request, seq, self.gateway.world_id)
        _check(_encode(body) == _encode(expected))

    def _save(self, record):
        self._validate(record)
        data = self._signed(record)
        _check(len(data) <= 16384 and self.token.encode() not in data)
        fd = os.open("wait.tmp", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=self.fd)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(fd)
        os.replace("wait.tmp", "wait.json", src_dir_fd=self.fd, dst_dir_fd=self.fd)
        os.fsync(self.fd)
        self.record = record

    @property
    def pending(self):
        return self.record is not None and self.record["pending"]

    def vote(self, observation, args, request_id=None, idempotency_key=None):
        try:
            _check(not self.pending and observation.cycle == args["expected_cycle"])
            identity = _identity(observation.raw)
            if self.record:
                _check(identity == self.record["identity"]
                       and args["expected_cycle"] >= self.record["confirmed_cycle"])
                if args == self.record["body"]["arguments"]:
                    raise WaitCurrent
            body = self.gateway._command_envelope(
                "WAIT_IF_CURRENT", args, idempotency_key or "idem."+uuid.uuid4().hex,
                request_id or "req."+uuid.uuid4().hex, self.gateway._action_seq+1, self.gateway.world_id)
            self._save(dict(pending=True, identity=identity, body=body, confirmed_cycle=None))
        except WaitCurrent:
            raise
        except Exception:
            raise OutboxBlocked from None
        return self.dispatch(observation)

    def dispatch(self, observation):
        try:
            _check(self.pending and self.key == self._scope_key() and self.gateway._tokens.reveal() == self.token)
            identity = self.record["identity"]
            if observation is not None and observation.self_id:
                _check(identity == _identity(observation.raw))
            body = self.record["body"]
            self.dispatched = True
            wire = _encode(body)
            result = self.gateway._send_envelope(
                lambda: json.loads(wire), body["idempotency_key"], body["request_id"],
                body["client_action_sequence"], retries=0, outbox_token=self.token,
            )
            raw = result.raw
            _check(result.ok and raw["ok"] is True and not result.error and result.http_status in (None, 200)
                   and raw["request_id"] == body["request_id"] and type(result.settled) is bool
                   and isinstance(raw["events"], list) and all(isinstance(e, dict) for e in raw["events"]))
            seen = to_observation(result.observation)
            cycle = body["arguments"]["expected_cycle"]
            (vote,) = [e["payload"] for e in raw["events"] if e.get("event_type") == "WAIT"]
            committed = vote["cycle_committed"]
            _check(type(committed) is bool and seen.cycle == cycle + int(committed)
                   and seen.cycle < 2**53 and vote["player_id"] == identity["player_id"]
                   and type(vote["cycles"]) is int and vote["cycles"] == 1
                   and type(vote["wait_until_cycle"]) is int and vote["wait_until_cycle"] == cycle + 1
                   and type(vote["world_cycle"]) is int and vote["world_cycle"] == seen.cycle)
            _check(all(seen.raw.get(k) == v for k, v in identity.items()))
            provenance = raw.get("provenance") or {}
            _check(all(provenance.get(k, v) == v for k, v in identity.items()))
            self._save(dict(self.record, pending=False, confirmed_cycle=seen.cycle))
            return result
        except Exception:
            raise OutboxBlocked from None
