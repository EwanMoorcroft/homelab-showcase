const byId = (id) => document.getElementById(id);
const percent = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 });
const energyNumber = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 3 });
const time = new Intl.DateTimeFormat(undefined, {
  timeZone: "UTC", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
});
const hourLabel = new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", hour: "2-digit", minute: "2-digit" });
const oneHour = 3_600_000;
const energyFilters = [byId("period"), byId("view")];
const energyMeasure = byId("energy-measure");

let hostHistory = [];
let historyAvailable = true;
let energyRequest = 0;
let energyBuckets = [];

function text(id, value) {
  byId(id).textContent = value;
}

function node(tag, className, content = "") {
  const element = document.createElement(tag);
  if (className) element.className = className;
  element.textContent = content;
  return element;
}

async function read(url) {
  const response = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(8000) });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

function value(number, unit, digits = 1) {
  return Number.isFinite(number) ? `${number.toFixed(digits)} ${unit}` : "—";
}

function empty(chart, detail, message) {
  byId(chart).replaceChildren(node("p", "empty", message));
  text(detail, "");
}

function plot(chart, detail, points, unit, describe) {
  const energy = unit === "kWh";
  const measuredPoints = points.filter((point) => Number.isFinite(point.value));
  const scale = Math.max(energy ? 0.0001 : 1, ...measuredPoints.map((point) => point.value));
  const step = energy ? 10 ** Math.floor(Math.log10(scale)) : (scale > 10 ? 5 : 1);
  const limit = Math.ceil(scale / step) * step;
  const axis = node("div", energy ? "axis axis-energy" : "axis");
  axis.setAttribute("aria-hidden", "true");
  for (const mark of [limit, limit / 2, 0]) {
    axis.append(node("span", "", energy ? energyNumber.format(mark) : `${mark}${unit}`));
  }
  const columns = node("div", "columns");
  const labelEvery = Math.max(1, Math.ceil(points.length / 6));
  let lastButton;

  function select(button, point) {
    columns.querySelector("[aria-pressed=true]")?.setAttribute("aria-pressed", "false");
    button.setAttribute("aria-pressed", "true");
    text(detail, describe(point));
  }

  points.forEach((point, index) => {
    const column = node("button", "bar");
    column.type = "button";
    const measured = Number.isFinite(point.value);
    const bar = node("i");
    bar.setAttribute("aria-hidden", "true");
    if (measured) {
      const ratio = point.value / limit;
      bar.style.setProperty("--height", `calc((100% - 1.48rem) * ${ratio})`);
      column.title = describe(point);
      column.setAttribute("aria-label", column.title);
      column.setAttribute("aria-pressed", "false");
      column.addEventListener("click", () => select(column, point));
      lastButton = [column, point];
    } else {
      column.disabled = true;
      column.title = `${point.label} · no sample`;
      column.setAttribute("aria-label", column.title);
    }
    const showLabel = index % labelEvery === 0;
    const labelClass = index % (labelEvery * 2) === 0 ? "" : "secondary-label";
    column.append(bar, node("span", labelClass, showLabel ? point.label : ""));
    columns.append(column);
  });
  byId(chart).replaceChildren(axis, columns);
  if (lastButton) select(...lastButton);
}

function drawHistory() {
  const field = byId("metric").value;
  const unit = field === "temperature_c" ? "°C" : "%";
  const now = Math.floor(Date.now() / oneHour) * oneHour;
  const points = Array.from({ length: 24 }, (_, index) => {
    const hour = now - (23 - index) * oneHour;
    return { hour, label: hourLabel.format(hour), sum: 0, count: 0, value: null };
  });
  const byHour = new Map(points.map((point) => [point.hour, point]));
  for (const reading of hostHistory) {
    const hour = Math.floor(Date.parse(reading.sampled_at) / oneHour) * oneHour;
    const point = byHour.get(hour);
    if (!point || !Number.isFinite(reading[field])) continue;
    point.sum += reading[field];
    point.count += 1;
    point.value = point.sum / point.count;
  }
  if (points.every((point) => point.count === 0)) {
    empty("host-chart", "host-detail", historyAvailable
      ? "No readings for this metric in the past 24 hours."
      : "Resource history could not be loaded.");
    return;
  }
  plot("host-chart", "host-detail", points, unit, (point) => (
    `${point.label} UTC · ${percent.format(point.value)}${unit} average · ${point.count} readings`
  ));
}

