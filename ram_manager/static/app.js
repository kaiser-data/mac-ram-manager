/* agent-ram-saver dashboard: polls /api/stats, renders tiles, history chart,
   process groups, brew services, and launchd startup items. */
"use strict";

const REFRESH_MS = 5000;
const GB = 1024 ** 3;
const MB = 1024 ** 2;

const CHART = { width: 1040, height: 220, top: 12, right: 16, bottom: 24, left: 46 };
const PRESSURE = {
  1: { cls: "good", icon: "✓", text: "Pressure: normal" },
  2: { cls: "warning", icon: "▲", text: "Pressure: warning" },
  4: { cls: "critical", icon: "✕", text: "Pressure: critical" },
};

const $ = (id) => document.getElementById(id);
let latest = null;

/* ---------- helpers ---------- */

function fmtBytes(bytes) {
  if (bytes >= GB) return (bytes / GB).toFixed(2) + " GB";
  if (bytes >= MB) return Math.round(bytes / MB) + " MB";
  return Math.round(bytes / 1024) + " KB";
}

function showToast(message, isError = false) {
  const toast = $("toast");
  toast.textContent = message;
  toast.hidden = false;
  toast.style.background = isError ? "var(--status-critical)" : "";
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => { toast.hidden = true; }, 4200);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      "X-RAM-Token": window.RAM_TOKEN,
      ...(options.headers || {}),
    },
  });
  const payload = await response.json();
  if (!payload.ok) throw new Error(payload.error || "request failed");
  return payload.data;
}

async function runAction(path, body, confirmText, describe) {
  if (confirmText && !window.confirm(confirmText)) return;
  try {
    const data = await api(path, { method: "POST", body: JSON.stringify(body || {}) });
    showToast(describe ? describe(data) : "Done");
    await refresh();
  } catch (error) {
    showToast(error.message, true);
  }
}

/* ---------- KPI tiles ---------- */

