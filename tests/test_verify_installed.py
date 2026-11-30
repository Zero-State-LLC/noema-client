"""Offline verifier regressions. No installation or real credential access."""
import importlib.util
from pathlib import Path
import socket
import subprocess
import sys
import zipfile

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'verify_installed.py'
spec = importlib.util.spec_from_file_location('verify_installed', SCRIPT)
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)


@pytest.fixture
def candidate(tmp_path):
    package = tmp_path / 'noema_client'
    package.mkdir()
    (package / '__init__.py').write_bytes(b'version = "test"\n')
    wheel = tmp_path / 'candidate.whl'
    with zipfile.ZipFile(wheel, 'w') as archive:
        archive.writestr('noema_client/__init__.py', b'version = "test"\n')
    return wheel, package


def test_exact_candidate_members(candidate):
    wheel, package = candidate
    assert verifier.compare_package(wheel, package) == 1


@pytest.mark.parametrize('mutation', ['changed', 'extra', 'missing', 'symlink'])
def test_rejects_package_drift(candidate, mutation):
    wheel, package = candidate
    member = package / '__init__.py'
    if mutation == 'changed':
        member.write_bytes(b'changed')
    elif mutation == 'extra':
        (package / 'extra.py').write_bytes(b'extra')
    elif mutation == 'missing':
        member.unlink()
    else:
        (package / 'alias.py').symlink_to(member)
    with pytest.raises(verifier.VerificationError):
        verifier.compare_package(wheel, package)


def test_duplicate_wheel_member_rejected(candidate):
    wheel, package = candidate
    with pytest.warns(UserWarning), zipfile.ZipFile(wheel, 'a') as archive:
        archive.writestr('noema_client/__init__.py', b'other')
    with pytest.raises(verifier.VerificationError, match='duplicate'):
        verifier.compare_package(wheel, package)


def test_sandbox_snapshot_detects_files_modes_and_empty_directories(tmp_path):
    sentinel = tmp_path / 'sentinel'
    sentinel.write_bytes(b'before')
    initial = verifier.snapshot(tmp_path)
    sentinel.chmod(0o600)
    sentinel.write_bytes(b'after')
    assert verifier.snapshot(tmp_path) != initial
    initial = verifier.snapshot(tmp_path)
    (tmp_path / 'empty').mkdir()
    assert verifier.snapshot(tmp_path) != initial


def test_fail_closed_probes_do_not_touch_sandbox_or_network(tmp_path, monkeypatch):
    # Clear ambient SDK credentials before importing/constructing SDK clients.
    for name in list(__import__('os').environ):
        if name.startswith('NOEMA_'):
            monkeypatch.delenv(name)
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'xdg'))

    def forbidden(*args, **kwargs):
        pytest.fail('network attempted')

    monkeypatch.setattr(socket.socket, 'connect', forbidden)
    monkeypatch.setattr(socket, 'getaddrinfo', forbidden)
    assert all(verifier.probe(tmp_path).values())
    assert not (tmp_path / 'config' / 'credential.json').exists()


@pytest.mark.parametrize('event', ['socket.connect', 'socket.connect_ex', 'socket.getaddrinfo', 'socket.bind'])
def test_network_audit_guard(event):
    with pytest.raises(verifier.VerificationError, match='network'):
        verifier.deny_network(event, ())


def test_nonisolated_invocation_fails_before_import_or_wheel_read(tmp_path):
    result = subprocess.run([sys.executable, str(SCRIPT), '--wheel', str(tmp_path / 'absent'),
                             '--sha256', '0' * 64, '--prefix', str(tmp_path)],
                            capture_output=True, text=True, check=False)
    assert result.returncode == 1
    assert 'run candidate Python with -I -B' in result.stdout
