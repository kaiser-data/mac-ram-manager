# 🧠 RAM Manager

**A zero-dependency, actionable memory dashboard for macOS.** See what is eating
your RAM, then fix it from the same page — quit apps, restart services, and stop
background items from autostarting at login.

![macOS](https://img.shields.io/badge/macOS-Sonoma%2B-black?logo=apple)
![Python](https://img.shields.io/badge/python-3.9%2B-3776AB?logo=python&logoColor=white)
![Dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen)
![License](https://img.shields.io/badge/license-MIT-blue)
[![CI](https://github.com/kaiser-data/mac-ram-manager/actions/workflows/ci.yml/badge.svg)](https://github.com/kaiser-data/mac-ram-manager/actions/workflows/ci.yml)

<p align="center">
  <img src="docs/screenshots/dashboard-dark.png" alt="RAM Manager dashboard" width="850">
</p>

## ✨ Features

- **Live overview** — memory and swap meters (red when hot), compression savings,
  reclaimable cache, and a pressure pill fed by the kernel's own
  `memorystatus_vm_pressure_level`. Refreshes every 5 seconds; light & dark mode.
- **One-hour history** — memory and swap as a two-series chart with hover crosshair.
- **Memory composition bar** — how "used" actually adds up (app + wired +
  compressed + cached + free), so the numbers are explainable at a glance.
- **Top memory consumers** — processes grouped per app (a browser's 20 helper
  processes fold into one row), with **Quit** (SIGTERM), **Relaunch**
  (quit + reopen), and **Force** (SIGKILL) buttons. Click a group to expand
  every individual process with its own RAM figure and per-PID Quit/Force
  controls; a filter box narrows the list, and a tail line reports what falls
  below the top-15 cutoff.
- **Leaked process clusters** — finds groups of identical processes whose
  parent died (typically MCP servers or editor helpers left behind by a closed
  session) and lets you reap a whole cluster, or keep only the newest copy.
  Only flags your own, non-Apple processes that launchd isn't supervising and
  that occur at least 3 times with the exact same command line.
- **Startup items** — every launchd agent with its live state; *Disable autostart*
  keeps it from ever launching at login again.
- **Homebrew services** — stop, start, or restart them in one click.
- **Nothing runs silently with elevated rights** — actions that would need `sudo`
  (like purging the disk cache) are never executed behind your back; the
  dashboard hands you the exact shell command to run yourself.

## 🚀 Quick start

```bash
git clone https://github.com/kaiser-data/mac-ram-manager.git
cd mac-ram-manager
python3 -m ram_manager          # --port 9000 to change the port
# → open http://127.0.0.1:8765
```

No pip install, no npm, no config — Python 3.9+ standard library only
(the `python3` that ships with Xcode Command Line Tools is enough).

Or install it as a command with [pipx](https://pipx.pypa.io):

```bash
pipx install git+https://github.com/kaiser-data/mac-ram-manager.git
ram-manager
```

Prefer it always available? Register it as a login agent:

```bash
./install.sh            # dashboard runs at every login
./install.sh uninstall  # remove again
```

The agent runs from the cloned folder and logs to
`~/Library/Logs/ram-manager.log`.

## 🏛️ Architecture

<p align="center">
  <img src="docs/screenshots/architecture-dark.png" alt="High-level architecture" width="850">
</p>

Interactive, theme-aware version: open
[`docs/architecture.html`](docs/architecture.html) in a browser.

A single threaded stdlib HTTP server binds to `127.0.0.1` only. A background
thread samples `vm_stat` + `sysctl` every 10 s into a one-hour ring buffer. The
dashboard polls `/api/stats` every 5 s (paused while the tab is hidden), which
merges live memory figures, per-app process groups (from `ps`), leaked orphan
clusters, Homebrew services, and launchd startup items. The slow collectors are
cached (`brew services list` alone takes over a second) and invalidated after
every action, so a warm poll answers in well under 100 ms. Action
endpoints are POST-only and guarded by a per-run CSRF token injected into the
page at load.

## 🔒 Safety model

- Binds to **localhost only**; nothing is reachable from the network.
- **DNS-rebinding guard** — requests whose `Host` (or, for actions, `Origin`)
  isn't `127.0.0.1`/`localhost` on the dashboard's port are refused, so a
  malicious website can't read your process list or the CSRF token.
- Mutating endpoints require the **per-run CSRF token** (constant-time compared).
- Signals only go to **processes you own** — PIDs are re-resolved from a fresh
  `ps` listing at action time, never trusted from the client.
- **Protected server-side**: critical system processes (`WindowServer`,
  `Finder`, `launchd`, …) and all `com.apple.*` agents are refused.
- Destructive buttons confirm first; anything needing `sudo` is shown as a
  command instead of executed.

## 🔌 API

| Endpoint | Method | Body | Does |
|---|---|---|---|
| `/api/stats` | GET | – | full snapshot: memory, swap, pressure, groups, history, services, agents |
| `/api/kill-group` | POST | `{name, force?}` | SIGTERM/SIGKILL all your processes in a group |
| `/api/kill-pid` | POST | `{pid, force?}` | signal one specific process |
| `/api/relaunch-group` | POST | `{name}` | quit an app, then `open -a` it again |
| `/api/service` | POST | `{name, action}` | brew service start/stop/restart |
| `/api/launchd` | POST | `{label, action}` | agent stop/start/enable/disable |
| `/api/reap-orphans` | POST | `{id, keepNewest?, force?}` | signal a leaked cluster and its children |
| `/api/purge` | POST | – | purge inactive disk cache |

All responses use the envelope `{"ok": bool, "data": …, "error": …}`.

## 🛠️ Development

```bash
python3 -m unittest discover -s tests -v   # stdlib only, no system side effects
ruff check .                               # lint (config in pyproject.toml)
```

Layout: `ram_manager/` holds the server (`server.py`), read-only collectors
(`memstats.py`), actions (`actions.py`, `launchd.py`, `orphans.py`), and the
static frontend (`static/`). Tests stub every system call, so they also run on
Linux; CI additionally smoke-tests the real collectors on macOS.

## 📄 License

MIT — see [LICENSE](LICENSE).

---

🤖 Built with [Claude Code](https://claude.com/claude-code)
