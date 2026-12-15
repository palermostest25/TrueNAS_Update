"use strict";

/* ------------------------------------------------------------------ utils */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

async function api(path, { method = "GET", body } = {}) {
  const res = await fetch(path, {
    method,
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
    credentials: "same-origin",
  });
  if (res.status === 401 && path !== "/api/login") {
    location.href = "/login";
    throw new Error("Not signed in");
  }
  let data = null;
  try { data = await res.json(); } catch { /* empty body */ }
  if (!res.ok) throw new Error((data && data.detail) || `Request failed (${res.status})`);
  return data;
}

function toast(title, { sub = "", kind = "" } = {}) {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.innerHTML = `<span class="t-dot"></span><div><div>${esc(title)}</div>${sub ? `<div class="t-sub">${esc(sub)}</div>` : ""}</div>`;
  $("#toasts").appendChild(el);
  setTimeout(() => { el.style.transition = "opacity .2s"; el.style.opacity = "0"; setTimeout(() => el.remove(), 220); }, kind === "error" ? 7000 : 4000);
}

const plural = (n, word, many = word + "s") => `${n} ${n === 1 ? word : many}`;

function relative(ts) {
  if (!ts) return "";
  const diff = ts * 1000 - Date.now();
  const abs = Math.abs(diff) / 1000;
  const fmt = (n, unit) => {
    n = Math.round(n);
    const s = `${n} ${unit}${n === 1 ? "" : "s"}`;
    return diff > 0 ? `in ${s}` : `${s} ago`;
  };
  if (abs < 45) return diff > 0 ? "in a moment" : "just now";
  if (abs < 3600) return fmt(abs / 60, "minute");
  if (abs < 86400) {
    const h = Math.floor(abs / 3600), m = Math.round((abs % 3600) / 60);
    if (diff > 0 && h < 12 && m) return `in ${h}h ${m}m`;
    return fmt(abs / 3600, "hour");
  }
  return fmt(abs / 86400, "day");
}