function renderTiles(data) {
  const { memory, swap, pressure } = data;

  $("mem-used").textContent = (memory.usedBytes / GB).toFixed(1) + " GB";
  $("mem-total").textContent = (memory.totalBytes / GB).toFixed(0) + " GB";
  const memPct = (memory.usedBytes / memory.totalBytes) * 100;
  const memMeter = $("mem-meter");
  memMeter.style.width = memPct.toFixed(1) + "%";
  memMeter.classList.toggle("hot", memPct > 90);
  $("mem-detail").textContent =
    `app ${fmtBytes(memory.appBytes)} · wired ${fmtBytes(memory.wiredBytes)}`;

  $("swap-used").textContent = (swap.usedBytes / GB).toFixed(1) + " GB";
  $("swap-total").textContent = (swap.totalBytes / GB).toFixed(1) + " GB";
  const swapPct = swap.totalBytes ? (swap.usedBytes / swap.totalBytes) * 100 : 0;
  const swapMeter = $("swap-meter");
  swapMeter.style.width = swapPct.toFixed(1) + "%";
  swapMeter.classList.toggle("hot", swapPct > 75);
  $("swap-detail").textContent =
    `${memory.swapOuts.toLocaleString()} swap-outs since boot`;

  $("compressed").textContent = fmtBytes(memory.compressedBytes);
  $("cached").textContent = fmtBytes(memory.cachedBytes);

  const level = PRESSURE[pressure.level] || PRESSURE[1];
  $("pressure-pill").className = "pill " + level.cls;
  $("pressure-icon").textContent = level.icon;
  $("pressure-text").textContent = level.text;
  $("updated").textContent =
    "updated " + new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

/* ---------- history chart ---------- */

function renderChart(history) {
  const svg = $("history-chart");
  const { width, height, top, right, bottom, left } = CHART;
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  if (!history.length) { svg.innerHTML = ""; return; }

  const plotW = width - left - right;
  const plotH = height - top - bottom;
  const maxY = Math.max(
    ...history.map((s) => Math.max(s.usedBytes, s.swapUsedBytes)), 1) * 1.12;
  const t0 = history[0].t;
  const t1 = history[history.length - 1].t;
  const span = Math.max(t1 - t0, 1);

  const x = (t) => left + ((t - t0) / span) * plotW;
  const y = (v) => top + plotH - (v / maxY) * plotH;
  const path = (key) =>
    history.map((s, i) => `${i ? "L" : "M"}${x(s.t).toFixed(1)},${y(s[key]).toFixed(1)}`).join("");

  const gridLines = [0.25, 0.5, 0.75, 1].map((f) => {
    const gy = y(maxY * f).toFixed(1);
    return `<line x1="${left}" x2="${width - right}" y1="${gy}" y2="${gy}" stroke="var(--grid)" stroke-width="1"/>
      <text x="${left - 8}" y="${gy}" dy="0.32em" text-anchor="end" fill="var(--muted)" font-size="10">${(maxY * f / GB).toFixed(1)}G</text>`;
  }).join("");

  const last = history[history.length - 1];
  // End labels: the higher series is labelled above its line, the lower one
  // below it, so two close values never print on top of each other.
  const memOnTop = last.usedBytes >= last.swapUsedBytes;
  const memLabelY = y(last.usedBytes) + (memOnTop ? -8 : 16);
  const swapLabelY = y(last.swapUsedBytes) + (memOnTop ? 16 : -8);
  svg.innerHTML = `
    ${gridLines}
    <line x1="${left}" x2="${width - right}" y1="${top + plotH}" y2="${top + plotH}" stroke="var(--baseline)" stroke-width="1"/>
    <path d="${path("usedBytes")}" fill="none" stroke="var(--series-mem)" stroke-width="2" stroke-linejoin="round"/>
    <path d="${path("swapUsedBytes")}" fill="none" stroke="var(--series-swap)" stroke-width="2" stroke-linejoin="round"/>
    <text x="${width - right - 4}" y="${memLabelY}" text-anchor="end" fill="var(--series-mem)" font-size="11" font-weight="600">${(last.usedBytes / GB).toFixed(1)} GB</text>
    <text x="${width - right - 4}" y="${swapLabelY}" text-anchor="end" fill="var(--series-swap)" font-size="11" font-weight="600">${(last.swapUsedBytes / GB).toFixed(1)} GB</text>
    <line id="crosshair" y1="${top}" y2="${top + plotH}" stroke="var(--baseline)" stroke-width="1" visibility="hidden"/>
  `;
  attachHover(svg, history, x, y);
}

function attachHover(svg, history, x, y) {
  const tooltip = $("chart-tooltip");
  const crosshair = svg.querySelector("#crosshair");
  const wrap = $("chart-wrap");

  const onMove = (event) => {
    const rect = svg.getBoundingClientRect();
    const scale = CHART.width / rect.width;
    const svgX = (event.clientX - rect.left) * scale;
    let nearest = history[0];
    for (const sample of history) {
      if (Math.abs(x(sample.t) - svgX) < Math.abs(x(nearest.t) - svgX)) nearest = sample;
    }
    const cx = x(nearest.t);
    crosshair.setAttribute("x1", cx);
    crosshair.setAttribute("x2", cx);
    crosshair.setAttribute("visibility", "visible");

    const when = new Date(nearest.t * 1000)
      .toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    tooltip.innerHTML = `<strong>${when}</strong>
      <div class="tt-row"><span class="swatch swatch-mem"></span>Memory ${(nearest.usedBytes / GB).toFixed(2)} GB</div>
      <div class="tt-row"><span class="swatch swatch-swap"></span>Swap ${(nearest.swapUsedBytes / GB).toFixed(2)} GB</div>`;
    tooltip.hidden = false;
    const wrapRect = wrap.getBoundingClientRect();
    const px = (cx / CHART.width) * rect.width;
    tooltip.style.left = Math.min(px + 14, wrapRect.width - tooltip.offsetWidth - 8) + "px";
    tooltip.style.top = "14px";
  };

  svg.onmousemove = onMove;
  svg.onmouseleave = () => {
    tooltip.hidden = true;
    crosshair.setAttribute("visibility", "hidden");
  };
}

/* ---------- memory composition ---------- */

const COMP_SEGMENTS = [
  { key: "appBytes", cls: "app", label: "App memory" },
  { key: "wiredBytes", cls: "wired", label: "Wired (kernel)" },
  { key: "compressedBytes", cls: "compressed", label: "Compressed" },
  { key: "cachedBytes", cls: "cached", label: "Cached files" },
  { key: "freeBytes", cls: "free", label: "Free" },
];

function renderComposition(memory) {
  const bar = $("composition-bar");
  const legend = $("composition-legend");
  const total = memory.totalBytes;
  bar.replaceChildren(...COMP_SEGMENTS.map(({ key, cls, label }) => {
    const seg = document.createElement("div");
    seg.className = "comp-seg " + cls;
    seg.style.flexBasis = ((memory[key] / total) * 100).toFixed(2) + "%";
    seg.title = `${label}: ${fmtBytes(memory[key])}`;
    return seg;
  }));
  legend.replaceChildren(...COMP_SEGMENTS.map(({ key, cls, label }) => {
    const item = document.createElement("span");
    item.className = "legend-item";
    const swatch = document.createElement("span");
    swatch.className = "swatch " + cls;
    item.append(swatch, `${label} ${fmtBytes(memory[key])}`);
    return item;
  }));
}

/* ---------- process groups ---------- */

const expandedGroups = new Set();
let filterText = "";

function makeChildRow(child) {
  const row = document.createElement("div");
  row.className = "proc-child";
  const name = document.createElement("span");
  name.textContent = child.name;
  const pid = document.createElement("span");
  pid.className = "pid";
  pid.textContent = "pid " + child.pid;
  const rss = document.createElement("span");
  rss.className = "rss";
  rss.textContent = fmtBytes(child.rssBytes);
  const buttons = document.createElement("span");
  buttons.className = "proc-actions";
  if (child.killable) {
    buttons.append(
      makeButton("Quit", "btn", () => runAction("/api/kill-pid",
        { pid: child.pid }, `Quit pid ${child.pid} (${child.name})?`)),
      makeButton("Force", "btn btn-danger", () => runAction("/api/kill-pid",
        { pid: child.pid, force: true },
        `FORCE KILL pid ${child.pid} (${child.name})? Unsaved data will be lost.`)),
    );
  }
  row.append(name, pid, rss, buttons);
  return row;
}

function renderProcesses(groups) {
  const container = $("process-list");
  if (filterText) {
    groups = groups.filter((g) =>
      g.name.toLowerCase().includes(filterText) ||
      (g.processes || []).some((p) => p.name.toLowerCase().includes(filterText)));
  }
  const maxRss = Math.max(...groups.map((g) => g.rssBytes), 1);
  container.replaceChildren(...groups.flatMap((group) => {
    const row = document.createElement("div");
    row.className = "proc-row expandable";

    const isOpen = expandedGroups.has(group.name);
    const name = document.createElement("div");
    name.className = "proc-name";
    name.textContent = (isOpen ? "▾ " : "▸ ") + group.name;
    name.title = group.name;
    const count = document.createElement("span");
    count.className = "proc-count";
    count.textContent = ` · ${group.processCount} proc${group.processCount > 1 ? "s" : ""}`;
    name.appendChild(count);

    const track = document.createElement("div");
    track.className = "proc-bar-track";
    const bar = document.createElement("div");
    bar.className = "proc-bar";
    bar.style.width = ((group.rssBytes / maxRss) * 100).toFixed(1) + "%";
    track.appendChild(bar);

    const mem = document.createElement("div");
    mem.className = "proc-mem";
    mem.textContent = fmtBytes(group.rssBytes);

    const actionsBox = document.createElement("div");
    actionsBox.className = "proc-actions";
    if (group.killable) {
      actionsBox.append(
        makeButton("Quit", "btn", () => runAction("/api/kill-group",
          { name: group.name },
          `Quit all ${group.processCount} '${group.name}' processes?`)),
        makeButton("Relaunch", "btn", () => runAction("/api/relaunch-group",
          { name: group.name },
          `Restart '${group.name}'? It will quit and reopen.`)),
        makeButton("Force", "btn btn-danger", () => runAction("/api/kill-group",
          { name: group.name, force: true },
          `FORCE KILL '${group.name}'? Unsaved data will be lost.`)),
      );
    }

    row.append(name, track, mem, actionsBox);
    row.onclick = (event) => {
      if (event.target.closest("button")) return;
      if (expandedGroups.has(group.name)) expandedGroups.delete(group.name);
      else expandedGroups.add(group.name);
      renderProcesses(latest.topGroups || []);
    };

    const rows = [row];
    if (isOpen && group.processes) {
      const detail = document.createElement("div");
      detail.className = "proc-detail";
      detail.append(...group.processes.map(makeChildRow));
      rows.push(detail);
    }
    return rows;
  }));
}

function renderTail(summary) {
  const note = $("proc-tail");
  if (!summary) { note.textContent = ""; return; }
  note.textContent =
    `…plus ${summary.tailGroupCount} smaller groups ` +
    `(${summary.tailProcessCount} processes, ${fmtBytes(summary.tailRssBytes)}) below the cutoff · ` +
    `all ${summary.totalProcessCount} processes resident: ${fmtBytes(summary.totalRssBytes)}`;
}

function makeButton(label, className, onClick) {
  const button = document.createElement("button");
  button.className = className;
  button.textContent = label;
  button.onclick = onClick;
  return button;
}

/* ---------- brew services ---------- */

function renderServices(services) {
  const container = $("service-list");
  if (!services.length) {
    container.innerHTML = '<p class="muted">no Homebrew services found</p>';
    return;
  }
  container.replaceChildren(...services.map((service) => {
    const row = document.createElement("div");
    row.className = "service-row";

    const label = document.createElement("span");
    label.textContent = service.name + " ";
    const status = document.createElement("span");
    const isOn = ["started", "running", "scheduled"].includes(service.status);
    status.className = "svc-status " + (isOn ? "on" : "off");
    status.textContent = isOn ? "● " + service.status : "○ " + service.status;
    label.appendChild(status);

    const buttons = document.createElement("div");
    buttons.className = "proc-actions";
    if (isOn) {
      buttons.append(
        makeButton("Stop", "btn", () => runAction("/api/service",
          { name: service.name, action: "stop" },
          `Stop service '${service.name}'? This also removes it from autostart.`)),
        makeButton("Restart", "btn", () => runAction("/api/service",
          { name: service.name, action: "restart" }, null)),
      );
    } else {
      buttons.append(makeButton("Start", "btn", () => runAction("/api/service",
        { name: service.name, action: "start" }, null)));
    }

    row.append(label, buttons);
    return row;
  }));
}

/* ---------- leaked orphan clusters ---------- */

function fmtAge(seconds) {
  if (seconds >= 86400) return Math.floor(seconds / 86400) + "d";
  if (seconds >= 3600) return Math.floor(seconds / 3600) + "h";
  return Math.max(1, Math.floor(seconds / 60)) + "m";
}

function describeReap(result) {
  const n = result.signalled.length;
  let text = `Stopped ${n} process${n === 1 ? "" : "es"}`;
  if (result.keptNewest) text += " · kept the newest";
  if (result.failed.length) text += ` · ${result.failed.length} refused`;
  return text;
}

function renderOrphans(clusters) {
  const card = $("orphan-card");
  const container = $("orphan-list");
  if (!card || !container) return;

  card.hidden = clusters.length === 0;
  if (!clusters.length) return;

  container.replaceChildren(...clusters.map((cluster) => {
    const row = document.createElement("div");
    row.className = "orphan-row";

    const total = cluster.count + cluster.descendantCount;
    const info = document.createElement("div");
    info.className = "orphan-info";

    const title = document.createElement("div");
    title.className = "orphan-title";
    title.textContent = `${cluster.label} × ${cluster.count}`;

    const meta = document.createElement("div");
    meta.className = "orphan-meta";
    meta.textContent = [
      `${total} processes total`,
      `${fmtBytes(cluster.rssBytes)} resident`,
      `oldest ${fmtAge(cluster.oldestAgeSeconds)}`,
    ].join(" · ");

    const cmd = document.createElement("code");
    cmd.className = "orphan-cmd";
    cmd.textContent = cluster.command;
    cmd.title = cluster.command;

    info.append(title, meta, cmd);

    const buttons = document.createElement("div");
    buttons.className = "proc-actions";
    buttons.append(
      makeButton(`Reap all ${total}`, "btn btn-danger", () =>
        runAction("/api/reap-orphans", { id: cluster.id },
          `Reap all ${total} '${cluster.label}' processes?\n\n` +
          `These have no living parent and nothing is supervising them.`,
          describeReap)),
      makeButton("Keep newest", "btn", () =>
        runAction("/api/reap-orphans", { id: cluster.id, keepNewest: true },
          `Reap ${cluster.count - 1} of ${cluster.count} '${cluster.label}' ` +
          `processes, keeping the most recent?`, describeReap)),
    );

    row.append(info, buttons);
    return row;
  }));
}

/* ---------- launchd startup items ---------- */

function renderAgents(agents) {
  const container = $("agent-list");
  if (!container) return;
  const manageable = agents.filter((agent) => !agent.protected);
  if (!manageable.length) {
    container.innerHTML = '<p class="muted">no third-party startup items</p>';
    return;
  }
  container.replaceChildren(...manageable.map((agent) => {
    const row = document.createElement("div");
    row.className = "agent-row";

    const info = document.createElement("div");
    info.className = "agent-label";
    info.textContent = agent.label;
    info.title = agent.path;
    const meta = document.createElement("div");
    meta.className = "agent-meta";
    meta.textContent = [
      agent.running ? `running (pid ${agent.pid})` : "not running",
      agent.disabled ? "autostart off" : "autostart on",
    ].join(" · ");
    info.appendChild(document.createElement("br"));
    info.appendChild(meta);

    const buttons = document.createElement("div");
    buttons.className = "proc-actions";
    buttons.append(
      agent.running
        ? makeButton("Stop", "btn", () => runAction("/api/launchd",
            { label: agent.label, action: "stop" },
            `Stop '${agent.label}' now?`))
        : makeButton("Start", "btn", () => runAction("/api/launchd",
            { label: agent.label, action: "start" }, null)),
      agent.disabled
        ? makeButton("Enable autostart", "btn", () => runAction("/api/launchd",
            { label: agent.label, action: "enable" }, null))
        : makeButton("Disable autostart", "btn btn-danger", () => runAction("/api/launchd",
            { label: agent.label, action: "disable" },
            `Stop '${agent.label}' from starting at login?`)),
    );

    row.append(info, buttons);
    return row;
  }));
}

/* ---------- main loop ---------- */

let refreshing = false;
let refreshQueued = false;

async function refresh() {
  // Never stack requests behind a slow one; remember to run once more so a
  // refresh requested after an action still sees the post-action state.
  if (refreshing) { refreshQueued = true; return; }
  refreshing = true;
  try {
    latest = await api("/api/stats");
    renderTiles(latest);
    renderComposition(latest.memory);
    renderChart(latest.history || []);
    renderProcesses(latest.topGroups || []);
    renderTail(latest.processSummary);
    renderServices(latest.services || []);
    renderOrphans(latest.orphanClusters || []);
    renderAgents(latest.agents || []);
  } catch (error) {
    showToast("stats refresh failed: " + error.message, true);
  } finally {
    refreshing = false;
    if (refreshQueued) { refreshQueued = false; refresh(); }
  }
}

$("purge-btn").onclick = () =>
  runAction("/api/purge", {}, "Purge the disk cache now?");

$("proc-filter").oninput = (event) => {
  filterText = event.target.value.trim().toLowerCase();
  if (latest) renderProcesses(latest.topGroups || []);
};

// Poll only while the tab is visible; catch up immediately on return.
setInterval(() => { if (!document.hidden) refresh(); }, REFRESH_MS);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refresh();
});
refresh();
