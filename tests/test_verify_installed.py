"""Offline verifier regressions. No installation or real credential access."""
import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import py_compile
import shutil
import socket
import subprocess
import sys
import zipfile

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'verify_installed.py'
spec = importlib.util.spec_from_file_location('verify_installed', SCRIPT)
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)


def source_version(package):
    """Read __version__ from source without importing the package."""
    tree = ast.parse((package / '_version.py').read_text())
    for node in tree.body:
        if (isinstance(node, ast.Assign)
                and any(getattr(t, 'id', None) == '__version__' for t in node.targets)):
            return ast.literal_eval(node.value)
    raise AssertionError('no __version__ in source')


@pytest.fixture
def installed_candidate(tmp_path):
    """Copy source into an install-shaped tree without installing any package."""
    prefix = tmp_path / 'prefix'
    site = prefix / 'site-packages'
    package = site / 'noema_client'
    shutil.copytree(SCRIPT.parents[1] / 'src' / 'noema_client', package,
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    # The source version, not a pinned literal: these tests check that the
    # verified source is what runs, whatever release the checkout carries.
    version = source_version(package)
    metadata = site / f'noema_client-{version}.dist-info'
    metadata.mkdir()
    (metadata / 'METADATA').write_text(
        f'Metadata-Version: 2.1\nName: noema-client\nVersion: {version}\n')
    wheel = tmp_path / 'candidate.whl'
    with zipfile.ZipFile(wheel, 'w') as archive:
        for path in sorted(site.rglob('*')):
            if path.is_file():
                archive.write(path, path.relative_to(site).as_posix())
    return prefix, site, package, metadata, wheel


def run_installed_candidate(candidate):
    prefix, site, _, _, wheel = candidate
    # -I removes checkout/PYTHONPATH imports. Only this synthetic candidate is
    # added, retaining the existing interpreter's already-installed dependencies.
    bootstrap = '''
import json, runpy, sys
sys.prefix = sys.argv[1]
sys.path.insert(0, sys.argv[2])
script, wheel, digest = sys.argv[3:]
sys.argv = [script, '--wheel', wheel, '--sha256', digest, '--prefix', sys.prefix]
namespace = runpy.run_path(script)
code = namespace['main']()
if 'noema_client' in sys.modules:
    print(json.dumps({'imported_version': sys.modules['noema_client'].__version__}))
raise SystemExit(code)
'''
    result = subprocess.run(
        [sys.executable, '-I', '-B', '-c', bootstrap, str(prefix), str(site),
         str(SCRIPT), str(wheel), hashlib.sha256(wheel.read_bytes()).hexdigest()],
        capture_output=True, text=True, check=False,
    )
    return result, [json.loads(line) for line in result.stdout.splitlines()]


def test_clean_installed_candidate_passes(installed_candidate):
    result, receipts = run_installed_candidate(installed_candidate)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert receipts[0]['ok'] is True
    assert receipts[1]['imported_version'] == source_version(installed_candidate[2])


def test_unchecked_hash_bytecode_cannot_override_verified_source(installed_candidate):
    _, _, package, _, _ = installed_candidate
    version = package / '_version.py'
    original = version.read_bytes()
    expected = source_version(package)
    assert expected != '9.9.9'
    version.write_text('__version__ = "9.9.9"\n')
    cache = Path(py_compile.compile(
        str(version), doraise=True,
        invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,
    ))
    version.write_bytes(original)
    assert int.from_bytes(cache.read_bytes()[4:8], 'little') == 1
    before = verifier.snapshot(package)
    result, receipts = run_installed_candidate(installed_candidate)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert receipts[0]['ok'] is True
    assert receipts[1]['imported_version'] == expected, receipts
    assert verifier.snapshot(package) == before


def test_sourceless_package_shadow_rejected_before_sdk_import(installed_candidate, tmp_path):
    _, _, package, _, _ = installed_candidate
    shadow = package / '_version'
    shadow.mkdir()
    source = tmp_path / 'shadow.py'
    source.write_text('__version__ = "9.9.9"\n')
    py_compile.compile(str(source), cfile=str(shadow / '__init__.pyc'), doraise=True)
    before = verifier.snapshot(package)
    result, receipts = run_installed_candidate(installed_candidate)
    assert result.returncode == 1, receipts
    assert receipts[0]['ok'] is False
    assert all('imported_version' not in receipt for receipt in receipts), receipts
    assert verifier.snapshot(package) == before


@pytest.mark.parametrize('hook', ['startup.pth', 'sitecustomize.py', 'usercustomize'])
def test_site_startup_hooks_rejected_before_sdk_import(installed_candidate, hook):
    _, site, _, _, _ = installed_candidate
    if '.' in hook:
        (site / hook).write_text('')
    else:
        (site / hook).mkdir()
    result, receipts = run_installed_candidate(installed_candidate)
    assert result.returncode == 1, receipts
    assert receipts[0]['ok'] is False
    assert 'startup' in receipts[0]['error']
    assert all('imported_version' not in receipt for receipt in receipts), receipts


@pytest.mark.parametrize('target', ['directory', 'file'])
@pytest.mark.parametrize('location', ['external', 'internal'])
def test_external_distribution_metadata_symlink_rejected(
    installed_candidate, tmp_path, target, location,
):
    prefix, _, _, metadata, _ = installed_candidate
    destination = tmp_path if location == 'external' else prefix
    if target == 'directory':
        external = destination / 'relocated.dist-info'
        metadata.rename(external)
        metadata.symlink_to(external, target_is_directory=True)
    else:
        external = destination / 'relocated-METADATA'
        (metadata / 'METADATA').rename(external)
        (metadata / 'METADATA').symlink_to(external)
    before = verifier.snapshot(tmp_path)
    result, receipts = run_installed_candidate(installed_candidate)
    assert result.returncode == 1, receipts
    assert receipts[0]['ok'] is False
    assert 'metadata' in receipts[0]['error']
    assert verifier.snapshot(tmp_path) == before


def test_actual_metadata_directory_outside_candidate_rejected(tmp_path):
    prefix = tmp_path / 'prefix'
    prefix.mkdir()
    outside = tmp_path / 'outside.dist-info'
    outside.mkdir()
    (outside / 'METADATA').write_text('Name: noema-client\nVersion: 0.3.0\n')
    dist = verifier.importlib.metadata.PathDistribution(outside)
    with pytest.raises(verifier.VerificationError, match='metadata outside'):
        verifier.installed_metadata(dist, prefix)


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
