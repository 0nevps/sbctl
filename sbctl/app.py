import argparse
import os
import platform
from sbctl.system.singbox import SingBox
from sbctl.system.systemd import Systemd
from sbctl.core.transaction_manager import Deployment
from pathlib import Path
from sbctl.core.state_manager import StateStore
from sbctl.modules.manager import Manager
from sbctl.cli import run


def main():
    parser = argparse.ArgumentParser(description='SBCTL: manage sing-box nodes, users, egresses, and systemd service (requires Linux and root)')
    parser.add_argument('--sing-box', default='sing-box', help='Path to the sing-box binary (defaults to PATH lookup)')
    args = parser.parse_args()
    try:
        if platform.system() != 'Linux' or os.geteuid() != 0:
            raise ValueError('Linux and root privileges are required to manage the system service. Run sudo sbctl on a supported Linux VPS')
        store = StateStore(Path('/var/lib/sbctl'))
        engine = SingBox(args.sing_box)
        deployment = Deployment(store, '/etc/sbctl/config.json', engine, Systemd())
        store.deployment = deployment
        return run(Manager(store), engine, deployment)
    except (OSError, ValueError) as error:
        parser.exit(1, f'Startup failed: {error}\n')
