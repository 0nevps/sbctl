"""Reject malformed or inconsistent stored business state before it can be applied."""
from sbctl.modules.manager import PROTOCOLS
from sbctl.security import ValidationError


def validate_state(state):
    if not isinstance(state, dict) or type(state.get('schema_version')) is not int or state['schema_version'] != 1:
        raise ValidationError('Incompatible state schema version; use a matching sbctl version and do not edit state files manually')
    if type(state.get('backup_keep', 20)) is not int or state.get('backup_keep', 20) < 1:
        raise ValidationError('Backup retention count must be an integer of at least 1')
    if type(state.get('direct_ipv4_only', False)) is not bool:
        raise ValidationError('IPv4-only outbound setting must be a boolean (true or false)')
    for name in ('users', 'inbounds', 'egress', 'bindings'):
        if not isinstance(state.get(name), dict):
            raise ValidationError(f'Invalid state format (field "{name}"). Preserve the original file and restore from a valid backup')
    from sbctl.core.forwarding import validate_forwards
    from sbctl.core.port_hopping import hopping_rules
    try:
        hopping_rules(state)
        validate_forwards(state)
        names = set()
        snell_grants = set()
        for key, user in state['users'].items():
            if user['id'] != key or type(user['enabled']) is not bool or not isinstance(user['grants'], dict):
                raise ValueError()
            if not isinstance(user['name'], str) or not user['name'] or user['name'] in names:
                raise ValueError()
            names.add(user['name'])
            for iid, secret in user['grants'].items():
                if iid not in state['inbounds'] or not isinstance(secret, str) or not secret:
                    raise ValueError()
                if state['inbounds'][iid]['protocol'] == 'snell':
                    if iid in snell_grants:
                        raise ValidationError('Snell node already has an authorized user. Add a separate Snell node or revoke the existing user first')
                    snell_grants.add(iid)
        for key, inbound in state['inbounds'].items():
            if inbound['id'] != key or inbound['protocol'] not in PROTOCOLS:
                raise ValueError()
            if 'name' in inbound and (not isinstance(inbound['name'], str) or not inbound['name'].strip()):
                raise ValueError()
            if 'settings' in inbound and not isinstance(inbound['settings'], dict):
                raise ValueError()
        for key, profile in state['egress'].items():
            from sbctl.egress.registry import driver
            if profile['id'] != key:
                raise ValueError()
            driver(profile['protocol']).validate(profile['settings'])
        for key, binding in state['bindings'].items():
            uid, iid = binding['user_id'], binding['inbound_id']
            if key != f'{uid}:{iid}' or iid not in state['users'][uid]['grants']:
                raise ValueError()
            saved = binding['saved']
            if not isinstance(saved, list) or len(saved) != len(set(saved)) or any(e not in state['egress'] for e in saved):
                raise ValueError()
            if binding['active'] is not None and binding['active'] not in saved:
                raise ValueError()
    except ValidationError:
        raise
    except (KeyError, TypeError, ValueError):
        raise ValidationError('Stored user, node, or egress data is incomplete or inconsistent; no files were modified. Restore from a valid backup') from None
