// The Clean up panel: the pieces of a clip on its waveform, which ones to keep, their edges, and the cleaning.
// clean-dsp.js does the sound; the pieces are saved through bringIn (incoming.js), as any sound the owner brings in.
"use strict";

const EDGE_PX = 8;             // how near a click must be to an edge to grab it
const MOST_CHOSEN = 6;         // pieces marked from the start, at most
const SHORTEST = 0.01;         // s

const cl = {
  path: null, buf: null, channels: [], rate: 48000, seconds: 0,
  pieces: [], sel: -1, floor: 0, noise: null,      // pieces: {start, end, peak, keep}
  view: [0, 1], drag: null, source: null, playing: null, busy: false,
};

const cleanName = (path) => path.split("/").pop();
const cleanOpts = () => ({ noise: cl.noise, amount: +$("#cleanNoise").value, lowCut: +$("#cleanLow").value, fadeOut: +$("#cleanFade").value });

async function openClean(path) {
  if (!path) { toast("Choose a clip first", true); return; }
  stop(); stopClean();
  Object.assign(cl, { path, buf: null, pieces: [], sel: -1, noise: null, drag: null });
  $("#cleanClip").textContent = cleanName(path);
  $("#cleanPieces").innerHTML = "";
  $("#cleanDepth").value = 35; $("#cleanJoin").value = 0.1; $("#cleanLow").value = 0; $("#cleanFade").value = 0.03; $("#cleanNoise").value = 0;
  if (!$("#cleanDialog").open) $("#cleanDialog").showModal();
  $("#cleanDialog").focus();
  let buf;
  try { buf = await buffer(path); } catch (e) { toast(e.message, true); $("#cleanDialog").close(); return; }
  if (cl.path !== path) return;
  Object.assign(cl, { buf, rate: buf.sampleRate, seconds: buf.duration, view: [0, buf.duration],
    channels: Array.from({ length: Math.min(2, buf.numberOfChannels) }, (_, c) => buf.getChannelData(c)) });
  detectPieces();
  // many close hits are one long sound, such as a creak: join them
  if (cl.pieces.filter((p) => p.keep).length > 4) { $("#cleanJoin").value = 0.4; detectPieces(); }
  // a background far below the sound needs nothing
  const loud = Math.max(...cl.pieces.map((p) => p.peak), -100);
  $("#cleanNoise").value = cl.noise && loud - cl.noise.db < 55 ? 0.5 : 0;
  renderClean();
}

function detectPieces() {
  const found = findPieces(cl.channels, cl.rate, +$("#cleanDepth").value, +$("#cleanJoin").value);
  const best = found.pieces.filter((p) => p.main).sort((a, b) => b.peak - a.peak).slice(0, MOST_CHOSEN);
  cl.pieces = found.pieces.map((p) => ({ start: p.start, end: p.end, peak: p.peak, keep: best.includes(p) }));
  cl.noise = noiseOf(cl.channels, cl.rate, cl.pieces);
  cl.sel = cl.pieces.findIndex((p) => p.keep);
}

