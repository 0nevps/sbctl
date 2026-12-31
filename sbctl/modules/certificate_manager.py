"""Diagnostics only: issuance and renewal belong to sing-box."""
import socket
import ssl
from pathlib import Path


def inspect(state, acme_directory):
    domains = sorted({i['settings']['server_name'] for i in state['inbounds'].values()
                      if i['protocol'] not in ('reality', 'snell') and i.get('settings')})
    results = []
    for domain in domains:
        entry = {'domain': domain, 'issuer': 'sing-box ACME', 'public_http01': 'Certificate issuance requires public TCP port 80 access to this VPS via the domain; check DNS, firewall, security groups, and forwarding rules'}
        try:
            entry['addresses'] = sorted({a[4][0] for a in socket.getaddrinfo(domain, 80)})
        except OSError:
            entry['dns_error'] = 'Could not resolve domain IP; check spelling and DNS records'
        results.append(entry)
    certificates = []
    for path in Path(acme_directory).rglob('*.crt'):
        try:
            data = ssl._ssl._test_decode_cert(str(path))
            certificates.append({'file': str(path.relative_to(acme_directory)), 'expires': data.get('notAfter'),
                                 'names': data.get('subjectAltName')})
        except (ValueError, ssl.SSLError):
            certificates.append({'file': path.name, 'error': 'Unable to read certificate file; verify file integrity and format'})
    return {'domains': results, 'certificates': certificates,
            'note': 'Checks DNS and local certificates only; does not guarantee issuance or renewal. ACME is managed by sing-box; check "Service > View logs" on failure'}
