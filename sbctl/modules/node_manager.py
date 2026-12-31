import ipaddress
import re
import secrets
from sbctl.security import ValidationError, text, identifier
from sbctl.system.network import check_reality_target

PROTOCOL_LABELS = {'reality': 'VLESS + REALITY + Vision', 'hysteria2': 'Hysteria2',
                   'cloudflare_ws': 'VLESS + WebSocket + TLS', 'anytls': 'AnyTLS', 'snell': 'Snell v5'}


def is_ip(value):
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def host(value):
    value = text(value, 'IP address or domain')
    if is_ip(value):
        return value
    if len(value) > 253 or not all(re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', p) for p in value.rstrip('.').split('.')):
        raise ValidationError('Invalid IP address or domain; enter only the host without http://, port, or path')
    return value


def domain(value, label='Domain'):
    value = text(value, label)
    if is_ip(value):
        raise ValidationError(f'{label} must be a domain name, not an IP address')
    labels = value.split('.')
    if len(value) > 253 or len(labels) < 2 or labels[-1].isdigit() or not all(
            re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', p) for p in labels):
        raise ValidationError(f'Invalid {label}; enter a full domain (e.g. node.example.com) without http://, port, or path')
    return value.lower()


def websocket_path(value, existing=None):
    path = value or existing or '/' + secrets.token_urlsafe(16)
    path = text(path, 'WebSocket path')
    if not path.startswith('/') or any(c in path for c in ('?', '#', ' ')):
        raise ValidationError('WebSocket path must start with / (e.g. /proxy) and cannot contain spaces, ?, or #')
    return path


def ask_inbound_ports(ask, protocol, previous=None):
    previous = previous or {}
    if (previous.get('port') and previous.get('public_port') != previous['port']
            and previous.get('public_port') and 'connection_mode' not in previous):
        print(f'Existing port mapping: clients connect on {previous["public_port"]}, VPS listens on {previous["port"]}.')
        choice = ask('Port settings: 1 Keep existing, 2 Reconfigure (default 1)') or '1'
        if choice == '1':
            return {'port': previous['port'], 'public_port': previous['public_port']}
        if choice != '2':
            raise ValidationError('Please choose 1 or 2')

    label = PROTOCOL_LABELS[protocol]
    transport, default = ('UDP', 443) if protocol == 'hysteria2' else ('TCP', 8443 if protocol == 'cloudflare_ws' else 443)
    mode = 'direct'
    if protocol == 'cloudflare_ws':
        current_mode = previous.get('connection_mode')
        if current_mode is None and previous.get('port') == previous.get('public_port') and previous.get('port'):
            current_mode = 'direct'
        default_choice = '2' if current_mode == 'direct' else '1'
        choice = ask(f'WebSocket connection mode (default {default_choice})\n1 Cloudflare proxy\n2 Direct VPS') or default_choice
        if choice not in ('1', '2'):
            raise ValidationError('Please choose 1 or 2')
        mode = 'cloudflare' if choice == '1' else 'direct'
    default = previous.get('port', default)
    try:
        port = int(ask(f'{label} VPS listen port ({transport}, default {default})') or default)
    except ValueError:
        raise ValidationError('Port must be an integer between 1 and 65535') from None
    if not 1 <= port <= 65535:
        raise ValidationError('Port must be an integer between 1 and 65535; please re-enter')
    public_port = 443 if mode == 'cloudflare' else port
    if mode == 'cloudflare':
        print(f'Client port: 443; VPS port: {port}.\nConfigure your Cloudflare Origin Rule to rewrite port to {port}.')
    result = {'port': port, 'public_port': public_port}
    if protocol == 'cloudflare_ws':
        result['connection_mode'] = mode
    return result


def configure(manager, engine, inbound_id, values, *, name=None, protocol=None):
    values = dict(values)
    previous_node = manager.store.read()['inbounds'].get(inbound_id) if inbound_id else None
    if inbound_id and previous_node is None:
        raise ValidationError('Node was deleted; please select again')
    inbound = previous_node or {'id': identifier(), 'name': text(name, 'Node name'), 'protocol': protocol}
    protocol = protocol or inbound['protocol']
    if protocol not in PROTOCOL_LABELS:
        raise ValidationError('Unsupported node protocol')
    if protocol != inbound['protocol']:
        raise ValidationError('Node protocol cannot be changed')
    if inbound['protocol'] == 'reality':
        values['server_name'] = values.get('server_name') or values['handshake']
    values['public_host'] = host(values['public_host'])
    if protocol != 'snell':
        label = 'REALITY target domain' if protocol == 'reality' else 'Certificate domain'
        values['server_name'] = domain(values.get('server_name'), label)
    for field in ('port', 'public_port'):
        if type(values.get(field)) is not int or not 1 <= values[field] <= 65535:
            raise ValidationError('Port must be an integer between 1 and 65535; please re-enter')
    if inbound['protocol'] == 'reality':
        values['handshake'] = host(values['handshake'])
        check_reality_target(values['handshake'], values['server_name'], values.get('handshake_port', 443))
        previous = inbound.get('settings', {})
        if previous.get('private_key'):
            values['private_key'], values['public_key'] = previous['private_key'], previous['public_key']
            values['short_id'] = previous['short_id']
        else:
            values['private_key'], values['public_key'] = engine.keypair()
            values['short_id'] = secrets.token_hex(8)
    elif inbound['protocol'] == 'cloudflare_ws':
        values['path'] = websocket_path(values.get('path'), inbound.get('settings', {}).get('path'))
    def change(state):
        if previous_node is not None:
            if state['inbounds'].get(inbound_id) != previous_node:
                raise ValidationError('Node was modified by another operation; please select again')
        elif any(node['name'] == inbound['name'] for node in state['inbounds'].values()):
            raise ValidationError('Node name already exists')
        state['inbounds'][inbound['id']] = {**inbound, 'settings': values}
        return inbound['id']
    return manager.store.update(change)