function renderClean() {
  const box = $("#cleanPieces");
  box.innerHTML = "";
  cl.pieces.forEach((p, i) => {
    const row = el("div", "piece" + (p.keep ? " keep" : "") + (i === cl.sel ? " sel" : ""));
    const keep = el("input");
    Object.assign(keep, { type: "checkbox", checked: p.keep, title: "Keep this piece" });
    keep.onclick = (e) => { e.stopPropagation(); p.keep = keep.checked; keep.blur(); renderClean(); };
    row.append(keep, el("span", null, `▶ ${i + 1}`), el("small", null, `${p.start.toFixed(2)} to ${p.end.toFixed(2)} s · ${Math.round(p.peak)} dB`));
    row.onclick = () => { cl.sel = i; renderClean(); playPiece(true); };
    box.appendChild(row);
  });
  if (cl.buf && !cl.pieces.length) box.appendChild(el("div", "hint", "No piece found. Drag over the waveform to make one."));
  $("#cleanDepthVal").textContent = `${$("#cleanDepth").value} dB`;
  $("#cleanJoinVal").textContent = `${(+$("#cleanJoin").value).toFixed(2)} s`;
  $("#cleanNoise").disabled = !cl.noise;
  $("#cleanNoiseVal").textContent = +$("#cleanNoise").value ? `${Math.round(30 * $("#cleanNoise").value)} dB` : "off";
  $("#cleanLowVal").textContent = +$("#cleanLow").value ? `under ${$("#cleanLow").value} Hz` : "off";
  $("#cleanFadeVal").textContent = `${(+$("#cleanFade").value).toFixed(2)} s`;
  $("#cleanNote").textContent = !cl.buf ? "Reading the clip…" : cl.noise
    ? `Background between the pieces: ${Math.round(cl.noise.db)} dB${+$("#cleanNoise").value ? "" : ", quiet enough to leave as it is"}.`
    : "The background has no quiet moment to learn from, so the noise cannot be lowered: find fewer pieces, or generate another sound.";
  const kept = cl.pieces.filter((p) => p.keep).length, next = nextDownload();
  $("#cleanSave").textContent = kept === 1 ? "Save this piece" : `Save the ${kept} pieces`;
  $("#cleanSave").disabled = $("#cleanSaveNext").disabled = !kept || cl.busy;
  $("#cleanSaveNext").hidden = !next;
  if (next) $("#cleanSaveNext").textContent = `Save, then clean ${(next.name.match(/#\d+/) || [next.name])[0]}`;
  const s = cl.pieces[cl.sel];
  $("#cleanInfo").textContent = s ? `piece ${cl.sel + 1}, ${(s.end - s.start).toFixed(2)} s` : "";
  drawClean();
}

// the next result of the same generation (Name_#1, #2...) that was not used yet
function nextDownload() {
  if (!cl.path || !cl.path.startsWith("Downloads/")) return null;
  const stem = (name) => name.split("#")[0];
  const same = (incoming.files || []).filter((f) => f.name.includes("#") && stem(f.name) === stem(cleanName(cl.path)))
    .sort((a, b) => a.name.localeCompare(b.name));
  const at = same.findIndex((f) => f.path === cl.path);
  return same.slice(at + 1).concat(same.slice(0, Math.max(0, at))).find((f) => !f.usedFor.length) || null;
}

// ------------------------------------------------------------------ the waveform

const cleanX = (t, w) => ((t - cl.view[0]) / (cl.view[1] - cl.view[0])) * w;

function drawClean() {
  const c = $("#cleanWave");
  if (!cl.buf || !c.clientWidth) return;
  const w = (c.width = Math.round(c.clientWidth * devicePixelRatio)), h = (c.height = 170 * devicePixelRatio);
  const g = c.getContext("2d"), x = cl.channels[0], [from, to] = cl.view;
  const perPx = ((to - from) * cl.rate) / w, tops = new Float32Array(w);
  for (let px = 0; px < w; px++) {
    const a = Math.floor(from * cl.rate + px * perPx), b = Math.min(x.length, Math.max(a + 1, Math.floor(a + perPx))), jump = Math.max(1, Math.floor((b - a) / 200));
    for (let i = a; i < b; i += jump) tops[px] = Math.max(tops[px], Math.abs(x[i]));
  }
  let max = 1e-4;
  for (const v of tops) max = Math.max(max, v);
  cl.pieces.forEach((p, i) => {
    g.fillStyle = p.keep ? (i === cl.sel ? "#e0a64a44" : "#e0a64a22") : (i === cl.sel ? "#ffffff22" : "#ffffff0c");
    g.fillRect(cleanX(p.start, w), 0, cleanX(p.end, w) - cleanX(p.start, w), h);
  });
  for (let px = 0; px < w; px++) {
    const t = from + (px / w) * (to - from);
    g.fillStyle = cl.pieces.some((p) => p.keep && t >= p.start && t <= p.end) ? "#e0a64a" : "#5f6b80";
    const v = Math.sqrt(tops[px] / max) * (h / 2 - 14 * devicePixelRatio);      // the root shows the soft clicks too
    g.fillRect(px, h / 2 - v, 1, Math.max(1, 2 * v));
  }
  g.font = `${12 * devicePixelRatio}px system-ui`;
  cl.pieces.forEach((p, i) => {
    g.fillStyle = i === cl.sel ? "#e6e8ee" : "#9aa1b0";
    g.fillText(String(i + 1), cleanX(p.start, w) + 3 * devicePixelRatio, 12 * devicePixelRatio);
    if (i === cl.sel) for (const t of [p.start, p.end]) g.fillRect(cleanX(t, w) - devicePixelRatio, 0, 2 * devicePixelRatio, h);
  });
  if (cl.playing) {
    const t = cl.playing.from + ctx().currentTime - cl.playing.at;
    g.fillStyle = "#5fb3d9";
    g.fillRect(cleanX(t, w), 0, 2 * devicePixelRatio, h);
  }
}

