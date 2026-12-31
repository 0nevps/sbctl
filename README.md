# SBCTL

An interactive terminal control panel for managing `sing-box` on a Linux VPS. Built with a Bash installer and Python 3 standard library only—no pip dependencies, virtualenvs, or hand-edited JSON—to manage inbound nodes, multi-user permissions, per-node proxy egresses, port forwarding, ACME certificates, and the `systemd` service.

> Supported OS: Debian 11 / 12 / 13, Ubuntu 22.04 / 24.04 (`systemd`, `x86_64` / `ARM64`) · Engine: `sing-box 1.14.x` (`with_acme`)

---

## Quick Install

Run on a supported Linux VPS (resolves the current `main` commit directly from GitHub and validates the source archive without relying on project tags or releases):

```bash
curl -fsSL https://raw.githubusercontent.com/0nevps/SING-BOX-MANAGER/main/install.sh | sudo bash -s -- 0nevps/SING-BOX-MANAGER
```

> The installer prepares system dependencies, creates a `systemd` service, and writes to `/opt/sbctl`, `/var/lib/sbctl`, and `/etc/sbctl`. Review [install.sh](install.sh) before running.

After installation, `sbctl-sing-box.service` starts automatically and the interactive menu opens when a TTY is attached. Run `sudo sbctl` (or `sbctl` as root) anytime to reopen the panel.

---

## Terminal UI Preview

```text
  _           ______   ______      ______   _________   _____
 \ \        .' ____ \ |_   _ \   .' ___  | |  _   _  | |_   _|
  \ \       | (___ \_|  | |_) | / .'   \_| |_/ | | \_|   | |
   > >       _.____`.   |  __'. | |            | |       | |   _
  / /______ | \____) | _| |__) |\ `.___.'\    _| |_     _| |__/ |
 /_/|______| \______.'|_______/  `._____.'   |_____|   |________|

  Welcome to SBCTL · Sing-Box Control Panel.

─────────────────────────────────────────────────────────────────

  Hostname          vps-jp-01
  Kernel            6.1.0-amd64
  OS                Debian GNU/Linux 12

  BBR               ● Enabled
  sing-box service  ● Running
  sing-box version  1.14.4

─────────────────────────────────────────────────────────────────

  ── Configuration ──
   1) Nodes
   2) Users
   3) Egress
   4) Port Forwarding

  ── Operations ──
   5) Service
   6) Backup & Restore

  ── System ──
   7) Network
   8) Update & Uninstall

   0) Exit
```

Features a green ASCII startup banner, rounded submenu cards, cyan numbered prompts, semantic status indicators (`●` / `○`), and automatic narrow-terminal fallback. Redirected output, `TERM=dumb`, and `NO_COLOR=1` disable ANSI colors automatically.

---

## Supported Protocols & Features

### Inbound Nodes

| Protocol | Default Port | Certificate | Notes |
| --- | --- | --- | --- |
| **VLESS + REALITY + Vision** | TCP 443 | Not required | Supports nearby IPv4 target recommendation and TLS 1.3 handshake/cert verification before saving |
| **Hysteria2** | UDP 443 | ACME domain cert | Supports UDP port hopping via a dedicated `nftables` table; certificate domain must be a domain name |
| **VLESS + WebSocket + TLS** | TCP 8443 | ACME domain cert | Supports direct VPS or Cloudflare 443 origin proxy; auto-generates random WS path |
| **AnyTLS** | TCP 443 | ACME domain cert | Per-user passwords, `anytls://` share links, and sing-box client config export |
| **Snell v5** | TCP 443 | Not required | Single-user dedicated port (client v4), outputs single-line Surge / Sub-Store config |

### Core Capabilities

* **Multi-user isolation**: Manage users by name and number with independent per-node credentials (UUID / password / PSK), individual enable/disable, grant/revoke, and credential reset.
* **Per-node proxy egress**: Import `http://`, `socks5://`, and `ss://` (AEAD and Shadowsocks 2022) share links and bind different egresses (or `DIRECT`) per user and node. Egresses without UDP support explicitly reject UDP instead of falling back to VPS direct.
* **Standalone port forwarding**: Native `sing-box` `direct` inbounds supporting TCP, UDP, or TCP + UDP forwarding without requiring users or certificates.
* **Network tuning**: Toggle "IPv4-only outbound for nodes" (leaves host IPv6, proxy egresses, and port forwards untouched) and enable host TCP BBR (`fq` + `bbr`).
* **Managed ACME certificates**: Delegated to `sing-box` via HTTP-01 with built-in DNS and local certificate inspection.
* **Transactional deployment & rollback**: Validates state, preflights ports, acquires exclusive locks, and creates timestamped backups before applying; automatically rolls back state, config, and service on failure.

