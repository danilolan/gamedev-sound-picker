// The loop maker panel (F-29): pick the region of a clip, hear it loop seamlessly, save it into the game.
// The server makes the loop (loops.py); this page only chooses the points and plays what the server renders.
"use strict";

const LOOP_HANDLE_PX = 12;      // how near a click must be to a handle to grab it
const LOOP_RENDER_DELAY = 250;  // ms after the last change before the loop is rendered again

const lp = {
  path: null, seconds: 0, buf: null, usable: null, candidates: [], sel: 0,
  start: 0, end: 0, xfade: 0.35, drag: null,
  rendered: null, renderSeq: 0, renderTimer: 0, source: null, playing: false,
};

// the loops of one sound are numbered variations of one name (<Base>_Loop-1, -2...): the server gives the next free one
async function loopNameFor(path) {
  const need = currentNeed();
  const raw = need ? need.id : fileName(path).replace(/\.[^.]+$/, "").replace(/[\s_\-]*\d+$/, "");
  const base = raw.split(/[^A-Za-z0-9]+/).filter(Boolean).map((w) => w[0].toUpperCase() + w.slice(1)).join("");
  try { return (await api("/api/loop/name?base=" + encodeURIComponent(base))).name; } catch { return base + "_Loop"; }
}

// the clip after this one in its family (Pan_Fryin-001 -> -002), to loop each variation in turn
function nextInFamily(path) {
  const c = state.byPath.get(path);
  const members = c ? (state.families.get(c.family) || []).slice().sort() : [];
  const i = members.indexOf(path);
  return i >= 0 && i + 1 < members.length ? { path: members[i + 1], index: i + 2, count: members.length } : null;
}

