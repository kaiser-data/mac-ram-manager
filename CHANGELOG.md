# Changelog

## 1.1.0 — 2026-11-07

### Added
- **Leaked process clusters**: detect and reap groups of identical orphaned
  processes (`/api/reap-orphans`). Clusters run by an interpreter are
  labelled by their script (`node · mcp-server`), and the result toast says
  how many processes were stopped.
- Installable package: `python3 -m ram_manager`, or `pipx install` for a
  `agent-ram-saver` command; `--version` flag; version shown in the dashboard.
- Test suite (stdlib `unittest`) and GitHub Actions CI on macOS.

### Security
- DNS-rebinding protection: `Host` and `Origin` headers must name the local
  dashboard, otherwise requests are refused.
- Hardening headers (`X-Content-Type-Options`, `X-Frame-Options`,
  `Referrer-Policy`); oversized or malformed request bodies return 400.

### Changed
- Renamed from `mac-ram-manager` to **agent-ram-saver** (old GitHub links
  redirect). The login agent is now `com.kaiser-data.agent-ram-saver`;
  `install.sh` removes the old `com.ramman.dashboard` agent.
- `brew services`, launchd and orphan scans are cached between polls and
  invalidated after actions — a warm `/api/stats` drops from ~1.5 s to ~70 ms.
- The dashboard stops polling while its tab is hidden and never stacks
  overlapping refreshes.
- Routing ignores query strings.

### Fixed
- History chart: the y-axis now scales to swap as well as memory, and the two
  end labels no longer print on top of each other when the values are close.
- `install.sh` logs to `~/Library/Logs/agent-ram-saver.log`, checks for
  `python3`, and rejects unknown arguments.

## 1.0.0 — 2026-07-20

- Initial release: live memory/swap/pressure, one-hour history, per-app
  process control, Homebrew services, launchd startup items.
