"""Bounded subprocess interface. Configuration failures never echo secrets."""
import re
import subprocess
from sbctl.security import ValidationError


class SingBox:
    def __init__(self, binary='sing-box'):
        self.binary = str(binary)

    def installed_version(self):
        """Read the installed binary's version string without enforcing engine requirements."""
        result = subprocess.run([self.binary, 'version'], capture_output=True, text=True, timeout=10, check=True)
        match = re.search(r'sing-box version (\S+)', result.stdout)
        if match:
            return match.group(1)
        lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        return lines[0] if lines else ''

    def version(self):
        result = subprocess.run([self.binary, 'version'], capture_output=True, text=True, timeout=10, check=True)
        if not re.search(r'sing-box version 1\.14\.\d+', result.stdout):
            raise ValidationError('Unsupported sing-box version; only 1.14.x is supported')
        if 'with_acme' not in result.stdout:
            raise ValidationError('This sing-box build lacks ACME support (missing with_acme)')
        return result.stdout.splitlines()[0]

    def check(self, path):
        result = subprocess.run([self.binary, 'check', '-c', str(path)], capture_output=True, timeout=30)
        if result.returncode:
            raise ValidationError('sing-box configuration check failed; changes were not applied. Review node and egress settings (detailed errors are hidden to avoid leaking secrets)')

    def keypair(self):
        result = subprocess.run([self.binary, 'generate', 'reality-keypair'], capture_output=True, text=True, timeout=10, check=True)
        pairs = dict(line.split(': ', 1) for line in result.stdout.strip().splitlines())
        return pairs['PrivateKey'], pairs['PublicKey']
