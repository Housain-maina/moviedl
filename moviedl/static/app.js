"use strict";
const TOKEN = new URLSearchParams(location.search).get("token") || "";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

async function api(path, opts = {}) {
  const r = await fetch(path, {
    ...opts,
    headers: {"Content-Type": "application/json", ...(TOKEN ? {"X-Token": TOKEN} : {}), ...(opts.headers || {})},
    body: opts.body && typeof opts.body !== "string" ? JSON.stringify(opts.body) : opts.body,
  });
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  return r.json();
}

// ------------------------------------------------------------------ tabs
function showTab(name) {
  $$("nav button").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
  $$(".tab").forEach(t => t.classList.toggle("active", t.id === "tab-" + name));
  if (name === "sites") loadSites();
  if (name === "recipes") loadRecipes();
  if (name === "settings") loadSettings();
  try { localStorage.setItem("tab", name); } catch {}
}
$$("nav button").forEach(b => b.onclick = () => showTab(b.dataset.tab));
document.addEventListener("click", e => { const g = e.target.closest("[data-goto]"); if (g) { e.preventDefault(); showTab(g.dataset.goto); } });

// ------------------------------------------------------------------ jobs
const jobs = new Map();
const fmtBytes = b => b == null ? "?" : b > 1e9 ? (b / 1e9).toFixed(2) + " GB" : (b / 1e6).toFixed(1) + " MB";
const ACTIVE = new Set(["queued", "resolving", "learning", "waiting", "downloading"]);

function jobEl(job) {
  let el = document.getElementById("job-" + job.id);
  if (!el) {
    el = $("#job-tpl").content.firstElementChild.cloneNode(true);
    el.id = "job-" + job.id;
    $(".act-log", el).onclick = async () => {
      const pre = $(".log", el);
      pre.classList.toggle("hidden");
      if (!pre.dataset.loaded) {
        const full = await api(`/api/jobs/${job.id}`);
        pre.textContent = full.log.join("\n");
        pre.dataset.loaded = "1";
        pre.scrollTop = pre.scrollHeight;
      }
    };
    $(".act-cancel", el).onclick = () => api(`/api/jobs/${job.id}/cancel`, {method: "POST"});
    $(".act-remove", el).onclick = () => api(`/api/jobs/${job.id}`, {method: "DELETE"});
    $("#jobs").prepend(el);
  }
  return el;
}

function renderJob(job) {
  jobs.set(job.id, {...(jobs.get(job.id) || {}), ...job});
  job = jobs.get(job.id);
  const el = jobEl(job);
  $(".job-title", el).textContent = job.input;
  $(".job-msg", el).textContent = job.message + (job.files && job.files.length > 1 ? "" : job.file ? "  →  " + job.file : "");
  const badge = $(".badge", el);
  badge.textContent = job.status.replace("_", " ");
  badge.className = "badge " + job.status;
  $(".act-cancel", el).classList.toggle("hidden", !ACTIVE.has(job.status));
  renderQuestion(job, el);
  renderProgress(job);
  $("#no-jobs").classList.toggle("hidden", jobs.size > 0);
}

