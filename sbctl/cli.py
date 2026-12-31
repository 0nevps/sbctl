"""Interactive menus for local settings and installed service management."""
import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
import unicodedata
from sbctl.modules.node_manager import (
    PROTOCOL_LABELS, ask_inbound_ports, configure, domain, host, is_ip, websocket_path)
from sbctl.modules.export_manager import export_user
from sbctl.modules.certificate_manager import inspect
from sbctl.core.port_hopping import hop_range
from sbctl.core.transaction_manager import atomic_write, encode
from sbctl.core.forwarding import check_forward_conflict, validate_forward_listener
from sbctl.security import PortInUse, ValidationError
from sbctl.system.network import check_available
from sbctl.egress.registry import driver
from sbctl.egress.links import parse_link
from sbctl.system import bbr, network, reality_neighbors


STYLES = {
    'banner': '\033[32m',
    'title': '\033[1;36m',
    'section': '\033[1;36m',
    'accent': '\033[36m',
    'muted': '\033[90m',
    'info': '\033[36m',
    'success': '\033[32m',
    'warning': '\033[33m',
    'error': '\033[31m',
}
BANNER = (
    r"  _           ______   ______      ______   _________   _____",
    r" \ \        .' ____ \ |_   _ \   .' ___  | |  _   _  | |_   _|",
    r"  \ \       | (___ \_|  | |_) | / .'   \_| |_/ | | \_|   | |",
    r"   > >       _.____`.   |  __'. | |            | |       | |   _",
    r"  / /______ | \____) | _| |__) |\ `.___.'\    _| |_     _| |__/ |",
    r" /_/|______| \______.'|_______/  `._____.'   |_____|   |________|",
)
BANNER_TAGLINE = 'Welcome to SBCTL · Sing-Box Control Panel.'
BANNER_WIDTH = max(len(line) for line in BANNER)
TONE_ICONS = {
    'success': '✓',
    'warning': '!',
    'error': '✗',
    'info': '·',
}
MENUS = (
    ('Nodes', ('List nodes', 'Add node', 'Edit node', 'Delete node')),
    ('Users', ('List users', 'Add user', 'Add user with all nodes', 'Enable or disable user', 'Grant node access',
               'Revoke node access', 'Reset credential', 'Delete user')),
    ('Egress', ('List egress', 'Add egress', 'Edit egress', 'Test connection', 'Switch user egress',
                'Remove saved egress', 'Delete egress')),
    ('Port Forwarding', ('List forwards', 'Add forward', 'Edit forward', 'Delete forward')),
    ('Service', ('Check status', 'Validate config and start service', 'View logs', 'Check certificates', 'View raw state JSON')),
    ('Backup & Restore', ('Create backup', 'List backups', 'Restore from backup', 'Set retention count')),
    ('Network', ('IPv4-only outbound for nodes', 'Enable BBR')),
    ('Update & Uninstall', ('Update sbctl', 'Upgrade sing-box', 'Uninstall all')),
)
DANGEROUS = {'Delete node', 'Delete user', 'Delete egress', 'Delete forward', 'Uninstall all'}
CAUTION = {'Revoke node access', 'Reset credential', 'Restore from backup', 'Set retention count',
           'Upgrade sing-box', 'Update sbctl', 'Enable BBR'}


class Cancelled(Exception):
    """Return to the current menu without applying changes."""


def styled(text, tone):
    """Use terminal colors only when output supports them and the user allows it."""
    if not sys.stdout.isatty() or 'NO_COLOR' in os.environ or os.environ.get('TERM') == 'dumb':
        return text
    return STYLES[tone] + text + '\033[0m'


def message(*parts, tone='success'):
    text = ' '.join(str(part) for part in parts)
    icon = TONE_ICONS.get(tone)
    prefix = f'{icon} ' if icon else ''
    print(styled(prefix + text, tone))


def ask(label, tone='accent'):
    return input(styled(label, tone) + '\n' + styled('❯ ', 'accent')).strip()


def menu_width():
    """Leave one terminal column free to avoid automatic wrapping of rules."""
    return max(1, min(BANNER_WIDTH, shutil.get_terminal_size(fallback=(80, 24)).columns - 1))


def display_width(text):
    return sum(0 if unicodedata.combining(char) else
               2 if unicodedata.east_asian_width(char) in 'WF' else 1 for char in text)


