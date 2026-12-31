"""Verify concise menus, navigation, and optional terminal colors."""
import contextlib
import io
import os
import re
import unittest
from unittest.mock import Mock, mock_open, patch

from sbctl.cli import BANNER, BANNER_TAGLINE, BANNER_WIDTH, Cancelled, MENUS, ask, choose, main_status, run
from sbctl.system.singbox import SingBox


class TerminalOutput(io.StringIO):
    def isatty(self):
        return True


class CliPresentationTests(unittest.TestCase):
    def run_menu(self, answers, output=None, environment=None):
        output = output if output is not None else io.StringIO()
        manager = Mock()
        with patch.dict(os.environ, environment or {'TERM': 'xterm-256color'}, clear=True), \
                patch('builtins.input', side_effect=answers) as reader, \
                contextlib.redirect_stdout(output):
            self.assertEqual(0, run(manager, Mock(), Mock()))
        return output.getvalue(), '\n'.join(call.args[0] for call in reader.call_args_list)

    def test_main_menu_has_eight_categories_and_exit(self):
        output, _ = self.run_menu(['0'])
        options = re.findall(r'^ +(\d+)\) (.+)$', output, re.MULTILINE)
        self.assertEqual([str(number) for number in (1, 2, 3, 4, 5, 6, 7, 8, 0)],
                         [number for number, _ in options])
        self.assertEqual(['Nodes', 'Users', 'Egress', 'Port Forwarding', 'Service',
                          'Backup & Restore', 'Network', 'Update & Uninstall', 'Exit'],
                         [label for _, label in options])
        for text in ('copy', 'ID', 'SOCKS5', 'Delete user'):
            self.assertNotIn(text, output)
        self.assertLessEqual(len(output.splitlines()), 44)
        for line in BANNER:
            self.assertIn(line, output)
        self.assertIn(BANNER_TAGLINE, output)
        self.assertNotRegex(output, r'(?m)^│ +SBCTL · Main Menu +│$')
        self.assertLess(output.index(BANNER_TAGLINE), output.index('Hostname'))
        self.assertLess(output.index('Hostname'), output.index('── Configuration ──'))
        self.assertLess(output.index('sing-box service'), output.index('── Configuration ──'))
        self.assertLess(output.index('sing-box version'), output.index('── Configuration ──'))
        self.assertEqual(['Configuration', 'Operations', 'System'],
                         re.findall(r'^  ── (.+) ──$', output, re.MULTILINE))

    def test_menu_rules_are_short_on_wide_terminals(self):
        with patch('sbctl.cli.shutil.get_terminal_size', return_value=os.terminal_size((120, 24))):
            output, _ = self.run_menu(['2', '0', '0'])
        rules = re.findall(r'^[╭╰─]+[╮╯─]*$', output, re.MULTILINE)
        self.assertTrue(rules)
        self.assertTrue(all(len(rule) == BANNER_WIDTH for rule in rules))
        submenu_title = next(line for line in output.splitlines() if 'Users' in line and '│' in line)
        self.assertTrue(submenu_title.startswith('│') and submenu_title.endswith('│'))

    def test_submenu_returns_to_main(self):
        output, _ = self.run_menu(['2', '0', '0'])
        self.assertEqual(2, output.count(BANNER_TAGLINE))
        self.assertRegex(output, r'(?m)^│ +Users +│$')
        self.assertIn('\n   0) Back\n', output)
        self.assertIn('Delete user', output)
        self.assertNotIn('Delete egress', output)

    def test_submenus_are_flat_and_network_labels_are_concise(self):
        for title, labels in MENUS:
            with self.subTest(title=title), patch('builtins.input', return_value='0'), \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                with self.assertRaises(Cancelled):
                    choose(title, enumerate(labels, 1), back='Back')
                self.assertNotRegex(output.getvalue(), r'(?m)^  ── .+ ──$')
        self.assertEqual(('IPv4-only outbound for nodes', 'Enable BBR'), MENUS[6][1])

    def test_every_menu_number_dispatches_to_its_matching_action(self):
        handlers = ('node_action', 'user_action', 'egress_action', 'forward_action',
                    'service_action', 'backup_action', 'network_action', 'maintenance_action')
        for section, (_, labels) in enumerate(MENUS, 1):
            for action in range(1, len(labels) + 1):
                with self.subTest(section=section, action=action), contextlib.ExitStack() as stack:
                    mocks = [stack.enter_context(patch('sbctl.cli.' + name, return_value=None))
                             for name in handlers]
                    manager, engine, deployment = Mock(), Mock(), Mock()
                    stack.enter_context(patch('builtins.input',
                                              side_effect=[str(section), str(action), '0', '0']))
                    stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                    self.assertEqual(0, run(manager, engine, deployment))
                    for index, handler in enumerate(mocks, 1):
                        if index != section:
                            handler.assert_not_called()
                        elif section == 1:
                            handler.assert_called_once_with(action, manager, engine)
                        elif section in (5, 6, 8):
                            handler.assert_called_once_with(action, manager, deployment)
                        else:
                            handler.assert_called_once_with(action, manager)

    def test_redirected_output_has_no_color_codes(self):
        output, prompts = self.run_menu(['0'])
        self.assertNotIn('\x1b[', output + prompts)

    def test_terminal_uses_semantic_colors(self):
        output, prompts = self.run_menu(['2', '0', '0'], TerminalOutput())
        self.assertIn(f'\x1b[32m{BANNER[0]}\x1b[0m', output)
        self.assertIn(f'\x1b[32m  {BANNER_TAGLINE}\x1b[0m', output)
        self.assertIn('\x1b[90m╭' + '─' * (BANNER_WIDTH - 2) + '╮\x1b[0m', output)
        self.assertIn('\x1b[1;36mUsers\x1b[0m', output)
        self.assertIn('\x1b[36m   1) \x1b[0mNodes', output)
        self.assertIn('\x1b[31mDelete user\x1b[0m', output)
        self.assertIn('\x1b[33mRevoke node access\x1b[0m', output)
        self.assertNotIn('[DANGER]', output)
        self.assertNotIn('[CAUTION]', output)
        self.assertIn('\x1b[33m   0) \x1b[0m', output)
        self.assertIn('\x1b[36m  ❯ \x1b[0mSelect option [0-8]: ', prompts)

    def test_no_color_and_dumb_terminal_disable_colors(self):
        for environment in ({'NO_COLOR': '', 'TERM': 'xterm'}, {'TERM': 'dumb'}):
            with self.subTest(environment=environment):
                output, prompts = self.run_menu(['0'], TerminalOutput(), environment)
                self.assertNotIn('\x1b[', output + prompts)

    def test_invalid_choice_retries_without_leaving_menu(self):
        output, _ = self.run_menu(['99', '2', '2', 'Alice', '0', '0'], TerminalOutput())
        self.assertIn('\x1b[33m! Invalid selection', output)
        self.assertIn('\x1b[32m✓ User added\x1b[0m', output)
        self.assertNotIn('Operation finished', output)

    def test_all_menus_omit_risk_suffixes_without_color(self):
        answers = [answer for section in range(1, len(MENUS) + 1)
                   for answer in (str(section), '0')] + ['0']
        output, prompts = self.run_menu(answers)
        self.assertNotIn('[DANGER]', output)
        self.assertNotIn('[CAUTION]', output)
        self.assertNotIn('\x1b[', output)
        for _, labels in MENUS:
            for label in labels:
                with self.subTest(label=label):
                    self.assertRegex(output, rf'(?m)^ +\d+\) {re.escape(label)}$')
        self.assertIn('Select option [0-8]: ', prompts)

    def test_narrow_menu_wraps_long_labels_without_losing_text(self):
        import unicodedata

        output = io.StringIO()
        label = 'Very long node label · VLESS + REALITY + Vision · example.com:443'
        with patch('sbctl.cli.shutil.get_terminal_size', return_value=os.terminal_size((24, 24))), \
                patch('builtins.input', return_value='1'), contextlib.redirect_stdout(output):
            self.assertEqual('node', choose('Select node', [('node', label)]))
        for line in output.getvalue().splitlines():
            cells = sum(0 if unicodedata.combining(char) else
                        2 if unicodedata.east_asian_width(char) in 'WF' else 1 for char in line)
            self.assertLessEqual(cells, 23)
        self.assertIn(''.join(label.split()), ''.join(output.getvalue().split()))

    def test_only_main_menu_queries_live_status_without_reading_state(self):
        manager, engine, deployment = Mock(), Mock(), Mock()
        engine.installed_version.return_value = '1.14.4'
        with patch('builtins.input', side_effect=['5', '0', '0']), \
                patch('sbctl.cli.bbr.enabled', return_value=False) as enabled, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(0, run(manager, engine, deployment))
        manager.store.read.assert_not_called()
        self.assertEqual(2, deployment.service.active.call_count)
        self.assertEqual(2, enabled.call_count)
        self.assertEqual(2, engine.installed_version.call_count)
        engine.version.assert_not_called()
        deployment.service.restart.assert_not_called()

    def test_host_information_is_read_only_and_has_semantic_colors(self):
        deployment = Mock()
        deployment.service.active.return_value = False
        deployment.engine.installed_version.return_value = '1.14.4'
        output = TerminalOutput()
        with patch.dict(os.environ, {'TERM': 'xterm'}, clear=True), \
                patch('sbctl.cli.platform.node', return_value='vps-example'), \
                patch('sbctl.cli.platform.release', return_value='6.1.0-amd64'), \
                patch('sbctl.cli.platform.freedesktop_os_release', create=True,
                      return_value={'PRETTY_NAME': 'Debian GNU/Linux 12'}), \
                patch('sbctl.cli.bbr.enabled', return_value=True), \
                contextlib.redirect_stdout(output):
            main_status(deployment)
        text = output.getvalue()
        self.assertIn('\x1b[90m  Hostname          \x1b[0mvps-example', text)
        self.assertIn('6.1.0-amd64', text)
        self.assertIn('Debian GNU/Linux 12', text)
        self.assertIn('\x1b[31m○ Stopped\x1b[0m', text)
        self.assertIn('\x1b[32m● Enabled\x1b[0m', text)
        self.assertIn('\x1b[90m  sing-box version  \x1b[0m1.14.4', text)
        deployment.service.restart.assert_not_called()

    def test_singbox_installed_version_parsing_and_failure_fallback(self):
        sample = 'sing-box version 1.14.4\n\nEnvironment: go1.24.2 linux/amd64\nTags: with_acme\n'
        with patch('sbctl.system.singbox.subprocess.run') as runner:
            runner.return_value.stdout = sample
            self.assertEqual('1.14.4', SingBox('/opt/sbctl/current/sing-box').installed_version())
        deployment = Mock()
        deployment.service.active.return_value = True
        deployment.engine.installed_version.side_effect = OSError('missing binary')
        output = TerminalOutput()
        with patch.dict(os.environ, {'TERM': 'xterm'}, clear=True), \
                patch('sbctl.cli.bbr.enabled', return_value=True), \
                contextlib.redirect_stdout(output):
            main_status(deployment)
        self.assertIn('\x1b[33mUnknown (read failed)\x1b[0m', output.getvalue())

    def test_host_information_failure_does_not_block_menu(self):
        with patch('sbctl.cli.platform.node', side_effect=OSError('unavailable')), \
                patch('sbctl.cli.platform.release', return_value=''), \
                patch('sbctl.cli.platform.freedesktop_os_release', create=True,
                      side_effect=OSError('missing')):
            output, _ = self.run_menu(['0'])
        self.assertRegex(output, r'Hostname\s+Unknown \(read failed\)')
        self.assertRegex(output, r'Kernel\s+Unknown')
        self.assertRegex(output, r'OS\s+Unknown \(read failed\)')
        self.assertIn('0) Exit', output)
        self.assertNotIn('Operation failed', output)

    def test_python39_reads_distribution_without_platform_api(self):
        for value in ('"Debian GNU/Linux 11 (bullseye)"',
                      "'Debian GNU/Linux 11 (bullseye)'", 'Debian'):
            with self.subTest(value=value), \
                    patch('sbctl.cli.platform', spec=['node', 'release']), \
                    patch('builtins.open', mock_open(read_data=(
                        '# distribution metadata\nNAME=Debian\nPRETTY_NAME=' + value + '\n'))) as source:
                output, _ = self.run_menu(['0'])
                self.assertRegex(output, r'OS\s+' + re.escape(value.strip('\'"')))
                self.assertIn('0) Exit', output)
                source.assert_called_once_with('/etc/os-release', encoding='utf-8')

    def test_python39_falls_back_to_vendor_os_release(self):
        source = mock_open(read_data='PRETTY_NAME="Debian GNU/Linux 11"\n')
        source.side_effect = [FileNotFoundError('missing'), source.return_value]
        with patch('sbctl.cli.platform', spec=['node', 'release']), \
                patch('builtins.open', source):
            output, _ = self.run_menu(['0'])
        self.assertRegex(output, r'OS\s+Debian GNU/Linux 11')
        self.assertEqual(['/etc/os-release', '/usr/lib/os-release'],
                         [call.args[0] for call in source.call_args_list])

    def test_python39_distribution_read_failure_does_not_block_menu(self):
        for error in (FileNotFoundError('missing'), PermissionError('denied')):
            with self.subTest(error=error), \
                    patch('sbctl.cli.platform', spec=['node', 'release']), \
                    patch('builtins.open', side_effect=error):
                output, _ = self.run_menu(['0'])
                self.assertRegex(output, r'OS\s+Unknown \(read failed\)')
                self.assertIn('0) Exit', output)

    def test_python39_missing_or_invalid_distribution_name_does_not_block_menu(self):
        for content, expected in (('NAME=Debian\n', 'Unknown'),
                                  ('PRETTY_NAME=""\n', 'Unknown'),
                                  ('PRETTY_NAME="unterminated\n', 'Unknown (read failed)')):
            with self.subTest(content=content), \
                    patch('sbctl.cli.platform', spec=['node', 'release']), \
                    patch('builtins.open', mock_open(read_data=content)):
                output, _ = self.run_menu(['0'])
                self.assertRegex(output, r'OS\s+' + re.escape(expected))
                self.assertIn('0) Exit', output)

    def test_narrow_main_menu_wraps_host_information_and_title(self):
        import unicodedata

        with patch('sbctl.cli.shutil.get_terminal_size', return_value=os.terminal_size((24, 24))), \
                patch('sbctl.cli.platform.node', return_value='vps-' + 'long-name-' * 8), \
                patch('sbctl.cli.platform.freedesktop_os_release', create=True,
                      return_value={'PRETTY_NAME': 'Debian GNU/Linux 12 (bookworm)'}):
            output, _ = self.run_menu(['0'])
        for line in output.splitlines():
            width = sum(0 if unicodedata.combining(char) else
                        2 if unicodedata.east_asian_width(char) in 'WF' else 1 for char in line)
            self.assertLessEqual(width, 23)
        compact = ''.join(output.split())
        self.assertIn('SBCTL·MainMenu', compact)
        self.assertNotIn(BANNER[0], output)
        self.assertIn('vps-' + 'long-name-' * 8, compact)

    def test_medium_narrow_main_menu_falls_back_to_compact_box(self):
        with patch('sbctl.cli.shutil.get_terminal_size', return_value=os.terminal_size((50, 24))):
            output, _ = self.run_menu(['0'])
        self.assertRegex(output, r'(?m)^│ +SBCTL · Main Menu +│$')
        self.assertNotIn(BANNER[0], output)

    def test_menu_prompt_is_inline_and_accepts_whitespace(self):
        with patch('builtins.input', return_value='  1  ') as reader, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual('value', choose('Select node', [('value', 'Sample node')]))
        reader.assert_called_once_with('  ❯ Select option [0-1]: ')

    def test_input_starts_on_its_own_line_and_strips_whitespace(self):
        with patch('builtins.input', return_value='  value  ') as reader, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual('value', ask('Username'))
        reader.assert_called_once_with('Username\n❯ ')

    def test_keyboard_interrupt_and_eof_exit_cleanly(self):
        for error in (KeyboardInterrupt, EOFError):
            with self.subTest(error=error), patch('builtins.input', side_effect=error), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(0, run(Mock(), Mock(), Mock()))


if __name__ == '__main__':
    unittest.main()