function renderHost(info) {
  const snapshot = info.snapshot;
  const current = info.current;
  const alerts = Object.entries(current ? snapshot.alerts : {});
  const healthy = current && alerts.length === 0;
  let status = "Host data unavailable";
  if (info.synthetic) status = "Synthetic demo";
  else if (healthy) status = "Host healthy";
  else if (current) status = "Attention needed";
  else if (snapshot) status = "Host data stale";
  text("host-status", status);
  byId("host-status").classList.toggle("problem", !info.synthetic && !healthy);

  const metrics = current ? snapshot.metrics : null;
  const stamp = snapshot ? `${time.format(new Date(snapshot.collected_at))} UTC` : null;
  text("sample-time", stamp
    ? `${current ? "Last host sample" : "Stale host sample"} ${stamp}`
    : "No current host sample");
  text("disk", metrics ? `${percent.format(metrics.disk_used_percent)}%` : "—");
  text("disk-detail", metrics ? `${percent.format(metrics.disk_free_gib)} GiB free` : "Root filesystem");
  text("memory", metrics ? `${percent.format(metrics.memory_available_percent)}%` : "—");
  text("cpu", metrics ? `${percent.format(metrics.cpu_pressure_percent)}%` : "—");

  const list = node("ul");
  const labels = { "maintenance-images": "Container images", "security-drift": "Security checks" };
  for (const [service, alert] of alerts) {
    const label = labels[service] ?? service.replaceAll("_", " ").replaceAll("-", " ");
    list.append(node("li", "", `${label} · ${alert}`));
  }
  byId("alerts").replaceChildren(list);
  byId("alerts").hidden = alerts.length === 0;
  for (const service of ["demo", "home-assistant", "website"]) {
    const alert = Boolean(current && snapshot.alerts[service]);
    text(`${service}-state`, info.synthetic ? "Example" : current ? (alert ? "Check failed" : "Responding") : "No fresh check");
    byId(`${service}-state`).classList.toggle("problem", alert);
  }

  hostHistory = info.history;
  historyAvailable = info.history_available;
  const signals = info.host_signal_status === "current" ? hostHistory.at(-1) : null;
  const temperature = Number.isFinite(signals?.temperature_c) ? value(signals.temperature_c, "°C") : "Unavailable";
  text("temperature", info.host_signal_status === "stale" ? "Stale" : temperature);
  const uptime = Number.isFinite(signals?.uptime_seconds) ? Math.floor(signals.uptime_seconds / 3600) : null;
  text("uptime", uptime === null ? "No current uptime reading" : `${Math.floor(uptime / 24)}d ${uptime % 24}h up`);

  byId("recovery").hidden = Boolean(info.synthetic);
  for (const [id, key] of [["backup-stamp", "last_backup_at"], ["restore-stamp", "last_restore_test_at"]]) {
    const state = info.recovery_status?.[key];
    const lastRun = info.recovery?.[key];
    let label = info.recovery_available ? "No verified run recorded" : "Recovery status unavailable";
    if (state === "current") label = `${time.format(new Date(lastRun))} UTC`;
    if (state === "stale") label = `Overdue · Last success ${time.format(new Date(lastRun))} UTC`;
    if (state === "invalid") label = "Invalid completion time";
    text(id, label);
  }
  if (!historyAvailable || !byId("host-chart").contains(document.activeElement)) drawHistory();
}

async function refreshHost() {
  try {
    renderHost(await read("/api/overview"));
  } catch {
    renderHost({ history: [], history_available: false });
  }
}

function energyParameters() {
  return new URLSearchParams(energyFilters.map(({ id, value }) => [id, value]));
}

function restoreEnergyFilters() {
  const parameters = new URLSearchParams(window.location.search);
  for (const filter of energyFilters) {
    const selected = parameters.get(filter.id);
    const option = Array.from(filter.options).find(({ value }) => value === selected);
    filter.value = (option ?? filter.options[0]).value;
  }
}