function duration(start, end) {
  if (!start) return "";
  const s = Math.max(0, Math.round((end || Date.now() / 1000) - start));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${s % 60}s`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}

const dateKey = (date, tz) =>
  new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(date);

function scheduleLabel(ts, tz) {
  const date = new Date(ts * 1000);
  let time;
  try { time = new Intl.DateTimeFormat(undefined, { timeZone: tz, hour: "numeric", minute: "2-digit" }).format(date); }
  catch { tz = undefined; time = date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); }
  const today = dateKey(new Date(), tz);
  const tomorrow = dateKey(new Date(Date.now() + 86400000), tz);
  const day = dateKey(date, tz);
  const hour = Number(new Intl.DateTimeFormat("en-GB", { timeZone: tz, hour: "numeric", hourCycle: "h23" }).format(date));
  if (day === today) return `${hour >= 17 ? "Tonight" : "Today"} at ${time}`;
  if (day === tomorrow) return `${hour < 6 ? "Tonight" : "Tomorrow"} at ${time}`;
  return `${new Intl.DateTimeFormat(undefined, { timeZone: tz, weekday: "long" }).format(date)} at ${time}`;
}

const clock = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
const when = (ts) => {
  const d = new Date(ts * 1000);
  const sameDay = d.toDateString() === new Date().toDateString();
  return sameDay
    ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleDateString([], { month: "short", day: "numeric" }) + ", " + d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
};

const ICON = {
  check: '<svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="m2.5 6.2 2.3 2.3 4.7-5"/></svg>',
  x: '<svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="m3.2 3.2 5.6 5.6M8.8 3.2 3.2 8.8"/></svg>',
  bang: '<svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M6 2.8v4M6 9.2v.1"/></svg>',
  dash: '<svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M3 6h6"/></svg>',
  chev: '<svg class="chev" width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="m6 3.5 4.5 4.5L6 12.5"/></svg>',
  eye: '<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M1.5 8S4 3.5 8 3.5 14.5 8 14.5 8 12 12.5 8 12.5 1.5 8 1.5 8Z"/><circle cx="8" cy="8" r="2"/></svg>',
  eyeOff: '<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"><path d="M2 2l12 12M6.6 3.7A6.8 6.8 0 0 1 8 3.5c4 0 6.5 4.5 6.5 4.5a11 11 0 0 1-1.9 2.4M4.3 5A11 11 0 0 0 1.5 8S4 12.5 8 12.5c1 0 1.9-.3 2.7-.7M6.6 6.6a2 2 0 0 0 2.8 2.8"/></svg>',
};

const STATUS_ICON = { success: ICON.check, failed: ICON.x, partial: ICON.bang, cancelled: ICON.dash };
const RESULT_BADGE = {
  updated: ["ok", "Updated"],
  upgraded: ["ok", "Upgraded"],
  unchanged: ["", "Up to date"],
  skipped: ["", "Skipped"],
  failed: ["danger", "Failed"],
};

/* ------------------------------------------------------------------ state */
const S = {
  state: null,
  apps: null,
  appsKey: "",
  filter: "all",
  query: "",
  history: [],
  historyKey: "",
  open: new Set(),
  details: {},
  console: { id: null, next: 0 },
  settings: null,
  pending: new Set(), // app names with a just-submitted request
};

/* ----------------------------------------------------------------- router */
function route() {
  const [view, query] = (location.hash || "#apps").slice(1).split("?", 2);
  const name = ["apps", "activity", "lifecycle", "settings"].includes(view) ? view : "apps";
  for (const tab of $$(".tab")) tab.setAttribute("aria-current", tab.dataset.view === name ? "page" : "false");
  for (const section of $$(".view")) section.hidden = section.id !== `view-${name}`;
  if (name === "settings" && !S.settings) loadSettings();
  if (name === "activity") { loadHistory(); syncConsole(); }
  if (name === "lifecycle") {
    lifecycleQuery = new URLSearchParams(query);
    $("#lifecycleApp").value = lifecycleQuery.get("app") || "";
    $("#lifecycleLevel").value = "";
    loadLifecycle();
  }
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", route);

/* ----------------------------------------------------------------- polling */
let pollTimer = null;
let lastCurrentId = null;

async function poll() {
  clearTimeout(pollTimer);
  try {
    const state = await api("/api/state");
    const prev = S.state;
    S.state = state;
    const currentId = state.current?.id || null;
    if (lastCurrentId && lastCurrentId !== currentId) jobFinished(lastCurrentId);
    lastCurrentId = currentId;
    if (prev && prev.configured !== state.configured) loadApps();
    renderOverview();
    renderJobbar();
    renderAppRows();
    renderCurrent();
    renderSelfUpdate();
    const lastChanged = state.last?.id !== prev?.last?.id || state.last?.status !== prev?.last?.status;
    if (lastChanged && state.last?.id && state.last.id === prev?.last?.id && S.open.has(state.last.id)) {
      const id = state.last.id;
      api(`/api/jobs/${id}`).then((detail) => {
        S.details[id] = detail;
        S.historyKey = "";
        renderHistory();
      }).catch(() => {});
    }
    if (!$("#view-activity").hidden && (lastChanged || state.queue.length !== prev?.queue?.length)) loadHistory();
    if (prev?.version && state.version !== prev.version) {
      toast("Updated to the new build", { kind: "ok", sub: "Reload to use the updated dashboard." });
    }
    syncConsole();
  } catch (err) {
    setConn("error", "Updater unreachable", err.message);
  }
  const busy = S.state && (S.state.current || S.state.queue.length);
  pollTimer = setTimeout(poll, busy ? 1200 : 8000);
}

async function jobFinished(id) {
  try {
    const job = await api(`/api/jobs/${id}`);
    const counts = job.counts || {};
    const changed = (counts.updated || 0) + (counts.upgraded || 0);
    if (job.kind === "self" && job.status === "success") {
      toast("Updater image checked", { kind: "ok", sub: job.results[job.app]?.detail });
    } else if (job.status === "success") {
      toast(`${job.title} finished`, { kind: "ok", sub: job.kind === "all" ? (changed ? `${plural(changed, "app")} updated` : "Everything was up to date") : "" });
    } else if (job.status === "cancelled") {
      toast(`${job.title} cancelled`);
    } else {
      toast(`${job.title} ${job.status === "partial" ? "finished with errors" : "failed"}`, { kind: "error", sub: job.error || `${counts.failed || 0} failed` });
    }
  } catch { /* ignore */ }
  loadApps();
  loadHistory();
}

/* ----------------------------------------------------------------- header */
function setConn(kind, text, title = "") {
  const conn = $("#conn");
  conn.className = `conn ${kind}`;
  $("#connText").textContent = text;
  conn.title = title || text;
}

function renderConn() {
  const st = S.state, apps = S.apps;
  if (!st) return;
  if (!st.configured) return setConn("", "Not configured");
  const target = `${st.username}@${st.host}`;
  if (!apps || !apps.fetched) return setConn("", target);
  if (apps.error) return setConn("error", target, apps.error);
  setConn("ok", apps.system ? `${target} · ${apps.system.replace(/^TrueNAS-/, "")}` : target, "Connected");
}

/* --------------------------------------------------------------- overview */
function renderOverview() {
  const st = S.state;
  if (!st) return;
  $("#activityPulse").hidden = !(st.current || st.queue.length);

  if (!st.schedule_enabled) {
    $("#nextRun").textContent = "Off";
    $("#nextRunSub").innerHTML = '<a href="#settings">Turn on in settings</a>';
  } else if (st.next_run) {
    $("#nextRun").textContent = scheduleLabel(st.next_run, st.timezone);
    $("#nextRunSub").textContent = relative(st.next_run);
  } else {
    $("#nextRun").textContent = "No days selected";
    $("#nextRunSub").innerHTML = '<a href="#settings">Pick days in settings</a>';
  }

  const last = st.last_all;
  if (!last) {
    $("#lastRun").textContent = "Never";
    $("#lastRunSub").innerHTML = "&nbsp;";
  } else {
    const label = { success: "Succeeded", partial: "Some failed", failed: "Failed", cancelled: "Cancelled" }[last.status] || "Running";
    $("#lastRun").textContent = label;
    const c = last.counts || {};
    const changed = (c.updated || 0) + (c.upgraded || 0);
    const bits = [relative(last.finished || last.started || last.created)];
    if (last.status !== "cancelled") bits.push(changed ? `${changed} updated` : "no changes");
    if (c.failed) bits.push(`${c.failed} failed`);
    $("#lastRunSub").textContent = bits.join(" · ");
  }

  const apps = S.apps?.apps;
  if (!apps || !st.configured) {
    $("#updateCount").textContent = "—";
    $("#updateCountSub").innerHTML = "&nbsp;";
  } else {
    const ups = apps.filter((a) => a.upgrade_available).length;
    const imgs = apps.filter((a) => a.image_updates_available && !a.upgrade_available).length;
    $("#updateCount").textContent = ups + imgs ? plural(ups + imgs, "app") : "None";
    const bits = [];
    if (ups) bits.push(`${ups} new ${ups === 1 ? "version" : "versions"}`);
    if (imgs) bits.push(`${imgs} new ${imgs === 1 ? "image" : "images"}`);
    $("#updateCountSub").textContent = bits.join(" · ") || `${plural(apps.length, "app")} checked`;
  }

  const busyAll = st.current?.kind === "all" || st.queue.some((j) => j.kind === "all");
  const runBtn = $("#runAll");
  runBtn.disabled = !st.configured || busyAll;
  runBtn.lastChild.textContent = busyAll ? " Updating…" : " Update all now";
}

function jobLine(job) {
  if (!job) return "";
  if (job.kind === "all") {
    if (!job.total) return "Preparing…";
    return job.current ? `${job.current} · ${job.step} of ${job.total}` : `${job.step} of ${job.total}`;
  }
  return job.progress?.text || "Working…";
}

function setProgress(el, job) {
  const bar = el.firstElementChild;
  let pct = null;
  if (job.kind === "all" && job.total) {
    const inner = job.progress?.percent != null ? job.progress.percent / 100 : 0;
    pct = ((job.step - 1 + inner) / job.total) * 100;
  } else if (job.progress?.percent != null) {
    pct = job.progress.percent;
  }
  el.classList.toggle("indeterminate", pct == null);
  bar.style.width = pct == null ? "" : `${Math.max(2, Math.min(100, pct))}%`;
}

function renderJobbar() {
  const job = S.state?.current;
  const bar = $("#jobbar");
  bar.hidden = !job;
  if (!job) return;
  $("#jobbarTitle").textContent = job.title;
  const queued = S.state.queue.length ? ` · ${S.state.queue.length} queued` : "";
  $("#jobbarSub").textContent = jobLine(job) + queued;
  setProgress($("#jobbarProgress"), job);
  $("#jobbarCancel").hidden = job.kind !== "all";
  $("#jobbarCancel").onclick = () => cancelJob(job.id);
}

/* -------------------------------------------------------------------- apps */
async function loadApps(refresh = false) {
  if (!S.apps) renderSkeleton();
  const btns = $$('[data-action="refresh"]');
  btns.forEach((b) => (b.disabled = true));
  try {
    S.apps = await api(`/api/apps${refresh ? "?refresh=1" : ""}`);
  } catch (err) {
    S.apps = { apps: S.apps?.apps || [], error: err.message, fetched: Date.now() / 1000, configured: true };
  } finally {
    btns.forEach((b) => (b.disabled = false));
  }
  S.appsKey = "";
  renderAppRows();
  renderOverview();
  renderConn();
}

function renderSkeleton() {
  $("#appRows").innerHTML = Array.from({ length: 5 }, () =>
    `<div class="skeleton-row"><div class="sk" style="width:34px;height:34px;border-radius:8px"></div><div style="flex:1;display:flex;flex-direction:column;gap:6px"><div class="sk" style="width:140px;height:12px"></div><div class="sk" style="width:90px;height:10px"></div></div></div>`
  ).join("");
}

function appMatches(app) {
  const q = S.query.trim().toLowerCase();
  const haystack = [app.name, app.title, ...(app.images || [])].join(" ").toLowerCase();
  if (q && !haystack.includes(q)) return false;
  if (S.filter === "updates") return app.upgrade_available || app.image_updates_available;
  if (S.filter === "running") return app.state === "RUNNING";
  if (S.filter === "stopped") return app.state !== "RUNNING";
  return true;
}

function appActivity(name) {
  const st = S.state;
  if (!st) return null;
  const cur = st.current;
  if (cur && (cur.app === name || (cur.kind === "all" && cur.current === name))) {
    return { label: cur.kind === "upgrade" ? "Upgrading…" : "Updating…", running: true };
  }
  if (st.queue.some((j) => j.app === name)) return { label: "Queued", running: false };
  if (S.pending.has(name)) return { label: "Starting…", running: true };
  return null;
}

function renderAppRows() {
  const data = S.apps;
  const st = S.state;
  const configured = st ? st.configured : data?.configured;

  $("#setupBanner").hidden = configured !== false;
  const err = data?.error && configured;
  $("#errorBanner").hidden = !err;
  if (err) {
    $("#errorTitle").textContent = data.error;
    $("#errorHint").textContent = data.hint || "Check the connection settings.";
  }
  $("#fetchedAt").textContent = data?.fetched && !data.error ? `Checked ${relative(data.fetched)}` : "";

  if (!data) return;
  const apps = data.apps || [];
  const counts = {
    all: apps.length,
    updates: apps.filter((a) => a.upgrade_available || a.image_updates_available).length,
    running: apps.filter((a) => a.state === "RUNNING").length,
    stopped: apps.filter((a) => a.state !== "RUNNING").length,
  };
  for (const el of $$("[data-count]")) el.textContent = counts[el.dataset.count] || "";

  const visible = apps.filter(appMatches);
  const key = JSON.stringify([visible, S.filter, S.query, configured, apps.length, [...openPorts],
    visible.map((a) => appActivity(a.name)), st?.configured]);
  if (key === S.appsKey) return;
  S.appsKey = key;

  const rows = $("#appRows");
  if (!configured) {
    rows.innerHTML = `<div class="empty"><div class="empty-title">No connection yet</div>Your apps will appear here once TrueNAS is connected.</div>`;
    return;
  }
  if (!apps.length) {
    rows.innerHTML = data.error
      ? `<div class="empty"><div class="empty-title">Couldn’t load apps</div>${esc(data.error)}</div>`
      : `<div class="empty"><div class="empty-title">No apps installed</div>Apps installed in TrueNAS will show up here.</div>`;
    return;
  }
  if (!visible.length) {
    rows.innerHTML = `<div class="empty"><div class="empty-title">No matching apps</div>Try a different search or filter.</div>`;
    return;
  }
  // Show the app's own name when its catalog title isn't unique (e.g. two Jellyfins).
  const titles = {};
  for (const a of apps) titles[a.title] = (titles[a.title] || 0) + 1;
  rows.innerHTML = visible.map((a) => appRow(a, titles[a.title] > 1 ? a.name : a.title || a.name)).join("");
}

const shortImage = (image) =>
  String(image).replace(/^(?:index\.)?docker\.io\//, "").replace(/^library\//, "");

const PORTS_SHOWN = 4;
const openPorts = new Set();

function tagChips(app) {
  const tags = app.image_tags || [];
  const many = tags.length > 1;
  return tags.slice(0, 3).map((t) => {
    const text = t.kind === "digest" ? `${t.repo} @${t.digest.slice(7, 15)}` : many ? `${t.repo}:${t.tag}` : t.tag;
    const why = t.pinned
      ? `Pinned to ${t.kind === "digest" ? "an exact digest" : "version " + t.tag}: updates only when you change the tag.`
      : t.kind === "none" ? "No tag set (uses latest): follows new releases." : `“${t.tag}” follows new releases.`;
    const edit = app.custom_app && !app.is_self;
    const tip = `${t.image}\n${why}${edit ? "\nClick to change the tag." : ""}`;
    const cls = `tag ${t.pinned ? "pinned" : "floating"}${app.custom_app ? " custom" : ""}`;
    const label = `${t.pinned ? "Pinned " : ""}${esc(text)}`;
    return edit
      ? `<button type="button" class="${cls}" data-tag="${esc(app.name)}" data-image="${esc(t.image)}" title="${esc(tip)}">${label}</button>`
      : `<span class="${cls}" title="${esc(tip)}">${label}</span>`;
  }).join("");
}

function portLinks(app) {
  const chips = tagChips(app);
  const ports = app.state === "RUNNING" ? app.ports || [] : [];
  if (!ports.length && !chips) return "";
  const host = location.hostname;
  const link = (p) => {
    const url = `${p.scheme}://${host}:${p.port}${p.path || ""}`;
    const tip = `${p.label ? p.label + " · " : ""}${url}`;
    return `<a class="port${p.web ? " web" : ""}" href="${esc(url)}" target="_blank" rel="noopener noreferrer" title="${esc(tip)}">${p.web ? "Open " : ""}:${p.port}</a>`;
  };
  const open = openPorts.has(app.name);
  const shown = open ? ports : ports.slice(0, PORTS_SHOWN);
  const more = ports.length - shown.length;
  const toggle = more > 0
    ? `<button type="button" class="port more" data-ports="${esc(app.name)}">+${more}</button>`
    : open && ports.length > PORTS_SHOWN ? `<button type="button" class="port more" data-ports="${esc(app.name)}">less</button>` : "";
  return `<div class="app-ports">${chips}${shown.map(link).join("")}${toggle}</div>`;
}

