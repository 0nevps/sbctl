import re

from sbctl.security import PortInUse, ValidationError


def hop_range(settings):
    value = settings.get('hop_range')
    if not isinstance(value, str) or not re.fullmatch(r'[1-9][0-9]{0,4}-[1-9][0-9]{0,4}', value):
        raise ValidationError('UDP hop range must use start-end format, e.g. 20000-30000')
    start, end = map(int, value.split('-'))
    if not start < end <= 65535:
        raise ValidationError('UDP hop range requires two ascending ports up to 65535')
    return start, end


def hopping_rules(state):
    ranges = {}
    listeners = []
    for key, node in state['inbounds'].items():
        settings = node.get('settings', {})
        if node['protocol'] == 'hysteria2' and 'port' in settings:
            listeners.append((key, settings['port']))
        if 'hop_range' not in settings:
            continue
        if node['protocol'] != 'hysteria2':
            raise ValidationError('Only Hysteria2 nodes support UDP port hopping')
        start, end = hop_range(settings)
        port = settings.get('port')
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValidationError('Hysteria2 listen port must be an integer between 1 and 65535')
        for other_start, other_end, _ in ranges.values():
            if start <= other_end and other_start <= end:
                raise PortInUse('Hysteria2 UDP hop range overlaps with another node')
        ranges[key] = (start, end, port)
    for key, (start, end, _) in ranges.items():
        if any(other != key and start <= port <= end for other, port in listeners):
            raise PortInUse('UDP hop range conflicts with another Hysteria2 listen port')
    return list(ranges.values())
