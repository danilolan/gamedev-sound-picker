// The Sound Picker page (F-29). Hear clips fast, pick the clips of each sound need; the server writes the picks.
"use strict";

const ROW = 34;                 // a library row's height (px), for the virtual list
const TARGET_LOUD_DB = -20;     // "Even loudness" plays every clip's sounding part at about this level
const GAIN_RANGE = [-12, 18];   // the most "Even loudness" lowers or raises a clip (dB)
const BUFFERS_KEPT = 40;

const $ = (s) => document.querySelector(s);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const fileName = (p) => p.split("/").pop();
const dbToGain = (db) => Math.pow(10, db / 20);
const fmtS = (s) => (s == null ? "?" : s < 10 ? s.toFixed(2) : s.toFixed(1)) + " s";

const state = {
  clips: [], byPath: new Map(), families: new Map(),
  needs: [], needId: null,
  picks: new Map(),           // need id -> {clips, volumeDb, loop, note, dirty}
  tab: "suggestions",
  cand: [], candSel: -1,      // [{path, why, family, missing}]
  lib: [], libSel: -1,        // [path]
  folder: "",                 // a folder, or "type:Group/Kind"
  treeBy: "type",             // or "folder"
  stars: new Set(),
  screen: null,               // ui/screen.json: {name, areas, needs}, the one system on the screen; null shows every need
  uses: {},                   // ui/uses.json: need id -> {group, name, uses: [{when, today}]}, what each sound is for in the game
};

const TODAY = { script: "provisional sound", borrowed: "sound of another object", silent: "silent", chosen: "your sound" };
const useOf = (n) => state.uses[n.id] || null;
const nameOf = (n) => (useOf(n) ? useOf(n).name : n.title);        // its use in the game; the title says how it sounds
const groupOf = (n) => (useOf(n) ? useOf(n).group : n.area);

// ------------------------------------------------------------------ server

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

function toast(text, bad) {
  const t = $("#toast");
  t.textContent = text;
  t.className = "show" + (bad ? " bad" : "");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.className = ""), bad ? 5000 : 2200);
}

function loadStars() {
  try { state.stars = new Set(JSON.parse(localStorage.getItem("soundPicker.stars") || "[]")); } catch { state.stars = new Set(); }
}
function saveStars() {
  try { localStorage.setItem("soundPicker.stars", JSON.stringify([...state.stars])); } catch { /* private window */ }
}

// ------------------------------------------------------------------ audio

const audio = {
  ctx: null, gain: null, source: null, path: null, startedAt: 0, offset: 0, buffers: new Map(), peaks: new Map(),
};

function ctx() {
  if (!audio.ctx) {
    audio.ctx = new AudioContext();
    audio.gain = audio.ctx.createGain();
    audio.gain.connect(audio.ctx.destination);
  }
  return audio.ctx;
}

function buffer(path) {
  if (audio.buffers.has(path)) {
    const b = audio.buffers.get(path);
    audio.buffers.delete(path);
    audio.buffers.set(path, b);         // most recent last
    return b;
  }
  const p = fetch("/audio?path=" + encodeURIComponent(path))
    .then((r) => { if (!r.ok) throw new Error("cannot load " + fileName(path)); return r.arrayBuffer(); })
    .then((data) => ctx().decodeAudioData(data));
  p.catch(() => audio.buffers.delete(path));
  audio.buffers.set(path, p);
  while (audio.buffers.size > BUFFERS_KEPT) audio.buffers.delete(audio.buffers.keys().next().value);
  return p;
}

function clipGainDb(path) {
  let db = 0;
  const c = state.byPath.get(path);
  const pick = currentPick();
  const picked = pickHas(pick, path);
  // a picked clip always plays at even loudness plus the trim: that is what the saved volumeDb means (sound-apply)
  if ((picked || $("#normalize").checked) && c && c.loudDb != null) {
    db += Math.max(GAIN_RANGE[0], Math.min(GAIN_RANGE[1], TARGET_LOUD_DB - c.loudDb));
  }
  if (picked) db += pick.volumeDb;
  return db;
}

function stop() {
  if (audio.lead) { try { audio.lead.stop(); } catch { /* ended */ } audio.lead = null; }
  if (audio.source) { try { audio.source.stop(); } catch { /* already ended */ } audio.source.onended = null; }
  audio.source = null;
  $("#playBtn").textContent = "Play";
}

