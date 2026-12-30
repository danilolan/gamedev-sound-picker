// Sounds the owner brings in: the recent files of Downloads, files dropped on the page or chosen by hand. Each one is
// copied into the project, becomes a candidate of the open need and goes into its pick.
"use strict";

const POLL_MS = 4000;
const incoming = { files: null, fresh: new Set(), busy: false };

const isAudio = (name) => /\.(wav|mp3|ogg)$/i.test(name);

function ago(seconds) {
  const m = Math.max(0, (Date.now() / 1000 - seconds) / 60);
  return m < 1 ? "now" : m < 60 ? `${Math.floor(m)} min` : m < 1440 ? `${Math.floor(m / 60)} h` : `${Math.floor(m / 1440)} d`;
}

async function pollDownloads() {
  if (document.hidden || incoming.busy) return;
  let files;
  try { files = await api("/api/downloads"); } catch { return; }      // the server stopped: the next poll tries again
  const known = incoming.files && new Set(incoming.files.map((f) => f.path));
  const arrived = known ? files.filter((f) => !known.has(f.path)) : [];
  const changed = JSON.stringify(files) !== JSON.stringify(incoming.files);
  incoming.files = files;
  if (arrived.length) {
    arrived.forEach((f) => incoming.fresh.add(f.path));
    $("#incoming").open = true;
    toast(arrived.length === 1 ? `New download: ${arrived[0].name}` : `${arrived.length} new downloads`);
  }
  if (changed) renderIncoming();
}

function renderIncoming() {
  const list = $("#incomingList");
  list.innerHTML = "";
  const files = incoming.files || [];
  $("#incomingCount").textContent = files.length ? `(${files.length})` : "";
  if (!files.length) list.appendChild(el("div", "hint", "No audio file downloaded in the last 14 days."));
  const waiting = files.filter((f) => incoming.fresh.has(f.path) && !f.usedFor.length);
  if (waiting.length > 1) {
    const all = el("button", "primary", `Add the ${waiting.length} new ones to this sound`);
    all.onclick = () => bringIn(waiting);
    list.appendChild(all);
  }
  for (const f of files) {
    const row = el("div", "incomingRow" + (f.usedFor.length ? " used" : incoming.fresh.has(f.path) ? " fresh" : ""));
    const hear = el("button", null, "▶");
    hear.title = "Hear it";
    hear.onclick = () => play(f.path);
    const name = el("span", "name", f.name);
    name.title = f.name;
    const add = el("button", null, f.usedFor.length ? "Add again" : "Add to this sound");
    add.onclick = () => bringIn([f]);
    const clean = el("button", null, "Clean up");
    clean.title = "Cut the good pieces out of it and lower its noise, then add them";
    clean.onclick = () => openClean(f.path);
    row.append(hear, name, el("span", "when", f.usedFor.length ? "added to " + [...new Set(f.usedFor)].join(", ") : ago(f.time)), clean, add);
    list.appendChild(row);
  }
}

// 16-bit WAV of a decoded sound: the catalog and the loop maker read only WAV
function toWav(buf) {
  const channels = Math.min(2, buf.numberOfChannels), frames = buf.length, bytes = frames * channels * 2;
  const v = new DataView(new ArrayBuffer(44 + bytes));
  const text = (at, s) => [...s].forEach((c, i) => v.setUint8(at + i, c.charCodeAt(0)));
  text(0, "RIFF"); v.setUint32(4, 36 + bytes, true); text(8, "WAVEfmt ");
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, channels, true);
  v.setUint32(24, buf.sampleRate, true); v.setUint32(28, buf.sampleRate * channels * 2, true);
  v.setUint16(32, channels * 2, true); v.setUint16(34, 16, true);
  text(36, "data"); v.setUint32(40, bytes, true);
  const data = Array.from({ length: channels }, (_, c) => buf.getChannelData(c));
  for (let i = 0, at = 44; i < frames; i++)
    for (let c = 0; c < channels; c++, at += 2) v.setInt16(at, Math.round(Math.max(-1, Math.min(1, data[c][i])) * 32767), true);
  return v.buffer;
}

// items: downloads ({path, name}), files of the browser (File) or sounds made here ({name, data, how}); answers the clips added
async function bringIn(items) {
  const need = currentNeed();
  if (!need) { toast("Choose a sound on the left first", true); return []; }
  if (incoming.busy) { toast("Still adding the last ones"); return []; }
  incoming.busy = true;
  const added = [], failed = [];
  for (const item of items) {
    toast(`Adding ${item.name}…`);
    try {
      let data;
      if (item.data) data = item.data;
      else if (item instanceof File) data = await item.arrayBuffer();
      else {
        const r = await fetch("/audio?path=" + encodeURIComponent(item.path), { cache: "no-store" });
        if (!r.ok) throw new Error("the file is no longer in Downloads");
        data = await r.arrayBuffer();
      }
      if (!item.data && !/\.wav$/i.test(item.name)) data = toWav(await ctx().decodeAudioData(data));
      const res = await fetch("/api/import?" + new URLSearchParams({ need: need.id, source: item.name, how: item.how || "" }),
        { method: "POST", headers: { "Content-Type": "audio/wav" }, body: data });
      const out = await res.json();
      if (!res.ok) throw new Error(out.error || res.statusText);
      added.push(out.clip);
      if (item.path) incoming.fresh.delete(item.path);
      out.need.errors = [];
      state.needs[state.needs.findIndex((x) => x.id === need.id)] = out.need;
    } catch (e) { failed.push(`${item.name}: ${e.message}`); }
  }
  incoming.busy = false;
  if (added.length) {
    try { await loadCatalog(); } catch (e) { failed.push(e.message); }
    if (state.needId === need.id) { state.candSel = -1; addToPick(added); }
    else renderNeeds();
    renderNeeds();
  }
  await pollDownloads();
  if (failed.length) toast(failed.join("; "), true);
  else if (state.needId !== need.id) toast(`Added to the suggestions of: ${need.title}`);
  else toast(`${added.length} added to the pick. Save it when you are done.`);
  return added;
}

function bringInFiles(files) {
  const good = [...files].filter((f) => isAudio(f.name));
  if (good.length) bringIn(good);
  else toast("Only .wav, .mp3 and .ogg files", true);
}

$("#browseFiles").onclick = () => $("#fileInput").click();
$("#fileInput").onchange = (e) => { const files = [...e.target.files]; e.target.value = ""; if (files.length) bringInFiles(files); };

const holdsFiles = (e) => e.dataTransfer && [...e.dataTransfer.types].includes("Files");
window.addEventListener("dragover", (e) => {
  if (!holdsFiles(e)) return;
  e.preventDefault();
  const n = currentNeed();
  $("#dropNeed").textContent = n ? nameOf(n) : "(choose a sound first)";
  $("#dropHint").classList.add("show");
});
window.addEventListener("dragleave", (e) => { if (!e.relatedTarget) $("#dropHint").classList.remove("show"); });
window.addEventListener("drop", (e) => {
  if (!holdsFiles(e)) return;
  e.preventDefault();
  $("#dropHint").classList.remove("show");
  bringInFiles(e.dataTransfer.files);
});

setInterval(pollDownloads, POLL_MS);
window.addEventListener("focus", pollDownloads);
document.addEventListener("visibilitychange", pollDownloads);
pollDownloads();
