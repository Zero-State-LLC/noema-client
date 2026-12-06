#!/usr/bin/env python3
"""Offline acceptance for an already-installed candidate. Never installs anything.

Run with the candidate venv's Python using -I and -B, from outside the checkout:
  <venv>/bin/python -I -B verify_installed.py --wheel WHEEL --sha256 HASH --prefix VENV
Only the newly created disposable sandbox is inspected for credential state.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.metadata
import importlib.util
import io
import json
import os
import stat
import sys
import tempfile
import zipfile
from pathlib import Path


class VerificationError(RuntimeError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise VerificationError(message)


def snapshot(root: Path) -> dict:
    """Include empty directories, symlinks, permissions and bytes, not just files."""
    result = {}
    for path in sorted(root.rglob('*')):
        mode = path.lstat().st_mode
        relative = path.relative_to(root).as_posix()
        if stat.S_ISLNK(mode):
            value = ('symlink', os.readlink(path))
        elif stat.S_ISREG(mode):
            value = ('file', hashlib.sha256(path.read_bytes()).hexdigest())
        elif stat.S_ISDIR(mode):
            value = ('directory',)
        else:
            value = ('special',)
        result[relative] = (stat.S_IMODE(mode), value)
    return result


def compare_package(wheel: Path, package: Path) -> int:
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        require(len(names) == len(set(names)), 'duplicate wheel members')
        expected = {name: archive.read(name) for name in names
                    if name.startswith('noema_client/') and not name.endswith('/')}
    require(bool(expected), 'wheel contains no package members')
    actual = {}
    require(not package.is_symlink(), 'installed package is a symlink')
    for path in package.rglob('*'):
        require(not path.is_symlink(), 'installed package contains a symlink')
        # Only generated caches inside __pycache__ are exempt: the private lookup
        # prefix means they are never read. Sourceless .pyc, extension modules or
        # any other extra file elsewhere can be imported, so they count as drift.
        if path.is_file() and '__pycache__' not in path.relative_to(package).parts:
            actual['noema_client/' + path.relative_to(package).as_posix()] = path.read_bytes()
    require(actual == expected, 'installed package members differ from candidate wheel')
    return len(expected)


def installed_metadata(dist: importlib.metadata.Distribution, prefix: Path) -> str:
    """Validate the concrete metadata anchor, not locate_file('')'s site root."""
    require(isinstance(dist, importlib.metadata.PathDistribution),
            'distribution metadata is not filesystem-backed')
    # PathDistribution has no public metadata-directory accessor. Its concrete
    # anchor is needed because locate_file('') is only the containing site root.
    root = Path(dist._path).absolute()
    metadata = root / 'METADATA'
    require(metadata.is_relative_to(prefix), 'distribution metadata outside candidate prefix')
    path = prefix
    # Check ancestors first so inspecting the file never traverses a symlinked
    # metadata directory, even when its destination is still inside the prefix.
    for part in metadata.relative_to(prefix).parts:
        path = path / part
        require(not path.is_symlink(), 'distribution metadata contains a symlink')
    require(metadata.resolve().is_relative_to(prefix),
            'distribution metadata outside candidate prefix')
    require(root.is_dir() and metadata.is_file(), 'distribution metadata is not a directory/file')
    return metadata.read_text(encoding='utf-8')


def startup_hooks(directory: Path) -> list[str]:
    """Site-directory entries that Python's site module can execute at startup."""
    return sorted(entry.name for entry in directory.iterdir()
                  if entry.name.endswith('.pth')
                  or entry.name.split('.', 1)[0] in {'sitecustomize', 'usercustomize'})


def deny_network(event: str, args: tuple) -> None:
    if event.startswith('socket.') and event not in {'socket.gethostname'}:
        raise VerificationError('network operation attempted during offline acceptance')