async function play(path, offset = 0) {
  stop();
  audio.path = path;
  showClipInfo(path);
  let buf;
  try { buf = await buffer(path); } catch (e) { toast(e.message, true); return; }
  if (audio.path !== path) return;      // another clip was asked for meanwhile
  if (ctx().state === "suspended") await ctx().resume();
  const src = ctx().createBufferSource();
  src.buffer = buf;
  src.loop = $("#loopPreview").checked;
  const g = ctx().createGain();
  g.gain.value = dbToGain(clipGainDb(path));
  src.connect(g).connect(audio.gain);
  audio.gain.gain.value = parseFloat($("#master").value);
  offset = Math.max(0, Math.min(offset, buf.duration - 0.01));
  src.start(0, offset);
  src.onended = () => { if (audio.source === src) { audio.source = null; $("#playBtn").textContent = "Play"; } };
  audio.source = src; audio.startedAt = ctx().currentTime; audio.offset = offset;
  $("#playBtn").textContent = "Stop";
  drawWave(path, buf);
}

function position() {
  if (!audio.source) return null;
  const buf = audio.source.buffer;
  let t = audio.offset + (ctx().currentTime - audio.startedAt);
  if (audio.source.loop) t %= buf.duration;
  return Math.min(t, buf.duration);
}

function toggle() {
  if (audio.source) stop();
  else { const p = selectedPath(); if (p) play(p); }
}

function seek(delta) {
  const p = audio.path;
  if (!p) return;
  const t = position();
  play(p, (t == null ? 0 : t) + delta);
}

// ------------------------------------------------------------------ waveform

function peaksOf(path, buf, width) {
  const key = path + "@" + width;
  if (audio.peaks.has(key)) return audio.peaks.get(key);
  const data = buf.getChannelData(0);
  const step = Math.max(1, Math.floor(data.length / width));
  const out = new Float32Array(width * 2);
  for (let x = 0; x < width; x++) {
    let lo = 0, hi = 0;
    const end = Math.min(data.length, (x + 1) * step);
    for (let i = x * step; i < end; i += 4) { const v = data[i]; if (v < lo) lo = v; if (v > hi) hi = v; }
    out[2 * x] = lo; out[2 * x + 1] = hi;
  }
  audio.peaks.set(key, out);
  while (audio.peaks.size > BUFFERS_KEPT) audio.peaks.delete(audio.peaks.keys().next().value);
  return out;
}

function drawWave(path, buf) {
  const c = $("#wave");
  const w = (c.width = c.clientWidth * devicePixelRatio), h = (c.height = 70 * devicePixelRatio);
  const g = c.getContext("2d");
  const peaks = peaksOf(path, buf, w);
  let max = 0.0001;
  for (const v of peaks) max = Math.max(max, Math.abs(v));
  const scale = Math.min(1 / max, 8) * (h / 2 - 2);
  const draw = () => {
    if (audio.path !== path) return;
    g.clearRect(0, 0, w, h);
    const t = position();
    const px = t == null ? -1 : (t / buf.duration) * w;
    for (let x = 0; x < w; x++) {
      g.fillStyle = x < px ? "#e0a64a" : "#5f6b80";
      const lo = peaks[2 * x] * scale, hi = peaks[2 * x + 1] * scale;
      g.fillRect(x, h / 2 - hi, 1, Math.max(1, hi - lo));
    }
    if (audio.source) requestAnimationFrame(draw);
  };
  draw();
}

$("#wave").addEventListener("click", async (e) => {
  if (!audio.path) return;
  const buf = await buffer(audio.path);
  const r = e.target.getBoundingClientRect();
  play(audio.path, ((e.clientX - r.left) / r.width) * buf.duration);
});

function envSvg(env) {
  if (!env || !env.length) return "";
  const w = 120, h = 24, n = env.length;
  const y = (db) => (h / 2) * Math.max(0, Math.min(1, (db + 60) / 60));
  let top = "", bottom = "";
  env.forEach((db, i) => {
    const x = (i / (n - 1)) * w;
    top += `${x.toFixed(1)},${(h / 2 - y(db)).toFixed(1)} `;
    bottom = `${x.toFixed(1)},${(h / 2 + y(db)).toFixed(1)} ` + bottom;
  });
  return `<svg viewBox="0 0 ${w} ${h}"><polygon points="${top}${bottom}" fill="#5f6b80"/></svg>`;
}

