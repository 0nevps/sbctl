"""Validation and configuration for fixed-destination TCP/UDP forwarding."""
import ipaddress
from sbctl.egress.drivers.common import endpoint
from sbctl.core.port_hopping import hop_range
from sbctl.security import PortInUse, ValidationError, text


def validate_forward_listener(values):
    """Validate listener fields before the destination has been entered."""
    try:
        listen = str(ipaddress.ip_address(values.get('listen', '0.0.0.0')))
    except ValueError:
        raise ValidationError('Listen address must be a local IP such as 0.0.0.0, 127.0.0.1, or ::') from None
    port = values.get('listen_port')
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValidationError('Listen port must be an integer between 1 and 65535')
    network = values.get('network', 'both')
    if network not in ('tcp', 'udp', 'both'):
        raise ValidationError('Forward protocol must be tcp, udp, or both')
    return {'listen': listen, 'listen_port': port, 'network': network}


def validate_forward(values):
    name = text(values.get('name'), 'Forward name')
    listener = validate_forward_listener(values)
    target = endpoint({'server': values.get('target'), 'port': values.get('target_port')})
    if target['server'] == listener['listen'] and target['port'] == listener['listen_port']:
        raise ValidationError('Forward target cannot match the listen address and port')
    return {'name': name, **listener, 'target': target['server'], 'target_port': target['port']}


def check_forward_conflict(state, values):
    """Check a proposed listener against all reserved transports and ports."""
    values = validate_forward_listener(values)
    occupied = set()
    for node in state['inbounds'].values():
        settings = node.get('settings', {})
        if settings:
            if 'hop_range' in settings and values['network'] != 'tcp':
                start, end = hop_range(settings)
                if start <= values['listen_port'] <= end:
                    raise PortInUse('Port forward conflicts with a Hysteria2 UDP hop range')
            occupied.add(('udp' if node['protocol'] == 'hysteria2' else 'tcp', settings['port']))
            if node['protocol'] not in ('reality', 'snell'):
                occupied.add(('tcp', 80))
    for entry in state.get('forwards', {}).values():
        networks = ('tcp', 'udp') if entry['network'] == 'both' else (entry['network'],)
        occupied.update((network, entry['listen_port']) for network in networks)
    networks = ('tcp', 'udp') if values['network'] == 'both' else (values['network'],)
    for network in networks:
        if (network, values['listen_port']) in occupied:
            raise PortInUse(f'Port forward conflicts with a node, another forward, or ACME port: {network.upper()} [{values["listen"]}]:{values["listen_port"]}')


def validate_forwards(state):
    forwards = state.get('forwards', {})
    if not isinstance(forwards, dict):
        raise ValidationError('Port forwarding data format is invalid')
    # Conservatively reserve each transport/port across addresses, including dual-stack binds.
    checked = {'inbounds': state['inbounds'], 'forwards': {}}
    for key, entry in forwards.items():
        if not isinstance(entry, dict) or entry.get('id') != key or not isinstance(key, str) or not key:
            raise ValidationError('Port forwarding record is incomplete')
        values = validate_forward(entry)
        check_forward_conflict(checked, values)
        checked['forwards'][key] = values


def build_forwards(state):
    validate_forwards(state)
    result = []
    for key, entry in state.get('forwards', {}).items():
        entry = validate_forward(entry)
        node = {'type': 'direct', 'tag': 'forward-' + key, 'listen': entry['listen'],
                'listen_port': entry['listen_port'], 'override_address': entry['target'],
                'override_port': entry['target_port']}
        if entry['network'] != 'both':
            node['network'] = entry['network']
        result.append(node)
    return result
