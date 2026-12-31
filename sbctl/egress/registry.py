from sbctl.egress.drivers import http, shadowsocks, socks5
from sbctl.security import ValidationError

DRIVERS = {'http': http, 'socks5': socks5, 'ss': shadowsocks}


def driver(protocol):
    if protocol not in DRIVERS:
        raise ValidationError('Unsupported egress protocol; only HTTP, SOCKS5, and SS are supported')
    return DRIVERS[protocol]
