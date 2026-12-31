"""Upgrade to an explicit or latest stable 1.14.x official build, preserving rollback."""
import hashlib
import io
import json
import platform
import re
import subprocess
import tarfile
import urllib.request
from pathlib import Path
from sbctl.core.transaction_manager import atomic_write
from sbctl.security import ValidationError
from sbctl.system.maintenance import INSTALL_LOCK, exclusive_lock
from sbctl.system.singbox import SingBox


def download(url):
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read(128 * 1024 * 1024)


def resolve_release(version=None):
    """Resolve an explicit 1.14.x tag or the latest stable 1.14.x GitHub release."""
    version = (version or '').strip()
    if version:
        if not re.fullmatch(r'1\.14\.\d+', version):
            raise ValidationError('Enter a full sing-box 1.14.x stable version such as 1.14.4 without the leading v')
        release = json.loads(download(f'https://api.github.com/repos/SagerNet/sing-box/releases/tags/v{version}'))
        if release.get('prerelease') or release.get('draft'):
            raise ValidationError('This sing-box release is a prerelease or draft; select a stable version')
        return version, release
    latest = json.loads(download('https://api.github.com/repos/SagerNet/sing-box/releases/latest'))
    if isinstance(latest, dict) and not latest.get('prerelease') and not latest.get('draft'):
        match = re.fullmatch(r'v(1\.14\.\d+)', str(latest.get('tag_name', '')))
        if match:
            return match.group(1), latest
    releases = json.loads(download('https://api.github.com/repos/SagerNet/sing-box/releases?per_page=100'))
    candidates = []
    for item in releases if isinstance(releases, list) else ():
        if not isinstance(item, dict) or item.get('prerelease') or item.get('draft'):
            continue
        match = re.fullmatch(r'v1\.14\.(\d+)', str(item.get('tag_name', '')))
        if match:
            candidates.append((int(match.group(1)), f'1.14.{match.group(1)}', item))
    if not candidates:
        raise ValidationError('No stable sing-box 1.14.x release found; specify a version manually or check network connectivity')
    _, resolved, release = max(candidates, key=lambda entry: entry[0])
    return resolved, release


def upgrade(deployment, version=None):
    version = (version or '').strip()
    if version and not re.fullmatch(r'1\.14\.\d+', version):
        raise ValidationError('Enter a full sing-box 1.14.x stable version such as 1.14.4 without the leading v')
    arch = {'x86_64': 'amd64', 'aarch64': 'arm64'}.get(platform.machine())
    if platform.system() != 'Linux' or arch is None:
        raise ValidationError('Upgrade is only supported on Linux x86_64 or aarch64')
    version, release = resolve_release(version)
    name = f'sing-box-{version}-linux-{arch}'
    asset = next((a for a in release['assets'] if a['name'] == name + '.tar.gz'), None)
    if not asset or not asset.get('digest', '').startswith('sha256:'):
        raise ValidationError('Matching sing-box release archive or official SHA-256 digest was not found; upgrade aborted')
    # Construct the official URL rather than following an arbitrary metadata URL.
    data = download(f'https://github.com/SagerNet/sing-box/releases/download/v{version}/{name}.tar.gz')
    if 'sha256:' + hashlib.sha256(data).hexdigest() != asset['digest']:
        raise ValidationError('Downloaded sing-box archive does not match the official SHA-256 digest; upgrade aborted')
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
        member = archive.getmember(name + '/sing-box')
        if not member.isfile():
            raise ValidationError('Unexpected sing-box binary entry in release archive; upgrade aborted')
        binary_data = archive.extractfile(member).read()
    binary = Path(deployment.engine.binary).resolve()
    candidate = binary.with_name('sing-box.candidate')
    backup = binary.with_name('sing-box.previous')
    keep_backup = False
    try:
        atomic_write(candidate, binary_data)
        candidate.chmod(0o755)
        engine = SingBox(candidate)
        engine.version()
        if deployment.config_path.exists():
            engine.check(deployment.config_path)
        with exclusive_lock(INSTALL_LOCK), deployment.store.locked():
            if deployment.config_path.exists():
                engine.check(deployment.config_path)
            was_active = deployment.service.active()
            atomic_write(backup, binary.read_bytes())
            backup.chmod(0o755)
            atomic_write(binary, binary_data)
            binary.chmod(0o755)
            try:
                if was_active:
                    deployment.service.restart()
                    deployment.service.health(json.loads(deployment.config_path.read_text()))
            except Exception as failure:
                try:
                    atomic_write(binary, backup.read_bytes())
                    binary.chmod(0o755)
                    if was_active:
                        deployment.service.restart()
                        deployment.service.health(json.loads(deployment.config_path.read_text()))
                except Exception as recovery:
                    keep_backup = True
                    raise ValidationError('New sing-box failed startup health checks and rollback also failed. Check "Service > Check status" and "View logs"') from recovery
                raise ValidationError('New sing-box failed startup health checks; rolled back to previous binary and restarted service. Check "Service > Check status" and "View logs"') from failure
    finally:
        candidate.unlink(missing_ok=True)
        if not keep_backup:
            backup.unlink(missing_ok=True)
    return version