function cleanTime(e) {
  const r = $("#cleanWave").getBoundingClientRect();
  return cl.view[0] + Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * (cl.view[1] - cl.view[0]);
}

$("#cleanWave").addEventListener("mousedown", (e) => {
  if (!cl.buf) return;
  const t = cleanTime(e), near = (EDGE_PX / $("#cleanWave").clientWidth) * (cl.view[1] - cl.view[0]);
  const s = cl.pieces[cl.sel];
  if (s && Math.min(Math.abs(t - s.start), Math.abs(t - s.end)) <= near) {
    cl.drag = { edge: Math.abs(t - s.start) <= Math.abs(t - s.end) ? "start" : "end", piece: s };
    return;
  }
  const i = cl.pieces.findIndex((p) => t >= p.start && t <= p.end);
  if (i >= 0) { cl.sel = i; renderClean(); playPiece(true); return; }
  cl.drag = { fresh: true, from: t, x: e.clientX, piece: null };
});
window.addEventListener("mousemove", (e) => {
  const d = cl.drag;
  if (!d) return;
  const t = cleanTime(e);
  if (d.fresh) {
    if (!d.piece) {
      if (Math.abs(e.clientX - d.x) < 4) return;
      d.piece = { start: d.from, end: d.from, peak: -100, keep: true };
      cl.pieces.push(d.piece);
    }
    d.piece.start = Math.min(d.from, t); d.piece.end = Math.max(d.from, t);
  } else if (d.edge === "start") d.piece.start = Math.min(t, d.piece.end - SHORTEST);
  else d.piece.end = Math.max(t, d.piece.start + SHORTEST);
  cl.sel = cl.pieces.indexOf(d.piece);
  drawClean();
});
window.addEventListener("mouseup", () => {
  const p = cl.drag && cl.drag.piece;
  cl.drag = null;
  if (!p) return;
  if (p.end - p.start < SHORTEST) cl.pieces.splice(cl.pieces.indexOf(p), 1);
  else p.peak = Math.max(...levels(cl.channels.map((c) => c.subarray(Math.floor(p.start * cl.rate), Math.ceil(p.end * cl.rate))), cl.rate));
  cl.pieces.sort((a, b) => a.start - b.start);
  cl.sel = cl.pieces.indexOf(p);
  renderClean();
  if (cl.sel >= 0) playPiece(true);
});
$("#cleanWave").addEventListener("wheel", (e) => {
  if (!cl.buf) return;
  e.preventDefault();
  const t = cleanTime(e), k = e.deltaY > 0 ? 1.25 : 0.8, [a, b] = cl.view, size = Math.min(cl.seconds, Math.max(0.05, (b - a) * k));
  const from = Math.max(0, Math.min(cl.seconds - size, t - ((t - a) / (b - a)) * size));
  cl.view = [from, from + size];
  drawClean();
}, { passive: false });

// ------------------------------------------------------------------ hearing

function stopClean() {
  if (cl.source) { cl.source.onended = null; try { cl.source.stop(); } catch { /* ended */ } }
  cl.source = cl.playing = null;
}

// the same gain for before and after, so only the cleaning changes
async function soundClean(channels, from) {
  stopClean();
  if (ctx().state === "suspended") await ctx().resume();
  const out = ctx().createBuffer(channels.length, channels[0].length, cl.rate);
  channels.forEach((c, i) => out.copyToChannel(c, i));
  let top = 1e-3;
  for (const c of cl.channels) for (const v of c) top = Math.max(top, Math.abs(v));
  const src = ctx().createBufferSource(), g = ctx().createGain();
  src.buffer = out;
  g.gain.value = Math.min(8, 0.7 / top);
  audio.gain.gain.value = parseFloat($("#master").value);
  src.connect(g).connect(audio.gain);
  src.onended = () => { if (cl.source === src) { stopClean(); drawClean(); } };
  src.start();
  cl.source = src;
  cl.playing = { from, at: ctx().currentTime };
  const tick = () => { if (cl.source === src) { drawClean(); requestAnimationFrame(tick); } };
  tick();
}