function appRow(app, label) {
  const initial = esc(label.charAt(0).toUpperCase());
  const icon = app.icon && !app.generic
    ? `<img class="app-icon" src="${esc(app.icon)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.outerHTML='<div class=&quot;app-icon&quot;>${initial}</div>'">`
    : `<div class="app-icon">${initial}</div>`;

  const meta = [];
  if (label.toLowerCase() !== app.name.toLowerCase()) meta.push(app.name);
  const images = app.images || [];
  if (app.generic) {
    // Custom apps: the image is the useful detail, not the placeholder versions.
    if (images.length) meta.push(shortImage(images[0]) + (images.length > 1 ? ` +${images.length - 1}` : ""));
    meta.push("custom");
  } else {
    if (app.app_version) meta.push(app.app_version);
    if (app.version) meta.push(`app ${app.version}`);
  }
  if (app.is_self) meta.push("this updater");
  const imageTitle = images.length ? `${app.name}\n${images.map(shortImage).join("\n")}` : app.name;

  const state = app.state.toLowerCase();
  const stateLabel = state.charAt(0).toUpperCase() + state.slice(1);

  let update = "";
  if (app.upgrade_available) update += `<span class="badge accent" title="New app version in the catalog">Version ${esc(app.latest_version || "available")}</span>`;
  if (app.image_updates_available) update += `<span class="badge accent" title="A newer container image is available">New image</span>`;
  if (!update) update = `<span class="uptodate">Up to date</span>`;

  const activity = appActivity(app.name);
  let actions;
  if (activity) {
    actions = `<span class="working">${activity.running ? '<span class="spinner"></span>' : ""}${esc(activity.label)}</span>`;
  } else {
    const upgrade = app.upgrade_available && !app.custom_app
      ? `<button class="btn sm soft" data-upgrade="${esc(app.name)}" title="Install app version ${esc(app.latest_version)}">Upgrade</button>` : "";
    actions = `${upgrade}<button class="btn sm" data-update="${esc(app.name)}" title="Pull the latest images and redeploy">Update</button>`;
  }

  return `<div class="app-row${app.auto ? "" : " excluded"}">
    <div class="app-id">${icon}<div class="app-text"><div class="app-name" title="${esc(imageTitle)}">${esc(label)}</div><div class="app-meta" title="${esc(imageTitle)}">${esc(meta.join(" · ") || app.name)}</div>${portLinks(app)}</div></div>
    <div class="app-state"><span class="state ${esc(state)}">${esc(stateLabel)}</span></div>
    <div class="app-update">${update}</div>
    <div class="app-auto"><label class="switch" title="${app.auto ? "Included in nightly updates" : "Skipped by nightly updates"}"><input type="checkbox" data-auto="${esc(app.name)}" ${app.auto ? "checked" : ""} aria-label="Nightly updates for ${esc(app.name)}"><span></span></label></div>
    <div class="app-actions">${actions}</div>
  </div>`;
}

