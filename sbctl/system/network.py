import concurrent.futures
import errno
import ipaddress
import socket
import urllib.request
from sbctl.security import PortInUse, ValidationError


def public_addresses():
    def fetch(item):
        family, url = item
        try:
            with urllib.request.urlopen(url, timeout=4) as response:
                address = response.read(128).decode().strip()
            parsed = ipaddress.ip_address(address)
            if parsed.is_global:
                return family, address
        except (OSError, ValueError):
            pass
        return None

    targets = [('ipv4', 'https://api4.ipify.org'), ('ipv6', 'https://api6.ipify.org')]
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        return dict(item for item in pool.map(fetch, targets) if item is not None)


def inbound_listeners(config):
    """Yield transport, bind address and port for each configured listener."""
    for inbound in config['inbounds']:
        if inbound['type'] == 'direct':
            protocols = (inbound['network'],) if inbound.get('network') else ('tcp', 'udp')
        else:
            protocols = ('udp',) if inbound['type'] == 'hysteria2' else ('tcp',)
        for protocol in protocols:
            yield protocol, inbound.get('listen', '::'), inbound['listen_port']


def check_available(config):
    """Local bind checks only. Internet reachability still requires an external probe."""
    listeners = list(inbound_listeners(config))
    if any(i.get('tls', {}).get('certificate_provider') for i in config['inbounds']):
        listeners.append(('tcp', '::', 80))
    for protocol, address, port in listeners:
        kind = socket.SOCK_DGRAM if protocol == 'udp' else socket.SOCK_STREAM
        ip = ipaddress.ip_address(address)
        family = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
        try:
            with socket.socket(family, kind) as sock:
                if kind == socket.SOCK_STREAM:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                if family == socket.AF_INET6:
                    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
                sock.bind((address, port))
        except OSError as error:
            if family == socket.AF_INET6 and ip.is_unspecified and error.errno in (errno.EAFNOSUPPORT, errno.EPROTONOSUPPORT):
                try:
                    with socket.socket(socket.AF_INET, kind) as sock:
                        if kind == socket.SOCK_STREAM:
                            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                        sock.bind(('0.0.0.0', port))
                    continue
                except OSError as fallback_error:
                    error = fallback_error
                    address = '0.0.0.0'
            if error.errno == errno.EADDRINUSE:
                raise PortInUse(f'Listen port is already in use: {protocol.upper()} [{address}]:{port}') from None
            raise ValidationError(f'Cannot bind port {port}; it may be in use or require root privileges. Check port usage, permissions, and network settings') from None


def check_reality_target(target, server_name, port=443, timeout=5):
    """Verify TCP, TLS 1.3 and trusted hostname validation, not REALITY itself."""
    import ssl
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValidationError('REALITY target port must be an integer between 1 and 65535 (typically 443)')
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.maximum_version = ssl.TLSVersion.TLSv1_3
    try:
        with socket.create_connection((target, port), timeout=timeout) as connection:
            with context.wrap_socket(connection, server_hostname=server_name) as tls:
                if tls.version() != 'TLSv1.3':
                    raise ValidationError('Target host does not use TLS 1.3; choose another target supporting TLS 1.3')
    except ssl.SSLCertVerificationError:
        raise ValidationError('Target certificate verification failed: check that SNI matches the target certificate and that it is valid and trusted') from None
    except ssl.SSLError:
        raise ValidationError('Target TLS 1.3 handshake failed: verify TLS 1.3 support and SNI') from None
    except OSError:
        raise ValidationError('Failed to connect to target host: check DNS resolution, VPS connectivity, port, or timeout') from None
    return 'Target connectivity, TLS 1.3, and certificate checks passed; still verify with a REALITY client.'
