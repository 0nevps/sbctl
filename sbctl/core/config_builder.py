"""sing-box 1.14 server configuration generated exclusively from business state."""
from sbctl.security import ValidationError


def build(state, acme_directory='/var/lib/sbctl/acme'):
    config = {'log': {'level': 'warn', 'timestamp': True}, 'inbounds': [],
              'outbounds': [{'type': 'direct', 'tag': 'direct'}],
              'route': {'rules': [], 'final': 'direct'}}
    ipv4_only = state.get('direct_ipv4_only', False) and bool(state['inbounds'])
    if ipv4_only:
        config['dns'] = {'servers': [{'type': 'local', 'tag': 'local-dns'}]}
        config['outbounds'].append({'type': 'direct', 'tag': 'direct-ipv4',
            'domain_resolver': {'server': 'local-dns', 'strategy': 'ipv4_only'}})
    for key, profile in state['egress'].items():
        from sbctl.egress.registry import driver
        config['outbounds'].append(driver(profile['protocol']).build_outbound(profile))
    domains = sorted({i['settings']['server_name'] for i in state['inbounds'].values()
                      if i['protocol'] not in ('reality', 'snell') and i.get('settings')})
    if domains:
        config['certificate_providers'] = [{'type': 'acme', 'tag': 'managed-acme', 'domain': domains,
            'data_directory': acme_directory, 'provider': 'letsencrypt', 'disable_tls_alpn_challenge': True}]
    ports = set()
    for key, inbound in state['inbounds'].items():
        settings = inbound.get('settings')
        if not settings:
            raise ValidationError(f'Node {inbound["name"]} is missing address and port settings. Complete setup in "Nodes > Edit node"')
        protocol = inbound['protocol']
        port = settings.get('port')
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValidationError('Node port must be an integer between 1 and 65535')
        transport = 'udp' if protocol == 'hysteria2' else 'tcp'
        if domains and transport == 'tcp' and port == 80:
            raise ValidationError('TCP port 80 is reserved for ACME verification when ACME nodes exist. Choose another port in "Nodes > Edit node"')
        if (transport, port) in ports:
            raise ValidationError('Multiple nodes share the same TCP or UDP port. Assign distinct ports in "Nodes > Edit node"')
        ports.add((transport, port))
        node = {'type': protocol if protocol in ('hysteria2', 'anytls', 'snell') else 'vless',
                'tag': key, 'listen': settings.get('listen', '::'), 'listen_port': port}
        users = []
        for uid, user in state['users'].items():
            if not user['enabled'] or key not in user['grants']:
                continue
            secret = user['grants'][key]
            route_match = {'inbound': [key]}
            if protocol == 'snell':
                node.update(version=5, psk=secret)
            else:
                entry = {'name': uid}
                if protocol in ('hysteria2', 'anytls'):
                    entry['password'] = secret
                else:
                    entry['uuid'] = secret
                    if protocol == 'reality':
                        entry['flow'] = 'xtls-rprx-vision'
                users.append(entry)
                route_match['auth_user'] = [uid]
            binding = state['bindings'].get(f'{uid}:{key}')
            target = binding['active'] if binding else None
            if target is not None:
                if target not in state['egress']:
                    raise ValidationError('The assigned egress no longer exists. Select a valid egress or Direct in "Egress > Switch user egress"')
                if not state['egress'][target]['settings']['udp']:
                    config['route']['rules'].append({**route_match,
                                                    'network': 'udp', 'action': 'reject'})
                config['route']['rules'].append({**route_match,
                                                'action': 'route', 'outbound': target})
        if protocol == 'snell' and 'psk' not in node:
            continue
        if ipv4_only:
            # Proxy bindings above terminate routing before these direct-only rules.
            config['route']['rules'].extend([
                {'inbound': [key], 'ip_version': 6, 'action': 'reject'},
                {'inbound': [key], 'action': 'route', 'outbound': 'direct-ipv4'},
            ])
        if protocol != 'snell':
            tls = {'enabled': True, 'server_name': settings['server_name']}
            node.update(users=users, tls=tls)
            if protocol == 'reality':
                tls['reality'] = {'enabled': True, 'handshake': {'server': settings['handshake'],
                                   'server_port': settings.get('handshake_port', 443)},
                                  'private_key': settings['private_key'], 'short_id': [settings['short_id']]}
            else:
                tls['certificate_provider'] = 'managed-acme'
                if protocol == 'cloudflare_ws':
                    node['transport'] = {'type': 'ws', 'path': settings['path']}
        config['inbounds'].append(node)
    from sbctl.core.forwarding import build_forwards
    for node in build_forwards(state):
        config['inbounds'].append(node)
        config['route']['rules'].append({'inbound': [node['tag']], 'action': 'route', 'outbound': 'direct'})
    if not config['inbounds'] and not state['inbounds'] and not state.get('deployed'):
        raise ValidationError('No nodes or port forwards are configured yet. Add a node or port forward first')
    return config
