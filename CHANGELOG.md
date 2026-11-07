# Changelog

## 1.1.0 — 2026-11-07

### Added
- **Leaked process clusters**: detect and reap groups of identical orphaned
  processes (`/api/reap-orphans`). Clusters run by an interpreter are
  labelled by their script (`node · mcp-server`), and the result toast says
  how many processes were stopped.
- Installable package: `python3 -m ram_manager`, or `pipx install` for a
  `ram-manager` command; `--version` flag; version shown in the dashboard.
- Test suite (stdlib `unittest`) and GitHub Actions CI on macOS.

### Security
- DNS-rebinding protection: `Host` and `Origin` headers must name the local
  dashboard, otherwise requests are refused.
- Hardening headers (`X-Content-Type-Options`, `X-Frame-Options`,
  `Referrer-Policy`); oversized or malformed request bodies return 400.

### Changed
- `brew services`, launchd and orphan scans are cached between polls and
  invalidated after actions — a warm `/api/stats` drops from ~1.5 s to ~70 ms.
- The dashboard stops polling while its tab is hidden and never stacks
  overlapping refreshes.
- Routing ignores query strings.
- `install.sh` logs to `~/Library/Logs/ram-manager.log`, checks for
  `python3`, and rejects unknown arguments.

## 1.0.0 — 2026-07-20

- Initial release: live memory/swap/pressure, one-hour history, per-app
  process control, Homebrew services, launchd startup items.
