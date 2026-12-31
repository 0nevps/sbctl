#!/usr/bin/env bash
set -euo pipefail
umask 077
# Usage: bash install.sh OWNER/REPOSITORY
repo=${1:-}
[[ $# -eq 1 && "$repo" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || { echo 'Usage: bash install.sh OWNER/REPOSITORY (e.g. bash install.sh 0nevps/sbctl)' >&2; exit 1; }
[[ $(uname -s) == Linux && $EUID -eq 0 ]] || { echo 'Run this installer as root on a Linux VPS (use sudo for non-root users)' >&2; exit 1; }
# shellcheck disable=SC1091
source /etc/os-release
case "$ID:$VERSION_ID" in debian:11|debian:12|debian:13|ubuntu:22.04|ubuntu:24.04) ;; *) echo 'Unsupported OS version. Supported: Debian 11/12/13 or Ubuntu 22.04/24.04' >&2; exit 1;; esac
command -v systemctl >/dev/null || { echo 'systemctl not found; a full Linux system with systemd is required' >&2; exit 1; }
case $(uname -m) in x86_64) arch=amd64;; aarch64|arm64) arch=arm64;; *) echo 'Unsupported CPU architecture; only x86_64 and ARM64 are supported' >&2; exit 1;; esac
apt-get update
apt-get install -y python3 ca-certificates curl tar iproute2 util-linux procps kmod nftables
exec 9>/run/sbctl-install.lock
flock -n 9 || { echo 'Another install, update, or uninstall is already running. Try again after it finishes' >&2; exit 1; }
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
fetch() { curl --proto '=https' --tlsv1.2 --retry 3 -fsSL "$1" -o "$2"; }
open_menu() {
    # The menu must not inherit installation locks or the curl pipeline's stdin.
    exec 7>&- 8>&- 9>&-
    if [[ ${SBCTL_NO_MENU:-0} == 1 || ${SBMANAGER_NO_MENU:-0} == 1 ]]; then return; fi
    if ( : </dev/tty >/dev/tty ) 2>/dev/null; then
        /usr/local/bin/sbctl </dev/tty >/dev/tty
    else
        echo 'Run sudo sbctl to open the menu.'
    fi
}
download_source() {
    fetch "https://api.github.com/repos/$repo/git/ref/heads/main" "$tmp/ref.json"
    commit=$(python3 -I - "$tmp/ref.json" <<'REFERENCE'
import json, re, sys
with open(sys.argv[1]) as stream:
    obj = json.load(stream).get('object', {})
if obj.get('type') != 'commit' or not re.fullmatch(r'[0-9a-f]{40}', obj.get('sha', '')):
    raise SystemExit('main branch does not point to a valid commit; installation aborted')
print(obj['sha'])
REFERENCE
    )
    # Resolve main once so a concurrent push cannot change this download.
    fetch "https://codeload.github.com/$repo/tar.gz/$commit" "$tmp/package.tar.gz"
    python3 -I - "$tmp" <<'SOURCE'
import pathlib, shutil, sys, tarfile
root = pathlib.Path(sys.argv[1])
with tarfile.open(root / 'package.tar.gz') as archive:
    members = archive.getmembers()
    prefix = None
    seen = set()
    for member in members:
        path = pathlib.PurePosixPath(member.name)
        if (path.is_absolute() or '..' in path.parts or not path.parts
                or not (member.isfile() or member.isdir()) or path in seen):
            raise SystemExit('Source archive contains unsafe paths or file types; installation aborted')
        seen.add(path)
        if prefix is None:
            prefix = path.parts[0]
        if path.parts[0] != prefix or (len(path.parts) == 1 and not member.isdir()):
            raise SystemExit('Invalid source archive directory layout; installation aborted')
    files = {str(pathlib.PurePosixPath(member.name).relative_to(prefix))
             for member in members if member.isfile()}
    if not {'main.py', 'install.sh', 'sbctl/app.py'} <= files:
        raise SystemExit('Source archive is missing required files; installation aborted')
    destination = root / 'package'
    destination.mkdir(mode=0o700)
    for member in members:
        relative = pathlib.PurePosixPath(member.name).relative_to(prefix)
        target = destination / relative
        if member.isdir():
            target.mkdir(parents=True, exist_ok=True, mode=0o700)
        else:
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with archive.extractfile(member) as source, target.open('xb') as output:
                shutil.copyfileobj(source, output)
SOURCE
}
download_source
# Pin the default engine independently of the manager's main branch,
# while preserving a newer 1.14.x sing-box previously upgraded by the user.
engine_version=1.14.4
current_engine=/opt/sbctl/current/sing-box
if [[ ! -x "$current_engine" && -x /opt/sbmanager/current/sing-box ]]; then
    current_engine=/opt/sbmanager/current/sing-box