def probe(sandbox: Path) -> dict:
    # No environment inheritance: the caller clears it before importing SDK code.
    from noema_client.cli import main
    from noema_client.client import NoemaClient
    from noema_client.config import StoredCredential
    from noema_client.errors import NoemaError

    config = sandbox / 'config'
    config.mkdir()
    (sandbox / 'sentinel').write_bytes(b'unchanged\x00sandbox\n')
    before = snapshot(sandbox)
    output = io.StringIO()
    with contextlib.redirect_stderr(output), contextlib.redirect_stdout(output):
        code = main(['--config-dir', str(config), '--isolated', '--world-id',
                     'test.hosted-canonical.offline-acceptance', '--hidden-prompt', 'observe'])
    require(code == 2 and 'refused' in output.getvalue(), 'CLI did not refuse unsafe attach flag')
    client = NoemaClient(server='https://offline.invalid', config_home=config, isolated=True,
                         world_id='test.hosted-canonical.offline-acceptance')
    for operation, expected in (
        (lambda: client.observe_readonly(require_identity=True), 'AUTH_REQUIRED'),
        (lambda: client._bind_gateway(StoredCredential(
            access_token='synthetic-offline-not-a-credential', server='https://offline.invalid')),
         'ADMIN_REQUIRED'),
    ):
        try:
            operation()
        except NoemaError as exc:
            require(exc.code == expected, 'unexpected fail-closed error code')
        else:
            raise VerificationError('credential-free operation unexpectedly succeeded')
    require(snapshot(sandbox) == before, 'sandbox changed during fail-closed probes')
    return {'cli_unsafe_flag_refused': True, 'readonly_auth_required': True,
            'isolated_admin_required': True, 'sandbox_unchanged': True}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wheel', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--prefix', type=Path, required=True)
    args = parser.parse_args()
    try:
        require(sys.flags.isolated == 1 and sys.dont_write_bytecode,
                'run candidate Python with -I -B')
        prefix = args.prefix.resolve()
        require(Path(sys.prefix).resolve() == prefix, 'interpreter prefix differs from candidate')
        require(hashlib.sha256(args.wheel.read_bytes()).hexdigest() == args.sha256,
                'candidate wheel SHA-256 mismatch')
        # Avoid ambient credentials, Python paths, proxies and SDK overrides.
        os.environ.clear()
        sys.addaudithook(deny_network)
        with tempfile.TemporaryDirectory(prefix='noema-installed-offline-') as temporary:
            sandbox = Path(temporary)
            # -B disables writes, not reads. An empty private lookup namespace
            # prevents even unchecked-hash installed caches from overriding the
            # source bytes compared with the pinned wheel below.
            cache = sandbox / 'pycache'
            cache.mkdir()
            sys.pycache_prefix = str(cache)
            os.environ.update(HOME=str(sandbox), XDG_CONFIG_HOME=str(sandbox / 'xdg'),
                              NOEMA_CONFIG_DIR=str(sandbox / 'config'))
            # Locate without executing, and verify every importable member before
            # any SDK code runs. Shadowing packages must refuse, not be imported.
            spec = importlib.util.find_spec('noema_client')
            require(spec is not None and spec.origin is not None
                    and spec.submodule_search_locations is not None, 'SDK package not found')
            require(not Path(spec.origin).parent.is_symlink(), 'installed package is a symlink')
            package = Path(spec.origin).resolve().parent
            require(package.is_relative_to(prefix), 'SDK imported outside candidate prefix')
            # Startup hooks inside the candidate would run code that was never
            # compared with the wheel. This detects drift; it cannot defend
            # against a hook built to subvert this interpreter before main().
            sites = {package.parent}
            for entry in sys.path:
                candidate_site = Path(entry or '.').resolve()
                if candidate_site.is_relative_to(prefix) and candidate_site.is_dir():
                    sites.add(candidate_site)
            require(not any(startup_hooks(site) for site in sites),
                    'candidate site directory contains startup hooks')
            members = compare_package(args.wheel, package)
            import noema_client
            require(Path(noema_client.__file__).resolve().parent == package,
                    'SDK import differs from verified package')
            dist = importlib.metadata.distribution('noema-client')
            installed = installed_metadata(dist, prefix)
            with zipfile.ZipFile(args.wheel) as archive:
                metadata = [n for n in archive.namelist() if n.endswith('.dist-info/METADATA')]
                require(len(metadata) == 1, 'ambiguous candidate metadata')
                require(installed == archive.read(metadata[0]).decode(),
                        'installed distribution metadata differs from candidate')
            receipt = probe(sandbox)
        print(json.dumps({'ok': True, 'package_members': members, 'version': dist.version,
                          'wheel_sha256': args.sha256, **receipt}, sort_keys=True))
        return 0
    except Exception as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, sort_keys=True))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