function showClipInfo(path) {
  const c = state.byPath.get(path);
  $("#nowPlaying").textContent = path.replace(/^Assets\//, "");
  if (path.startsWith("Downloads/")) { $("#clipInfo").textContent = "in your Downloads folder, not in the project yet"; return; }
  if (!c) { $("#clipInfo").textContent = "not in the catalog on this machine"; return; }
  const bits = [fmtS(c.seconds), c.shape, `${c.loudDb} dB`, `${c.onsets} onsets`, `${c.channels === 1 ? "mono" : "stereo"} ${c.bits}-bit`];
  if (c.familySize > 1) bits.push(`family of ${c.familySize}`);
  if (c.used) bits.push("used in the game" + (c.usedBy && c.usedBy.length ? ": " + c.usedBy.map(fileName).join(", ") : ""));
  $("#clipInfo").textContent = bits.join(" · ");
}

// ------------------------------------------------------------------ needs

function currentNeed() { return state.needs.find((n) => n.id === state.needId) || null; }

function currentPick() {
  const need = currentNeed();
  if (!need) return null;
  if (!state.picks.has(need.id)) {
    const p = need.pick || {};
    state.picks.set(need.id, { clips: [...(p.clips || [])], startClips: [...(p.startClips || [])], volumeDb: p.volumeDb || 0,
      loop: !!p.loop, note: p.note || "", dirty: false });
  }
  return state.picks.get(need.id);
}

// a made start (Loops/Made/<Name>_Start-n) goes to the clips played once before the loop
const isMadeStart = (p) => /\/Loops\/Made\/[^/]*_Start(-\d+)?\.wav$/i.test(p);
const pickHas = (pick, p) => !!pick && (pick.clips.includes(p) || pick.startClips.includes(p));

// the needs of the system on the screen; the others, and the parked ones, stay in their files, under "All systems"
function onScreen() {
  const s = state.screen;
  if (!s || $("#systemFilter").value === "all") return state.needs;
  return state.needs.filter((n) => n.status !== "parked" && ((s.areas || []).includes(n.area) || (s.needs || []).includes(n.id)));
}

async function loadScreen() {
  try {
    const res = await fetch("screen.json");
    state.screen = res.ok ? await res.json() : null;
  } catch { state.screen = null; }
  try {
    const res = await fetch("uses.json");
    state.uses = res.ok ? await res.json() : {};
  } catch { state.uses = {}; }
  const box = $("#systemFilter");
  box.hidden = !state.screen;
  if (!state.screen) return;
  box.options[0].textContent = state.screen.name;
  $("#statusFilter").value = "all";       // a system is reviewed whole: missing, made by a script and already chosen
}

function visibleNeeds() {
  const f = $("#statusFilter").value;
  const order = new Map(Object.keys(state.uses).map((id, i) => [id, i]));      // the file's order; the others after, by area
  const at = (n) => (order.has(n.id) ? order.get(n.id) : order.size);
  return onScreen().filter((n) => f === "all" || (f === "todo" ? n.status === "open" : n.status === "picked"))
    .sort((a, b) => at(a) - at(b) || a.area.localeCompare(b.area));
}

function renderCounts() {
  const open = onScreen().filter((n) => n.status === "open").length;
  const picked = onScreen().filter((n) => n.status === "picked").length;
  $("#counts").innerHTML = `<b>${open}</b> to pick · <b>${picked}</b> picked, waiting for a chat · ${state.clips.length} clips`;
}

function renderNeeds() {
  const list = $("#needsList");
  list.innerHTML = "";
  const needs = visibleNeeds();
  if (!needs.length) list.appendChild(el("div", "empty", "No need here. Change the filter, or add one with + New."));
  for (const group of new Set(needs.map(groupOf))) {
    list.appendChild(el("div", "area", group));
    for (const n of needs.filter((x) => groupOf(x) === group)) {
      const row = el("div", "need" + (n.id === state.needId ? " sel" : ""));
      const title = el("div", null, nameOf(n));
      title.appendChild(el("span", "badge " + n.status, n.status));
      if (n.errors && n.errors.length) title.appendChild(el("span", "badge err", "invalid"));
      row.appendChild(title);
      if (useOf(n)) row.appendChild(el("div", "meta", n.title));
      row.appendChild(el("div", "meta", `${n.kind} · now ${n.now ? n.now.state : "?"} · ${(n.candidates || []).length} suggested`));
      row.onclick = () => selectNeed(n.id);
      list.appendChild(row);
    }
  }
  $("#areas").innerHTML = [...new Set(state.needs.map((n) => n.area))].map((a) => `<option value="${a}">`).join("");
  renderCounts();
}

function selectNeed(id) {
  state.needId = id;
  renderNeeds();
  renderNeedCard();
  renderCandidates();
  renderPick();
  renderLibraryRows();
}

// what a sound generator needs: only the sound. The scene (moment, places) and words such as "no music" are left out,
// because a generator tends to add what the text mentions
function describeForAi(n) {
  const shape = /^to be /i.test(n.shape || "") ? "" : (n.shape || "").replace(/,?\s*\d+( or more)? variations?/i, "");
  return [n.title, shape, "Close, dry, isolated recording"].filter(Boolean).map((t) => t.trim().replace(/[.;,]+$/, "")).join(". ") + ".";
}

function renderNeedCard() {
  const card = $("#needCard");
  const n = currentNeed();
  card.innerHTML = "";
  if (!n) { card.appendChild(el("div", "empty", "Choose a need on the left.")); return; }
  const head = el("h2", null, nameOf(n));
  const copy = el("button", null, "Copy description for AI");
  copy.title = "Copy what this sound is, to paste in an app that generates sounds";
  copy.onclick = async () => {
    const text = describeForAi(n);
    try { await navigator.clipboard.writeText(text); toast("Copied: " + text); } catch { prompt("Copy this:", text); }
  };
  head.appendChild(copy);
  card.appendChild(head);
  const use = useOf(n);
  if (use) {
    const box = el("div", "uses");
    box.appendChild(el("div", "usesTitle", use.uses.length > 1 ? "This one sound plays in the game when:" : "Plays in the game when:"));
    const list = el("ul");
    for (const u of use.uses) {
      const li = el("li", null, u.when);
      li.appendChild(el("span", "today " + u.today, "today: " + (TODAY[u.today] || u.today)));
      list.appendChild(li);
    }
    box.appendChild(list);
    card.appendChild(box);
  }
  let dl = el("dl");
  const add = (k, v) => { dl.appendChild(el("dt", null, k)); const d = el("dd"); if (v instanceof Node) d.appendChild(v); else d.textContent = v; dl.appendChild(d); };
  if (use) add("Sounds like", n.title);
  else add("Moment", n.moment);
  add("Shape", n.shape);
  add("Heard", (n.where || []).join("; "));
  const now = el("span", null, n.now ? n.now.state : "?");
  for (const p of (n.now && n.now.clips) || []) {
    const b = el("button", null, "▶ " + fileName(p));
    b.title = p + " (key A)";
    b.style.marginLeft = "6px";
    b.onclick = () => play(p);
    now.appendChild(b);
  }
  add("Now", now);
  card.appendChild(dl);
  const more = el("details", "forChat");
  more.appendChild(el("summary", null, "Details for the chat"));
  dl = el("dl");
  add("Need", n.id);
  add("Kind", n.kind);
  if (use) add("Moment", n.moment);
  add("Hook", n.hook);
  add("From", (n.origin || []).map((o) => `${o.by}: ${o.ref}`).join("; "));
  more.appendChild(dl);
  card.appendChild(more);
  if (n.errors && n.errors.length) card.appendChild(el("div", "errors", "Invalid need file: " + n.errors.join("; ")));
}

// ------------------------------------------------------------------ clip rows

function clipRow(path, opts = {}) {
  const c = state.byPath.get(path);
  const pick = currentPick();
  const row = el("div", "clip" + (opts.cand ? " cand" : "") + (opts.sel ? " sel" : "") + (pickHas(pick, path) ? " inPick" : ""));
  const star = el("span", "star" + (state.stars.has(path) ? " on" : ""), "★");
  star.title = "Star (S)";
  star.onclick = (e) => { e.stopPropagation(); toggleStar(path); };
  row.appendChild(star);
  const name = el("div", "name", c ? c.name : fileName(path));
  name.appendChild(el("small", null, c ? c.folder : "missing on this machine"));
  name.title = path;
  row.appendChild(name);
  const wave = el("div");
  wave.innerHTML = c ? envSvg(c.env) : "";
  row.appendChild(wave);
  row.appendChild(el("div", "len", c ? fmtS(c.seconds) : ""));
  const tag = el("div", "tag" + (c && c.used ? " used" : ""), c ? (c.used ? "used" : c.familySize > 1 ? `×${c.familySize}` : c.shape) : "");
  row.appendChild(tag);
  if (opts.why) row.appendChild(el("div", "why", (opts.family ? "family · " : "") + opts.why));
  row.onclick = opts.onclick;
  row.ondblclick = () => addToPick([path]);
  return row;
}

function renderCandidates() {
  const list = $("#candList");
  list.innerHTML = "";
  const n = currentNeed();
  state.cand = n ? (n.candidates || []).map((c) => ({ path: c.clip, why: c.why, family: !!c.family })) : [];
  if (state.candSel >= state.cand.length) state.candSel = state.cand.length - 1;
  if (n && !state.cand.length) list.appendChild(el("div", "empty", "No suggestions yet: a chat searches the packs for this need. Meanwhile, the Library tab has every clip."));
  state.cand.forEach((c, i) => {
    list.appendChild(clipRow(c.path, { cand: true, why: c.why, family: c.family, sel: i === state.candSel, onclick: () => selectRow("suggestions", i) }));
  });
}

// the library list is virtual: only the rows in view are in the page
function renderLibraryRows() {
  const box = $("#libList");
  let spacer = box.firstChild;
  if (!spacer || !spacer.classList || !spacer.classList.contains("spacer")) {
    box.innerHTML = "";
    spacer = el("div", "spacer");
    box.appendChild(spacer);
  }
  spacer.style.height = state.lib.length * ROW + "px";
  spacer.style.position = "relative";
  spacer.innerHTML = "";
  if (!state.lib.length) { spacer.appendChild(el("div", "empty", "No clip matches.")); spacer.style.height = "auto"; return; }
  const first = Math.max(0, Math.floor(box.scrollTop / ROW) - 5);
  const last = Math.min(state.lib.length, first + Math.ceil(box.clientHeight / ROW) + 10);
  for (let i = first; i < last; i++) {
    const row = clipRow(state.lib[i], { sel: i === state.libSel, onclick: () => selectRow("library", i) });
    row.style.position = "absolute";
    row.style.top = i * ROW + "px";
    row.style.left = "0"; row.style.right = "0";
    spacer.appendChild(row);
  }
}
$("#libList").addEventListener("scroll", () => requestAnimationFrame(renderLibraryRows));
window.addEventListener("resize", renderLibraryRows);

function selectRow(tab, i, autoplay = true) {
  if (tab === "suggestions") {
    state.candSel = i;
    renderCandidates();
    const row = $("#candList").children[i];
    if (row) row.scrollIntoView({ block: "nearest" });
    if (autoplay && state.cand[i]) play(state.cand[i].path);
  } else {
    state.libSel = i;
    const box = $("#libList");
    if (i * ROW < box.scrollTop) box.scrollTop = i * ROW;
    else if ((i + 1) * ROW > box.scrollTop + box.clientHeight) box.scrollTop = (i + 1) * ROW - box.clientHeight;
    renderLibraryRows();
    if (autoplay && state.lib[i]) play(state.lib[i]);
  }
}

function selectedPath() {
  if (state.tab === "suggestions") return state.cand[state.candSel] ? state.cand[state.candSel].path : null;
  return state.lib[state.libSel] || null;
}

function moveSelection(delta) {
  const n = state.tab === "suggestions" ? state.cand.length : state.lib.length;
  if (!n) return;
  const cur = state.tab === "suggestions" ? state.candSel : state.libSel;
  selectRow(state.tab, Math.max(0, Math.min(n - 1, cur < 0 ? 0 : cur + delta)));
}

function toggleStar(path) {
  if (!path) return;
  state.stars.has(path) ? state.stars.delete(path) : state.stars.add(path);
  saveStars();
  renderCandidates();
  if ($("#starred").checked) runSearch(); else renderLibraryRows();
}

// ------------------------------------------------------------------ library search and folders

function renderTree() {
  const byType = state.treeBy === "type";
  const prefix = byType ? "type:" : "";
  const counts = new Map();
  for (const c of state.clips) {
    const parts = (byType ? c.type : c.folder).split("/");
    for (let i = 1; i <= parts.length; i++) {
      const f = parts.slice(0, i).join("/");
      counts.set(f, (counts.get(f) || 0) + 1);
    }
  }
  const tree = $("#tree");
  tree.innerHTML = "";
  const by = el("div", "treeBy");
  for (const [key, label] of [["type", "By type"], ["folder", "By pack"]]) {
    const button = el("button", state.treeBy === key ? "sel" : "", label);
    button.onclick = () => { state.treeBy = key; state.folder = ""; renderTree(); runSearch(); };
    by.appendChild(button);
  }
  tree.appendChild(by);
  const all = el("div", "folder" + (state.folder === "" ? " sel" : ""), "All clips");
  all.appendChild(el("span", "n", String(state.clips.length)));
  all.onclick = () => { state.folder = ""; renderTree(); runSearch(); };
  tree.appendChild(all);
  const last = (f) => (f.startsWith("Already") ? 2 : f.startsWith("Other") ? 1 : 0);
  for (const f of [...counts.keys()].sort((a, b) => last(a) - last(b) || a.localeCompare(b))) {
    const depth = f.split("/").length - 1;
    const row = el("div", "folder" + (state.folder === prefix + f ? " sel" : ""), f.split("/").pop());
    row.style.paddingLeft = 8 + depth * 12 + "px";
    row.title = f;
    row.appendChild(el("span", "n", String(counts.get(f))));
    row.onclick = () => { state.folder = prefix + f; renderTree(); runSearch(); };
    tree.appendChild(row);
  }
}

let searchTimer = 0, searchSeq = 0;
function runSearch() {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(async () => {
    const seq = ++searchSeq;
    const q = new URLSearchParams({ q: $("#search").value, limit: "0" });
    if ($("#shape").value) q.set("shape", $("#shape").value);
    if ($("#minS").value) q.set("min", $("#minS").value);
    if ($("#maxS").value) q.set("max", $("#maxS").value);
    if ($("#unused").checked) q.set("unused", "1");
    if ($("#families").checked) q.set("families", "1");
    if (state.folder) q.set("folder", state.folder);
    try {
      let paths = await api("/api/search?" + q);
      if (seq !== searchSeq) return;
      if ($("#starred").checked) paths = paths.filter((p) => state.stars.has(p));
      state.lib = paths;
      state.libSel = paths.length ? 0 : -1;
      $("#libList").scrollTop = 0;
      $("#resultCount").textContent = `${paths.length} clips`;
      renderLibraryRows();
    } catch (e) { toast(e.message, true); }
  }, 120);
}
for (const id of ["#search", "#minS", "#maxS"]) $(id).addEventListener("input", runSearch);
for (const id of ["#shape", "#unused", "#families", "#starred"]) $(id).addEventListener("change", runSearch);

// ------------------------------------------------------------------ the pick

function addToPick(paths) {
  const pick = currentPick();
  if (!pick) { toast("Choose a need first", true); return; }
  let added = 0;
  for (const p of paths) {
    if (pickHas(pick, p)) continue;
    if (isMadeStart(p)) { pick.startClips.push(p); pick.loop = true; } else pick.clips.push(p);
    added++;
  }
  pick.clips.sort(); pick.startClips.sort();      // by name: Start-n stays paired with Loop-n
  if (added) { pick.dirty = true; toast(`${added} added to the pick`); }
  renderPick(); renderCandidates(); renderLibraryRows();
}

function addFamily(path) {
  const c = state.byPath.get(path);
  if (!c) return;
  addToPick(state.families.get(c.family) || [path]);
}

const KEEP = "Keep the current sound.";

function renderPick() {
  const body = $("#pickBody");
  body.innerHTML = "";
  const n = currentNeed();
  if (!n) { body.appendChild(el("div", "hint", "Choose a need to pick its clips.")); return; }
  const pick = currentPick();
  body.appendChild(el("h3", null, nameOf(n)));
  if (!pick.clips.length && !pick.startClips.length) body.appendChild(el("div", "hint", "Enter adds the selected clip, F its whole family, a double click too. More than one clip: the game picks one at random each time (variations). A loop can start with a clip played once first (Starts with)."));
  const changed = () => { pick.dirty = true; renderPick(); renderCandidates(); renderLibraryRows(); };
  const group = (title, list, other, moveText, moveTitle) => {
    if (!list.length && !(other === "start" && pick.startClips.length)) return;
    body.appendChild(el("div", "pickGroup", title));
    for (const p of list) {
      const row = el("div", "pickClip");
      const pl = el("button", null, "▶");
      pl.onclick = () => play(p);
      row.appendChild(pl);
      const name = el("span", null, fileName(p));
      name.title = p;
      row.appendChild(name);
      const mv = el("button", null, moveText);
      mv.title = moveTitle;
      mv.onclick = () => {
        if (other === "loop") { pick.startClips = pick.startClips.filter((x) => x !== p); pick.clips.push(p); pick.clips.sort(); }
        else { pick.clips = pick.clips.filter((x) => x !== p); pick.startClips.push(p); pick.startClips.sort(); pick.loop = true; }
        changed();
      };
      row.appendChild(mv);
      const rm = el("button", null, "✕");
      rm.title = "Remove";
      rm.onclick = () => { pick.clips = pick.clips.filter((x) => x !== p); pick.startClips = pick.startClips.filter((x) => x !== p); changed(); };
      row.appendChild(rm);
      body.appendChild(row);
    }
  };
  group("Starts with (once, then the loop)", pick.startClips, "loop", "↓", "Move to the loop clips");
  group(pick.startClips.length ? "Then loops" : (pick.loop ? "Loops" : "Clips"), pick.clips, "start", "↑", "Play it once before the loop (Starts with)");
  if (pick.startClips.length && pick.startClips.length !== pick.clips.length && pick.clips.length)
    body.appendChild(el("div", "hint", "As many starts as loops pair them in name order (Start-2 before Loop-2); otherwise any start is followed by any loop."));
  if (pick.startClips.length) {
    const both = el("button", null, "▶ Start, then loop");
    both.onclick = () => playStartThenLoop(pick);
    body.appendChild(both);
  }
  const trim = el("label", null, "Volume ");
  const range = el("input");
  Object.assign(range, { type: "range", min: -24, max: 12, step: 0.5, value: pick.volumeDb });
  const val = el("span", null, `${pick.volumeDb > 0 ? "+" : ""}${pick.volumeDb} dB`);
  range.oninput = () => { pick.volumeDb = parseFloat(range.value); pick.dirty = true; val.textContent = `${pick.volumeDb > 0 ? "+" : ""}${pick.volumeDb} dB`; };
  range.onchange = () => { if (pick.clips.length) play(pick.clips[Math.floor(Math.random() * pick.clips.length)]); };
  trim.append(range, val);
  body.appendChild(trim);
  const loop = el("label");
  const box = el("input");
  Object.assign(box, { type: "checkbox", checked: pick.loop });
  box.onchange = () => {
    pick.loop = box.checked;
    if (!pick.loop && pick.startClips.length) { pick.clips.push(...pick.startClips); pick.clips.sort(); pick.startClips = []; }
    changed();
  };
  loop.append(box, document.createTextNode(" Plays as a loop"));
  body.appendChild(loop);
  const note = el("textarea");
  Object.assign(note, { rows: 3, placeholder: "A note for the chat (optional)", value: pick.note });
  note.oninput = () => { pick.note = note.value; pick.dirty = true; };
  body.appendChild(note);
  const random = el("button", null, "▶ Play a random one");
  random.onclick = () => { if (pick.clips.length) play(pick.clips[Math.floor(Math.random() * pick.clips.length)]); };
  body.appendChild(random);
  const save = el("button", "primary", "Save pick and go to the next need");
  save.title = "Ctrl+Enter";
  save.onclick = () => savePick();
  body.appendChild(save);
  if ((n.now?.clips || []).length) {
    const keep = el("button", "keep", "Keep the current sound");
    keep.title = "What plays in the game today is already good: saves it as the pick, and goes to the next need";
    keep.onclick = keepCurrent;
    body.appendChild(keep);
  }
  if (n.pick && !pick.dirty) body.appendChild(el("div", "saved", `Saved ${n.pick.pickedAt.replace("T", " ")} · ${n.status}`));
  else if (pick.dirty) body.appendChild(el("div", "hint", "Not saved yet"));
  if (n.pick) {
    const clear = el("button", null, "Clear the pick (open again)");
    clear.onclick = async () => { pick.clips = []; pick.startClips = []; pick.dirty = true; await savePick(false); };
    body.appendChild(clear);
  }
}

// as the game plays it: a start (paired by name order when the counts match), then its loop with no gap
async function playStartThenLoop(pick) {
  if (!pick.clips.length || !pick.startClips.length) return;
  stop();
  const i = Math.floor(Math.random() * pick.clips.length);
  const loopPath = pick.clips[i];
  const startPath = pick.startClips.length === pick.clips.length ? pick.startClips[i] : pick.startClips[Math.floor(Math.random() * pick.startClips.length)];
  let a, b;
  try { [a, b] = await Promise.all([buffer(startPath), buffer(loopPath)]); } catch (e) { toast(e.message, true); return; }
  if (ctx().state === "suspended") await ctx().resume();
  audio.gain.gain.value = parseFloat($("#master").value);
  const t0 = ctx().currentTime + 0.05;
  const first = ctx().createBufferSource();
  first.buffer = a;
  const g1 = ctx().createGain();
  g1.gain.value = dbToGain(clipGainDb(startPath));
  first.connect(g1).connect(audio.gain);
  const src = ctx().createBufferSource();
  src.buffer = b;
  src.loop = true;
  const g2 = ctx().createGain();
  g2.gain.value = dbToGain(clipGainDb(loopPath));
  src.connect(g2).connect(audio.gain);
  first.start(t0);
  src.start(t0 + a.duration);
  audio.path = loopPath;
  audio.source = src;                     // Stop / Space stops the loop
  audio.startedAt = t0 + a.duration; audio.offset = 0;
  audio.lead = first;
  $("#playBtn").textContent = "Stop";
  $("#nowPlaying").textContent = `${fileName(startPath)} → ${fileName(loopPath)} (looping)`;
}

/** What plays in the game now is good as it is: it becomes the pick, with a note that says so to the chat that applies it. */
async function keepCurrent() {
  const n = currentNeed(), pick = currentPick();
  const said = pick.note.trim();
  Object.assign(pick, { clips: [...n.now.clips], startClips: [], volumeDb: 0, note: said.startsWith(KEEP) ? said : `${KEEP} ${said}`.trim(), dirty: true });
  await savePick();
}

async function savePick(goNext = true) {
  const n = currentNeed();
  const pick = currentPick();
  if (!n) return;
  if (goNext && !pick.clips.length) { toast("Add at least one clip first", true); return; }
  try {
    const saved = await api("/api/pick", { id: n.id, clips: pick.clips, startClips: pick.startClips, volumeDb: pick.volumeDb, loop: pick.loop, note: pick.note });
    saved.errors = [];
    const order = visibleNeeds().map((x) => x.id);
    state.needs[state.needs.findIndex((x) => x.id === n.id)] = saved;
    state.picks.delete(n.id);
    toast(saved.pick ? `Saved: ${nameOf(saved)}` : `Pick cleared: ${nameOf(saved)}`);
    if (goNext) {
      const at = order.indexOf(n.id);
      const next = order.slice(at + 1).concat(order.slice(0, at)).map((id) => state.needs.find((x) => x.id === id))
        .find((x) => x && x.status === "open");
      if (next) { state.candSel = -1; selectNeed(next.id); setTab("suggestions"); return; }
      toast("Saved. No open need left in this list.");
    }
    selectNeed(n.id);
  } catch (e) { toast(e.message, true); }
}

// ------------------------------------------------------------------ tabs, keys, buttons

function setTab(tab) {
  state.tab = tab;
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.id === tab));
  if (tab === "library") renderLibraryRows();
}
document.querySelectorAll("#tabs button").forEach((b) => (b.onclick = () => setTab(b.dataset.tab)));