fi
if [[ -x "$current_engine" ]]; then
    installed_version=$(python3 -I - "$engine_version" "$current_engine" <<'VERSION'
import re, subprocess, sys
pinned = tuple(int(part) for part in sys.argv[1].split('.'))
try:
    output = subprocess.run([sys.argv[2], 'version'],
                            capture_output=True, text=True, timeout=10, check=True).stdout
except (OSError, subprocess.SubprocessError):
    output = ''
match = re.search(r'sing-box version (1\.14\.(\d+))', output)
if match and 'with_acme' in output and (1, 14, int(match.group(2))) > pinned:
    print(match.group(1))
VERSION
    )
    if [[ -n "$installed_version" ]]; then
        engine_version="$installed_version"
    fi
fi
engine_name="sing-box-$engine_version-linux-$arch"
fetch "https://github.com/SagerNet/sing-box/releases/download/v$engine_version/$engine_name.tar.gz" "$tmp/engine.tar.gz"
fetch "https://api.github.com/repos/SagerNet/sing-box/releases/tags/v$engine_version" "$tmp/engine-release.json"
python3 -I - "$tmp" "$engine_name" <<'PY'
import hashlib,json,pathlib,sys,tarfile
root=pathlib.Path(sys.argv[1]); name=sys.argv[2]
assets=json.loads((root/"engine-release.json").read_text())["assets"]
asset=next(a for a in assets if a["name"]==name+".tar.gz")
expected=asset.get("digest", "")
if not expected.startswith("sha256:") or "sha256:"+hashlib.sha256((root/"engine.tar.gz").read_bytes()).hexdigest()!=expected:
    raise SystemExit('sing-box archive is missing official SHA-256 digest or checksum mismatch; installation aborted')
with tarfile.open(root/'engine.tar.gz') as archive:
    member=archive.getmember(name+'/sing-box')
    if not member.isfile(): raise SystemExit('Invalid sing-box binary entry in downloaded archive; installation aborted')
    (root/'sing-box').write_bytes(archive.extractfile(member).read())
PY
chmod 700 "$tmp/sing-box"
"$tmp/sing-box" version | grep -q with_acme
mkdir -p /opt/sbctl/builds /var/lib/sbctl /etc/sbctl
chmod 700 /var/lib/sbctl /etc/sbctl
old=$(readlink /opt/sbctl/current || true)
migrate_legacy=0
if [[ -z "$old" && ! -f /var/lib/sbctl/state.json && ! -f /etc/sbctl/config.json ]]; then
    if [[ -e /opt/sbmanager/current || -d /var/lib/sbmanager || -d /etc/sbmanager || -f /etc/systemd/system/sbmanager-sing-box.service ]]; then
        migrate_legacy=1
    fi
fi
if [[ -f /var/lib/sbctl/transaction.json ]]; then
    echo 'Previous change has not finished recovering; installation aborted. Run the existing sudo sbctl to recover automatically, inspect service logs on failure, and do not delete transaction.json' >&2
    exit 1
fi
if [[ $migrate_legacy -eq 1 ]]; then
    if [[ -L /var/lib/sbmanager || -L /etc/sbmanager ]]; then
        echo 'Legacy sbmanager data or config directory is a symlink; migration aborted' >&2
        exit 1
    fi
    if [[ -f /var/lib/sbmanager/transaction.json ]]; then
        echo 'Previous legacy sbmanager change has not finished recovering; migration aborted. Run sudo sbmanager to recover automatically, inspect service logs on failure, and do not delete transaction.json' >&2
        exit 1
    fi