// ------------------------------------------------------------------ episode picker
function renderQuestion(job, el) {
  const box = $(".question", el), q = job.status === "waiting" ? job.question : null;
  if (!q) { box.classList.add("hidden"); box.innerHTML = ""; delete box.dataset.key; return; }
  const key = q.url + "|" + q.episodes.length;
  box.classList.remove("hidden");
  if (box.dataset.key === key) return;  // don't wipe the user's ticks on every update
  box.dataset.key = key;
  const want = new Set((q.requested ? parseNums(q.requested) : []));
  const epLabel = e => (e.season ? `S${String(e.season).padStart(2, "0")}` : "") + `E${String(e.number).padStart(2, "0")}`;
  box.innerHTML = `
    <h3>📺 ${esc(q.title)}${q.season ? ` · Season ${q.season}` : ""} - which episodes?</h3>
    ${q.note ? `<div class="note">${esc(q.note)}</div>` : ""}
    ${q.seasons.length ? `<div class="q-seasons"><span class="hint">Season:</span>${q.seasons.map(o =>
        `<button type="button" class="ghost ${o.current ? "current" : ""}" data-season="${esc(o.url)}" title="${esc(o.label)}">${o.season ? "S" + String(o.season).padStart(2, "0") : esc(o.label.slice(0, 24))}</button>`).join("")}</div>` : ""}
    <div class="q-eps">${q.episodes.map(e => `<label title="${esc(e.label)}"><input type="checkbox" value="${e.number}" ${want.has(e.number) ? "checked" : ""}> ${epLabel(e)}</label>`).join("")}</div>
    <div class="q-actions">
      <button type="button" class="ghost" data-all>Select all</button><button type="button" class="ghost" data-none>None</button>
      <input placeholder="or type e.g. 1-3, 5" data-typed>
      <button type="button" class="primary" data-go>Download selected</button>
      <button type="button" data-everything>Download all ${q.episodes.length}</button>
    </div>`;
  const boxes = () => $$("input[type=checkbox]", box);
  const sync = () => { const n = boxes().filter(b => b.checked).length; $("[data-go]", box).textContent = n ? `Download ${n} selected` : "Download selected"; };
  boxes().forEach(b => b.onchange = sync); sync();
  $("[data-all]", box).onclick = () => { boxes().forEach(b => b.checked = true); sync(); };
  $("[data-none]", box).onclick = () => { boxes().forEach(b => b.checked = false); sync(); };
  $("[data-typed]", box).oninput = e => { const s = new Set(parseNums(e.target.value)); boxes().forEach(b => b.checked = s.has(+b.value)); sync(); };
  const send = async body => { try { await api(`/api/jobs/${job.id}/answer`, {method: "POST", body}); } catch (err) { alert(err.message); } };
  $("[data-go]", box).onclick = () => { const eps = boxes().filter(b => b.checked).map(b => +b.value); if (!eps.length) return alert("Tick at least one episode"); send({episodes: eps}); };
  $("[data-everything]", box).onclick = () => send({all: true});
  $$("[data-season]", box).forEach(b => b.onclick = () => { if (!b.classList.contains("current")) send({season_url: b.dataset.season}); });
}
function parseNums(s) {
  const out = [];
  String(s).split(/[,\s]+/).forEach(p => { const m = p.match(/^(\d+)(?:-(\d+))?$/); if (m) { const a = +m[1], b = +(m[2] || m[1]); for (let i = a; i <= b && i - a < 500; i++) out.push(i); } });
  return out;
}

function renderProgress(job) {
  const el = jobEl(job), bar = $(".bar", el);
  const active = ACTIVE.has(job.status);
  bar.classList.toggle("hidden", (!active && job.status !== "done") || job.status === "waiting");
  const pct = job.total_bytes ? Math.min(100, job.done_bytes / job.total_bytes * 100) : (job.status === "done" ? 100 : 0);
  bar.classList.toggle("indeterminate", active && !job.total_bytes);
  bar.firstElementChild.style.width = pct + "%";
  $(".job-stats", el).textContent = job.status === "downloading" && job.done_bytes
    ? `${fmtBytes(job.done_bytes)} / ${fmtBytes(job.total_bytes)}${job.total_bytes ? ` (${pct.toFixed(1)}%)` : ""} · ${(job.speed / 1e6).toFixed(2)} MB/s`
    : (job.learned ? "🧠 learned this site with AI" : "");
}

