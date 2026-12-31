"""Journaled deployment. A pending journal is recovered before the next mutation."""
import json
import os
from pathlib import Path
import tempfile
import time
import uuid
from sbctl.core.config_builder import build
from sbctl.security import ValidationError


def atomic_write(path, content):
    path = Path(path)
    if path.is_symlink():
        raise ValidationError('Target path is a symlink; write aborted to avoid overwriting another file')
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(prefix='.pending-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode()


class Deployment:
    def __init__(self, store, config_path, engine, service):
        self.store, self.config_path = store, Path(config_path)
        self.engine, self.service = engine, service
        self.journal = store.directory / 'transaction.json'
        self.backups = store.directory / 'backups'
        self.backups.mkdir(exist_ok=True, mode=0o700)
        self.backups.chmod(0o700)

    def snapshot(self):
        return {'state': self.store.path.read_text() if self.store.path.exists() else None,
                'config': self.config_path.read_text() if self.config_path.exists() else None,
                'active': self.service.active()}

    def backup(self):
        now = time.time_ns()
        stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(now // 1_000_000_000))
        name = f'{stamp}-{now % 1_000_000_000:09d}-{uuid.uuid4().hex[:8]}.json'
        atomic_write(self.backups / name, encode(self.snapshot()))
        return name

    def recover(self):
        if not self.journal.exists():
            return
        previous = json.loads(self.journal.read_text())
        for path, key in ((self.store.path, 'state'), (self.config_path, 'config')):
            if previous[key] is None:
                path.unlink(missing_ok=True)
            else:
                atomic_write(path, previous[key].encode())
        if previous['active']:
            self.service.restart()
            self.service.health(json.loads(previous['config']))
        else:
            self.service.stop()
        self.journal.unlink()

    def apply(self, state):
        from sbctl.core.validation import validate_state
        validate_state(state)
        config = build(state, str(self.store.directory / 'acme'))
        candidate = self.store.directory / 'candidate.json'
        try:
            atomic_write(candidate, encode(config))
            self.engine.version()
            self.engine.check(candidate)
            if getattr(self.service, "preflight", None):
                if not self.service.active():
                    self.service.preflight(config)
                elif self.config_path.exists():
                    from sbctl.system.network import inbound_listeners
                    current = json.loads(self.config_path.read_text())
                    reused = {(proto, port) for proto, _, port in inbound_listeners(current)}
                    if any(i.get('tls', {}).get('certificate_provider') for i in current.get('inbounds', [])):
                        reused.add(('tcp', 80))
                    added = []
                    for inbound in config['inbounds']:
                        if inbound['type'] == 'direct':
                            protos = (inbound['network'],) if inbound.get('network') else ('tcp', 'udp')
                        else:
                            protos = ('udp',) if inbound['type'] == 'hysteria2' else ('tcp',)
                        for proto in protos:
                            if (proto, inbound['listen_port']) not in reused:
                                added.append({'type': 'direct', 'listen': inbound.get('listen', '::'),
                                              'listen_port': inbound['listen_port'], 'network': proto})
                    if any(i.get('tls', {}).get('certificate_provider') for i in config['inbounds']) and ('tcp', 80) not in reused:
                        added.append({'type': 'direct', 'listen': '::', 'listen_port': 80, 'network': 'tcp'})
                    if added:
                        self.service.preflight({'inbounds': added})
            previous = self.snapshot()
            self.backup()
            atomic_write(self.journal, encode(previous))
            try:
                atomic_write(self.config_path, encode(config))
                atomic_write(self.store.path, encode(state))
                self.service.restart()
                self.service.health(config)
                self.journal.unlink()
            except Exception as failure:
                try:
                    self.recover()
                except Exception as recovery:
                    raise ValidationError('Failed to apply new config and recovery also failed. transaction.json has been kept; stop making changes, inspect service logs, disk space, and permissions, and do not delete transaction.json') from recovery
                raise ValidationError('Change could not be applied; restored previous state, config, and service status. Check node/egress settings and service logs') from failure
            self.prune(state.get("backup_keep", 20))
        finally:
            candidate.unlink(missing_ok=True)

    def restore(self, name):
        if Path(name).name != name or not name.endswith('.json'):
            raise ValidationError('Invalid backup filename. Select a backup from "Backup & Restore > Restore from backup"')
        snapshot = json.loads((self.backups / name).read_text())
        if snapshot['state'] is None:
            raise ValidationError('This backup does not contain state data and cannot be restored. Choose another backup')
        state = json.loads(snapshot['state'])
        if state.get('schema_version') != 1:
            raise ValidationError('Incompatible backup schema version. Use a matching sbctl version or choose another backup')
        self.apply(state)

    def prune(self, keep):
        if type(keep) is not int or keep < 1:
            raise ValidationError('Retention count must be an integer of at least 1')
        files = sorted(self.backups.glob('*.json'), reverse=True)
        for path in files[keep:]:
            path.unlink()