fi
python3 - /var/lib/sbctl/state.json /var/lib/sbmanager/state.json "$migrate_legacy" <<'CHECK_STATE'
import json,pathlib,sys
paths = [pathlib.Path(sys.argv[1])]
if sys.argv[3] == '1':
    paths.append(pathlib.Path(sys.argv[2]))
for p in paths:
    if p.exists() and json.loads(p.read_text()).get('schema_version') != 1:
        raise SystemExit('Incompatible existing state schema version; upgrade aborted. Keep your data, use a matching version, and do not edit state.json manually')
CHECK_STATE
if [[ -n "$old" || $migrate_legacy -eq 1 ]]; then
    [[ -r /dev/tty ]] || { echo 'Upgrade requires interactive confirmation; log in over SSH and re-run the installer' >&2; exit 1; }
    action_label="Update to main commit ${commit:0:12}"
    if [[ $migrate_legacy -eq 1 ]]; then
        action_label="Migrate legacy sbmanager to sbctl (main commit ${commit:0:12})"
    fi
    read -r -p "$action_label? Active service will restart and connections may briefly drop. Confirm? [y/N]: " answer </dev/tty
    [[ "$answer" == [yY] ]] || exit 0
fi
# Do not run package installation concurrently with manager mutations.
exec 8>/var/lib/sbctl/state.lock
flock -x 8
if [[ $migrate_legacy -eq 1 && -d /var/lib/sbmanager ]]; then
    exec 7>/var/lib/sbmanager/state.lock
    flock -x 7
fi
if [[ -f /etc/sbctl/config.json ]]; then
    "$tmp/sing-box" check -c /etc/sbctl/config.json
fi
backup_dir="/var/lib/sbctl/install-backups/$(date -u +%Y%m%dT%H%M%SZ)-$$"
mkdir -p "$backup_dir"
for source_file in /var/lib/sbctl/state.json /etc/sbctl/config.json /etc/systemd/system/sbctl-sing-box.service /usr/local/bin/sbctl; do
    if [[ -f "$source_file" ]]; then cp -p "$source_file" "$backup_dir/$(basename "$source_file")"; fi
done
if [[ $migrate_legacy -eq 1 ]]; then
    mkdir -p "$backup_dir/legacy"
    for source_file in /var/lib/sbmanager/state.json /etc/sbmanager/config.json /etc/systemd/system/sbmanager-sing-box.service /usr/local/bin/sbmanager; do
        if [[ -f "$source_file" ]]; then cp -p "$source_file" "$backup_dir/legacy/$(basename "$source_file")"; fi
    done