function openTagDialog(name, image) {
  const app = (S.apps?.apps || []).find((a) => a.name === name);
  const info = app?.image_tags?.find((t) => t.image === image);
  if (!info) return;
  const dlg = $("#tagDialog");
  dlg.dataset.app = name;
  dlg.dataset.image = image;
  $("#tagApp").textContent = app.title === name ? name : `${app.title} (${name})`;
  $("#tagImage").textContent = info.repo;
  $("#tagStatus").textContent = info.pinned
    ? `Pinned to ${info.kind === "digest" ? info.digest : info.tag}. It only changes when you change this tag.`
    : `Using “${info.tag}”, which follows new releases.`;
  const input = $("#tagInput");
  input.value = info.kind === "digest" ? "" : info.tag;
  $("#tagError").textContent = "";
  dlg.showModal();
  input.select();
}

$("#tagCancel").addEventListener("click", () => $("#tagDialog").close());
$("#tagForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const dlg = $("#tagDialog");
  const btn = $("#tagSave");
  btn.disabled = true;
  try {
    await api(`/api/apps/${encodeURIComponent(dlg.dataset.app)}/tag`, { method: "POST", body: { image: dlg.dataset.image, tag: $("#tagInput").value.trim() } });
    dlg.close();
    toast(`Changing tag for ${dlg.dataset.app}`, { sub: "TrueNAS pulls the new image and redeploys. Follow it in Activity." });
    await poll();
  } catch (err) {
    $("#tagError").textContent = err.message;
  } finally {
    btn.disabled = false;
  }
});

