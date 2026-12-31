import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from sbctl.app import main
from sbctl.cli import BANNER_TAGLINE
from sbctl.core.state_manager import StateStore
from sbctl.modules.manager import Manager


class StartupTests(unittest.TestCase):
    def test_node_menu_rejects_removed_option_without_changing_state(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(directory)
            output = io.StringIO()
            with patch('sys.argv', ['sbctl']), \
                 patch('sbctl.app.platform.system', return_value='Linux'), \
                 patch('sbctl.app.os.geteuid', return_value=0), \
                 patch('sbctl.app.StateStore', return_value=store), \
                 patch('sbctl.app.Deployment'), \
                 patch('sbctl.app.Systemd'), \
                 patch('sbctl.app.SingBox') as engine, \
                 patch('builtins.input', side_effect=['1', '5', '0', '0']) as reader, \
                 contextlib.redirect_stdout(output):
                self.assertEqual(0, main())
            self.assertEqual(2, output.getvalue().count(BANNER_TAGLINE))
            self.assertEqual(2, sum(line.strip('│ ') == 'Nodes'
                                    for line in output.getvalue().splitlines()))
            self.assertNotIn('First-time setup', output.getvalue())
            self.assertEqual(4, reader.call_count)
            engine.return_value.version.assert_not_called()
            self.assertFalse(store.path.exists())

    def test_startup_always_connects_service_and_shows_menu_without_initializing(self):
        for populated in (False, True):
            with self.subTest(populated=populated), tempfile.TemporaryDirectory() as directory:
                store = StateStore(Path(directory) / 'state')
                if populated:
                    Manager(store).add_inbound('REALITY', 'reality')
                before = store.path.read_bytes() if store.path.exists() else None
                engine = Mock()
                output = io.StringIO()
                with patch('sys.argv', ['sbctl']), \
                     patch('sbctl.app.platform.system', return_value='Linux'), \
                     patch('sbctl.app.os.geteuid', return_value=0), \
                     patch('sbctl.app.StateStore', return_value=store) as state_store, \
                     patch('sbctl.app.SingBox', return_value=engine), \
                     patch('sbctl.app.Systemd') as systemd, \
                     patch('sbctl.app.Deployment') as deployment, \
                     patch('builtins.input', return_value='0') as reader, \
                     contextlib.redirect_stdout(output):
                    self.assertEqual(0, main())
                state_store.assert_called_once_with(Path('/var/lib/sbctl'))
                systemd.assert_called_once_with()
                deployment.assert_called_once_with(
                    store, '/etc/sbctl/config.json', engine, systemd.return_value)
                self.assertIs(store.deployment, deployment.return_value)
                self.assertIn(BANNER_TAGLINE, output.getvalue())
                self.assertNotIn('First-time setup', output.getvalue())
                self.assertEqual(1, reader.call_count)
                engine.version.assert_not_called()
                deployment.return_value.service.restart.assert_not_called()
                after = store.path.read_bytes() if store.path.exists() else None
                self.assertEqual(before, after)

    def test_unsupported_host_or_permissions_fail_before_creating_state(self):
        for system, uid in (('Darwin', 0), ('Windows', 0), ('Linux', 1000)):
            with self.subTest(system=system, uid=uid), \
                 patch('sys.argv', ['sbctl']), \
                 patch('sbctl.app.platform.system', return_value=system), \
                 patch('sbctl.app.os.geteuid', return_value=uid), \
                 patch('sbctl.app.StateStore') as state_store, \
                 patch('sbctl.app.Systemd') as systemd, \
                 contextlib.redirect_stderr(io.StringIO()) as error:
                with self.assertRaises(SystemExit) as exit_result:
                    main()
                self.assertEqual(1, exit_result.exception.code)
                self.assertIn('Linux and root privileges', error.getvalue())
                state_store.assert_not_called()
                systemd.assert_not_called()

    def test_help_lists_only_engine_option(self):
        output = io.StringIO()
        with patch('sys.argv', ['sbctl', '--help']), \
             contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as result:
            main()
        self.assertEqual(0, result.exception.code)
        self.assertEqual(
            ['usage: sbctl [-h] [--sing-box SING_BOX]'],
            output.getvalue().splitlines()[:1])

    def test_custom_engine_is_passed_to_deployment(self):
        with patch('sys.argv', ['sbctl', '--sing-box', '/opt/custom/sing-box']), \
             patch('sbctl.app.platform.system', return_value='Linux'), \
             patch('sbctl.app.os.geteuid', return_value=0), \
             patch('sbctl.app.StateStore') as store, \
             patch('sbctl.app.Systemd') as service, \
             patch('sbctl.app.SingBox') as engine, \
             patch('sbctl.app.Deployment') as deployment, \
             patch('sbctl.app.run', return_value=0) as menu:
            self.assertEqual(0, main())
        engine.assert_called_once_with('/opt/custom/sing-box')
        deployment.assert_called_once_with(
            store.return_value, '/etc/sbctl/config.json', engine.return_value, service.return_value)
        self.assertIs(store.return_value.deployment, deployment.return_value)
        self.assertIs(menu.call_args.args[2], deployment.return_value)