document.addEventListener("keydown", (e) => {
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) && e.target.type !== "checkbox" && e.target.type !== "range";
  if (document.querySelector("dialog[open]")) return;
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); savePick(); return; }
  if (typing) {
    if (e.key === "Escape" || (e.key === "ArrowDown" && e.target.id === "search")) { e.target.blur(); e.preventDefault(); if (e.key === "ArrowDown") moveSelection(0); }
    return;
  }
  const k = e.key.toLowerCase();
  if (e.key === "ArrowDown") { e.preventDefault(); moveSelection(1); }
  else if (e.key === "ArrowUp") { e.preventDefault(); moveSelection(-1); }
  else if (e.key === " ") { e.preventDefault(); toggle(); }
  else if (e.key === "ArrowLeft") { e.preventDefault(); seek(-0.5); }
  else if (e.key === "ArrowRight") { e.preventDefault(); seek(0.5); }
  else if (e.key === "Enter") { e.preventDefault(); const p = selectedPath(); if (p) addToPick([p]); }
  else if (e.key === "Tab") { e.preventDefault(); setTab(state.tab === "suggestions" ? "library" : "suggestions"); }
  else if (e.key === "/") { e.preventDefault(); setTab("library"); $("#search").focus(); }
  else if (k === "f") { const p = selectedPath(); if (p) addFamily(p); }
  else if (k === "s") toggleStar(selectedPath());
  else if (k === "l") { $("#loopPreview").checked = !$("#loopPreview").checked; if (audio.source) audio.source.loop = $("#loopPreview").checked; }
  else if (k === "a") { const n = currentNeed(); const p = n && n.now && n.now.clips && n.now.clips[0]; if (p) play(p); else toast("Nothing plays now for this need"); }
});