function saveEnergyFilters() {
  const url = new URL(window.location.href);
  for (const [key, value] of energyParameters()) url.searchParams.set(key, value);
  window.history.replaceState(window.history.state, "", url);
  refreshEnergy();
}

function drawEnergyChart() {
  const measure = energyMeasure?.value ?? "average_w";
  const energy = measure === "kwh";
  const chart = byId("energy-chart");
  chart.setAttribute("aria-label", energy ? "Measured CPU package energy in kWh" : "Average CPU package power");
  if (energyBuckets.length === 0) return;

  const points = energyBuckets.map((bucket) => ({
    ...bucket, value: bucket.observed_seconds > 0 ? bucket[measure] : null,
  }));
  plot("energy-chart", "energy-detail", points, energy ? "kWh" : "W", (bucket) => {
    const reading = energy
      ? `${energyNumber.format(bucket.kwh)} kWh measured`
      : `${value(bucket.average_w, "W")} average · ${value(bucket.low_w, "W")} low · ${value(bucket.peak_w, "W")} peak`;
    return `${bucket.label} UTC · ${reading} · ${percent.format(bucket.observed_seconds)} s observed`;
  });
}

async function refreshEnergy({ preserveChartFocus = false } = {}) {
  const request = ++energyRequest;
  const parameters = energyParameters();
  byId("energy-export").href = `/api/energy.csv?${parameters}`;
  try {
    const data = await read(`/api/energy?${parameters}`);
    if (request !== energyRequest) return;
    const latest = { current: value(data.latest_w, "W"), stale: "Stale", invalid: "Invalid time" };
    text("latest-w", latest[data.latest_status] ?? "Unavailable");
    text("average-w", value(data.average_w, "W"));
    text("low-w", value(data.low_w, "W"));
    text("peak-w", value(data.peak_w, "W"));
    text("total-kwh", value(data.kwh, "kWh", 4));
    const filled = data.buckets.filter((bucket) => bucket.observed_seconds > 0);
    energyBuckets = filled.length ? data.buckets : [];
    const rows = filled.map((bucket) => {
      const row = node("tr");
      for (const datum of [bucket.label, bucket.average_w.toFixed(1), bucket.low_w.toFixed(1), bucket.peak_w.toFixed(1), energyNumber.format(bucket.kwh)]) {
        row.append(node("td", "", datum));
      }
      return row;
    });
    byId("energy-rows").replaceChildren(...rows);
    byId("energy-table").hidden = rows.length === 0;
    if (filled.length === 0) {
      empty("energy-chart", "energy-detail", data.last_counter_at
        ? "No measured CPU package intervals in this period."
        : "No CPU package counter readings are available.");
    } else if (!preserveChartFocus || !byId("energy-chart").contains(document.activeElement)) {
      drawEnergyChart();
    }
    const lastSample = data.sampled_at && data.latest_status !== "invalid"
      ? ` · Last measured interval ${time.format(new Date(data.sampled_at))} UTC` : "";
    text("coverage", `${percent.format(data.coverage * 100)}% of this period measured${lastSample}`);
  } catch {
    if (request !== energyRequest) return;
    energyBuckets = [];
    empty("energy-chart", "energy-detail", "Energy history could not be loaded.");
    byId("energy-table").hidden = true;
    for (const id of ["latest-w", "average-w", "low-w", "peak-w", "total-kwh"]) text(id, "—");
    text("coverage", "");
  }
}

energyMeasure?.addEventListener("change", drawEnergyChart);
for (const filter of energyFilters) filter.addEventListener("change", saveEnergyFilters);
window.addEventListener("popstate", () => {
  const previous = energyParameters().toString();
  restoreEnergyFilters();
  if (energyParameters().toString() !== previous) refreshEnergy();
});
byId("metric").addEventListener("change", drawHistory);
const loopback = ["localhost", "127.0.0.1", "[::1]"].includes(window.location.hostname);
byId("service-access-note").hidden = loopback;
if (loopback) {
  for (const link of document.querySelectorAll(".service[data-port]")) {
    link.href = `http://localhost:${link.dataset.port}/`;
    link.removeAttribute("aria-disabled");
  }
}
refreshHost();
restoreEnergyFilters();
refreshEnergy();
setInterval(() => {
  refreshHost();
  refreshEnergy({ preserveChartFocus: true });
}, 60_000);