def menu_text(text, prefix='  ', tone=None, prefix_tone=None, continuation=None):
    """Wrap plain text before coloring so ANSI codes never affect alignment."""
    width = menu_width()
    indent = ' ' * display_width(prefix) if continuation is None else continuation
    line = ''
    cells = display_width(prefix)
    for char in text:
        size = display_width(char)
        if cells + size > width and line:
            if char == ' ':
                print((styled(prefix, prefix_tone) if prefix_tone else prefix)
                      + (styled(line, tone) if tone else line))
                prefix = indent
                line = ''
                cells = display_width(prefix)
                continue
            if ' ' in line:
                head, tail = line.rsplit(' ', 1)
                if head and display_width(indent) + display_width(tail) + size <= width:
                    print((styled(prefix, prefix_tone) if prefix_tone else prefix)
                          + (styled(head, tone) if tone else head))
                    prefix = indent
                    line = tail + char
                    cells = display_width(prefix) + display_width(line)
                    continue
            print((styled(prefix, prefix_tone) if prefix_tone else prefix)
                  + (styled(line, tone) if tone else line))
            prefix = indent
            line = ''
            cells = display_width(prefix)
        line += char
        cells += size
    print((styled(prefix, prefix_tone) if prefix_tone else prefix)
          + (styled(line, tone) if tone else line))


def menu_rule():
    print(styled('─' * menu_width(), 'muted'))


