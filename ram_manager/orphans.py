"""Detect and reap leaked orphan process clusters.

A long-running machine accumulates processes whose spawning parent died
without cleaning up — typically MCP servers, language-server helpers, or
tool wrappers launched by an editor session that has since exited. macOS
reparents these to launchd (ppid 1), where they sit idle for days holding
swap.

Plain "ppid == 1" is far too broad to hang a kill button on: legitimate
launchd agents, Apple XPC services, and widget extensions all share that
shape. This module therefore requires a process to be *all* of:

  1. owned by the current user,
  2. reparented to launchd (ppid == 1),
  3. absent from `launchctl list` (launchd is not managing it),
  4. not an Apple/system binary, and
  5. one of >= MIN_CLUSTER_SIZE processes sharing an identical command line.

Condition 5 is what makes this safe and useful. A single orphan is
ambiguous; 141 copies of the same command line is unambiguously a leak.
Clusters are the unit the UI offers to reap, never individual strays.
"""
from __future__ import annotations

import hashlib
import os
import re
import signal
import subprocess

MIN_CLUSTER_SIZE = 3
LAUNCHD_PID = 1
SUBPROCESS_TIMEOUT_SECONDS = 15
PS_RSS_UNIT = 1024  # ps reports RSS in KiB

# Binaries living here are Apple-supplied or system-managed; never reap
# them even when they look orphaned.
SYSTEM_PATH_PREFIXES = (
    "/System/", "/usr/libexec/", "/usr/sbin/", "/usr/bin/", "/sbin/",
    "/Library/Apple/", "/Applications/Safari.app/",
)
SYSTEM_NAME_PREFIXES = ("com.apple.",)

_INTERPRETER_RE = re.compile(
    r"^(?:(?:ba|z|da|k|fi)?sh|node|bun|deno|npx|bunx|pnpm|uvx|uv|"
    r"python[\d.]*|ruby|perl|php|java)$"
)

_ETIME_RE = re.compile(
    r"^(?:(?:(?P<days>\d+)-)?(?P<hours>\d+):)?(?P<mins>\d+):(?P<secs>\d+)$"
)


class OrphanError(RuntimeError):
    """An orphan action was rejected; message is safe to show the user."""