fi
was_active=0
if systemctl is-active --quiet sbctl-sing-box.service; then was_active=1; fi
legacy_was_active=0
if [[ $migrate_legacy -eq 1 ]] && systemctl is-active --quiet sbmanager-sing-box.service; then legacy_was_active=1; fi
created_state=0
created_config=0
migrated_data=0
rollback_ready=1
rollback_install() {
    result=$?
    if [[ $result -ne 0 && $rollback_ready -eq 1 ]]; then
        if [[ -n "$old" ]]; then
            ln -sfn "$old" /opt/sbctl/current.rollback
            mv -Tf /opt/sbctl/current.rollback /opt/sbctl/current
        else
            rm -f /opt/sbctl/current
        fi
        if [[ -f "$backup_dir/sbctl-sing-box.service" ]]; then
            cp -p "$backup_dir/sbctl-sing-box.service" /etc/systemd/system/sbctl-sing-box.service
        else
            systemctl disable --now sbctl-sing-box.service || true
            rm -f /etc/systemd/system/sbctl-sing-box.service
        fi
        if [[ $created_config -eq 1 ]]; then
            rm -f /etc/sbctl/config.json
        fi
        if [[ $created_state -eq 1 ]]; then
            rm -f /var/lib/sbctl/state.json
        fi
        if [[ $migrated_data -eq 1 ]]; then
            rm -rf /var/lib/sbctl/acme /var/lib/sbctl/backups
        fi
        if [[ -f "$backup_dir/sbctl" ]]; then
            cp -p "$backup_dir/sbctl" /usr/local/bin/sbctl
        else
            rm -f /usr/local/bin/sbctl
        fi
        systemctl daemon-reload || true
        if [[ $was_active -eq 1 ]]; then systemctl restart sbctl-sing-box.service || true; fi
        if [[ $legacy_was_active -eq 1 ]]; then
            systemctl enable sbmanager-sing-box.service || true
            systemctl restart sbmanager-sing-box.service || true
        fi
        echo "Installation failed; attempted rollback to previous build, please verify service status. Backups are saved in $backup_dir; do not delete existing data" >&2
    fi
    rm -rf "$tmp"
}
trap rollback_install EXIT
install_dir=$(mktemp -d "/opt/sbctl/builds/${commit:0:12}.XXXXXX")
cp -R "$tmp/package/." "$install_dir/"
install -m 755 "$tmp/sing-box" "$install_dir/sing-box"
printf '%s\n' "$commit" > "$install_dir/.source-commit"
printf '%s\n' "$repo" > "$install_dir/.source-repository"
ln -sfn "$install_dir" /opt/sbctl/current.new
mv -Tf /opt/sbctl/current.new /opt/sbctl/current
cat > /usr/local/bin/sbctl <<'WRAPPER'
#!/bin/sh
exec python3 /opt/sbctl/current/main.py --sing-box /opt/sbctl/current/sing-box "$@"
WRAPPER
chmod 755 /usr/local/bin/sbctl
cat > /etc/systemd/system/sbctl-sing-box.service <<'UNIT'
[Unit]
Description=SBCTL sing-box engine
After=network-online.target nftables.service
Wants=network-online.target
[Service]
WorkingDirectory=/opt/sbctl/current
ExecStartPre=/usr/bin/python3 -m sbctl.system.port_hopping apply
ExecStart=/opt/sbctl/current/sing-box run -c /etc/sbctl/config.json
ExecStopPost=/usr/bin/python3 -m sbctl.system.port_hopping clear
Restart=on-failure
RestartSec=5
UMask=0077
LimitNOFILE=1048576
[Install]
WantedBy=multi-user.target
UNIT
should_start=$was_active
if [[ $migrate_legacy -eq 1 ]]; then
    created_state=1
    created_config=1
    migrated_data=1
    should_start=$(python3 -I - /opt/sbctl/current /var/lib/sbmanager /var/lib/sbctl /etc/sbctl/config.json "$legacy_was_active" <<'MIGRATE_LEGACY'
import json, pathlib, shutil, sys
sys.path.insert(0, sys.argv[1])
from sbctl.core.config_builder import build
from sbctl.core.state_manager import empty_state
from sbctl.core.transaction_manager import atomic_write, encode
from sbctl.core.validation import validate_state
from sbctl.security import ValidationError

legacy_data = pathlib.Path(sys.argv[2])
new_data = pathlib.Path(sys.argv[3])
config_path = pathlib.Path(sys.argv[4])
legacy_was_active = sys.argv[5] == '1'

for sub in ('acme', 'backups'):
    src = legacy_data / sub
    dst = new_data / sub
    if src.is_dir() and not src.is_symlink():
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst, symlinks=False)
        dst.chmod(0o700)

legacy_state_path = legacy_data / 'state.json'
if legacy_state_path.is_symlink():
    raise SystemExit('Legacy state.json is a symlink; migration aborted')
state = json.loads(legacy_state_path.read_text(encoding='utf-8')) if legacy_state_path.is_file() else empty_state()
validate_state(state)
must_deploy = legacy_was_active or bool(state.get('deployed')) or (not state['inbounds'] and not state.get('forwards'))
if must_deploy:
    state['deployed'] = True
    config = build(state, str(new_data / 'acme'))
    atomic_write(config_path, encode(config))
    config_path.chmod(0o600)
    start_flag = '1'
else:
    try:
        candidate = {**state, 'deployed': True}
        config = build(candidate, str(new_data / 'acme'))
        state = candidate
        atomic_write(config_path, encode(config))
        config_path.chmod(0o600)
        start_flag = '1'
    except ValidationError:
        start_flag = '0'

