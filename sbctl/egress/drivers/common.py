"""Shared endpoint validation and explicitly limited TCP reachability checks."""
import ipaddress
import re
import socket
from sbctl.security import ValidationError, text


def endpoint(values):
    host = text(values.get('server'), 'Server address')
    try:
        ipaddress.ip_address(host)
    except ValueError:
        labels = host.rstrip('.').split('.')
        if len(host) > 253 or not all(re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', x) for x in labels):
            raise ValidationError('Invalid server address; enter an IP address or domain name')
    port = values.get('port')
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValidationError('Egress port must be an integer between 1 and 65535')
    if type(values.get('udp', False)) is not bool:
        raise ValidationError('UDP support flag must be true or false')
    return {'server': host, 'port': port, 'udp': values.get('udp', False)}


def authentication(values):
    username, password = values.get('username', ''), values.get('password', '')
    if not isinstance(username, str) or not isinstance(password, str):
        raise ValidationError('Egress username and password must be strings')
    if bool(username) != bool(password):
        raise ValidationError('Egress username and password must both be set or both be omitted')
    for value in (username, password):
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValidationError('Egress username and password cannot contain control characters')
    return {'username': username, 'password': password}


def tcp_connection(profile, validate, timeout):
    settings = validate(profile['settings'])
    with socket.create_connection((settings['server'], settings['port']), timeout):
        pass
    return {'authenticated': False, 'udp_verified': False,
            'note': 'TCP port reachable; proxy protocol, credentials, forwarding, and UDP were not verified'}
