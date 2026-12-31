"""Shadowsocks outbound without plugins."""
import base64
import binascii
from sbctl.egress.drivers.common import endpoint, tcp_connection
from sbctl.security import ValidationError

METHODS = {'aes-128-gcm', 'aes-192-gcm', 'aes-256-gcm', 'chacha20-ietf-poly1305',
           'xchacha20-ietf-poly1305', '2022-blake3-aes-128-gcm',
           '2022-blake3-aes-256-gcm', '2022-blake3-chacha20-poly1305'}


def validate(values):
    settings = endpoint(values)
    method, password = values.get('method'), values.get('password')
    if not isinstance(method, str) or method not in METHODS:
        raise ValidationError('Unsupported Shadowsocks cipher; use an AEAD or Shadowsocks 2022 cipher')
    if not isinstance(password, str) or not password or any(ord(c) < 32 or ord(c) == 127 for c in password):
        raise ValidationError('Shadowsocks password cannot be empty or contain control characters')
    if method.startswith('2022-'):
        size = 16 if method == '2022-blake3-aes-128-gcm' else 32
        try:
            if any(len(base64.b64decode(key, validate=True)) != size for key in password.split(':')):
                raise ValueError()
        except (ValueError, binascii.Error):
            raise ValidationError('Invalid Shadowsocks 2022 key format or length') from None
    return {**settings, 'method': method, 'password': password}


def build_outbound(profile):
    settings = validate(profile['settings'])
    return {'type': 'shadowsocks', 'tag': profile['id'], 'server': settings['server'],
            'server_port': settings['port'], 'method': settings['method'],
            'password': settings['password']}


def test_connection(profile, timeout=5):
    return tcp_connection(profile, validate, timeout)