state_path = new_data / 'state.json'
atomic_write(state_path, encode(state))
state_path.chmod(0o600)
print(start_flag)
MIGRATE_LEGACY
    )
    if [[ -f /etc/sbctl/config.json ]]; then
        /opt/sbctl/current/sing-box check -c /etc/sbctl/config.json
    fi
    systemctl stop sbmanager-sing-box.service || true
    systemctl disable sbmanager-sing-box.service || true
    for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
        if ! systemctl is-active --quiet sbmanager-sing-box.service; then
            break
        fi
        sleep 0.5
    done
    nft delete table inet sbmanager_hy2 2>/dev/null || true
    rm -f /run/sbmanager-hy2.active
elif [[ ! -f /var/lib/sbctl/state.json && ! -f /etc/sbctl/config.json ]]; then
    created_state=1
    created_config=1
    python3 -I - /opt/sbctl/current /var/lib/sbctl/state.json /etc/sbctl/config.json /var/lib/sbctl/acme <<'INIT_SERVICE'
import pathlib, sys
sys.path.insert(0, sys.argv[1])
from sbctl.core.config_builder import build
from sbctl.core.state_manager import empty_state
from sbctl.core.transaction_manager import atomic_write, encode

state_path, config_path, acme_dir = pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3]), sys.argv[4]
state = {**empty_state(), 'deployed': True}
config = build(state, acme_dir)
atomic_write(config_path, encode(config))
config_path.chmod(0o600)
atomic_write(state_path, encode(state))
state_path.chmod(0o600)
INIT_SERVICE
    /opt/sbctl/current/sing-box check -c /etc/sbctl/config.json
    should_start=1
fi
systemctl daemon-reload
systemctl enable sbctl-sing-box.service
if [[ $should_start -eq 1 ]]; then
    if ! systemctl restart sbctl-sing-box.service; then
        exit 1
    fi
    if [[ -f /etc/sbctl/config.json ]]; then
        python3 -I - /opt/sbctl/current /etc/sbctl/config.json <<'CHECK_HEALTH'
import json, pathlib, sys
sys.path.insert(0, sys.argv[1])
from sbctl.system.systemd import Systemd
Systemd().health(json.loads(pathlib.Path(sys.argv[2]).read_text(encoding='utf-8')))
CHECK_HEALTH
    elif ! systemctl is-active --quiet sbctl-sing-box.service; then
        exit 1
    fi
fi
rollback_ready=0
if [[ $migrate_legacy -eq 1 ]]; then
    exec 7>&-
    if [[ -f /etc/sysctl.d/99-sbmanager-bbr.conf && ! -L /etc/sysctl.d/99-sbmanager-bbr.conf && ! -e /etc/sysctl.d/99-sbctl-bbr.conf ]]; then
        mv -f /etc/sysctl.d/99-sbmanager-bbr.conf /etc/sysctl.d/99-sbctl-bbr.conf || true
    fi
    rm -rf /etc/systemd/system/sbmanager-sing-box.service /etc/systemd/system/sbmanager-sing-box.service.d
    systemctl daemon-reload || true
    for legacy_path in /etc/sbmanager /opt/sbmanager /var/lib/sbmanager; do
        if [[ -e "$legacy_path" && ! -L "$legacy_path" ]]; then
            rm -rf "$legacy_path" || true
        fi
    done
    ln -sfn /usr/local/bin/sbctl /usr/local/bin/sbmanager
fi
python3 -I - /opt/sbctl/builds /var/lib/sbctl/install-backups "$install_dir" "$old" <<'PRUNE' || true
import pathlib, shutil, sys
builds, backups = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
current, previous = sys.argv[3], sys.argv[4]
keep = {pathlib.Path(p).resolve() for p in (current, previous) if p}
if builds.is_dir():
    entries = sorted((p for p in builds.iterdir() if p.is_dir() and not p.is_symlink()),
                     key=lambda p: p.stat().st_mtime, reverse=True)
    for path in entries[5:]:
        if path.resolve() not in keep:
            shutil.rmtree(path, ignore_errors=True)
if backups.is_dir():
    entries = sorted((p for p in backups.iterdir() if p.is_dir() and not p.is_symlink()),
                     key=lambda p: p.name, reverse=True)
    for path in entries[5:]:
        shutil.rmtree(path, ignore_errors=True)
PRUNE
open_menu