def _run(argv: list[str]) -> str:
    try:
        result = subprocess.run(
            argv, capture_output=True, text=True,
            timeout=SUBPROCESS_TIMEOUT_SECONDS, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise OrphanError(f"{argv[0]} failed to run: {exc}") from exc
    if result.returncode != 0:
        detail = result.stderr.strip() or f"exit code {result.returncode}"
        raise OrphanError(f"{argv[0]} failed: {detail}")
    return result.stdout


def _parse_etime(text: str) -> int:
    """ps etime ([[dd-]hh:]mm:ss) to seconds; 0 when unparseable."""
    match = _ETIME_RE.match(text.strip())
    if not match:
        return 0
    parts = match.groupdict(default="0")
    return (int(parts["days"]) * 86400 + int(parts["hours"]) * 3600
            + int(parts["mins"]) * 60 + int(parts["secs"]))


def _launchd_managed_pids() -> frozenset[int]:
    """PIDs launchd is actively supervising, per `launchctl list`."""
    try:
        raw = _run(["/bin/launchctl", "list"])
    except OrphanError:
        return frozenset()  # cannot verify -> treat nothing as managed
    managed = set()
    for line in raw.splitlines()[1:]:  # skip header
        first = line.split("\t", 1)[0].strip()
        if first.isdigit():
            managed.add(int(first))
    return frozenset(managed)


def _snapshot() -> list[dict]:
    """Every process with the fields orphan detection needs."""
    raw = _run(["/bin/ps", "-axo", "pid=,ppid=,uid=,rss=,etime=,args="])
    processes = []
    for line in raw.splitlines():
        parts = line.split(None, 5)
        if len(parts) < 6:
            continue
        pid, ppid, uid, rss, etime, args = parts
        if not all(f.isdigit() for f in (pid, ppid, uid, rss)):
            continue
        processes.append({
            "pid": int(pid), "ppid": int(ppid), "uid": int(uid),
            "rssBytes": int(rss) * PS_RSS_UNIT,
            "ageSeconds": _parse_etime(etime), "args": args,
        })
    return processes


def _is_system_binary(args: str) -> bool:
    executable = args.split(None, 1)[0] if args else ""
    name = os.path.basename(executable)
    return (executable.startswith(SYSTEM_PATH_PREFIXES)
            or name.startswith(SYSTEM_NAME_PREFIXES))


def _signature(args: str) -> str:
    return hashlib.sha256(args.encode("utf-8", "replace")).hexdigest()[:16]


def _label(args: str) -> str:
    """Short human-readable name for a command line.

    For interpreters and launchers ("node", "python3", "npx", ...) the
    executable alone says nothing, so the script or package it runs is
    appended: "node · mcp-server".
    """
    tokens = args.split()
    if not tokens:
        return "?"
    name = os.path.basename(tokens[0]) or tokens[0]
    if not _INTERPRETER_RE.match(name):
        return name
    target = next((t for t in tokens[1:] if not t.startswith("-")), None)
    if target is None:
        return name
    if not target.startswith("@"):  # keep npm scopes like @scope/pkg intact
        target = os.path.basename(target.rstrip("/")) or target
    return f"{name} · {target}"


def _descendants(pids: set[int], processes: list[dict]) -> set[int]:
    """Every process reachable downward from pids (children, grandchildren)."""
    children: dict[int, list[int]] = {}
    for proc in processes:
        children.setdefault(proc["ppid"], []).append(proc["pid"])

    found: set[int] = set()
    queue = list(pids)
    while queue:
        for child in children.get(queue.pop(), ()):
            if child not in found:
                found.add(child)
                queue.append(child)
    return found


def _candidates(processes: list[dict]) -> list[dict]:
    """Processes passing every orphan condition except cluster size."""
    own_uid = os.getuid()
    managed = _launchd_managed_pids()
    return [
        proc for proc in processes
        if proc["uid"] == own_uid
        and proc["ppid"] == LAUNCHD_PID
        and proc["pid"] not in managed
        and proc["pid"] != os.getpid()
        and not _is_system_binary(proc["args"])
    ]


def find_clusters(min_size: int = MIN_CLUSTER_SIZE) -> list[dict]:
    """Leaked orphan clusters, largest total footprint first.

    Each cluster reports its own processes plus their descendants, since
    reaping a wrapper without its child would leave the child behind.
    """
    processes = _snapshot()
    by_signature: dict[str, list[dict]] = {}
    for proc in _candidates(processes):
        by_signature.setdefault(_signature(proc["args"]), []).append(proc)

    clusters = []
    for signature, members in by_signature.items():
        if len(members) < min_size:
            continue
        roots = {member["pid"] for member in members}
        child_pids = _descendants(roots, processes)
        children = [p for p in processes if p["pid"] in child_pids]
        clusters.append({
            "id": signature,
            "label": _label(members[0]["args"]),
            "command": members[0]["args"],
            "count": len(members),
            "descendantCount": len(children),
            "rssBytes": sum(p["rssBytes"] for p in members + children),
            "oldestAgeSeconds": max(m["ageSeconds"] for m in members),
            "newestAgeSeconds": min(m["ageSeconds"] for m in members),
            "pids": sorted(roots),
        })
    clusters.sort(key=lambda c: (c["count"], c["rssBytes"]), reverse=True)
    return clusters


def kill_cluster(cluster_id: str, keep_newest: bool = False,
                 force: bool = False) -> dict:
    """Signal every process in one cluster, plus their descendants.

    Re-derives the cluster from a fresh snapshot so a stale UI can never
    aim this at a pid that has since been recycled by another program.
    """
    if not cluster_id or not isinstance(cluster_id, str):
        raise OrphanError("missing cluster id")

    cluster = next(
        (c for c in find_clusters(min_size=1) if c["id"] == cluster_id), None)
    if cluster is None:
        raise OrphanError("cluster no longer exists — refresh and retry")

    processes = _snapshot()
    roots = set(cluster["pids"])
    if keep_newest:
        by_age = {p["pid"]: p["ageSeconds"] for p in processes}
        youngest = min(roots, key=lambda pid: by_age.get(pid, 0))
        roots = roots - {youngest}
        if not roots:
            raise OrphanError("cluster has only one process; nothing to reap")

    # Children first, so a wrapper cannot respawn its child as it dies.
    targets = sorted(_descendants(roots, processes)) + sorted(roots)
    sig = signal.SIGKILL if force else signal.SIGTERM

    signalled, failed = [], []
    for pid in targets:
        try:
            os.kill(pid, sig)
            signalled.append(pid)
        except ProcessLookupError:
            continue  # already gone
        except PermissionError:
            failed.append(pid)
    return {
        "id": cluster_id, "label": cluster["label"],
        "signalled": signalled, "failed": failed,
        "signal": sig.name, "keptNewest": keep_newest,
    }