async function submitApp(name, action) {
  S.pending.add(name);
  S.appsKey = "";
  renderAppRows();
  try {
    await api(`/api/apps/${encodeURIComponent(name)}/update`, { method: "POST", body: { action } });
    toast(action === "upgrade" ? `Upgrading ${name}` : `Updating ${name}`, { sub: action === "upgrade" ? "Installing the latest app version" : "Pulling images and redeploying" });
  } catch (err) {
    toast(`Couldn’t start update for ${name}`, { kind: "error", sub: err.message });
  } finally {
    await poll();
    S.pending.delete(name);
    S.appsKey = "";
    renderAppRows();
  }
}

$("#appRows").addEventListener("click", (e) => {
  const tag = e.target.closest("[data-tag]");
  if (tag) return openTagDialog(tag.dataset.tag, tag.dataset.image);
  const more = e.target.closest("[data-ports]");
  if (more) {
    const name = more.dataset.ports;
    openPorts.has(name) ? openPorts.delete(name) : openPorts.add(name);
    S.appsKey = "";
    return renderAppRows();
  }
  const up = e.target.closest("[data-update]");
  if (up) return submitApp(up.dataset.update, "pull");
  const upg = e.target.closest("[data-upgrade]");
  if (upg) return submitApp(upg.dataset.upgrade, "upgrade");
});

$("#appRows").addEventListener("change", async (e) => {
  const input = e.target.closest("[data-auto]");
  if (!input) return;
  const name = input.dataset.auto;
  const auto = input.checked;
  const app = S.apps.apps.find((a) => a.name === name);
  if (app) app.auto = auto;
  input.closest(".app-row").classList.toggle("excluded", !auto);
  try {
    await api(`/api/apps/${encodeURIComponent(name)}/auto`, { method: "PUT", body: { auto } });
  } catch (err) {
    input.checked = !auto;
    if (app) app.auto = !auto;
    toast("Couldn’t save", { kind: "error", sub: err.message });
  }
});

$("#search").addEventListener("input", (e) => { S.query = e.target.value; renderAppRows(); });
$("#filters").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-filter]");
  if (!btn) return;
  S.filter = btn.dataset.filter;
  for (const b of $$("#filters [data-filter]")) b.setAttribute("aria-pressed", String(b === btn));
  renderAppRows();
});
for (const btn of $$('[data-action="refresh"]')) btn.addEventListener("click", () => loadApps(true));

$("#runAll").addEventListener("click", async () => {
  const btn = $("#runAll");
  btn.disabled = true;
  try {
    await api("/api/run", { method: "POST" });
    toast("Updating all apps", { sub: "Follow along in Activity" });
  } catch (err) {
    toast("Couldn’t start", { kind: "error", sub: err.message });
  }
  poll();
});

async function cancelJob(id) {
  try {
    await api(`/api/jobs/${id}/cancel`, { method: "POST" });
    toast("Cancelling", { sub: "Stops after the current step" });
  } catch (err) {
    toast("Couldn’t cancel", { kind: "error", sub: err.message });
  }
  poll();
}

/* --------------------------------------------------------------- activity */
function logLine(entry) {
  return `<div class="line"><span class="ts">${clock(entry.t)}</span><span class="${esc(entry.level)}">${esc(entry.msg)}</span></div>`;
}

function renderCurrent() {
  const job = S.state?.current;
  const card = $("#currentCard");
  card.hidden = !job;
  if (!job) return;
  $("#currentTitle").textContent = job.title;
  const bits = [jobLine(job), `started ${relative(job.started)}`];
  if (S.state.queue.length) bits.push(`${S.state.queue.length} queued`);
  $("#currentSub").textContent = bits.join(" · ");
  setProgress($("#currentProgress"), job);
  $("#currentCancel").hidden = job.kind !== "all";
  $("#currentCancel").onclick = () => cancelJob(job.id);
}

let consoleBusy = false;
async function syncConsole() {
  const job = S.state?.current;
  if (!job || $("#view-activity").hidden || consoleBusy) return;
  const el = $("#currentConsole");
  if (S.console.id !== job.id) {
    S.console = { id: job.id, next: 0 };
    el.innerHTML = "";
  }
  consoleBusy = true;
  try {
    const detail = await api(`/api/jobs/${job.id}?since=${S.console.next}`);
    if (S.console.id !== job.id) return;
    const stick = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
    if (detail.log.length) el.insertAdjacentHTML("beforeend", detail.log.map(logLine).join(""));
    S.console.next = detail.log_next;
    if (!el.children.length) el.innerHTML = '<div class="console-empty">Waiting for output…</div>';
    else el.querySelector(".console-empty")?.remove();
    if (stick) el.scrollTop = el.scrollHeight;
  } catch { /* next poll retries */ } finally {
    consoleBusy = false;
  }
}

