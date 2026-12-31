"""Per-user client configuration and sharing links; never export another user's secrets."""
from urllib.parse import urlencode, quote
from sbctl.security import ValidationError


def export_user(state, user_id, inbound_id=None):
    user = state['users'].get(user_id)
    if not user or not user['enabled']:
        raise ValidationError('User not found or disabled. Enable the user in "Users > Enable or disable user" before exporting connection details')
    outbounds, links = [], []
    for iid, secret in user['grants'].items():
        if inbound_id is not None and iid != inbound_id:
            continue
        inbound = state['inbounds'][iid]
        settings = inbound.get('settings')
        if not settings:
            raise ValidationError('Node setup is incomplete; finish configuration in "Nodes > Edit node"')
        protocol = inbound['protocol']
        host = settings['public_host']
        port = settings.get('public_port', settings['port'])
        if protocol == 'snell':
            outbounds.append({'type': 'snell', 'tag': iid, 'server': host,
                              'server_port': port, 'version': 4, 'psk': secret})
            continue
        tls = {'enabled': True, 'server_name': settings['server_name']}
        node = {'type': protocol if protocol in ('hysteria2', 'anytls') else 'vless',
                'tag': iid, 'server': host, 'server_port': port, 'tls': tls}
        params = {'sni': settings['server_name']}
        if protocol in ('hysteria2', 'anytls'):
            node['password'] = secret
            scheme = protocol
        else:
            node['uuid'] = secret
            scheme = 'vless'
            params.update({'encryption': 'none', 'security': 'tls', 'type': 'ws' if protocol == 'cloudflare_ws' else 'tcp'})
            if protocol == 'reality':
                node['flow'] = 'xtls-rprx-vision'
                tls.update({'utls': {'enabled': True, 'fingerprint': 'chrome'},
                            'reality': {'enabled': True, 'public_key': settings['public_key'], 'short_id': settings['short_id']}})
                params.update({'security': 'reality', 'pbk': settings['public_key'],
                               'sid': settings['short_id'], 'fp': 'chrome', 'flow': node['flow']})
            else:
                node['transport'] = {'type': 'ws', 'path': settings['path'], 'headers': {'Host': settings['server_name']}}
                params.update({'path': settings['path'], 'host': settings['server_name']})
        outbounds.append(node)
        address = f'[{host}]' if ':' in host else host
        path = '/' if protocol == 'anytls' else ''
        if protocol == 'hysteria2' and 'hop_range' in settings:
            port = settings['hop_range']
            del node['server_port']
            node['server_ports'] = [port.replace('-', ':')]
            path = '/'
        links.append(f'{scheme}://{quote(secret, safe="")}@{address}:{port}{path}?{urlencode(params)}#{quote(inbound["name"], safe="")}')
    if not outbounds:
        raise ValidationError('This user has no authorized nodes yet. Grant access in "Users > Grant node access" first')
    return {'links': links, 'config': {'inbounds': [{'type': 'mixed', 'tag': 'local', 'listen': '127.0.0.1', 'listen_port': 2080}],
            'outbounds': [{'type': 'selector', 'tag': 'proxy', 'outbounds': [n['tag'] for n in outbounds]}] + outbounds,
            'route': {'final': 'proxy'}}}