def menu_heading(title):
    print()
    width = menu_width()
    if title == 'Main Menu' and width >= BANNER_WIDTH:
        for line in BANNER:
            print(styled(line, 'banner'))
        print()
        print(styled('  ' + BANNER_TAGLINE, 'banner'))
        print()
        menu_rule()
        print()
        return
    heading = 'SBCTL · Main Menu' if title == 'Main Menu' else title
    heading_width = display_width(heading)
    if width >= 6 and heading_width <= width - 4:
        inner = width - 2
        space = inner - heading_width
        left = space // 2
        right = space - left
        print(styled('╭' + '─' * inner + '╮', 'muted'))
        print(styled('│', 'muted') + ' ' * left + styled(heading, 'title')
              + ' ' * right + styled('│', 'muted'))
        print(styled('╰' + '─' * inner + '╯', 'muted'))
    else:
        menu_rule()
        padding = max(0, (width - heading_width) // 2)
        menu_text(heading, prefix=' ' * padding, tone='title', continuation='  ')
        menu_rule()
    print()


def menu_field(label, value, tone=None):
    width = menu_width()
    if width >= 32:
        pad = max(1, 18 - display_width(label))
        prefix = f'  {label}' + ' ' * pad
        continuation = ' ' * display_width(prefix)
    else:
        prefix = f'  {label}: '
        continuation = '    '
    menu_text(str(value), prefix=prefix, tone=tone,
              prefix_tone='muted', continuation=continuation)


# Keep grouping on the main menu; submenus remain short numbered lists.
MENU_GROUPS = {
    'Main Menu': {1: 'Configuration', 5: 'Operations', 7: 'System'},
}


def distribution_name():
    """Read the distribution label without requiring Python 3.10's platform API."""
    read_release = getattr(platform, 'freedesktop_os_release', None)
    if read_release is not None:
        return read_release().get('PRETTY_NAME', 'Unknown')
    for path in ('/etc/os-release', '/usr/lib/os-release'):
        try:
            with open(path, encoding='utf-8') as stream:
                for line in stream:
                    key, separator, value = line.partition('=')
                    if separator and key.strip() == 'PRETTY_NAME':
                        return ' '.join(shlex.split(value, comments=True)) or 'Unknown'
            return 'Unknown'
        except FileNotFoundError:
            if path == '/usr/lib/os-release':
                raise


def main_status(deployment, engine=None):
    """Refresh live status without loading or mutating business state."""
    for label, read in (('Hostname', platform.node), ('Kernel', platform.release),
                        ('OS', distribution_name)):
        try:
            value = read()
        except (OSError, ValueError):
            value = 'Unknown (read failed)'
        menu_field(label, value or 'Unknown')
    print()
    try:
        active = deployment.service.active()
        service = '● Running' if active else '○ Stopped'
        service_tone = 'success' if active else 'error'
    except (OSError, ValueError, subprocess.SubprocessError):
        service, service_tone = '○ Unknown (read failed)', 'warning'
    try:
        active = bbr.enabled()
        congestion = '● Enabled' if active else '○ Disabled'
        bbr_tone = 'success' if active else 'warning'
    except (OSError, ValueError):
        congestion, bbr_tone = '○ Unknown (read failed)', 'warning'
    target_engine = engine if engine is not None else getattr(deployment, 'engine', None)
    engine_tone = None
    if target_engine is None:
        engine_version = 'Unknown'
    else:
        try:
            raw_version = target_engine.installed_version()
            engine_version = raw_version.strip() if isinstance(raw_version, str) and raw_version.strip() else 'Unknown'
        except (OSError, ValueError, subprocess.SubprocessError):
            engine_version, engine_tone = 'Unknown (read failed)', 'warning'
    menu_field('BBR', congestion, tone=bbr_tone)
    menu_field('sing-box service', service, tone=service_tone)
    menu_field('sing-box version', engine_version, tone=engine_tone)
    print()
    menu_rule()
    print()


def choose(title, options, back='Cancel', status=None):
    """Select a value by its visible number; zero never selects an object."""
    options = list(options)
    if not options:
        message('No options available', tone='warning')
        raise Cancelled
    while True:
        menu_heading(title)
        if status is not None:
            status()
        groups = MENU_GROUPS.get(title, {}) if back != 'Cancel' else {}
        if not groups:
            menu_text('Select an action:', tone='muted')
        for number, (_, label) in enumerate(options, 1):
            if number in groups:
                if number > 1:
                    print()
                if menu_width() >= display_width(groups[number]) + 10:
                    print(styled('  ── ', 'muted') + styled(groups[number], 'section') + styled(' ──', 'muted'))
                else:
                    menu_text(groups[number], prefix='  ── ', tone='section', prefix_tone='muted')
            tone = 'error' if label in DANGEROUS else 'warning' if label in CAUTION else None
            prefix_tone = tone or 'accent'
            menu_text(label, prefix=f'  {number:>2}) ', tone=tone, prefix_tone=prefix_tone)
        print()
        menu_text(back, prefix='   0) ', tone=None, prefix_tone='warning')
        print()
        prompt = styled('  ❯ ', 'accent') + f'Select option [0-{len(options)}]: '
        answer = input(prompt).strip()
        if answer == '0':
            raise Cancelled
        if answer.isascii() and answer.isdecimal() and 1 <= int(answer) <= len(options):
            return options[int(answer) - 1][0]
        message('Invalid selection; please try again', tone='warning')


def select_record(records, title, kind):
    """Keep identifiers internal while disambiguating objects with useful details."""
    labels = []
    for key, record in records.items():
        detail = ''
        if kind == 'users':
            detail = 'Enabled' if record['enabled'] else 'Disabled'
        elif kind == 'inbounds':
            settings = record.get('settings', {})
            detail = PROTOCOL_LABELS[record['protocol']]
            detail += f' · {settings["public_host"]}:{settings.get("public_port", settings["port"])}' if settings else ' · Unconfigured'
        elif kind == 'egress':
            settings = record['settings']
            detail = f'{settings["server"]}:{settings["port"]}'
        labels.append((key, f'{record["name"]} · {detail}'))
    return choose(title, labels)


def user_node(manager, granted=True):
    state = manager.store.read()
    uid = select_record(state['users'], 'Select user', 'users')
    grants = state['users'][uid]['grants']
    nodes = {key: node for key, node in state['inbounds'].items() if (key in grants) == granted}
    iid = select_record(nodes, 'Select node', 'inbounds')
    return uid, iid, nodes[iid]['protocol']


def confirm(warning):
    return ask(warning + '\nConfirm? [y/N]', tone='warning').lower() == 'y'


def record_item(branch, label, value, tone=None):
    pad = max(1, 14 - display_width(label))
    prefix = styled(f'  {branch} {label}' + ' ' * pad, 'muted')
    print(prefix + (styled(str(value), tone) if tone else str(value)))


def show_records(manager, kind):
    state = manager.store.read()
    records = state[kind]
    if not records:
        message('No records found', tone='warning')
        return
    menu_heading({'inbounds': 'Node List', 'users': 'User List', 'egress': 'Egress List'}[kind])
    for number, record in enumerate(records.values(), 1):
        if number > 1:
            print()
            print(styled('  ' + '─' * max(1, min(36, menu_width() - 2)), 'muted'))
            print()
        if kind == 'inbounds':
            settings = record.get('settings', {})
            protocol = record['protocol']
            print(styled(f'  {number}. {record["name"]}', 'section')
                  + styled(f' · {PROTOCOL_LABELS[protocol]}', 'muted'))
            rows = [('Address', f'{settings["public_host"]}:{settings.get("public_port", settings["port"])}' if settings else 'Unconfigured')]
            if settings:
                listener = str(settings['port'])
                if protocol != 'snell':
                    listener += f' · SNI: {settings.get("server_name", "—")}'
                rows.append(('Listen port', listener))
                if 'hop_range' in settings:
                    rows.append(('Hop range', settings['hop_range']))
                for field, label in (('handshake', 'Handshake'), ('path', 'WS path'),
                                     ('connection_mode', 'Mode')):
                    if field in settings:
                        rows.append((label, settings[field]))
            users = [user for user in state['users'].values()
                     if user['enabled'] and record['id'] in user['grants']]
            label = 'Client config' if protocol == 'snell' else 'Share link'
            for field_label, value in rows:
                record_item('├─', field_label, value)
            if not settings:
                record_item('└─', label, 'Node configuration incomplete', tone='warning')
            elif not users:
                record_item('└─', label, 'No enabled authorized users', tone='muted')
            else:
                record_item('└─', label, 'Contains credentials; do not share publicly', tone='warning')
                for user in users:
                    print(styled(f'     User: {user["name"]}', 'accent'))
                    exported = export_user(state, user['id'], record['id'])
                    if protocol == 'snell':
                        node = exported['config']['outbounds'][1]
                        host, port, psk = node['server'], node['server_port'], node['psk']
                        surge_name = record['name']
                        if any(c in surge_name for c in '=,;#[]'):
                            surge_name = f'Snell-{record["id"]}'
                        print(f'{surge_name} = snell, {host}, {port}, psk={psk}, version=4, reuse=true, udp-relay=true')
                    else:
                        print(exported['links'][0])
                        if protocol == 'hysteria2' and 'hop_range' in settings:
                            print(styled(f'     Port hopping tip: if your client does not support port ranges in the URI, use primary port {settings["port"]} '
                                         f'+ hop range {settings["hop_range"]} (or set mport={settings["hop_range"]})', 'muted'))
        elif kind == 'users':
            badge = styled('● Enabled', 'success') if record['enabled'] else styled('○ Disabled', 'warning')
            print(styled(f'  {number}. {record["name"]}', 'section') + '  ' + badge)
            if not record['grants']:
                record_item('└─', 'Node', 'None', tone='muted')
            else:
                grants = list(record['grants'])
                for index, iid in enumerate(grants):
                    binding = state['bindings'].get(f'{record["id"]}:{iid}', {})
                    active = binding.get('active')
                    egress = state['egress'][active]['name'] if active else 'Direct'
                    branch = '└─' if index == len(grants) - 1 else '├─'
                    record_item(branch, 'Node', f'{state["inbounds"][iid]["name"]} · Egress: {egress}')
        else:
            settings = record['settings']
            print(styled(f'  {number}. {record["name"]}', 'section')
                  + styled(f' · {record["protocol"].upper()}', 'muted'))
            record_item('├─', 'Server', f'{settings["server"]}:{settings["port"]}')
            record_item('└─', 'UDP', 'Declared supported (unverified)' if settings['udp'] else 'Blocked',
                        tone='warning' if settings['udp'] else 'muted')


def node_field(label, default=''):
    value = ask(label + (f' [{default}]' if default else ''))
    if value == '0':
        raise Cancelled
    return value or default


def validated_field(label, validate, default=''):
    while True:
        value = node_field(label, default)
        try:
            return validate(value)
        except ValidationError as error:
            message(f'{error}; please re-enter (0 to cancel)', tone='warning')


def parse_int(value, label):
    try:
        return int(value)
    except ValueError:
        raise ValidationError(f'{label} must be an integer; please re-enter') from None


def reality_target(public_host, previous):
    current = previous.get('server_name') or previous.get('handshake', '')
    if current and is_ip(current):
        current = ''
    print('1) Enter target domain manually (or type a domain directly)\n2) Recommend nearby targets from node entry IP')
    value = node_field('REALITY target domain', current)
    if value == '2':
        ips = reality_neighbors.addresses(public_host) if public_host else []
        if ips:
            entry = ips[0] if len(ips) == 1 else choose('Select node entry IPv4', [(ip, str(ip)) for ip in ips])
            message(f'Discovering neighbors for {entry} and testing TLS handshakes; please wait.', tone='info')
            rows, notes = reality_neighbors.recommend(entry, ips, previous.get('handshake_port', 443))
            for note in notes:
                message(note, tone='warning')
            if rows:
                selected = choose('Select REALITY handshake target', rows + [(None, 'Enter manually instead')])
                if selected is not None:
                    return selected
        else:
            message('No public IPv4 available for entry host; enter the target domain manually.', tone='warning')
    elif value not in ('1', ''):
        return value
    return node_field('Target domain', current)


def edit_node(manager, engine, adding=False):
    nodes = manager.store.read()['inbounds']
    iid = None if adding else select_record(nodes, 'Select node', 'inbounds')
    inbound = nodes.get(iid, {})
    print('Press Enter for default, 0 to cancel')
    if adding:
        protocol = choose('Select protocol', PROTOCOL_LABELS.items())
        default = PROTOCOL_LABELS[protocol]
        names = {node['name'] for node in nodes.values()}
        number = 2
        while default in names:
            default = f'{PROTOCOL_LABELS[protocol]} {number}'
            number += 1
        name = node_field('Node name', default)
    else:
        name = inbound['name']
        print('Node name: ' + name + ' (immutable)')
        protocol = inbound['protocol']
        print('Protocol: ' + PROTOCOL_LABELS[protocol] + ' (immutable)')
    previous = inbound.get('settings', {}) if protocol == inbound.get('protocol') else {}
    values = {**previous, **ask_inbound_ports(node_field, protocol, previous)}
    default_host = previous.get('public_host', '')
    if adding:
        message('Detecting server public IP...', tone='info')
        addresses = network.public_addresses()
        default_host = addresses.get('ipv4') or addresses.get('ipv6', '')
    values['public_host'] = validated_field('Public IP or domain', host, default_host)
    if protocol == 'reality':
        target = reality_target(values['public_host'], previous)
        values['handshake'] = values['server_name'] = target
    elif protocol != 'snell':
        previous_domain = previous.get('server_name', '')
        default_domain = previous_domain if previous_domain and not is_ip(previous_domain) else (
            '' if is_ip(values['public_host']) else values['public_host'])
        values['server_name'] = validated_field('Certificate domain', lambda value: domain(value, 'Certificate domain'), default_domain)
        if protocol == 'hysteria2':
            def validate_hop(value):
                if value == '-':
                    return None
                hop_range({'hop_range': value})
                return value
            ports = validated_field('UDP hop range (e.g. 20000-30000; enter - to disable)',
                                    validate_hop, previous.get('hop_range', '-'))
            if ports is None:
                values.pop('hop_range', None)
            else:
                values['hop_range'] = ports
        if protocol == 'cloudflare_ws':
            values['path'] = validated_field(
                'WebSocket path' if previous.get('path') else 'WebSocket path (leave blank to auto-generate)',
                lambda value: websocket_path(value, previous.get('path')),
                previous.get('path', ''))
    iid = configure(manager, engine, iid, values, name=name, protocol=protocol)
    message('Node added' if adding else 'Node saved')
    if protocol == 'cloudflare_ws':
        settings = manager.store.read()['inbounds'][iid]['settings']
        print('WebSocket path: ' + settings['path'])
        if settings.get('connection_mode') == 'cloudflare':
            print('\nCloudflare settings (configure manually; sbctl does not modify Cloudflare):')
            print('Keep orange-cloud proxy enabled and create an Origin Rule matching:')
            print(f'(http.host eq "{settings["server_name"]}" and not starts_with('
                  'http.request.uri.path, "/.well-known/acme-challenge/"))')
            print(f'Rewrite port: {settings["port"]}')
            print('Do not force HTTPS redirect or rewrite /.well-known/acme-challenge/ to the node port.')
            print('Keep public TCP port 80 open to this VPS in your firewall and cloud security group '
                  'for certificate issuance and automatic renewal.')
            print('sing-box listens on TCP 80 temporarily during ACME validation; do not bind another service to port 80.')


def node_action(action, manager, engine):
    if action == 1:
        show_records(manager, 'inbounds')
    elif action in (2, 3):
        edit_node(manager, engine, adding=action == 2)
    elif action == 4:
        state = manager.store.read()
        iid = select_record(state['inbounds'], 'Delete node', 'inbounds')
        count = sum(iid in user['grants'] for user in state['users'].values())
        if confirm(f'Delete node "{state["inbounds"][iid]["name"]}", revoking access and egress bindings for {count} user(s); existing connections will drop.'):
            manager.delete_inbound(iid)
            message('Node deleted')


def user_action(action, manager):
    if action == 1:
        show_records(manager, 'users')
    elif action in (2, 3):
        name = ask('Username')
        if action == 2:
            manager.add_user(name)
        else:
            manager.add_user_all(name)
        message('User added' if action == 2 else 'User added with access to all nodes')
    elif action in (5, 6, 7):
        uid, iid, protocol = user_node(manager, granted=action != 5)
        if action == 5:
            manager.grant(uid, iid)
            message('Node access granted')
        elif action == 6:
            if confirm('This will revoke access to this node and remove its egress bindings.'):
                manager.revoke(uid, iid)
                message('Node access revoked')
        else:
            label = 'client config' if protocol == 'snell' else 'share link'
            if confirm(f'The old credential will be invalidated. Get the new {label} in "Nodes > List nodes" and update your client.'):
                manager.reset_credential(uid, iid)
                message('Credential reset')
    else:
        uid = select_record(manager.store.read()['users'], 'Select user', 'users')
        if action == 4:
            enabled = choose('User status', ((True, 'Enable'), (False, 'Disable (blocks access, keeps settings)')))
            manager.set_enabled(uid, enabled)
            message('User enabled' if enabled else 'User disabled')
        elif confirm('Deletion cannot be undone; all node grants and egress bindings will be removed.'):
            manager.delete_user(uid)
            message('User deleted')


def edit_egress(manager, profile=None):
    link = ask('Proxy share link (supports http, socks5, ss; input is visible, do not share credentials; 0 to cancel)')
    if link == '0':
        raise Cancelled
    protocol, settings, link_name = parse_link(link)
    default = link_name or (profile['name'] if profile else protocol.upper())
    name = ask(f'Egress name (Enter for {default})') or default
    if protocol != 'http':
        settings['udp'] = ask('Supports UDP? [y/N]').lower() == 'y'
    manager.save_egress(name, protocol, settings, profile['id'] if profile else None)


def egress_action(action, manager):
    if action == 1:
        show_records(manager, 'egress')
    elif action == 2:
        edit_egress(manager)
        message('Egress added')
    elif action in (5, 6):
        uid, iid, _ = user_node(manager)
        state = manager.store.read()
        if action == 5:
            options = [(None, 'Direct (DIRECT)')]
            options.extend((key, record['name'] + f' · {record["settings"]["server"]}:{record["settings"]["port"]}')
                           for key, record in state['egress'].items())
            eid = choose('Select egress', options)
            manager.bind(uid, iid, eid)
            message('Egress switched')
        else:
            saved = state['bindings'].get(f'{uid}:{iid}', {}).get('saved', [])
            profiles = {key: state['egress'][key] for key in saved}
            eid = select_record(profiles, 'Select saved egress', 'egress')
            manager.unbind(uid, iid, eid)
            message('Saved egress removed')
    else:
        state = manager.store.read()
        eid = select_record(state['egress'], 'Select egress', 'egress')
        profile = state['egress'][eid]
        if action == 4:
            result = driver(profile['protocol']).test_connection(profile)
            message(result['note'], tone='warning')
        elif action == 3:
            edit_egress(manager, profile)
            message('Egress saved')
        elif confirm('Deleting an egress cannot be undone.'):
            manager.delete_egress(eid)
            message('Egress deleted')


def forward_action(action, manager):
    records = manager.store.read().get('forwards', {})
    if action == 1:
        if not records:
            message('No port forwards configured', tone='warning')
            return
        menu_heading('Port Forward List')
        for number, record in enumerate(records.values(), 1):
            network = 'TCP + UDP' if record['network'] == 'both' else record['network'].upper()
            menu_text(f'{record["name"]} · {network} · [{record["listen"]}]:{record["listen_port"]}'
                      f' → [{record["target"]}]:{record["target_port"]} · Direct',
                      prefix=f'  {number:>2}) ', tone=None, prefix_tone='accent')
    elif action in (2, 3):
        key, previous = None, {}
        if action == 3:
            key = choose('Edit forward', ((key, f'{r["name"]} · {r["network"]} · [{r["listen"]}]:{r["listen_port"]}')
                                          for key, r in records.items()))
            previous = records[key]
        print('Press Enter to keep current value, 0 to cancel. Listening on a public address exposes the forwarded port; configure your firewall accordingly.' if previous else
              'Press Enter for default, 0 to cancel. Listening on a public address exposes the forwarded port; configure your firewall accordingly.')
        name = node_field('Forward name', previous.get('name', 'Port Forward'))
        listen = node_field('Listen IP', previous.get('listen', '0.0.0.0'))
        choice = node_field('Protocol: 1 TCP + UDP, 2 TCP, 3 UDP',
                            {'both': '1', 'tcp': '2', 'udp': '3'}[previous.get('network', 'both')])
        if choice not in ('1', '2', '3'):
            raise ValueError('Please choose 1, 2, or 3')
        network = {'1': 'both', '2': 'tcp', '3': 'udp'}[choice]

        def check_listener(values):
            state = manager.store.read()
            current = state.get('forwards', {}).pop(key, None)
            check_forward_conflict(state, values)
            # Running listeners cannot be probed with bind(). Reused transports on
            # the same port are checked by the deployment's post-restart health check.
            networks = ('tcp', 'udp') if values['network'] == 'both' else (values['network'],)
            reused = ()
            deployment = manager.store.deployment
            if (current and state.get('deployed') and deployment and deployment.service.active()
                    and current['listen_port'] == values['listen_port']):
                reused = ('tcp', 'udp') if current['network'] == 'both' else (current['network'],)
            listeners = [{'type': 'direct', 'listen': values['listen'], 'listen_port': values['listen_port'],
                          'network': network} for network in networks if network not in reused]
            if listeners:
                check_available({'inbounds': listeners})

        target = None
        while True:
            port = parse_int(node_field('Listen port', str(previous.get('listen_port', ''))), 'Listen port')
            values = validate_forward_listener({'listen': listen, 'listen_port': port, 'network': network})
            try:
                check_listener(values)
            except PortInUse as error:
                message(f'{error}. Re-enter listen port (0 to cancel)', tone='warning')
                continue
            if target is None:
                target = node_field('Target IP or domain', previous.get('target', ''))
                target_port = parse_int(node_field('Target port', str(previous.get('target_port', ''))), 'Target port')
            try:
                check_listener(values)
                entry = {'name': name, **values, 'target': target, 'target_port': target_port}
                if key is None:
                    manager.add_forward(entry)
                else:
                    manager.update_forward(key, entry)
                break
            except PortInUse as error:
                message(f'{error}. Re-enter listen port (0 to cancel)', tone='warning')
        if manager.store.read().get('deployed'):
            message('Forward saved and applied')
        else:
            message('Forward saved; run "Service > Validate config and start service" on first setup')
    elif action == 4:
        key = choose('Delete forward', ((key, f'{r["name"]} · {r["network"]} · [{r["listen"]}]:{r["listen_port"]}')
                                        for key, r in records.items()))
        if confirm(f'Delete forward "{records[key]["name"]}"; traffic on this port will stop.'):
            manager.delete_forward(key)
            message('Forward deleted')


def show_certificates(manager):
    result = inspect(manager.store.read(), manager.store.directory / 'acme')
    for domain in result['domains']:
        print('\nDomain: ' + domain['domain'])
        print('  DNS: ' + (domain.get('dns_error') or ', '.join(domain['addresses'])))
    for certificate in result['certificates']:
        print('\nCertificate: ' + certificate['file'])
        print('  ' + certificate['error'] if 'error' in certificate else '  Expires: ' + str(certificate['expires']))
    if not result['domains'] and not result['certificates']:
        message('No certificate records found', tone='warning')
    message('Scope: DNS and local certificates only', tone='warning')


def service_action(action, manager, deployment):
    if action == 1:
        active = deployment.service.active()
        message('Service is running' if active else 'Service is not running; start the service or inspect logs',
                tone='success' if active else 'warning')
    elif action == 2:
        def activate(state):
            state['deployed'] = True
        manager.store.update(activate)
        message('Configuration applied; service and port checks passed')
    elif action == 3:
        deployment.service.logs()
    elif action == 4:
        show_certificates(manager)
    elif action == 5:
        print(json.dumps(manager.summary(), ensure_ascii=False, indent=2))


def maintenance_action(action, manager, deployment):
    if action == 1:
        from sbctl.system.maintenance import update
        message('Fetching the latest installer from the source repository main branch; data and config are preserved. '
                'The installer will ask for confirmation and active connections may briefly drop.', tone='warning')
        update()
    elif action == 2:
        from sbctl.system.kernel import upgrade
        version = ask('sing-box version (1.14.x without leading v; leave blank for latest stable, 0 to cancel)')
        if version == '0':
            raise Cancelled
        target = version or 'latest 1.14.x stable'
        if confirm(f'Replace sing-box binary with {target}; running service will restart and connections may briefly drop.'):
            upgraded = upgrade(deployment, version or None)
            message(f'sing-box upgraded to {upgraded}' if upgraded else 'sing-box upgraded')
    elif action == 3:
        from sbctl.system.maintenance import uninstall, uninstall_paths
        warning = ('Uninstall will stop and remove sbctl-sing-box.service and permanently delete these paths, '
                   'including all users, nodes, credentials, certificate cache, backups, and the sbctl command:\n'
                   + '\n'.join(str(path) for path in uninstall_paths())
                   + '\nThis cannot be undone. Files exported elsewhere and system packages are not removed.')
        if confirm(warning):
            uninstall()
            message('Removed all installed files, data, config, and the sbctl command')
            return True


def backup_action(action, manager, deployment):
    if action in (2, 3):
        files = sorted(path.name for path in deployment.backups.glob('*.json'))
        if action == 2:
            print('\n'.join(files) if files else 'No backups found')
            return
        name = choose('Select backup', ((name, name) for name in files))
        if confirm('This will replace current users, nodes, egresses, and config, and restart the service; current state will be backed up first.'):
            with manager.store.locked():
                deployment.restore(name)
            message('Backup restored')
    elif action == 1:
        with manager.store.locked():
            name = deployment.backup()
        message('Backup created:', name)
    else:
        keep = parse_int(ask('Retention count (at least 1)'), 'Retention count')
        if keep < 1:
            raise ValidationError('Retention count must be at least 1')
        if confirm(f'Keep the latest {keep} backup(s) and delete older backups.'):
            with manager.store.locked():
                state = manager.store._read()
                state['backup_keep'] = keep
                atomic_write(manager.store.path, encode(state))
                deployment.prune(keep)
            message('Backup retention count updated')


def network_action(action, manager):
    if action == 1:
        state = manager.store.read()
        enabled = state.get('direct_ipv4_only', False)
        menu_text('Current status: ' + ('Enabled' if enabled else 'Disabled'))
        menu_text('When enabled, all nodes using direct VPS egress reach destinations over IPv4 only; '
                  'IPv6-only destinations will not be reachable.')
        menu_text('Does not modify server-wide network settings.')
        menu_text('Does not affect IPv6 client connections to nodes or port forwarding; '
                  'traffic routed through proxy egresses is unaffected.')
        selected = choose('IPv4-only outbound for nodes', ((True, 'Enable'), (False, 'Disable')))
        if selected == enabled:
            message('Setting unchanged')
            return
        status = 'Enable' if selected else 'Disable'
        if confirm(f'{status} "IPv4-only outbound for nodes". If deployed, config will be checked and service restarted (connections may briefly drop).'):
            manager.set_direct_ipv4_only(selected)
            message('IPv4-only outbound for nodes ' + ('enabled' if selected else 'disabled'))
            if not state.get('deployed'):
                message('Setting saved; run "Service > Validate config and start service" on first setup', tone='warning')
    elif action == 2:
        if confirm('This will set host-wide TCP default congestion control to BBR and default qdisc to fq, '
                   'persisting to /etc/sysctl.d/99-sbctl-bbr.conf (affects more than sing-box). '
                   'Does not replace the kernel or restart sing-box.'):
            bbr.enable()
            message('BBR enabled; runtime fq / bbr parameters verified and sysctl config saved')


def run(manager, engine, deployment):
    section = None
    while True:
        try:
            if section is None:
                section = choose('Main Menu', ((number, menu[0]) for number, menu in enumerate(MENUS, 1)),
                                 back='Exit', status=lambda: main_status(deployment, engine))
                continue
            title, labels = MENUS[section - 1]
            try:
                action = choose(title, enumerate(labels, 1), back='Back')
            except Cancelled:
                section = None
                continue
            if section == 1:
                node_action(action, manager, engine)
            elif section == 2:
                user_action(action, manager)
            elif section == 3:
                egress_action(action, manager)
            elif section == 4:
                forward_action(action, manager)
            elif section == 5:
                service_action(action, manager, deployment)
            elif section == 6:
                backup_action(action, manager, deployment)
            elif section == 7:
                network_action(action, manager)
            elif section == 8:
                if maintenance_action(action, manager, deployment):
                    return 0
        except Cancelled:
            if section is None:
                return 0
        except (ValueError, OSError, KeyError, subprocess.SubprocessError) as error:
            message(f'Operation failed: {error}', tone='error')
        except (EOFError, KeyboardInterrupt):
            print('\nExited')
            return 0
