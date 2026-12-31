"""Locked read-modify-write operations; failed mutations never reach disk."""
import copy
import fcntl
import json
import os
from pathlib import Path
from contextlib import contextmanager

from sbctl.security import ValidationError
from sbctl.core.transaction_manager import atomic_write, encode
from sbctl.core.validation import validate_state


def empty_state():
    return {'schema_version': 1, 'users': {}, 'inbounds': {}, 'egress': {}, 'bindings': {}}


class StateStore:
    def __init__(self, directory):
        self.directory = Path(directory).expanduser()
        if self.directory.is_symlink():
            raise ValidationError('Data directory cannot be a symlink; specify an actual directory')
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.directory.chmod(0o700)
        self.path = self.directory / 'state.json'
        self.deployment = None

    @contextmanager
    def locked(self):
        fd = os.open(self.directory / 'state.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'a') as lock:
            os.fchmod(lock.fileno(), 0o600)
            fcntl.flock(lock, fcntl.LOCK_EX)
            if self.deployment:
                self.deployment.recover()
            yield

    def _read(self):
        if self.path.is_symlink():
            raise ValidationError('State file state.json cannot be a symlink; operation aborted')
        if not self.path.exists():
            return empty_state()
        self.path.chmod(0o600)
        with self.path.open(encoding='utf-8') as stream:
            state = json.load(stream)
        if not isinstance(state, dict) or state.get('schema_version') != 1:
            raise ValidationError('Incompatible state schema version; use a matching sbctl version and do not edit state.json manually')
        for key in ('users', 'inbounds', 'egress', 'bindings'):
            if not isinstance(state.get(key), dict):
                raise ValidationError(f'Corrupted "{key}" field in state file. Preserve the original file and restore from a valid backup')
        validate_state(state)
        return state

    def read(self):
        with self.locked():
            return self._read()

    def update(self, mutation):
        with self.locked():
            state = self._read()
            result = mutation(state)
            validate_state(state)
            if self.deployment and state.get("deployed"):
                self.deployment.apply(state)
                return copy.deepcopy(result)
            atomic_write(self.path, encode(state))
            return copy.deepcopy(result)