$("#playBtn").onclick = toggle;
$("#master").oninput = () => { if (audio.gain) audio.gain.gain.value = parseFloat($("#master").value); };
$("#loopPreview").onchange = () => { if (audio.source) audio.source.loop = $("#loopPreview").checked; };
$("#statusFilter").onchange = renderNeeds;
$("#systemFilter").onchange = () => {
  const needs = visibleNeeds();
  if (needs.length && !needs.some((n) => n.id === state.needId)) { state.candSel = -1; selectNeed(needs[0].id); } else renderNeeds();
};
$("#help").onclick = () => $("#helpDialog").showModal();
$("#newNeed").onclick = () => { $("#newNeedForm").reset(); $("#newNeedDialog").returnValue = ""; $("#newNeedDialog").showModal(); };
$("#newNeedDialog").addEventListener("close", async () => {
  if ($("#newNeedDialog").returnValue !== "ok") return;
  const f = new FormData($("#newNeedForm"));
  try {
    const need = await api("/api/need", Object.fromEntries(f.entries()));
    need.errors = [];
    state.needs.push(need);
    state.needs.sort((a, b) => a.id.localeCompare(b.id));
    $("#statusFilter").value = "todo";
    if (!onScreen().includes(need)) $("#systemFilter").value = "all";
    selectNeed(need.id);
    toast("Added: " + need.title);
  } catch (e) { toast(e.message, true); }
});
$("#copyPrompt").onclick = async () => {
  const picked = onScreen().filter((n) => n.status === "picked").map((n) => n.id);
  const text = picked.length
    ? `/apply-sounds\nThe owner picked the clips of ${picked.length} sound needs in the Sound Picker (docs/audio/needs/): ${picked.join(", ")}.`
    : "/sound-apply";
  try { await navigator.clipboard.writeText(text); toast(`Copied (${picked.length} picked needs)`); }
  catch { prompt("Copy this:", text); }
};
$("#rebuild").onclick = async () => {
  toast("Scanning Assets/…");
  try { const r = await api("/api/rebuild", {}); await loadCatalog(); toast(`${r.clips} clips`); }
  catch (e) { toast(e.message, true); }
};

// ------------------------------------------------------------------ start

async function loadCatalog() {
  const cat = await api("/api/catalog");
  state.clips = cat.clips.filter((c) => c.listed);            // the game's copies stay out of the library
  state.byPath = new Map(cat.clips.map((c) => [c.path, c]));  // but a need's current clip is still known
  state.families = new Map();
  for (const c of state.clips) {
    if (!state.families.has(c.family)) state.families.set(c.family, []);
    state.families.get(c.family).push(c.path);
  }
  renderTree();
  runSearch();
}

async function start() {
  loadStars();
  try {
    const [, needs] = await Promise.all([loadCatalog(), api("/api/needs"), loadScreen()]);
    state.needs = needs;
  } catch (e) { toast("The server did not answer: " + e.message, true); return; }
  const first = visibleNeeds()[0] || state.needs[0];
  if (first) selectNeed(first.id); else { renderNeeds(); renderNeedCard(); renderPick(); }
}
start();