async function loadHistory() {
  try {
    const data = await api("/api/jobs");
    S.history = data.jobs;
  } catch { return; }
  renderHistory();
}

function countBadges(counts) {
  const order = ["upgraded", "updated", "failed", "unchanged", "skipped"];
  return order.filter((k) => counts[k]).map((k) => {
    const [kind, label] = RESULT_BADGE[k];
    return `<span class="badge ${kind}">${counts[k]} ${label.toLowerCase()}</span>`;
  }).join("");
}

function renderHistory() {
  const list = $("#historyList");
  const queue = S.state?.queue || [];
  const key = JSON.stringify([S.history, queue.map((j) => j.id)]);
  if (key === S.historyKey) return;
  S.historyKey = key;
  $("#clearHistory").hidden = !S.history.length;

  if (!S.history.length && !queue.length) {
    list.innerHTML = `<div class="empty"><div class="empty-title">No activity yet</div>Runs will appear here — scheduled ones and the ones you start.</div>`;
    return;
  }
  const queued = queue.map((job) => `<div class="job-row"><div class="job-head" style="cursor:default">
      <span class="status-icon queued">${ICON.dash}</span>
      <div style="min-width:0"><div class="job-title">${esc(job.title)}</div><div class="job-sub">Queued</div></div>
      <div class="job-counts"></div><div class="job-time"></div>
      <button class="btn sm ghost" data-cancel="${esc(job.id)}" style="grid-column:span 2">Remove</button>
    </div></div>`).join("");

  list.innerHTML = queued + S.history.map((job) => {
    const open = S.open.has(job.id);
    const trigger = job.trigger === "schedule" ? "Scheduled" : "Manual";
    const sub = [trigger, when(job.started || job.created)];
    if (job.error && job.status !== "success") sub.push(job.error);
    return `<div class="job-row${open ? " open" : ""}" data-job="${esc(job.id)}">
      <button class="job-head" aria-expanded="${open}">
        <span class="status-icon ${esc(job.status)}">${STATUS_ICON[job.status] || ICON.dash}</span>
        <div style="min-width:0"><div class="job-title">${esc(job.title)}</div><div class="job-sub">${esc(sub.join(" · "))}</div></div>
        <div class="job-counts">${job.kind === "all" ? countBadges(job.counts || {}) : ""}</div>
        <div class="job-time">${esc(duration(job.started, job.finished))}</div>
        ${ICON.chev}
      </button>
      <div class="job-body" ${open ? "" : "hidden"}>${open ? renderDetail(S.details[job.id]) : ""}</div>
    </div>`;
  }).join("");
}

function renderDetail(detail) {
  if (!detail) return '<div class="muted">Loading…</div>';
  const results = Object.entries(detail.results || {}).sort(([a], [b]) => a.localeCompare(b));
  const order = { failed: 0, upgraded: 1, updated: 2, unchanged: 3, skipped: 4 };
  results.sort(([, a], [, b]) => (order[a.status] ?? 9) - (order[b.status] ?? 9));
  const table = results.length && (["all", "self"].includes(detail.kind) || detail.status === "failed")
    ? `<table class="results">${results.map(([name, r]) => {
        const [kind, label] = RESULT_BADGE[r.status] || ["", r.status];
        const link = r.status === "failed" ? lifecycleLink(detail, name) : "";
        return `<tr><td>${esc(name)}</td><td><span class="badge ${kind}">${esc(label)}</span></td><td>${esc(r.detail || "")}${link}</td></tr>`;
      }).join("")}</table>`
    : "";
  const log = detail.log.length ? detail.log.map(logLine).join("") : '<div class="console-empty">No output</div>';
  const link = detail.status === "failed" && !results.some(([, result]) => result.status === "failed")
    ? lifecycleLink(detail, detail.app) : "";
  return `${table}${link}<div class="console">${log}</div>`;
}

$("#historyList").addEventListener("click", async (e) => {
  const cancel = e.target.closest("[data-cancel]");
  if (cancel) return cancelJob(cancel.dataset.cancel);
  const head = e.target.closest(".job-head");
  const row = e.target.closest("[data-job]");
  if (!head || !row) return;
  const id = row.dataset.job;
  if (S.open.has(id)) S.open.delete(id); else S.open.add(id);
  S.historyKey = "";
  renderHistory();
  if (S.open.has(id) && !S.details[id]) {
    try { S.details[id] = await api(`/api/jobs/${id}`); } catch (err) { S.details[id] = { log: [{ t: Date.now() / 1000, level: "error", msg: err.message }], results: {} }; }
    S.historyKey = "";
    renderHistory();
  }
});

$("#clearHistory").addEventListener("click", async () => {
  if (!confirm("Clear all activity history?")) return;
  await api("/api/jobs", { method: "DELETE" });
  S.details = {};
  S.open.clear();
  loadHistory();
});

/* -------------------------------------------------------------- lifecycle */
function lifecycleLink(job, app) {
  const params = new URLSearchParams();
  if (app) params.set("app", app);
  if (job.started && job.finished) {
    params.set("after", Math.floor(job.started));
    params.set("before", Math.ceil(job.finished));
  }
  return `<a class="lifecycle-link" href="#lifecycle?${esc(params.toString())}">View lifecycle log</a>`;
}

let lifecycleQuery = new URLSearchParams();
let lifecycleData = null;
let lifecycleRequest = 0;

