"""Enable the running kernel's BBR without replacing kernels or other sysctl files."""
import os
from pathlib import Path
import shutil
import stat
import subprocess

from sbctl.core.transaction_manager import atomic_write
from sbctl.security import ValidationError
from sbctl.system.maintenance import INSTALL_LOCK, exclusive_lock


SYSCTL_ROOT = Path('/proc/sys')
CONFIG_PATH = Path('/etc/sysctl.d/99-sbctl-bbr.conf')
CONGESTION = 'net.ipv4.tcp_congestion_control'
QDISC = 'net.core.default_qdisc'
AVAILABLE = 'net.ipv4.tcp_available_congestion_control'
CONFIG = f'{QDISC} = fq\n{CONGESTION} = bbr\n'.encode()


def _read(key):
    return SYSCTL_ROOT.joinpath(*key.split('.')).read_text().strip()


def enabled():
    """Report the live TCP default, not whether a configuration file exists."""
    return _read(CONGESTION) == 'bbr'


def _set(key, value):
    subprocess.run(['sysctl', '-w', f'{key}={value}'],
                   check=True, capture_output=True, timeout=10)


def enable():
    """Apply only our two settings; restore runtime and our file on failure."""
    with exclusive_lock(INSTALL_LOCK):
        if CONFIG_PATH.is_symlink():
            raise ValidationError(f'BBR config path is a symlink; write aborted: {CONFIG_PATH}')
        previous_file = CONFIG_PATH.read_bytes() if CONFIG_PATH.exists() else None
        previous_mode = stat.S_IMODE(CONFIG_PATH.stat().st_mode) if previous_file is not None else None
        previous = {key: _read(key) for key in (QDISC, CONGESTION)}
        if 'bbr' not in _read(AVAILABLE).split():
            modprobe = shutil.which('modprobe')
            if modprobe:
                subprocess.run([modprobe, 'tcp_bbr'], capture_output=True, timeout=10)
            if 'bbr' not in _read(AVAILABLE).split():
                raise ValidationError('Current kernel does not support BBR or cannot load tcp_bbr; network settings unchanged. Use a host kernel with BBR support (containers may restrict this)')
        try:
            _set(QDISC, 'fq')
            _set(CONGESTION, 'bbr')
            if _read(QDISC) != 'fq' or not enabled():
                raise ValidationError('Kernel did not apply fq / bbr parameters')
            atomic_write(CONFIG_PATH, CONFIG)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            failures = []
            for key, value in previous.items():
                try:
                    _set(key, value)
                    if _read(key) != value:
                        raise ValidationError('Runtime parameter not restored')
                except (OSError, ValueError, subprocess.SubprocessError):
                    failures.append(key)
            try:
                if previous_file is None:
                    CONFIG_PATH.unlink(missing_ok=True)
                else:
                    atomic_write(CONFIG_PATH, previous_file)
                    os.chmod(CONFIG_PATH, previous_mode)
            except (OSError, ValueError):
                failures.append(str(CONFIG_PATH))
            if failures:
                raise ValidationError('Failed to enable BBR and rollback was incomplete; inspect manually: ' + ', '.join(failures)) from error
            raise ValidationError('Failed to enable BBR; restored previous runtime settings and config. Check kernel support, permissions, and disk space') from error
