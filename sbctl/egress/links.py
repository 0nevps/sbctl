"""Parse supported proxy links without exposing credentials in errors."""
import base64
import binascii
import re
from urllib.parse import unquote, urlsplit
from sbctl.egress.registry import driver
from sbctl.security import ValidationError, text


def decode64(value):
    raw = value.encode('ascii')
    return base64.b64decode(raw + b'=' * (-len(raw) % 4), altchars=b'-_', validate=True).decode('utf-8')


def decoded(value):
    if re.search(r'%(?![0-9a-fA-F]{2})', value):
        raise ValueError()
    return unquote(value, errors='strict')


def parse_link(value):
    """Return protocol, validated settings and optional fragment name; UDP defaults off."""
    try:
        value = text(value, 'Share link')
        if any(c.isspace() or ord(c) == 127 for c in value):
            raise ValueError()
        scheme, separator, body = value.partition('://')
        protocol = scheme.lower()
        if not separator or protocol not in ('http', 'socks5', 'ss'):
            raise ValidationError('Only http://, socks5://, and ss:// egress links are supported')
        body, _, fragment = body.partition('#')
        name = text(decoded(fragment), 'Egress name') if fragment else ''
        if '?' in body:
            raise ValidationError('Query parameters and SS plugins in share links are not supported')
        if protocol == 'ss':
            if '@' not in body:
                body = decode64(body)
                userinfo, separator, hostport = body.rpartition('@')
                if not separator:
                    raise ValueError()
            else:
                userinfo, _, hostport = body.rpartition('@')
                userinfo = decoded(userinfo)
                if ':' not in userinfo:
                    userinfo = decode64(userinfo)
            parsed = urlsplit('ss://' + hostport)
            if (parsed.path not in ('', '/') or parsed.query or parsed.fragment
                    or parsed.username is not None or parsed.password is not None
                    or not parsed.hostname or parsed.port is None):
                raise ValueError()
            method, separator, password = userinfo.partition(':')
            if not separator:
                raise ValueError()
            settings = {'server': parsed.hostname, 'port': parsed.port, 'udp': False,
                        'method': method, 'password': password}
        else:
            parsed = urlsplit(protocol + '://' + body)
            if parsed.path not in ('', '/') or not parsed.hostname or parsed.port is None:
                raise ValueError()
            settings = {'server': parsed.hostname, 'port': parsed.port, 'udp': False,
                        'username': decoded(parsed.username or ''), 'password': decoded(parsed.password or '')}
        return protocol, driver(protocol).validate(settings), name
    except ValidationError:
        raise
    except (ValueError, UnicodeError, binascii.Error):
        raise ValidationError('Invalid share link format; check encoding, server address, and port') from None
