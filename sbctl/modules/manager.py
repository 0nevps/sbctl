"""Business state operations, independent of service deployment."""
from sbctl.security import ValidationError, text, identifier, credential
from sbctl.egress.registry import driver

PROTOCOLS = ('reality', 'hysteria2', 'cloudflare_ws', 'anytls', 'snell')


def require(mapping, key, label):
    if key not in mapping:
        raise ValidationError(f'Selected {label} was not found; return to the menu and choose again')
    return mapping[key]


class Manager:
    def __init__(self, store):
        self.store = store

    def set_direct_ipv4_only(self, enabled):
        if type(enabled) is not bool:
            raise ValidationError('IPv4-only outbound setting must be a boolean (true or false)')
        def change(state):
            state['direct_ipv4_only'] = enabled
        self.store.update(change)

    def add_forward(self, values):
        from sbctl.core.forwarding import validate_forward
        entry = {**validate_forward(values), 'id': identifier()}
        def change(state):
            state.setdefault('forwards', {})[entry['id']] = entry
            return entry['id']
        return self.store.update(change)

    def update_forward(self, forward_id, values):
        from sbctl.core.forwarding import validate_forward
        entry = {**validate_forward(values), 'id': forward_id}
        def change(state):
            records = state.get('forwards', {})
            require(records, forward_id, 'port forward')
            records[forward_id] = entry
        self.store.update(change)

    def delete_forward(self, forward_id):
        def change(state):
            records = state.get('forwards', {})
            require(records, forward_id, 'port forward')
            del records[forward_id]
        self.store.update(change)

    def add_inbound(self, name, protocol):
        if protocol not in PROTOCOLS:
            raise ValidationError('Unsupported node protocol; choose reality, hysteria2, cloudflare_ws, anytls, or snell')
        entry = {'id': identifier(), 'name': text(name, 'Node name'), 'protocol': protocol}
        def change(state):
            state['inbounds'][entry['id']] = entry
            return entry['id']
        return self.store.update(change)

    def delete_inbound(self, inbound_id):
        def change(state):
            require(state['inbounds'], inbound_id, 'node')
            del state['inbounds'][inbound_id]
            for user in state['users'].values():
                user['grants'].pop(inbound_id, None)
            state['bindings'] = {key: value for key, value in state['bindings'].items()
                                 if value['inbound_id'] != inbound_id}
        self.store.update(change)

    def add_user(self, name):
        name = text(name, 'Username')
        def change(state):
            if any(u['name'] == name for u in state['users'].values()):
                raise ValidationError('Username already exists; choose a different name')
            key = identifier()
            state['users'][key] = {'id': key, 'name': name, 'enabled': True, 'grants': {}}
            return key
        return self.store.update(change)

    def add_user_all(self, name):
        name = text(name, 'Username')
        def change(state):
            if any(user['name'] == name for user in state['users'].values()):
                raise ValidationError('Username already exists; choose a different name')
            if not state['inbounds']:
                raise ValidationError('No nodes available; add a node first in "Nodes > Add node"')
            uid = identifier()
            state['users'][uid] = {'id': uid, 'name': name, 'enabled': True,
                'grants': {iid: credential(node['protocol']) for iid, node in state['inbounds'].items()}}
            return uid
        return self.store.update(change)

    def grant(self, user_id, inbound_id):
        def change(state):
            user = require(state['users'], user_id, 'user')
            inbound = require(state['inbounds'], inbound_id, 'node')
            if inbound_id in user['grants']:
                raise ValidationError('User already has access to this node')
            user['grants'][inbound_id] = credential(inbound['protocol'])
        self.store.update(change)

    def reset_credential(self, user_id, inbound_id):
        def change(state):
            user = require(state['users'], user_id, 'user')
            require(user['grants'], inbound_id, 'node grant')
            inbound = require(state['inbounds'], inbound_id, 'node')
            user['grants'][inbound_id] = credential(inbound['protocol'])
        self.store.update(change)

    def set_enabled(self, user_id, enabled):
        if type(enabled) is not bool:
            raise ValidationError('User enabled flag must be a boolean (true or false)')
        def change(state):
            require(state['users'], user_id, 'user')['enabled'] = enabled
        self.store.update(change)

    def revoke(self, user_id, inbound_id):
        def change(state):
            grants = require(state['users'], user_id, 'user')['grants']
            require(grants, inbound_id, 'node grant')
            del grants[inbound_id]
            state['bindings'].pop(f'{user_id}:{inbound_id}', None)
        self.store.update(change)

    def delete_user(self, user_id):
        def change(state):
            require(state['users'], user_id, 'user')
            del state['users'][user_id]
            state['bindings'] = {k: v for k, v in state['bindings'].items() if v['user_id'] != user_id}
        self.store.update(change)

    def save_egress(self, name, protocol, values, egress_id=None):
        profile = driver(protocol).validate(values)
        name = text(name, 'Egress name')
        def change(state):
            key = egress_id or identifier()
            if egress_id:
                require(state['egress'], key, 'egress')
            state['egress'][key] = {'id': key, 'name': name, 'protocol': protocol, 'settings': profile}
            return key
        return self.store.update(change)

    def delete_egress(self, egress_id):
        def change(state):
            require(state['egress'], egress_id, 'egress')
            if any(egress_id in b['saved'] for b in state['bindings'].values()):
                raise ValidationError('Egress is still saved by a user; switch egress and remove it from saved bindings first')
            del state['egress'][egress_id]
        self.store.update(change)

    def bind(self, user_id, inbound_id, egress_id=None):
        def change(state):
            user = require(state['users'], user_id, 'user')
            require(user['grants'], inbound_id, 'node grant')
            if egress_id is not None:
                require(state['egress'], egress_id, 'egress')
            key = f'{user_id}:{inbound_id}'
            binding = state['bindings'].setdefault(key, {'user_id': user_id, 'inbound_id': inbound_id, 'saved': [], 'active': None})
            if egress_id is not None and egress_id not in binding['saved']:
                binding['saved'].append(egress_id)
            binding['active'] = egress_id
        self.store.update(change)

    def unbind(self, user_id, inbound_id, egress_id):
        def change(state):
            binding = require(state['bindings'], f'{user_id}:{inbound_id}', 'user node egress binding')
            if egress_id not in binding['saved']:
                raise ValidationError('This egress is not saved for the selected node')
            if binding['active'] == egress_id:
                raise ValidationError('Egress is currently active; switch to another egress or Direct first')
            binding['saved'].remove(egress_id)
        self.store.update(change)

    def summary(self):
        state = self.store.read()
        for user in state['users'].values():
            user['grants'] = list(user['grants'])
        for inbound in state['inbounds'].values():
            if 'private_key' in inbound.get('settings', {}):
                inbound['settings']['private_key'] = '***'
        for profile in state['egress'].values():
            profile['settings']['password'] = '***'
        return state