async function loadLifecycle() {
  const request = ++lifecycleRequest;
  const status = $("#lifecycleStatus");
  const entries = $("#lifecycleEntries");
  const params = new URLSearchParams();
  for (const key of ["after", "before"]) {
    if (lifecycleQuery.has(key)) params.set(key, lifecycleQuery.get(key));
  }
  const clearWindow = $("#clearLifecycleWindow");
  clearWindow.hidden = !params.size;
  const app = $("#lifecycleApp").value.trim();
  clearWindow.href = app ? `#lifecycle?${new URLSearchParams({ app })}` : "#lifecycle";
  lifecycleData = null;
  $("#refreshLifecycle").disabled = true;
  status.textContent = "Reading lifecycle log from TrueNAS…";
  entries.replaceChildren();
  try {
    const data = await api(`/api/lifecycle?${params}`);
    if (request !== lifecycleRequest) return;
    lifecycleData = data;
    renderLifecycle();
  } catch (err) {
    if (request === lifecycleRequest) status.textContent = err.message;
  } finally {
    if (request === lifecycleRequest) $("#refreshLifecycle").disabled = false;
  }
}

function renderLifecycle() {
  if (!lifecycleData) return;
  const app = $("#lifecycleApp").value.trim().toLowerCase();
  const levels = { errors: ["ERROR", "CRITICAL"], warnings: ["WARNING", "WARN"] };
  const level = $("#lifecycleLevel").value;
  const entries = lifecycleData.entries.filter((entry) =>
    (!app || entry.app?.toLowerCase() === app) && (!level || levels[level].includes(entry.level)));
  const range = lifecycleData.timezone ? `Selected run · ${lifecycleData.timezone}` : "NAS local time";
  const limit = lifecycleData.truncated ? " · Showing the last 256 KiB of the current log" : "";
  const count = entries.length ? plural(entries.length, "entry", "entries") : "No matching entries in the current log";
  $("#lifecycleStatus").textContent = `${count} · ${range}${limit}`;
  $("#lifecycleEntries").innerHTML = entries.map((entry) => {
    const kind = levels.errors.includes(entry.level) ? "danger" : levels.warnings.includes(entry.level) ? "warn" : "";
    const raw = entry.raw.replace(/\\r\\n|\\n/g, "\n");
    return `<details class="lifecycle-entry">
      <summary>
        <span class="lifecycle-time">${esc(entry.time || "—")}</span>
        <span><span class="badge ${kind}">${esc(entry.level || "Raw")}</span></span>
        <span class="lifecycle-app">${esc(entry.app || "—")}${entry.action ? ` <code>${esc(entry.action)}</code>` : ""}</span>
        <span class="lifecycle-issue">${esc(entry.summary)}</span>
      </summary>
      <pre class="console lifecycle-raw">${esc(raw)}</pre>
    </details>`;
  }).join("");
}

$("#refreshLifecycle").addEventListener("click", loadLifecycle);
$("#lifecycleApp").addEventListener("input", () => {
  const app = $("#lifecycleApp").value.trim();
  $("#clearLifecycleWindow").href = app ? `#lifecycle?${new URLSearchParams({ app })}` : "#lifecycle";
  renderLifecycle();
});
$("#lifecycleLevel").addEventListener("change", renderLifecycle);

/* --------------------------------------------------------------- settings */
const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const FIELDS = ["host", "port", "username", "password", "schedule_enabled", "schedule_time", "timezone",
  "catalog_upgrades", "refresh_catalog", "include_stopped", "prune_images", "command_timeout",
  "notify_url", "notify_on"];
let original = "";

$("#days").innerHTML = DAY_NAMES.map((d, i) => `<label class="chip"><input type="checkbox" value="${i}"><span>${d}</span></label>`).join("");

function formValues() {
  const form = $("#settingsForm");
  const values = {};
  for (const name of FIELDS) {
    const el = form.elements[name];
    if (!el) continue;
    values[name] = el.type === "checkbox" ? el.checked : el.type === "number" ? Number(el.value) : el.value;
  }
  values.schedule_days = $$("#days input").filter((i) => i.checked).map((i) => Number(i.value));
  values.redeploy_mode = $("#redeployMode [aria-pressed='true']")?.dataset.value || "smart";
  return values;
}

function fillForm(s) {
  const form = $("#settingsForm");
  for (const name of FIELDS) {
    const el = form.elements[name];
    if (!el) continue;
    if (el.type === "checkbox") el.checked = !!s[name];
    else if (name === "password") el.value = "";
    else el.value = s[name] ?? "";
    const locked = (s.locked || []).includes(name);
    el.disabled = locked;
    el.closest(".field")?.querySelector(".lock-note")?.remove();
    if (locked) {
      const note = document.createElement("div");
      note.className = "lock-note";
      note.textContent = "Set by environment variable";
      el.closest(".field").firstElementChild.appendChild(note);
    }
  }
  form.elements.password.placeholder = s.password_set ? "Saved — leave blank to keep" : "Admin password";
  for (const i of $$("#days input")) i.checked = s.schedule_days.includes(Number(i.value));
  for (const b of $$("#redeployMode button")) b.setAttribute("aria-pressed", String(b.dataset.value === s.redeploy_mode));
  $("#tzHelp").textContent = `In ${s.effective_timezone}.`;
  $("#tzlist").innerHTML = (s.timezones || []).map((tz) => `<option value="${esc(tz)}">`).join("");

  const pwEnv = s.web_password_env;
  $("#webPassword").hidden = pwEnv;
  $("#webPwSave").hidden = pwEnv;
  $("#webPwSave").textContent = s.web_password_set ? "Change" : "Set";
  $("#webPwRemove").hidden = pwEnv || !s.web_password_set;
  $("#webPwHelp").textContent = pwEnv
    ? "Set by the WEB_PASSWORD environment variable."
    : s.web_password_set ? "This page is password protected." : "Require a password to open this page.";
  $("#logoutField").hidden = !s.web_password_set;
  renderSelfUpdate();
  original = JSON.stringify(formValues());
  updateDirty();
}

async function loadSettings() {
  try {
    S.settings = await api("/api/settings");
    fillForm(S.settings);
  } catch (err) {
    toast("Couldn’t load settings", { kind: "error", sub: err.message });
  }
}