> **Scope**: Focused on single-host terminal management; does not include a web panel, multi-VPS orchestration, traffic accounting, automatic egress failover, or Cloudflare API automation.

---

## First-Time Usage

On a fresh install, `sbctl-sing-box.service` is automatically initialized and started. Subsequent node, user, egress, and forwarding changes validate and apply automatically:

1. **Add a node**: Go to `1 Nodes → 2 Add node`, pick a protocol, and configure address, port, and domain as needed.
2. **Create a user & grant access**: Go to `2 Users → 2 Add user` followed by `5 Grant node access` (or use `3 Add user with all nodes`).
3. **(Optional) Bind an egress**: Import a proxy link via `3 Egress → 2 Add egress`, then bind it via `5 Switch user egress`.
4. **Export & test**: Open `1 Nodes → 1 List nodes` to copy share links or client configs, and verify real client connectivity alongside `5 Service → 3 View logs / 4 Check certificates`.

> Saving settings or passing service health checks does **not** guarantee client connectivity; verify DNS, cloud firewalls/security groups, and real client connections.

---

## Requirements

* **OS**: Debian 11 / 12 / 13 or Ubuntu 22.04 / 24.04 with `systemd` and `root` privileges.
  * Debian 11's Python 3.9 compatibility is covered by automated tests; end-to-end installation, service lifecycle, rollback, and client connectivity on live Debian 11 hosts have not yet been verified.
* **Dependencies**: Automatically installed by `install.sh` (`python3`, `curl`, `ca-certificates`, `tar`, `iproute2`, `util-linux`, `procps`, `kmod`, `nftables`); Python code uses only the standard library.
* **sing-box**: Supports `1.14.x` with `with_acme`. Downloaded from official SagerNet GitHub Releases with SHA-256 verification; installs `1.14.4` by default while preserving newer `1.14.x` versions during updates.
* **Certificates & ports**: ACME HTTP-01 requires your domain to resolve to the VPS with public TCP port 80 reachable (DNS-01 is not supported). Cloudflare DNS, orange-cloud proxy, and Origin Rules are configured manually.

---

## Update, Upgrade & Uninstall

* **Update sbctl**: Choose `8 Update & Uninstall → 1 Update sbctl`, or re-run the install command. Downloads the latest `main` commit into a fresh directory under `/opt/sbctl/builds/`, atomically switches `/opt/sbctl/current`, preserves data/config, and prunes old builds/backups.
* **Upgrade sing-box**: Choose `8 Update & Uninstall → 2 Upgrade sing-box`, enter a `1.14.x` stable version or leave blank for the latest `1.14.x` stable release. Verifies official SHA-256, checks config, and rolls back on startup failure.
* **Uninstall all**: Choose `8 Update & Uninstall → 3 Uninstall all` to stop/remove the service, clear managed `nftables` hopping rules, and delete all installed files, config, data, and the `sbctl` command.

---

## Security & Data Protection

* Data and config directories use mode `0700`; state, backups, recovery journals, and credential files use mode `0600`.
* State files, backups, and exports contain plaintext passwords and credentials—never post full share links, private keys, or passwords in issues, screenshots, or commits.
* If both applying a change and automatic rollback fail, `transaction.json` is retained and further writes are blocked; inspect service logs first and do not manually delete `transaction.json`.

---

## Project Layout & Testing

```text
install.sh       Bash installer & updater
main.py          Python CLI entry point
sbctl/           Core modules (core/, egress/, modules/, system/, cli.py)
tests/           unittest test suite
```

Run tests locally on macOS / Linux (no root or third-party packages required):

```bash
python3 -m unittest discover -s tests -p 'test_*.py' -v
bash -n install.sh
```

> Both `python3 main.py` and the installed `sbctl` require Linux + root and operate on live `/var/lib/sbctl/`, `/etc/sbctl/config.json`, and `systemd`. Test installation, service lifecycle, certificate issuance, and client connectivity in a disposable Debian / Ubuntu environment.

---

## Related Docs

* [Repository Guidelines](AGENTS.md): project layout, coding conventions, testing, and distribution rules