function connect() {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/events${TOKEN ? "?token=" + encodeURIComponent(TOKEN) : ""}`);
  ws.onmessage = m => {
    const ev = JSON.parse(m.data);
    if (ev.type === "job") renderJob(ev.job);
    else if (ev.type === "progress") {
      const j = jobs.get(ev.job_id);
      if (j) { Object.assign(j, {done_bytes: ev.done, total_bytes: ev.total, speed: ev.speed}); renderProgress(j); }
    } else if (ev.type === "log") {
      const el = document.getElementById("job-" + ev.job_id);
      if (el) {
        const pre = $(".log", el);
        if (pre.dataset.loaded) {
          const stick = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 20;
          pre.textContent += "\n" + ev.line;
          if (stick) pre.scrollTop = pre.scrollHeight;
        }
        if (!pre.dataset.loaded || pre.classList.contains("hidden")) $(".job-stats", el).textContent = ev.line.slice(9, 170);
      }
    } else if (ev.type === "removed") {
      jobs.delete(ev.job_id);
      document.getElementById("job-" + ev.job_id)?.remove();
      $("#no-jobs").classList.toggle("hidden", jobs.size > 0);
    }
  };
  ws.onclose = () => setTimeout(connect, 1500);
}

$("#get-form").onsubmit = async e => {
  e.preventDefault();
  const input = $("#get-input").value.trim();
  if (!input) return;
  try {
    renderJob(await api("/api/jobs", {method: "POST", body: {input, site: $("#get-site").value}}));
    $("#get-input").value = "";
  } catch (err) { alert(err.message); }
};

// ------------------------------------------------------------------ sites
async function loadSites() {
  const sites = await api("/api/catalog");
  $("#sites").innerHTML = sites.map((s, i) => `
    <li><span><span class="url">${esc(s.url)}</span>
      ${s.learned ? `<span class="tag ok">learned v${s.version}</span>` : `<span class="tag">not learned yet</span>`}</span>
      <span>
        <button class="ghost" data-move="${esc(s.domain)}" data-d="-1" ${i === 0 ? "disabled" : ""}>↑</button>
        <button class="ghost" data-move="${esc(s.domain)}" data-d="1" ${i === sites.length - 1 ? "disabled" : ""}>↓</button>
        <button class="ghost danger" data-del="${esc(s.domain)}">Remove</button>
      </span></li>`).join("") || `<li class="empty">No sites yet.</li>`;
  const sel = $("#get-site"), cur = sel.value;
  sel.innerHTML = `<option value="">All sites in catalogue</option>` + sites.map(s => `<option value="${esc(s.url)}">${esc(s.domain)}</option>`).join("");
  sel.value = cur;
}
$("#sites").onclick = async e => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.del) await api(`/api/catalog/${encodeURIComponent(b.dataset.del)}`, {method: "DELETE"});
  if (b.dataset.move) await api("/api/catalog/move", {method: "POST", body: {domain: b.dataset.move, delta: +b.dataset.d}});
  loadSites();
};
$("#site-form").onsubmit = async e => {
  e.preventDefault();
  try { await api("/api/catalog", {method: "POST", body: {url: $("#site-input").value}}); $("#site-input").value = ""; loadSites(); }
  catch (err) { alert(err.message); }
};

// ------------------------------------------------------------------ recipes
const stepLine = s => esc(s.action + " " + Object.entries(s).filter(([k]) => k !== "action").map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(" "));
async function loadRecipes() {
  const rs = await api("/api/recipes");
  $("#no-recipes").classList.toggle("hidden", rs.length > 0);
  $("#recipes").innerHTML = rs.map(r => `
    <div class="recipe" data-domain="${esc(r.domain)}">
      <div class="recipe-head">
        <div><b>${esc(r.domain)}</b> <span class="tag">v${r.version}</span>
          <span class="tag ok">${r.stats.success || 0} ok</span><span class="tag">${r.stats.fail || 0} failed</span>
          <span class="tag">learned with ${esc(r.learned_with || "?")}</span></div>
        <div><button class="ghost" data-edit>Edit JSON</button><button class="ghost danger" data-del>Delete</button></div>
      </div>
      ${r.notes ? `<p class="hint">${esc(r.notes)}</p>` : ""}
      <div class="hint">Search:</div><ol class="steps">${r.search.map(s => `<li>${stepLine(s)}</li>`).join("") || "<li>(none)</li>"}</ol>
      <div class="hint">Download:</div><ol class="steps">${r.download.map(s => `<li>${stepLine(s)}</li>`).join("")}</ol>
    </div>`).join("");
  $$("#recipes .recipe").forEach((el, i) => {
    const r = rs[i];
    $("[data-del]", el).onclick = async () => {
      if (confirm(`Delete the recipe for ${r.domain}? It will be re-learned next time.`)) { await api(`/api/recipes/${encodeURIComponent(r.domain)}`, {method: "DELETE"}); loadRecipes(); }
    };
    $("[data-edit]", el).onclick = () => {
      if ($("textarea", el)) return;
      const ta = document.createElement("textarea");
      ta.value = JSON.stringify({base_url: r.base_url, search: r.search, download: r.download, notes: r.notes, aliases: r.aliases}, null, 2);
      const save = document.createElement("button");
      save.className = "primary"; save.textContent = "Save recipe"; save.style.marginTop = "8px";
      save.onclick = async () => {
        try { await api(`/api/recipes/${encodeURIComponent(r.domain)}`, {method: "PUT", body: {...r, ...JSON.parse(ta.value)}}); loadRecipes(); }
        catch (err) { alert(err.message); }
      };
      el.append(ta, save);
    };
  });
}

// ------------------------------------------------------------------ settings
let presets = {};
async function loadSettings() {
  const {settings: s, presets: p} = await api("/api/settings");
  presets = p;
  const f = $("#settings-form");
  $("#provider").innerHTML = Object.entries(p).map(([k, v]) => `<option value="${k}">${esc(v.label)}</option>`).join("");
  for (const el of f.elements) {
    if (!el.name || el.name === "api_key") continue;
    if (el.name === "show_browser") el.checked = !s.headless;
    else if (el.type === "checkbox") el.checked = !!s[el.name];
    else if (el.name in s) el.value = s[el.name] ?? "";
  }
  applyPreset(false);
  $("#api_key").placeholder = s.has_key ? `saved (${s.key_hint || "from environment"}) - leave blank to keep` : "paste API key";
  $("#key-warning").classList.toggle("hidden", s.has_key || !p[s.provider]?.needs_key);
}
function applyPreset(fill) {
  const p = presets[$("#provider").value];
  if (!p) return;
  $("#base_url").placeholder = p.base_url || "provider default";
  $("#model").placeholder = p.model || (p.needs_key ? "model id from your provider" : "e.g. the model you pulled locally");
  if (fill) { $("#model").value = p.model || ""; $("#base_url").value = ""; }
}
$("#provider").onchange = () => applyPreset(true);
$("#settings-form").onsubmit = async e => {
  e.preventDefault();
  const f = e.target, body = {};
  for (const el of f.elements) {
    if (!el.name) continue;
    if (el.name === "show_browser") body.headless = !el.checked;
    else if (el.type === "checkbox") body[el.name] = el.checked;
    else if (el.type === "number") body[el.name] = +el.value;
    else body[el.name] = el.value.trim();
  }
  try {
    await api("/api/settings", {method: "PUT", body});
    $("#api_key").value = "";
    $("#settings-saved").textContent = "Saved ✓";
    setTimeout(() => $("#settings-saved").textContent = "", 2000);
    loadSettings();
  } catch (err) { alert(err.message); }
};

// ------------------------------------------------------------------ boot
(async () => {
  connect();
  (await api("/api/jobs")).reverse().forEach(renderJob);
  $("#no-jobs").classList.toggle("hidden", jobs.size > 0);
  loadSites();
  loadSettings();
  let tab = "download";
  try { tab = localStorage.getItem("tab") || tab; } catch {}
  showTab(tab);
})();
