"""No credentials, sockets, or hosted worlds."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from noema_client.client import NoemaClient
from noema_client.policy import ClientPolicy
from noema_client.runner import Runner
from noema_client.transport import HttpGateway
from noema_client.types import ActionProposal
from noema_client.wait_outbox import locked_outbox

pytestmark = pytest.mark.skipif(os.name != "posix", reason="requires private POSIX storage")
TOKEN = "never-store-this-fixture"
OBS = dict(player_id="player.boundary", world_name="Transport fixture", cycle=0)


def policy(path):
    return ClientPolicy(guard_wait=True, wait_outbox=str(path / "wait-outbox"))


def gateway(fn, token=TOKEN, base="https://example.invalid", **kwargs):
    return HttpGateway(base, SimpleNamespace(reveal=lambda: token), http=fn, **kwargs)


def ack(body, committed=False):
    cycle = int(committed)
    vote = dict(player_id=OBS["player_id"], cycles=1, wait_until_cycle=1,
                cycle_committed=committed, world_cycle=cycle)
    return dict(ok=True, request_id=body["request_id"], observation=dict(OBS, cycle=cycle),
                settled=False, events=[dict(event_type="WAIT", payload=vote)])


def begin(tmp_path):
    calls = []

    def outage(method, url, body, token):
        calls.append(body)
        raise TimeoutError

    gw = gateway(outage)
    gw._action_seq = 13
    runner = Runner(gw, SimpleNamespace(decide=lambda _: ActionProposal("WAIT")), policy(tmp_path))
    runner.ingest(OBS)
    assert runner.turn().reason == "WAIT_OUTBOX_BLOCKED"
    assert runner.turn().stopped
    (body,) = calls
    record = tmp_path / "wait-outbox/wait.json"
    assert TOKEN not in record.read_text()
    assert json.loads(record.read_bytes())["record"]["body"] == body
    assert body["client_action_sequence"] == 14 and body["arguments"] == {"expected_cycle": 0}
    assert record.stat().st_mode & 0o777 == 0o600
    return body, record


@pytest.mark.parametrize("committed", [False, True])
def test_play_preflight_keeps_newer_observation_and_entire_envelope(tmp_path, committed):
    original, record = begin(tmp_path)
    sent = []

    def post(method, url, body, token):
        sent.append(body)
        return ack(body, committed)

    client = NoemaClient("https://example.invalid", config_home=tmp_path, policy=policy(tmp_path))
    client._gateway = gateway(post)
    client.observation = Runner(None, None).ingest(dict(OBS, cycle=8))
    report = client.play(max_actions=1, adapter=SimpleNamespace(decide=lambda _: pytest.fail("adapter called")))
    assert report[0].ok and report[0].reason == "WAIT_OUTBOX_RECOVERED"
    assert report[0].proposal is None and report.opening_entry is None
    assert sent == [original] and client.observation.cycle == 8
    assert not json.loads(record.read_bytes())["record"]["pending"]
    assert client._gateway._action_seq == 14
    runner = Runner(client._gateway, SimpleNamespace(decide=lambda _: ActionProposal("WAIT")), policy(tmp_path))
    runner.ingest(OBS)
    status = runner.turn()
    assert status.stopped and sent == [original]
    assert status.reason == ("WAIT_OUTBOX_BLOCKED" if committed else "WAIT_OUTBOX_CURRENT")


@pytest.mark.parametrize("patch", [
    {"request_id": "another"}, {"settled": 1}, {"ok": 1}, {"events": []},
    {"events": [{"event_type": "MOVE"}]}, {"observation": dict(OBS, cycle=2)},
    {"observation": dict(OBS, cycle=False)}, {"observation": dict(OBS, cycle=0.0)},
    {"observation": dict(OBS, player_id="player.other")}, {"provenance": {"player_id": "other"}},
    {"ok": False, "error": {"code": "STALE_HEAD"}}, {"ok": False, "error": {"code": "SETTLEMENT_RESYNC"}},
])
def test_ambiguous_replay_stops_and_preserves_original(tmp_path, patch):
    original, record = begin(tmp_path)
    before = record.read_bytes()
    sent = []

    def post(method, url, body, token):
        sent.append(body)
        return ack(body) | patch

    runner = Runner(gateway(post), None, policy(tmp_path))
    assert runner.turn().reason == "WAIT_OUTBOX_BLOCKED"
    assert runner.turn().stopped
    assert sent == [original] and record.read_bytes() == before


@pytest.mark.parametrize("kwargs", [
    dict(token="different"), dict(base="https://other.invalid"), dict(command_path="/other"),
    dict(world_id="other"), dict(configured_world="other"), dict(seal="other"), dict(runtime="other"),
])
def test_scope_mismatch_never_dispatches(tmp_path, kwargs):
    _, record = begin(tmp_path)
    before = record.read_bytes()
    runner = Runner(gateway(lambda *a, **kw: pytest.fail("unexpected send"), **kwargs), None, policy(tmp_path))
    assert runner.turn().reason == "WAIT_OUTBOX_BLOCKED" and before == record.read_bytes()


@pytest.mark.parametrize("change", ["tamper", "public", "shared", "link", "hardlink", "temporary"])
def test_fail_closed_on_unsafe_storage(tmp_path, change):
    _, path = begin(tmp_path)
    if change == "tamper":
        path.write_bytes(path.read_bytes().replace(b'"expected_cycle":0', b'"expected_cycle":1'))
    if change == "public":
        path.chmod(0o644)
    if change == "shared":
        path.parent.chmod(0o755)
    if change == "link":
        path.symlink_to(path.rename(tmp_path / "other"))
    if change == "hardlink":
        os.link(path, tmp_path / "other")
    if change == "temporary":
        (path.parent / "wait.tmp").touch()
    runner = Runner(gateway(lambda *a: pytest.fail("unexpected send")), None, policy(tmp_path))
    assert runner.turn().reason == "WAIT_OUTBOX_BLOCKED"


def test_lock_contention_and_transport_fail_closed(tmp_path):
    p = policy(tmp_path)
    gw = gateway(None)
    with locked_outbox(p, gw):
        assert Runner(gw, None, p).turn().reason == "WAIT_OUTBOX_BLOCKED"
    assert Runner(None, None, p).turn().reason == "WAIT_OUTBOX_BLOCKED"
    with pytest.raises(ValueError):
        ClientPolicy(wait_outbox=str(tmp_path))
    assert not list(Path(p.wait_outbox).iterdir())


def test_play_blocked_scope_counts_no_actions(tmp_path):
    begin(tmp_path)
    client = NoemaClient("https://example.invalid", config_home=tmp_path, policy=policy(tmp_path))
    client._gateway = gateway(lambda *a: pytest.fail("unexpected send"), token="other")
    assert not client.act(ActionProposal("ENTER_WORLD")).ok
    report = client.play()
    assert report.detail == "WAIT_OUTBOX_BLOCKED"
    assert report.attempted == report.rejected == report.succeeded == 0


def test_play_waits_for_new_cycle_without_reentering_or_retrying(tmp_path):
    begin(tmp_path)
    sent = []

    def post(method, url, body, token):
        sent.append(body["command"])
        if body["command"] == "OBSERVE":
            if sent.count("OBSERVE") == 2:
                return {"ok": False, "error": {"code": "NOT_IN_WORLD"}}
            return {"ok": True, "observation": OBS}
        return ack(body)

    client = NoemaClient("https://example.invalid", config_home=tmp_path, policy=policy(tmp_path))
    client._gateway = gateway(post)
    assert client.play().detail == "WAIT_OUTBOX_RECOVERED"
    proposal = SimpleNamespace(decide=lambda _: ActionProposal("WAIT"))
    report = client.play(enter=False, adapter=proposal)
    assert report.detail == "WAIT_OUTBOX_CURRENT" and report[0].proposal is None
    assert report.attempted == report.succeeded == report.rejected == 0
    client.play(enter=False, adapter=proposal)
    assert sent == ["WAIT_IF_CURRENT", "OBSERVE", "OBSERVE"]