function playPiece(after) {
  const p = cl.pieces[cl.sel];
  if (!p) return;
  const opts = after ? cleanOpts() : { fadeOut: 0.003 };
  soundClean(cutPiece(cl.channels, cl.rate, p.start, p.end, opts), p.start);
}

$("#cleanBefore").onclick = () => playPiece(false);
$("#cleanAfter").onclick = () => playPiece(true);
$("#cleanWhole").onclick = () => { if (cl.buf) soundClean(cl.channels, 0); };

// ------------------------------------------------------------------ controls and saving

for (const id of ["#cleanDepth", "#cleanJoin"]) $(id).addEventListener("input", () => { if (cl.buf) { detectPieces(); renderClean(); } });
for (const id of ["#cleanNoise", "#cleanLow", "#cleanFade"]) {
  $(id).addEventListener("input", renderClean);
  $(id).addEventListener("change", () => playPiece(true));
}

async function saveClean(thenNext) {
  const need = currentNeed(), kept = cl.pieces.filter((p) => p.keep);
  if (!need) { toast("Choose a sound on the left first", true); return; }
  if (!kept.length || cl.busy) return;
  const path = cl.path, name = cleanName(path), opts = cleanOpts(), next = thenNext ? nextDownload() : null;
  const did = [opts.noise && opts.amount ? `noise lowered ${Math.round(30 * opts.amount)} dB` : "", opts.lowCut ? `cut under ${opts.lowCut} Hz` : "", `fade out ${opts.fadeOut} s`].filter(Boolean).join(", ");
  cl.busy = true;
  renderClean();
  try {
    const items = kept.map((p) => {
      const channels = cutPiece(cl.channels, cl.rate, p.start, p.end, opts);
      const buf = ctx().createBuffer(channels.length, channels[0].length, cl.rate);
      channels.forEach((c, i) => buf.copyToChannel(c, i));
      return { name, data: toWav(buf), how: `${p.start.toFixed(3)} to ${p.end.toFixed(3)} s, ${did}` };
    });
    const added = await bringIn(items);
    if (added.length < items.length) return;           // bringIn said why; the panel stays open
    const pick = state.needId === need.id ? currentPick() : null;
    if (pick && pickHas(pick, path)) {
      pick.clips = pick.clips.filter((p) => p !== path);
      pick.startClips = pick.startClips.filter((p) => p !== path);
      pick.dirty = true;
      renderPick(); renderCandidates();
    }
    incoming.fresh.delete(path);
    if (next) { cl.busy = false; await openClean(next.path); } else $("#cleanDialog").close();
  } catch (e) { toast(e.message, true); } finally { cl.busy = false; if ($("#cleanDialog").open) renderClean(); }
}
$("#cleanSave").onclick = () => saveClean(false);
$("#cleanSaveNext").onclick = () => saveClean(true);
$("#cleanClose").onclick = () => $("#cleanDialog").close();
$("#cleanDialog").addEventListener("close", () => { stopClean(); cl.path = null; cl.drag = null; });
$("#cleanDialog").addEventListener("keydown", (e) => {
  const k = e.key.toLowerCase();
  if (e.key === " ") { e.preventDefault(); if (cl.source) { stopClean(); drawClean(); } else playPiece(true); }
  else if (k === "b") playPiece(false);
});
// Space plays, even with a button in focus
$("#cleanDialog").addEventListener("keyup", (e) => { if (e.key === " ") e.preventDefault(); });
$("#cleanBtn").onclick = () => openClean(audio.path || selectedPath());
document.addEventListener("keydown", (e) => {
  if (e.key.toLowerCase() !== "c" || e.ctrlKey || e.metaKey || document.querySelector("dialog[open]")) return;
  if (/^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
  openClean(selectedPath() || audio.path);
});