function updateDirty() {
  const dirty = original && JSON.stringify(formValues()) !== original;
  $("#savebar").classList.toggle("show", !!dirty);
}

let submittingSelfUpdate = false;

function renderSelfUpdate() {
  const state = S.state;
  const version = state?.version || "";
  $("#versionNote").textContent = /^[0-9a-f]{40}$/.test(version) ? version.slice(0, 7) : version;
  const button = $("#updateSelf");
  const busy = state?.current || state?.queue.length;
  button.disabled = submittingSelfUpdate || !state?.configured || !!busy;
  button.title = busy ? "Wait for the current update runs to finish." : "";
}

$("#updateSelf").addEventListener("click", async () => {
  submittingSelfUpdate = true;
  renderSelfUpdate();
  try {
    await api("/api/self-update", { method: "POST" });
    location.hash = "#activity";
    toast("Checking the updater image", { sub: "Follow the update in Activity." });
  } catch (err) {
    toast("Couldn’t start the updater update", { kind: "error", sub: err.message });
  } finally {
    submittingSelfUpdate = false;
    await poll();
  }
});

$("#settingsForm").addEventListener("input", updateDirty);
$("#settingsForm").addEventListener("change", updateDirty);
$("#settingsForm").addEventListener("submit", (e) => { e.preventDefault(); save(); });
$("#redeployMode").addEventListener("click", (e) => {
  const btn = e.target.closest("button");
  if (!btn) return;
  for (const b of $$("#redeployMode button")) b.setAttribute("aria-pressed", String(b === btn));
  updateDirty();
});
$(".pw-toggle").addEventListener("click", (e) => {
  const input = $("#settingsForm").elements.password;
  const show = input.type === "password";
  input.type = show ? "text" : "password";
  e.currentTarget.innerHTML = show ? ICON.eyeOff : ICON.eye;
  e.currentTarget.setAttribute("aria-label", show ? "Hide password" : "Show password");
});

async function save() {
  const btn = $("#save");
  btn.disabled = true;
  try {
    const values = formValues();
    for (const name of S.settings.locked || []) delete values[name];
    const saved = await api("/api/settings", { method: "PUT", body: values });
    S.settings = { ...S.settings, ...saved };
    fillForm(S.settings);
    toast("Settings saved", { kind: "ok" });
    await poll();
    loadApps(true);
  } catch (err) {
    toast("Couldn’t save", { kind: "error", sub: err.message });
  } finally {
    btn.disabled = false;
  }
}
$("#save").addEventListener("click", save);
$("#discard").addEventListener("click", () => fillForm(S.settings));

function showResult(el, ok, title, hint = "") {
  el.hidden = false;
  el.className = `inline-result ${ok ? "ok" : "error"}`;
  el.innerHTML = `<span>${ok ? ICON.check : ICON.x}</span><div><div>${esc(title)}</div>${hint ? `<div class="hint">${esc(hint)}</div>` : ""}</div>`;
}

$("#testConnection").addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  const values = formValues();
  btn.disabled = true;
  btn.innerHTML = '<span class="spinner"></span> Testing…';
  $("#testResult").hidden = true;
  try {
    const r = await api("/api/settings/test", { method: "POST", body: { host: values.host, port: values.port, username: values.username, password: values.password } });
    if (r.ok) showResult($("#testResult"), true, `Connected to ${r.version || "TrueNAS"}`, `${plural(r.apps, "app")} found · ${r.sudo ? "sudo works" : "running as root"}`);
    else showResult($("#testResult"), false, r.error, r.hint);
  } catch (err) {
    showResult($("#testResult"), false, err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "Test connection";
  }
});

$("#testNotify").addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  btn.disabled = true;
  try {
    const r = await api("/api/settings/test-notification", { method: "POST", body: { url: formValues().notify_url } });
    showResult($("#notifyResult"), r.ok, r.ok ? "Test notification sent" : r.error);
  } catch (err) {
    showResult($("#notifyResult"), false, err.message);
  } finally {
    btn.disabled = false;
  }
});

$("#webPwSave").addEventListener("click", async () => {
  const pw = $("#webPassword").value;
  if (pw.length < 6) return toast("Use at least 6 characters", { kind: "error" });
  try {
    const s = await api("/api/settings/web-password", { method: "POST", body: { password: pw } });
    $("#webPassword").value = "";
    S.settings = { ...S.settings, ...s };
    fillForm(S.settings);
    toast("Dashboard password set", { kind: "ok" });
  } catch (err) {
    toast("Couldn’t set password", { kind: "error", sub: err.message });
  }
});

$("#webPwRemove").addEventListener("click", async () => {
  if (!confirm("Remove the dashboard password? Anyone on your network will be able to open this page.")) return;
  try {
    const s = await api("/api/settings/web-password", { method: "POST", body: { password: "" } });
    S.settings = { ...S.settings, ...s };
    fillForm(S.settings);
    toast("Dashboard password removed");
  } catch (err) {
    toast("Couldn’t remove password", { kind: "error", sub: err.message });
  }
});

$("#forgetKey").addEventListener("click", async () => {
  await api("/api/settings/forget-host-key", { method: "POST" });
  toast("Host key forgotten", { sub: "The next connection will save the new key" });
});

$("#logout").addEventListener("click", async () => {
  await api("/api/logout", { method: "POST" });
  location.href = "/login";
});

window.addEventListener("beforeunload", (e) => {
  if ($("#savebar").classList.contains("show")) { e.preventDefault(); e.returnValue = ""; }
});

/* ------------------------------------------------------------------- boot */
route();
poll().then(() => loadApps());
setInterval(() => { if (!document.hidden) loadApps(); }, 120000);
setInterval(() => { renderOverview(); if (S.apps) $("#fetchedAt").textContent = S.apps.fetched && !S.apps.error ? `Checked ${relative(S.apps.fetched)}` : ""; }, 30000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
