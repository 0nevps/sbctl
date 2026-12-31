"""HTTP CONNECT proxy outbound."""
from sbctl.egress.drivers.common import endpoint, authentication, tcp_connection
from sbctl.security import ValidationError


def validate(values):
    settings = {**endpoint(values), **authentication(values)}
    if settings['udp']:
        raise ValidationError('HTTP egress does not support UDP')
    return settings


def build_outbound(profile):
    settings = validate(profile['settings'])
    outbound = {'type': 'http', 'tag': profile['id'], 'server': settings['server'],
                'server_port': settings['port']}
    if settings['username']:
        outbound.update(username=settings['username'], password=settings['password'])
    return outbound


def test_connection(profile, timeout=5):
    return tcp_connection(profile, validate, timeout)