async function openLoop(path) {
  if (!path) { toast("Choose a clip first", true); return; }
  stop();
  Object.assign(lp, { path, candidates: [], sel: 0, rendered: null, usable: null });
  $("#loopClip").textContent = path.replace(/^Assets\//, "");
  $("#loopName").value = "";
  loopNameFor(path).then((name) => { if (lp.path === path) $("#loopName").value = name; });
  const next = nextInFamily(path);
  $("#loopSaveNext").hidden = !next;
  if (next) $("#loopSaveNext").textContent = `Save, then loop ${fileName(next.path)} (${next.index}/${next.count})`;
  $("#loopAdvice").textContent = "Looking for the best loop points…";
  $("#loopCands").innerHTML = "";
  $("#loopDialog").showModal();
  try {
    lp.buf = await buffer(path);
  } catch (e) { toast(e.message, true); return; }
  lp.seconds = lp.buf.duration;
  setLoop(0, lp.seconds, lp.xfade);
  try {
    const s = await api("/api/loop/suggest?path=" + encodeURIComponent(path));
    lp.usable = s.usable;
    lp.candidates = s.candidates || [];
    $("#loopAdvice").textContent = s.advice || (lp.candidates.length ? "" : "No good loop points found: drag the handles yourself.");
    renderCandidates_();
    if (lp.candidates.length) chooseCandidate(0);
    else drawLoop();
  } catch (e) { $("#loopAdvice").textContent = e.message; }
}

function renderCandidates_() {
  const box = $("#loopCands");
  box.innerHTML = "";
  lp.candidates.forEach((c, i) => {
    const b = el("button", i === lp.sel ? "sel" : "", `${i + 1}: ${c.start.toFixed(2)}–${c.end.toFixed(2)} s · ${c.grade}`);
    b.title = `Suggestion ${i + 1}: seam ${c.levelJump} dB level, ${c.brightJump} dB brightness`;
    b.onclick = () => chooseCandidate(i);
    box.appendChild(b);
  });
}

function chooseCandidate(i) {
  lp.sel = i;
  const c = lp.candidates[i];
  renderCandidates_();
  setLoop(c.start, c.end, c.xfade);
  scheduleRender();
}

function setLoop(start, end, xfade) {
  lp.start = Math.max(0, Math.min(start, lp.seconds));
  lp.end = Math.max(lp.start + 0.2, Math.min(end, lp.seconds));
  lp.xfade = Math.max(0.05, Math.min(xfade, (lp.end - lp.start) / 2));
  $("#loopStart").value = lp.start.toFixed(2);
  $("#loopEnd").value = lp.end.toFixed(2);
  $("#loopXfade").value = lp.xfade;
  $("#loopXfadeVal").textContent = lp.xfade.toFixed(2) + " s";
  $("#loopLen").textContent = `loop ${(lp.end - lp.start).toFixed(2)} s`;
  drawLoop();
}

function drawLoop() {
  const c = $("#loopWave");
  if (!lp.buf) return;
  const w = (c.width = c.clientWidth * devicePixelRatio), h = (c.height = 150 * devicePixelRatio);
  const g = c.getContext("2d");
  const peaks = peaksOf(lp.path, lp.buf, w);
  let max = 0.0001;
  for (const v of peaks) max = Math.max(max, Math.abs(v));
  const scale = Math.min(1 / max, 8) * (h / 2 - 2);
  const x = (t) => (t / lp.seconds) * w;
  g.clearRect(0, 0, w, h);
  if (lp.usable) { g.fillStyle = "#ffffff08"; g.fillRect(x(lp.usable[0]), 0, x(lp.usable[1]) - x(lp.usable[0]), h); }
  g.fillStyle = "#e0a64a22";
  g.fillRect(x(lp.start), 0, x(lp.end) - x(lp.start), h);
  g.fillStyle = "#5fb3d933";                    // the sound blended into the end: just before the start
  g.fillRect(x(Math.max(0, lp.start - lp.xfade)), 0, x(lp.start) - x(Math.max(0, lp.start - lp.xfade)), h);
  for (let px = 0; px < w; px++) {
    const inside = px >= x(lp.start) && px <= x(lp.end);
    g.fillStyle = inside ? "#e0a64a" : "#5f6b80";
    const lo = peaks[2 * px] * scale, hi = peaks[2 * px + 1] * scale;
    g.fillRect(px, h / 2 - hi, 1, Math.max(1, hi - lo));
  }
  g.fillStyle = "#e0a64a";
  for (const t of [lp.start, lp.end]) g.fillRect(x(t) - 1.5 * devicePixelRatio, 0, 3 * devicePixelRatio, h);
}

function timeAt(e) {
  const r = $("#loopWave").getBoundingClientRect();
  return Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * lp.seconds;
}

$("#loopWave").addEventListener("mousedown", (e) => {
  if (!lp.buf) return;
  const r = $("#loopWave").getBoundingClientRect();
  const px = (t) => r.left + (t / lp.seconds) * r.width;
  const ds = Math.abs(e.clientX - px(lp.start)), de = Math.abs(e.clientX - px(lp.end));
  lp.drag = ds <= de ? "start" : "end";
  if (Math.min(ds, de) > LOOP_HANDLE_PX) moveHandle(e);   // a click away from both moves the nearer one there
});
window.addEventListener("mousemove", (e) => { if (lp.drag) moveHandle(e); });
window.addEventListener("mouseup", () => { if (lp.drag) { lp.drag = null; scheduleRender(); } });

function moveHandle(e) {
  const t = timeAt(e);
  if (lp.drag === "start") setLoop(Math.min(t, lp.end - 0.2), lp.end, lp.xfade);
  else setLoop(lp.start, Math.max(t, lp.start + 0.2), lp.xfade);
}

for (const id of ["#loopStart", "#loopEnd"]) {
  $(id).addEventListener("change", () => { setLoop(parseFloat($("#loopStart").value) || 0, parseFloat($("#loopEnd").value) || 0, lp.xfade); scheduleRender(); });
}
$("#loopXfade").addEventListener("input", () => { setLoop(lp.start, lp.end, parseFloat($("#loopXfade").value)); scheduleRender(); });

function scheduleRender() {
  clearTimeout(lp.renderTimer);
  lp.renderTimer = setTimeout(renderLoop, LOOP_RENDER_DELAY);
}

async function renderLoop() {
  const seq = ++lp.renderSeq;
  const q = new URLSearchParams({ path: lp.path, start: lp.start, end: lp.end, xfade: lp.xfade });
  try {
    const res = await fetch("/api/loop/render?" + q);
    if (!res.ok) throw new Error((await res.json()).error);
    const info = JSON.parse(res.headers.get("X-Loop") || "{}");
    const data = await res.arrayBuffer();
    const buf = await ctx().decodeAudioData(data);
    if (seq !== lp.renderSeq) return;
    lp.rendered = buf;
    const s = info.seam || {};
    const badge = $("#loopGrade");
    badge.className = "badge " + (s.grade || "");
    badge.textContent = s.grade ? `seam ${s.grade} (${s.levelJump} dB level, ${s.brightJump} dB brightness)` : "";
    if (info.side === "after") $("#loopAdvice").textContent = "Too little sound before the start: the start blends with the sound after the end.";
    const can = !!info.canStart;
    $("#loopWithStart").disabled = !can;
    $("#loopWithStartLabel").title = can ? "Also save the sound before the loop as <Name>_Start-n: the game plays it once, then the loop, with no gap"
      : "No start for these points: the loop needs some sound before it, ahead of the crossfade";
    if (lp.playing) startLoopSound();
  } catch (e) { if (seq === lp.renderSeq) toast(e.message, true); }
}

function stopLoopSound() {
  if (lp.source) { try { lp.source.stop(); } catch { /* ended */ } }
  lp.source = null;
}

function startLoopSound() {
  stopLoopSound();
  if (!lp.rendered) return;
  const src = ctx().createBufferSource();
  src.buffer = lp.rendered;
  src.loop = true;
  const g = ctx().createGain();
  g.gain.value = dbToGain(clipGainDb(lp.path));
  ctx(); audio.gain.gain.value = parseFloat($("#master").value);
  src.connect(g).connect(audio.gain);
  src.start();
  lp.source = src;
}

async function toggleLoopSound() {
  lp.playing = !lp.playing;
  $("#loopPlay").textContent = lp.playing ? "Stop" : "Play loop";
  if (!lp.playing) { stopLoopSound(); return; }
  if (ctx().state === "suspended") await ctx().resume();
  if (lp.rendered) startLoopSound(); else renderLoop();
}

$("#loopPlay").onclick = toggleLoopSound;
$("#loopClose").onclick = () => $("#loopDialog").close();
$("#loopDialog").addEventListener("close", () => {
  lp.playing = false;
  $("#loopPlay").textContent = "Play loop";
  stopLoopSound();
});
$("#loopDialog").addEventListener("keydown", (e) => {
  if (e.key === " " && !/^(INPUT|TEXTAREA|SELECT|BUTTON)$/.test(e.target.tagName)) { e.preventDefault(); toggleLoopSound(); }
});

async function saveLoop(overwrite = false, thenNext = false) {
  const withStart = $("#loopWithStart").checked && !$("#loopWithStart").disabled;
  const body = { path: lp.path, start: lp.start, end: lp.end, xfade: lp.xfade, name: $("#loopName").value, overwrite, withStart };
  try {
    const res = await fetch("/api/loop/save", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await res.json();
    if (res.status === 409 && data.exists) {
      if (confirm(`${data.error}. Replace it?`)) return saveLoop(true, thenNext);
      return;
    }
    if (!res.ok) throw new Error(data.error || res.statusText);
    await loadCatalog();
    const made = data.startClip ? [data.loop, data.startClip] : [data.loop];
    const added = currentNeed() ? (addToPick(made), " and added to the pick") : "";
    toast(`Saved ${made.map(fileName).join(" + ")} (seam ${data.seam.grade})${added}`);
    const next = thenNext ? nextInFamily(lp.path) : null;
    $("#loopDialog").close();
    if (next) openLoop(next.path);
  } catch (e) { toast(e.message, true); }
}
$("#loopSave").onclick = () => saveLoop(false);
$("#loopSaveNext").onclick = () => saveLoop(false, true);
$("#loopBtn").onclick = () => openLoop(audio.path || selectedPath());
document.addEventListener("keydown", (e) => {
  if (e.key.toLowerCase() !== "m" || e.ctrlKey || e.metaKey || document.querySelector("dialog[open]")) return;
  if (/^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
  openLoop(selectedPath() || audio.path);
});
